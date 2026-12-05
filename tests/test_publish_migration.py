import json
from datetime import datetime, timezone
import pytest
from backend.publish_queue import PublishQueue, import_legacy_json_queue, UploadState
from backend.queue_manager import QueueManager


def test_backup_and_idempotent_import(tmp_path):
    path = tmp_path / 'queue.json'
    raw = b'{"shorts": [{"id": "a", "status": "approved"}]}'
    path.write_bytes(raw)
    queue = PublishQueue(tmp_path / 'queue.sqlite3')
    assert import_legacy_json_queue(path, queue) == 1
    assert path.with_name('queue.json.bak').read_bytes() == raw
    assert import_legacy_json_queue(path, queue) == 0
    # Legacy records without approval evidence are imported as blocked uncertainty.
    assert QueueManager(str(path)).get_short('a')['status'] == 'uncertain'


def test_corrupt_json_fails_closed(tmp_path):
    path = tmp_path / 'queue.json'; path.write_text('{')
    queue = PublishQueue(tmp_path / 'queue.sqlite3')
    with pytest.raises(ValueError): import_legacy_json_queue(path, queue)
    assert not path.with_name('queue.json.bak').exists()
    with queue._connect() as db: assert db.execute('SELECT count(*) FROM jobs').fetchone()[0] == 0


def test_legacy_uncertain_not_replayed(tmp_path):
    path = tmp_path / 'queue.json'
    path.write_text(json.dumps({'shorts': [{'id': 'a', 'status': 'uploading', 'youtube_video_id': 'remote'}, {'id': 'b', 'status': 'approved'}]}))
    queue = PublishQueue(tmp_path / 'queue.sqlite3')
    import_legacy_json_queue(path, queue)
    assert queue.get('legacy:a').state == UploadState.UNCERTAIN
    assert queue.get('legacy:a').youtube_video_id == 'remote'
    assert queue.claim_next(datetime.now(timezone.utc), 'worker') is None
    with pytest.raises(ValueError): queue.reconcile('legacy:b', 'not_uploaded', None, 'checked')


def test_backup_failure_and_existing_backup(tmp_path, monkeypatch):
    path = tmp_path / 'queue.json'; path.write_text('{"shorts": []}')
    queue = PublishQueue(tmp_path / 'queue.sqlite3')
    import backend.publish_queue as module
    original = module.os.fsync
    monkeypatch.setattr(module.os, 'fsync', lambda fd: (_ for _ in ()).throw(OSError('disk failure')))
    with pytest.raises(OSError):
        import_legacy_json_queue(path, queue)
    assert not path.with_name('queue.json.bak').exists()
    assert not list(tmp_path.glob('.queue.json.bak.*'))
    with queue._connect() as db: assert db.execute('SELECT count(*) FROM jobs').fetchone()[0] == 0
    monkeypatch.setattr(module.os, 'fsync', original)
    backup = path.with_name('queue.json.bak'); backup.write_bytes(b'earlier')
    import_legacy_json_queue(path, queue)
    assert backup.read_bytes() == b'earlier'


def test_resolve_blocked_requires_fresh_bound_admission(tmp_path):
    from tests.test_publish_queue import make_spec
    spec, folder = make_spec(tmp_path)
    path = tmp_path / 'queue.json'
    path.write_text(json.dumps({'shorts': [{'id': 'a', 'status': 'approved', 'channel': spec.channel, 'video_path': str(spec.video_path), 'video_sha256': spec.video_sha256, 'title': spec.title, 'description': spec.description, 'tags': [], 'publish_at_utc': spec.publish_at_utc.isoformat()}]}))
    queue = PublishQueue(tmp_path / 'queue.sqlite3'); import_legacy_json_queue(path, queue)
    with pytest.raises(ValueError): queue.resolve_blocked('legacy:a', 'bad', 'checked')
    assert queue.get('legacy:a').state == UploadState.UNCERTAIN
    queue.resolve_blocked('legacy:a', spec.approval_hash, 'confirmed not uploaded')
    assert queue.get('legacy:a').state == UploadState.QUEUED


def test_adapter_requires_evidence_and_surfaces_errors(tmp_path):
    manager = QueueManager(str(tmp_path / 'queue.json'))
    with pytest.raises(ValueError, match='evidence'): manager.add_short({'id': 'a'})
    manager.queue.db_path = tmp_path / 'missing' / 'db'
    with pytest.raises(Exception): manager.get_all_shorts()


def test_adapter_insert_failure_rolls_back_publish_job(tmp_path):
    from tests.test_publish_queue import make_spec
    spec, folder = make_spec(tmp_path)
    manager = QueueManager(str(tmp_path / 'queue.json'))
    with manager.queue._connect() as db:
        db.execute('INSERT INTO legacy_records(id,data) VALUES(?,?)', ('duplicate', '{}'))

    short = {
        'id': 'duplicate', 'channel': spec.channel,
        'video_path': str(spec.video_path), 'video_sha256': spec.video_sha256,
        'title': spec.title, 'description': spec.description, 'tags': [],
        'publish_at_utc': spec.publish_at_utc.isoformat(),
        'approval_hash': spec.approval_hash, 'run_dir': str(folder),
    }
    with pytest.raises(Exception):
        manager.add_short(short)

    with manager.queue._connect() as db:
        assert db.execute('SELECT count(*) FROM jobs').fetchone()[0] == 0
        assert db.execute('SELECT count(*) FROM legacy_records WHERE id=?', ('duplicate',)).fetchone()[0] == 1

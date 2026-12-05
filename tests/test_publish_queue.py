import hashlib
import json
import multiprocessing
from datetime import datetime, timedelta, timezone

import pytest

from backend.publish_queue import PublishJobSpec, PublishQueue, UploadState

NOW = datetime.now(timezone.utc)

def make_spec(tmp_path, name='a', channel='channel'):
    folder = tmp_path / name
    folder.mkdir()
    video = folder / 'master.mp4'
    video.write_bytes(b'video')
    digest = hashlib.sha256(b'video').hexdigest()
    (folder / 'qa_report.json').write_text(json.dumps({'run_id': name, 'lane': channel, 'generated_at': NOW.isoformat(), 'results': [{'gate_id': 'video', 'status': 'PASS', 'message': '', 'evidence': {'video_path': str(video), 'video_sha256': digest}, 'blocks_publish': True}]}))
    qa = {'lane': channel, 'blocks_publish': False, 'gates': [{'gate_id': 'video', 'status': 'PASS', 'blocks_publish': True, 'evidence': {'video_sha256': digest}}]}
    approval_data = {'qa': qa, 'channel': channel, 'video_sha256': digest, 'publish_at_utc': NOW.isoformat(), 'title': 'title', 'description': 'description', 'tags': []}
    approval = hashlib.sha256(json.dumps(approval_data, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode()).hexdigest()
    return PublishJobSpec(channel, video, digest, 'title', 'description', (), NOW, approval), folder


def setup_queue(tmp_path):
    spec, folder = make_spec(tmp_path)
    q = PublishQueue(tmp_path / 'queue.db')
    return q, q.enqueue(spec, folder)

def claim(db, out):
    job = PublishQueue(db).claim_next(NOW, str(multiprocessing.current_process().pid))
    out.put(job.job_id if job else None)

def test_equivalent_qa_same_job(tmp_path):
    q, job_id = setup_queue(tmp_path)
    spec, folder = make_spec(tmp_path, 'b')
    assert q.enqueue(spec, folder) == job_id

def test_multiprocess_claim_once(tmp_path):
    q, job_id = setup_queue(tmp_path)
    ctx = multiprocessing.get_context('spawn'); out = ctx.Queue()
    ps = [ctx.Process(target=claim, args=(q.db_path, out)) for _ in range(4)]
    for p in ps: p.start()
    for p in ps: p.join(); assert p.exitcode == 0
    assert [out.get() for _ in ps].count(job_id) == 1

def test_crash_after_intent_uncertain(tmp_path):
    q, job_id = setup_queue(tmp_path)
    job = q.claim_next(NOW, 'worker'); q.mark_uploading(job_id, job.claim_token)
    assert q.claim_next(NOW + timedelta(hours=1), 'other') is None
    assert q.get(job_id).state == UploadState.UNCERTAIN

def test_id_persisted_before_thumbnail(tmp_path):
    q, job_id = setup_queue(tmp_path)
    job = q.claim_next(NOW, 'worker'); q.mark_uploading(job_id, job.claim_token)
    q.record_receipt(job_id, 'remote', job.claim_token)
    assert PublishQueue(q.db_path).get(job_id).youtube_video_id == 'remote'

def test_paused_claim_none(tmp_path):
    q, _ = setup_queue(tmp_path); q.pause()
    assert PublishQueue(q.db_path).claim_next(NOW, 'worker') is None

def test_invalid_transition_rejected(tmp_path):
    q, job_id = setup_queue(tmp_path)
    with pytest.raises(ValueError): q.mark_uploading(job_id, 'stale')
    first = q.claim_next(NOW, 'a')
    second = q.claim_next(NOW + timedelta(hours=1), 'b')
    with pytest.raises(ValueError): q.mark_uploading(job_id, first.claim_token)
    q.mark_uploading(job_id, second.claim_token)

def test_reconcile_requires_note_and_id(tmp_path):
    q, job_id = setup_queue(tmp_path)
    job = q.claim_next(NOW, 'a'); q.mark_uploading(job_id, job.claim_token); q.mark_uncertain(job_id, 'secret', job.claim_token)
    with pytest.raises(ValueError): q.reconcile(job_id, 'uploaded', None, 'checked')
    with pytest.raises(ValueError): q.reconcile(job_id, 'not_uploaded', None, '')
    q.reconcile(job_id, 'uploaded', 'id', 'checked')
    assert q.get(job_id).state == UploadState.SCHEDULED

def test_changed_qa_media_and_utc(tmp_path):
    spec, folder = make_spec(tmp_path); q = PublishQueue(tmp_path / 'q.db')
    spec.video_path.write_bytes(b'changed')
    with pytest.raises(Exception): q.enqueue(spec, folder)
    spec.video_path.write_bytes(b'video'); job_id = q.enqueue(spec, folder)
    assert q.get(job_id).publish_at_utc.utcoffset() == timedelta(0)
    with pytest.raises(ValueError): q.claim_next(datetime.now(), 'worker')

def test_audit_excludes_secrets(tmp_path):
    q, job_id = setup_queue(tmp_path); job = q.claim_next(NOW, 'a')
    q.mark_failed(job_id, 'SECRET_TOKEN', False, job.claim_token)
    import sqlite3
    with sqlite3.connect(q.db_path) as db:
        assert 'SECRET_TOKEN' not in str(db.execute('select * from audit_events').fetchall())

def test_approval_must_bind_report_and_channel(tmp_path):
    from dataclasses import replace
    spec, folder = make_spec(tmp_path)
    q = PublishQueue(tmp_path / 'queue.db')
    with pytest.raises(ValueError): q.enqueue(replace(spec, approval_hash='arbitrary'), folder)
    report = json.loads((folder / 'qa_report.json').read_text())
    report['lane'] = 'other'
    (folder / 'qa_report.json').write_text(json.dumps(report))
    with pytest.raises(ValueError, match='lane'): q.enqueue(spec, folder)

def test_idempotency_key_plain_concatenation(tmp_path):
    spec, folder = make_spec(tmp_path)
    expected = hashlib.sha256((spec.channel + spec.video_sha256 + spec.publish_at_utc.isoformat()).encode()).hexdigest()
    assert PublishQueue(tmp_path / 'q.db').enqueue(spec, folder) == expected

def test_late_receipt_after_lease_expiry(tmp_path):
    q, job_id = setup_queue(tmp_path)
    job = q.claim_next(NOW, 'worker'); q.mark_uploading(job_id, job.claim_token)
    assert q.claim_next(NOW + timedelta(hours=1), 'other') is None
    with pytest.raises(ValueError): q.record_receipt(job_id, 'bad', 'wrong')
    q.record_receipt(job_id, 'remote', job.claim_token)
    assert q.get(job_id).youtube_video_id == 'remote'
    assert q.get(job_id).state == UploadState.UNCERTAIN
    with pytest.raises(ValueError): q.record_receipt(job_id, 'different', job.claim_token)
    with pytest.raises(ValueError): q.mark_scheduled(job_id, 'remote', 'private', NOW, job.claim_token)

def test_reconcile_not_uploaded_rejects_remote_id(tmp_path):
    q, job_id = setup_queue(tmp_path)
    job = q.claim_next(NOW, 'worker'); q.mark_uploading(job_id, job.claim_token)
    q.mark_uncertain(job_id, 'unknown', job.claim_token)
    with pytest.raises(ValueError): q.reconcile(job_id, 'not_uploaded', 'unexpected-id', 'checked')
    assert q.get(job_id).state == UploadState.UNCERTAIN

def test_duplicate_copied_file_same_job(tmp_path):
    import shutil
    from dataclasses import replace
    spec, folder = make_spec(tmp_path)
    queue = PublishQueue(tmp_path / 'q.db')
    job_id = queue.enqueue(spec, folder)
    copied = tmp_path / 'copied'
    shutil.copytree(folder, copied)
    copy_spec = replace(spec, video_path=copied / 'master.mp4')
    assert queue.enqueue(copy_spec, copied) == job_id
    copy_spec.video_path.write_bytes(b'different media')
    with pytest.raises(Exception): queue.enqueue(copy_spec, copied)


def test_new_copied_run_stale_path_rejected(tmp_path):
    import shutil
    from dataclasses import replace
    spec, folder = make_spec(tmp_path)
    copied = tmp_path / 'copied'
    shutil.copytree(folder, copied)
    copy_spec = replace(spec, video_path=copied / 'master.mp4')
    with pytest.raises(Exception, match='different path'):
        PublishQueue(tmp_path / 'q.db').enqueue(copy_spec, copied)


def test_changed_deliverable_evidence_rejected(tmp_path):
    spec, folder = make_spec(tmp_path)
    queue = PublishQueue(tmp_path / 'q.db')
    path = folder / 'qa_report.json'
    report = json.loads(path.read_text())
    report['results'][0]['evidence']['deliverables'] = {'cover.jpg': {'sha256': 'changed', 'size': 42, 'path': '/somewhere/cover.jpg'}}
    path.write_text(json.dumps(report))
    with pytest.raises(ValueError, match='approval digest mismatch'):
        queue.enqueue(spec, folder)

def test_existing_job_rejects_changed_binding_digest(tmp_path):
    from dataclasses import replace
    q, job_id = setup_queue(tmp_path)
    spec, folder = make_spec(tmp_path, 'other')
    with pytest.raises(ValueError, match='binding digest changed'):
        q.enqueue(replace(spec, approval_hash='changed'), folder)
    assert q.get(job_id).job_id == job_id

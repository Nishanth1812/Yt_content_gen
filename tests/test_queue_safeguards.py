import hashlib
import json
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from backend.publish_queue import PublishJobSpec, PublishQueue, UploadState
from backend.publish_state import enqueue_short
from backend.queue_manager import QueueManager
from backend.scheduler import Scheduler
from tests.test_publish_queue import make_spec, setup_queue

NOW = datetime.now(timezone.utc)


def test_enqueue_refuses_second_active_slot(tmp_path):
    from backend.publish_queue import approval_digest
    from pipeline.qa.gates import require_publishable

    spec_a, folder_a = make_spec(tmp_path, 'a', 'shorts')
    spec_b, folder_b = make_spec(tmp_path, 'b', 'shorts')
    folder_b.joinpath('master.mp4').write_bytes(b'other-bytes')
    digest_b = hashlib.sha256(b'other-bytes').hexdigest()
    qa = json.loads((folder_b / 'qa_report.json').read_text())
    qa['results'][0]['evidence']['video_sha256'] = digest_b
    (folder_b / 'qa_report.json').write_text(json.dumps(qa))
    spec_b = replace(
        spec_b, video_sha256=digest_b, publish_at_utc=spec_a.publish_at_utc,
        approval_hash=approval_digest(
            replace(spec_b, video_sha256=digest_b, publish_at_utc=spec_a.publish_at_utc),
            require_publishable(folder_b),
        ),
    )
    q = PublishQueue(tmp_path / 'q.sqlite3')
    q.enqueue(spec_a, folder_a, enforce_active_media=True)
    with pytest.raises(ValueError, match='publish slot'):
        q.enqueue(spec_b, folder_b, enforce_active_media=True)


def test_enqueue_short_blocks_duplicate_active_media(tmp_path):
    spec, folder = make_spec(tmp_path, 'a', 'shorts')
    db = tmp_path / 'q.sqlite3'
    jid = enqueue_short(short_id='one', video_path=spec.video_path, run_dir=folder, title='T',
                        queue_db=db, now=datetime(2030, 1, 1, tzinfo=timezone.utc))
    dup = enqueue_short(short_id='two', video_path=spec.video_path, run_dir=folder, title='T2',
                        queue_db=db, now=datetime(2030, 1, 2, tzinfo=timezone.utc))
    assert dup == jid
    assert len([r for r in PublishQueue(db).pending_thumbnails()]) == 0


def test_enqueue_idempotent_adapter_record(tmp_path):
    spec, folder = make_spec(tmp_path)
    manager = QueueManager(str(tmp_path / 'queue.json'))
    short = {
        'id': 'adapter1', 'channel': spec.channel, 'video_path': str(spec.video_path),
        'video_sha256': spec.video_sha256, 'title': spec.title, 'description': spec.description,
        'tags': [], 'publish_at_utc': spec.publish_at_utc.isoformat(),
        'approval_hash': spec.approval_hash, 'run_dir': str(folder),
    }
    manager.add_short(short)
    job_id = manager.get_short('adapter1')['job_id']
    assert manager.add_short(dict(short)) == 'adapter1'
    with manager.queue._connect() as db:
        assert db.execute('SELECT count(*) FROM legacy_records WHERE id=?', ('adapter1',)).fetchone()[0] == 1
        assert db.execute('SELECT count(*) FROM jobs WHERE job_id=?', (job_id,)).fetchone()[0] == 1


def test_enqueue_short_same_id_retry(tmp_path):
    spec, folder = make_spec(tmp_path, 'run1', 'shorts')
    db = tmp_path / 'shared.sqlite3'
    jid = enqueue_short(
        short_id='run1', video_path=spec.video_path, run_dir=folder, title='T',
        now=datetime(2030, 1, 1, tzinfo=timezone.utc), queue_db=db,
    )
    again = enqueue_short(
        short_id='run1', video_path=spec.video_path, run_dir=folder, title='T',
        now=datetime(2030, 1, 2, tzinfo=timezone.utc), queue_db=db,
    )
    assert again == jid


def test_terminal_job_not_revived_on_enqueue(tmp_path):
    q, job_id = setup_queue(tmp_path)
    job = q.claim_next(NOW, 'w')
    q.mark_uploading(job_id, job.claim_token)
    q.mark_upload_rejected(job_id, job.claim_token)
    spec, folder = make_spec(tmp_path, 'again')
    with pytest.raises(ValueError, match='terminal state'):
        q.enqueue(spec, folder)


def test_reslot_refuses_occupied_slot(tmp_path):
    from pipeline.qa.gates import require_publishable
    from backend.publish_queue import approval_digest

    spec_a, folder_a = make_spec(tmp_path, 'a', 'ch')
    spec_b, folder_b = make_spec(tmp_path, 'b', 'ch')
    folder_b.joinpath('master.mp4').write_bytes(b'video-b')
    digest_b = hashlib.sha256(b'video-b').hexdigest()
    qa = json.loads((folder_b / 'qa_report.json').read_text())
    qa['results'][0]['evidence']['video_sha256'] = digest_b
    (folder_b / 'qa_report.json').write_text(json.dumps(qa))
    q = PublishQueue(tmp_path / 'q.sqlite3')
    id_a = q.enqueue(spec_a, folder_a)
    taken_at = spec_a.publish_at_utc + timedelta(hours=6)
    spec_b = replace(spec_b, video_sha256=digest_b, publish_at_utc=taken_at,
                     approval_hash=approval_digest(replace(spec_b, video_sha256=digest_b, publish_at_utc=taken_at), require_publishable(folder_b)))
    q.enqueue(spec_b, folder_b)
    job = q.claim_next(NOW, 'w', channel='ch')
    assert job.job_id == id_a
    new_digest = approval_digest(replace(spec_a, publish_at_utc=taken_at), require_publishable(folder_a))
    with pytest.raises(ValueError, match='publish slot'):
        q.reslot(job.job_id, job.claim_token, taken_at, new_digest)


def test_idle_thumbnails_respect_channel_pause_and_backoff(tmp_path):
    spec, folder = make_spec(tmp_path, 'thumb', 'shorts')
    cover = folder / 'cover.jpg'
    cover.write_bytes(b'\xff\xd8\xff')
    spec = spec.__class__(*[getattr(spec, f) for f in ('channel', 'video_path', 'video_sha256', 'title', 'description', 'tags', 'publish_at_utc', 'approval_hash')], cover)
    other, other_folder = make_spec(tmp_path, 'other', 'PlotFlicks')
    other_cover = other_folder / 'cover.jpg'
    other_cover.write_bytes(b'\xff\xd8\xff')
    other = other.__class__(*[getattr(other, f) for f in ('channel', 'video_path', 'video_sha256', 'title', 'description', 'tags', 'publish_at_utc', 'approval_hash')], other_cover)
    q = PublishQueue(tmp_path / 'q.sqlite3')
    for channel, fo, sp in (('shorts', folder, spec), ('PlotFlicks', other_folder, other)):
        jid = q.enqueue(sp, fo)
        job = q.claim_next(NOW, 'w', channel=channel)
        q.mark_uploading(jid, job.claim_token)
        q.record_receipt(jid, f'vid-{channel}', job.claim_token)
        q.mark_scheduled(jid, f'vid-{channel}', 'private', sp.publish_at_utc, job.claim_token)
        q.record_thumbnail(jid, False, 'err', now_utc=NOW)
        q.record_thumbnail(jid, False, 'err2', now_utc=NOW + timedelta(seconds=30))
    sched = Scheduler(q, str(tmp_path / 'sched.json'))
    calls = []

    def thumb(video_id, path, expected_sha256=None):
        calls.append(video_id)

    assert sched.retry_pending_thumbnails(q, thumb, channel='shorts', now_utc=NOW + timedelta(seconds=30)) == 0
    assert sched.retry_pending_thumbnails(q, thumb, channel='shorts', now_utc=NOW + timedelta(minutes=5)) == 1
    assert calls == ['vid-shorts']
    q.pause()
    assert sched.retry_pending_thumbnails(q, thumb, channel='shorts', now_utc=NOW + timedelta(minutes=10)) == 0
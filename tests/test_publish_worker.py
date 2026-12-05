from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from backend import youtube_uploader as uploader
from backend.scheduler import Scheduler
from backend.retry_policy import PreRequestNetworkError
from backend.publish_queue import UploadState
from tests.test_publish_queue import setup_queue


def test_id_survives_logging_failure(monkeypatch, tmp_path):
    video = tmp_path / 'master.mp4'
    video.write_bytes(b'video')
    publish = (datetime.now(timezone.utc) + timedelta(days=1)).replace(microsecond=0).isoformat()
    response = {'id': 'remote-id', 'status': {'privacyStatus': 'private', 'publishAt': publish}}
    request = SimpleNamespace(next_chunk=lambda: (None, response))
    service = SimpleNamespace(videos=lambda: SimpleNamespace(insert=lambda **kwargs: request))
    monkeypatch.setattr(uploader, '_GOOGLE_AVAILABLE', True)
    monkeypatch.setattr(uploader, 'build', lambda *a, **k: service)
    monkeypatch.setattr(uploader, 'MediaFileUpload', lambda *a, **k: None)
    monkeypatch.setattr('builtins.open', lambda *a, **k: (_ for _ in ()).throw(OSError('log failed')))
    receipts = []
    with pytest.raises(OSError):
        uploader.upload_to_youtube({'id': 'job', 'video_path': str(video), 'scheduled_upload_time': publish}, creds=object(), receipt_callback=receipts.append)
    assert receipts == ['remote-id']


def test_worker_reads_durable_pause_and_releases_claim(tmp_path):
    queue, job_id = setup_queue(tmp_path)
    scheduler = Scheduler(queue, str(tmp_path / 'config.json'))
    queue.pause()
    assert scheduler.process_publish_queue_once(uploader=lambda *a, **k: pytest.fail('must not upload')) == 'paused'
    queue.resume()
    # Simulate another process pausing immediately after the claim transaction.
    original_is_paused = queue.is_paused
    reads = []
    def pause_after_claim():
        reads.append(True)
        if len(reads) == 2:
            queue.pause()
        return original_is_paused()
    queue.is_paused = pause_after_claim
    assert scheduler.process_publish_queue_once(uploader=lambda *a, **k: pytest.fail('must not upload')) == 'paused'
    assert queue.get(job_id).state == UploadState.QUEUED


def test_worker_retries_explicit_pre_request_failure(tmp_path):
    queue, job_id = setup_queue(tmp_path)
    scheduler = Scheduler(queue, str(tmp_path / 'config.json'))
    def fail(*args, **kwargs):
        raise PreRequestNetworkError('connect failed before request')
    assert scheduler.process_publish_queue_once(uploader=fail) == 'retry'
    assert queue.get(job_id).state == UploadState.QUEUED


def test_worker_persists_receipt_before_scheduling(tmp_path):
    queue, job_id = setup_queue(tmp_path)
    scheduler = Scheduler(queue, str(tmp_path / 'config.json'))
    def upload(payload, receipt_callback):
        receipt_callback('remote-video')
        return True
    assert scheduler.process_publish_queue_once(uploader=upload) == 'scheduled'
    job = queue.get(job_id)
    assert job.state == UploadState.SCHEDULED
    assert job.youtube_video_id == 'remote-video'


def test_worker_keeps_unknown_failure_uncertain(tmp_path):
    queue, job_id = setup_queue(tmp_path)
    scheduler = Scheduler(queue, str(tmp_path / 'config.json'))
    def fail(*args, **kwargs):
        raise TimeoutError('connection dropped during upload')
    assert scheduler.process_publish_queue_once(uploader=fail) == 'uncertain'
    assert queue.get(job_id).state == UploadState.UNCERTAIN


def test_running_scheduler_routes_durable_queue_to_worker(tmp_path):
    queue, _ = setup_queue(tmp_path)
    scheduler = Scheduler(queue, str(tmp_path / 'config.json'))
    calls = []
    scheduler.process_publish_queue_once = lambda: calls.append('worker') or 'idle'
    assert scheduler.process_pending_uploads() == 'idle'
    assert calls == ['worker']

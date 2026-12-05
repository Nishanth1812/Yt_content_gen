import subprocess
import sys

import pytest

from backend.publish_queue import PublishQueue, UploadState
from tests.test_publish_queue import NOW, setup_queue


def run_cli(db_path, *args):
    return subprocess.run(
        [sys.executable, '-m', 'backend.publish_cli', '--db', str(db_path), *args],
        text=True,
        capture_output=True,
        check=False,
    )


def make_uncertain_queue(tmp_path):
    queue, job_id = setup_queue(tmp_path)
    job = queue.claim_next(NOW, 'worker')
    queue.mark_uploading(job_id, job.claim_token)
    queue.mark_uncertain(job_id, 'response timeout', job.claim_token)
    return queue, job_id


def test_pause_persists_across_processes(tmp_path):
    db_path = tmp_path / 'queue.sqlite3'

    paused = run_cli(db_path, 'pause')
    checked = run_cli(db_path, 'status')

    assert paused.returncode == 0, paused.stderr
    assert checked.returncode == 0, checked.stderr
    assert 'paused: yes' in checked.stdout
    assert PublishQueue(db_path).is_paused()


def test_reconcile_requires_explicit_outcome_and_note(tmp_path):
    queue, job_id = make_uncertain_queue(tmp_path)

    missing_outcome = run_cli(queue.db_path, 'reconcile', job_id, '--note', 'Checked YouTube Studio')
    missing_note = run_cli(queue.db_path, 'reconcile', job_id, '--outcome', 'not_uploaded')

    assert missing_outcome.returncode != 0
    assert missing_note.returncode != 0
    assert queue.get(job_id).state == UploadState.UNCERTAIN


def test_reconcile_uploaded_requires_id_and_note(tmp_path):
    queue, job_id = make_uncertain_queue(tmp_path)

    missing_id = run_cli(queue.db_path, 'reconcile', job_id, '--outcome', 'uploaded', '--note', 'Found in Studio')
    completed = run_cli(
        queue.db_path,
        'reconcile', job_id,
        '--outcome', 'uploaded',
        '--youtube-video-id', 'video-123',
        '--note', 'Verified in YouTube Studio',
    )

    assert missing_id.returncode != 0
    assert completed.returncode == 0, completed.stderr
    assert queue.get(job_id).state == UploadState.SCHEDULED
    assert queue.get(job_id).youtube_video_id == 'video-123'


def test_status_shows_uncertain_state_and_id(tmp_path):
    queue, job_id = make_uncertain_queue(tmp_path)
    with queue._connect() as db:
        db.execute('UPDATE jobs SET youtube_video_id=? WHERE job_id=?', ('known-456', job_id))

    result = run_cli(queue.db_path, 'status')

    assert result.returncode == 0, result.stderr
    assert job_id in result.stdout
    assert 'UNCERTAIN' in result.stdout
    assert 'known-456' in result.stdout

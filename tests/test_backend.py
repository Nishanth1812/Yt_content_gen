"""Smoke tests for the backend queue, scheduler, and API.

Run from the project root:
    .venv/Scripts/python.exe -m unittest discover -s tests -v
"""

import shutil
import unittest
import sys
import os
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import hashlib
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from backend.publish_queue import PublishJobSpec, UploadState, approval_digest
from backend.queue_manager import QueueManager
from backend.scheduler import Scheduler
from pipeline.qa.gates import require_publishable


def _evidence(tmpdir, short_id, channel='channel', title='Test', description=''):
    """Build a real media file, a passing QA report and the matching approval binding."""
    folder = Path(tmpdir) / short_id
    folder.mkdir(parents=True, exist_ok=True)
    video = folder / 'master.mp4'
    video.write_bytes(b'video')
    digest = hashlib.sha256(b'video').hexdigest()
    now = datetime.now(timezone.utc)
    (folder / 'qa_report.json').write_text(json.dumps({
        'run_id': short_id, 'lane': channel, 'generated_at': now.isoformat(),
        'results': [{'gate_id': 'video', 'status': 'PASS', 'message': '',
                     'evidence': {'video_path': str(video), 'video_sha256': digest},
                     'blocks_publish': True}]}))
    spec = PublishJobSpec(channel, video, digest, title, description, (), now, '')
    approval = approval_digest(spec, require_publishable(folder))
    return {'id': short_id, 'channel': channel, 'video_path': str(video), 'video_sha256': digest,
            'title': title, 'description': description, 'tags': [],
            'publish_at_utc': now.isoformat(), 'scheduled_upload_time': now.isoformat(),
            'approval_hash': approval, 'run_dir': str(folder)}


class TestQueueManager(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmpdir, True)
        self.state_file = os.path.join(self.tmpdir, "queue_state.json")
        self.qm = QueueManager(state_file=self.state_file)

    def test_add_and_get_short(self):
        sid = self.qm.add_short(_evidence(self.tmpdir, "short_1", title="Test"))
        short = self.qm.get_short(sid)
        self.assertEqual(short["status"], "approved")
        self.assertIn("created_at", short)

    def test_update_short_status(self):
        sid = self.qm.add_short(_evidence(self.tmpdir, "short_2"))
        result = self.qm.update_short_status(sid, "rejected")
        self.assertTrue(result)
        self.assertEqual(self.qm.get_short(sid)["status"], "rejected")

    def test_get_all_shorts_filter(self):
        self.qm.add_short(_evidence(self.tmpdir, "a"))
        self.qm.add_short(_evidence(self.tmpdir, "b"))
        self.qm.update_short_status("a", "rejected")
        approved = self.qm.get_all_shorts("approved")
        self.assertEqual(len(approved), 1)
        self.assertEqual(approved[0]["id"], "b")

    def test_get_stats(self):
        self.qm.add_short(_evidence(self.tmpdir, "a"))
        stats = self.qm.get_stats()
        self.assertEqual(stats["total_shorts"], 1)
        self.assertEqual(stats["by_status"]["approved"], 1)

    def test_state_persists_across_instances(self):
        sid = self.qm.add_short(_evidence(self.tmpdir, "persist"))
        qm2 = QueueManager(state_file=self.state_file)
        self.assertIsNotNone(qm2.get_short(sid))


class TestScheduler(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmpdir, True)
        self.qm = QueueManager(state_file=os.path.join(self.tmpdir, "queue_state.json"))
        self.scheduler = Scheduler(
            self.qm, config_file=os.path.join(self.tmpdir, "scheduler_config.json")
        )

    def test_schedule_next_slot_returns_iso(self):
        sid = self.qm.add_short(_evidence(self.tmpdir, "sched_1"))
        slot = self.scheduler.schedule_next_slot({"id": sid})
        from datetime import datetime
        datetime.fromisoformat(slot)  # raises if not ISO

    def test_process_pending_uploads_uploads_approved(self):
        from datetime import datetime, timedelta
        from unittest.mock import patch

        sid = self.qm.add_short(_evidence(self.tmpdir, "due_1"))

        def fake_upload(payload, receipt_callback=None):
            receipt_callback("vid_due_1")  # durable receipt before the upload reports success
            return True

        with patch("backend.youtube_uploader.upload_to_youtube", side_effect=fake_upload) as mock_upload:
            self.scheduler.process_pending_uploads()
            mock_upload.assert_called_once()
        # The durable job, not the legacy record, carries the upload outcome.
        job = self.qm.queue.get(self.qm.get_short(sid)["job_id"])
        self.assertEqual(job.state, UploadState.SCHEDULED)
        self.assertEqual(job.youtube_video_id, "vid_due_1")

    def tearDown(self):
        # The mock uploader writes runtime logs to src/backend/upload_logs;
        # clean them so test runs are hermetic.
        import shutil
        from backend import youtube_uploader
        log_dir = os.path.join(
            os.path.dirname(os.path.dirname(youtube_uploader.__file__)),
            "backend", "upload_logs",
        )
        if os.path.isdir(log_dir):
            shutil.rmtree(log_dir, ignore_errors=True)

    def test_pause_resume(self):
        self.scheduler.pause_uploads()
        self.assertTrue(self.scheduler.is_paused())
        self.scheduler.resume_uploads()
        self.assertFalse(self.scheduler.is_paused())


if __name__ == "__main__":
    unittest.main()
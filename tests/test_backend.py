"""Smoke tests for the backend queue, scheduler, and API.

Run from the project root:
    .venv/Scripts/python.exe -m unittest discover -s tests -v
"""

import unittest
import sys
import os
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from backend.queue_manager import QueueManager
from backend.scheduler import Scheduler


class TestQueueManager(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.state_file = os.path.join(self.tmpdir, "queue_state.json")
        self.qm = QueueManager(state_file=self.state_file)

    def test_add_and_get_short(self):
        sid = self.qm.add_short({"id": "short_1", "title": "Test"})
        short = self.qm.get_short(sid)
        self.assertEqual(short["status"], "pending_approval")
        self.assertIn("created_at", short)

    def test_update_short_status(self):
        sid = self.qm.add_short({"id": "short_2"})
        result = self.qm.update_short_status(sid, "rejected")
        self.assertTrue(result)
        self.assertEqual(self.qm.get_short(sid)["status"], "rejected")

    def test_get_all_shorts_filter(self):
        self.qm.add_short({"id": "a"})
        self.qm.add_short({"id": "b"})
        self.qm.update_short_status("a", "approved")
        approved = self.qm.get_all_shorts("approved")
        self.assertEqual(len(approved), 1)
        self.assertEqual(approved[0]["id"], "a")

    def test_get_stats(self):
        self.qm.add_short({"id": "a"})
        stats = self.qm.get_stats()
        self.assertEqual(stats["total_shorts"], 1)
        self.assertEqual(stats["by_status"]["pending_approval"], 1)

    def test_state_persists_across_instances(self):
        sid = self.qm.add_short({"id": "persist"})
        qm2 = QueueManager(state_file=self.state_file)
        self.assertIsNotNone(qm2.get_short(sid))


class TestScheduler(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.qm = QueueManager(state_file=os.path.join(self.tmpdir, "queue_state.json"))
        self.scheduler = Scheduler(
            self.qm, config_file=os.path.join(self.tmpdir, "scheduler_config.json")
        )

    def test_schedule_next_slot_returns_iso(self):
        sid = self.qm.add_short({"id": "sched_1"})
        slot = self.scheduler.schedule_next_slot({"id": sid})
        from datetime import datetime
        datetime.fromisoformat(slot)  # raises if not ISO

    def test_process_pending_uploads_uploads_approved(self):
        from datetime import datetime, timedelta
        from unittest.mock import patch

        sid = self.qm.add_short({
            "id": "due_1",
            "titles": ["Test"],
            "video_path": os.path.join(self.tmpdir, "fake.mp4"),
        })
        past = (datetime.now() - timedelta(hours=1)).isoformat()
        self.qm.update_short_status(sid, "approved", scheduled_upload_time=past)
        with patch("backend.youtube_uploader.upload_to_youtube", return_value=True) as mock_upload:
            self.scheduler.process_pending_uploads()
            mock_upload.assert_called_once()
        # Mock uploader returns True -> status 'uploaded'
        self.assertEqual(self.qm.get_short(sid)["status"], "uploaded")

    def tearDown(self):
        # The mock uploader writes runtime logs to backend/upload_logs;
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
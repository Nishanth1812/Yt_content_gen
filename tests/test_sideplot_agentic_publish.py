"""Focused offline tests for the Phase 6 agentic publication bridge.

The scheduler is always patched: these tests never touch a token, network,
provider, or the uploader/state logic owned by sideplot_youtube_schedule.
"""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backend.sideplot_youtube_schedule import sha256_file
from intelligence.contracts import QaReport
from intelligence.services.quality import write_quality_approval

from backend.sideplot_agentic_publish import PublishRefused, main, publish, verify_master_approval

SCHEDULER = "backend.sideplot_agentic_publish.schedule_video"

GATES_ON = {
    "SIDEPLOT_MODE": "agentic",
    "SIDEPLOT_AGENTIC_PUBLISH_ENABLED": "1",
}


def _qa_report():
    return QaReport(
        composition_version="v001",
        inspected_modalities=["script", "visual", "audio"],
        scores={
            "hook": 8,
            "story": 8,
            "pacing": 8,
            "visual": 8,
            "audio": 8,
            "originality": 8,
            "engagement": 8,
            "technical": 9,
        },
        verdict="pass",
    )


class AgenticPublishTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.folder = self.root / "Video_1"
        self.folder.mkdir()
        self.master = self.folder / "master.mp4"
        self.master.write_bytes(b"master-video-bytes-v1")
        self.cover = self.folder / "cover.jpg"
        self.cover.write_bytes(b"cover-image-bytes-v1")
        self.metadata = self.folder / "metadata.txt"
        self.metadata.write_text("title: reviewed title\n", encoding="utf-8")
        self.report = self.root / "build_report.json"
        self.report.write_text("{}", encoding="utf-8")
        self.approval = self.root / "quality.json"
        self.write_approval({"master": sha256_file(self.master)})

    def write_approval(self, hashes):
        if self.approval.exists():
            self.approval.unlink()
        approved_hashes = {
            "master": sha256_file(self.master),
            "cover": sha256_file(self.cover),
            "metadata": sha256_file(self.metadata),
        }
        approved_hashes.update(hashes)
        write_quality_approval(
            _qa_report(), {"production_qa": "pass"}, approved_hashes, self.approval
        )

    def publish(self, **kwargs):
        options = {
            "folder_arg": str(self.folder),
            "work_report": self.report,
            "approval_path": self.approval,
        }
        options.update(kwargs)
        return publish(**options)

    # -- approval refusal -------------------------------------------------

    def test_missing_approval_refuses_before_scheduler(self):
        self.approval.unlink()
        with patch(SCHEDULER) as sched, self.assertRaisesRegex(PublishRefused, "approval"):
            self.publish()
        sched.assert_not_called()

    def test_oversized_approval_is_refused_before_reading_or_scheduling(self):
        self.approval.write_bytes(b"{}" + b" " * (64 * 1024))
        read_limits = []
        real_open = Path.open

        class TrackingReader:
            def __init__(self, handle):
                self.handle = handle

            def __enter__(self):
                self.handle.__enter__()
                return self

            def __exit__(self, *args):
                return self.handle.__exit__(*args)

            def read(self, size=-1):
                read_limits.append(size)
                return self.handle.read(size)

        def tracked_open(path, *args, **kwargs):
            return TrackingReader(real_open(path, *args, **kwargs))

        with patch.object(Path, "open", new=tracked_open), patch(SCHEDULER) as sched, \
                self.assertRaisesRegex(PublishRefused, "oversized"):
            self.publish()
        self.assertEqual(read_limits, [64 * 1024 + 1])
        sched.assert_not_called()

    def test_tampered_approval_refuses_before_scheduler(self):
        record = json.loads(self.approval.read_text(encoding="utf-8"))
        record["score"] = 100
        self.approval.write_text(json.dumps(record), encoding="utf-8")
        with patch(SCHEDULER) as sched, self.assertRaisesRegex(PublishRefused, "modified"):
            self.publish()
        sched.assert_not_called()

    def test_stale_master_hash_refuses_before_scheduler(self):
        self.master.write_bytes(b"master-video-bytes-v2")
        with patch(SCHEDULER) as sched, self.assertRaisesRegex(PublishRefused, "not bound"):
            self.publish()
        sched.assert_not_called()

    def test_stale_cover_hash_refuses_before_scheduler(self):
        self.cover.write_bytes(b"changed-cover-image")
        with patch(SCHEDULER) as sched, self.assertRaisesRegex(PublishRefused, "not bound"):
            self.publish()
        sched.assert_not_called()

    def test_stale_metadata_hash_refuses_before_scheduler(self):
        self.metadata.write_text("title: changed title\n", encoding="utf-8")
        with patch(SCHEDULER) as sched, self.assertRaisesRegex(PublishRefused, "not bound"):
            self.publish()
        sched.assert_not_called()

    def test_approval_for_a_different_master_is_refused(self):
        self.write_approval({"master": "0" * 64})
        with patch(SCHEDULER) as sched, self.assertRaisesRegex(PublishRefused, "not bound"):
            self.publish()
        sched.assert_not_called()

    # -- exact hash binding -----------------------------------------------

    def test_exact_master_sha256_is_bound_regardless_of_artifact_name(self):
        exact = sha256_file(self.master)
        record = verify_master_approval(self.approval, self.folder)
        self.assertEqual(record["artifact_hashes"]["master"], exact)

        self.write_approval({"reviewed_master": exact})
        with patch(SCHEDULER) as sched:
            self.publish()
        sched.assert_called_once()

    # -- dry run ----------------------------------------------------------

    def test_dry_run_is_default_and_calls_scheduler_with_execute_false(self):
        with patch(SCHEDULER) as sched:
            self.publish(environ=GATES_ON)
        sched.assert_called_once()
        self.assertFalse(sched.call_args.kwargs["execute"])
        self.assertEqual(Path(sched.call_args.args[0]).name, "Video_1")

    def test_cli_dry_run_returns_zero_without_executing(self):
        argv = [
            str(self.folder),
            "--work-report", str(self.report),
            "--quality-approval", str(self.approval),
        ]
        with patch(SCHEDULER) as sched, patch.dict("os.environ", GATES_ON, clear=True):
            code = main(argv)
        self.assertEqual(code, 0)
        sched.assert_called_once()
        self.assertFalse(sched.call_args.kwargs["execute"])

    # -- execution gates --------------------------------------------------

    def test_missing_execute_flag_is_a_dry_run_even_with_env_gates(self):
        with patch(SCHEDULER) as sched:
            self.publish(environ=GATES_ON)
        self.assertFalse(sched.call_args.kwargs["execute"])

    def test_mode_gate_blocks_execution_before_scheduler(self):
        env = {"SIDEPLOT_MODE": "legacy", "SIDEPLOT_AGENTIC_PUBLISH_ENABLED": "1"}
        with patch(SCHEDULER) as sched, self.assertRaisesRegex(PublishRefused, "SIDEPLOT_MODE"):
            self.publish(execute=True, environ=env)
        sched.assert_not_called()

    def test_kill_switch_gate_blocks_execution_before_scheduler(self):
        env = {"SIDEPLOT_MODE": "agentic", "SIDEPLOT_AGENTIC_PUBLISH_ENABLED": "0"}
        with patch(SCHEDULER) as sched, self.assertRaisesRegex(
            PublishRefused, "SIDEPLOT_AGENTIC_PUBLISH_ENABLED"
        ):
            self.publish(execute=True, environ=env)
        sched.assert_not_called()

    def test_missing_kill_switch_blocks_execution_before_scheduler(self):
        env = {"SIDEPLOT_MODE": "agentic"}
        with patch(SCHEDULER) as sched, self.assertRaisesRegex(
            PublishRefused, "SIDEPLOT_AGENTIC_PUBLISH_ENABLED"
        ):
            self.publish(execute=True, environ=env)
        sched.assert_not_called()

    def test_all_three_gates_pass_execution_to_the_scheduler(self):
        with patch(SCHEDULER) as sched:
            sched.return_value = {"status": "sentinel"}
            result = self.publish(execute=True, environ=GATES_ON)
        sched.assert_called_once()
        self.assertTrue(sched.call_args.kwargs["execute"])
        self.assertEqual(result["status"], "sentinel")


if __name__ == "__main__":
    unittest.main()

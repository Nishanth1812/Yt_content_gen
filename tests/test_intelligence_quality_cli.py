"""Focused offline tests for the hash-bound Phase 5 quality approval CLI.

The finished Sideplot upload assets are tiny fake files in a TemporaryDirectory.
No render, export, provider, token, OAuth, analytics, network or upload work is
performed anywhere in this module.
"""

import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from intelligence.contracts import QaReport
from intelligence.services.quality import MAX_VIDEO_REVISIONS, verify_quality_approval

from intelligence.quality_approval_cli import issue_approval, main

_SCORES = {
    "hook": 8,
    "story": 8,
    "pacing": 8,
    "visual": 8,
    "audio": 8,
    "originality": 8,
    "engagement": 8,
    "technical": 9,
}


def _qa_payload(**overrides):
    payload = {
        "schema_version": 1,
        "composition_version": "v001",
        "inspected_modalities": ["script", "visual", "audio"],
        "scores": dict(_SCORES),
        "issues": [],
        "hard_failures": [],
        "verdict": "pass",
    }
    payload.update(overrides)
    return payload


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class QualityApprovalCliTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.folder = self.root / "Video_1"
        self.folder.mkdir()
        self.assets = {
            "master.mp4": b"master-video-bytes-v1",
            "cover.jpg": b"cover-image-bytes-v1",
            "metadata.txt": "title=hello\ndescription=world\n".encode("utf-8"),
        }
        for name, data in self.assets.items():
            (self.folder / name).write_bytes(data)
        self.report = self.root / "qa_report.json"
        self.report.write_text(json.dumps(_qa_payload()), encoding="utf-8")
        self.gates = self.root / "gates.json"
        self.gates.write_text(json.dumps({"production_qa": "pass"}), encoding="utf-8")
        self.approval = self.root / "approvals" / "quality.json"

    def argv(self, *, folder=None, report=None, gates=None, approval=None, revisions=None):
        argv = [
            str(folder if folder is not None else self.folder),
            "--qa-report", str(report if report is not None else self.report),
            "--gates", str(gates if gates is not None else self.gates),
            "--approval", str(approval if approval is not None else self.approval),
        ]
        if revisions is not None:
            argv += ["--revisions", str(revisions)]
        return argv

    def assert_no_approval(self):
        self.assertFalse(self.approval.exists(), "approval must not be written on rejection")
        self.assertFalse(Path(str(self.approval) + ".lock").exists())
        self.assertFalse(
            self.approval.parent.exists(), "no output directory should be created on rejection"
        )

    # -- success + exact hash binding ------------------------------------

    def test_success_binds_all_three_finished_asset_hashes(self):
        self.assertEqual(main(self.argv()), 0)
        self.assertTrue(self.approval.is_file())
        record = json.loads(self.approval.read_text(encoding="utf-8"))
        self.assertEqual(record["schema"], "quality_approval/v1")
        self.assertEqual(record["status"], "approved")
        expected = {
            "master": _sha256(self.assets["master.mp4"]),
            "cover": _sha256(self.assets["cover.jpg"]),
            "metadata": _sha256(self.assets["metadata.txt"]),
        }
        self.assertEqual(record["artifact_hashes"], expected)
        # The exact verifier used by the Phase 6 publisher accepts the record.
        verify_quality_approval(self.approval, expected)
        # No report or approval is written inside the finished upload folder.
        self.assertEqual({p.name for p in self.folder.iterdir()}, set(self.assets))

    def test_approval_is_bound_to_actual_finished_bytes(self):
        self.assertEqual(main(self.argv()), 0)
        record = json.loads(self.approval.read_text(encoding="utf-8"))
        hashes = dict(record["artifact_hashes"])
        changed = b"master-video-bytes-v2"
        (self.folder / "master.mp4").write_bytes(changed)
        with self.assertRaisesRegex(ValueError, "stale"):
            verify_quality_approval(
                self.approval, {**hashes, "master": _sha256(changed)}
            )

    def test_revisions_are_forwarded_to_the_policy_decision(self):
        self.assertEqual(main(self.argv(revisions=1)), 0)
        self.assertTrue(self.approval.is_file())

    # -- never fabricate a verdict ---------------------------------------

    def test_non_pass_verdict_from_report_is_not_overridden(self):
        for verdict in ("revise", "reject", "insufficient_review"):
            with self.subTest(verdict=verdict):
                self.report.write_text(
                    json.dumps(_qa_payload(verdict=verdict)), encoding="utf-8"
                )
                approval = self.root / f"approval-{verdict}.json"
                self.assertNotEqual(main(self.argv(approval=approval)), 0)
                self.assertFalse(approval.exists())

    def test_hard_failures_are_refused(self):
        self.report.write_text(
            json.dumps(_qa_payload(hard_failures=["audio_clipped"])), encoding="utf-8"
        )
        self.assertNotEqual(main(self.argv()), 0)
        self.assert_no_approval()

    def test_low_creative_score_is_refused(self):
        scores = {name: 5 for name in _SCORES}
        self.report.write_text(json.dumps(_qa_payload(scores=scores)), encoding="utf-8")
        self.assertNotEqual(main(self.argv()), 0)
        self.assert_no_approval()

    # -- gates and blocking issues ---------------------------------------

    def test_failed_gate_is_refused(self):
        self.gates.write_text(json.dumps({"production_qa": "fail"}), encoding="utf-8")
        self.assertNotEqual(main(self.argv()), 0)
        self.assert_no_approval()

    def test_unmeasured_or_empty_gates_are_refused(self):
        cases = (
            {"production_qa": "skip"},
            {"production_qa": "unknown"},
            {},
            {"production_qa": "pass", "loudness": "not_run"},
        )
        for gates in cases:
            with self.subTest(gates=gates):
                self.gates.write_text(json.dumps(gates), encoding="utf-8")
                self.assertNotEqual(main(self.argv()), 0)
                self.assert_no_approval()

    def test_waived_gate_is_refused_without_explicit_report_waiver(self):
        self.gates.write_text(
            json.dumps({"production_qa": "pass", "audio.voice_drift": "waived"}),
            encoding="utf-8",
        )
        self.assertNotEqual(main(self.argv()), 0)
        self.assert_no_approval()

    def test_waived_gate_with_report_waiver_records_the_waiver(self):
        waiver = {
            "reason": "voice drift was not measured; operator accepted the risk",
            "authorization": "I approve the voice-drift waiver.",
        }
        self.report.write_text(
            json.dumps(_qa_payload(gate_waivers={"audio.voice_drift": waiver})),
            encoding="utf-8",
        )
        self.gates.write_text(
            json.dumps({"production_qa": "pass", "audio.voice_drift": "waived"}),
            encoding="utf-8",
        )
        self.assertEqual(main(self.argv()), 0)
        record = json.loads(self.approval.read_text(encoding="utf-8"))
        self.assertEqual(record["waivers"], {"audio.voice_drift": waiver})
        verify_quality_approval(
            self.approval,
            {
                "master": _sha256(self.assets["master.mp4"]),
                "cover": _sha256(self.assets["cover.jpg"]),
                "metadata": _sha256(self.assets["metadata.txt"]),
            },
        )

    def test_blocking_issue_is_refused(self):
        issue = {
            "severity": "blocking",
            "category": "visual",
            "observation": "face is distorted",
            "required_action": "re-render the scene",
            "owner_stage": "video_editor",
        }
        self.report.write_text(json.dumps(_qa_payload(issues=[issue])), encoding="utf-8")
        self.assertNotEqual(main(self.argv()), 0)
        self.assert_no_approval()

    def test_missing_modalities_and_incomplete_scores_are_refused(self):
        for label, payload in (
            ("modalities", _qa_payload(inspected_modalities=["script", "audio"])),
            ("scores", _qa_payload(scores={k: v for k, v in _SCORES.items() if k != "visual"})),
        ):
            with self.subTest(label=label):
                self.report.write_text(json.dumps(payload), encoding="utf-8")
                self.assertNotEqual(main(self.argv()), 0)
                self.assert_no_approval()

    # -- invalid inputs ---------------------------------------------------

    def test_missing_or_unreadable_inputs_are_refused(self):
        self.report.unlink()
        self.assertNotEqual(main(self.argv()), 0)
        self.assert_no_approval()
        self.report.write_text(json.dumps(_qa_payload()), encoding="utf-8")

        self.gates.unlink()
        self.assertNotEqual(main(self.argv()), 0)
        self.assert_no_approval()
        self.gates.write_text(json.dumps({"production_qa": "pass"}), encoding="utf-8")

        missing_folder = self.root / "NoSuchFolder"
        self.assertNotEqual(main(self.argv(folder=missing_folder)), 0)
        self.assert_no_approval()

    def test_malformed_qa_report_is_refused(self):
        for label, text in (
            ("bad json", "{not json"),
            ("unknown field", json.dumps(_qa_payload(surprise=1))),
            ("no verdict", json.dumps({k: v for k, v in _qa_payload().items() if k != "verdict"})),
        ):
            with self.subTest(label=label):
                self.report.write_text(text, encoding="utf-8")
                self.assertNotEqual(main(self.argv()), 0)
                self.assert_no_approval()

    def test_malformed_gates_are_refused(self):
        for label, text in (
            ("bad json", "{not json"),
            ("not a mapping", "[]"),
            ("non-string status", json.dumps({"production_qa": 1})),
        ):
            with self.subTest(label=label):
                self.gates.write_text(text, encoding="utf-8")
                self.assertNotEqual(main(self.argv()), 0)
                self.assert_no_approval()

    def test_missing_or_non_file_upload_asset_is_refused(self):
        for name in self.assets:
            with self.subTest(missing=name):
                target = self.folder / name
                saved = target.read_bytes()
                target.unlink()
                self.assertNotEqual(main(self.argv()), 0)
                self.assert_no_approval()
                target.write_bytes(saved)

        (self.folder / "cover.jpg").unlink()
        (self.folder / "cover.jpg").mkdir()
        self.assertNotEqual(main(self.argv()), 0)
        self.assert_no_approval()

    def test_approval_inside_finished_folder_or_at_folder_is_refused(self):
        inside = self.folder / "quality.json"
        self.assertNotEqual(main(self.argv(approval=inside)), 0)
        self.assertFalse(inside.exists())
        self.assertEqual({p.name for p in self.folder.iterdir()}, set(self.assets))

        self.assertNotEqual(main(self.argv(approval=self.folder)), 0)
        self.assert_no_approval()

    def test_revision_bounds_are_refused(self):
        for revisions in (-1, MAX_VIDEO_REVISIONS + 1):
            with self.subTest(revisions=revisions):
                self.assertNotEqual(main(self.argv(revisions=revisions)), 0)
                self.assert_no_approval()

    def test_existing_approval_is_not_overwritten(self):
        self.approval.parent.mkdir(parents=True)
        self.approval.write_text("keep me", encoding="utf-8")
        self.assertNotEqual(main(self.argv()), 0)
        self.assertEqual(self.approval.read_text(encoding="utf-8"), "keep me")

    def test_missing_required_argument_exits_nonzero(self):
        argv = [
            str(self.folder),
            "--qa-report", str(self.report),
            "--approval", str(self.approval),
        ]
        with self.assertRaises(SystemExit) as raised:
            main(argv)
        self.assertNotEqual(raised.exception.code, 0)
        self.assert_no_approval()

    # -- injectable seam --------------------------------------------------

    def test_issue_approval_accepts_injected_writer_and_hasher(self):
        seen = {}

        def fake_hasher(path: Path) -> str:
            seen.setdefault("hashed", []).append(path.name)
            return "a" * 64

        def fake_writer(report, gates, hashes, path, *, revisions=0):
            seen["report"] = report
            seen["gates"] = gates
            seen["hashes"] = hashes
            seen["path"] = path
            seen["revisions"] = revisions
            return Path(path), {"injected": True}

        out, record = issue_approval(
            qa_report=self.report,
            gates=self.gates,
            folder=self.folder,
            approval=self.approval,
            revisions=1,
            writer=fake_writer,
            hasher=fake_hasher,
        )

        self.assertEqual(out, Path(self.approval))
        self.assertEqual(record, {"injected": True})
        self.assertEqual(seen["revisions"], 1)
        self.assertEqual(seen["gates"], {"production_qa": "pass"})
        self.assertEqual(
            seen["hashes"],
            {"master": "a" * 64, "cover": "a" * 64, "metadata": "a" * 64},
        )
        self.assertEqual(
            sorted(seen["hashed"]), ["cover.jpg", "master.mp4", "metadata.txt"]
        )
        self.assertIsInstance(seen["report"], QaReport)
        self.assertEqual(seen["report"].verdict, "pass")


if __name__ == "__main__":
    unittest.main()

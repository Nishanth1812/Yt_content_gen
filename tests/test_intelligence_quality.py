import json
import tempfile
import unittest
from pathlib import Path

from pydantic import ValidationError

from intelligence.contracts import GateWaiver, QaReport, ReviewIssue
from intelligence.services.policy import PolicyViolation
from intelligence.services.quality import (
    MAX_VIDEO_REVISIONS,
    decide_quality,
    write_quality_approval,
    verify_quality_approval,
)


def qa_report(**changes):
    data = {
        "composition_version": "v001",
        "inspected_modalities": ["script", "visual", "audio"],
        "scores": {
            "hook": 8,
            "story": 8,
            "pacing": 8,
            "visual": 8,
            "audio": 8,
            "originality": 8,
            "engagement": 8,
            "technical": 9,
        },
        "verdict": "pass",
    }
    data.update(changes)
    return QaReport(**data)


class QualityGateTest(unittest.TestCase):
    def test_missing_visual_review_never_passes(self):
        report = qa_report(inspected_modalities=["script", "audio"])
        result = decide_quality(report, {"production_qa": "pass"})
        self.assertEqual(result.status, "insufficient_review")

    def test_common_modality_names_are_recognized(self):
        report = qa_report(inspected_modalities=["transcript", "video", "audio_metadata"])
        self.assertEqual(decide_quality(report, {"production_qa": "pass"}).status, "approved")

    def test_deterministic_failure_blocks_agent_pass(self):
        result = decide_quality(
            qa_report(), {"production_qa": "pass", "rights": "fail"}
        )
        self.assertEqual(result.status, "held_quality")

    def test_unmeasured_deterministic_gate_holds(self):
        result = decide_quality(qa_report(), {"production_qa": "not_measured"})
        self.assertEqual(result.status, "insufficient_review")

    def test_weighted_score_and_hard_failures_gate_approval(self):
        self.assertEqual(decide_quality(qa_report(), {"production_qa": "pass"}).status, "approved")
        low_hook = qa_report(scores={**qa_report().scores, "hook": 5})
        self.assertEqual(decide_quality(low_hook, {"production_qa": "pass"}).status, "held_quality")
        hard_fail = qa_report(hard_failures=["caption timing invalid"])
        self.assertEqual(decide_quality(hard_fail, {"production_qa": "pass"}).status, "held_quality")

    def test_approval_is_bound_to_all_input_hashes_and_is_immutable(self):
        hashes = {"script": "a" * 64, "composition": "b" * 64, "assets": "c" * 64}
        with tempfile.TemporaryDirectory() as folder:
            path, _ = write_quality_approval(
                qa_report(), {"production_qa": "pass"}, hashes, Path(folder) / "quality.json"
            )
            verify_quality_approval(path, hashes)
            with self.assertRaisesRegex(ValueError, "changed"):
                verify_quality_approval(path, {**hashes, "composition": "d" * 64})
            with self.assertRaises(FileExistsError):
                write_quality_approval(
                    qa_report(), {"production_qa": "pass"}, hashes, path
                )

    def test_tampered_approval_record_is_rejected(self):
        hashes = {"script": "a" * 64, "composition": "b" * 64}
        with tempfile.TemporaryDirectory() as folder:
            path, _ = write_quality_approval(
                qa_report(), {"production_qa": "pass"}, hashes, Path(folder) / "quality.json"
            )
            record = json.loads(path.read_text(encoding="utf-8"))
            record["score"] = 100
            path.write_text(json.dumps(record), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "modified"):
                verify_quality_approval(path, hashes)

    def test_blocking_issue_blocks_approval_even_with_pass_verdict(self):
        issue = ReviewIssue(
            severity="blocking",
            category="caption_sync",
            observation="captions drift 400 ms behind narration",
            required_action="retime captions to measured word timings",
            owner_stage="video_editor",
        )
        report = qa_report(issues=[issue])
        self.assertEqual(decide_quality(report, {"production_qa": "pass"}).status, "held_quality")
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(PolicyViolation):
                write_quality_approval(
                    report,
                    {"production_qa": "pass"},
                    {"composition": "b" * 64},
                    Path(folder) / "quality.json",
                )

    def test_non_blocking_issues_do_not_hold_approval(self):
        issue = ReviewIssue(
            severity="major",
            category="pacing",
            observation="middle scene lingers",
            required_action="trim two beats",
            owner_stage="video_editor",
        )
        self.assertEqual(
            decide_quality(qa_report(issues=[issue]), {"production_qa": "pass"}).status,
            "approved",
        )

    def test_video_revision_limit_is_two(self):
        self.assertEqual(MAX_VIDEO_REVISIONS, 2)
        self.assertEqual(decide_quality(qa_report(), {"production_qa": "pass"}, revisions=3).status, "revision_limit")

    # -- explicit, user-approved gate waivers ------------------------------

    def _waiver(self, reason="voice drift was not measured; operator accepted the risk"):
        return {
            "reason": reason,
            "authorization": "I approve the voice-drift waiver.",
        }

    def test_waived_gate_with_explicit_report_waiver_is_approved(self):
        report = qa_report(gate_waivers={"audio.voice_drift": self._waiver()})
        result = decide_quality(
            report, {"production_qa": "pass", "audio.voice_drift": "waived"}
        )
        self.assertEqual(result.status, "approved")

    def test_waived_gate_without_report_waiver_is_not_measured(self):
        result = decide_quality(
            qa_report(), {"production_qa": "pass", "audio.voice_drift": "waived"}
        )
        self.assertEqual(result.status, "insufficient_review")
        self.assertIn("audio.voice_drift", result.reason)

    def test_waiver_does_not_excuse_other_unmeasured_gates(self):
        report = qa_report(gate_waivers={"audio.voice_drift": self._waiver()})
        result = decide_quality(
            report,
            {
                "production_qa": "pass",
                "audio.voice_drift": "waived",
                "rights": "not_measured",
            },
        )
        self.assertEqual(result.status, "insufficient_review")
        self.assertIn("rights", result.reason)

    def test_waiver_does_not_excuse_failed_gates(self):
        report = qa_report(gate_waivers={"audio.voice_drift": self._waiver()})
        result = decide_quality(
            report,
            {"production_qa": "pass", "audio.voice_drift": "waived", "rights": "fail"},
        )
        self.assertEqual(result.status, "held_quality")
        self.assertIn("rights", result.reason)

    def test_waiver_reason_and_authorization_must_be_non_empty(self):
        with self.assertRaises(ValidationError):
            GateWaiver(reason="   ", authorization="I approve the voice-drift waiver.")
        with self.assertRaises(ValidationError):
            GateWaiver(reason="unmeasured", authorization="   ")

    def test_waiver_is_recorded_in_hash_bound_approval_evidence(self):
        hashes = {"master": "a" * 64}
        gates = {"production_qa": "pass", "audio.voice_drift": "waived"}
        with tempfile.TemporaryDirectory() as folder:
            path, record = write_quality_approval(
                qa_report(gate_waivers={"audio.voice_drift": self._waiver()}),
                gates,
                hashes,
                Path(folder) / "quality.json",
            )
            self.assertEqual(record["waivers"], {"audio.voice_drift": self._waiver()})
            verify_quality_approval(path, hashes)
            with open(path, encoding="utf-8") as handle:
                on_disk = json.load(handle)
            self.assertEqual(on_disk["waivers"], record["waivers"])

            _, changed = write_quality_approval(
                qa_report(
                    gate_waivers={
                        "audio.voice_drift": {
                            "reason": "a different reason",
                            "authorization": "a different authorization",
                        }
                    }
                ),
                gates,
                hashes,
                Path(folder) / "quality-changed.json",
            )
            self.assertNotEqual(record["qa_report_hash"], changed["qa_report_hash"])


if __name__ == "__main__":
    unittest.main()

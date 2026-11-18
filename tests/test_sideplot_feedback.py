"""The analytics-informed planning loop: cues in, plan annotations out.

The rules under test are the safety rules: the plan is never rewritten, a weak
or disagreeing sample prescribes nothing, and a missing report still produces a
usable plan with an explicit "no analytics" record.
"""

import json
import unittest
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory

from pipeline.sideplot_feedback import (
    annotate_plan,
    main,
    per_video_feedback,
    planning_cues,
    unavailable,
)
from pipeline.sideplot_planner import ScriptPlan, plan_script

SCRIPT = """This sound has been broadcasting from Russia for decades.

Twenty-four hours a day, the same strange signal repeats on 4625 kilohertz.

But every once in a while someone starts talking.

Some listeners believe it is linked to a nuclear early warning system.

The signal is still active today.
"""


def _report(curves, *, refreshed="2026-11-13"):
    """A local analytics report in the shape the refresh writes."""
    targets = (0.10, 0.50, 0.90)
    videos = []
    for index, relative in enumerate(curves):
        videos.append({
            "videoId": f"private-id-{index}",
            "title": f"private title {index}",
            "views": 1500 + index,
            "ageDaysAtAsOf": 40 + index,
            "publishedAt": "2026-10-01",
            "retentionRefreshedAt": refreshed,
            "retentionCurve": [
                {"elapsedVideoTimeRatio": target,
                 "relativeRetentionPerformance": value,
                 "audienceWatchRatio": 1.0}
                for target, value in zip(targets, relative)
            ],
        })
    return {
        "asOfDate": "2026-11-13",
        "analyticsStartDate": "2026-10-01",
        "retentionRefresh": {
            "refreshedAt": refreshed,
            "selection": "published 28-365 days before snapshot; at least 500 lifetime views",
        },
        "videos": videos,
    }


def _write(folder: str, report) -> Path:
    path = Path(folder) / "report.json"
    path.write_text(json.dumps(report), encoding="utf-8")
    return path


def _plan_with_scenes(scenes) -> ScriptPlan:
    """A plan with exact durations, so a cue is tested without estimation noise."""
    from pipeline.sideplot_planner import ScenePlan

    return ScriptPlan(
        content_id="fixture",
        topic="UVB-76",
        series="internet_sideplot",
        target_duration=sum(duration for _text, _purpose, duration in scenes),
        scenes=tuple(
            ScenePlan(
                scene_id=f"scene_{index + 1:02d}",
                narration=text,
                purpose=purpose,
                estimated_duration=duration,
            )
            for index, (text, purpose, duration) in enumerate(scenes)
        ),
    )


class CueTests(unittest.TestCase):
    def test_a_supported_sample_names_the_segment_and_its_provenance(self):
        with TemporaryDirectory() as folder:
            path = _write(folder, _report([(0.72, 0.65, 0.28)] * 6))
            cues = planning_cues(path, today=date(2026, 11, 13))

        self.assertTrue(cues.usable)
        self.assertEqual(cues.confidence, "usable")
        self.assertEqual(cues.evidence.weakest, "90%")
        self.assertIn("6 videos", cues.guidance)
        self.assertIn("bring the reveal forward", cues.guidance)
        self.assertEqual(cues.warnings, (), "no plan was supplied, so nothing is prescribed")

    def test_a_disagreeing_sample_prescribes_nothing(self):
        # Two videos each: opening weakest, middle weakest, ending weakest. The
        # medians still produce a ranking, but no segment wins a majority, so a
        # structural cue would be noise.
        curves = [(0.28, 0.65, 0.72)] * 2 + [(0.72, 0.50, 0.65)] * 2 + [(0.72, 0.65, 0.28)] * 2
        with TemporaryDirectory() as folder:
            path = _write(folder, _report(curves))
            cues = planning_cues(path, today=date(2026, 11, 13), plan=plan_script(SCRIPT, topic="UVB-76"))
            evidence = cues.evidence

        self.assertEqual(evidence.status, "ready")
        self.assertFalse(cues.usable)
        self.assertEqual(evidence.confidence, "thin")
        self.assertLess(evidence.agreement, 0.5)
        self.assertIn("cannot separate a pattern from noise", cues.guidance)
        self.assertEqual(cues.warnings, ())

    def test_a_missing_report_falls_back_without_failing(self):
        with TemporaryDirectory() as folder:
            cues = planning_cues(Path(folder) / "absent.json")

        self.assertFalse(cues.usable)
        self.assertEqual(cues.confidence, "none")
        self.assertIn("No readable local", cues.guidance)
        self.assertEqual(cues.warnings, ())

    def test_unavailable_cues_are_explicit(self):
        cues = unavailable("analytics disabled for this run")
        self.assertFalse(cues.usable)
        self.assertEqual(cues.guidance, "analytics disabled for this run")
        self.assertEqual(cues.to_dict()["evidence"]["status"], "no_report")


class AnnotatePlanTests(unittest.TestCase):
    def test_the_plan_records_its_evidence_and_caveats(self):
        plan = plan_script(SCRIPT, topic="UVB-76")
        with TemporaryDirectory() as folder:
            path = _write(folder, _report([(0.72, 0.65, 0.28)] * 6))
            annotated = annotate_plan(plan, report_path=path, today=date(2026, 11, 13))

        analytics = annotated.retention["analytics"]
        self.assertEqual(analytics["status"], "ready")
        self.assertEqual(analytics["sample_size"], 6)
        self.assertEqual(analytics["age_window"], [28, 365])
        self.assertTrue(analytics["caveats"])
        self.assertNotIn("private", json.dumps(annotated.to_dict()))
        self.assertEqual(plan.retention.get("analytics"), None, "the input plan is untouched")
        self.assertEqual(
            [scene.narration for scene in annotated.scenes],
            [scene.narration for scene in plan.scenes],
        )

    def test_a_long_hook_is_flagged_against_the_first_segment_cue(self):
        plan = _plan_with_scenes(
            [("A long opening line that runs past the hook window.", "hook", 3.6),
             ("The signal repeats on 4625 kilohertz.", "setup", 2.0)]
        )
        with TemporaryDirectory() as folder:
            path = _write(folder, _report([(0.28, 0.65, 0.72)] * 6))
            annotated = annotate_plan(plan, report_path=path, today=date(2026, 11, 13))

        self.assertTrue(any("hook window" in message for message in annotated.warnings))
        self.assertTrue(any("Retention cue" in message for message in annotated.warnings))
        self.assertEqual(
            [scene.narration for scene in annotated.scenes],
            [scene.narration for scene in plan.scenes],
        )

    def test_a_short_hook_is_left_alone(self):
        plan = _plan_with_scenes(
            [("Someone starts talking.", "hook", 1.6),
             ("The signal repeats on 4625 kilohertz.", "setup", 2.0)]
        )
        with TemporaryDirectory() as folder:
            path = _write(folder, _report([(0.28, 0.65, 0.72)] * 6))
            annotated = annotate_plan(plan, report_path=path, today=date(2026, 11, 13))

        self.assertEqual(annotated.warnings, ())

    def test_a_mid_video_cue_reports_long_setup_without_changing_it(self):
        plan = _plan_with_scenes(
            [("A signal repeats.", "hook", 1.4),
             ("It has run for decades.", "setup", 1.4),
             ("Nobody logged it.", "setup", 1.4),
             ("Then someone answered.", "turn", 1.4),
             ("The reply named the technician.", "payoff", 1.4)]
        )
        with TemporaryDirectory() as folder:
            path = _write(folder, _report([(0.72, 0.28, 0.65)] * 6))
            annotated = annotate_plan(plan, report_path=path, today=date(2026, 11, 13))

        self.assertTrue(any("shots run before the first turn" in message for message in annotated.warnings))
        self.assertEqual(
            [scene.narration for scene in annotated.scenes],
            [scene.narration for scene in plan.scenes],
        )

    def test_no_analytics_means_no_analytics_warning(self):
        plan = plan_script(SCRIPT, topic="UVB-76")
        before = len(plan.warnings)
        with TemporaryDirectory() as folder:
            annotated = annotate_plan(plan, report_path=Path(folder) / "absent.json")

        self.assertEqual(len(annotated.warnings), before)
        self.assertEqual(annotated.retention["analytics"]["status"], "no_report")

    def test_the_annotated_plan_still_serialises_for_the_artifacts(self):
        plan = plan_script(SCRIPT, topic="UVB-76")
        with TemporaryDirectory() as folder:
            path = _write(folder, _report([(0.72, 0.65, 0.28)] * 6))
            annotated = annotate_plan(plan, report_path=path, today=date(2026, 11, 13))

        payload = annotated.to_dict()
        json.dumps(payload)
        self.assertIn("analytics", payload["retention"])


class PerVideoFeedbackTests(unittest.TestCase):
    """The per-video path is reachable from the existing feedback CLI."""

    @staticmethod
    def _video_reports():
        return {
            "asOfDate": "2026-11-13",
            "retentionRefresh": {"refreshedAt": "2026-11-13"},
            "videos": [
                {"videoId": "v1", "title": "private title", "publishedAt": "2026-10-01",
                 "ageDaysAtAsOf": 43, "views": 12000, "shares": 340, "averageViewPercentage": 42.0},
                {"videoId": "v2", "title": "another private title", "publishedAt": "2026-10-02",
                 "ageDaysAtAsOf": 42, "views": 800, "shares": 12, "averageViewPercentage": 30.0},
            ],
        }

    def test_cli_prints_provenance_and_unavailable_signals_without_titles(self):
        from contextlib import redirect_stdout
        from io import StringIO

        state = {"version": 1, "videos": {"f": {
            "video_id": "v1", "status": "completed", "publish_at": "2026-11-01T10:00:00+00:00"
        }}}
        with TemporaryDirectory() as folder:
            report_path = _write(folder, self._video_reports())
            state_path = Path(folder) / "state.json"
            state_path.write_text(json.dumps(state), encoding="utf-8")
            output = StringIO()
            with redirect_stdout(output):
                result = main(["--report", str(report_path), "--state-file", str(state_path)])

        text = output.getvalue()
        self.assertEqual(result, 0)
        self.assertIn("Per-video feedback", text)
        self.assertIn("video v1", text)
        self.assertIn("12,000 views", text)
        self.assertIn("completion_rate: unavailable", text)
        self.assertIn("instagram_metrics: unavailable", text)
        self.assertIn("Sideplot schedule: completed", text)
        self.assertNotIn("private title", text)

    def test_video_id_filter_and_missing_report(self):
        with TemporaryDirectory() as folder:
            report_path = _write(folder, self._video_reports())
            items = per_video_feedback(
                report_path, video_id="v2", state_file=Path(folder) / "absent.json",
                today=date(2026, 11, 13),
            )
            missing = per_video_feedback(Path(folder) / "absent.json")

        self.assertEqual([item.video_id for item in items], ["v2"])
        self.assertIn("no matching Sideplot schedule record", items[0].publication)
        self.assertEqual(missing, ())

    def test_list_shaped_state_file_is_flagged_instead_of_no_match(self):
        with TemporaryDirectory() as folder:
            report_path = _write(folder, self._video_reports())
            state_path = Path(folder) / "state.json"
            state_path.write_text(json.dumps({"videos": []}), encoding="utf-8")
            items = per_video_feedback(
                report_path, state_file=state_path, today=date(2026, 11, 13)
            )

        self.assertTrue(items)
        for item in items:
            self.assertIn("not a JSON object", item.publication)
            self.assertNotIn("no matching", item.publication)

    def test_unreadable_or_malformed_state_is_unusable_not_a_missing_match(self):
        with TemporaryDirectory() as folder:
            report_path = _write(folder, self._video_reports())
            cases = {
                "malformed.json": ("{not json", "not valid JSON"),
                "null.json": ("null", "not a JSON object"),
                "videos_null.json": (json.dumps({"version": 1, "videos": None}), "not a JSON object"),
                "bad_record.json": (json.dumps({"version": 1, "videos": {"f": "broken"}}), "malformed video record"),
            }
            for name, (text, reason) in cases.items():
                state_path = Path(folder) / name
                state_path.write_text(text, encoding="utf-8")
                for item in per_video_feedback(report_path, state_file=state_path, today=date(2026, 11, 13)):
                    self.assertIn(reason, item.publication)
                    self.assertIn("publication not confirmed", item.publication)
                    self.assertNotIn("no matching", item.publication)

            # A state file that exists but cannot be read is not an absent one.
            unreadable = Path(folder) / "a_directory"
            unreadable.mkdir()
            for item in per_video_feedback(report_path, state_file=unreadable, today=date(2026, 11, 13)):
                self.assertIn("could not be read", item.publication)
                self.assertIn("publication not confirmed", item.publication)
                self.assertNotIn("no matching", item.publication)

    def test_missing_and_empty_state_still_report_no_matching_record(self):
        with TemporaryDirectory() as folder:
            report_path = _write(folder, self._video_reports())
            empty = Path(folder) / "state.json"
            empty.write_text(json.dumps({"version": 1, "videos": {}}), encoding="utf-8")
            for state_path in (Path(folder) / "absent.json", empty):
                for item in per_video_feedback(report_path, state_file=state_path, today=date(2026, 11, 13)):
                    self.assertIn("no matching Sideplot schedule record", item.publication)

    def test_a_failed_refresh_reports_the_reason_and_stops(self):
        from contextlib import redirect_stdout
        from io import StringIO
        from unittest.mock import patch

        output = StringIO()
        with patch(
            "pipeline.sideplot_feedback.refresh_planning_report",
            side_effect=ValueError("No local Sideplot Analytics report found"),
        ), redirect_stdout(output):
            result = main(["--refresh"])

        self.assertEqual(result, 1)
        self.assertIn("no report was updated", output.getvalue())
        self.assertIn("No local Sideplot Analytics report found", output.getvalue())


if __name__ == "__main__":
    unittest.main()
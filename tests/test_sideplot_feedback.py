"""The analytics-informed planning loop: cues in, plan annotations out.

The rules under test are the safety rules: the plan is never rewritten, a weak
or disagreeing sample prescribes nothing, and a missing report still produces a
usable plan with an explicit "no analytics" record.
"""

import json
import os
import unittest
from contextlib import ExitStack
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from pipeline.sideplot_feedback import (
    analytics_block,
    annotate_plan,
    main,
    per_video_feedback,
    planning_cues,
    record_analytics,
    unavailable,
)
from pipeline.sideplot_planner import ScriptPlan, plan_script
from pipeline.sideplot_runner import run_sideplot


def _fake_ffmpeg(argv, *args, **kwargs):
    """Stand-in for the ffmpeg runner: every command's output is its last argument."""
    Path(argv[-1]).write_bytes(b"fake-mp4")


def _fake_cover_frame(package, visuals, duration, work, **kwargs):
    """Stand-in for the cover extractor: writes the cover the upload ships, so QA can bind it."""
    (Path(work) / "cover.jpg").write_bytes(b"\xff\xd8fake-cover")
    return {"source": "visual.mp4", "frame_time": 0.5, "text": ""}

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


class WorkingReportAnalyticsTests(unittest.TestCase):
    """The build report records real availability, provenance and advice only."""

    def test_block_is_sanitized_and_carries_source_date_confidence_and_guidance(self):
        with TemporaryDirectory() as folder:
            path = _write(folder, _report([(0.72, 0.65, 0.28)] * 6))
            cues = planning_cues(path, today=date(2026, 11, 13))
        block = analytics_block(cues, source="sideplot_report.json")

        self.assertTrue(block["available"])
        self.assertTrue(block["usable"])
        self.assertTrue(block["advisory_only"])
        self.assertEqual(block["source"], "sideplot_report.json")
        self.assertEqual(block["source_date"], "2026-11-13")
        self.assertEqual(block["curves_refreshed_at"], "2026-11-13")
        self.assertEqual(block["confidence"], "usable")
        self.assertIn("bring the reveal forward", block["guidance"])
        payload = json.dumps(block)
        self.assertNotIn("private", payload)
        self.assertNotIn("UCVN", payload)

    def test_thin_sample_is_available_but_prescribes_nothing(self):
        curves = [(0.28, 0.65, 0.72)] * 2 + [(0.72, 0.50, 0.65)] * 2 + [(0.72, 0.65, 0.28)] * 2
        with TemporaryDirectory() as folder:
            path = _write(folder, _report(curves))
            cues = planning_cues(path, today=date(2026, 11, 13))
        block = analytics_block(cues)

        self.assertTrue(block["available"])
        self.assertFalse(block["usable"])
        self.assertEqual(block["confidence"], "thin")
        self.assertIn("cannot separate a pattern from noise", block["guidance"])
        self.assertNotIn("bring the reveal forward", block["guidance"])

    def test_unavailable_block_reports_real_availability(self):
        block = analytics_block(unavailable("offline", status="disabled"))
        self.assertFalse(block["available"])
        self.assertFalse(block["usable"])
        self.assertEqual(block["status"], "disabled")
        self.assertEqual(block["guidance"], "offline")

    def test_record_augments_the_build_report_only_once(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "build_report.json"
            path.write_text(json.dumps({"status": "READY_FOR_REVIEW", "qa": "passed"}), encoding="utf-8")
            cues = unavailable("offline")
            self.assertEqual(record_analytics(cues, folder, source="sideplot_report.json"), path)
            self.assertIsNone(record_analytics(cues, folder), "no duplicative write")
            stored = json.loads(path.read_text(encoding="utf-8"))

        self.assertEqual(stored["status"], "READY_FOR_REVIEW")
        self.assertEqual(stored["qa"], "passed")
        self.assertFalse(stored["analytics"]["available"])
        self.assertEqual(stored["analytics"]["source"], "sideplot_report.json")
        json.dumps(stored, allow_nan=False)

    def test_record_is_a_noop_without_a_build_report(self):
        with TemporaryDirectory() as folder:
            self.assertIsNone(record_analytics(unavailable("offline"), folder))


class DirectRunnerAnalyticsTests(unittest.TestCase):
    """The runner writes sanitized evidence on every call path, not just the CLI."""

    @staticmethod
    def _drive(tmp_path, cues, *, scene_seconds=(8.0, 8.0), cta=False):
        tmp_path.mkdir(parents=True, exist_ok=True)
        package_file = tmp_path / "package.json"
        package = {
            "schema_version": 1,
            "content_id": "analytics_direct",
            "series": "internet_sideplot",
            "topic": "A strange signal",
            "platforms": ["youtube_shorts"],
            "target_duration": sum(scene_seconds),
            "format": {"resolution": "1080x1920", "fps": 30},
            "assets": [],
            "scenes": [
                {"id": f"s{i}", "narration": "A door opened.", "visual_asset_id": "v", "duration_hint": seconds}
                for i, seconds in enumerate(scene_seconds)
            ],
            "captions": {"timing": "narration"},
            "metadata": {"youtube_description": "A story.", "instagram_caption": "A story."},
        }
        if cta:  # the sign-off card is off by default; only an opted-in package can hit the duration ceiling
            package["branding"] = {"cta_enabled": True}
        package_file.write_text(json.dumps(package), encoding="utf-8")
        package["_package_path"] = str(package_file)
        probe = {
            "width": 1080, "height": 1920, "fps": 30.0,
            "video_duration_seconds": 22.0, "video_frames": 660,
            "video_codec": "h264", "audio_codec": "aac", "audio_present": True,
            "duration_seconds": 22.0,
        }
        qa_payload = {
            "summary": {"status": "PASS", "production_qa_status": "passed", "caption_timing": "narration"},
            "errors": [], "warnings": [], "production_qa": {"passed": True, "failures": []},
        }
        with ExitStack() as stack:
            stack.enter_context(patch("pipeline.sideplot_runner.load_package", return_value=package))
            stack.enter_context(patch("pipeline.sideplot_runner.shutil.which", return_value="/usr/bin/tool"))
            stack.enter_context(patch("pipeline.sideplot_runner.sideplot_tts_provider", return_value=""))
            stack.enter_context(patch.dict(os.environ, {"ELEVENLABS_API_KEY": "test-key"}, clear=False))
            stack.enter_context(patch("pipeline.sideplot_runner.file_hash", return_value="test-fingerprint"))
            stack.enter_context(patch("pipeline.sideplot_runner.acquire_assets", return_value=({}, [])))
            def fake_narration(package, destination, *, force):
                destination.mkdir(parents=True, exist_ok=True)
                segments = []
                for i, seconds in enumerate(scene_seconds):
                    path = destination / f"voice_{i}.wav"
                    path.write_bytes(b"voice audio")
                    segments.append((path, seconds))
                return segments, 1
            def fake_visuals(package, scenes, assets, scratch, duration):
                path = scratch / "visual.mp4"
                path.write_bytes(b"visual bytes")
                return path
            def fake_mix(package, scenes, assets, duration, output, narration):
                output.write_bytes(b"mix bytes")
                narration.write_bytes(b"narration bytes")
            stack.enter_context(patch("pipeline.sideplot_runner._generate_narration", side_effect=fake_narration))
            stack.enter_context(patch("pipeline.sideplot_runner._render_visuals", side_effect=fake_visuals))
            stack.enter_context(patch("pipeline.sideplot_runner._mix_audio", side_effect=fake_mix))
            stack.enter_context(patch(
                "pipeline.sideplot_runner._caption_events",
                return_value=([("A door opened.", 0.0, 2.0)], "narration"),
            ))
            stack.enter_context(patch("pipeline.sideplot_runner._write_ass", return_value=None))
            stack.enter_context(patch("pipeline.sideplot_runner._run", side_effect=_fake_ffmpeg))
            stack.enter_context(patch("pipeline.sideplot_runner._cover_frame", side_effect=_fake_cover_frame))
            stack.enter_context(patch("pipeline.sideplot_runner._write_cut_review", return_value=None))
            stack.enter_context(patch("pipeline.sideplot_runner.probe_media", return_value=probe))
            stack.enter_context(patch("pipeline.sideplot_runner._quality_report", return_value=([], qa_payload)))
            refresh = stack.enter_context(patch(
                "pipeline.sideplot_feedback.refresh_planning_report",
                side_effect=AssertionError("analytics refresh must not run by default"),
            ))
            output = run_sideplot(package_file, output_root=tmp_path / "out", cues=cues)
        return output, package_file, refresh

    def test_direct_run_records_sanitized_evidence_without_network_or_fingerprint_change(self):
        with TemporaryDirectory() as folder:
            source = _write(folder, _report([(0.72, 0.65, 0.28)] * 6))
            cues = planning_cues(source, today=date(2026, 11, 13))
            output, package_file, refresh = self._drive(Path(folder) / "run", cues)

            report = json.loads((output / "build_report.json").read_text(encoding="utf-8"))
            block = report["analytics"]
            self.assertTrue(block["available"])
            self.assertTrue(block["usable"])
            self.assertTrue(block["advisory_only"])
            self.assertEqual(block["source_date"], "2026-11-13")
            self.assertIn("bring the reveal forward", block["guidance"])
            self.assertNotIn("private", json.dumps(block))
            refresh.assert_not_called()
            qa_report = json.loads((output / "qa_report.json").read_text(encoding="utf-8"))
            self.assertEqual(qa_report["summary"]["caption_timing"], "narration", "measured caption source is preserved")
            self.assertEqual(report["qa"], "passed")

            manifest = json.loads((output / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["package_sha256"], "test-fingerprint")
            self.assertNotIn("analytics", json.loads(package_file.read_text(encoding="utf-8")))
            self.assertNotIn("analytics", manifest)

    def test_near_25s_edit_omits_the_cta_and_says_why_without_touching_narration(self):
        with TemporaryDirectory() as folder:
            output, _package, _refresh = self._drive(
                Path(folder) / "run", unavailable("offline"), scene_seconds=(23.5,), cta=True
            )
            report = json.loads((output / "build_report.json").read_text(encoding="utf-8"))
            self.assertNotIn("cta", report)
            self.assertTrue(any("CTA omitted" in warning for warning in report["warnings"]))
            edit = json.loads((output / "edl.json").read_text(encoding="utf-8"))
            self.assertEqual(edit["duration_seconds"], 23.5, "narration timing must not be shortened for a CTA")

    def test_unreadable_local_report_degrades_without_failing_the_build(self):
        with TemporaryDirectory() as folder:
            with patch(
                "pipeline.sideplot_feedback.planning_cues",
                side_effect=OSError("local report unreadable"),
            ):
                output, _package, _refresh = self._drive(Path(folder) / "run", None)

            block = json.loads((output / "build_report.json").read_text(encoding="utf-8"))["analytics"]
            self.assertFalse(block["available"])
            self.assertEqual(block["status"], "unavailable")
            self.assertIn("local report unreadable", block["guidance"])


if __name__ == "__main__":
    unittest.main()
import json
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import date, timedelta
from io import StringIO
from unittest.mock import Mock, patch

from backend.youtube_analytics import (
    EXPECTED_SIDEPLOT_CHANNEL_ID,
    EXPECTED_SIDEPLOT_CHANNEL_TITLE,
    build_report,
    channel_identity_status,
    fetch_report,
    latest_dated_report,
    planning_guidance,
    refresh_planning_report,
    refresh_retention_curves,
    retention_evidence,
    select_sideplot_dated_report,
    video_feedback,
)


class AnalyticsReportTests(unittest.TestCase):
    def test_script_cli_shows_guidance_before_building(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        from pipeline.sideplot import main

        output = StringIO()
        with patch("pipeline.sideplot.planning_cues", return_value=SimpleNamespace(guidance="Use the opening as a review point.")) as cues, \
             patch("pipeline.sideplot.refresh_planning_report", return_value={"withCurves": 6, "requested": 8}) as refresh, \
             patch("pipeline.sideplot.build_from_script", return_value=SimpleNamespace(
                 package_path="package.json", output_dir="work", research={"warnings": []}
             )) as build, redirect_stdout(output):
            result = main(["--script", "draft.txt", "--dry-run", "--refresh-analytics"])

        self.assertEqual(result, 0)
        self.assertLess(output.getvalue().index("analytics:"), output.getvalue().index("planning:"))
        self.assertLess(output.getvalue().index("planning:"), output.getvalue().index("package:"))
        refresh.assert_called_once()
        cues.assert_called_once()
        build.assert_called_once()
        self.assertIs(build.call_args.kwargs["cues"], cues.return_value)

    def test_script_refreshes_analytics_by_default_before_building(self):
        from types import SimpleNamespace
        from pipeline.sideplot import main

        output = StringIO()
        with patch("pipeline.sideplot.planning_cues", return_value=SimpleNamespace(guidance="Use the opening as a review point.")) as cues, \
             patch("pipeline.sideplot.refresh_planning_report", return_value={"withCurves": 6, "requested": 8}) as refresh, \
             patch("pipeline.sideplot.build_from_script", return_value=SimpleNamespace(
                 package_path="package.json", output_dir="work", research={"warnings": []}
             )) as build, redirect_stdout(output):
            result = main(["--script", "draft.txt", "--dry-run"])

        self.assertEqual(result, 0)
        refresh.assert_called_once()
        cues.assert_called_once()
        build.assert_called_once()
        text = output.getvalue()
        self.assertLess(text.index("analytics:"), text.index("planning:"))
        self.assertLess(text.index("planning:"), text.index("package:"))
        self.assertIs(build.call_args.kwargs["cues"], cues.return_value)

    def test_package_refreshes_analytics_by_default_before_rendering(self):
        from types import SimpleNamespace
        from pipeline.sideplot import main

        output = StringIO()
        with patch("pipeline.sideplot.planning_cues", return_value=SimpleNamespace(guidance="Use the opening as a review point.")) as cues, \
             patch("pipeline.sideplot.refresh_planning_report", return_value={"withCurves": 6, "requested": 8}) as refresh, \
             patch("pipeline.sideplot.run_sideplot", return_value="work") as run, \
             patch("pipeline.sideplot.publish_upload", return_value="upload"), \
             patch("pipeline.sideplot._require_export_lane_gates"), redirect_stdout(output):
            result = main(["--package", "package.json", "--resume", "20260101_000000_000001"])

        self.assertEqual(result, 0)
        refresh.assert_called_once()
        text = output.getvalue()
        self.assertLess(text.index("analytics:"), text.index("planning:"))
        run.assert_called_once()
        self.assertIs(run.call_args.kwargs["cues"], cues.return_value)
        self.assertNotIn("--refresh-analytics requires --script", text)

    def test_package_accepts_legacy_refresh_flag(self):
        from types import SimpleNamespace
        from pipeline.sideplot import main

        output = StringIO()
        with patch("pipeline.sideplot.planning_cues", return_value=SimpleNamespace(guidance="Use the opening as a review point.")), \
             patch("pipeline.sideplot.refresh_planning_report", return_value={"withCurves": 6, "requested": 8}) as refresh, \
             patch("pipeline.sideplot.run_sideplot", return_value="work"), \
             patch("pipeline.sideplot.publish_upload", return_value="upload"), \
             patch("pipeline.sideplot._require_export_lane_gates"), redirect_stdout(output):
            result = main(["--package", "package.json", "--refresh-analytics"])

        self.assertEqual(result, 0)
        refresh.assert_called_once()

    def test_refresh_failure_blocks_package_work(self):
        from types import SimpleNamespace
        from pipeline.sideplot import main

        output = StringIO()
        errors = StringIO()
        with patch("pipeline.sideplot.planning_cues", return_value=SimpleNamespace(guidance="cached guidance")) as cues, \
             patch("pipeline.sideplot.refresh_planning_report", side_effect=RuntimeError("offline")), \
             patch("pipeline.sideplot.run_sideplot", return_value="work") as run, \
             redirect_stdout(output), redirect_stderr(errors):
            result = main(["--package", "package.json"])

        self.assertNotEqual(result, 0)
        self.assertIn("analytics refresh failed", errors.getvalue())
        self.assertIn("offline", errors.getvalue())
        cues.assert_not_called()
        run.assert_not_called()
        self.assertNotIn("planning:", output.getvalue())

    def test_refresh_failure_blocks_script_work(self):
        from types import SimpleNamespace
        from pipeline.sideplot import main

        output = StringIO()
        errors = StringIO()
        with patch("pipeline.sideplot.planning_cues", return_value=SimpleNamespace(guidance="cached guidance")) as cues, \
             patch("pipeline.sideplot.refresh_planning_report", side_effect=RuntimeError("offline")), \
             patch("pipeline.sideplot.build_from_script", return_value=SimpleNamespace(
                 package_path="package.json", output_dir="work", research={"warnings": []}
             )) as build, redirect_stdout(output), redirect_stderr(errors):
            result = main(["--lane", "noir", "--script", "draft.txt", "--dry-run"])

        self.assertEqual(result, 0)
        self.assertIn("analytics refresh failed", errors.getvalue())
        self.assertIn("offline", errors.getvalue())
        cues.assert_not_called()
        build.assert_called_once()
        self.assertIn("planning:", output.getvalue())

    def test_successful_refresh_precedes_script_work(self):
        from types import SimpleNamespace
        from pipeline.sideplot import main

        calls = []
        with patch("pipeline.sideplot.refresh_planning_report",
                   side_effect=lambda: calls.append("refresh") or {"withCurves": 6, "requested": 8}), \
             patch("pipeline.sideplot.planning_cues",
                   side_effect=lambda: calls.append("cues") or SimpleNamespace(guidance="Use the opening.")), \
             patch("pipeline.sideplot.build_from_script",
                   side_effect=lambda *a, **k: calls.append("build") or SimpleNamespace(
                       package_path="package.json", output_dir="work", research={"warnings": []}
                   )), redirect_stdout(StringIO()):
            result = main(["--script", "draft.txt", "--dry-run"])

        self.assertEqual(result, 0)
        self.assertLess(calls.index("refresh"), calls.index("cues"))
        self.assertLess(calls.index("refresh"), calls.index("build"))

    def test_successful_refresh_precedes_package_work(self):
        from types import SimpleNamespace
        from pipeline.sideplot import main

        calls = []
        with patch("pipeline.sideplot.refresh_planning_report",
                   side_effect=lambda: calls.append("refresh") or {"withCurves": 6, "requested": 8}), \
             patch("pipeline.sideplot.planning_cues",
                   side_effect=lambda: calls.append("cues") or SimpleNamespace(guidance="Use the opening.")), \
             patch("pipeline.sideplot.run_sideplot",
                   side_effect=lambda *a, **k: calls.append("run") or "work"), \
             patch("pipeline.sideplot.publish_upload", return_value="upload"), \
             patch("pipeline.sideplot._require_export_lane_gates"), redirect_stdout(StringIO()):
            result = main(["--package", "package.json"])

        self.assertEqual(result, 0)
        self.assertLess(calls.index("refresh"), calls.index("cues"))
        self.assertLess(calls.index("refresh"), calls.index("run"))

    def test_standalone_prewrite_command_can_refresh_without_generating(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        from pipeline.sideplot_feedback import main

        output = StringIO()
        with patch("pipeline.sideplot_feedback.refresh_planning_report", return_value={
            "withCurves": 6, "requested": 8
        }) as refresh, patch(
            "pipeline.sideplot_feedback.retention_evidence"
        ) as evidence, patch(
            "pipeline.sideplot_feedback.per_video_feedback", return_value=()
        ), redirect_stdout(output):
            evidence.return_value = SimpleNamespace(
                guidance="local planning insight", usable=False, to_dict=lambda: {"status": "no_report"}
            )
            result = main(["--refresh"])

        self.assertEqual(result, 0)
        refresh.assert_called_once()
        self.assertIn("local planning insight", output.getvalue())
        self.assertNotIn("private", output.getvalue())

    @staticmethod
    def _retention_report(count=6, refreshed="2026-11-13", relative=(0.72, 0.65, 0.28)):
        targets = (0.10, 0.50, 0.90)
        videos = []
        for index in range(count):
            videos.append({
                "title": f"private title {index}",
                "videoId": f"private-id-{index}",
                "views": 1500 + index,
                "ageDaysAtAsOf": 40 + index,
                "retentionRefreshedAt": refreshed,
                "retentionCurve": [
                    {"elapsedVideoTimeRatio": target,
                     "relativeRetentionPerformance": value,
                     "audienceWatchRatio": ratio}
                    for target, value, ratio in zip(targets, relative, (1.2, 0.8, 0.4))
                ],
            })
        return {
            "asOfDate": "2026-11-13",
            "retentionRefresh": {"refreshedAt": refreshed},
            "videos": videos,
        }

    def test_planning_guidance_uses_segment_pattern_and_labels_replays(self):
        import json
        from tempfile import TemporaryDirectory
        from pathlib import Path

        with TemporaryDirectory() as folder:
            report_path = Path(folder) / "report.json"
            report_path.write_text(json.dumps(self._retention_report()))
            guidance = planning_guidance(report_path, today=date(2026, 11, 13))

        self.assertIn("median YouTube relativeRetentionPerformance", guidance)
        self.assertIn("bring the reveal forward", guidance)
        self.assertIn("1.20/0.80/0.40 segment plays per view", guidance)
        self.assertIn("can exceed 1.00", guidance)
        self.assertIn("cannot identify story causes", guidance)
        self.assertNotIn("private title", guidance)
        self.assertNotIn("private-id", guidance)

    def test_planning_guidance_handles_missing_malformed_stale_and_small_samples(self):
        import json
        from tempfile import TemporaryDirectory
        from pathlib import Path

        with TemporaryDirectory() as folder:
            report_path = Path(folder) / "report.json"
            report_path.write_text(json.dumps(self._retention_report(count=4)))
            small = planning_guidance(report_path, today=date(2026, 11, 13))
            report_path.write_text(json.dumps(self._retention_report(refreshed="2026-10-01")))
            stale = planning_guidance(report_path, today=date(2026, 11, 13))
            old_snapshot = self._retention_report()
            old_snapshot["asOfDate"] = "2026-09-01"
            report_path.write_text(json.dumps(old_snapshot))
            stale_snapshot = planning_guidance(report_path, today=date(2026, 11, 13))
            report_path.write_text("not json")
            malformed = planning_guidance(report_path, today=date(2026, 11, 13))
            missing = planning_guidance(Path(folder) / "missing.json")

        self.assertIn("Only 4 fresh, complete curves", small)
        self.assertIn("stale", stale)
        self.assertIn("view-count snapshot is stale", stale_snapshot)
        self.assertIn("malformed", malformed)
        self.assertIn("No readable local", missing)

    def test_evidence_carries_provenance_sample_and_caveats(self):
        import json
        from tempfile import TemporaryDirectory
        from pathlib import Path

        with TemporaryDirectory() as folder:
            report_path = Path(folder) / "report.json"
            report_path.write_text(json.dumps(self._retention_report()))
            evidence = retention_evidence(report_path, today=date(2026, 11, 13))

        self.assertEqual(evidence.status, "ready")
        self.assertTrue(evidence.usable)
        self.assertEqual(evidence.sample_size, 6)
        self.assertEqual(evidence.as_of, "2026-11-13")
        self.assertEqual(evidence.curves_refreshed_at, "2026-11-13")
        self.assertEqual(evidence.age_window, (28, 365))
        self.assertEqual(evidence.video_ages, (40, 41, 42, 43, 44, 45))
        self.assertEqual(evidence.median_views, 1502.5)
        self.assertEqual(evidence.weakest, "90%")
        self.assertEqual(evidence.confidence, "usable")
        self.assertTrue(evidence.caveats)
        payload = evidence.to_dict()
        self.assertEqual(payload["segments"]["10%"]["relative_median"], 0.72)
        self.assertEqual(payload["segments"]["10%"]["videos"], 6)
        self.assertNotIn("private", json.dumps(payload))

    def test_evidence_refuses_to_call_a_disagreeing_sample_a_pattern(self):
        import json
        from tempfile import TemporaryDirectory
        from pathlib import Path

        # Two videos each: opening weakest, middle weakest, ending weakest. The
        # medians still produce a ranking, but no segment wins a majority, so a
        # structural cue would be noise dressed up as evidence.
        curves = [(0.28, 0.65, 0.72)] * 2 + [(0.72, 0.50, 0.65)] * 2 + [(0.72, 0.65, 0.28)] * 2
        with TemporaryDirectory() as folder:
            report_path = Path(folder) / "report.json"
            report_path.write_text(json.dumps(self._retention_report(count=6)))
            report = json.loads(report_path.read_text())
            for video, relative in zip(report["videos"], curves):
                video["retentionCurve"] = [
                    {"elapsedVideoTimeRatio": target, "relativeRetentionPerformance": value,
                     "audienceWatchRatio": 1.0}
                    for target, value in zip((0.10, 0.50, 0.90), relative)
                ]
            report_path.write_text(json.dumps(report))
            evidence = retention_evidence(report_path, today=date(2026, 11, 13))
            guidance = planning_guidance(report_path, today=date(2026, 11, 13))

        self.assertEqual(evidence.status, "ready")
        self.assertFalse(evidence.usable)
        self.assertEqual(evidence.confidence, "thin")
        self.assertAlmostEqual(evidence.agreement, 2 / 6)
        self.assertIn("cannot separate a pattern from noise", guidance)
        self.assertNotIn("bring the reveal forward", guidance)

    def test_evidence_is_never_available_without_a_fresh_local_report(self):
        import json
        from tempfile import TemporaryDirectory
        from pathlib import Path

        with TemporaryDirectory() as folder:
            missing = retention_evidence(Path(folder) / "missing.json")
            empty = Path(folder) / "empty.json"
            empty.write_text("[]", encoding="utf-8")
            no_curves = Path(folder) / "no_curves.json"
            no_curves.write_text(
                json.dumps({"asOfDate": "2026-11-13", "videos": []}), encoding="utf-8"
            )
            self.assertEqual(missing.status, "no_report")
            self.assertFalse(missing.usable)
            self.assertTrue(missing.reason)
            self.assertEqual(retention_evidence(empty).status, "malformed")
            self.assertEqual(retention_evidence(no_curves, today=date(2026, 11, 13)).status, "no_curves")
            self.assertEqual(
                retention_evidence(no_curves, today=date(2027, 6, 1)).status, "stale_snapshot"
            )
            self.assertEqual(missing.to_dict()["segments"], {})

    def test_boolean_retention_values_are_not_treated_as_measurements(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory

        with TemporaryDirectory() as folder:
            path = Path(folder) / "report.json"
            relative = self._retention_report()
            for video in relative["videos"]:
                video["retentionCurve"][2]["relativeRetentionPerformance"] = True
            path.write_text(json.dumps(relative), encoding="utf-8")
            relative_evidence = retention_evidence(path, today=date(2026, 11, 13))

            watched = self._retention_report()
            for video in watched["videos"]:
                video["retentionCurve"][0]["audienceWatchRatio"] = False
            path.write_text(json.dumps(watched), encoding="utf-8")
            watched_evidence = retention_evidence(path, today=date(2026, 11, 13))

        for evidence in (relative_evidence, watched_evidence):
            self.assertEqual(evidence.status, "small_sample")
            self.assertEqual(evidence.sample_size, 0)
            self.assertNotIn("bring the reveal forward", evidence.guidance)

    def test_nonfinite_views_cannot_enter_the_aggregate_sample(self):
        import json
        from pathlib import Path
        from tempfile import TemporaryDirectory

        with TemporaryDirectory() as folder:
            path = Path(folder) / "report.json"
            report = self._retention_report(count=7)
            report["videos"][5]["views"] = float("nan")
            report["videos"][6]["views"] = float("inf")
            path.write_text(json.dumps(report), encoding="utf-8")
            evidence = retention_evidence(path, today=date(2026, 11, 13))

            # A nonfinite count at the median position used to leak NaN JSON.
            middle_report = self._retention_report(count=7)
            middle_report["videos"][3]["views"] = float("nan")
            path.write_text(json.dumps(middle_report), encoding="utf-8")
            middle = retention_evidence(path, today=date(2026, 11, 13))

            # Two more bad counts drop the sample below the usable floor.
            report["videos"][3]["views"] = float("-inf")
            report["videos"][4]["views"] = float("nan")
            path.write_text(json.dumps(report), encoding="utf-8")
            short = retention_evidence(path, today=date(2026, 11, 13))

        self.assertEqual(evidence.status, "ready")
        self.assertEqual(evidence.sample_size, 5, "NaN and Infinity are not measurements")
        self.assertEqual(evidence.median_views, 1502.0)
        payload = json.dumps(evidence.to_dict(), allow_nan=False)
        self.assertNotIn("NaN", payload)
        self.assertNotIn("Infinity", payload)
        self.assertEqual(middle.sample_size, 6)
        self.assertEqual(middle.median_views, 1503.0)
        json.dumps(middle.to_dict(), allow_nan=False)
        self.assertEqual(short.status, "small_sample")
        self.assertEqual(short.sample_size, 3)
        json.dumps(short.to_dict(), allow_nan=False)

    def test_refresh_queries_at_most_eight_recent_eligible_videos(self):
        report = {"asOfDate": "2026-11-13", "videos": [
            {"videoId": f"v{index}", "title": f"private {index}", "publishedAt": f"2026-10-{index + 1:02d}",
             "ageDaysAtAsOf": index + 1, "views": 2000}
            for index in range(10)
        ]}
        # Give ten videos comparable qualifying ages; only the eight most recent are queried.
        for index, video in enumerate(report["videos"]):
            video["publishedAt"] = (date(2026, 11, 13) - timedelta(days=30 + index)).isoformat()
        analytics = Mock()
        analytics.reports.return_value.query.return_value.execute.side_effect = [
            {"columnHeaders": [
                {"name": "elapsedVideoTimeRatio"},
                {"name": "audienceWatchRatio"},
                {"name": "relativeRetentionPerformance"},
            ], "rows": [[0.1, 1.2, 0.6]]}
            for _ in range(8)
        ]

        result = refresh_retention_curves(analytics, report, today=date(2026, 11, 13))

        self.assertEqual(analytics.reports.return_value.query.call_count, 8)
        self.assertEqual(result["retentionRefresh"]["maxVideoRequests"], 8)
        self.assertEqual(result["retentionRefresh"]["withCurves"], 8)
        self.assertTrue(all("retentionCurve" in video for video in report["videos"][:8]))
        query = analytics.reports.return_value.query.call_args.kwargs
        self.assertEqual(query["ids"], "channel==MINE")
        self.assertEqual(query["metrics"], "audienceWatchRatio,relativeRetentionPerformance")
        self.assertEqual(query["dimensions"], "elapsedVideoTimeRatio")
        self.assertTrue(query["filters"].startswith("video=="))

    def test_report_labels_age_and_keeps_missing_optional_metrics_empty(self):
        report = build_report(
            [{"id": "v1", "title": "A story", "publishedAt": "2026-11-01T00:00:00Z"}],
            [{"video": "v1", "views": 12, "averageViewDuration": 4, "averageViewPercentage": 40}],
            date(2026, 11, 13),
        )

        self.assertEqual(report["videos"][0]["ageDaysAtAsOf"], 12)
        self.assertEqual(report["videos"][0]["views"], 12)
        self.assertIsNone(report["videos"][0]["engagedViews"])
        self.assertIsNone(report["videos"][0]["likes"])
        self.assertIn("different ages", report["ageNote"])
        self.assertNotIn("rank", report["videos"][0])

    def test_fetch_report_combines_owned_video_details_and_analytics_rows(self):
        youtube, analytics = Mock(), Mock()
        youtube.channels().list().execute.return_value = {"items": [{"id": EXPECTED_SIDEPLOT_CHANNEL_ID, "snippet": {"title": EXPECTED_SIDEPLOT_CHANNEL_TITLE}, "contentDetails": {"relatedPlaylists": {"uploads": "uploads"}}}]}
        youtube.playlistItems().list().execute.return_value = {"items": [{"contentDetails": {"videoId": "v1"}}]}
        youtube.videos().list().execute.return_value = {"items": [{"id": "v1", "snippet": {"title": "A story", "publishedAt": "2026-11-01T00:00:00Z"}}]}
        analytics.reports().query().execute.return_value = {"columnHeaders": [{"name": "video"}, {"name": "views"}, {"name": "likes"}], "rows": [["v1", 12, 2]]}
        report = fetch_report(youtube, analytics, date(2026, 11, 13))
        self.assertEqual(report["videos"][0]["title"], "A story")
        self.assertEqual(report["videos"][0]["likes"], 2)
        self.assertEqual(report["channel"]["channelId"], EXPECTED_SIDEPLOT_CHANNEL_ID)
        self.assertEqual(report["analyticsStartDate"], "2026-11-01")
        self.assertIn("may lag", report["dataFreshnessNote"])
        self.assertTrue(any(call.kwargs.get("filters") == "video==v1" for call in analytics.reports.return_value.query.call_args_list))


class PlanningReportBootstrapTests(unittest.TestCase):
    """A fresh home has only the dated export; the planning loop must bridge it."""

    @staticmethod
    def _snapshot(as_of):
        return {
            "asOfDate": as_of.isoformat(),
            "analyticsStartDate": (as_of - timedelta(days=40)).isoformat(),
            "channel": {
                "channelId": EXPECTED_SIDEPLOT_CHANNEL_ID,
                "title": EXPECTED_SIDEPLOT_CHANNEL_TITLE,
            },
            "videos": [
                {
                    "videoId": f"v{index}",
                    "title": f"private title {index}",
                    "publishedAt": (as_of - timedelta(days=30 + index)).isoformat(),
                    "ageDaysAtAsOf": 30 + index,
                    "views": 2000 + index,
                }
                for index in range(6)
            ],
        }

    @staticmethod
    def _curve_response():
        return {
            "columnHeaders": [
                {"name": "elapsedVideoTimeRatio"},
                {"name": "audienceWatchRatio"},
                {"name": "relativeRetentionPerformance"},
            ],
            "rows": [[0.10, 1.1, 0.7], [0.50, 0.9, 0.6], [0.90, 0.4, 0.3]],
        }

    def test_latest_dated_report_ignores_other_files_and_picks_newest(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory

        with TemporaryDirectory() as folder:
            root = Path(folder)
            self.assertIsNone(latest_dated_report(root))
            (root / "youtube_analytics_2026-11-01.json").write_text("{}", encoding="utf-8")
            (root / "youtube_analytics_2026-11-13.json").write_text("{}", encoding="utf-8")
            (root / "youtube_analytics_2026-13-99.json").write_text("{}", encoding="utf-8")
            (root / "notes.json").write_text("{}", encoding="utf-8")
            newest = latest_dated_report(root)

        self.assertEqual(newest.name, "youtube_analytics_2026-11-13.json")

    def test_refresh_seeds_planning_report_from_dated_export_offline(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from pipeline.sideplot_feedback import planning_cues

        with TemporaryDirectory() as folder:
            root = Path(folder)
            planning = root / "SideplotAnalytics" / "sideplot_report.json"
            as_of = date.today()
            dated = root / "SideplotAnalytics" / f"youtube_analytics_{as_of.isoformat()}.json"
            dated.parent.mkdir(parents=True)
            snapshot = self._snapshot(as_of)
            dated.write_text(json.dumps(snapshot), encoding="utf-8")
            analytics = Mock()
            analytics.reports.return_value.query.return_value.execute.return_value = self._curve_response()
            with patch("backend.youtube_analytics.PLANNING_REPORT_PATH", planning), \
                 patch("backend.youtube_analytics._credentials", return_value=Mock()) as credentials, \
                 patch("googleapiclient.discovery.build", return_value=analytics) as build:
                result = refresh_planning_report(planning)

            self.assertTrue(planning.exists())
            stored = json.loads(planning.read_text(encoding="utf-8"))
            self.assertEqual(stored["asOfDate"], snapshot["asOfDate"])
            self.assertEqual(result, stored["retentionRefresh"])
            self.assertEqual(result["withCurves"], 6)
            self.assertEqual(json.loads(dated.read_text(encoding="utf-8")), snapshot, "dated export untouched")
            credentials.assert_called_once()
            build.assert_called_once()
            self.assertEqual(analytics.reports.return_value.query.call_count, 6)
            with patch("backend.youtube_analytics.PLANNING_REPORT_PATH", planning):
                cues = planning_cues(planning, today=as_of)

        self.assertEqual(cues.evidence.status, "ready")
        self.assertTrue(cues.usable)
        self.assertNotIn("private title", cues.guidance)
        self.assertNotIn("private-id", cues.guidance)

    def test_planning_cues_read_a_fresh_dated_export_without_a_planning_report(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from pipeline.sideplot_feedback import planning_cues

        with TemporaryDirectory() as folder:
            root = Path(folder)
            planning = root / "SideplotAnalytics" / "sideplot_report.json"
            as_of = date.today()
            dated = root / "SideplotAnalytics" / f"youtube_analytics_{as_of.isoformat()}.json"
            dated.parent.mkdir(parents=True)
            dated.write_text(json.dumps(self._snapshot(as_of)), encoding="utf-8")
            with patch("backend.youtube_analytics.PLANNING_REPORT_PATH", planning):
                cues = planning_cues(planning, today=as_of)

        self.assertEqual(cues.evidence.status, "no_curves")
        self.assertIn("--refresh", cues.guidance)
        self.assertNotIn("private title", cues.guidance)

    def test_refresh_without_any_local_report_fails_before_credentials_or_writes(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory

        with TemporaryDirectory() as folder:
            planning = Path(folder) / "SideplotAnalytics" / "sideplot_report.json"
            with patch("backend.youtube_analytics.PLANNING_REPORT_PATH", planning), \
                 patch("backend.youtube_analytics._credentials") as credentials, \
                 patch("googleapiclient.discovery.build") as build:
                with self.assertRaisesRegex(ValueError, "No local Sideplot Analytics report found"):
                    refresh_planning_report(planning)
            credentials.assert_not_called()
            build.assert_not_called()
            self.assertFalse(planning.exists())
            self.assertFalse(planning.with_name(planning.name + ".tmp").exists())

    def test_failed_refresh_leaves_the_seed_and_creates_no_planning_report(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory

        with TemporaryDirectory() as folder:
            root = Path(folder)
            planning = root / "SideplotAnalytics" / "sideplot_report.json"
            dated = root / "SideplotAnalytics" / "youtube_analytics_2026-01-01.json"
            dated.parent.mkdir(parents=True)
            stale = self._snapshot(date(2026, 1, 1))
            dated.write_text(json.dumps(stale), encoding="utf-8")
            analytics = Mock()
            with patch("backend.youtube_analytics.PLANNING_REPORT_PATH", planning), \
                 patch("backend.youtube_analytics._credentials", return_value=Mock()), \
                 patch("googleapiclient.discovery.build", return_value=analytics):
                with self.assertRaisesRegex(ValueError, "over 30 days old"):
                    refresh_planning_report(planning)

            analytics.reports.assert_not_called()
            self.assertFalse(planning.exists())
            self.assertFalse(planning.with_name(planning.name + ".tmp").exists())
            self.assertEqual(json.loads(dated.read_text(encoding="utf-8")), stale)

    def test_explicit_dated_report_is_still_refreshed_in_place(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory

        with TemporaryDirectory() as folder:
            root = Path(folder)
            as_of = date.today()
            dated = root / f"youtube_analytics_{as_of.isoformat()}.json"
            dated.write_text(json.dumps(self._snapshot(as_of)), encoding="utf-8")
            analytics = Mock()
            analytics.reports.return_value.query.return_value.execute.return_value = self._curve_response()
            with patch("backend.youtube_analytics._credentials", return_value=Mock()) as credentials, \
                 patch("googleapiclient.discovery.build", return_value=analytics):
                result = refresh_planning_report(dated, token_path=root / "token.json")

            stored = json.loads(dated.read_text(encoding="utf-8"))
            self.assertEqual(result, stored["retentionRefresh"])
            self.assertEqual(result["withCurves"], 6)
            self.assertEqual(credentials.call_args.args[0], root / "token.json")
            self.assertFalse((root / "sideplot_report.json").exists())


class VideoFeedbackTests(unittest.TestCase):
    """Per-video feedback uses only measured data, provenance and real state."""

    TODAY = date(2026, 11, 13)

    @staticmethod
    def _report(*videos, refreshed="2026-11-13"):
        return {
            "asOfDate": "2026-11-13",
            "dataFreshnessNote": "data may lag",
            "retentionRefresh": {"refreshedAt": refreshed},
            "videos": list(videos),
        }

    @staticmethod
    def _video(video_id="v1", **overrides):
        data = {
            "videoId": video_id,
            "title": "private title",
            "publishedAt": "2026-10-01",
            "ageDaysAtAsOf": 43,
            "views": 12000,
            "shares": 340,
            "likes": 900,
            "averageViewDuration": 18.5,
            "averageViewPercentage": 42.0,
        }
        data.update(overrides)
        return data

    def test_measured_signals_carry_provenance_and_unavailable_are_explicit(self):
        feedback = video_feedback(
            self._report(self._video()), today=self.TODAY
        )
        self.assertEqual(len(feedback), 1)
        item = feedback[0]
        self.assertEqual(item.video_id, "v1")
        self.assertEqual(item.as_of, "2026-11-13")
        self.assertEqual(item.age_days, 43)

        measured = {signal.name: signal for signal in item.signals}
        self.assertEqual(measured["views"].value, "12,000 views")
        self.assertEqual(measured["shares"].value, "340 shares")
        self.assertEqual(measured["averageViewDuration"].value, "18.5 seconds")
        self.assertEqual(measured["averageViewPercentage"].value, "42%")
        self.assertIn("snapshot 2026-11-13", measured["views"].source)
        self.assertIn("not a completion rate", measured["averageViewPercentage"].source)

        unavailable = {signal.name: signal for signal in item.unavailable}
        for name in ("completion_rate", "rewatch_rate", "swipe_away_rate", "instagram_metrics", "engagedViews"):
            self.assertIn(name, unavailable)
            self.assertEqual(unavailable[name].value, "unavailable")
            self.assertTrue(unavailable[name].source)
        self.assertNotIn("private", item.formatted + str(item.to_dict()))

    def test_schedule_state_confirms_completion_but_never_fabricates_it(self):
        state = {"version": 1, "videos": {
            "folder-a": {"video_id": "v1", "status": "completed", "publish_at": "2026-11-01T10:00:00+00:00"},
            "folder-b": {"video_id": "v2", "status": "upload_uncertain"},
        }}
        items = video_feedback(
            self._report(self._video("v1"), self._video("v2"), self._video("v3")),
            state=state,
            today=self.TODAY,
        )
        by_id = {item.video_id: item for item in items}
        self.assertIn("completed; publish_at 2026-11-01T10:00:00+00:00", by_id["v1"].publication)
        self.assertIn("not confirmed completed", by_id["v2"].publication)
        self.assertIn("no matching Sideplot schedule record", by_id["v3"].publication)

    def test_fresh_curve_gives_a_single_video_cue_and_stale_curve_refuses(self):
        curve = [
            {"elapsedVideoTimeRatio": target, "relativeRetentionPerformance": value,
             "audienceWatchRatio": 0.8}
            for target, value in zip((0.10, 0.50, 0.90), (0.72, 0.65, 0.28))
        ]
        fresh = self._report(self._video(retentionCurve=curve, retentionRefreshedAt="2026-11-13"))
        item = video_feedback(fresh, today=self.TODAY)[0]
        self.assertIn("90%", item.retention_cue)
        self.assertIn("bring the reveal forward", item.advice)
        self.assertEqual(item.advice, item.retention_cue)

        stale = self._report(
            self._video(retentionCurve=curve, retentionRefreshedAt="2026-09-01"),
            refreshed="2026-09-01",
        )
        item = video_feedback(stale, today=self.TODAY)[0]
        self.assertIn("unavailable", item.retention_cue)
        self.assertIn("refresh", item.advice)
        self.assertNotIn("bring the reveal forward", item.advice)

    def test_missing_counts_and_zero_views_never_produce_unsafe_rates(self):
        item = video_feedback(self._report(self._video(
            views=0, shares=None, likes="n/a", averageViewPercentage=None
        )), today=self.TODAY)[0]
        measured = {signal.name: signal.value for signal in item.signals}
        unavailable = {signal.name for signal in item.unavailable}
        self.assertEqual(measured["views"], "0 views", "a real zero count is measured, not fabricated")
        self.assertNotIn("shares", measured)
        self.assertNotIn("likes", measured)
        self.assertNotIn("averageViewPercentage", measured)
        self.assertTrue({"shares", "likes", "averageViewPercentage"} <= unavailable)
        payload = str(item.to_dict())
        self.assertNotIn("NaN", payload)
        self.assertNotIn("Infinity", payload)
        self.assertIn("No rate is derived", " ".join(item.caveats))

    def test_malformed_report_state_and_filter_degrade_without_raising(self):
        self.assertEqual(video_feedback([], today=self.TODAY), ())
        self.assertEqual(video_feedback({}, today=self.TODAY), ())
        items = video_feedback(
            self._report(self._video("v1"), self._video("v2")),
            state="not a mapping",
            today=self.TODAY,
            video_id="v2",
        )
        self.assertEqual([item.video_id for item in items], ["v2"])

    def test_boolean_curve_values_do_not_become_a_structural_cue(self):
        for field, bad in (("relativeRetentionPerformance", True), ("audienceWatchRatio", False)):
            curve = [
                {"elapsedVideoTimeRatio": target, "relativeRetentionPerformance": value,
                 "audienceWatchRatio": 0.8}
                for target, value in zip((0.10, 0.50, 0.90), (0.72, 0.65, 0.28))
            ]
            curve[2][field] = bad
            item = video_feedback(
                self._report(self._video(retentionCurve=curve, retentionRefreshedAt="2026-11-13")),
                today=self.TODAY,
            )[0]
            self.assertIn("incomplete", item.retention_cue)
            self.assertNotIn("bring the reveal forward", item.advice)

    def test_list_shaped_state_is_malformed_not_a_missing_match(self):
        report = self._report(self._video("v1"))
        for state in ([], {"videos": []}, "not a mapping", {"videos": "list"}):
            item = video_feedback(report, state=state, today=self.TODAY)[0]
            self.assertIn("not a JSON object", item.publication)
            self.assertNotIn("no matching", item.publication)
        valid_empty = video_feedback(report, state={"videos": {}}, today=self.TODAY)[0]
        self.assertIn("no matching Sideplot schedule record", valid_empty.publication)

    def test_invalid_schedule_state_is_unusable_not_a_missing_match(self):
        report = self._report(self._video("v1"))
        for state in (
            {"videos": None},
            {"videos": {"f": "not a record"}},
            {"videos": {"f": {}}},
            {"videos": {"f": {"video_id": ""}}},
            {"videos": {"f": "broken", "g": {"video_id": "v1", "status": "completed"}}},
        ):
            with self.subTest(state=state):
                item = video_feedback(report, state=state, today=self.TODAY)[0]
                self.assertIn("publication not confirmed", item.publication)
                self.assertNotIn("no matching", item.publication)
                self.assertNotIn("completed", item.publication)

        for valid in (None, {}, {"videos": {}}):
            with self.subTest(valid=valid):
                item = video_feedback(report, state=valid, today=self.TODAY)[0]
                self.assertIn("no matching Sideplot schedule record", item.publication)

    def test_an_explicit_state_problem_refuses_to_confirm_publication(self):
        report = self._report(self._video("v1"))
        state = {"videos": {"f": {
            "video_id": "v1", "status": "completed", "publish_at": "2026-11-01T10:00:00+00:00"
        }}}
        item = video_feedback(
            report, state=state, state_problem="schedule state file is not valid JSON", today=self.TODAY
        )[0]
        self.assertIn("not valid JSON", item.publication)
        self.assertIn("publication not confirmed", item.publication)
        self.assertNotIn("completed", item.publication)


class ChannelIdentityGuardTests(unittest.TestCase):
    """Auto-selection refuses a wrong-channel export instead of guessing."""

    SIDEPLOT = {
        "channelId": EXPECTED_SIDEPLOT_CHANNEL_ID,
        "title": EXPECTED_SIDEPLOT_CHANNEL_TITLE,
    }
    OTHER = {"channelId": "UC-someone-else", "title": "A Different Channel"}

    @staticmethod
    def _report(channel=None, *, refreshed="2026-11-13"):
        data = {
            "asOfDate": "2026-11-13",
            "retentionRefresh": {"refreshedAt": refreshed},
            "videos": [],
        }
        if channel is not None:
            data["channel"] = channel
        return data

    @staticmethod
    def _write(folder, name, payload):
        from pathlib import Path

        path = Path(folder) / name
        path.write_text(json.dumps(payload), encoding="utf-8")
        return path

    def test_identity_accepts_id_or_legacy_title_and_refuses_other(self):
        self.assertEqual(channel_identity_status({"channel": self.SIDEPLOT}), "match")
        self.assertEqual(channel_identity_status({"channel": {"title": "sideplot"}}), "match")
        self.assertEqual(channel_identity_status({"channel": self.OTHER}), "wrong")
        # A conflicting id wins over a familiar-looking title.
        self.assertEqual(
            channel_identity_status({
                "channel": {"channelId": self.OTHER["channelId"], "title": "Sideplot"}
            }),
            "wrong",
        )
        self.assertEqual(channel_identity_status({"channel": None}), "unknown")
        self.assertEqual(channel_identity_status({}), "unknown")

    def test_selector_skips_a_newer_wrong_channel_export(self):
        from tempfile import TemporaryDirectory

        with TemporaryDirectory() as folder:
            older = self._write(folder, "youtube_analytics_2026-11-01.json", self._report(self.SIDEPLOT))
            self._write(folder, "youtube_analytics_2026-11-13.json", self._report(self.OTHER))
            path, status, reason = select_sideplot_dated_report(folder)

        self.assertEqual((path, status, reason), (older, "selected", ""))

    def test_selector_fails_closed_when_only_a_wrong_channel_export_exists(self):
        from tempfile import TemporaryDirectory

        with TemporaryDirectory() as folder:
            self._write(folder, "youtube_analytics_2026-11-13.json", self._report(self.OTHER))
            path, status, reason = select_sideplot_dated_report(folder)

        self.assertIsNone(path)
        self.assertEqual(status, "wrong_channel")
        self.assertIn("expected Sideplot channel", reason)
        self.assertNotIn("A Different Channel", reason, "no channel title leaks into the reason")

    def test_selector_never_auto_seeds_an_unidentified_legacy_export(self):
        from tempfile import TemporaryDirectory

        with TemporaryDirectory() as folder:
            self._write(folder, "youtube_analytics_2026-11-13.json", self._report())
            path, status, reason = select_sideplot_dated_report(folder)

        self.assertIsNone(path)
        self.assertEqual(status, "unverifiable")
        self.assertIn("no verifiable channel identity", reason)

    def test_refusal_happens_before_credentials_or_writes(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory

        with TemporaryDirectory() as folder:
            planning = Path(folder) / "SideplotAnalytics" / "sideplot_report.json"
            planning.parent.mkdir(parents=True)
            self._write(planning.parent, "youtube_analytics_2026-11-13.json", self._report(self.OTHER))
            with patch("backend.youtube_analytics.PLANNING_REPORT_PATH", planning), \
                 patch("backend.youtube_analytics._credentials") as credentials, \
                 patch("googleapiclient.discovery.build") as build:
                with self.assertRaisesRegex(ValueError, "expected Sideplot channel"):
                    refresh_planning_report(planning)
            credentials.assert_not_called()
            build.assert_not_called()
            self.assertFalse(planning.exists())
            self.assertFalse(planning.with_name(planning.name + ".tmp").exists())

    def test_wrong_channel_export_is_a_blocker_in_evidence_not_metrics(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory

        with TemporaryDirectory() as folder:
            planning = Path(folder) / "SideplotAnalytics" / "sideplot_report.json"
            planning.parent.mkdir(parents=True)
            self._write(planning.parent, "youtube_analytics_2026-11-13.json", self._report(self.OTHER))
            with patch("backend.youtube_analytics.PLANNING_REPORT_PATH", planning):
                evidence = retention_evidence(planning, today=date(2026, 11, 19))

        self.assertEqual(evidence.status, "wrong_channel")
        self.assertFalse(evidence.usable)
        self.assertIn("expected Sideplot channel", evidence.reason)
        self.assertEqual(evidence.to_dict()["source"], "sideplot_report.json")

    def test_an_existing_wrong_channel_planning_report_is_refused_but_preserved(self):
        from tempfile import TemporaryDirectory

        with TemporaryDirectory() as folder:
            planning = self._write(folder, "sideplot_report.json", self._report(self.OTHER))
            evidence = retention_evidence(planning, today=date(2026, 11, 19))
            with patch("backend.youtube_analytics._credentials"), \
                 patch("googleapiclient.discovery.build"):
                with self.assertRaisesRegex(ValueError, "expected Sideplot channel"):
                    refresh_planning_report(planning)
            stored = json.loads(planning.read_text(encoding="utf-8"))

        self.assertEqual(evidence.status, "wrong_channel")
        self.assertEqual(stored["channel"], self.OTHER, "the legacy file is not overwritten")

    def test_legacy_planning_report_still_reads_when_named_explicitly(self):
        from tempfile import TemporaryDirectory

        with TemporaryDirectory() as folder:
            report = self._report(refreshed="2026-11-18")
            report["videos"] = [{
                "views": 2000, "ageDaysAtAsOf": 60,
                "retentionRefreshedAt": "2026-11-18",
                "retentionCurve": [
                    {"elapsedVideoTimeRatio": target, "relativeRetentionPerformance": value,
                     "audienceWatchRatio": 1.0}
                    for target, value in zip((0.10, 0.50, 0.90), (0.72, 0.65, 0.55))
                ],
            } for _ in range(6)]
            path = self._write(folder, "sideplot_report.json", report)
            evidence = retention_evidence(path, today=date(2026, 11, 19))

        self.assertEqual(evidence.status, "ready")
        self.assertEqual(evidence.sample_size, 6)
        self.assertEqual(evidence.to_dict()["source"], "sideplot_report.json")

    def test_fetch_refuses_a_wrong_selected_channel(self):
        youtube, analytics = Mock(), Mock()
        youtube.channels().list().execute.return_value = {"items": [
            {"id": EXPECTED_SIDEPLOT_CHANNEL_ID,
             "snippet": {"title": EXPECTED_SIDEPLOT_CHANNEL_TITLE},
             "contentDetails": {"relatedPlaylists": {"uploads": "uploads"}}},
            {"id": "UC-other", "snippet": {"title": "Another Channel"},
             "contentDetails": {"relatedPlaylists": {"uploads": "other-uploads"}}},
        ]}
        with self.assertRaisesRegex(RuntimeError, "not the expected Sideplot Brand channel"):
            fetch_report(youtube, analytics, date(2026, 11, 13), channel_id="UC-other")
        youtube.playlistItems.assert_not_called()
        analytics.reports.assert_not_called()


if __name__ == "__main__":
    unittest.main()

import tempfile
import unittest
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from intelligence.contracts import Experiment, Format
from intelligence.contracts.research import ResearchDossier, ResearchRequest
from intelligence.services.analytics import (
    MetricSnapshotStore,
    Registry,
    backfill_video_ids,
    metric_snapshots,
    metric_snapshots_from_local,
)
from intelligence.services.research import (
    ResearchCache,
    label_hypothesis,
    llm_trend_hypotheses,
    normalize_source,
    rank_opportunities,
    run_research_slices,
    trending_hypotheses_adapter,
)
from intelligence.workflows.research import main, run_daily_research_job


class ResearchServiceTest(unittest.TestCase):
    def test_source_normalization_is_stable_and_hashes_content(self):
        source = normalize_source(
            "HTTPS://Example.com/story#section",
            title=" Example story ",
            excerpt="  a source extract  ",
            fetched_at="2026-11-26T00:00:00+00:00",
        )
        self.assertEqual(source.canonical_url, "https://example.com/story")
        self.assertEqual(source.publisher, "example.com")
        self.assertEqual(source.excerpt, "a source extract")
        duplicate = normalize_source(
            "https://example.com/story",
            title="Example story",
            excerpt="a source extract",
            fetched_at="2026-11-26T00:00:00+00:00",
        )
        self.assertEqual(source.source_id, duplicate.source_id)
        self.assertNotEqual(source.source_id, source.content_hash[:24])

    def test_source_urls_reject_embedded_credentials(self):
        with self.assertRaisesRegex(ValueError, "credential-like"):
            normalize_source(
                "https://example.com/story?api_key=do-not-store",
                title="Story",
                excerpt="Text",
            )

    def test_cache_returns_fresh_entry_and_refetches_expired_entry(self):
        now = datetime(2026, 11, 26, tzinfo=timezone.utc)
        source = normalize_source(
            "https://example.com/a", title="A", excerpt="first", fetched_at=now.isoformat()
        )
        replacement = normalize_source(
            "https://example.com/a", title="A", excerpt="second", fetched_at=now.isoformat()
        )
        with tempfile.TemporaryDirectory() as raw:
            cache = ResearchCache(Path(raw) / "research.sqlite3")
            calls = []
            first = cache.get_or_fetch(source.source_id, lambda: calls.append(1) or source, now=now)
            cached = cache.get_or_fetch(source.source_id, lambda: calls.append(2) or replacement, now=now)
            expired = cache.get_or_fetch(
                source.source_id,
                lambda: calls.append(3) or replacement,
                now=now + timedelta(days=2),
                max_age=timedelta(days=1),
            )
        self.assertEqual(first.excerpt, "first")
        self.assertEqual(cached.excerpt, "first")
        self.assertEqual(expired.excerpt, "second")
        self.assertEqual(calls, [1, 3])

    def test_research_slices_run_and_empty_or_failed_results_skip(self):
        def adapter(request):
            if request.slice == "trend_demand":
                source = normalize_source(
                    "https://example.com/trend", title="Trend", excerpt="Evidence"
                )
                return ResearchDossier(
                    run_id=request.run_id,
                    slice=request.slice,
                    sources=[source],
                    opportunities=[{"opportunity_id": "one", "source_ids": [source.source_id]}],
                )
            raise RuntimeError("offline")

        result = run_research_slices("r1", {"trend_demand": adapter, "topics_sources": adapter})
        self.assertFalse(result.skipped)
        self.assertEqual([item["opportunity_id"] for item in result.opportunities], ["one"])
        self.assertIn("topics_sources", result.failed_slices)
        empty = run_research_slices("r2", {})
        self.assertTrue(empty.skipped)
        self.assertEqual(empty.opportunities, ())

    def test_parallel_research_uses_cache_between_run_ids(self):
        with tempfile.TemporaryDirectory() as raw:
            cache = ResearchCache(Path(raw) / "research.sqlite3")
            calls = []

            def adapter(request):
                calls.append(request.run_id)
                source = normalize_source(
                    "https://example.com/cached", title="Cached", excerpt="Evidence"
                )
                return ResearchDossier(
                    run_id=request.run_id,
                    slice=request.slice,
                    sources=[source],
                    opportunities=[{"opportunity_id": "cached", "source_ids": [source.source_id]}],
                )

            adapter.cache_key = lambda request: f"{request.slice}:same-query"
            first = run_research_slices("r1", {"trend_demand": adapter}, cache=cache)
            second = run_research_slices("r2", {"trend_demand": adapter}, cache=cache)
        self.assertEqual(calls, ["r1"])
        self.assertEqual(second.dossiers[0].run_id, "r2")
        self.assertEqual(second.dossiers[0].sources[0].access_method, "cached")
        self.assertFalse(first.skipped)

    def test_unverified_trends_are_hypotheses_and_not_ranked_as_evidence(self):
        hypothesis = label_hypothesis("A trend idea from an LLM")
        self.assertEqual(hypothesis["status"], "hypothesis")
        self.assertEqual(hypothesis["source_ids"], [])
        dossier = ResearchDossier(
            run_id="r1", slice="trend_demand", opportunities=[hypothesis]
        )
        self.assertEqual(rank_opportunities([dossier]), ())
        self.assertEqual(llm_trend_hypotheses([SimpleNamespace(topic="Idea", reason="LLM guess")])[0]["status"], "hypothesis")

    def test_existing_youtube_research_becomes_source_backed_dossier(self):
        from intelligence.services.research import youtube_niche_adapter

        result = SimpleNamespace(
            status="ready",
            generated_at="2026-11-26T00:00:00Z",
            videos=({
                "video_id": "abc", "url": "https://youtube.com/watch?v=abc",
                "title": "A reveal", "channel_title": "Example", "published_at": "2026-11-25T00:00:00Z",
                "duration_seconds": 30, "view_count": 1200, "query": "mystery reveal",
                "fetched_at": "2026-11-26T00:00:00Z",
            },),
            evidence=({"query": "mystery reveal", "videos_sampled": 1},),
            caveats=(), errors=(),
        )
        with patch("pipeline.sideplot_niche_research.research_niche", return_value=result):
            from pipeline.sideplot_niche_research import NicheResearchConfig
            adapter = youtube_niche_adapter(object(), NicheResearchConfig(queries=("mystery reveal",)))
            dossier = adapter(ResearchRequest(run_id="r1", slice="trend_demand"))
        self.assertEqual(dossier.sources[0].canonical_url, "https://youtube.com/watch?v=abc")
        self.assertEqual(dossier.opportunities[0]["source_ids"], [dossier.sources[0].source_id])

    def test_daily_job_persists_sources_and_keeps_llm_ideas_separate(self):
        source = normalize_source("https://example.com/evidence", title="Evidence", excerpt="Public text")

        def evidenced(request):
            return ResearchDossier(
                run_id=request.run_id,
                slice=request.slice,
                sources=[source],
                opportunities=[{"opportunity_id": "o1", "source_ids": [source.source_id]}],
            )

        hypothesis_adapter = trending_hypotheses_adapter(lambda: ["unverified topic"])
        with tempfile.TemporaryDirectory() as raw:
            artifact = Path(raw) / "research.json"
            metric_store = MetricSnapshotStore(Path(raw) / "metrics.json")
            snapshots = metric_snapshots(
                [{"video_id": "abc"}], None,
                measured_at=datetime(2026, 11, 26, tzinfo=timezone.utc),
            )
            result = run_daily_research_job(
                "r1",
                {"trend_demand": evidenced, "topics_sources": hypothesis_adapter},
                artifact_path=artifact,
                snapshots=snapshots,
                snapshot_store=metric_store,
            )
            report = json.loads(artifact.read_text(encoding="utf-8"))
            stored_video_id = metric_store.load()[0].platform_video_id
        self.assertFalse(result.skipped)
        self.assertEqual(len(report["opportunities"]), 1)
        self.assertEqual(report["hypotheses"][0]["status"], "hypothesis")
        self.assertFalse(report["hypotheses"][0]["source_ids"])
        self.assertEqual(report["metric_snapshots"][0]["availability"], "missing")
        self.assertEqual(stored_video_id, "abc")

    def test_daily_job_refuses_to_overwrite_a_prior_artifact(self):
        with tempfile.TemporaryDirectory() as raw:
            artifact = Path(raw) / "research.json"
            run_daily_research_job("r1", {}, artifact_path=artifact)
            original = artifact.read_bytes()
            with self.assertRaises(FileExistsError):
                run_daily_research_job("r2", {}, artifact_path=artifact)
            self.assertEqual(artifact.read_bytes(), original)

    def test_research_cli_uses_existing_service_without_auth_flow(self):
        empty_result = SimpleNamespace(
            status="no_results",
            generated_at="2026-11-26T00:00:00Z",
            videos=(), evidence=(), caveats=("no results",), errors=(),
        )
        with tempfile.TemporaryDirectory() as raw:
            report_path = Path(raw) / "report.json"
            cache_path = Path(raw) / "cache.sqlite3"
            with patch("pipeline.sideplot_niche_research.build_service", return_value=object()) as build, \
                 patch("pipeline.sideplot_niche_research.research_niche", return_value=empty_result), \
                 patch("intelligence.workflows.research.metric_snapshots_from_local", return_value=()):
                code = main([
                    "--query", "mystery reveal", "--output", str(report_path),
                    "--cache", str(cache_path),
                ])
            report = json.loads(report_path.read_text(encoding="utf-8"))
        build.assert_called_once_with()
        self.assertEqual(code, 0)
        self.assertEqual(report["status"], "skipped")
        self.assertEqual(report["opportunities"], [])


class AnalyticsServiceTest(unittest.TestCase):
    def test_public_snapshots_keep_missing_metrics_and_make_no_retention_claim(self):
        measured = datetime(2026, 11, 26, tzinfo=timezone.utc)
        publications = [
            {"video_id": "known", "uploaded_at": "2026-11-24T00:00:00+00:00"},
            {"video_id": "missing", "uploaded_at": "2026-11-25T00:00:00+00:00"},
        ]
        report = {"videos": [{"videoId": "known", "views": 12, "averageViewDuration": 8.5, "shares": 2}]}
        snapshots = metric_snapshots(publications, report, measured_at=measured, tier="public")
        self.assertEqual(len(snapshots), 2)
        self.assertEqual(snapshots[0].values, {"views": 12.0, "likes": None, "comments": None})
        self.assertEqual(snapshots[1].availability, "missing")
        self.assertNotIn("averageViewDuration", snapshots[0].values)
        self.assertNotIn("retention", snapshots[0].values)

    def test_backfill_uses_only_known_publication_ids_even_when_metrics_are_missing(self):
        result = backfill_video_ids([
            {"video_id": "a", "uploaded_at": "2026-01-01"},
            {"video_id": "b", "uploaded_at": "2026-02-01"},
            {"video_id": "a", "uploaded_at": "2026-01-01"},
        ])
        self.assertEqual(result, ("b", "a"))
        self.assertEqual(backfill_video_ids([{"video_id": "x"}]), ("x",))

    def test_local_backfill_uses_existing_read_only_loaders_and_marks_missing(self):
        state = {"videos": {
            "Video_1": {"status": "completed", "video_id": "abc", "uploaded_at": "2026-11-25T00:00:00Z"},
            "Video_2": {"status": "upload_uncertain", "video_id": "uncertain"},
        }}
        with patch("backend.sideplot_youtube_schedule.load_state", return_value=state), \
             patch("backend.youtube_analytics.read_report", return_value={"videos": []}), \
             patch("backend.youtube_analytics.channel_identity_status", return_value="verified"):
            snapshots = metric_snapshots_from_local(
                measured_at=datetime(2026, 11, 26, tzinfo=timezone.utc),
                state_path="unused-state.json",
                report_path="unused-report.json",
            )
        self.assertEqual([item.platform_video_id for item in snapshots], ["abc"])
        self.assertEqual(snapshots[0].availability, "missing")

    def test_format_and_experiment_registry_round_trip(self):
        with tempfile.TemporaryDirectory() as raw:
            registry = Registry(Path(raw) / "registry.json")
            registry.save(
                formats=[Format(format_id="mystery_reveal", name="Mystery reveal")],
                experiments=[Experiment(
                    experiment_id="exp1",
                    hypothesis="A reveal format improves curiosity",
                    primary_variable="narrative_structure",
                    format_ids=["mystery_reveal"],
                )],
            )
            loaded = Registry(Path(raw) / "registry.json").load()
        self.assertEqual(loaded.formats[0].format_id, "mystery_reveal")
        self.assertEqual(loaded.experiments[0].primary_variable, "narrative_structure")

    def test_registry_is_additive_and_refuses_in_place_rewrites(self):
        with tempfile.TemporaryDirectory() as raw:
            registry = Registry(Path(raw) / "registry.json")
            original = Format(format_id="one", name="First")
            registry.save(formats=[original], experiments=[])
            registry.save(formats=[Format(format_id="two", name="Second")], experiments=[])
            with self.assertRaisesRegex(ValueError, "already exists"):
                registry.save(formats=[Format(format_id="one", name="Changed")], experiments=[])
            self.assertEqual([item.format_id for item in registry.load().formats], ["one", "two"])

    def test_metric_snapshot_history_is_append_only_and_idempotent(self):
        snapshot = metric_snapshots(
            [{"video_id": "one"}], None,
            measured_at=datetime(2026, 11, 26, tzinfo=timezone.utc),
        )[0]
        with tempfile.TemporaryDirectory() as raw:
            store = MetricSnapshotStore(Path(raw) / "metrics.json")
            self.assertEqual(len(store.append([snapshot])), 1)
            self.assertEqual(len(store.append([snapshot])), 1)
            self.assertEqual(store.load()[0].availability, "missing")


if __name__ == "__main__":
    unittest.main()

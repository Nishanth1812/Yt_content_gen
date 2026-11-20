"""Mocked tests for the public niche-research module.

No network, no credentials and no real quota: every test injects a fake
YouTube Data API service. The rules under test are the safety rules —
<=60s filtering, bounded calls, own-channel exclusion, no credential
leakage in errors, and provenance on every record.
"""

import json
import unittest
from collections import deque
from datetime import date, datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from pipeline.sideplot_niche_research import (
    SCHEMA,
    NicheResearchConfig,
    parse_duration_seconds,
    research_niche,
    run,
)

NOW = datetime(2026, 11, 14, 12, 0, 0, tzinfo=timezone.utc)
TODAY = date(2026, 11, 14)


class FakeHttpError(Exception):
    def __init__(self, status):
        super().__init__(f"HTTP {status}: quotaExceeded key=SECRET123 https://googleapis.com/?key=SECRET123")
        self.resp = SimpleNamespace(status=status)


class _Request:
    def __init__(self, item):
        self.item = item

    def execute(self):
        if isinstance(self.item, Exception):
            raise self.item
        return self.item


class _Endpoint:
    def __init__(self, service, name):
        self.service = service
        self.name = name

    def list(self, **kwargs):
        getattr(self.service, f"{self.name}_kwargs").append(kwargs)
        queue = getattr(self.service, f"{self.name}_responses")
        item = queue.popleft() if queue else {"items": []}
        return _Request(item)


class FakeService:
    """Records every call; responses are queued in call order."""

    def __init__(self):
        self.search_responses = deque()
        self.videos_responses = deque()
        self.channels_responses = deque()
        self.search_kwargs = []
        self.videos_kwargs = []
        self.channels_kwargs = []

    def queue_search(self, response):
        self.search_responses.append(response)

    def queue_videos(self, response):
        self.videos_responses.append(response)

    def queue_channels(self, response):
        self.channels_responses.append(response)

    def search(self):
        return _Endpoint(self, "search")

    def videos(self):
        return _Endpoint(self, "videos")

    def channels(self):
        return _Endpoint(self, "channels")


def _search_page(items):
    return {"items": [
        {"id": {"videoId": video_id}, "snippet": {
            "title": f"title {video_id}", "channelId": f"UC_{video_id}",
            "channelTitle": f"channel {video_id}", "publishedAt": published,
        }}
        for video_id, published in items
    ]}


def _video_page(items):
    return {"items": [
        {"id": video_id,
         "snippet": {"title": f"title {video_id}", "channelId": f"UC_{video_id}",
                     "channelTitle": f"channel {video_id}", "publishedAt": published},
         "contentDetails": {"duration": duration},
         "statistics": stats}
        for video_id, published, duration, stats in items
    ]}


def _config(**overrides):
    base = {"queries": ("cold war signals",), "own_channel_id": "UC_own"}
    base.update(overrides)
    return NicheResearchConfig(**base)


def _run(service, **overrides):
    return research_niche(service, _config(**overrides), today=TODAY, now=NOW)


class DurationTests(unittest.TestCase):
    def test_iso8601_duration_boundaries(self):
        self.assertEqual(parse_duration_seconds("PT59S"), 59)
        self.assertEqual(parse_duration_seconds("PT60S"), 60)
        self.assertEqual(parse_duration_seconds("PT1M"), 60)
        self.assertEqual(parse_duration_seconds("PT1M1S"), 61)
        self.assertEqual(parse_duration_seconds("PT1H"), 3600)
        self.assertEqual(parse_duration_seconds("PT2M30S"), 150)

    def test_iso8601_duration_rejects_garbage(self):
        for bad in ("", "garbage", "PT", "P1D", "PT-30S", "PT30X", None):
            self.assertIsNone(parse_duration_seconds(bad), bad)

    def test_only_actual_60_seconds_or_less_are_kept(self):
        service = FakeService()
        service.queue_search(_search_page([("a", "2026-11-01T00:00:00Z"),
                                           ("b", "2026-11-02T00:00:00Z"),
                                           ("c", "2026-11-03T00:00:00Z"),
                                           ("d", "2026-11-04T00:00:00Z")]))
        service.queue_videos(_video_page([
            ("a", "2026-11-01T00:00:00Z", "PT45S", {"viewCount": "10"}),
            ("b", "2026-11-02T00:00:00Z", "PT60S", {"viewCount": "20"}),
            ("c", "2026-11-03T00:00:00Z", "PT61S", {"viewCount": "30"}),
            ("d", "2026-11-04T00:00:00Z", "PT3M", {"viewCount": "40"}),
        ]))

        result = _run(service)

        self.assertEqual([video["video_id"] for video in result.videos], ["b", "a"])
        self.assertEqual(result.over_60s, 2)
        self.assertEqual(result.duration_unknown, 0)
        self.assertEqual(result.status, "ready")

    def test_unparseable_and_missing_durations_are_dropped_and_counted(self):
        service = FakeService()
        service.queue_search(_search_page([("a", "2026-11-01T00:00:00Z"), ("b", "2026-11-02T00:00:00Z")]))
        service.queue_videos(_video_page([
            ("a", "2026-11-01T00:00:00Z", "garbage", {"viewCount": "10"}),
            ("b", "2026-11-02T00:00:00Z", None, {"viewCount": "20"}),
        ]))

        result = _run(service)

        self.assertEqual(result.videos, ())
        self.assertEqual(result.duration_unknown, 2)
        self.assertEqual(result.status, "no_results")


class BudgetAndBatchingTests(unittest.TestCase):
    def test_max_results_is_clamped_to_the_videos_batch_size(self):
        config = _config(max_results_per_query=500)
        self.assertEqual(config.normalized().max_results_per_query, 50)

    def test_videos_list_is_batched_in_50s_and_ids_stay_within_one_batch(self):
        service = FakeService()
        first = [(f"v{i:02d}", "2026-11-01T00:00:00Z") for i in range(30)]
        service.queue_search(_search_page(first))
        service.queue_videos(_video_page([(vid, pub, "PT30S", {"viewCount": "1"}) for vid, pub in first]))
        second = [(f"w{i:02d}", "2026-11-02T00:00:00Z") for i in range(30)]
        service.queue_search(_search_page(second))
        service.queue_videos(_video_page([(vid, pub, "PT30S", {"viewCount": "1"}) for vid, pub in second]))

        result = _run(service, queries=("alpha", "beta"), max_calls=10)

        self.assertEqual(len(service.videos_kwargs), 2)
        for kwargs, expected in zip(service.videos_kwargs, (first, second)):
            self.assertLessEqual(len(kwargs["id"].split(",")), 50)
            self.assertEqual(kwargs["id"].split(","), [vid for vid, _ in expected])

    def test_call_budget_truncates_unreached_queries(self):
        service = FakeService()
        service.queue_search(_search_page([("a", "2026-11-01T00:00:00Z")]))
        service.queue_videos(_video_page([("a", "2026-11-01T00:00:00Z", "PT30S", {"viewCount": "1"})]))

        result = _run(service, queries=("alpha", "beta", "gamma"), max_calls=2)

        self.assertEqual(result.calls_used, 2)
        self.assertTrue(result.truncated)
        self.assertEqual(result.status, "partial")
        self.assertEqual([kwargs["q"] for kwargs in service.search_kwargs], ["alpha"])
        self.assertTrue(any("budget" in error["message"] for error in result.errors))
        self.assertTrue(any("budget" in caveat.lower() for caveat in result.caveats))

    def test_max_calls_is_clamped_to_a_sane_ceiling(self):
        self.assertEqual(_config(max_calls=0).normalized().max_calls, 1)
        self.assertEqual(_config(max_calls=10_000).normalized().max_calls, 100)

    def test_invalid_order_is_a_config_error(self):
        with self.assertRaises(ValueError):
            _config(order="definitely-not-an-order").normalized()


class OwnChannelTests(unittest.TestCase):
    def test_own_channel_is_excluded_before_statistics_are_fetched(self):
        service = FakeService()
        page = {"items": [
            {"id": {"videoId": "mine"}, "snippet": {"channelId": "UC_own", "publishedAt": "2026-11-01T00:00:00Z"}},
            {"id": {"videoId": "theirs"}, "snippet": {"channelId": "UC_theirs", "publishedAt": "2026-11-02T00:00:00Z"}},
        ]}
        service.queue_search(page)
        service.queue_videos(_video_page([("theirs", "2026-11-02T00:00:00Z", "PT30S", {"viewCount": "1"})]))

        result = _run(service)

        self.assertEqual(service.videos_kwargs[0]["id"], "theirs")
        self.assertEqual(result.excluded_own_channel, 1)
        self.assertEqual([video["video_id"] for video in result.videos], ["theirs"])

    def test_own_channel_is_resolved_with_one_read_only_channels_call(self):
        service = FakeService()
        service.queue_channels({"items": [{"id": "UC_mine"}]})
        service.queue_search(_search_page([("a", "2026-11-01T00:00:00Z")]))
        service.queue_videos(_video_page([("a", "2026-11-01T00:00:00Z", "PT30S", {"viewCount": "1"})]))

        result = _run(service, own_channel_id=None)

        self.assertEqual(service.channels_kwargs, [{"part": "id", "mine": True, "maxResults": 1}])
        self.assertEqual(result.own_channel_id, "UC_mine")
        self.assertEqual(result.calls_used, 3)

    def test_own_channel_lookup_failure_keeps_data_but_flags_the_gap(self):
        service = FakeService()
        service.queue_channels(FakeHttpError(403))
        service.queue_search(_search_page([("a", "2026-11-01T00:00:00Z")]))
        service.queue_videos(_video_page([("a", "2026-11-01T00:00:00Z", "PT30S", {"viewCount": "1"})]))

        result = _run(service, own_channel_id=None)

        self.assertEqual(result.status, "partial")
        self.assertEqual(result.videos[0]["video_id"], "a")
        self.assertTrue(any("own channel" in caveat for caveat in result.caveats))
        self.assertTrue(any(error["context"] == "channels.list" for error in result.errors))


class FilteringSortingAndStatisticsTests(unittest.TestCase):
    def test_videos_are_sorted_newest_first_and_keep_their_search_rank(self):
        service = FakeService()
        service.queue_search(_search_page([("old", "2026-10-01T00:00:00Z"),
                                           ("new", "2026-11-10T00:00:00Z"),
                                           ("mid", "2026-10-20T00:00:00Z")]))
        service.queue_videos(_video_page([
            ("old", "2026-10-01T00:00:00Z", "PT30S", {"viewCount": "100"}),
            ("new", "2026-11-10T00:00:00Z", "PT30S", {"viewCount": "300"}),
            ("mid", "2026-10-20T00:00:00Z", "PT30S", {"viewCount": "200"}),
        ]))

        result = _run(service)

        self.assertEqual([video["video_id"] for video in result.videos], ["new", "mid", "old"])
        self.assertEqual({video["video_id"]: video["search_rank"] for video in result.videos},
                         {"old": 1, "new": 2, "mid": 3})

    def test_statistics_are_parsed_and_hidden_counts_are_missing_not_zero(self):
        service = FakeService()
        service.queue_search(_search_page([("a", "2026-11-01T00:00:00Z"), ("b", "2026-11-02T00:00:00Z")]))
        service.queue_videos({"items": [
            {"id": "a",
             "snippet": {"title": "a", "channelId": "UC_a", "publishedAt": "2026-11-01T00:00:00Z"},
             "contentDetails": {"duration": "PT30S"},
             "statistics": {"viewCount": "1234", "likeCount": "56", "commentCount": "7"}},
            {"id": "b",
             "snippet": {"title": "b", "channelId": "UC_b", "publishedAt": "2026-11-02T00:00:00Z"},
             "contentDetails": {"duration": "PT30S"},
             "statistics": {"viewCount": "999", "likeCountHidden": True}},
        ]})

        result = _run(service)
        by_id = {video["video_id"]: video for video in result.videos}

        self.assertEqual(by_id["a"]["view_count"], 1234)
        self.assertEqual(by_id["a"]["like_count"], 56)
        self.assertEqual(by_id["a"]["comment_count"], 7)
        self.assertFalse(by_id["a"]["hidden_statistics"])
        self.assertEqual(by_id["b"]["view_count"], 999)
        self.assertIsNone(by_id["b"]["like_count"])
        self.assertIsNone(by_id["b"]["comment_count"])
        self.assertTrue(by_id["b"]["hidden_statistics"])
        self.assertEqual(result.evidence[0]["videos_with_hidden_statistics"], 1)

    def test_missing_requested_videos_are_reported_not_silently_dropped(self):
        service = FakeService()
        service.queue_search(_search_page([("a", "2026-11-01T00:00:00Z"), ("gone", "2026-11-02T00:00:00Z")]))
        service.queue_videos(_video_page([("a", "2026-11-01T00:00:00Z", "PT30S", {"viewCount": "1"})]))

        result = _run(service)

        self.assertEqual(result.status, "partial")
        self.assertTrue(any("not returned" in error["message"] for error in result.errors))


class NoResultsAndErrorTests(unittest.TestCase):
    def test_empty_search_yields_no_results_but_a_complete_report(self):
        service = FakeService()  # no queued responses -> {"items": []}

        result = _run(service)

        self.assertEqual(result.status, "no_results")
        self.assertEqual(result.videos, ())
        self.assertEqual(result.evidence[0]["videos_sampled"], 0)
        self.assertEqual(result.evidence[0]["view_count"], None)
        payload = result.to_dict()
        json.dumps(payload)
        self.assertEqual(payload["schema"], SCHEMA)

    def test_search_error_is_reported_without_leaking_credentials(self):
        service = FakeService()
        service.queue_search(FakeHttpError(403))

        result = _run(service)

        self.assertEqual(result.status, "error")
        raw = json.dumps(result.to_dict())
        self.assertIn("HTTP 403", raw)
        self.assertNotIn("SECRET123", raw)
        self.assertNotIn("googleapis.com/?key=", raw)
        self.assertNotIn("quotaExceeded", raw)

    def test_one_failing_query_does_not_sink_the_others(self):
        service = FakeService()
        service.queue_search(FakeHttpError(500))
        service.queue_search(_search_page([("a", "2026-11-01T00:00:00Z")]))
        service.queue_videos(_video_page([("a", "2026-11-01T00:00:00Z", "PT30S", {"viewCount": "1"})]))

        result = _run(service, queries=("broken niche", "working niche"))

        self.assertEqual(result.status, "partial")
        self.assertEqual([video["query"] for video in result.videos], ["working niche"])
        self.assertEqual([error["query"] for error in result.errors], ["broken niche"])

    def test_generic_failures_do_not_leak_exception_text(self):
        service = FakeService()
        service.queue_search(RuntimeError("connection to key=SECRET123 failed"))

        result = _run(service)

        self.assertEqual(result.status, "error")
        self.assertNotIn("SECRET123", json.dumps(result.to_dict()))


class ProvenanceAndOutputTests(unittest.TestCase):
    def test_report_carries_full_provenance(self):
        service = FakeService()
        service.queue_search(_search_page([("a", "2026-11-01T00:00:00Z")]))
        service.queue_videos(_video_page([("a", "2026-11-01T00:00:00Z", "PT30S",
                                           {"viewCount": "10", "likeCount": "1", "commentCount": "2"})]))

        result = _run(service)
        payload = result.to_dict()

        self.assertEqual(payload["schema"], SCHEMA)
        self.assertEqual(payload["sample_window"]["published_after"], "2026-08-16T00:00:00Z")
        self.assertEqual(payload["sample_window"]["published_before"], "2026-11-14T00:00:00Z")
        self.assertEqual(payload["sample_window"]["window_days"], 90)
        self.assertEqual(payload["input"]["queries"], ["cold war signals"])
        self.assertEqual(payload["calls"], {"budget": 12, "used": 2, "truncated": False})
        self.assertTrue(payload["sources"])
        self.assertTrue(all(source["public_only"] for source in payload["sources"]))
        self.assertTrue(all("accessed_at" in source for source in payload["sources"]))
        self.assertTrue(payload["caveats"])
        self.assertTrue(any("selection bias" in caveat for caveat in payload["caveats"]))
        self.assertTrue(any("public" in caveat for caveat in payload["caveats"]))
        self.assertIn("Do not copy", payload["planner_use"])
        video = payload["videos"][0]
        self.assertEqual(video["source"], "youtube_data_api_v3")
        self.assertEqual(video["url"], "https://www.youtube.com/watch?v=a")
        self.assertNotIn("retention", video)
        self.assertNotIn("watch_time", video)

    def test_private_output_path_round_trips_json(self):
        service = FakeService()
        service.queue_search(_search_page([("a", "2026-11-01T00:00:00Z")]))
        service.queue_videos(_video_page([("a", "2026-11-01T00:00:00Z", "PT30S", {"viewCount": "1"})]))
        with TemporaryDirectory() as folder:
            output = Path(folder) / "niche.json"
            result = run(_config(output_path=output), service=service, today=TODAY, now=NOW)

            self.assertEqual(result.output_path, str(output))
            payload = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual(payload["status"], "ready")
            self.assertEqual(payload["output_path"], str(output))

    def test_output_into_the_repository_is_refused(self):
        service = FakeService()
        repo_output = Path(__file__).resolve().parents[1] / "niche_research.json"
        with TemporaryDirectory():
            with self.assertRaises(ValueError):
                run(_config(output_path=repo_output), service=service, today=TODAY, now=NOW)
        self.assertFalse(repo_output.exists())

    def test_empty_queries_make_no_api_calls_and_stay_explicit(self):
        service = FakeService()

        result = research_niche(service, _config(queries=("", "   ")), today=TODAY, now=NOW)

        self.assertEqual(result.status, "no_queries")
        self.assertEqual(result.calls_used, 0)
        self.assertEqual(service.search_kwargs, [])
        self.assertIn("No queries", result.caveats[-1])

    def test_duplicate_queries_are_collapsed_preserving_order(self):
        service = FakeService()
        service.queue_search(_search_page([("a", "2026-11-01T00:00:00Z")]))
        service.queue_videos(_video_page([("a", "2026-11-01T00:00:00Z", "PT30S", {"viewCount": "1"})]))

        result = _run(service, queries=("signals", "signals", "haunted"))

        self.assertEqual([kwargs["q"] for kwargs in service.search_kwargs], ["signals", "haunted"])
        self.assertEqual(tuple(block["query"] for block in result.evidence), ("signals", "haunted"))


if __name__ == "__main__":
    unittest.main()

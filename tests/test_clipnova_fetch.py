"""Offline tests for ClipNova trending clip auto-discovery."""

import contextlib
import io
import json
import os
import unittest
from unittest.mock import patch

from pipeline.clipnova.fetch import (
    FetchError,
    _iso8601_to_seconds,
    _youtube_api_key,
    fetch_trending_sources,
)
from pipeline.clipnova.models import ClipSource


def _yt_item(video_id: str, title: str, duration: str, views: int) -> dict:
    return {
        "id": video_id,
        "snippet": {
            "title": title,
            "liveBroadcastContent": "none",
        },
        "contentDetails": {"duration": duration},
        "statistics": {"viewCount": str(views)},
    }


def _fake_urlopen(items: list):
    payload = json.dumps({"items": items}).encode()

    class FakeResponse:
        def __init__(self):
            self._stream = io.BytesIO(payload)

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self, *args, **kwargs):
            return self._stream.read()

    return lambda request, **kwargs: FakeResponse()


class TestYouTubeFetch(unittest.TestCase):
    def setUp(self):
        self._env = dict(os.environ)
        os.environ.pop("TWITCH_CLIENT_ID", None)
        os.environ.pop("TWITCH_CLIENT_SECRET", None)
        os.environ["YOUTUBE_API_KEY"] = "test-key"

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self._env)

    def test_fetches_and_orders_trending_gaming_videos(self):
        items = [
            _yt_item("v1", "Low views clip", "PT1M", 100),
            _yt_item("v2", "Top trending clip", "PT2M", 9000),
            _yt_item("v3", "Mid clip", "PT3M", 500),
        ]

        with patch(
            "pipeline.clipnova.fetch.urllib.request.urlopen",
            _fake_urlopen(items),
        ):
            sources = fetch_trending_sources(max_clips=2, max_source_minutes=30, region="US")

        self.assertEqual(len(sources), 2)
        self.assertEqual(sources[0].clip_id, "Top-trending-clip")
        self.assertEqual(sources[0].download_url, "https://www.youtube.com/watch?v=v2")
        self.assertTrue(sources[0].needs_download)

    def test_skips_live_streams_and_long_videos(self):
        items = [
            _yt_item("live1", "Live stream", "PT1H", 99999),
            _yt_item("long1", "Two hour vod", "PT2H", 5000),
            _yt_item("good1", "Good clip", "PT2M", 300),
        ]
        items[0]["snippet"]["liveBroadcastContent"] = "live"

        with patch(
            "pipeline.clipnova.fetch.urllib.request.urlopen",
            _fake_urlopen(items),
        ):
            sources = fetch_trending_sources(max_clips=3, max_source_minutes=30, region="US")

        self.assertEqual([s.clip_id for s in sources], ["Good-clip"])

    def test_missing_api_key_raises(self):
        with (
            patch("pipeline.clipnova.fetch._load_env", return_value=None),
            patch.dict(os.environ, {}, clear=False),
        ):
            os.environ.pop("YOUTUBE_API_KEY", None)
            with self.assertRaises(FetchError):
                _youtube_api_key()

    def test_iso8601_duration_parsing(self):
        self.assertEqual(_iso8601_to_seconds("PT1H2M3S"), 3723)
        self.assertEqual(_iso8601_to_seconds("PT2M"), 120)
        self.assertEqual(_iso8601_to_seconds("PT45S"), 45)
        self.assertEqual(_iso8601_to_seconds(""), 0)

    def test_empty_response_raises_fetch_error(self):
        with patch(
            "pipeline.clipnova.fetch.urllib.request.urlopen",
            _fake_urlopen([]),
        ):
            with self.assertRaises(FetchError):
                fetch_trending_sources()

    def test_fetch_excludes_used_clips_by_key(self):
        from pipeline.clipnova.used_clips import source_key

        def _fake_fetch_youtube(max_clips, max_source_minutes, region, exclude_keys=None):
            used = source_key(ClipSource(clip_id="used", download_url="https://www.youtube.com/watch?v=used1"))
            fresh = ClipSource(
                clip_id="fresh",
                download_url="https://www.youtube.com/watch?v=fresh1",
                title="Fresh",
            )
            return [ClipSource(clip_id="used", download_url="https://www.youtube.com/watch?v=used1", title="Used"), fresh]

        buffer = io.StringIO()
        with (
            patch("pipeline.clipnova.fetch._load_env"),
            patch.dict("os.environ", {"TWITCH_CLIENT_ID": "", "TWITCH_CLIENT_SECRET": ""}, clear=False),
            patch("pipeline.clipnova.fetch._fetch_youtube", _fake_fetch_youtube),
            contextlib.redirect_stdout(buffer),
        ):
            sources = fetch_trending_sources(
                max_clips=3,
                max_source_minutes=30,
                region="US",
                exclude_keys={"https://www.youtube.com/watch?v=used1"},
            )

        self.assertEqual([s.clip_id for s in sources], ["fresh"])


class TestTwitchFetch(unittest.TestCase):
    def setUp(self):
        self._env = dict(os.environ)
        os.environ["YOUTUBE_API_KEY"] = "test-key"
        os.environ["TWITCH_CLIENT_ID"] = "client-id"
        os.environ["TWITCH_CLIENT_SECRET"] = "client-secret"

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self._env)

    def test_twitch_sources_are_appended_when_credentials_present(self):
        games_resp = {"data": [{"id": "g1", "name": "Valorant"}]}
        clips_resp = {
            "data": [
                {
                    "id": "c1",
                    "url": "https://clips.twitch.tv/ClutchMoment",
                    "title": "Clutch ace",
                }
            ]
        }

        def fake_twitch_get(url, headers):
            if "/games/top" in url:
                return games_resp
            return clips_resp

        with (
            patch(
                "pipeline.clipnova.fetch.urllib.request.urlopen",
                _fake_urlopen([]),
            ),
            patch("pipeline.clipnova.fetch._twitch_get", fake_twitch_get),
            patch("pipeline.clipnova.fetch._twitch_app_token", return_value="tok"),
        ):
            sources = fetch_trending_sources(max_clips=3, max_source_minutes=30, region="US")

        twitch_sources = [s for s in sources if s.clip_id.startswith("twitch-")]
        self.assertEqual(len(twitch_sources), 1)
        self.assertEqual(twitch_sources[0].download_url, "https://clips.twitch.tv/ClutchMoment")


if __name__ == "__main__":
    unittest.main()

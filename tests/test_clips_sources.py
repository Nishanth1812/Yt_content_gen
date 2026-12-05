"""Offline tests for clips intake, validation and source acquisition."""

from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from pipeline.clipnova.download import (
    DownloadError,
    _youtube_dlp_options,
    download_youtube_video,
    select_youtube_format,
)
from pipeline.clips.sources import (
    MAX_SOURCE_BYTES,
    SourceError,
    acquire_source,
    apply_source_files,
    canonical_video_id,
    read_sources,
    source_request,
)


ID_A = "abcdefghijk"
ID_B = "12345678901"


def _probe(duration: float = 600.0, has_audio: bool = True, width: int = 1920, height: int = 1080) -> dict:
    return {
        "duration_seconds": duration,
        "width": width,
        "height": height,
        "fps": 30.0,
        "has_audio": has_audio,
        "video_codec": "h264",
        "audio_codec": "aac" if has_audio else "",
        "bitrate": 3_000_000,
        "size_bytes": 1024,
    }


def _meta(video_id: str = ID_A, **overrides) -> dict:
    info = {
        "id": video_id,
        "title": "A supplied video",
        "uploader": "@creator",
        "channel": "Creator Channel",
        "categories": ["Entertainment"],
        "duration": 600.0,
        "live_status": "not_live",
        "is_live": False,
    }
    info.update(overrides)
    return info


def _fake_download(url: str, destination_dir: Path, video_id: str, **kwargs) -> Path:
    path = Path(destination_dir) / f"{video_id}.mp4"
    path.write_bytes(b"x" * 1024)
    return path


class TestCanonicalVideoId(unittest.TestCase):
    def test_watch_shorts_and_short_link_share_one_id(self):
        urls = [
            f"https://www.youtube.com/watch?v={ID_A}",
            f"https://youtube.com/shorts/{ID_A}?feature=share#fragment",
            f"https://youtu.be/{ID_A}?t=12",
        ]
        self.assertEqual([canonical_video_id(url) for url in urls], [ID_A] * 3)

    def test_irrelevant_query_is_stripped_but_playlist_parameter_is_accepted(self):
        url = f"https://www.youtube.com/watch?si=abc&v={ID_A}&list=PL123&t=30"
        self.assertEqual(canonical_video_id(url), ID_A)
        request = source_request(url)
        self.assertEqual(request.url, f"https://www.youtube.com/watch?v={ID_A}")
        self.assertEqual(request.video_id, ID_A)

    def test_rejects_spoofed_hosts_userinfo_ports_playlists_and_bad_ids(self):
        bad_urls = [
            f"https://youtube.com.evil.example/watch?v={ID_A}",
            f"https://notyoutube.com/watch?v={ID_A}",
            f"https://user:pass@youtube.com/watch?v={ID_A}",
            f"https://www.youtube.com:8443/watch?v={ID_A}",
            "https://www.youtube.com/playlist?list=PL123",
            f"https://www.youtube.com/watch?v=short",
            f"https://www.youtube.com/watch?v={ID_A}/extra",
            f"https://www.youtube.com/embed/{ID_A}",
            f"https://youtu.be/{ID_A}/extra",
            "not-a-url",
        ]
        for url in bad_urls:
            with self.subTest(url=url), self.assertRaises(SourceError):
                canonical_video_id(url)


class TestReadSources(unittest.TestCase):
    def _write_list(self, root: Path, text: str, *, bom: bool = False) -> Path:
        path = root / "urls.txt"
        prefix = "\ufeff" if bom else ""
        path.write_text(prefix + text, encoding="utf-8")
        return path

    def test_mixed_list_with_overrides_deduplicates_in_first_seen_order(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = self._write_list(
                Path(temp_dir),
                "\n".join(
                    [
                        "# list of supplied videos",
                        "",
                        f"https://www.youtube.com/watch?v={ID_A}\tgaming",
                        f"https://youtu.be/{ID_A}",
                        f"https://youtube.com/shorts/{ID_B}\tnon-gaming",
                        f"https://www.youtube.com/watch?v={ID_B}&list=PL1\t",
                    ]
                ),
            )
            batch = read_sources(path)

        self.assertEqual(batch.errors, ())
        self.assertEqual([r.video_id for r in batch.requests], [ID_A, ID_B])
        self.assertEqual([r.kind for r in batch.requests], ["gaming", "non-gaming"])

    def test_bom_comments_and_blank_lines_are_tolerated(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = self._write_list(
                Path(temp_dir),
                f"  # note\n\nhttps://youtu.be/{ID_A}\n",
                bom=True,
            )
            batch = read_sources(path)
        self.assertEqual([r.video_id for r in batch.requests], [ID_A])

    def test_invalid_rows_are_reported_without_dropping_valid_ones(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = self._write_list(
                Path(temp_dir),
                "\n".join(
                    [
                        "https://evil.example/watch?v=bad",
                        f"https://youtu.be/{ID_A}\tgaming",
                        f"https://youtu.be/{ID_B}\tsometimes",
                        f"https://www.youtube.com/watch?v={ID_B}",
                    ]
                ),
            )
            batch = read_sources(path)

        self.assertEqual([r.video_id for r in batch.requests], [ID_A, ID_B])
        self.assertEqual(len(batch.errors), 2)
        self.assertIn("line 1", batch.errors[0])
        self.assertIn("line 3", batch.errors[1])

    def test_missing_list_raises_source_error(self):
        with self.assertRaises(SourceError):
            read_sources(Path("does-not-exist.txt"))


class TestApplySourceFiles(unittest.TestCase):
    def test_absolute_and_relative_paths_with_attribution(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            absolute = root / "absolute.mp4"
            absolute.write_bytes(b"video")
            relative = root / "copies" / "relative.mp4"
            relative.parent.mkdir()
            relative.write_bytes(b"video")
            map_path = root / "sources.json"
            map_path.write_text(
                json.dumps(
                    {
                        ID_A: {"path": str(absolute), "creator": "@gamer", "title": "A win"},
                        ID_B: {"path": "copies/relative.mp4"},
                        "unknownid01": {"path": str(absolute)},
                    }
                ),
                encoding="utf-8",
            )
            requests = (source_request(f"https://youtu.be/{ID_A}", "gaming"),
                        source_request(f"https://youtu.be/{ID_B}"))

            updated = apply_source_files(requests, map_path)

        self.assertEqual([r.local_path for r in updated], [absolute, relative])
        self.assertEqual(updated[0].creator, "@gamer")
        self.assertEqual(updated[0].title, "A win")
        self.assertEqual(updated[0].kind, "gaming")
        self.assertIsNone(updated[1].creator)
        self.assertEqual(updated[1].video_id, ID_B)

    def test_missing_map_or_mapped_file_raises_source_error(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            request = source_request(f"https://youtu.be/{ID_A}")
            with self.assertRaises(SourceError):
                apply_source_files((request,), root / "missing.json")
            map_path = root / "sources.json"
            map_path.write_text(
                json.dumps({ID_A: {"path": "copies/gone.mp4"}}), encoding="utf-8"
            )
            with self.assertRaises(SourceError):
                apply_source_files((request,), map_path)

    def test_none_map_leaves_requests_unchanged(self):
        request = source_request(f"https://youtu.be/{ID_A}")
        self.assertEqual(apply_source_files((request,), None), (request,))


class TestAcquireSource(unittest.TestCase):
    def setUp(self):
        self._temp = tempfile.TemporaryDirectory()
        self.work_dir = Path(self._temp.name) / "work"
        self.work_dir.mkdir()
        self.request = source_request(f"https://www.youtube.com/watch?v={ID_A}&list=PL1")

    def tearDown(self):
        self._temp.cleanup()

    def test_remote_source_is_downloaded_once_kind_from_category_and_provenance_written(self):
        with (
            patch("pipeline.clips.sources.fetch_youtube_metadata", return_value=_meta(categories=["Gaming"])) as fetch,
            patch("pipeline.clips.sources.download_youtube_video", side_effect=_fake_download) as download,
            patch("pipeline.clips.sources.probe_video", return_value=_probe()),
        ):
            media = acquire_source(self.request, self.work_dir)

        self.assertEqual(media.video_id, ID_A)
        self.assertEqual(media.url, f"https://www.youtube.com/watch?v={ID_A}")
        self.assertEqual(media.kind, "gaming")
        self.assertEqual(media.creator, "@creator")
        self.assertEqual(media.title, "A supplied video")
        self.assertTrue(media.has_audio)
        self.assertEqual(len(media.sha256), 64)
        self.assertTrue(media.path.is_file())
        fetch.assert_called_once()
        download.assert_called_once()
        self.assertEqual(download.call_args.args[0], self.request.url)
        record = json.loads(
            (self.work_dir / "sources" / ID_A / "provenance.json").read_text(encoding="utf-8")
        )
        self.assertEqual(record["status"], "validated")
        self.assertEqual(record["category"], "Gaming")
        self.assertEqual(record["sha256"], media.sha256)
        self.assertEqual(record["duration_seconds"], 600.0)

    def test_explicit_kind_overrides_category_and_unknown_category_is_unclassified(self):
        for request_kind, categories, expected in [
            ("non-gaming", ["Gaming"], "non-gaming"),
            (None, ["Entertainment"], "unclassified"),
            (None, [], "unclassified"),
        ]:
            with self.subTest(request_kind=request_kind, categories=categories):
                with (
                    patch("pipeline.clips.sources.fetch_youtube_metadata", return_value=_meta(categories=categories)),
                    patch("pipeline.clips.sources.download_youtube_video", side_effect=_fake_download),
                    patch("pipeline.clips.sources.probe_video", return_value=_probe()),
                ):
                    request = source_request(self.request.url, request_kind)
                    media = acquire_source(request, self.work_dir / expected)
                self.assertEqual(media.kind, expected)

    def test_metadata_is_passed_to_downloader_for_format_selection(self):
        info = _meta()
        info["formats"] = [
            {"height": 1080, "vcodec": "av01", "acodec": "none", "filesize_approx": 2_100_000_000},
            {"height": 720, "vcodec": "av01", "acodec": "none", "filesize_approx": 1_700_000_000},
            {"vcodec": "none", "acodec": "mp4a", "filesize_approx": 100_000_000},
        ]
        with (
            patch("pipeline.clips.sources.fetch_youtube_metadata", return_value=info),
            patch("pipeline.clips.sources.download_youtube_video", side_effect=_fake_download) as download,
            patch("pipeline.clips.sources.probe_video", return_value=_probe()),
        ):
            acquire_source(self.request, self.work_dir)
        self.assertIs(download.call_args.kwargs["info"], info)
        self.assertEqual(download.call_args.kwargs["max_bytes"], 2 * 1024 ** 3)

    def test_returned_id_mismatch_is_rejected_before_download(self):
        with (
            patch("pipeline.clips.sources.fetch_youtube_metadata", return_value=_meta("otherid0001")),
            patch("pipeline.clips.sources.download_youtube_video") as download,
        ):
            with self.assertRaisesRegex(SourceError, "returned video ID"):
                acquire_source(self.request, self.work_dir)
        download.assert_not_called()

    def test_live_source_is_rejected_before_download(self):
        with (
            patch("pipeline.clips.sources.fetch_youtube_metadata", return_value=_meta(live_status="live", is_live=True)),
            patch("pipeline.clips.sources.download_youtube_video") as download,
        ):
            with self.assertRaisesRegex(SourceError, "live"):
                acquire_source(self.request, self.work_dir)
        download.assert_not_called()

    def test_three_hour_cap_accepts_the_pilot_length_and_rejects_more(self):
        for duration, accepted in [(7439, True), (3 * 3600 + 1, False)]:
            with self.subTest(duration=duration):
                with (
                    patch("pipeline.clips.sources.fetch_youtube_metadata", return_value=_meta(duration=duration)),
                    patch("pipeline.clips.sources.download_youtube_video", side_effect=_fake_download) as download,
                    patch("pipeline.clips.sources.probe_video", return_value=_probe(duration=duration)),
                ):
                    if accepted:
                        media = acquire_source(self.request, self.work_dir / str(duration))
                        self.assertEqual(media.duration_seconds, duration)
                        download.assert_called_once()
                    else:
                        with self.assertRaisesRegex(SourceError, "3 hour"):
                            acquire_source(self.request, self.work_dir / str(duration))
                        download.assert_not_called()

    def test_oversize_staged_download_is_rejected(self):
        with (
            patch("pipeline.clips.sources.fetch_youtube_metadata", return_value=_meta()),
            patch("pipeline.clips.sources.download_youtube_video", side_effect=_fake_download),
            patch("pipeline.clips.sources.probe_video", return_value=_probe()),
            patch("pipeline.clips.sources.MAX_SOURCE_BYTES", 16),
        ):
            with self.assertRaisesRegex(SourceError, "2 GiB"):
                acquire_source(self.request, self.work_dir)
        record = json.loads(
            (self.work_dir / "sources" / ID_A / "provenance.json").read_text(encoding="utf-8")
        )
        self.assertEqual(record["status"], "metadata")

    def test_partial_or_unprobeable_media_is_rejected(self):
        for index, probe_result in enumerate([_probe(duration=0.0), _probe(width=0)]):
            with self.subTest(probe_result=probe_result):
                with (
                    patch("pipeline.clips.sources.fetch_youtube_metadata", return_value=_meta()),
                    patch("pipeline.clips.sources.download_youtube_video", side_effect=_fake_download),
                    patch("pipeline.clips.sources.probe_video", return_value=probe_result),
                ):
                    with self.assertRaises(SourceError):
                        acquire_source(self.request, self.work_dir / f"attempt-{index}")

    def test_video_only_source_is_accepted_without_audio(self):
        with (
            patch("pipeline.clips.sources.fetch_youtube_metadata", return_value=_meta()),
            patch("pipeline.clips.sources.download_youtube_video", side_effect=_fake_download),
            patch("pipeline.clips.sources.probe_video", return_value=_probe(has_audio=False)),
        ):
            media = acquire_source(self.request, self.work_dir)
        self.assertFalse(media.has_audio)

    def test_access_failure_suggests_local_copy(self):
        failure = DownloadError(f"{ID_A}: Private video. Sign in if you have been granted access")
        with (
            patch("pipeline.clips.sources.fetch_youtube_metadata", side_effect=failure),
            patch("pipeline.clips.sources.download_youtube_video") as download,
        ):
            with self.assertRaisesRegex(SourceError, "--source-files"):
                acquire_source(self.request, self.work_dir)
        download.assert_not_called()

    def test_validated_cache_is_reused_only_when_hash_matches(self):
        with (
            patch("pipeline.clips.sources.fetch_youtube_metadata", return_value=_meta()),
            patch("pipeline.clips.sources.download_youtube_video", side_effect=_fake_download) as download,
            patch("pipeline.clips.sources.probe_video", return_value=_probe()),
        ):
            first = acquire_source(self.request, self.work_dir)
        self.assertEqual(download.call_count, 1)

        with (
            patch("pipeline.clips.sources.fetch_youtube_metadata", side_effect=AssertionError("network call")),
            patch("pipeline.clips.sources.download_youtube_video", side_effect=AssertionError("network call")),
        ):
            again = acquire_source(self.request, self.work_dir)
        self.assertEqual((again.path, again.sha256, again.duration_seconds),
                         (first.path, first.sha256, first.duration_seconds))

        first.path.write_bytes(b"y" * 2048)
        with (
            patch("pipeline.clips.sources.fetch_youtube_metadata", return_value=_meta()),
            patch("pipeline.clips.sources.download_youtube_video", side_effect=_fake_download) as redownload,
            patch("pipeline.clips.sources.probe_video", return_value=_probe()),
        ):
            repaired = acquire_source(self.request, self.work_dir)
        self.assertEqual(redownload.call_count, 1)
        self.assertEqual(repaired.sha256, first.sha256)
        self.assertNotEqual(repaired.sha256, hashlib.sha256(b"y" * 2048).hexdigest())

    def test_local_fallback_uses_mapped_copy_and_writes_provenance(self):
        local = self.work_dir / "creator-copy.mp4"
        local.write_bytes(b"local bytes")
        request = source_request(self.request.url)
        request = apply_source_files(
            (request,), self._write_map(local, creator="@gamer", title="Creator copy")
        )[0]
        with (
            patch("pipeline.clips.sources.fetch_youtube_metadata", side_effect=AssertionError("network call")),
            patch("pipeline.clips.sources.download_youtube_video", side_effect=AssertionError("network call")),
            patch("pipeline.clips.sources.probe_video", return_value=_probe()) as probe,
        ):
            media = acquire_source(request, self.work_dir)
        self.assertEqual(media.path, local)
        self.assertEqual(media.creator, "@gamer")
        self.assertEqual(media.title, "Creator copy")
        self.assertEqual(media.kind, "unclassified")
        probe.assert_called_once()
        record = json.loads(
            (self.work_dir / "sources" / ID_A / "provenance.json").read_text(encoding="utf-8")
        )
        self.assertEqual(record["source_type"], "local")
        self.assertEqual(record["sha256"], media.sha256)

    def test_local_source_is_revalidated_when_the_copy_changes(self):
        local = self.work_dir / "creator-copy.mp4"
        local.write_bytes(b"first version")
        request = apply_source_files(
            (source_request(self.request.url),), self._write_map(local)
        )[0]
        with patch("pipeline.clips.sources.probe_video", return_value=_probe()):
            first = acquire_source(request, self.work_dir)
            local.write_bytes(b"second version, longer")
            second = acquire_source(request, self.work_dir)
        self.assertNotEqual(first.sha256, second.sha256)
        record = json.loads(
            (self.work_dir / "sources" / ID_A / "provenance.json").read_text(encoding="utf-8")
        )
        self.assertEqual(record["sha256"], second.sha256)

    def test_missing_local_copy_is_rejected(self):
        request = replace(
            source_request(self.request.url), local_path=self.work_dir / "gone.mp4"
        )
        with self.assertRaisesRegex(SourceError, "local copy"):
            acquire_source(request, self.work_dir)

    def _write_map(self, path: Path, creator: str | None = None, title: str | None = None) -> Path:
        map_path = self.work_dir / "source-map.json"
        entry = {"path": str(path)}
        if creator:
            entry["creator"] = creator
        if title:
            entry["title"] = title
        map_path.write_text(json.dumps({ID_A: entry}), encoding="utf-8")
        return map_path


class TestSharedDownloadOptions(unittest.TestCase):
    def test_youtube_options_keep_legacy_safety_settings(self):
        options = _youtube_dlp_options("/tmp/video.%(ext)s")
        self.assertTrue(options["noplaylist"])
        self.assertEqual(options["max_filesize"], MAX_SOURCE_BYTES)
        self.assertEqual(options["socket_timeout"], 30)
        self.assertTrue(str(options["outtmpl"]).endswith("video.%(ext)s"))

    def test_new_downloader_enforces_combined_bytes_during_transfer(self):
        class FakeDownloader:
            def __init__(self, options):
                self.progress = options["progress_hooks"][0]

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return None

            def extract_info(self, url, download):
                self.progress({"filename": "video-track", "downloaded_bytes": 75})
                self.progress({"filename": "audio-track", "downloaded_bytes": 26})
                raise AssertionError("download budget should abort before merging")

        with tempfile.TemporaryDirectory() as temp:
            with patch("pipeline.clipnova.download._load_yt_dlp", return_value=SimpleNamespace(YoutubeDL=FakeDownloader)):
                with self.assertRaisesRegex(DownloadError, "combined video and audio"):
                    download_youtube_video("https://youtu.be/" + ID_A, Path(temp), ID_A, max_bytes=100)

    def test_format_fallback_picks_smaller_rendition_before_download(self):
        def info(videos: list[tuple[int, int]], audio_size: int = 100_000_000) -> dict:
            formats = [
                {"height": height, "vcodec": "av01", "acodec": "none", "filesize_approx": size}
                for height, size in videos
            ]
            formats.append(
                {"vcodec": "none", "acodec": "mp4a", "filesize_approx": audio_size}
            )
            return {"formats": formats}

        budget = 2 * 1024 ** 3
        self.assertIn(
            "height<=1080", select_youtube_format(info([(1080, 1_000_000_000)]), budget)
        )
        smaller = select_youtube_format(
            info([(1080, 2_100_000_000), (720, 1_700_000_000)]), budget
        )
        self.assertIn("height<=720", smaller)
        self.assertNotIn("height<=1080", smaller)
        self.assertIsNone(
            select_youtube_format(info([(720, 2_100_000_000)]), budget)
        )
        self.assertIsNone(select_youtube_format({"formats": []}, budget))
        long_without_sizes = {"duration": 7439, "formats": []}
        self.assertIn(
            "height<=720", select_youtube_format(long_without_sizes, budget)
        )


if __name__ == "__main__":
    unittest.main()

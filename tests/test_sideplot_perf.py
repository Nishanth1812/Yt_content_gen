import threading
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from pipeline import chatterbox_audio_generator
from pipeline.sideplot_assets import InternetArchiveProvider, acquire
from pipeline.sideplot_planner import ScenePlan
from pipeline.sideplot_runner import _render_visuals, acquire_assets


class SideplotPerformanceTests(unittest.TestCase):
    def test_scene_encodes_run_concurrently_and_concat_stays_in_package_order(self):
        barrier = threading.Barrier(2, timeout=3)
        encoded = []
        with TemporaryDirectory() as temp:
            root = Path(temp)
            scenes = [
                {"id": f"scene_{i}", "visual_asset_id": f"asset_{i}", "start": i * 2, "end": i * 2 + 2}
                for i in range(2)
            ]
            package = {"scenes": [{"id": s["id"], "visual_motion": "static"} for s in scenes]}

            def run(command, **kwargs):
                if command[-1].endswith(".mp4") and Path(command[-1]).name.startswith("scene_"):
                    barrier.wait()
                    encoded.append(Path(command[-1]).name)

            with patch("pipeline.sideplot_runner._run", side_effect=run):
                _render_visuals(package, scenes, {f"asset_{i}": root / f"{i}.mp4" for i in range(2)}, root, 4)

        self.assertCountEqual(encoded, ["scene_000.mp4", "scene_001.mp4"])
        # The concat command follows scene order even when worker completion does not.
        commands = []

        def capture(command, **kwargs):
            commands.append(command)

        with TemporaryDirectory() as temp, patch("pipeline.sideplot_runner._run", side_effect=capture):
            root = Path(temp)
            _render_visuals(package, scenes, {f"asset_{i}": root / f"{i}.mp4" for i in range(2)}, root, 4)
        concat = next(command for command in commands if "-filter_complex" in command)
        self.assertEqual([concat[i + 1] for i, value in enumerate(concat[:-1]) if value == "-i"], [str(root / "scene_000.mp4"), str(root / "scene_001.mp4")])

    def test_acquire_uses_one_session_for_all_providers_and_restores_them(self):
        class Provider:
            session = None

        provider = Provider()
        seen = []

        def acquire_impl(*args, **kwargs):
            seen.append(provider.session)
            return "result"

        with patch("requests.Session") as session_factory, patch("pipeline.sideplot_assets._acquire", side_effect=acquire_impl):
            session = session_factory.return_value.__enter__.return_value
            result = acquire(object(), [provider], destination=Path("."), cache_dir=Path("."), asset_id="asset")
        self.assertEqual(result, "result")
        self.assertEqual(seen, [session])
        self.assertIsNone(provider.session)
        session_factory.assert_called_once_with()

    def test_cached_assets_skip_download(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            package = {
                "assets": [{"id": "visual", "type": "video", "acquisition": "direct_url", "source_url": "https://example.org/video.mp4"}],
                "scenes": [{"visual_asset_id": "visual"}], "sound_design": {},
            }
            destination = root / "cache"
            path = destination / "unused"
            # Prime the normal cache, then confirm a subsequent run does not download again.
            calls = []

            def download(url, target):
                calls.append(url)
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(b"video")

            with patch("pipeline.sideplot_runner._download", side_effect=download), patch(
                "pipeline.sideplot_runner.probe_media",
                return_value={"width": 1080, "height": 1920, "duration_seconds": 4.0, "video_codec": "h264"},
            ) as probe:
                acquire_assets(package, root / "run1", cache_dir=destination)
                acquire_assets(package, root / "run2", cache_dir=destination)
            self.assertEqual(len(calls), 1)
            probe.assert_called_once()

    def test_chatterbox_generator_is_cached_per_device(self):
        chatterbox_audio_generator._generator.cache_clear()
        self.assertIs(chatterbox_audio_generator._generator("cpu"), chatterbox_audio_generator._generator("cpu"))

    def test_archive_metadata_fetch_stops_after_requested_candidates(self):
        class Response:
            def raise_for_status(self):
                pass

            def json(self):
                return {"response": {"docs": [
                    {"identifier": "empty", "mediatype": ["audio"], "num_files": 0},
                    {"identifier": "usable", "mediatype": ["audio"], "num_files": 2},
                    {"identifier": "unused", "mediatype": ["audio"], "num_files": 2},
                ]}}

        class Session:
            def get(self, *args, **kwargs):
                return Response()

        provider = InternetArchiveProvider(session=Session())
        with patch.object(provider, "_candidate", return_value=object()) as candidate_lookup:
            results = provider.search("radio signal", media_type="audio", limit=1)
        self.assertEqual(len(results), 1)
        candidate_lookup.assert_called_once()
        self.assertEqual(candidate_lookup.call_args.args[0]["identifier"], "usable")


if __name__ == "__main__":
    unittest.main()

"""Offline tests for ClipNova CLI routing and directory creation."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from run_pipeline import build_argument_parser, run_clipnova
from pipeline.clipnova.commentary import CommentaryScript


class _FakeResult:
    success = True
    final_videos_dir = Path("unused")


def _write_thumbnail(video_path, output_path, **kwargs):
    from PIL import Image
    Image.new("RGB", (4, 4), (255, 80, 0)).save(output_path, "JPEG")
    return True


class TestClipNovaCli(unittest.TestCase):
    def setUp(self):
        export_root = tempfile.TemporaryDirectory()
        self.addCleanup(export_root.cleanup)
        environment = patch.dict("os.environ", {"YT_OUTPUT_ROOT": export_root.name})
        environment.start()
        self.addCleanup(environment.stop)

    def test_default_mode_remains_shorts(self):
        args = build_argument_parser().parse_args([])

        self.assertEqual(args.mode, "shorts")
        self.assertIsNone(args.urls)

    def test_clipnova_mode_no_longer_requires_a_url_list(self):
        args = build_argument_parser().parse_args(["--mode", "clipnova"])

        self.assertEqual(args.mode, "clipnova")
        self.assertIsNone(args.urls)

    def test_clipnova_creates_directory_layout_and_reports(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            source_path = root / "incoming.mp4"
            source_path.write_bytes(b"clip")
            clips_list = root / "clips.txt"
            clips_list.write_text(str(source_path), encoding="utf-8")

            def _fake_render(source_path, output_path, *args, **kwargs):
                output_path.write_bytes(b"rendered")
                return output_path

            def _fake_voiceover(text, output_path, **kwargs):
                output_path.write_bytes(b"audio")
                return 1.0

            from pipeline.clipnova.highlights import HighlightWindow

            with (
                patch(
                    "pipeline.clipnova.runner.detect_highlights_from_audio",
                    return_value=[
                        HighlightWindow(
                            clip_id="incoming",
                            start=0.0,
                            end=1.0,
                            energy_score=1.0,
                        )
                    ],
                ),
                patch(
                    "pipeline.clipnova.runner.generate_commentary_script",
                    return_value=CommentaryScript(
                        clip_id="incoming", text="Nice play!", tone="reaction"
                    ),
                ),
                patch("pipeline.clipnova.runner.synthesize_voiceover", _fake_voiceover),
                patch("pipeline.clipnova.runner.create_viral_gaming_clip", _fake_render),
                patch("pipeline.clipnova.runner.extract_clip_thumbnail", _write_thumbnail),
                patch("pipeline.clipnova.runner.validate_clipnova_output", return_value={"passed": True, "reason": "ok"}),
                patch("pipeline.clipnova.runner.record_used_clip"),
            ):
                exit_code = run_clipnova(clips_list, content_root=root)

            self.assertEqual(exit_code, 0)
            self.assertTrue((root / "ClipNova" / "Incoming").exists())
            self.assertTrue((root / "ClipNova" / "Working").exists())
            self.assertTrue((root / "Scripts").exists())
            self.assertTrue((root / "Final Videos").exists())
            report_path = next((root / "Scripts").glob("*/ingestion_report.json"))
            self.assertTrue(report_path.exists())
            import json

            report = json.loads(report_path.read_text(encoding="utf-8"))
            self.assertEqual(len(report["accepted"]), 1)
            self.assertTrue(Path(report["accepted"][0]["path"]).exists())
            final_dir = root / "Final Videos"
            self.assertTrue(any(final_dir.glob("*/incoming_01.mp4")))


    def test_clipnova_auto_fetches_when_no_url_list_given(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)

            def _fake_render(source_path, output_path, *args, **kwargs):
                output_path.write_bytes(b"rendered")
                return output_path

            def _fake_voiceover(text, output_path, **kwargs):
                output_path.write_bytes(b"audio")
                return 1.0

            from pipeline.clipnova.highlights import HighlightWindow
            from pipeline.clipnova.models import ClipSource

            fetched = ClipSource(
                clip_id="yt-trending-1",
                download_url="https://www.youtube.com/watch?v=auto1",
                title="Trending clip",
                game="Gaming",
                tags=("trending",),
            )

            def _fake_download(source, destination_dir):
                incoming = destination_dir / "yt-trending-1.mp4"
                incoming.write_bytes(b"clip")
                return incoming

            with (
                patch(
                    "pipeline.clipnova.runner.fetch_trending_sources",
                    return_value=[fetched],
                ),
                patch("pipeline.clipnova.runner.download_clip", _fake_download),
                patch(
                    "pipeline.clipnova.runner.detect_highlights_from_audio",
                    return_value=[
                        HighlightWindow(
                            clip_id="yt-trending-1",
                            start=0.0,
                            end=1.0,
                            energy_score=1.0,
                        )
                    ],
                ),
                patch(
                    "pipeline.clipnova.runner.generate_commentary_script",
                    return_value=CommentaryScript(
                        clip_id="yt-trending-1",
                        text="Nice play!",
                        tone="reaction",
                    ),
                ),
                patch("pipeline.clipnova.runner.synthesize_voiceover", _fake_voiceover),
                patch("pipeline.clipnova.runner.create_viral_gaming_clip", _fake_render),
                patch("pipeline.clipnova.runner.extract_clip_thumbnail", _write_thumbnail),
                patch("pipeline.clipnova.runner.validate_clipnova_output", return_value={"passed": True, "reason": "ok"}),
                patch("pipeline.clipnova.runner.record_used_clip"),
            ):
                exit_code = run_clipnova(None, content_root=root)

            self.assertEqual(exit_code, 0)
            report_path = next((root / "Scripts").glob("*/ingestion_report.json"))
            self.assertTrue(report_path.exists())
            import json

            report = json.loads(report_path.read_text(encoding="utf-8"))
            self.assertEqual(len(report["accepted"]), 1)
            final_dir = root / "Final Videos"
            self.assertTrue(any(final_dir.glob("*/yt-trending-1_01.mp4")))

    def test_clipnova_resume_parses_run_id(self):
        args = build_argument_parser().parse_args(
            ["--mode", "clipnova", "--resume", "20260818_120000_000001"]
        )
        self.assertEqual(args.mode, "clipnova")
        self.assertEqual(args.resume, "20260818_120000_000001")

    def test_clipnova_resume_forwards_run_id(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            with patch(
                "pipeline.clipnova.runner.run_clipnova_complete",
                return_value=_FakeResult(),
            ) as mock_complete:
                exit_code = run_clipnova(None, content_root=root, resume_run_id="run-x")
        self.assertEqual(exit_code, 0)
        mock_complete.assert_called_once_with(
            clip_list_path=None,
            content_root=root,
            resume_run_id="run-x",
        )

    def test_clipnova_processes_reused_clips_on_rerun(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            source_path = root / "incoming.mp4"
            source_path.write_bytes(b"clip")
            clips_list = root / "clips.txt"
            clips_list.write_text(str(source_path), encoding="utf-8")

            def _fake_render(source_path, output_path, *args, **kwargs):
                output_path.write_bytes(b"rendered")
                return output_path

            def _fake_voiceover(text, output_path, **kwargs):
                output_path.write_bytes(b"audio")
                return 1.0

            from pipeline.clipnova.highlights import HighlightWindow

            def _run():
                with (
                    patch(
                        "pipeline.clipnova.runner.detect_highlights_from_audio",
                        return_value=[
                            HighlightWindow(
                                clip_id="incoming",
                                start=0.0,
                                end=1.0,
                                energy_score=1.0,
                            )
                        ],
                    ),
                    patch(
                        "pipeline.clipnova.runner.generate_commentary_script",
                        return_value=CommentaryScript(
                            clip_id="incoming",
                            text="Nice play!",
                            tone="reaction",
                        ),
                    ),
                    patch("pipeline.clipnova.runner.synthesize_voiceover", _fake_voiceover),
                    patch("pipeline.clipnova.runner.create_viral_gaming_clip", _fake_render),
                    patch("pipeline.clipnova.runner.extract_clip_thumbnail", _write_thumbnail),
                    patch("pipeline.clipnova.runner.validate_clipnova_output", return_value={"passed": True, "reason": "ok"}),
                    patch("pipeline.clipnova.runner.record_used_clip"),
                ):
                    return run_clipnova(clips_list, content_root=root)

            first = _run()
            second = _run()

            self.assertEqual(first, 0)
            self.assertEqual(second, 0)
            reports = sorted((root / "Scripts").glob("*/ingestion_report.json"))
            import json

            report = json.loads(reports[-1].read_text(encoding="utf-8"))
            self.assertEqual(len(report["accepted"]), 0)
            self.assertEqual(len(report["skipped"]), 1)
            final_dir = root / "Final Videos"
            self.assertTrue(any(final_dir.glob("*/incoming_01.mp4")))


if __name__ == "__main__":
    unittest.main()

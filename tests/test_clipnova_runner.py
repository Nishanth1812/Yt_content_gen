"""Offline tests for ClipNova stage-managed runner."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from pipeline.clipnova.runner import ClipNovaRunner, run_clipnova_complete


class TestClipNovaRunner(unittest.TestCase):
    def test_run_creates_resumable_manifest(self):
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

            from pipeline.clipnova.commentary import CommentaryScript
            from pipeline.clipnova.highlights import HighlightWindow

            with (
                patch(
                    "pipeline.clipnova.runner.detect_highlights_from_audio",
                    return_value=[
                        HighlightWindow(
                            clip_id="incoming", start=0.0, end=1.0, energy_score=1.0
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
                patch("pipeline.clipnova.runner.extract_clip_thumbnail", return_value=True),
                patch("pipeline.clipnova.runner.validate_clipnova_output", return_value={"passed": True, "reason": "ok"}),
                patch("pipeline.clipnova.runner.record_used_clip"),
            ):
                result = run_clipnova_complete(clips_list, content_root=root)

            self.assertTrue(result.success)
            manifest = root / "Final Videos" / result.run_id / "manifest.json"
            self.assertTrue(manifest.exists())
            self.assertEqual(result.rendered, 1)

    def test_run_records_used_clip(self):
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

            from pipeline.clipnova.commentary import CommentaryScript
            from pipeline.clipnova.highlights import HighlightWindow

            recorded = []

            def _record(root, source):
                recorded.append(source)

            with (
                patch(
                    "pipeline.clipnova.runner.detect_highlights_from_audio",
                    return_value=[
                        HighlightWindow(
                            clip_id="incoming", start=0.0, end=1.0, energy_score=1.0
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
                patch("pipeline.clipnova.runner.extract_clip_thumbnail", return_value=True),
                patch("pipeline.clipnova.runner.validate_clipnova_output", return_value={"passed": True, "reason": "ok"}),
                patch("pipeline.clipnova.runner.record_used_clip", _record),
            ):
                run_clipnova_complete(clips_list, content_root=root)

            self.assertEqual(len(recorded), 1)
            self.assertEqual(recorded[0].clip_id, "incoming")
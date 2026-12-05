"""Offline tests for ClipNova stage-managed runner."""

import json
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

from pipeline.clipnova.runner import run_clipnova_complete


def _standard_mocks():
    """Patch context managers for a fully-mocked pipeline run."""
    import io

    from PIL import Image

    from pipeline.clipnova.commentary import CommentaryScript
    from pipeline.clipnova.highlights import HighlightWindow

    def _fake_render(source_path, output_path, *args, **kwargs):
        output_path.write_bytes(b"rendered")
        return output_path

    def _fake_voiceover(text, output_path, **kwargs):
        output_path.write_bytes(b"audio")
        return 1.0

    def _fake_thumbnail(video_path, output_path, **kwargs):
        buffer = io.BytesIO()
        Image.new("RGB", (4, 4), (255, 80, 0)).save(buffer, "JPEG")
        Path(output_path).write_bytes(buffer.getvalue())
        return True

    return [
        patch(
            "pipeline.clipnova.runner.detect_highlights_from_audio",
            return_value=[
                HighlightWindow(clip_id="incoming", start=0.0, end=1.0, energy_score=1.0)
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
        patch("pipeline.clipnova.runner.extract_clip_thumbnail", _fake_thumbnail),
        patch("pipeline.clipnova.runner.validate_clipnova_output", return_value={"passed": True, "reason": "ok"}),
        patch("pipeline.clipnova.runner.record_used_clip"),
    ]


def _run_once(root, clips_list):
    with ExitStack() as stack:
        for mock in _standard_mocks():
            stack.enter_context(mock)
        return run_clipnova_complete(clips_list, content_root=root)


class TestClipNovaRunner(unittest.TestCase):
    def setUp(self):
        export_root = tempfile.TemporaryDirectory()
        self.addCleanup(export_root.cleanup)
        environment = patch.dict("os.environ", {"YT_OUTPUT_ROOT": export_root.name})
        environment.start()
        self.addCleanup(environment.stop)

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

            def _fake_thumbnail(video_path, output_path, **kwargs):
                from PIL import Image
                Image.new("RGB", (4, 4), (255, 80, 0)).save(output_path, "JPEG")
                return True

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
                patch("pipeline.clipnova.runner.extract_clip_thumbnail", _fake_thumbnail),
                patch("pipeline.clipnova.runner.validate_clipnova_output", return_value={"passed": True, "reason": "ok"}),
                patch("pipeline.clipnova.runner.record_used_clip"),
            ):
                result = run_clipnova_complete(clips_list, content_root=root)

            self.assertTrue(result.success)
            run_state = root / "Final Videos" / result.run_id / "run_state.json"
            self.assertTrue(run_state.exists())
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

    def test_resume_skips_completed_stages(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            source_path = root / "incoming.mp4"
            source_path.write_bytes(b"clip")
            clips_list = root / "clips.txt"
            clips_list.write_text(str(source_path), encoding="utf-8")

            first = _run_once(root, clips_list)
            self.assertTrue(first.success)

            with (
                patch("pipeline.clipnova.runner.detect_highlights_from_audio", side_effect=AssertionError("highlights re-ran")) as detect,
                patch("pipeline.clipnova.runner.generate_commentary_script", side_effect=AssertionError("commentary re-ran")) as commentary,
                patch("pipeline.clipnova.runner.synthesize_voiceover", side_effect=AssertionError("voiceover re-ran")) as voiceover,
                patch("pipeline.clipnova.runner.create_viral_gaming_clip", side_effect=AssertionError("render re-ran")) as render,
                patch("pipeline.clipnova.runner.extract_clip_thumbnail", side_effect=AssertionError("thumbnail re-ran")) as thumbnail,
                patch("pipeline.clipnova.runner.validate_clipnova_output", side_effect=AssertionError("qa re-ran")) as qa,
                patch("pipeline.clipnova.runner.record_used_clip", side_effect=AssertionError("used clip re-recorded")) as used,
            ):
                second = run_clipnova_complete(
                    clips_list, content_root=root, resume_run_id=first.run_id
                )

            self.assertTrue(second.success)
            self.assertEqual(second.rendered, 1)
            self.assertEqual(detect.call_count, 0)
            self.assertEqual(commentary.call_count, 0)
            self.assertEqual(voiceover.call_count, 0)
            self.assertEqual(render.call_count, 0)
            self.assertEqual(thumbnail.call_count, 0)
            self.assertEqual(qa.call_count, 0)
            self.assertEqual(used.call_count, 0)

            run_state = json.loads(
                (root / "Final Videos" / first.run_id / "run_state.json").read_text(encoding="utf-8")
            )
            for stage in ("highlights", "commentary", "render", "package", "qa"):
                self.assertEqual(run_state["stages"][stage]["state"], "complete")

    def test_resume_reruns_stage_when_artifact_missing(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            source_path = root / "incoming.mp4"
            source_path.write_bytes(b"clip")
            clips_list = root / "clips.txt"
            clips_list.write_text(str(source_path), encoding="utf-8")

            first = _run_once(root, clips_list)
            self.assertTrue(first.success)
            mp4 = root / "Final Videos" / first.run_id / "incoming_01.mp4"
            self.assertTrue(mp4.exists())
            mp4.unlink()

            render_calls = []

            def _fake_render(source_path, output_path, *args, **kwargs):
                render_calls.append(output_path)
                output_path.write_bytes(b"rendered")
                return output_path

            with (
                patch("pipeline.clipnova.runner.detect_highlights_from_audio", side_effect=AssertionError("highlights re-ran")) as detect,
                patch("pipeline.clipnova.runner.generate_commentary_script", side_effect=AssertionError("commentary re-ran")) as commentary,
                patch("pipeline.clipnova.runner.synthesize_voiceover", side_effect=AssertionError("voiceover re-ran")) as voiceover,
                patch("pipeline.clipnova.runner.create_viral_gaming_clip", _fake_render),
                patch("pipeline.clipnova.runner.extract_clip_thumbnail", return_value=True) as thumbnail,
                patch("pipeline.clipnova.runner.validate_clipnova_output", return_value={"passed": True, "reason": "ok"}) as qa,
                patch("pipeline.clipnova.runner.record_used_clip") as used,
            ):
                second = run_clipnova_complete(
                    clips_list, content_root=root, resume_run_id=first.run_id
                )

            self.assertTrue(second.success)
            self.assertEqual(second.rendered, 1)
            self.assertEqual(len(render_calls), 1)
            self.assertEqual(detect.call_count, 0)
            self.assertEqual(commentary.call_count, 0)
            self.assertEqual(voiceover.call_count, 0)
            # A missing render output invalidates render and everything after it (stage granularity):
            # package and QA rerun for the whole run, while highlights and commentary are reused.
            self.assertEqual(thumbnail.call_count, 1)
            self.assertEqual(qa.call_count, 1)
            self.assertEqual(used.call_count, 1)

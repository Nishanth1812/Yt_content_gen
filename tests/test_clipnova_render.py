"""Offline tests for ClipNova render segment bounds (max-length cap)."""

import unittest
from pathlib import Path
from unittest.mock import patch

from core.subprocess_runner import SubprocessFailed
from pipeline.clipnova.highlights import HighlightWindow
from pipeline.clipnova.render import (
    _extract_audio_segment,
    _mux_video_audio,
    _segment_bounds,
    RenderError,
)


def _write_output(command, **kwargs):
    Path(command[-1]).write_bytes(b"media")


class TestFfmpegAudioExtract(unittest.TestCase):
    def test_extracts_audio_segment(self):
        import tempfile
        with tempfile.TemporaryDirectory() as directory, patch("shutil.which", return_value="ffmpeg"), patch("pipeline.clipnova.render.run_checked", side_effect=_write_output) as run:
            out = Path(directory) / "out.mp3"
            self.assertTrue(_extract_audio_segment(Path("source.mp4"), 1.0, 5.0, out))
            self.assertEqual(out.read_bytes(), b"media")
        self.assertEqual(run.call_args.args[0][8], "1.000")
        self.assertEqual(run.call_args.args[0][10], "4.000")
        self.assertEqual(run.call_args.kwargs["timeout_s"], 300)

    def test_fails_when_ffmpeg_missing(self):
        with patch("shutil.which", return_value=None), self.assertRaisesRegex(RenderError, "ffmpeg"):
            _extract_audio_segment(Path("s.mp4"), 0, 1, Path("o.mp3"))

    def test_fails_on_nonzero_return(self):
        with patch("shutil.which", return_value="ffmpeg"), patch("pipeline.clipnova.render.run_checked", side_effect=SubprocessFailed("audio extraction", 1, "bad audio")), self.assertRaisesRegex(RenderError, "bad audio"):
            _extract_audio_segment(Path("s.mp4"), 0, 1, Path("o.mp3"))


class TestFfmpegMux(unittest.TestCase):
    def test_muxes_with_audio(self):
        import tempfile
        with tempfile.TemporaryDirectory() as directory, patch("shutil.which", return_value="ffmpeg"), patch("pipeline.clipnova.render.run_checked", side_effect=_write_output) as run:
            out = Path(directory) / "out.mp4"
            self.assertTrue(_mux_video_audio(Path("v.mp4"), Path("a.mp3"), out))
            self.assertEqual(out.read_bytes(), b"media")
            self.assertIn("1:a:0", run.call_args.args[0])

    def test_muxes_without_audio(self):
        import tempfile
        with tempfile.TemporaryDirectory() as directory, patch("shutil.which", return_value="ffmpeg"), patch("pipeline.clipnova.render.run_checked", side_effect=_write_output) as run:
            out = Path(directory) / "out.mp4"
            self.assertTrue(_mux_video_audio(Path("v.mp4"), None, out))
            self.assertEqual(out.read_bytes(), b"media")
            self.assertNotIn("1:a:0", run.call_args.args[0])


def _hl(start: float, end: float) -> HighlightWindow:
    return HighlightWindow(
        clip_id="clip-001", start=start, end=end, energy_score=1.0
    )


class TestSegmentBounds(unittest.TestCase):
    def test_highlight_shorter_than_cap_is_kept(self):
        start, end = _segment_bounds(_hl(10.0, 30.0), source_duration=120.0, max_duration=59.0)
        self.assertEqual((start, end), (10.0, 30.0))

    def test_highlight_longer_than_cap_is_clamped(self):
        start, end = _segment_bounds(_hl(0.0, 90.0), source_duration=120.0, max_duration=59.0)
        self.assertEqual((start, end), (0.0, 59.0))

    def test_cap_respects_highlight_start(self):
        start, end = _segment_bounds(_hl(30.0, 200.0), source_duration=200.0, max_duration=59.0)
        self.assertEqual((start, end), (30.0, 89.0))

    def test_whole_clip_fallback_is_capped(self):
        start, end = _segment_bounds(None, source_duration=300.0, max_duration=59.0)
        self.assertEqual((start, end), (0.0, 59.0))

    def test_zero_end_highlight_falls_back_to_whole_clip_capped(self):
        start, end = _segment_bounds(_hl(0.0, 0.0), source_duration=120.0, max_duration=59.0)
        self.assertEqual((start, end), (0.0, 59.0))

    def test_short_source_is_not_padded(self):
        start, end = _segment_bounds(None, source_duration=20.0, max_duration=59.0)
        self.assertEqual((start, end), (0.0, 20.0))


if __name__ == "__main__":
    unittest.main()
import pytest
"""Offline tests for ClipNova highlight detection."""

import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

from pipeline.clipnova.highlights import (
    _read_audio_mono,
    _windowed_energy,
    detect_highlights_from_audio,
)


class TestWindowedEnergy(unittest.TestCase):
    def test_windows_rms_energy(self):
        samples = np.zeros(16000)
        samples[:8000] = 1.0
        energy = _windowed_energy(samples, 0.5)
        self.assertEqual(len(energy), 2)
        self.assertGreater(energy[0], 0.9)
        self.assertAlmostEqual(energy[1], 0.0, places=2)


class TestReadAudioMono(unittest.TestCase):
    @pytest.mark.ffmpeg
    def test_decodes_with_ffmpeg(self):
        import subprocess

        with patch.object(
            subprocess,
            "run",
            return_value=type(
                "R",
                (),
                {"returncode": 0, "stdout": np.arange(8, dtype=np.float32).tobytes(), "stderr": b""},
            )(),
        ):
            samples = _read_audio_mono(Path("clip.mp4"))
        self.assertEqual(samples.shape, (8,))


class TestDetectHighlights(unittest.TestCase):
    def test_returns_empty_when_file_missing(self):
        self.assertEqual(detect_highlights_from_audio(Path("/missing.mp4"), "c1"), [])

    def test_returns_empty_when_ffmpeg_fails(self):
        import tempfile

        with tempfile.TemporaryDirectory() as temp_dir:
            clip = Path(temp_dir) / "clip.mp4"
            clip.write_bytes(b"clip")
            with patch("pipeline.clipnova.highlights._read_audio_mono", side_effect=RuntimeError("boom")):
                self.assertEqual(detect_highlights_from_audio(clip, "c1"), [])

    def test_returns_highlight_from_energy_peaks(self):
        import tempfile

        samples = np.zeros(16000 * 20)
        samples[16000 * 2:16000 * 4] = 0.9
        samples[16000 * 10:16000 * 12] = 0.8

        with tempfile.TemporaryDirectory() as temp_dir:
            clip = Path(temp_dir) / "clip.mp4"
            clip.write_bytes(b"clip")
            with patch("pipeline.clipnova.highlights._read_audio_mono", return_value=samples):
                highlights = detect_highlights_from_audio(
                    clip,
                    "c1",
                    min_duration=1.0,
                    max_duration=5.0,
                    max_highlights=2,
                )

        self.assertTrue(highlights)
        for highlight in highlights:
            self.assertEqual(highlight.clip_id, "c1")
            self.assertGreater(highlight.end, highlight.start)


if __name__ == "__main__":
    unittest.main()

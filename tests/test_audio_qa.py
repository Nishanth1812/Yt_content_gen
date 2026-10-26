"""Focused tests for PlotFlicks audio and timeline quality gates."""

import unittest
import wave
from pathlib import Path
from tempfile import TemporaryDirectory

from pipeline.audio.qa import validate_audio_artifact, validate_timeline_bounds
from pipeline.audio.timeline import AudioTimeline, TimedNarrationSegment


class TestAudioQualityGates(unittest.TestCase):
    def test_audio_qa_rejects_missing_audio_file(self):
        result = validate_audio_artifact(Path("missing.mp3"), expected_duration=20.0)
        self.assertFalse(result.passed)
        self.assertIn("not found", result.reason.lower())

    def test_audio_qa_rejects_empty_audio_file(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "empty.wav"
            path.touch()
            result = validate_audio_artifact(path, expected_duration=2.0)
        self.assertFalse(result.passed)
        self.assertIn("empty", result.reason.lower())

    def test_audio_qa_accepts_wav_within_duration_tolerance(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "narration.wav"
            with wave.open(str(path), "wb") as output:
                output.setnchannels(1)
                output.setsampwidth(2)
                output.setframerate(1000)
                output.writeframes(b"\x00\x00" * 2_100)
            result = validate_audio_artifact(path, expected_duration=2.0)
        self.assertTrue(result.passed, result.reason)
        self.assertAlmostEqual(result.measured_duration, 2.1, places=2)

    def test_timeline_qa_rejects_caption_outside_audio_duration(self):
        result = validate_timeline_bounds(
            AudioTimeline(duration_seconds=4.0, segments=()),
            [("late", 3.0, 5.0)],
        )
        self.assertFalse(result.passed)
        self.assertIn("bounds", result.reason.lower())

    def test_timeline_qa_rejects_overlapping_narration_segments(self):
        timeline = AudioTimeline(
            duration_seconds=4.0,
            segments=(
                TimedNarrationSegment("one", 0.0, 2.5, "tense", "hook"),
                TimedNarrationSegment("two", 2.0, 4.0, "fearful", "reveal"),
            ),
        )
        result = validate_timeline_bounds(timeline, [])
        self.assertFalse(result.passed)
        self.assertIn("overlap", result.reason.lower())

    def test_timeline_qa_accepts_caption_inside_audio_duration(self):
        timeline = AudioTimeline(duration_seconds=4.0, segments=())
        result = validate_timeline_bounds(timeline, [("caption", 0.2, 3.8)])
        self.assertTrue(result.passed, result.reason)

    def test_timeline_qa_rejects_overlapping_captions(self):
        timeline = AudioTimeline(duration_seconds=4.0, segments=())
        result = validate_timeline_bounds(
            timeline,
            [("first", 0.0, 2.0), ("second", 1.5, 3.0)],
        )
        self.assertFalse(result.passed)
        self.assertIn("caption", result.reason.lower())


if __name__ == "__main__":
    unittest.main()

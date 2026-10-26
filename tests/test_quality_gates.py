"""Tests for deterministic pre-render content quality gates."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from core.constraints import ContentConstraints
from pipeline.quality_validator import validate_output, validate_story_content
from pipeline.story_generator import StoryBlueprint, StoryOutput
from run_pipeline import clamp_thumbnail_timestamp


def make_story(**overrides):
    blueprint = StoryBlueprint(
        declare="The frame was missing.",
        assess="The clip looked normal at first.",
        isolate="Then the timestamp changed.",
        process="Nobody could explain the error.",
        build="The same error appeared twice.",
        reveal="The camera had never stopped.",
        concrete_detail="timestamp 03:17",
        comment_bait="Would you have noticed it?",
        loop_trigger="Check the first frame again.",
    )
    values = {
        "voice_script": "The frame was missing. The clip looked normal at first. Then the timestamp changed. Nobody could explain the error. The same error appeared twice. The camera had never stopped. The room stayed silent for another minute.",
        "subtitle_script": [("The frame was missing.", 0.0, 1.0)],
        "hook_line": "The frame was missing",
        "duration_seconds": 24.0,
        "blueprint": blueprint,
        "concrete_detail": "timestamp 03:17",
        "comment_bait": "Would you have noticed it?",
        "visual_beats": [{"start": 0, "end": 2, "direction": "show the missing frame"}],
        "self_critique": {"claim_risk": "none"},
    }
    values.update(overrides)
    return StoryOutput(**values)


def validate_with_fake_video(story, duration: float,
                             resolution: tuple[int, int] = (1080, 1920),
                             fps: float = 30.0):
    """Run validate_output against a faked video container."""
    FakeClip = type(
        "FakeClip",
        (),
        {
            "duration": duration,
            "size": resolution,
            "fps": fps,
            "close": lambda self: None,
        },
    )
    config = SimpleNamespace(target_resolution=resolution, target_fps=fps)
    with TemporaryDirectory() as directory:
        video = Path(directory) / "video.mp4"
        video.write_bytes(b"placeholder")
        with patch("pipeline.quality_validator.VideoFileClip", return_value=FakeClip()):
            return validate_output(story, str(video), ContentConstraints(), config)


class TestQualityGates(unittest.TestCase):
    def test_valid_story_passes_content_gate(self):
        result = validate_story_content(make_story(), ContentConstraints())
        self.assertTrue(result.passed, result.reason)

    def test_banned_filler_fails_content_gate(self):
        story = make_story(voice_script="This is a story about nothing. The end.")
        result = validate_story_content(story, ContentConstraints())
        self.assertFalse(result.passed)
        self.assertIn("banned", result.reason.lower())

    def test_claim_risk_fails_content_gate(self):
        story = make_story(self_critique={"claim_risk": "unsupported statistic"})
        result = validate_story_content(story, ContentConstraints())
        self.assertFalse(result.passed)
        self.assertIn("claim", result.reason.lower())

    def test_output_validation_uses_configured_profile(self):
        class FakeClip:
            duration = 20.0
            size = (720, 1280)
            fps = 24.0

            def close(self):
                pass

        config = SimpleNamespace(target_resolution=(720, 1280), target_fps=24)
        with TemporaryDirectory() as directory:
            video = Path(directory) / "video.mp4"
            video.write_bytes(b"placeholder")
            with patch("pipeline.quality_validator.VideoFileClip", return_value=FakeClip()):
                result = validate_output(
                    make_story(), str(video), ContentConstraints(), config
                )
        self.assertTrue(result.passed, result.reason)

    def test_output_validation_rejects_wrong_configured_profile(self):
        class FakeClip:
            duration = 20.0
            size = (1080, 1920)
            fps = 30.0

            def close(self):
                pass

        config = SimpleNamespace(target_resolution=(720, 1280), target_fps=24)
        with TemporaryDirectory() as directory:
            video = Path(directory) / "video.mp4"
            video.write_bytes(b"placeholder")
            with patch("pipeline.quality_validator.VideoFileClip", return_value=FakeClip()):
                result = validate_output(
                    make_story(), str(video), ContentConstraints(), config
                )
        self.assertFalse(result.passed)
        self.assertIn("resolution", result.reason.lower())

    def test_output_validation_accepts_hook_stretched_by_rescaling(self):
        """Orange-style failure: the story was 15.4s but TTS measured ~22s, so
        run_pipeline stretched the subtitles (0.0-2.9 -> 0.0-4.2). The hook's
        end sits past 3s in the FINAL timeline yet stays fully legible across
        the first 3 seconds, so the technical gate must accept it."""
        story = make_story(
            subtitle_script=[("The orange took a number at the DMV.", 0.0, 4.2)],
            duration_seconds=22.1,
        )
        result = validate_with_fake_video(story, duration=22.1)
        self.assertTrue(result.passed, result.reason)

    def test_output_validation_rejects_hook_late_in_final_timeline(self):
        """A hook that starts after the 3-second mark of the delivered video
        must still fail."""
        story = make_story(
            subtitle_script=[("Too late hook", 4.0, 6.2)],
            duration_seconds=22.1,
        )
        result = validate_with_fake_video(story, duration=22.1)
        self.assertFalse(result.passed)
        self.assertIn("first 3 seconds", result.reason)

    def test_output_validation_rejects_hook_flashing_inside_window(self):
        """A hook that only overlaps the first 3 seconds for a fraction of a
        second is not legible, so it must fail."""
        story = make_story(
            subtitle_script=[("Quick hook", 2.85, 3.05)],
            duration_seconds=22.1,
        )
        result = validate_with_fake_video(story, duration=22.1)
        self.assertFalse(result.passed)
        self.assertIn("first 3 seconds", result.reason)

    def test_thumbnail_timestamp_is_clamped_inside_video(self):
        self.assertEqual(clamp_thumbnail_timestamp(10.0, -2.0), 0.0)
        self.assertEqual(clamp_thumbnail_timestamp(10.0, 50.0), 9.95)
        self.assertEqual(clamp_thumbnail_timestamp(0.0, 2.0), 0.0)


if __name__ == "__main__":
    unittest.main()

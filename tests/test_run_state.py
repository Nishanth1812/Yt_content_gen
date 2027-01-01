"""Tests for resumable story and manifest state."""

import tempfile
import unittest
from pathlib import Path

from pipeline.artifacts import ContentLayout, RunManifest
from pipeline.run_state import (
    deserialize_audit,
    deserialize_story,
    serialize_audit,
    serialize_story,
)
from pipeline.story_generator import StoryBlueprint, StoryOutput
from pipeline.viral_strategy import ViralAudit


def make_story():
    blueprint = StoryBlueprint(
        topic="Missing frame",
        declare="The frame was missing.",
        assess="The clip looked normal.",
        isolate="Then the timestamp changed.",
        process="Nobody could explain it.",
        build="It happened twice.",
        reveal="The camera had never stopped.",
        concrete_detail="03:17",
        comment_bait="Would you have noticed it?",
        loop_trigger="Watch the first frame again.",
    )
    return StoryOutput(
        voice_script="The frame was missing. The clip looked normal. Then the timestamp changed.",
        subtitle_script=[("The frame was missing.", 0.0, 1.2)],
        hook_line="The frame was missing",
        duration_seconds=18.0,
        content_category="mystery",
        mood="tense",
        music_mood="tense",
        visual_style="atmospheric",
        blueprint=blueprint,
        emotional_hook_type="curiosity",
        comment_bait=blueprint.comment_bait,
        loop_trigger=blueprint.loop_trigger,
        concrete_detail=blueprint.concrete_detail,
        concept="Missing frame",
        audience_promise="Find the clue",
        visual_beats=[{"start": 0, "end": 2, "direction": "show the frame"}],
        audio_direction="restrained",
        self_critique={"claim_risk": "none"},
    )


class TestRunState(unittest.TestCase):
    def test_story_round_trip_preserves_contract_and_subtitles(self):
        restored = deserialize_story(serialize_story(make_story()))
        self.assertEqual(restored.voice_script, make_story().voice_script)
        self.assertEqual(restored.subtitle_script[0], make_story().subtitle_script[0])
        self.assertEqual(restored.blueprint.reveal, "The camera had never stopped.")
        self.assertEqual(restored.visual_beats[0]["direction"], "show the frame")

    def test_story_round_trip_preserves_overlay_and_contract_score(self):
        story = make_story()
        setattr(story, "on_screen_hook", "MISSING FRAME")
        setattr(story, "contract_score", 88.0)
        restored = deserialize_story(serialize_story(story))
        self.assertEqual(getattr(restored, "on_screen_hook", ""), "MISSING FRAME")
        self.assertNotEqual(restored.hook_line, "MISSING FRAME")
        self.assertEqual(getattr(restored, "contract_score", None), 88.0)

    def test_audit_round_trip_preserves_score(self):
        audit = ViralAudit(
            score=81.5,
            grade="B",
            subscores={"retention": 9.0},
            metrics={"word_count": 36},
            strengths=["specific"],
            risks=["slow"],
            recommendations=["tighten"],
        )
        restored = deserialize_audit(serialize_audit(audit))
        self.assertEqual(restored.score, 81.5)
        self.assertEqual(restored.subscores, {"retention": 9.0})

    def test_completed_stage_requires_existing_artifact_when_path_is_recorded(self):
        with tempfile.TemporaryDirectory() as directory:
            layout = ContentLayout(Path(directory))
            manifest = RunManifest.create("run-001", layout)
            artifact = Path(directory) / "audio.wav"
            manifest.finish_stage("audio", {"path": str(artifact)})
            self.assertFalse(manifest.is_resumable("audio"))
            artifact.write_bytes(b"audio")
            self.assertTrue(manifest.is_resumable("audio"))


if __name__ == "__main__":
    unittest.main()

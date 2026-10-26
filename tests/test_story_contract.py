"""Tests for the structured model response contract."""

import unittest

from pipeline.story_contract import (
    contract_to_marked_text,
    parse_contract_variants,
    validate_contract,
)
from pipeline.performance_plan import build_performance_plan
from core.archetypes import ARCHETYPES
from core.constraints import CONSTRAINTS
from pipeline.ai_story_generator import _raw_to_story
from pipeline.run_state import deserialize_story, serialize_story
from pipeline.story_generator import StoryOutput


class TestStoryContract(unittest.TestCase):
    def test_parses_json_variants_and_preserves_production_fields(self):
        raw = '''```json
        {"variants": [{
          "concept": "The missing frame",
          "hook": "The frame was missing",
          "stages": {
            "declare": "The frame was missing.",
            "assess": "The clip looked normal.",
            "isolate": "Then the timestamp changed.",
            "process": "Nobody could explain it.",
            "build": "The same error appeared twice.",
            "reveal": "The camera had never stopped."
          },
          "narration": "The frame was missing. The clip looked normal. Then the timestamp changed. Nobody could explain it. The same error appeared twice. The camera had never stopped.",
          "visual_beats": [{"start": 0, "end": 2, "direction": "show the frame"}],
          "audio_direction": "restrained tension",
          "self_critique": {"novelty": 8, "risk": "none"}
        }]}
        ```'''

        variants = parse_contract_variants(raw)

        self.assertEqual(len(variants), 1)
        self.assertEqual(variants[0]["concept"], "The missing frame")
        self.assertEqual(variants[0]["visual_beats"][0]["start"], 0)
        self.assertIn("[DECLARE] The frame was missing.", contract_to_marked_text(variants[0]))

    def test_rejects_contract_without_required_stages(self):
        valid, errors = validate_contract({"hook": "Only a hook"})

        self.assertFalse(valid)
        self.assertTrue(any("stages" in error for error in errors))

    def test_accepts_legacy_marker_response_as_no_contract(self):
        self.assertEqual(parse_contract_variants("[DECLARE] A hook"), [])

    def test_contract_becomes_spoken_story_output(self):
        contract = {
            "concept": "The missing frame",
            "hook": "The frame was missing",
            "stages": {
                "declare": "The frame was missing.",
                "assess": "The clip looked normal at first.",
                "isolate": "Then the timestamp changed.",
                "process": "Nobody could explain the error.",
                "build": "The same error appeared twice.",
                "reveal": "The camera had never stopped.",
            },
            "narration": (
                "The frame was missing. The clip looked normal at first. "
                "Then the timestamp changed. Nobody could explain the error. "
                "The same error appeared twice. The camera had never stopped. "
                "Would you have noticed it?"
            ),
            "visual_beats": [{"start": 0, "end": 2, "direction": "show the frame"}],
            "audio_direction": "restrained tension",
            "comment_prompt": "Would you have noticed it?",
            "self_critique": {"claim_risk": "none"},
        }

        story = _raw_to_story(
            contract_to_marked_text(contract), ARCHETYPES[0], CONSTRAINTS, contract
        )

        self.assertEqual(story.hook_line, contract["hook"])
        self.assertEqual(story.voice_script, contract["narration"])
        self.assertEqual(story.visual_beats[0]["direction"], "show the frame")
        self.assertTrue(story.blueprint.is_complete())

    def test_contract_becomes_segmented_performance_plan(self):
        contract = {
            "concept": "The missing frame",
            "hook": "The frame was missing",
            "stages": {
                "declare": "The frame was missing.",
                "assess": "The clip looked normal at first.",
                "isolate": "Then the timestamp changed.",
                "process": "Nobody could explain the error.",
                "build": "The same error appeared twice.",
                "reveal": "The camera had never stopped.",
            },
            "narration": "The frame was missing. The timestamp changed.",
            "narration_segments": [
                {
                    "id": "hook",
                    "text": "The frame was missing.",
                    "emotion": "whispering",
                    "beat_role": "hook",
                },
                {
                    "id": "reveal",
                    "text": "The timestamp changed.",
                    "emotion": "shocked",
                    "beat_role": "reveal",
                },
            ],
        }

        story = _raw_to_story(
            contract_to_marked_text(contract), ARCHETYPES[0], CONSTRAINTS, contract
        )

        self.assertEqual(
            story.performance_plan.segments[0].cue_text(),
            "[whispering] The frame was missing.",
        )

    def test_performance_plan_survives_resume_serialization(self):
        story = StoryOutput(
            voice_script="The light moved.",
            subtitle_script=[("The light moved.", 0.0, 1.0)],
            hook_line="The light moved.",
            duration_seconds=15.0,
            performance_plan=build_performance_plan({}, "The light moved."),
        )

        restored = deserialize_story(serialize_story(story))

        self.assertEqual(
            restored.performance_plan.segments[0].text,
            "The light moved.",
        )


if __name__ == "__main__":
    unittest.main()

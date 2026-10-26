"""Focused offline contract tests for the Surreal Mini-Story lane."""

import json
import unittest
from unittest.mock import patch

from core.archetypes import ARCHETYPES
from pipeline.run_state import deserialize_story, serialize_story
from pipeline.story_generator import StoryOutput
from run_pipeline import build_argument_parser
from pipeline.dynamic_story_generator import generate_dynamic_story
from core.constraints import CONSTRAINTS
from pipeline.ai_story_generator import _build_generation_prompt
from pipeline.ai_story_generator import batch_generate_stories
from pipeline.ai_story_generator import _stories_from_raw
from pipeline.audio.timeline import AudioTimeline, TimedNarrationSegment
from pipeline.surreal_visuals import _visual_beats
from pipeline.metadata_generator import generate_metadata

SURREAL_CATEGORIES = {"surreal", "fruit_animated"}


def _surreal_archetypes():
    return [item for item in ARCHETYPES if item.content_category in SURREAL_CATEGORIES]


class TestSurrealMiniStoryLane(unittest.TestCase):
    def test_registry_contains_the_surreal_mini_story_archetype(self):
        matches = _surreal_archetypes()

        self.assertTrue(matches)
        self.assertTrue(
            all(archetype.visual_mode == "animated_fruit" for archetype in matches)
        )

    def test_visual_mode_survives_json_safe_story_resume_round_trip(self):
        story = StoryOutput(
            voice_script="The elevator opened into a sky that was indoors.",
            subtitle_script=[
                ("The elevator opened into a sky that was indoors.", 0.0, 2.0)
            ],
            hook_line="The elevator opened into a sky that was indoors.",
            duration_seconds=15.0,
            content_category="surreal",
            visual_mode="surreal_dreamscape",
        )

        serialized = serialize_story(story)

        # Resume artifacts cross a JSON boundary before they are restored.
        json.dumps(serialized)
        self.assertEqual(serialized["visual_mode"], "surreal_dreamscape")

        restored = deserialize_story(serialized)

        self.assertEqual(restored.content_category, "surreal")
        self.assertEqual(restored.visual_mode, "surreal_dreamscape")

    def test_cli_defaults_to_and_accepts_the_surreal_content_lane(self):
        parser = build_argument_parser()

        default_args = parser.parse_args([])
        explicit_args = parser.parse_args(["--content-lane", "surreal"])

        self.assertEqual(default_args.content_lane, "surreal")
        self.assertEqual(explicit_args.content_lane, "surreal")
        surreal_names = [archetype.name for archetype in _surreal_archetypes()]
        self.assertIn("Banana HR", surreal_names)

    def test_cli_rejects_an_unknown_content_lane(self):
        parser = build_argument_parser()

        with self.assertRaises(SystemExit):
            parser.parse_args(["--content-lane", "not-a-lane"])

    def test_template_fallback_uses_original_surreal_beats(self):
        archetype = _surreal_archetypes()[0]

        story = generate_dynamic_story(archetype, CONSTRAINTS)

        self.assertEqual(story.visual_mode, "animated_fruit")
        self.assertEqual(story.content_category, "fruit_animated")
        self.assertGreaterEqual(len(story.subtitle_script), 5)
        self.assertLessEqual(len(story.subtitle_script), 6)
        self.assertNotIn("cat", story.voice_script.lower())

    def test_surreal_prompt_protects_original_identity(self):
        archetype = _surreal_archetypes()[0]

        prompt = _build_generation_prompt(
            archetype,
            CONSTRAINTS,
            trending_topics=["a popular meme — optional cultural spark"],
            primary_trend="a popular meme",
        ).lower()

        self.assertIn("original fictional animated world", prompt)
        self.assertIn("must not mention cats", prompt)
        self.assertNotIn("primary trend (mandatory)", prompt)

    def test_template_fallback_still_produces_requested_candidate_count(self):
        archetype = _surreal_archetypes()[0]

        with (
            patch("pipeline.ai_story_generator._call_llm", return_value=None),
            patch("pipeline.ai_story_generator._save_story_cache"),
        ):
            stories = batch_generate_stories(
                archetype,
                CONSTRAINTS,
                provider="offline-test-surreal",
                count=3,
            )

        self.assertEqual(len(stories), 3)
        self.assertTrue(all(item.visual_mode == "animated_fruit" for item in stories))

    def test_partial_structured_provider_response_is_topped_up(self):
        archetype = _surreal_archetypes()[0]
        raw = '''{"variants": [{
          "concept": "The door remembers me",
          "hook": "The door remembered me",
          "stages": {
            "declare": "The door remembered me.",
            "assess": "It only opened at midnight.",
            "isolate": "Then it whispered my name.",
            "process": "The hallway changed behind me.",
            "build": "Every exit became another entrance.",
            "reveal": "I was the missing first frame."
          },
          "narration": "The door remembered me. It only opened at midnight. Then it whispered my name. The hallway changed behind me. Every exit became another entrance. I was the missing first frame."
        }]}'''

        stories = _stories_from_raw(raw, archetype, CONSTRAINTS, count=3)

        self.assertEqual(len(stories), 3)
        self.assertTrue(all(item.content_category == "fruit_animated" for item in stories))

    def test_measured_audio_timeline_controls_surreal_visual_beats(self):
        story = StoryOutput(
            voice_script="The door opens. The room changes.",
            subtitle_script=[("The door opens.", 0.0, 1.0)],
            hook_line="The door opens.",
            duration_seconds=4.0,
            visual_mode="surreal_dreamscape",
            visual_beats=[
                {"start": 1.0, "end": 2.0, "direction": "a glowing door"},
            ],
        )
        timeline = AudioTimeline(
            duration_seconds=6.0,
            segments=(
                TimedNarrationSegment("hook", 0.0, 2.0, "neutral", "hook"),
                TimedNarrationSegment("reveal", 3.0, 6.0, "neutral", "reveal"),
            ),
        )

        beats = _visual_beats(story, 6.0, audio_timeline=timeline)

        self.assertEqual(beats[0][0], 0.0)
        self.assertEqual(beats[-1][1], 6.0)
        self.assertEqual(beats[0][1], beats[1][0])

    def test_surreal_metadata_has_an_original_animation_identity(self):
        archetype = _surreal_archetypes()[0]
        story = StoryOutput(
            voice_script="The wrong door opened at 12:01.",
            subtitle_script=[("The wrong door opened at 12:01.", 0.0, 1.0)],
            hook_line="The wrong door opened at 12:01.",
            duration_seconds=15.0,
            content_category="fruit_animated",
            visual_mode="animated_fruit",
        )

        metadata = generate_metadata(story, archetype.name)

        self.assertIn("fruit_animated", metadata.tags)
        self.assertIn("shorts", metadata.tags)


if __name__ == "__main__":
    unittest.main()

import unittest

from core.archetypes import ARCHETYPES, StoryArchetype
from core.constraints import CONSTRAINTS
from pipeline.ai_story_generator import (
    _build_generation_prompt,
    _stories_from_raw,
    build_candidate_trend_plan,
)
from run_pipeline import _generate_visual_queries
from pipeline.dynamic_story_generator import generate_dynamic_story
from pipeline.quality_validator import validate_story_content
from pipeline.run_state import deserialize_story, serialize_story
from pipeline.story_generator import StoryOutput
from pipeline.viral_strategy import select_best_story


# Every built-in archetype now ships with content_category "fruit_animated",
# and _build_generation_prompt intentionally replaces the mandatory-trend and
# candidate-assignment blocks with optional cultural sparks for that category.
# Trend-first prompt behaviour therefore has to be exercised against a
# non-fruit archetype.
TREND_ARCHETYPE = StoryArchetype(
    name="Midnight Files",
    description="A calm documentary uncovering one impossible detail in ordinary footage.",
    preferred_visual="archive_still",
    content_category="mystery",
    mood="uncanny",
    music_mood="tense",
)


class TestTrendFirstGeneration(unittest.TestCase):
    def test_candidate_trend_plan_uses_ranked_topics(self):
        topics = [
            "Midnight elevator — uncanny footage",
            "Silent call challenge — social tension",
            "Vanishing message — mystery hook",
        ]

        assigned = build_candidate_trend_plan(
            topics,
            "Midnight elevator",
            count=3,
        )

        self.assertEqual(
            assigned,
            ["Midnight elevator", "Silent call challenge", "Vanishing message"],
        )

    def test_prompt_assigns_different_trends_to_candidate_slots(self):
        prompt = _build_generation_prompt(
            TREND_ARCHETYPE,
            CONSTRAINTS,
            trending_topics=[
                "Midnight elevator — uncanny footage",
                "Silent call challenge — social tension",
            ],
            primary_trend="Midnight elevator",
            candidate_trends=["Midnight elevator", "Silent call challenge"],
        )

        self.assertIn("CANDIDATE 1 TREND (MANDATORY): Midnight elevator", prompt)
        self.assertIn("CANDIDATE 2 TREND (MANDATORY): Silent call challenge", prompt)
        self.assertIn("uncanny footage", prompt)
        self.assertIn('"trend_topic"', prompt)

    def test_story_variants_keep_their_assigned_trends(self):
        raw = '''{"variants": [
          {"concept": "Elevator frame", "hook": "The elevator skipped a floor", "stages": {
            "declare": "The elevator skipped a floor.", "assess": "The footage looked normal.",
            "isolate": "Then the timestamp changed.", "process": "Nobody saw the doors open.",
            "build": "The same floor appeared twice.", "reveal": "The camera showed an empty hallway."
          }, "narration": "The midnight elevator stopped between floors. The footage looked normal at first. Then the timestamp changed. Nobody saw the doors open. The same floor appeared twice. The camera showed an empty hallway. Would you step inside?"},
          {"concept": "Silent phone", "hook": "The call had no caller", "stages": {
            "declare": "The call had no caller.", "assess": "The phone still rang.",
            "isolate": "The screen showed no number.", "process": "The voicemail was silent.",
            "build": "A second phone answered.", "reveal": "The recording was made tomorrow."
          }, "narration": "The silent call challenge began with one ring. The phone still rang even with no caller. The screen showed no number. The voicemail was silent. A second phone answered. The recording was made tomorrow. Would you answer it?"}
        ]}'''

        stories = _stories_from_raw(
            raw,
            ARCHETYPES[0],
            CONSTRAINTS,
            count=2,
            candidate_trends=["Midnight elevator", "Silent call challenge"],
        )

        self.assertEqual(
            [story.trend_topic for story in stories],
            ["Midnight elevator", "Silent call challenge"],
        )

    def test_prompt_makes_primary_trend_mandatory(self):
        prompt = _build_generation_prompt(
            TREND_ARCHETYPE,
            CONSTRAINTS,
            trending_topics=["Secondary trend — another angle"],
            primary_trend="The midnight elevator video",
        )

        self.assertIn("PRIMARY TREND (MANDATORY)", prompt)
        self.assertIn("The midnight elevator video", prompt)
        self.assertIn("Secondary trend", prompt)
        self.assertIn("central subject", prompt)

    def test_template_fallback_uses_primary_trend(self):
        story = generate_dynamic_story(
            ARCHETYPES[0],
            CONSTRAINTS,
            trend_topic="The midnight elevator video",
        )

        self.assertEqual(story.trend_topic, "The midnight elevator video")
        self.assertIn("midnight elevator video", story.voice_script.lower())
        self.assertIn("midnight elevator video", story.blueprint.topic.lower())

    def test_story_selection_scores_each_candidate_against_its_assigned_trend(self):
        first = generate_dynamic_story(
            ARCHETYPES[0],
            CONSTRAINTS,
            trend_topic="Midnight elevator",
        )
        second = generate_dynamic_story(
            ARCHETYPES[0],
            CONSTRAINTS,
            trend_topic="Silent call challenge",
        )

        _, _, scored = select_best_story(
            [first, second],
            CONSTRAINTS,
            required_trend="Midnight elevator",
        )

        alignment_by_trend = {
            story.trend_topic: audit.metrics["trend_alignment"]
            for story, audit in scored
        }
        self.assertEqual(alignment_by_trend["Midnight elevator"], 1.0)
        self.assertEqual(alignment_by_trend["Silent call challenge"], 1.0)

    def test_story_trend_topic_survives_resume_serialization(self):
        story = StoryOutput(
            voice_script="The midnight elevator video hid one impossible frame.",
            subtitle_script=[("The midnight elevator video", 0.0, 1.5)],
            hook_line="The elevator video was wrong.",
            duration_seconds=15.0,
            trend_topic="The midnight elevator video",
        )

        restored = deserialize_story(serialize_story(story))
        self.assertEqual(restored.trend_topic, "The midnight elevator video")


class TestTrendAlignmentGate(unittest.TestCase):
    def test_off_topic_story_is_rejected_when_trend_is_required(self):
        story = generate_dynamic_story(ARCHETYPES[0], CONSTRAINTS)
        # Metadata alone must not satisfy the gate if the actual content is
        # still generic.
        story.trend_topic = "The midnight elevator video"
        result = validate_story_content(
            story,
            CONSTRAINTS,
            required_trend="The midnight elevator video",
        )

        self.assertFalse(result.passed)
        self.assertIn("trend", result.reason.lower())

    def test_trend_locked_story_passes_trend_alignment_gate(self):
        story = generate_dynamic_story(
            ARCHETYPES[0],
            CONSTRAINTS,
            trend_topic="The midnight elevator video",
        )
        result = validate_story_content(
            story,
            CONSTRAINTS,
            required_trend="The midnight elevator video",
        )

        self.assertTrue(result.passed, result.reason)


class TestTrendFirstVisuals(unittest.TestCase):
    def test_primary_trend_is_first_visual_query(self):
        story = generate_dynamic_story(ARCHETYPES[0], CONSTRAINTS)
        queries = _generate_visual_queries(
            story,
            ARCHETYPES[0].name,
            trend_topic="The midnight elevator video",
        )

        self.assertEqual(queries[0], "The midnight elevator video")

    def test_selected_story_trend_drives_visual_query_when_not_passed_separately(self):
        story = generate_dynamic_story(
            ARCHETYPES[0],
            CONSTRAINTS,
            trend_topic="The silent call challenge",
        )

        queries = _generate_visual_queries(story, ARCHETYPES[0].name)

        self.assertEqual(queries[0], "The silent call challenge")


if __name__ == "__main__":
    unittest.main()

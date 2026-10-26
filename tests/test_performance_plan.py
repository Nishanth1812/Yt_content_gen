"""Tests for the PlotFlicks narrative performance contract."""

import unittest
from types import SimpleNamespace

from pipeline.performance_plan import (
    build_performance_plan,
    ensure_performance_plan,
    validate_performance_plan,
)


class TestPerformancePlan(unittest.TestCase):
    def test_builds_segmented_plan_with_fish_emotion_cues(self):
        payload = {
            "narration_segments": [
                {
                    "id": "hook",
                    "text": "The door opened by itself.",
                    "emotion": "whispering",
                    "beat_role": "hook",
                },
                {
                    "id": "reveal",
                    "text": "The timestamp was tomorrow.",
                    "emotion": "shocked",
                    "beat_role": "reveal",
                    "pause_before": 0.25,
                },
            ],
            "audio_cues": [
                {"at_segment": "reveal", "kind": "reveal_hit", "intensity": 0.7}
            ],
        }

        plan = build_performance_plan(
            payload,
            "The door opened by itself. The timestamp was tomorrow.",
        )

        self.assertEqual(
            [item.segment_id for item in plan.segments], ["hook", "reveal"]
        )
        self.assertEqual(
            plan.segments[0].cue_text(),
            "[whispering] The door opened by itself.",
        )
        self.assertEqual(plan.audio_cues[0]["kind"], "reveal_hit")
        self.assertTrue(validate_performance_plan(plan).passed)

    def test_legacy_contract_gets_deterministic_segments(self):
        plan = build_performance_plan(
            {}, "The room was empty. Then the light moved."
        )

        self.assertEqual(len(plan.segments), 2)
        self.assertEqual(plan.segments[0].beat_role, "hook")
        self.assertEqual(plan.segments[1].beat_role, "reveal")
        self.assertNotEqual(plan.segments[0].emotion, "neutral")
        self.assertGreater(plan.segments[1].intensity, plan.segments[0].intensity)
        self.assertIn("[", plan.segments[0].cue_text())

    def test_invalid_plan_reports_empty_segment(self):
        plan = build_performance_plan(
            {"narration_segments": [{"id": "hook", "text": ""}]},
            "",
        )

        result = validate_performance_plan(plan)

        self.assertFalse(result.passed)
        self.assertIn("segment", result.reason.lower())

    def test_story_adapter_preserves_visual_and_loop_cues(self):
        story = SimpleNamespace(
            voice_script="The hallway was empty. Then the light moved.",
            visual_beats=[{"query": "flickering hallway", "direction": "hold"}],
            loop_trigger="Watch the timestamp again.",
            performance_plan=None,
        )

        plan = ensure_performance_plan(story)

        self.assertIs(story.performance_plan, plan)
        self.assertEqual(plan.visual_beats[0]["query"], "flickering hallway")
        self.assertEqual(plan.loop_trigger, "Watch the timestamp again.")
        self.assertEqual(plan.segments[0].beat_role, "hook")


if __name__ == "__main__":
    unittest.main()

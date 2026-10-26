"""Tests for performance-plan-driven visual search intent."""

import unittest
from types import SimpleNamespace

from pipeline.performance_plan import NarrationSegment, PerformancePlan
from run_pipeline import _generate_visual_queries


class TestVisualQueryIntent(unittest.TestCase):
    def test_performance_visual_query_precedes_broad_trend_fallback(self):
        story = SimpleNamespace(
            content_category="mystery",
            voice_script="The hallway was empty.",
            mood="tense",
            performance_plan=PerformancePlan(
                segments=(NarrationSegment("hook", "The hallway was empty.", beat_role="hook"),),
                visual_beats=(
                    {"segment_id": "hook", "query": "flickering hallway light", "direction": "hold on the light"},
                ),
            ),
        )

        queries = _generate_visual_queries(
            story,
            "Unsettling Mystery",
            trend_topic="midnight elevator video",
        )

        self.assertEqual(queries[0], "flickering hallway light")
        self.assertIn("midnight elevator video", queries)


if __name__ == "__main__":
    unittest.main()

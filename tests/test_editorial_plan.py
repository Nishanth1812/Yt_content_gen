"""Tests for the shared role-based editorial plan."""

import unittest

from pipeline.editorial_plan import build_editorial_plan, validate_editorial_plan


class TestEditorialPlan(unittest.TestCase):
    def test_builds_role_based_plotflicks_beats(self):
        plan = build_editorial_plan(
            "plotflicks",
            6.0,
            [
                ("hook", 0.0, 1.0),
                ("escalation", 1.0, 4.0),
                ("reveal", 4.0, 6.0),
            ],
        )

        self.assertEqual(
            [beat.role for beat in plan.beats],
            ["hook", "escalation", "reveal"],
        )
        self.assertEqual(plan.beats[-1].effect, "reveal")
        self.assertTrue(validate_editorial_plan(plan).passed)

    def test_invalid_intervals_use_a_safe_context_fallback(self):
        plan = build_editorial_plan("clipnova", 5.0, [("action", 3.0, 2.0)])

        self.assertEqual(len(plan.beats), 1)
        self.assertEqual(plan.beats[0].role, "context")
        self.assertEqual(plan.beats[0].transition, "cut")
        self.assertEqual((plan.beats[0].start, plan.beats[0].end), (0.0, 5.0))

    def test_rejects_unknown_pipeline_name(self):
        with self.assertRaises(ValueError):
            build_editorial_plan("unknown", 5.0, [("hook", 0.0, 1.0)])


if __name__ == "__main__":
    unittest.main()

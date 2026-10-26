"""Tests for the shared role-based editorial plan."""

import unittest

from pipeline.editorial_plan import (
    EditorialBeat,
    EditorialPlan,
    build_editorial_plan,
    validate_editorial_plan,
)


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

    def test_invalid_intervals_use_a_safe_hook_fallback(self):
        plan = build_editorial_plan("clipnova", 5.0, [("action", 3.0, 2.0)])

        self.assertEqual(len(plan.beats), 1)
        self.assertEqual(plan.beats[0].role, "hook")
        self.assertEqual(plan.beats[0].transition, "cut")
        self.assertEqual(plan.beats[0].effect, "hook_zoom")
        self.assertEqual((plan.beats[0].start, plan.beats[0].end), (0.0, 5.0))

    def test_rejects_unknown_pipeline_name(self):
        with self.assertRaises(ValueError):
            build_editorial_plan("unknown", 5.0, [("hook", 0.0, 1.0)])

    def test_plotflicks_plan_always_opens_on_hook_and_closes_on_reveal(self):
        plan = build_editorial_plan(
            "plotflicks",
            6.0,
            [
                ("setup", 0.0, 2.0),
                ("context", 2.0, 4.0),
                ("turn", 4.0, 6.0),
            ],
        )

        self.assertEqual(plan.beats[0].role, "hook")
        self.assertEqual(plan.beats[0].effect, "hook_zoom")
        self.assertEqual(plan.beats[-1].role, "reveal")
        self.assertEqual(plan.beats[-1].effect, "reveal")
        # The middle beat keeps the caller's role.
        self.assertEqual(plan.beats[1].role, "context")

    def test_clipnova_plan_opens_on_hook_and_closes_on_payoff(self):
        plan = build_editorial_plan(
            "clipnova",
            4.0,
            [("context", 0.0, 2.0), ("action", 2.0, 4.0)],
        )

        self.assertEqual(plan.beats[0].role, "hook")
        self.assertEqual(plan.beats[0].effect, "hook_zoom")
        self.assertEqual(plan.beats[-1].role, "payoff")

    def test_compliant_roles_are_preserved(self):
        plan = build_editorial_plan(
            "plotflicks",
            6.0,
            [("hook", 0.0, 1.0), ("setup", 1.0, 3.0), ("reveal", 3.0, 6.0)],
        )

        self.assertEqual(
            [beat.role for beat in plan.beats],
            ["hook", "setup", "reveal"],
        )

    def test_validator_reports_overlap_and_tiny_beats(self):
        plan = EditorialPlan(
            pipeline="plotflicks",
            duration_seconds=4.0,
            beats=(
                EditorialBeat(0.0, 2.0, "hook", effect="hook_zoom"),
                EditorialBeat(1.5, 2.1, "escalation"),
                EditorialBeat(2.1, 4.0, "reveal", effect="reveal"),
            ),
        )

        result = validate_editorial_plan(plan)

        self.assertFalse(result.passed)
        self.assertIn("overlaps", result.reason)

        tiny = EditorialPlan(
            pipeline="plotflicks",
            duration_seconds=4.0,
            beats=(
                EditorialBeat(0.0, 0.2, "hook", effect="hook_zoom"),
                EditorialBeat(0.2, 4.0, "reveal", effect="reveal"),
            ),
        )

        tiny_result = validate_editorial_plan(tiny)

        self.assertFalse(tiny_result.passed)
        self.assertIn("shorter than", tiny_result.reason)

    def test_validator_reports_a_gap_between_beats(self):
        plan = EditorialPlan(
            pipeline="plotflicks",
            duration_seconds=4.0,
            beats=(
                EditorialBeat(0.0, 1.5, "hook", effect="hook_zoom"),
                EditorialBeat(2.0, 4.0, "reveal", effect="reveal"),
            ),
        )

        result = validate_editorial_plan(plan)

        self.assertFalse(result.passed)
        self.assertIn("does not continue", result.reason)


if __name__ == "__main__":
    unittest.main()

"""Tests for deterministic, exactly-scaled viral clip pacing."""

import random
import unittest

from pipeline.advanced_visual_assembler import calculate_viral_pacing
from pipeline.pacing_config import PACING_PRESETS, get_pacing_preset


CONSERVATIVE = {
    "min_clip_duration": 0.6,
    "max_clip_duration": 1.6,
    "first_half_pace": 0.8,
    "second_half_pace": 1.2,
}


class TestCalculateViralPacing(unittest.TestCase):
    def test_durations_sum_to_total_duration(self):
        durations = calculate_viral_pacing(30.0, 12, CONSERVATIVE, rng=random.Random(3))

        self.assertEqual(len(durations), 12)
        self.assertAlmostEqual(sum(durations), 30.0, places=9)

    def test_seeded_rng_is_deterministic(self):
        first = calculate_viral_pacing(24.0, 10, CONSERVATIVE, rng=random.Random(11))
        second = calculate_viral_pacing(24.0, 10, CONSERVATIVE, rng=random.Random(11))
        other = calculate_viral_pacing(24.0, 10, CONSERVATIVE, rng=random.Random(12))

        self.assertEqual(first, second)
        self.assertNotEqual(first, other)
        self.assertEqual(first, calculate_viral_pacing(24.0, 10, CONSERVATIVE, rng=random.Random(11)))

    def test_min_and_max_are_respected_when_total_allows(self):
        durations = calculate_viral_pacing(12.0, 10, CONSERVATIVE, rng=random.Random(5))

        self.assertTrue(all(0.6 - 1e-9 <= d <= 1.6 + 1e-9 for d in durations))
        self.assertAlmostEqual(sum(durations), 12.0, places=9)

    def test_first_half_is_faster_than_second_half(self):
        durations = calculate_viral_pacing(20.0, 10, CONSERVATIVE, rng=random.Random(7))
        first_half = durations[:5]
        second_half = durations[5:]

        self.assertLess(sum(first_half), sum(second_half))

    def test_infeasible_total_scales_proportionally(self):
        durations = calculate_viral_pacing(3.0, 10, CONSERVATIVE, rng=random.Random(2))

        self.assertEqual(len(durations), 10)
        self.assertAlmostEqual(sum(durations), 3.0, places=9)
        self.assertTrue(all(d < 0.6 for d in durations))

    def test_total_above_max_scales_proportionally(self):
        durations = calculate_viral_pacing(40.0, 10, CONSERVATIVE, rng=random.Random(4))

        self.assertAlmostEqual(sum(durations), 40.0, places=9)
        self.assertTrue(all(d > 1.6 for d in durations))

    def test_single_clip_gets_the_whole_duration(self):
        self.assertEqual(calculate_viral_pacing(9.5, 1), [9.5])

    def test_partial_preset_override_still_sums(self):
        durations = calculate_viral_pacing(
            4.0, 4, {"first_half_pace": 0.4}, rng=random.Random(1)
        )

        self.assertAlmostEqual(sum(durations), 4.0, places=9)


class TestPacingPresets(unittest.TestCase):
    def test_story_and_fruit_categories_have_presets(self):
        for category in ("story", "fruit_animated"):
            self.assertIn(category, PACING_PRESETS)

    def test_new_presets_stay_conservative(self):
        for category in ("story", "fruit_animated"):
            preset = get_pacing_preset(category)
            self.assertGreaterEqual(preset["min_clip_duration"], 0.6)
            self.assertLessEqual(preset["max_clip_duration"], 1.6)
            self.assertLess(preset["first_half_pace"], preset["second_half_pace"])


if __name__ == "__main__":
    unittest.main()

"""Regression contract for restrained PlotFlicks cinematic defaults."""

import unittest

from pipeline.advanced_visual_assembler import VIRAL_CONFIG
from pipeline.pacing_config import get_pacing_preset


class TestRenderDefaults(unittest.TestCase):
    def test_plotflicks_default_effects_are_restrained(self):
        self.assertLessEqual(VIRAL_CONFIG["pattern_interrupt_duration"], 0.18)
        self.assertFalse(VIRAL_CONFIG["hook_rgb_glitch_enabled"])
        self.assertLessEqual(
            get_pacing_preset("mystery")["pattern_interrupt_base_times"].count(1.0),
            1,
        )

    def test_mystery_pacing_leaves_space_for_emotional_delivery(self):
        preset = get_pacing_preset("mystery")
        self.assertGreaterEqual(preset["max_clip_duration"], 1.2)
        self.assertLessEqual(preset["micro_zoom_amount"], 0.04)


if __name__ == "__main__":
    unittest.main()

"""Regression contract for restrained PlotFlicks cinematic defaults."""

import unittest

from pipeline.advanced_visual_assembler import (
    VIRAL_CONFIG,
    _load_hook_fonts,
    _render_hook_variant,
)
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

    def test_short_headline_with_subheadline_renders(self):
        impact_font, bold_font = _load_hook_fonts()

        overlay = _render_hook_variant(
            None,
            (108, 192),
            (220, 40, 40, 230),
            "WAIT",
            "FOR IT",
            impact_font,
            bold_font,
        )

        self.assertEqual(overlay.shape, (192, 108, 4))

    def test_surreal_visual_bed_path_is_per_run_and_unique(self):
        """Parallel renders must never share a single visual-bed file.

        Two different run ids produce different bed paths, and when a run's
        own asset directory is given the bed lives underneath it, keyed by
        the run id. Without a run id we fall back to the shared cache dir
        with a per-call unique name (never a fixed shared entry).
        """
        from pathlib import Path
        from tempfile import TemporaryDirectory

        from core.config import PipelineConfig
        from run_pipeline import _surreal_visual_bed_path

        path_a = _surreal_visual_bed_path("run-001", None)
        path_b = _surreal_visual_bed_path("run-002", None)
        self.assertNotEqual(path_a, path_b)

        with TemporaryDirectory() as tmpdir:
            assets_dir = Path(tmpdir)
            under_run = _surreal_visual_bed_path("run-001", assets_dir)
            self.assertEqual(under_run.parent, assets_dir)
            self.assertEqual(under_run.name, "surreal_visual_bed_run-001.mp4")

        fallback_a = _surreal_visual_bed_path(None, None)
        fallback_b = _surreal_visual_bed_path(None, None)
        self.assertNotEqual(fallback_a, fallback_b)
        self.assertEqual(fallback_a.parent, Path(PipelineConfig.cache_dir))


if __name__ == "__main__":
    unittest.main()

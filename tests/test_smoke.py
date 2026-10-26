"""Smoke tests for the pipeline helper modules.

Run from the project root:
    .venv/Scripts/python.exe -m unittest discover -s tests -v
"""

import unittest
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.constraints import ContentConstraints
from pipeline.title_ctr import select_best_title, score_title
from pipeline.hooks_config import get_hook_config
from pipeline.pacing_config import get_pacing_preset
from pipeline.viral_strategy import grade_score


class TestTitleCtr(unittest.TestCase):
    def test_select_best_title_returns_tuple(self):
        titles = [
            "Part 1 of the story",
            "I lied about my terminal illness",
        ]
        result = select_best_title(titles, "mystery")
        self.assertIsInstance(result, tuple)
        best_title, score_data = result
        self.assertIn(best_title, titles)
        self.assertIn("score", score_data)
        self.assertGreaterEqual(score_data["score"], 0.0)

    def test_score_title_returns_float(self):
        score = score_title("I lied about my terminal illness", "mystery")
        self.assertGreaterEqual(score["score"], 0.0)
        self.assertLessEqual(score["score"], 100.0)

    def test_select_best_title_empty(self):
        best_title, score_data = select_best_title([], "mystery")
        self.assertEqual(best_title, "Watch this twice")


class TestHooksConfig(unittest.TestCase):
    def test_get_hook_config_known_archetype(self):
        cfg = get_hook_config("Shocking Reveal")
        self.assertIn("hook_duration", cfg)
        self.assertEqual(cfg["hook_duration"], 0.3)
        self.assertIn("hook_rgb_glitch_enabled", cfg)
        self.assertFalse(cfg["hook_rgb_glitch_enabled"])

    def test_get_hook_config_unknown_archetype(self):
        cfg = get_hook_config("Nonexistent Archetype")
        self.assertIn("hook_duration", cfg)
        self.assertEqual(cfg["hook_duration"], 0.5)

    def test_hook_config_returns_an_independent_complete_copy(self):
        first = get_hook_config("Shocking Reveal")
        first["hook_duration"] = 999

        second = get_hook_config("Shocking Reveal")
        self.assertEqual(second["hook_duration"], 0.3)
        self.assertIn("hook_invert_enabled", second)

    def test_hook_renderer_accepts_partial_archetype_override(self):
        import numpy as np
        from pipeline.advanced_visual_assembler import apply_hook_zoom

        frame = np.zeros((32, 32, 3), dtype=np.uint8)
        rendered = apply_hook_zoom(
            frame,
            0.1,
            1.0,
            is_first_clip=True,
            hook_config={"hook_duration": 0.3},
        )

        self.assertEqual(rendered.shape, frame.shape)
        self.assertEqual(rendered.dtype, frame.dtype)


class TestPacingConfig(unittest.TestCase):
    def test_get_pacing_preset_known_category(self):
        cfg = get_pacing_preset("mystery")
        self.assertIn("pattern_interrupt_base_times", cfg)

    def test_get_pacing_preset_unknown_category(self):
        cfg = get_pacing_preset("does-not-exist")
        self.assertIn("pattern_interrupt_base_times", cfg)

    def test_pacing_renderer_accepts_partial_override(self):
        from pipeline.advanced_visual_assembler import calculate_viral_pacing

        durations = calculate_viral_pacing(
            4.0,
            4,
            {"first_half_pace": 0.4},
        )

        self.assertEqual(len(durations), 4)
        self.assertAlmostEqual(sum(durations), 4.0, places=6)


class TestViralScoring(unittest.TestCase):
    def test_grade_thresholds(self):
        self.assertEqual(grade_score(89.0), "A")
        self.assertEqual(grade_score(80.0), "B")
        self.assertEqual(grade_score(70.0), "C")
        self.assertEqual(grade_score(55.0), "F")

    def test_retention_duration_cap(self):
        # 100-word story at 10s is >4.5 wps -> should flag rushed pacing.
        risks = []
        strengths = []
        constraints = ContentConstraints()
        from pipeline.viral_strategy import _score_retention, split_sentences
        text = "word " * 100
        score = _score_retention(
            text,
            split_sentences(text),
            constraints,
            risks,
            strengths,
            duration=10.0,
        )
        self.assertLessEqual(score, 12)
        self.assertTrue(any("rushed" in r for r in risks))


class TestOverlayDedupe(unittest.TestCase):
    """create_hook_text_overlay (single variant) and generate_thumbnail_variants
    (both A/B) must share one render path and differ by accent color."""

    def setUp(self):
        from pipeline.advanced_visual_assembler import create_hook_text_overlay, generate_thumbnail_variants
        self.create_overlay = create_hook_text_overlay
        self.generate_variants = generate_thumbnail_variants

        class _StubStory:
            hook_line = "He was hiding something behind the mirror"
            content_category = "mystery"
        self.story = _StubStory()

    def test_single_variant_has_shape(self):
        overlay = self.create_overlay(self.story, "Unsettling Mystery", (1080, 1920))
        self.assertIsNotNone(overlay)
        self.assertEqual(overlay.shape, (1920, 1080, 4))

    def test_variants_returns_both(self):
        variants = self.generate_variants(self.story, "Unsettling Mystery", (1080, 1920))
        self.assertEqual(set(variants.keys()), {"A", "B"})
        self.assertEqual(variants["A"].shape, (1920, 1080, 4))
        self.assertEqual(variants["B"].shape, (1920, 1080, 4))

    def test_variants_differ_by_accent(self):
        import numpy as np
        variants = self.generate_variants(self.story, "Unsettling Mystery", (1080, 1920))
        self.assertFalse(np.array_equal(variants["A"], variants["B"]))


if __name__ == "__main__":
    unittest.main()

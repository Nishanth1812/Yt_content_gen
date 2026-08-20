"""Tests for deterministic video-frame quality measurements."""

import unittest

import numpy as np

from pipeline.visual_quality import evaluate_visual_samples, measure_frame_quality


class TestVisualQuality(unittest.TestCase):
    def test_marks_near_black_and_low_detail_frames(self):
        black = np.zeros((64, 64, 3), dtype=np.uint8)
        flat = np.full((64, 64, 3), 120, dtype=np.uint8)

        self.assertTrue(measure_frame_quality(black).near_black)
        self.assertTrue(measure_frame_quality(flat).low_detail)

    def test_records_exact_duplicate_sample_pair(self):
        gradient = np.tile(np.arange(64, dtype=np.uint8), (64, 1))
        rgb = np.stack([gradient, gradient, gradient], axis=2)

        report = evaluate_visual_samples([(0.0, rgb), (1.0, rgb.copy())])

        self.assertEqual(report.duplicate_pairs, ((0.0, 1.0),))
        self.assertFalse(report.passed)

    def test_rejects_invalid_frame_shape(self):
        with self.assertRaises(ValueError):
            measure_frame_quality(np.zeros((32, 32), dtype=np.uint8))


if __name__ == "__main__":
    unittest.main()

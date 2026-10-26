"""Tests for deterministic video-frame quality measurements."""

import unittest

import numpy as np

from pipeline.visual_quality import (
    evaluate_visual_samples,
    measure_frame_quality,
)


def vector_art_frame(height: int = 270, width: int = 152,
                     character_column: int = 60) -> np.ndarray:
    """Mimic the procedural lane: flat vector shapes on a smooth gradient."""
    gray = np.tile(np.linspace(35.0, 95.0, width)[np.newaxis, :], (height, 1))
    frame = np.repeat(gray[:, :, np.newaxis], 3, axis=2)
    # Bright flat "character" block, a dark "prop" band, and the scatter of
    # small dots the procedural backdrops carry.
    frame[130:172, character_column: character_column + 34, :] = 205.0
    frame[138:146, character_column + 8: character_column + 16, :] = 40.0
    frame[138:146, character_column + 20: character_column + 28, :] = 40.0
    frame[240:265, :, :] = 55.0
    for row, col in ((18, 20), (30, 120), (60, 40), (90, 130), (110, 12),
                     (200, 140), (230, 24), (215, 90)):
        frame[row: row + 4, col: col + 4, :] = 235.0
    return np.clip(frame, 0, 255).astype(np.uint8)


def bare_gradient_frame(height: int = 270, width: int = 152) -> np.ndarray:
    """A pure smooth gradient with no rendered content at all."""
    gray = np.tile(np.linspace(35.0, 95.0, width)[np.newaxis, :], (height, 1))
    frame = np.repeat(gray[:, :, np.newaxis], 3, axis=2)
    return np.clip(frame, 0, 255).astype(np.uint8)


class TestVisualQuality(unittest.TestCase):
    def test_marks_near_black_and_low_detail_frames(self):
        black = np.zeros((64, 64, 3), dtype=np.uint8)
        flat = np.full((64, 64, 3), 120, dtype=np.uint8)

        self.assertTrue(measure_frame_quality(black).near_black)
        self.assertTrue(measure_frame_quality(flat).low_detail)

    def test_accepts_flat_vector_art_on_gradient(self):
        """Fruit renders are flat vector art on gradients; the mean
        neighbouring-pixel diff of such frames can dip to ~2.8, below the old
        photographic MIN_DETAIL threshold, yet the frames are valid. Edge
        presence must keep them passing."""
        art = measure_frame_quality(vector_art_frame())

        self.assertFalse(art.low_detail)
        self.assertFalse(art.near_black)

    def test_vector_art_report_passes_end_to_end(self):
        first = evaluate_visual_samples([
            (0.0, vector_art_frame(character_column=30)),
            (1.0, vector_art_frame(character_column=100)),
        ])
        second = evaluate_visual_samples([
            (0.0, vector_art_frame()),
            (0.5, bare_gradient_frame()),
        ])

        self.assertTrue(first.passed)
        self.assertEqual(first.duplicate_pairs, ())
        self.assertFalse(second.passed)

    def test_rejects_bare_gradient_with_no_content(self):
        """A degenerate smooth background (no character, no props, no edges)
        must still be flagged as an empty frame."""
        report = evaluate_visual_samples([
            (0.0, bare_gradient_frame()),
            (1.0, bare_gradient_frame()),
        ])

        self.assertFalse(report.passed)
        for timestamp, sample in report.samples:
            self.assertTrue(sample.low_detail)
            self.assertAlmostEqual(sample.edge_fraction, 0.0, places=3)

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

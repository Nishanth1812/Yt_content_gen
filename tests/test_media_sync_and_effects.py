"""Regression tests for smooth motion and caption/audio timing inputs."""

import unittest

import numpy as np

from pipeline.advanced_visual_assembler import VIRAL_CONFIG, apply_pattern_interrupt
from pipeline.text_cleanup import preprocess_script_for_drama


class TestSmoothVisualEffects(unittest.TestCase):
    def test_pattern_interrupt_is_eased_at_the_edges(self):
        gradient = np.arange(48 * 48, dtype=np.uint8).reshape(48, 48)
        frame = np.stack([gradient, np.flipud(gradient), gradient.T], axis=2)

        apply_pattern_interrupt(frame, 0.99, 4.0, [1.0])
        edge = apply_pattern_interrupt(frame, 1.0, 4.0, [1.0])
        middle = apply_pattern_interrupt(frame, 1.0 + 0.5 * 0.15, 4.0, [1.0])
        duration = float(VIRAL_CONFIG["pattern_interrupt_duration"])
        after = apply_pattern_interrupt(frame, 1.0 + duration + 0.01, 4.0, [1.0])

        edge_delta = np.abs(edge.astype(np.int16) - frame.astype(np.int16)).mean()
        middle_delta = np.abs(middle.astype(np.int16) - frame.astype(np.int16)).mean()
        after_delta = np.abs(after.astype(np.int16) - frame.astype(np.int16)).mean()

        self.assertLessEqual(edge_delta, 1.0)
        self.assertGreater(middle_delta, edge_delta)
        self.assertLessEqual(after_delta, 1.0)


class TestTtsCaptionInput(unittest.TestCase):
    def test_tts_preprocessing_does_not_insert_untracked_pause_tokens(self):
        script = "Then I saw the door. Suddenly it opened."

        processed = preprocess_script_for_drama(script)

        self.assertEqual(processed, script)
        self.assertNotIn("then...", processed.lower())
        self.assertNotIn("suddenly...", processed.lower())


if __name__ == "__main__":
    unittest.main()

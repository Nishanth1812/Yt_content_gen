"""Tests for passing the beat timeline into the existing renderer."""

import inspect
import unittest

from pipeline.advanced_visual_assembler import assemble_advanced_video


class TestRendererTimeline(unittest.TestCase):
    def test_renderer_accepts_optional_edit_timeline(self):
        parameters = inspect.signature(assemble_advanced_video).parameters

        self.assertIn("edit_timeline", parameters)
        self.assertIsNone(parameters["edit_timeline"].default)


if __name__ == "__main__":
    unittest.main()

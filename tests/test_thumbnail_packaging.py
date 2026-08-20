"""Tests for renderer-agnostic thumbnail packaging."""

import tempfile
import unittest
from pathlib import Path

from PIL import Image

from pipeline.thumbnail_packaging import package_thumbnail_frames


class TestThumbnailPackaging(unittest.TestCase):
    def test_packages_primary_candidates_and_report(self):
        frame = Image.new("RGB", (108, 192), (70, 50, 30))
        with tempfile.TemporaryDirectory() as directory:
            artifact = package_thumbnail_frames(
                {"reveal": frame}, Path(directory), "story", "The clock stopped", "mystery"
            )
        self.assertIn(artifact["selected_mode"], {"evidence_closeup", "story_tension", "clean_cinematic"})
        self.assertTrue(artifact["thumbnail"].endswith("story_thumbnail_primary.jpg"))
        self.assertEqual(len(artifact["candidates"]), 3)


if __name__ == "__main__":
    unittest.main()

"""Tests for distinct, factual thumbnail composition packages."""

import json
import tempfile
import unittest
from pathlib import Path

from PIL import Image

from pipeline.thumbnail_system import (
    build_thumbnail_brief,
    compose_thumbnail_candidates,
    save_thumbnail_package,
)


class TestThumbnailSystem(unittest.TestCase):
    def test_creates_three_distinct_compositions_and_report(self):
        frame = Image.new("RGB", (108, 192), (30, 70, 120))
        brief = build_thumbnail_brief("The timestamp was tomorrow morning", "mystery")

        package = compose_thumbnail_candidates(
            brief,
            {"reveal": frame},
            target_size=(108, 192),
        )

        self.assertEqual(
            {candidate.mode for candidate in package.candidates},
            {"evidence_closeup", "story_tension", "clean_cinematic"},
        )
        self.assertEqual(len({candidate.image.tobytes() for candidate in package.candidates}), 3)

        with tempfile.TemporaryDirectory() as directory:
            paths = save_thumbnail_package(package, Path(directory), "story")
            self.assertTrue(paths.primary.exists())
            self.assertTrue(paths.report.exists())
            report = json.loads(paths.report.read_text(encoding="utf-8"))
            self.assertIn(report["selected_mode"], {candidate.mode for candidate in package.candidates})

    def test_limits_thumbnail_copy_to_four_words(self):
        brief = build_thumbnail_brief("One two three four five six", "mystery")

        self.assertLessEqual(len(brief.copy.split()), 4)


if __name__ == "__main__":
    unittest.main()

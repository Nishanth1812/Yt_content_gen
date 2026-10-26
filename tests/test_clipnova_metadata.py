"""Offline tests for ClipNova metadata text export and overlay placement."""

import tempfile
import unittest
from pathlib import Path

import numpy as np

from pipeline.clipnova.metadata import ClipMetadata, save_metadata_text
from pipeline.clipnova.render import _build_watermark, _hook_overlay


def _metadata() -> ClipMetadata:
    return ClipMetadata(
        clip_id="clip-001_01",
        title="Title here",
        description="Description here\n\nSecond line",
        tags=("#Gaming", "#Shorts"),
        category="Gaming",
        keywords=("gaming", "shorts"),
        hook_text="Hook text",
        estimated_engagement_score=72.5,
    )


class TestSaveMetadataText(unittest.TestCase):
    def test_writes_copy_paste_text_file(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            out = Path(temp_dir) / "clip_metadata.txt"
            save_metadata_text(_metadata(), out)

            text = out.read_text(encoding="utf-8")
            self.assertIn("TITLE\nTitle here", text)
            self.assertIn("DESCRIPTION\nDescription here\n\nSecond line", text)
            self.assertIn("TAGS\n#Gaming #Shorts", text)
            self.assertIn("KEYWORDS\ngaming, shorts", text)
            self.assertIn("CATEGORY\nGaming", text)
            self.assertIn("HOOK\nHook text", text)


class TestHookOverlayPlacement(unittest.TestCase):
    def test_banner_starts_inside_safe_area(self):
        overlay = _hook_overlay("Short hook text", 1080, 1920)
        alpha = np.asarray(overlay)[:, :, 3]
        rows = np.where(alpha.any(axis=1))[0]
        self.assertTrue(rows.size > 0)
        self.assertGreaterEqual(int(rows.min()), 250)
        self.assertLess(int(rows.min()), 500)

    def test_watermark_above_bottom_ui_zone(self):
        clip = _build_watermark(1080, 1920, 10.0)
        x, y = clip.pos(0)
        self.assertEqual(x, "center")
        self.assertGreaterEqual(int(y), 1300)
        self.assertLess(int(y), 1800)


if __name__ == "__main__":
    unittest.main()

"""Offline tests for ClipNova thumbnail extraction and variants."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from pipeline.clipnova.thumbnail import (
    extract_clip_thumbnail,
    generate_thumbnail_variants,
)


class TestExtractClipThumbnail(unittest.TestCase):
    def test_returns_false_without_ffmpeg(self):
        with patch("shutil.which", return_value=None):
            self.assertFalse(
                extract_clip_thumbnail(Path("v.mp4"), Path("t.jpg"))
            )

    def test_extracts_and_enhances_frame(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            out = root / "thumb.jpg"

            def _fake_run(cmd, **kwargs):
                frame = out.with_suffix(".frame.png")
                Image.new("RGB", (320, 568), (90, 20, 20)).save(frame)
                return type("R", (), {"returncode": 0, "stderr": b""})()

            with (
                patch("shutil.which", return_value="ffmpeg"),
                patch("subprocess.run", side_effect=_fake_run),
            ):
                self.assertTrue(extract_clip_thumbnail(Path("v.mp4"), out, timestamp=1.0))
            self.assertTrue(out.exists())


class TestGenerateThumbnailVariants(unittest.TestCase):
    def test_writes_red_and_orange_variants(self):
        import shutil
        import subprocess

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            base = root / "base.jpg"
            Image.new("RGB", (100, 100), (30, 30, 30)).save(base)
            with (
                patch("shutil.which", return_value="ffmpeg"),
                patch.object(Path, "exists", return_value=True),
                patch("subprocess.run", return_value=type("R", (), {"returncode": 0, "stderr": b""})()),
            ):
                paths = generate_thumbnail_variants(base, root, "clip")

            names = [p.name for p in paths]
            self.assertIn("clip_thumbnail_red.jpg", names)
            self.assertIn("clip_thumbnail_orange.jpg", names)

"""Offline tests for the ClipNova QA gate."""

import unittest
from pathlib import Path
from unittest.mock import patch

from pipeline.clipnova.qa import validate_clipnova_output


def _probe_output(stdout, returncode=0):
    return type(
        "R",
        (),
        {"returncode": returncode, "stdout": stdout, "stderr": b""},
    )()


class TestClipNovaQa(unittest.TestCase):
    def test_missing_file_fails(self):
        with patch("shutil.which", return_value="ffprobe"):
            result = validate_clipnova_output(Path("/missing.mp4"))
        self.assertFalse(result["passed"])
        self.assertIn("not found", result["reason"])

    def test_metadata_checks_pass(self):
        with (
            patch("shutil.which", return_value="ffprobe"),
            patch("subprocess.run", return_value=_probe_output(b"1080,1920,30/1\n15.000000")),
            patch.object(Path, "exists", return_value=True),
        ):
            result = validate_clipnova_output(Path("clip.mp4"), max_duration=59.0)

        self.assertTrue(result["passed"])
        self.assertEqual(result["duration"], 15.0)
        self.assertEqual(result["resolution"], (1080, 1920))
        self.assertEqual(result["fps"], 30.0)
        self.assertTrue(result["audio"])

    def test_overlong_video_fails(self):
        with (
            patch("shutil.which", return_value="ffprobe"),
            patch("subprocess.run", return_value=_probe_output(b"1080,1920,30/1\n70.000000")),
            patch.object(Path, "exists", return_value=True),
        ):
            result = validate_clipnova_output(Path("clip.mp4"), max_duration=59.0)

        self.assertFalse(result["passed"])
        self.assertIn("long", result["reason"])

    def test_wrong_resolution_fails(self):
        with (
            patch("shutil.which", return_value="ffprobe"),
            patch("subprocess.run", return_value=_probe_output(b"720,1280,30/1\n20.000000")),
            patch.object(Path, "exists", return_value=True),
        ):
            result = validate_clipnova_output(Path("clip.mp4"), max_duration=59.0)

        self.assertFalse(result["passed"])
        self.assertIn("resolution", result["reason"])

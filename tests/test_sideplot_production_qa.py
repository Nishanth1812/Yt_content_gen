"""Focused test for the Sideplot production-QA wiring.

``_production_qa`` builds a :class:`QaContext` from the delivered master and the
edit's scenes/captions and returns the shared gate report. These tests prove the
wiring works against a real file and that the caption-overlap gate fails a real
overlap and passes clean captions, instead of claiming a subjective verdict.
"""

from __future__ import annotations

import pytest

import shutil
import subprocess
import tempfile
import unittest
from dataclasses import replace
import os
from pathlib import Path
from unittest.mock import patch

from core.config import SIDEPLOT_PROFILE
from pipeline.sideplot_runner import (
    _final_black_interval,
    _production_qa,
    _quality_report,
    _repeated_visuals,
)

_FFMPEG_CANDIDATES = (
    os.environ.get("LOCALAPPDATA", "") + r"\Microsoft\WinGet\Packages"
    r"\Gyan.FFmpeg_Microsoft.Winget.Source_8wekyb3d8bbwe"
    r"\ffmpeg-7.1.1-full_build\bin\ffmpeg.exe",
)


def _ffmpeg() -> str:
    found = shutil.which("ffmpeg")
    if found:
        return found
    for candidate in _FFMPEG_CANDIDATES:
        if Path(candidate).is_file():
            return candidate
    raise unittest.SkipTest("ffmpeg is not available")


def _make_video(path: Path, seconds: float = 20.0, size: str = "1080x1920") -> Path:
    subprocess.run(
        [
            _ffmpeg(), "-y", "-v", "error",
            "-f", "lavfi", "-i", f"testsrc2=s={size}:r=30:d={seconds}",
            "-f", "lavfi", "-i", f"sine=frequency=220:duration={seconds}",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "ultrafast",
            "-c:a", "aac", "-ar", "48000", "-ac", "2", "-shortest",
            str(path),
        ],
        check=True,
        capture_output=True,
    )
    return path


def _make_black_tail_video(
    path: Path, seconds: float = 6.0, tail: float = 2.0, size: str = "216x384"
) -> Path:
    """A moving clip that ends in ``tail`` seconds of dead black."""
    lead = seconds - tail
    subprocess.run(
        [
            _ffmpeg(), "-y", "-v", "error",
            "-f", "lavfi", "-i", f"testsrc2=s={size}:r=30:d={lead}",
            "-f", "lavfi", "-i", f"color=c=black:s={size}:r=30:d={tail}",
            "-f", "lavfi", "-i", f"sine=frequency=220:duration={seconds}",
            "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0[v]",
            "-map", "[v]", "-map", "2:a:0",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "ultrafast",
            "-c:a", "aac", "-ar", "48000", "-ac", "2", "-shortest",
            str(path),
        ],
        check=True,
        capture_output=True,
    )
    return path


def _make_tailed_video(
    path: Path,
    tail: float,
    *,
    audio_seconds: float | None = None,
    tail_color: str = "black",
    seconds: float = 6.0,
    size: str = "216x384",
) -> Path:
    """Moving clip + ``tail`` s of ``tail_color``; optionally a longer audio bed."""
    lead = seconds - tail
    audio = audio_seconds if audio_seconds is not None else seconds
    command = [
        _ffmpeg(), "-y", "-v", "error",
        "-f", "lavfi", "-i", f"testsrc2=s={size}:r=30:d={lead}",
        "-f", "lavfi", "-i", f"color=c={tail_color}:s={size}:r=30:d={tail}",
        "-f", "lavfi", "-i", f"sine=frequency=220:duration={audio}",
        "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0[v]",
        "-map", "[v]", "-map", "2:a:0",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "ultrafast",
        "-c:a", "aac", "-ar", "48000", "-ac", "2",
    ]
    if audio <= seconds:
        command.append("-shortest")
    command.append(str(path))
    subprocess.run(command, check=True, capture_output=True)
    return path


def _scenes(count: int, *, span: float = 2.0) -> list[dict]:
    return [
        {
            "id": f"scene_{i + 1:02}",
            "start": i * span,
            "end": (i + 1) * span,
            "narration": f"Line number {i + 1} of the story.",
            "visual_asset_id": f"visual_{i + 1}",
            "visual_motion": "slow_zoom",
        }
        for i in range(count)
    ]


@pytest.mark.ffmpeg
@pytest.mark.slow
class ProductionQaWiringTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="sideplot_qa_"))
        self.video = _make_video(self.tmp / "master.mp4", 20.0)

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _run(self, captions: list[tuple[str, float, float]]) -> dict:
        scenes = _scenes(10)
        package = {
            "hook": {"overlay_text": "THE SIGNAL THAT NEVER STOPS"},
            "scenes": [{"narration": s["narration"]} for s in scenes],
        }
        return _production_qa(
            package,
            scenes,
            captions,
            self.video,
            20.0,
            {"integrated_lufs": -16.0, "true_peak_db": -2.0, "loudness_range": 5.0},
            SIDEPLOT_PROFILE,
        )

    def _gate(self, report: dict, name: str) -> dict | None:
        return next((gate for gate in report.get("gates", []) if gate["name"] == name), None)

    def test_clean_captions_pass_the_overlap_gate(self):
        captions = [(f"caption {i}", i * 2.0, (i + 1) * 2.0) for i in range(10)]
        report = self._run(captions)
        self.assertNotIn("error", report)
        overlap = self._gate(report, "sync.caption_overlap")
        self.assertIsNotNone(overlap)
        self.assertTrue(overlap["passed"])
        self.assertNotIn(
            "sync.caption_overlap", [gate["name"] for gate in report["failures"]]
        )

    def test_overlapping_captions_fail_the_overlap_gate(self):
        captions = [("one", 0.0, 3.0), ("two", 2.0, 5.0)] + [
            (f"caption {i}", i * 2.0, (i + 1) * 2.0) for i in range(2, 10)
        ]
        report = self._run(captions)
        self.assertNotIn("error", report)
        overlap = self._gate(report, "sync.caption_overlap")
        self.assertFalse(overlap["passed"])
        self.assertIn("sync.caption_overlap", [gate["name"] for gate in report["failures"]])

    def test_gate_failure_is_captured_not_raised(self):
        with patch(
            "pipeline.qa.production_qa.run_production_qa", side_effect=RuntimeError("boom")
        ):
            report = self._run([("caption", 0.0, 2.0)])
        self.assertIn("error", report)


@pytest.mark.ffmpeg
@pytest.mark.slow
class FinalBlackSampleTests(unittest.TestCase):
    """The pre-publish quality gate must fail a video that ends in dead black."""

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="sideplot_final_black_"))
        # Small frames keep this offline render fast; the check is resolution-agnostic.
        self.profile = replace(SIDEPLOT_PROFILE, width=216, height=384)
        self.duration = 6.0
        self.black_video = _make_black_tail_video(self.tmp / "black.mp4", self.duration, 2.0)
        self.clean_video = _make_video(self.tmp / "clean.mp4", self.duration, size="216x384")

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _quality(self, video: Path) -> tuple[list[str], dict]:
        from pipeline.sideplot_media import probe_media

        scenes = [
            {
                "id": f"scene_{index + 1:02}",
                "start": index * 2.0,
                "end": (index + 1) * 2.0,
                "narration_end": (index + 1) * 2.0,
                "narration": "A line of the story.",
                "visual_asset_id": f"visual_{index + 1}",
            }
            for index in range(3)
        ]
        package = {
            "hook": {"overlay_text": "THE SIGNAL"},
            "scenes": [{"narration": scene["narration"]} for scene in scenes],
        }
        probe = probe_media(video)
        return _quality_report(
            package, scenes, [], {}, probe, video, self.duration,
            caption_source="narration", profile=self.profile,
        )

    def test_black_tail_helper_ignores_mid_video_dips(self):
        self.assertIsNone(_final_black_interval([(2.0, 2.6)], self.duration))
        self.assertEqual(_final_black_interval([(4.0, 5.97)], self.duration), (4.0, 5.97))

    def test_dead_final_sample_is_a_hard_error(self):
        errors, qa = self._quality(self.black_video)
        self.assertTrue(any("final sample is fully black" in error for error in errors), errors)
        self.assertEqual(qa["summary"]["status"], "FAIL")
        self.assertIsNotNone(qa["summary"]["final_black_sample"])
        self.assertIn(
            "video.final_black", [gate["name"] for gate in qa["production_qa"]["gates"]]
        )

    def test_clean_video_has_no_final_black_error(self):
        errors, qa = self._quality(self.clean_video)
        self.assertFalse(any("final sample is fully black" in error for error in errors), errors)
        self.assertIsNone(qa["summary"]["final_black_sample"])

    def test_black_tail_found_when_audio_outlasts_the_video_stream(self):
        # Container duration 7s, video stream 6s. The local hard gate must use
        # the video-stream duration or the 6s tail looks like a mid-file dip.
        mismatch = _make_tailed_video(
            self.tmp / "mismatch.mp4", 2.0, audio_seconds=7.0
        )
        errors, qa = self._quality(mismatch)
        self.assertTrue(any("final sample is fully black" in e for e in errors), errors)
        self.assertIsNotNone(qa["summary"]["final_black_sample"])

    def test_short_black_tail_is_a_hard_error(self):
        short_tail = _make_tailed_video(self.tmp / "shorttail.mp4", 0.3)
        errors, qa = self._quality(short_tail)
        self.assertTrue(any("final sample is fully black" in e for e in errors), errors)
        self.assertIsNotNone(qa["summary"]["final_black_sample"])

    def test_dark_nonblack_ending_is_not_a_dead_final_sample(self):
        dark = _make_tailed_video(
            self.tmp / "darkend.mp4", 2.0, tail_color="0x14141c"
        )
        errors, qa = self._quality(dark)
        self.assertFalse(any("final sample is fully black" in e for e in errors), errors)
        self.assertIsNone(qa["summary"]["final_black_sample"])


class RepeatedVisualTests(unittest.TestCase):
    """The visual-mismatch check: the same visual must not repeat back to back."""

    def test_flags_a_repeated_visual(self):
        scenes = [
            {"id": "scene_01", "visual_asset_id": "a"},
            {"id": "scene_02", "visual_asset_id": "a"},
            {"id": "scene_03", "visual_asset_id": "b"},
        ]
        self.assertEqual(_repeated_visuals(scenes), ["scene_02"])

    def test_distinct_visuals_are_not_flagged(self):
        scenes = [
            {"id": "scene_01", "visual_asset_id": "a"},
            {"id": "scene_02", "visual_asset_id": "b"},
        ]
        self.assertEqual(_repeated_visuals(scenes), [])


class OnScreenCtaTests(unittest.TestCase):
    """The requested sign-off is on-screen only, never a spoken promo."""

    def test_cta_copy_is_cross_platform_and_never_a_spoken_promo(self):
        from pipeline.qa.production_qa import BANNED_PHRASES
        from pipeline.sideplot_runner import _cta_copy

        text = _cta_copy({"branding": {"handle": "@sideplot"}}, SIDEPLOT_PROFILE)
        self.assertEqual(text, "Follow for more stories")
        self.assertIn("follow", text.casefold())
        for phrase in BANNED_PHRASES:
            self.assertNotIn(phrase, text.casefold())
        script = "The door opened. Nobody was there."
        self.assertNotIn(text, script)


class UnmeasuredQaVerdictTests(unittest.TestCase):
    """A build report must not say 'passed' when the shared gate never ran."""

    def test_unavailable_gate_is_reported_as_unmeasured(self):
        package = {"scenes": [{"narration": "A line."}]}
        scenes = [{"id": "s1", "start": 0.0, "end": 2.0, "narration_end": 2.0, "narration": "A line.", "visual_asset_id": "v"}]
        probe = {
            "width": SIDEPLOT_PROFILE.width, "height": SIDEPLOT_PROFILE.height, "fps": SIDEPLOT_PROFILE.fps,
            "video_duration_seconds": 2.0, "video_frames": 60, "video_codec": "h264",
            "audio_codec": "aac", "audio_present": True, "duration_seconds": 2.0,
        }
        with patch("pipeline.sideplot_runner._production_qa", return_value={"error": "gate unavailable"}), \
                patch("pipeline.sideplot_runner._loudness", return_value={"integrated_lufs": -16.0, "true_peak_db": -2.0}), \
                patch("pipeline.sideplot_runner._black_ranges", return_value=[]), \
                patch("pipeline.sideplot_runner._run"):
            errors, qa = _quality_report(
                package, scenes, [], {}, probe, Path("master.mp4"), 2.0,
                caption_source="narration", profile=SIDEPLOT_PROFILE,
            )

        self.assertEqual(errors, [])
        self.assertEqual(qa["summary"]["production_qa_status"], "unmeasured")
        self.assertTrue(any("gate unavailable" in warning for warning in qa["warnings"]))


class DurationBriefWarningTests(unittest.TestCase):
    """An edit over the under-25s brief is warned about, never silently kept."""

    def _report(self, duration: float) -> dict:
        probe = {
            "width": SIDEPLOT_PROFILE.width, "height": SIDEPLOT_PROFILE.height,
            "fps": SIDEPLOT_PROFILE.fps, "video_duration_seconds": duration,
            "video_frames": round(duration * SIDEPLOT_PROFILE.fps),
            "video_codec": "h264", "audio_codec": "aac", "audio_present": True,
            "duration_seconds": duration,
        }
        scenes = [{
            "id": "s1", "start": 0.0, "end": duration, "narration_end": duration,
            "narration": "A line.", "visual_asset_id": "v",
        }]
        with patch("pipeline.sideplot_runner._loudness", return_value={"integrated_lufs": -16.0, "true_peak_db": -2.0}), \
                patch("pipeline.sideplot_runner._black_ranges", return_value=[]), \
                patch("pipeline.sideplot_runner._production_qa", return_value={"passed": True, "failures": [], "warnings": [], "gates": []}), \
                patch("pipeline.sideplot_runner._run"):
            errors, qa = _quality_report(
                {"scenes": [{"narration": "A line."}]}, scenes, [], {}, probe,
                Path("master.mp4"), duration, caption_source="narration", profile=SIDEPLOT_PROFILE,
            )
        self.assertEqual(errors, [])
        return qa

    def test_over_brief_edit_is_warned_not_failed(self):
        qa = self._report(26.0)
        self.assertTrue(
            any("under-25s Sideplot brief" in warning for warning in qa["warnings"]),
            qa["warnings"],
        )
        self.assertEqual(qa["summary"]["status"], "PASS")

    def test_brief_length_edit_has_no_over_brief_warning(self):
        qa = self._report(24.5)
        self.assertFalse(
            any("under-25s Sideplot brief" in warning for warning in qa["warnings"]),
            qa["warnings"],
        )


if __name__ == "__main__":
    unittest.main()
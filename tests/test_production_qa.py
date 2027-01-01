"""Tests for the end-to-end production QA gates.

Every gate is exercised against real media: a synthetic video and a synthetic
voice track are produced with ffmpeg in a temp directory, so the measured
gates (loudness, black frames, frozen frames, duration delta) run against
actual bytes rather than mocks.
"""

from __future__ import annotations

import pytest

import json
import shutil
import subprocess
import tempfile
import os
import unittest
from unittest import mock
import wave
from pathlib import Path

import numpy as np

from pipeline.qa.production_qa import (
    GATE_NAMES,
    NOT_MEASURED,
    GateResult,
    QaContext,
    QaReport,
    probe_media,
    run_production_qa,
)


FFMPEG_CANDIDATES = (
    os.environ.get("LOCALAPPDATA", "") + r"\Microsoft\WinGet\Packages"
    r"\Gyan.FFmpeg_Microsoft.Winget.Source_8wekyb3d8bbwe"
    r"\ffmpeg-7.1.1-full_build\bin\ffmpeg.exe",
)


def ffmpeg() -> str:
    found = shutil.which("ffmpeg")
    if found:
        return found
    for candidate in FFMPEG_CANDIDATES:
        if Path(candidate).is_file():
            return candidate
    raise unittest.SkipTest("ffmpeg is not available")


def make_tone(path: Path, seconds: float, freq: float = 220.0, rate: int = 48000) -> Path:
    frames = int(rate * seconds)
    t = np.linspace(0, seconds, frames, endpoint=False)
    data = (0.25 * np.sin(2 * np.pi * freq * t) * 32767).astype("<i2")
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(data.tobytes())
    return path


def make_video(path: Path, seconds: float, size: str = "1080x1920", fps: int = 30) -> Path:
    # `testsrc2` moves every frame; a solid colour would (correctly) trip the
    # frozen-frame gate, which is exactly what that gate is for.
    subprocess.run(
        [
            ffmpeg(), "-y", "-v", "error",
            "-f", "lavfi", "-i", f"testsrc2=s={size}:r={fps}:d={seconds}",
            "-f", "lavfi", "-i", f"sine=frequency=220:duration={seconds}",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "ultrafast",
            "-c:a", "aac", "-ar", "48000", "-ac", "2", "-shortest",
            str(path),
        ],
        check=True,
        capture_output=True,
    )
    return path


def make_black_tail_video(
    path: Path, seconds: float = 6.0, tail: float = 2.0, size: str = "216x384", fps: int = 30
) -> Path:
    """A moving clip followed by ``tail`` seconds of dead black, plus an audio bed."""
    lead = seconds - tail
    subprocess.run(
        [
            ffmpeg(), "-y", "-v", "error",
            "-f", "lavfi", "-i", f"testsrc2=s={size}:r={fps}:d={lead}",
            "-f", "lavfi", "-i", f"color=c=black:s={size}:r={fps}:d={tail}",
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


def make_tailed_video(
    path: Path,
    tail: float,
    *,
    audio_seconds: float | None = None,
    tail_color: str = "black",
    seconds: float = 6.0,
    size: str = "216x384",
    fps: int = 30,
) -> Path:
    """A moving clip followed by ``tail`` s of ``tail_color``.

    ``audio_seconds`` longer than ``seconds`` deliberately makes the container
    duration longer than the video-stream duration: blackdetect reports times on
    the video stream, so a tail gate must use the stream duration, not the
    container's.
    """
    lead = seconds - tail
    audio = audio_seconds if audio_seconds is not None else seconds
    command = [
        ffmpeg(), "-y", "-v", "error",
        "-f", "lavfi", "-i", f"testsrc2=s={size}:r={fps}:d={lead}",
        "-f", "lavfi", "-i", f"color=c={tail_color}:s={size}:r={fps}:d={tail}",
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


def shot(start: float, end: float, motion: str = "push_in") -> dict:
    return {
        "asset_path": "asset.mp4",
        "start": start,
        "end": end,
        "motion": motion,
        "transition": "cut",
        "transition_duration": 0.2,
        "grade": "default",
        "source_in": 0.0,
        "beat_role": "setup",
        "caption_text": "",
    }


@pytest.mark.ffmpeg
@pytest.mark.slow
class QaHarness(unittest.TestCase):
    """Shared synthetic media for the gate tests."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = Path(tempfile.mkdtemp(prefix="prod_qa_"))
        cls.video = make_video(cls.tmp / "good.mp4", 20.0)
        cls.audio = make_tone(cls.tmp / "voice.wav", 20.0)
        cls.short_video = make_video(cls.tmp / "short.mp4", 5.0)
        cls.small_video = make_video(cls.tmp / "small.mp4", 20.0, size="720x1280")
        cls.black_tail_video = make_black_tail_video(cls.tmp / "blacktail.mp4")

    @classmethod
    def tearDownClass(cls) -> None:
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def base_context(self, **overrides) -> QaContext:
        captions = [
            ("The elevator skipped", 0.2, 1.6),
            ("a floor nobody", 1.6, 2.9),
            ("could explain", 2.9, 4.2),
        ]
        alignment = {
            "words": [
                {"text": w, "start": s, "end": e, "confidence": 1.0}
                for w, s, e in [
                    ("the", 0.2, 0.4), ("elevator", 0.4, 1.0), ("skipped", 1.0, 1.6),
                    ("a", 1.6, 1.8), ("floor", 1.8, 2.4), ("nobody", 2.4, 2.9),
                    ("could", 2.9, 3.3), ("explain", 3.3, 4.2),
                ]
            ],
            "script_ratio": 1.0,
            "method": "faster-whisper",
            "audio_duration": 20.0,
        }
        shots = [shot(i * 2.0, (i + 1) * 2.0) for i in range(10)]
        payload = {
            "video_path": str(self.video),
            "audio_path": str(self.audio),
            "captions": captions,
            "alignment": alignment,
            "loudness": {"integrated_lufs": -14.0, "true_peak_db": -1.4, "loudness_range": 5.0},
            "drift": {"score": 0.96, "min_similarity": 0.96, "mean_similarity": 0.97, "max_distance": 0.96, "threshold": 0.8, "method": "speaker-embedding", "passed": True},
            "script": "The elevator skipped a floor nobody could explain.",
            "on_screen_hook": "THE ELEVATOR SKIPPED",
            "hook_audio_end": 1.2,
            "target_duration": 20.0,
            # Hard blockers need measured inputs: rendered caption extents and licences.
            "caption_style": {"rendered_left_x": 180, "rendered_right_x": 880, "rendered_bottom_y": 1100, "safe_max_y": 1250, "safe_right_x": 900},
            "asset_licenses": ["Pexels License"],
            "shot_plan": {"shots": shots, "duration": 20.0, "width": 1080, "height": 1920, "fps": 30},
        }
        payload.update(overrides)
        return QaContext(**payload)

    def gate(self, report: QaReport, name: str) -> GateResult:
        for gate in report.gates:
            if gate.name == name:
                return gate
        self.fail(f"gate {name!r} missing from the report")


class TestGateInventory(QaHarness):
    def test_every_expected_gate_is_evaluated(self):
        report = run_production_qa(self.base_context())
        names = [gate.name for gate in report.gates]
        self.assertEqual(len(names), len(GATE_NAMES))
        for expected in (
            "audio.loudness",
            "audio.true_peak",
            "audio.voice_drift",
            "audio.alignment",
            "sync.duration_delta",
            "sync.caption_coverage",
            "sync.caption_overlap",
            "sync.caption_duration",
            "sync.hook_timing",
            "video.resolution",
            "video.fps",
            "video.duration",
            "video.black_frames",
            "video.frozen_frames",
            "video.static_shot",
            "video.shot_coverage",
            "captions.hook_present",
            "policy.banned_phrases",
        ):
            self.assertIn(expected, names)

    def test_a_healthy_run_passes(self):
        report = run_production_qa(self.base_context())
        failures = [g.name for g in report.failures()]
        self.assertEqual(failures, [], f"unexpected failures: {failures}")

    def test_report_serialises(self):
        report = run_production_qa(self.base_context())
        payload = json.loads(report.to_json())
        self.assertIn("gates", payload)
        self.assertEqual(len(payload["gates"]), len(report.gates))
        self.assertIn("passed", payload)


class TestVideoGates(QaHarness):
    def test_short_video_fails_duration(self):
        context = self.base_context(video_path=str(self.short_video))
        report = run_production_qa(context)
        gate = self.gate(report, "video.duration")
        self.assertFalse(gate.passed)
        self.assertFalse(report.passed)

    def test_wrong_resolution_fails(self):
        context = self.base_context(video_path=str(self.small_video))
        report = run_production_qa(context)
        self.assertFalse(self.gate(report, "video.resolution").passed)

    def test_audio_video_length_mismatch_fails(self):
        short_audio = make_tone(self.tmp / "short.wav", 12.0)
        context = self.base_context(audio_path=str(short_audio))
        report = run_production_qa(context)
        self.assertFalse(self.gate(report, "sync.duration_delta").passed)

    def test_long_static_shot_fails(self):
        shots = [shot(0.0, 6.0, motion="static")] + [shot(6.0 + i * 2.0, 8.0 + i * 2.0) for i in range(6)]
        context = self.base_context(
            shot_plan={"shots": shots, "duration": 20.0, "width": 1080, "height": 1920, "fps": 30}
        )
        report = run_production_qa(context)
        self.assertFalse(self.gate(report, "video.static_shot").passed)

    def test_shot_gap_fails_coverage(self):
        shots = [shot(0.0, 2.0)] + [shot(5.0 + i * 2.0, 7.0 + i * 2.0) for i in range(7)]
        context = self.base_context(
            shot_plan={"shots": shots, "duration": 20.0, "width": 1080, "height": 1920, "fps": 30}
        )
        report = run_production_qa(context)
        self.assertFalse(self.gate(report, "video.shot_coverage").passed)


class TestFinalBlackGate(QaHarness):
    def test_black_tail_fails_the_final_sample_gate(self):
        context = self.base_context(
            video_path=str(self.black_tail_video),
            audio_path="",
            target_duration=6.0,
        )
        report = run_production_qa(context)
        gate = self.gate(report, "video.final_black")
        self.assertFalse(gate.passed)
        self.assertIn("dead black", gate.measured)
        self.assertFalse(report.passed)

    def test_clean_video_passes_the_final_sample_gate(self):
        report = run_production_qa(self.base_context())
        self.assertTrue(self.gate(report, "video.final_black").passed)

    def test_black_tail_is_found_when_audio_outlasts_the_video_stream(self):
        # Container = 7s, video stream = 6s. A gate that compares black_end to
        # the container duration misses a tail that ends at the last video frame.
        mismatch = make_tailed_video(
            self.tmp / "mismatch.mp4", 2.0, audio_seconds=7.0
        )
        context = self.base_context(
            video_path=str(mismatch), audio_path="", target_duration=6.0
        )
        report = run_production_qa(context)
        gate = self.gate(report, "video.final_black")
        self.assertFalse(gate.passed)
        self.assertIn("dead black", gate.measured)

    def test_short_black_tail_fails_the_final_sample_gate(self):
        # 0.3s is below the general black_frames d=0.4 floor but is still a dead
        # final sample, so the tail gate has its own shorter search window.
        short_tail = make_tailed_video(self.tmp / "shorttail.mp4", 0.3)
        context = self.base_context(
            video_path=str(short_tail), audio_path="", target_duration=6.0
        )
        report = run_production_qa(context)
        self.assertFalse(self.gate(report, "video.final_black").passed)

    def test_dark_nonblack_ending_is_not_a_dead_final_sample(self):
        dark = make_tailed_video(
            self.tmp / "darkend.mp4", 2.0, tail_color="0x14141c"
        )
        context = self.base_context(
            video_path=str(dark), audio_path="", target_duration=6.0
        )
        report = run_production_qa(context)
        self.assertTrue(self.gate(report, "video.final_black").passed)
        self.assertTrue(self.gate(report, "video.black_frames").passed)


class TestAudioGates(QaHarness):
    def test_loudness_out_of_range_fails(self):
        context = self.base_context(
            loudness={"integrated_lufs": -8.0, "true_peak_db": -1.0, "loudness_range": 5.0}
        )
        report = run_production_qa(context)
        self.assertFalse(self.gate(report, "audio.loudness").passed)

    def test_true_peak_over_fails(self):
        context = self.base_context(
            loudness={"integrated_lufs": -14.0, "true_peak_db": -0.1, "loudness_range": 5.0}
        )
        report = run_production_qa(context)
        self.assertFalse(self.gate(report, "audio.true_peak").passed)

    def test_voice_drift_over_threshold_fails(self):
        context = self.base_context(
            drift={
                "score": 0.42,
                "min_similarity": 0.42,
                "mean_similarity": 0.55,
                "max_distance": 0.42,
                "threshold": 0.8,
                "method": "speaker-embedding",
                "passed": False,
            }
        )
        report = run_production_qa(context)
        self.assertFalse(self.gate(report, "audio.voice_drift").passed)

    def test_locked_voice_passes_the_drift_gate(self):
        context = self.base_context(
            drift={
                "score": 0.95,
                "min_similarity": 0.95,
                "mean_similarity": 0.97,
                "max_distance": 0.95,
                "threshold": 0.8,
                "method": "speaker-embedding",
                "passed": True,
            }
        )
        report = run_production_qa(context)
        self.assertTrue(self.gate(report, "audio.voice_drift").passed)

    def test_weak_alignment_fails(self):
        alignment = dict(self.base_context().alignment)
        alignment["script_ratio"] = 0.5
        context = self.base_context(alignment=alignment)
        report = run_production_qa(context)
        self.assertFalse(self.gate(report, "audio.alignment").passed)


class TestCaptionGates(QaHarness):
    def test_uncovered_words_fail_coverage(self):
        alignment = {
            "words": [
                {"text": "orphan", "start": 9.0, "end": 9.5, "confidence": 1.0},
            ],
            "script_ratio": 1.0,
            "method": "faster-whisper",
            "audio_duration": 20.0,
        }
        context = self.base_context(alignment=alignment)
        report = run_production_qa(context)
        self.assertFalse(self.gate(report, "sync.caption_coverage").passed)

    def test_overlapping_captions_fail(self):
        context = self.base_context(
            captions=[("one", 0.2, 1.6), ("two", 1.2, 2.9), ("three", 2.9, 4.2)]
        )
        report = run_production_qa(context)
        self.assertFalse(self.gate(report, "sync.caption_overlap").passed)

    def test_stale_caption_fails(self):
        context = self.base_context(
            captions=[("one", 0.2, 8.0), ("two", 8.0, 9.0), ("three", 9.0, 10.0)]
        )
        report = run_production_qa(context)
        self.assertFalse(self.gate(report, "sync.caption_duration").passed)

    def test_late_hook_fails(self):
        context = self.base_context(hook_audio_end=2.5, target_duration=6.0)
        report = run_production_qa(context)
        self.assertFalse(self.gate(report, "sync.hook_timing").passed)

    def test_hook_inside_the_three_second_cliff_passes(self):
        context = self.base_context(hook_audio_end=2.52, target_duration=20.0)
        report = run_production_qa(context)
        self.assertTrue(self.gate(report, "sync.hook_timing").passed)

    def test_hook_that_eats_the_video_fails(self):
        # 2.0s is inside the cliff but 20% of a 10s video.
        context = self.base_context(hook_audio_end=2.0, target_duration=10.0)
        report = run_production_qa(context)
        self.assertFalse(self.gate(report, "sync.hook_timing").passed)

    def test_missing_hook_text_fails(self):
        context = self.base_context(on_screen_hook="")
        report = run_production_qa(context)
        self.assertFalse(self.gate(report, "captions.hook_present").passed)

    def test_banned_phrase_fails(self):
        context = self.base_context(script="The elevator skipped a floor. Subscribe for more.")
        report = run_production_qa(context)
        self.assertFalse(self.gate(report, "policy.banned_phrases").passed)


class TestGracefulDegradation(QaHarness):
    def test_missing_alignment_is_a_warning_not_a_failure(self):
        context = self.base_context(alignment=None)
        report = run_production_qa(context)
        gate = self.gate(report, "audio.alignment")
        self.assertEqual(gate.severity, "warning")
        # An unmeasured input is advisory, never a claimed pass.
        self.assertFalse(gate.passed)
        self.assertEqual(gate.status, "not_measured")
        self.assertNotIn("audio.alignment", [g.name for g in report.failures()])
        self.assertTrue(report.passed)

    def test_missing_measurements_do_not_raise(self):
        context = self.base_context(loudness=None, drift=None, alignment=None)
        report = run_production_qa(context)
        self.assertEqual(len(report.gates), len(GATE_NAMES))

    def test_every_gate_records_a_measurement(self):
        report = run_production_qa(self.base_context())
        for gate in report.gates:
            self.assertTrue(gate.measured, f"{gate.name} has no measured value")
            self.assertTrue(gate.expected, f"{gate.name} has no expectation")


class TestOutcomeRepresentation(QaHarness):
    """A gate outcome is a pass, a measured fail, or not measured — never a
    fabricated pass. Advisory gates stay advisory so legacy reports are not
    silently blocked by the scheduler's ``production_qa.passed`` requirement.
    """

    FLAGGED_GATES = (
        "audio.voice_drift",
        "audio.alignment",
        "sync.hook_timing",
        "captions.safe_area",
    )

    def _absent_inputs_context(self) -> QaContext:
        return self.base_context(
            drift=None,
            alignment=None,
            hook_audio_end=0.0,
            caption_style=None,
        )

    @mock.patch.dict(os.environ, {"QA_ALLOW_SOFT_GATES": "1"})  # these pin the legacy advisory semantics
    def test_absent_inputs_are_not_claimed_as_passes(self):
        report = run_production_qa(self._absent_inputs_context())
        reported = {gate.name: gate for gate in report.gates}
        for name in self.FLAGGED_GATES:
            gate = reported[name]
            self.assertEqual(gate.measured, NOT_MEASURED, name)
            self.assertFalse(gate.passed, name)
            self.assertEqual(gate.status, "not_measured", name)
            self.assertEqual(gate.severity, "warning", name)

        not_measured = {gate.name for gate in report.not_measured()}
        for name in self.FLAGGED_GATES:
            self.assertIn(name, not_measured)
        failures = {gate.name for gate in report.failures()}
        for name in self.FLAGGED_GATES:
            self.assertNotIn(name, failures)

        # Legacy reports stay schedulable: unmeasured advisory gates do not
        # turn the report-level pass into a failure.
        self.assertTrue(report.passed)
        self.assertEqual(failures, set())

    def test_measured_failure_is_distinct_from_not_measured(self):
        # Error-severity gates: a real low measurement fails the build and is
        # reported as a measured fail, not as an unavailable input.
        report = run_production_qa(
            self.base_context(
                drift={
                    "score": 0.42,
                    "min_similarity": 0.42,
                    "threshold": 0.8,
                    "method": "speaker-embedding",
                },
                alignment={"script_ratio": 0.5, "words": []},
                hook_audio_end=2.5,
                target_duration=6.0,
            )
        )
        for name in ("audio.voice_drift", "audio.alignment", "sync.hook_timing"):
            gate = self.gate(report, name)
            self.assertEqual(gate.status, "fail", name)
            self.assertFalse(gate.passed, name)
            self.assertNotEqual(gate.measured, NOT_MEASURED, name)
            self.assertIn(name, [g.name for g in report.failures()])
        self.assertFalse(report.passed)

    def test_measured_safe_area_failure_is_a_blocking_error(self):
        # captions.safe_area is a hard blocker: a measured breach blocks publish (no longer advisory).
        style = {
            "block_centre_y": 1300.0,
            "block_height": 400.0,
            "max_height": 1200.0,
            "left_x": 40.0,
            "right_x": 800.0,
        }
        report = run_production_qa(self.base_context(caption_style=style))
        gate = self.gate(report, "captions.safe_area")
        self.assertEqual(gate.status, "fail")
        self.assertNotEqual(gate.measured, NOT_MEASURED)
        self.assertEqual(gate.severity, "error")
        self.assertIn("captions.safe_area", [g.name for g in report.failures()])
        self.assertNotIn("captions.safe_area", [g.name for g in report.warnings()])
        self.assertFalse(report.passed)

    def test_measured_passes_are_distinct_states(self):
        style = {
            "block_centre_y": 1000.0,
            "block_height": 200.0,
            "max_height": 1200.0,
            "left_x": 40.0,
            "right_x": 800.0,
        }
        report = run_production_qa(self.base_context(caption_style=style))
        for name in self.FLAGGED_GATES:
            gate = self.gate(report, name)
            self.assertEqual(gate.status, "pass", name)
            self.assertTrue(gate.passed, name)
            self.assertNotEqual(gate.measured, NOT_MEASURED, name)

    @mock.patch.dict(os.environ, {"QA_ALLOW_SOFT_GATES": "1"})  # these pin the legacy advisory semantics
    def test_summary_and_accessors_keep_the_states_separate(self):
        absent = run_production_qa(self._absent_inputs_context())
        summary = absent.summary()
        self.assertEqual(summary["gates"], len(absent.gates))
        self.assertEqual(
            summary["passed"] + summary["failed"] + summary["not_measured"],
            summary["gates"],
        )
        self.assertGreaterEqual(summary["not_measured"], len(self.FLAGGED_GATES))
        # "failed" counts measured failures only. Soft mode: unmeasured inputs and measured warning-severity
        # failures (e.g. monotone pacing on the synthetic clip) are warnings; nothing is an error.
        self.assertEqual(summary["failed"], sum(g.status == "fail" for g in absent.gates))
        self.assertEqual(summary["warnings"], len(absent.warnings()))
        self.assertEqual(absent.failures(), ())
        self.assertEqual(
            {gate.name for gate in absent.warnings()},
            {gate.name for gate in absent.not_measured()} | {g.name for g in absent.gates if g.status == "fail"},
        )

        payload = absent.to_dict()
        self.assertEqual(payload["summary"], summary)
        self.assertEqual(payload["passed"], absent.passed)
        self.assertEqual(len(payload["gates"]), len(absent.gates))


class TestOldCallerCompatibility(QaHarness):
    """Existing consumers keep their fields, accessors and call signatures."""

    def test_gate_dict_keeps_legacy_fields_and_adds_status(self):
        report = run_production_qa(self.base_context())
        legacy_keys = {"name", "passed", "measured", "expected", "detail", "severity"}
        payload = report.to_dict()
        self.assertIn("passed", payload)
        self.assertIn("gates", payload)
        for gate in payload["gates"]:
            self.assertTrue(legacy_keys.issubset(gate), gate)
            self.assertIn("status", gate, gate)

        payload = json.loads(report.to_json())
        self.assertEqual(len(payload["gates"]), len(report.gates))

    def test_gate_result_positional_construction_still_works(self):
        gate = GateResult("demo", True, "1.0", ">= 0.9")
        self.assertEqual(gate.status, "pass")
        self.assertEqual(gate.severity, "error")
        self.assertEqual(
            GateResult("demo", False, NOT_MEASURED, ">= 0.9").status, "not_measured"
        )

    def test_probe_argument_still_works_with_measured_inputs(self):
        probe = probe_media(self.video)
        report = run_production_qa(self.base_context(), probe=probe)
        self.assertTrue(self.gate(report, "video.resolution").passed)
        self.assertTrue(self.gate(report, "audio.alignment").passed)
        self.assertTrue(self.gate(report, "audio.voice_drift").passed)
        self.assertTrue(self.gate(report, "sync.hook_timing").passed)
        self.assertTrue(report.passed)

    def test_production_gate_streams_the_digest(self):
        import hashlib
        import inspect
        from pipeline.qa.gates import GateContext
        from pipeline.qa.production_qa import production_gate

        source = inspect.getsource(production_gate)
        self.assertNotIn("read_bytes()", source)
        digest = hashlib.sha256()
        with Path(self.video).open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
        result = production_gate(GateContext("r", "sideplot", Path(self.video).parent, Path(self.video), {
            "production_context": self.base_context(),
        }))
        self.assertEqual(result.evidence["sha256"], digest.hexdigest())


if __name__ == "__main__":
    unittest.main()

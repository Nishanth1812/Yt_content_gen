"""Tests for the FFmpeg-native vertical short renderer.

All media is generated in-process (numpy/Pillow for stills, the stdlib ``wave``
module for audio) so the suite needs no network and no external fixtures.
"""

from __future__ import annotations

import pytest

import tempfile
import unittest
import wave
from pathlib import Path

import numpy as np
from PIL import Image

from pipeline.render import (
    MOTIONS,
    RenderError,
    RenderOptions,
    Shot,
    ShotPlan,
    extract_cover,
    ffmpeg_bin,
    grade_filter,
    motion_filter,
    probe_video,
    render_short,
)

FPS = 30
FAST = {"width": 540, "height": 960}


def write_png(path: Path, width: int = 1200, height: int = 1600, seed: int = 0) -> Path:
    """Write a high-detail still so crops/zooms have something to chew on."""
    y, x = np.mgrid[0:height, 0:width]
    grid = ((x // 60 + y // 60) % 2) * 90
    palette = np.random.default_rng(seed).integers(0, 255, size=(height, width, 3))
    ramp = np.stack(
        [
            (x / max(1, width) * 200.0) + 30.0,
            (y / max(1, height) * 200.0) + 30.0,
            120.0 + grid,
        ],
        axis=2,
    )
    frame = np.clip(0.6 * ramp + 0.4 * palette, 0, 255).astype(np.uint8)
    Image.fromarray(frame).save(path)
    return path


def write_wav(path: Path, duration: float, sample_rate: int = 48000) -> Path:
    """Write an exact-length stereo sine so -shortest has nothing to trim."""
    frames = int(round(duration * sample_rate))
    timeline = np.arange(frames, dtype=np.float64) / sample_rate
    tone = (np.sin(2.0 * np.pi * 440.0 * timeline) * 9000.0).astype(np.int16)
    stereo = np.stack([tone, tone], axis=1)
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(2)
        handle.setsampwidth(2)
        handle.setframerate(sample_rate)
        handle.writeframes(stereo.tobytes())
    return path


MINIMAL_ASS = """[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
WrapStyle: 2

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,Arial,64,&H00FFFFFF,&H000000FF,&H00000000,&H80000000,0,0,0,0,100,100,0,0,1,3,0,2,60,60,120,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
Dialogue: 0,0:00:00.00,0:00:01.80,Default,,0,0,0,,HELLO SHORTS
Dialogue: 0,0:00:01.80,0:00:03.60,Default,,0,0,0,,SECOND LINE
"""


def build_plan(
    entries: list[dict],
    *,
    width: int = 1080,
    height: int = 1920,
    fps: int = FPS,
) -> ShotPlan:
    """Lay shots out back to back from t=0 and return the resulting plan."""
    shots: list[Shot] = []
    cursor = 0.0
    for entry in entries:
        duration = float(entry["duration"])
        payload = {key: value for key, value in entry.items() if key != "duration"}
        shots.append(
            Shot(start=cursor, end=cursor + duration, **payload)
        )
        cursor += duration
    return ShotPlan(
        shots=tuple(shots), duration=cursor, width=width, height=height, fps=fps
    )


class FfmpegRendererTestCase(unittest.TestCase):
    """Shared fixtures: three stills, two audio beds and a caption file."""

    @classmethod
    def setUpClass(cls) -> None:
        cls._tempdir = tempfile.TemporaryDirectory()
        cls.root = Path(cls._tempdir.name)
        cls.png_a = write_png(cls.root / "a.png", seed=1)
        cls.png_b = write_png(cls.root / "b.png", seed=2)
        cls.png_c = write_png(cls.root / "c.png", seed=3)
        cls.audio_6s = write_wav(cls.root / "six.wav", 6.0)
        cls.audio_4s = write_wav(cls.root / "four.wav", 4.0)
        cls.ass = cls.root / "captions.ass"
        cls.ass.write_text(MINIMAL_ASS, encoding="utf-8")
        cls.missing = cls.root / "does-not-exist.png"
        cls.options = RenderOptions(preset="ultrafast", crf=30)

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tempdir.cleanup()

    def render(self, plan, audio, name, *, ass_path=None, options=None):
        output = self.root / name
        result = render_short(
            plan,
            audio,
            output,
            ass_path=ass_path,
            options=options or self.options,
        )
        self.assertTrue(output.is_file(), f"{name} was not written")
        return result, output


class TestProbeAndRender(FfmpegRendererTestCase):
    @pytest.mark.ffmpeg
    def test_probe_video_reports_geometry_and_audio(self):
        plan = build_plan(
            [
                {"asset_path": str(self.png_a), "duration": 2.0},
                {"asset_path": str(self.png_b), "duration": 2.0},
                {"asset_path": str(self.png_c), "duration": 2.0},
            ]
        )
        result, output = self.render(plan, self.audio_6s, "probe.mp4")
        facts = probe_video(output)
        self.assertEqual(facts["width"], 1080)
        self.assertEqual(facts["height"], 1920)
        self.assertAlmostEqual(facts["fps"], 30.0, places=2)
        self.assertAlmostEqual(facts["duration_seconds"], 6.0, delta=0.15)
        self.assertTrue(facts["has_audio"])
        self.assertEqual(facts["video_codec"], "h264")
        self.assertGreater(facts["size_bytes"], 0)
        self.assertEqual(result.shot_count, 3)
        self.assertEqual(result.warnings, ())

    @pytest.mark.ffmpeg
    def test_three_shot_plan_matches_plan_duration_and_geometry(self):
        plan = build_plan(
            [
                {"asset_path": str(self.png_a), "duration": 2.0, "motion": "push_in"},
                {"asset_path": str(self.png_b), "duration": 2.0, "motion": "pan_left"},
                {"asset_path": str(self.png_c), "duration": 2.0, "motion": "pull_out"},
            ]
        )
        result, _ = self.render(plan, self.audio_6s, "three.mp4")
        self.assertAlmostEqual(result.duration_seconds, plan.duration, delta=0.15)
        self.assertEqual((result.width, result.height), (1080, 1920))
        self.assertAlmostEqual(result.fps, 30.0, places=2)
        self.assertTrue(result.has_audio)

    @pytest.mark.ffmpeg
    def test_crossfade_is_shorter_than_the_sum_of_shots(self):
        plans = [
            {"asset_path": str(self.png_a), "duration": 3.0},
            {
                "asset_path": str(self.png_b),
                "duration": 3.0,
                "transition": "crossfade",
                "transition_duration": 0.2,
            },
            {
                "asset_path": str(self.png_c),
                "duration": 3.0,
                "transition": "crossfade",
                "transition_duration": 0.2,
            },
        ]
        plan = build_plan(plans, **FAST)
        # No audio: this test is purely about the joined picture length.
        result, _ = self.render(plan, self.missing, "crossfade.mp4")
        self.assertFalse(result.has_audio)
        expected = sum(item["duration"] for item in plans) - 0.4
        self.assertLess(result.duration_seconds, plan.duration)
        self.assertAlmostEqual(result.duration_seconds, expected, delta=0.3)

    @pytest.mark.ffmpeg
    def test_missing_first_asset_is_skipped_with_a_warning(self):
        plan = build_plan(
            [
                {"asset_path": str(self.missing), "duration": 2.0},
                {"asset_path": str(self.png_b), "duration": 2.0},
            ],
            **FAST,
        )
        result, _ = self.render(plan, self.audio_4s, "missing.mp4")
        self.assertEqual(result.shot_count, 1)
        self.assertTrue(
            any("skipped shot 1" in warning for warning in result.warnings),
            result.warnings,
        )
        self.assertGreater(result.duration_seconds, 1.5)

    def test_plan_without_any_usable_asset_raises(self):
        plan = build_plan(
            [
                {"asset_path": str(self.root / "nope-1.png"), "duration": 2.0},
                {"asset_path": str(self.root / "nope-2.png"), "duration": 2.0},
            ],
            **FAST,
        )
        with self.assertRaises(RenderError) as caught:
            render_short(
                plan,
                self.audio_4s,
                self.root / "nothing.mp4",
                options=self.options,
            )
        self.assertIn("no shot could be rendered", str(caught.exception))

    @pytest.mark.ffmpeg
    def test_captions_are_burned_in_without_changing_duration(self):
        plan = build_plan(
            [
                {"asset_path": str(self.png_a), "duration": 2.0},
                {"asset_path": str(self.png_b), "duration": 2.0},
            ],
            **FAST,
        )
        result, output = self.render(
            plan, self.audio_4s, "captions.mp4", ass_path=self.ass
        )
        self.assertTrue(output.is_file())
        self.assertAlmostEqual(result.duration_seconds, plan.duration, delta=0.15)
        self.assertTrue(result.has_audio)

    @pytest.mark.ffmpeg
    def test_render_without_audio_is_silent(self):
        plan = build_plan(
            [{"asset_path": str(self.png_c), "duration": 2.0}], **FAST
        )
        result, output = self.render(plan, self.missing, "silent.mp4")
        self.assertFalse(result.has_audio)
        self.assertEqual(probe_video(output)["audio_codec"], "")
        self.assertAlmostEqual(result.duration_seconds, 2.0, delta=0.15)


class TestShotPlanValidation(unittest.TestCase):
    def _plan(self, spans, duration, **shot_kwargs) -> ShotPlan:
        shots = tuple(
            Shot(asset_path="a.png", start=start, end=end, **shot_kwargs)
            for start, end in spans
        )
        return ShotPlan(shots=shots, duration=duration)

    def test_valid_plan_reports_nothing(self):
        self.assertEqual(self._plan([(0.0, 2.0), (2.0, 4.0)], 4.0).validate(), [])

    def test_overlap_is_detected(self):
        problems = self._plan([(0.0, 2.0), (1.5, 4.0)], 4.0).validate()
        self.assertTrue(any("overlaps" in problem for problem in problems), problems)

    def test_non_positive_duration_is_detected(self):
        problems = self._plan([(0.0, 0.0), (0.0, 3.0)], 3.0).validate()
        self.assertTrue(
            any("ends at or before it starts" in problem for problem in problems),
            problems,
        )

    def test_unknown_motion_is_detected(self):
        problems = self._plan(
            [(0.0, 2.0), (2.0, 4.0)], 4.0, motion="wobble"
        ).validate()
        self.assertTrue(any("unknown motion" in problem for problem in problems), problems)

    def test_unknown_transition_is_detected(self):
        problems = self._plan(
            [(0.0, 2.0), (2.0, 4.0)], 4.0, transition="wipe"
        ).validate()
        self.assertTrue(
            any("unknown transition" in problem for problem in problems), problems
        )

    def test_coverage_gap_is_detected(self):
        problems = self._plan([(0.0, 2.0), (2.5, 4.0)], 4.0).validate()
        self.assertTrue(
            any("coverage gap" in problem for problem in problems), problems
        )

    def test_round_trips_through_dict(self):
        plan = self._plan([(0.0, 2.0), (2.0, 4.0)], 4.0)
        restored = ShotPlan.from_dict(plan.to_dict())
        self.assertEqual(restored, plan)


class TestCoverExtraction(FfmpegRendererTestCase):
    @pytest.mark.ffmpeg
    def test_extract_cover_writes_a_vertical_jpeg(self):
        plan = build_plan(
            [{"asset_path": str(self.png_a), "duration": 2.0}], **FAST
        )
        _, output = self.render(plan, self.missing, "cover-source.mp4")
        cover = extract_cover(output, self.root / "cover.jpg", timestamp=0.5)
        self.assertTrue(Path(cover).is_file())
        with Image.open(cover) as image:
            self.assertEqual(image.size, (1080, 1920))
            self.assertEqual(image.format, "JPEG")


class TestFilterStrings(FfmpegRendererTestCase):
    """The important ones: every filter string is handed to a real ffmpeg."""

    def _run_filter(self, vf: str, name: str, seconds: float = 0.5) -> None:
        import subprocess

        output = self.root / f"filter_{name}.mp4"
        command = [
            ffmpeg_bin(),
            "-y",
            "-v",
            "error",
            "-loop",
            "1",
            "-framerate",
            str(FPS),
            "-i",
            str(self.png_a),
            "-t",
            f"{seconds:.3f}",
            "-vf",
            vf,
            "-an",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-crf",
            "32",
            "-pix_fmt",
            "yuv420p",
            str(output),
        ]
        completed = subprocess.run(command, capture_output=True, text=True)
        self.assertEqual(
            completed.returncode,
            0,
            f"{name} filter failed: {completed.stderr.strip()[-400:]}",
        )
        self.assertGreater(output.stat().st_size, 0)

    def _base(self, width: int = 540, height: int = 960) -> str:
        return (
            f"scale={width}:{height}:force_original_aspect_ratio=increase,"
            f"crop={width}:{height},fps={FPS},setsar=1,format=yuv420p"
        )

    @pytest.mark.ffmpeg
    def test_every_motion_filter_runs(self):
        width, height = 540, 960
        frames = int(0.5 * FPS)
        for motion in MOTIONS:
            with self.subTest(motion=motion):
                chain = self._base(width, height)
                built = motion_filter(motion, frames, FPS, width, height)
                vf = f"{chain},{built}" if built else chain
                self._run_filter(vf, f"motion_{motion}")

    @pytest.mark.ffmpeg
    def test_every_grade_filter_runs(self):
        width, height = 540, 960
        for grade in ("default", "warm", "cool", "none"):
            with self.subTest(grade=grade):
                chain = self._base(width, height)
                built = grade_filter(grade)
                vf = f"{chain},{built}" if built else chain
                self._run_filter(vf, f"grade_{grade}")

    def test_motion_filter_is_explicit_about_unknown_names(self):
        with self.assertRaises(RenderError):
            motion_filter("spin", 30, FPS, 1080, 1920)
        with self.assertRaises(RenderError):
            grade_filter("sepia")


if __name__ == "__main__":
    unittest.main()

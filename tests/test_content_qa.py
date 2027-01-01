"""Tests for the finished-video content QA gate.

Synthetic videos are tiny (216x384) except where the 1080x1920 requirement itself
is under test, so the whole module stays fast.  Video-dependent tests skip when
ffmpeg/ffprobe are unavailable.
"""

from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

import numpy as np

from pipeline.content_qa import (
    _caption_fit_check,
    _character_colour_check,
    _character_hue,
    _find_tool,
    _hue_matches_fruit,
    _motion_check,
    _technical_check,
    archetype_fruit,
    check_final_video,
    main,
)

BACKGROUND = (36, 60, 110)  # saturated navy: exercises background-hue rejection
BANANA_YELLOW = (245, 214, 60)  # hue ~50
BLOB_RED = (230, 45, 60)  # hue ~355 - the "red blob" character from the bad runs
CAPTION_WHITE = (250, 250, 250)
LIGHT_BACKGROUND = (150, 160, 190)  # light scene, below the near-white caption mask
NEAR_WHITE_BACKGROUND = (230, 230, 230)  # uniform bright scene: must NOT read as clipped text

#: A tiny 5x7 bitmap font. Real glyphs have strokes and gaps, unlike the old
#: full-width white bar fixture; this makes "GO!" a realistic short caption.
FONT_5X7: dict[str, tuple[str, ...]] = {
    "G": ("01110", "10001", "10000", "10111", "10001", "10001", "01110"),
    "O": ("00100", "01110", "10001", "10001", "10001", "10001", "01110"),
    "!": ("00100", "00100", "00100", "00100", "00100", "00000", "00100"),
}

SMALL_SIZE = (216, 384)
NEAR_RADIUS_FRACTION = 0.12
FAR_RADIUS_FRACTION = 0.20
SWEEP_FRACTION = 0.25


def _ffmpeg_available() -> bool:
    return _find_tool("ffmpeg") is not None and _find_tool("ffprobe") is not None


def _frame(
    size: tuple[int, int],
    *,
    character: tuple[int, int, int],
    radius: int | None = None,
    offset: int = 0,
    caption_rows: tuple[int, int] | None = None,
) -> np.ndarray:
    """One synthetic frame: navy background, a fruit-coloured disc, optional caption bar."""
    width, height = size
    if radius is None:
        radius = int(NEAR_RADIUS_FRACTION * width)
    frame = np.zeros((height, width, 3), dtype=np.uint8)
    frame[:, :] = BACKGROUND

    centre_x = width // 2 + offset
    centre_y = height // 2
    yy, xx = np.mgrid[0:height, 0:width]
    disc = (yy - centre_y) ** 2 + (xx - centre_x) ** 2 <= radius**2
    frame[disc] = character

    if caption_rows is not None:
        start, end = caption_rows
        frame[start:end, :] = CAPTION_WHITE
    return frame


def _draw_glyph(
    frame: np.ndarray,
    text: str,
    *,
    scale: int = 5,
    x: int = 12,
    top: int = 0,
    colour: tuple[int, int, int] = CAPTION_WHITE,
) -> None:
    """Draw ``text`` in bitmap glyphs into ``frame`` in place."""
    for character in text:
        pattern = FONT_5X7[character]
        for gy, row in enumerate(pattern):
            for gx, bit in enumerate(row):
                if bit == "1":
                    y0 = top + gy * scale
                    frame[y0:y0 + scale, x + gx * scale:x + (gx + 1) * scale] = colour
        x += 6 * scale


def _glyph_frame(
    size: tuple[int, int],
    text: str,
    *,
    background: tuple[int, int, int] = LIGHT_BACKGROUND,
    scale: int = 5,
    top: int = 0,
) -> np.ndarray:
    """Draw ``text`` in near-white bitmap glyphs on a light background."""
    width, height = size
    frame = np.zeros((height, width, 3), dtype=np.uint8)
    frame[:, :] = background
    _draw_glyph(frame, text, scale=scale, top=top)
    return frame


def _split_frame(
    size: tuple[int, int],
    *,
    bright_fraction: float = 0.55,
    bright: tuple[int, int, int] = NEAR_WHITE_BACKGROUND,
    dark: tuple[int, int, int] = BACKGROUND,
) -> np.ndarray:
    """Bright near-white top over a dark navy bottom, as in the QA finding."""
    width, height = size
    frame = np.zeros((height, width, 3), dtype=np.uint8)
    split = int(bright_fraction * height)
    frame[:split, :] = bright
    frame[split:, :] = dark
    return frame


def _frame_sequence(
    size: tuple[int, int],
    count: int,
    *,
    character: tuple[int, int, int],
    animated: bool = True,
    clipped_caption: bool = False,
    centred_caption: bool = False,
) -> list[np.ndarray]:
    """Frames whose character sweeps sideways and grows, so any two differ visibly."""
    width, height = size
    amplitude = int(SWEEP_FRACTION * width / 2)
    span = max(count - 1, 1)
    if clipped_caption:
        caption_rows: tuple[int, int] | None = (0, max(2, height // 40))
    elif centred_caption:
        caption_rows = (int(0.60 * height), int(0.60 * height) + max(2, height // 20))
    else:
        caption_rows = None

    frames: list[np.ndarray] = []
    for index in range(count):
        if animated:
            fraction = index / span
            offset = int(amplitude * (2.0 * fraction - 1.0))
            radius = int(width * (NEAR_RADIUS_FRACTION + (FAR_RADIUS_FRACTION - NEAR_RADIUS_FRACTION) * fraction))
        else:
            offset = 0
            radius = int(width * NEAR_RADIUS_FRACTION)
        frames.append(
            _frame(size, character=character, radius=radius, offset=offset, caption_rows=caption_rows)
        )
    return frames


def _write_video(
    path: Path,
    frames: list[np.ndarray],
    *,
    fps: float,
    with_audio: bool = True,
) -> Path:
    """Encode frames to h264 (all keyframes, so frame sampling is exact)."""
    ffmpeg = _find_tool("ffmpeg")
    assert ffmpeg is not None
    height, width = frames[0].shape[:2]
    command = [
        ffmpeg,
        "-y",
        "-v",
        "error",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "rgb24",
        "-s",
        f"{width}x{height}",
        "-framerate",
        str(fps),
        "-i",
        "-",
    ]
    if with_audio:
        command += ["-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo", "-shortest"]
    command += [
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-g",
        "1",
        "-pix_fmt",
        "yuv420p",
        str(path),
    ]
    payload = b"".join(frame.tobytes() for frame in frames)
    result = subprocess.run(command, input=payload, capture_output=True, check=False)
    if result.returncode != 0:
        raise AssertionError(result.stderr.decode("utf-8", errors="replace"))
    return path


def _write_run(
    run_dir: Path,
    *,
    title: str,
    narration: str,
    narration_key: str = "narration",
    archetype_name: str | None = "Banana HR",
    video: Path | None = None,
    scripts_root: Path | None = None,
) -> None:
    """Create a run directory shaped like ``Content/Final Videos/<run_id>``."""
    run_dir.mkdir(parents=True, exist_ok=True)
    metadata = [
        "PLOTFLICKS VIDEO METADATA",
        "",
        "TITLE:",
        title,
        "",
        f"Archetype: {archetype_name or 'unknown'}",
    ]
    (run_dir / "metadata.txt").write_text("\n".join(metadata), encoding="utf-8")
    (run_dir / "qa_report.json").write_text(json.dumps({"passed": True}), encoding="utf-8")
    (run_dir / "manifest.json").write_text(
        json.dumps({"inputs": {"archetype_name": archetype_name}}), encoding="utf-8"
    )

    if scripts_root is not None:
        script_dir = scripts_root / run_dir.name
        script_dir.mkdir(parents=True, exist_ok=True)
        selected: dict = {
            "blueprint": {"stages": {"declare": narration, "reveal": narration}},
        }
        selected[narration_key] = narration
        (script_dir / "selected_script.json").write_text(
            json.dumps({"selected": selected}), encoding="utf-8"
        )

    if video is not None:
        (run_dir / video.name).write_bytes(video.read_bytes())


def _checks_by_name(report: dict) -> dict[str, dict]:
    return {check["name"]: check for check in report["checks"]}


# ---------------------------------------------------------------------------
# Pure-python logic
# ---------------------------------------------------------------------------


class TestArchetypeFruit(unittest.TestCase):
    def test_derives_each_fruit_from_the_real_archetype_names(self):
        expected = {
            "Banana HR": "banana",
            "Orange DMV": "orange",
            "Apple Gym": "apple",
            "Grapes Union": "grapes",
            "Lemon Weather": "lemon",
            "Pineapple Bouncer": "pineapple",
        }
        for archetype, fruit in expected.items():
            with self.subTest(archetype=archetype):
                self.assertEqual(archetype_fruit(archetype), fruit)

    def test_pineapple_is_not_read_as_apple(self):
        self.assertEqual(archetype_fruit("Pineapple Bouncer"), "pineapple")

    def test_unknown_archetype_has_no_fruit(self):
        self.assertIsNone(archetype_fruit("Mystery Lane"))
        self.assertIsNone(archetype_fruit(""))


class TestHueWindows(unittest.TestCase):
    def test_yellow_is_banana_but_not_grapes(self):
        self.assertTrue(_hue_matches_fruit(50.0, "banana"))
        self.assertFalse(_hue_matches_fruit(50.0, "grapes"))

    def test_red_wraps_through_zero_for_apple_only(self):
        self.assertTrue(_hue_matches_fruit(355.0, "apple"))
        self.assertTrue(_hue_matches_fruit(5.0, "apple"))
        self.assertFalse(_hue_matches_fruit(355.0, "banana"))
        self.assertFalse(_hue_matches_fruit(355.0, "orange"))

    def test_purple_is_grapes_only(self):
        self.assertTrue(_hue_matches_fruit(280.0, "grapes"))
        self.assertFalse(_hue_matches_fruit(280.0, "lemon"))
        self.assertFalse(_hue_matches_fruit(280.0, "pineapple"))

    def test_orange_hue_is_not_yellow(self):
        self.assertTrue(_hue_matches_fruit(32.0, "orange"))
        self.assertFalse(_hue_matches_fruit(32.0, "lemon"))


class TestCharacterHue(unittest.TestCase):
    def test_reads_yellow_character_on_navy_background(self):
        hue = _character_hue(_frame(SMALL_SIZE, character=BANANA_YELLOW))
        self.assertIsNotNone(hue)
        self.assertTrue(_hue_matches_fruit(hue, "banana"))

    def test_reads_red_blob_as_red_not_banana(self):
        hue = _character_hue(_frame(SMALL_SIZE, character=BLOB_RED))
        self.assertIsNotNone(hue)
        self.assertFalse(_hue_matches_fruit(hue, "banana"))
        self.assertTrue(_hue_matches_fruit(hue, "apple"))

    def test_background_only_frame_yields_no_character_hue(self):
        flat = np.zeros((SMALL_SIZE[1], SMALL_SIZE[0], 3), dtype=np.uint8)
        flat[:, :] = BACKGROUND
        # A saturated flat background is not a character; hue must not be read as fruit yellow.
        hue = _character_hue(flat)
        self.assertFalse(hue is not None and _hue_matches_fruit(hue, "banana"))

    def test_bright_background_does_not_hide_the_character_colour(self):
        # A banana character on a bright background must still be read as yellow:
        # the light/bright background must not swallow the character.
        height, width = SMALL_SIZE[1], SMALL_SIZE[0]
        frame = np.zeros((height, width, 3), dtype=np.uint8)
        frame[:, :] = (230, 230, 230)  # bright background
        radius = int(NEAR_RADIUS_FRACTION * width)
        yy, xx = np.mgrid[0:height, 0:width]
        disc = (yy - height // 2) ** 2 + (xx - width // 2) ** 2 <= radius ** 2
        frame[disc] = BANANA_YELLOW
        check = _character_colour_check([(0.0, frame)], "banana", None)
        self.assertTrue(check["passed"], check["detail"])

    def test_bright_orange_background_alone_is_not_read_as_a_fruit_character(self):
        # A flat bright orange background with no distinct character must not
        # fool the check into passing for Orange DMV (old code fell back to the
        # raw mask and read the background colour as the character).
        height, width = SMALL_SIZE[1], SMALL_SIZE[0]
        frame = np.zeros((height, width, 3), dtype=np.uint8)
        frame[:, :] = (250, 120, 40)  # bright saturated orange, hue ~23
        check = _character_colour_check([(0.0, frame)], "orange", None)
        self.assertFalse(check["passed"])
        self.assertIn("could not isolate", check["detail"])


class TestCaptionHeuristic(unittest.TestCase):
    def test_clipped_caption_is_detected(self):
        frames = [(0.0, _frame(SMALL_SIZE, character=BANANA_YELLOW, caption_rows=(0, 8)))]
        check = _caption_fit_check(frames, None)
        self.assertFalse(check["passed"])
        self.assertIn("edge", check["detail"])

    def test_centred_caption_is_accepted(self):
        height = SMALL_SIZE[1]
        rows = (int(0.60 * height), int(0.60 * height) + 8)
        frames = [(0.0, _frame(SMALL_SIZE, character=BANANA_YELLOW, caption_rows=rows))]
        check = _caption_fit_check(frames, None)
        self.assertTrue(check["passed"])

    def test_character_running_off_the_side_edge_is_detected(self):
        # A banana disc pushed so far left that it runs off the frame edge must
        # be flagged even though no caption touches the edge.
        frame = _frame(SMALL_SIZE, character=BANANA_YELLOW, radius=60, offset=-108)
        check = _caption_fit_check([(0.0, frame)], None)
        self.assertFalse(check["passed"])
        self.assertIn("edge", check["detail"])

    def test_bright_coloured_background_is_not_treated_as_a_caption(self):
        frame = np.zeros((SMALL_SIZE[1], SMALL_SIZE[0], 3), dtype=np.uint8)
        frame[:, :] = (250, 150, 20)  # bright saturated orange, not near-white text
        check = _caption_fit_check([(0.0, frame)], None)
        self.assertTrue(check["passed"])

    def test_small_bright_mark_at_the_edge_is_not_clipped_text(self):
        # A tiny bright corner accent covers a few percent of the edge band but
        # is not a caption line. The old heuristic failed on this evidence alone.
        frame = np.zeros((SMALL_SIZE[1], SMALL_SIZE[0], 3), dtype=np.uint8)
        frame[:, :] = BACKGROUND
        frame[0:4, 0:10] = CAPTION_WHITE
        check = _caption_fit_check([(0.0, frame)], None)
        self.assertTrue(check["passed"], check["detail"])

    def test_scattered_bright_pixels_at_the_edge_are_not_clipped_text(self):
        rng = np.random.default_rng(7)
        frame = np.zeros((SMALL_SIZE[1], SMALL_SIZE[0], 3), dtype=np.uint8)
        frame[:, :] = BACKGROUND
        band = frame[:4]
        band[rng.integers(0, 4, 120), rng.integers(0, SMALL_SIZE[0], 120)] = CAPTION_WHITE
        check = _caption_fit_check([(0.0, frame)], None)
        self.assertTrue(check["passed"], check["detail"])

    def test_single_bright_edge_row_is_not_a_caption_line(self):
        frame = np.zeros((SMALL_SIZE[1], SMALL_SIZE[0], 3), dtype=np.uint8)
        frame[:, :] = BACKGROUND
        frame[0:1, :] = CAPTION_WHITE
        check = _caption_fit_check([(0.0, frame)], None)
        self.assertTrue(check["passed"], check["detail"])

    def test_clipped_short_glyph_caption_is_detected(self):
        # "GO!" is only a few percent of the frame width, so the old 15%-of-width
        # row rule could not see it. The glyph strokes form short contiguous runs.
        frame = _glyph_frame(SMALL_SIZE, "GO!")
        check = _caption_fit_check([(0.0, frame)], None)
        self.assertFalse(check["passed"])
        self.assertIn("edge", check["detail"])

    def test_uniform_bright_scene_is_not_a_clipped_caption(self):
        # A near-white, low-saturation background fills the whole frame: every
        # edge row is "bright", but that is a bright scene, not clipped text.
        frame = np.zeros((SMALL_SIZE[1], SMALL_SIZE[0], 3), dtype=np.uint8)
        frame[:, :] = NEAR_WHITE_BACKGROUND
        check = _caption_fit_check([(0.0, frame)], None)
        self.assertTrue(check["passed"], check["detail"])

    def test_centred_short_glyph_caption_is_accepted(self):
        frame = _glyph_frame(
            SMALL_SIZE, "GO!", top=int(0.60 * SMALL_SIZE[1])
        )
        check = _caption_fit_check([(0.0, frame)], None)
        self.assertTrue(check["passed"], check["detail"])

    def test_no_frames_reports_the_sampling_error(self):
        check = _caption_fit_check([], "no frames could be decoded")
        self.assertFalse(check["passed"])
        self.assertIn("no frames", check["detail"])


class TestCaptionPerEdgeSceneGuard(unittest.TestCase):
    """A bright upper half must not silence a real clip on the dark lower edge.

    These reproduce the independent QA finding: at 1080x1920 the top 55% was
    near-white, the bottom navy, and a white "GO!" glyph clipped at the bottom
    produced an erroneous PASS because the old guard judged scene brightness
    across the whole frame.
    """

    def test_clipped_glyph_on_dark_bottom_with_bright_top_is_detected(self):
        # The exact finding, at native resolution. scale 30 keeps a 3-cell
        # glyph stroke (90px) above min_run (0.06 * 1080 = 64px).
        frame = _split_frame((1080, 1920))
        _draw_glyph(frame, "GO!", scale=30, top=1920 - 7 * 30)
        check = _caption_fit_check([(0.0, frame)], None)
        self.assertFalse(check["passed"], check["detail"])
        self.assertIn("bottom", check["detail"])
        # The report must state the pixel-heuristic limit, not claim proof.
        self.assertIn("verify manually", check["detail"])

    def test_same_opposite_edge_finding_is_detected_at_small_size(self):
        frame = _split_frame(SMALL_SIZE)
        _draw_glyph(frame, "GO!", scale=5, top=SMALL_SIZE[1] - 7 * 5)
        check = _caption_fit_check([(0.0, frame)], None)
        self.assertFalse(check["passed"], check["detail"])
        self.assertIn("bottom", check["detail"])

    def test_bright_top_without_a_bottom_glyph_is_accepted(self):
        # The bright top is a natural bright scene edge, not a clip. Judging it
        # per edge must leave the clean navy bottom alone and pass the frame.
        frame = _split_frame(SMALL_SIZE)
        check = _caption_fit_check([(0.0, frame)], None)
        self.assertTrue(check["passed"], check["detail"])

    def test_bright_textured_scene_is_not_a_clipped_caption(self):
        # A bright, textured (but still near-white) background fills the frame.
        # Texture must not be read as a clipped glyph, and the per-edge guard
        # must still protect both edges from false positives.
        rng = np.random.default_rng(42)
        grey = rng.integers(220, 256, size=(SMALL_SIZE[1], SMALL_SIZE[0]), dtype=np.uint8)
        frame = np.dstack([grey, grey, grey])
        check = _caption_fit_check([(0.0, frame)], None)
        self.assertTrue(check["passed"], check["detail"])

    def test_clipped_bottom_glyph_on_bright_textured_top_is_detected(self):
        # Bright textured sky above, navy below with a real clipped "GO!".
        # Texture at one edge must not hide a clip at the opposite dark edge.
        frame = _split_frame(SMALL_SIZE)
        rng = np.random.default_rng(7)
        split = int(0.55 * SMALL_SIZE[1])
        grey = rng.integers(220, 256, size=(split, SMALL_SIZE[0]), dtype=np.uint8)
        frame[:split] = np.dstack([grey, grey, grey])
        _draw_glyph(frame, "GO!", scale=5, top=SMALL_SIZE[1] - 7 * 5)
        check = _caption_fit_check([(0.0, frame)], None)
        self.assertFalse(check["passed"], check["detail"])
        self.assertIn("bottom", check["detail"])


class TestMotionHeuristic(unittest.TestCase):
    def test_frozen_frames_fail(self):
        frame = _frame(SMALL_SIZE, character=BANANA_YELLOW)
        check = _motion_check([(0.0, frame), (1.0, frame.copy())], None)
        self.assertFalse(check["passed"])
        self.assertIn("frozen", check["detail"])

    def test_moving_character_passes(self):
        frames = _frame_sequence(SMALL_SIZE, 2, character=BANANA_YELLOW)
        check = _motion_check([(0.0, frames[0]), (1.0, frames[1])], None)
        self.assertTrue(check["passed"])

    def test_single_frame_fails(self):
        check = _motion_check([(0.0, _frame(SMALL_SIZE, character=BANANA_YELLOW))], None)
        self.assertFalse(check["passed"])


class TestTechnicalCheck(unittest.TestCase):
    def _probe(self, **overrides) -> dict:
        probe = {
            "width": 1080,
            "height": 1920,
            "duration": 18.5,
            "has_audio": True,
            "audio_codec": "aac",
        }
        probe.update(overrides)
        return probe

    def test_accepts_a_valid_render(self):
        check = _technical_check(Path("video.mp4"), self._probe())
        self.assertTrue(check["passed"])

    def test_rejects_wrong_resolution(self):
        check = _technical_check(Path("video.mp4"), self._probe(width=720, height=1280))
        self.assertFalse(check["passed"])
        self.assertIn("resolution", check["detail"])

    def test_rejects_too_short_and_too_long(self):
        for duration in (11.9, 30.1):
            with self.subTest(duration=duration):
                check = _technical_check(Path("video.mp4"), self._probe(duration=duration))
                self.assertFalse(check["passed"])
                self.assertIn("duration", check["detail"])

    def test_sideplot_and_roblox_accept_a_31s_channel_cut(self):
        probe = self._probe(duration=31.0)
        fruit = _technical_check(Path("video.mp4"), probe)
        self.assertFalse(fruit["passed"])
        self.assertIn("duration", fruit["detail"])
        for lane in ("sideplot", "roblox"):
            with self.subTest(lane=lane):
                check = _technical_check(Path("video.mp4"), probe, lane=lane)
                self.assertTrue(check["passed"], check["detail"])
        neutral = _technical_check(Path("video.mp4"), probe, lane_neutral=True)
        self.assertTrue(neutral["passed"], neutral["detail"])

    def test_rejects_missing_audio(self):
        check = _technical_check(Path("video.mp4"), self._probe(has_audio=False))
        self.assertFalse(check["passed"])
        self.assertIn("audio", check["detail"])

    def test_reports_probe_failure(self):
        check = _technical_check(Path("video.mp4"), {"error": "ffprobe failed: moov atom not found"})
        self.assertFalse(check["passed"])
        self.assertIn("moov atom", check["detail"])

    def test_ffprobe_timeout_fails_the_technical_gate(self):
        from pipeline.content_qa import _probe_video

        with patch("pipeline.content_qa._find_tool", return_value="ffprobe"), \
                patch("pipeline.content_qa.subprocess.run", side_effect=subprocess.TimeoutExpired("ffprobe", 1)):
            probe = _probe_video(Path("video.mp4"))
        self.assertIn("timed out", probe.get("error", ""))
        check = _technical_check(Path("video.mp4"), probe)
        self.assertFalse(check["passed"])
        self.assertIn("timed out", check["detail"])

    def test_reports_missing_video(self):
        check = _technical_check(None, None)
        self.assertFalse(check["passed"])
        self.assertIn("no rendered", check["detail"])


class TestTextCheckWithoutVideo(unittest.TestCase):
    """The text gate needs no ffmpeg: a run directory with metadata + script is enough."""

    def setUp(self):
        self._temp = tempfile.TemporaryDirectory()
        self.root = Path(self._temp.name)
        self.final_root = self.root / "Final Videos"
        self.scripts_root = self.root / "Scripts"
        self.final_root.mkdir()
        self.scripts_root.mkdir()

    def tearDown(self):
        self._temp.cleanup()

    def _run(self, name: str, **kwargs) -> Path:
        run_dir = self.final_root / name
        _write_run(run_dir, scripts_root=self.scripts_root, **kwargs)
        return run_dir

    def test_matching_fruit_passes(self):
        run_dir = self._run(
            "run_ok",
            title="My Boss Is A Banana",
            narration="Your manager is a banana. Rule: no fruit on treadmills.",
        )
        report = check_final_video(run_dir, "Banana HR")
        check = _checks_by_name(report)["text_fruit_match"]
        self.assertTrue(check["passed"], check["detail"])

    def test_wrong_fruit_narration_fails(self):
        run_dir = self._run(
            "run_wrong",
            title="Banana Unionize Instantly",
            narration="The grapes formed a union this morning. The grapes rolled away.",
        )
        report = check_final_video(run_dir, "Orange DMV")
        check = _checks_by_name(report)["text_fruit_match"]
        self.assertFalse(check["passed"])
        self.assertIn("orange", check["detail"])

    def test_other_fruit_mention_fails_even_with_own_fruit(self):
        run_dir = self._run(
            "run_other",
            title="My Boss Is A Banana",
            narration="Your manager is a banana. The orange got a license.",
        )
        check = _checks_by_name(check_final_video(run_dir, "Banana HR"))["text_fruit_match"]
        self.assertFalse(check["passed"])
        self.assertIn("other fruit", check["detail"])

    def test_voice_script_fallback_is_used_when_narration_is_absent(self):
        run_dir = self._run(
            "run_voice",
            title="Lemon Weather",
            narration="The lemon asked for a raincoat at the dmv.",
            narration_key="voice_script",
        )
        check = _checks_by_name(check_final_video(run_dir, "Lemon Weather"))["text_fruit_match"]
        self.assertTrue(check["passed"], check["detail"])
        self.assertIn("voice_script", check["detail"])

    def test_missing_script_fails(self):
        run_dir = self.final_root / "run_noscript"
        _write_run(run_dir, title="Apple On Treadmill", narration="ignored", narration_key="narration")
        # metadata-only run: no Scripts/<run_id>/selected_script.json
        check = _checks_by_name(check_final_video(run_dir, "Apple Gym"))["text_fruit_match"]
        self.assertFalse(check["passed"])

    def test_unknown_archetype_fruit_fails_clearly(self):
        run_dir = self._run("run_unknown", title="Anything", narration="Anything at all.")
        check = _checks_by_name(check_final_video(run_dir, "Mystery Lane"))["text_fruit_match"]
        self.assertFalse(check["passed"])
        self.assertIn("cannot derive a fruit", check["detail"])

    def test_report_shape_is_stable_without_a_video(self):
        run_dir = self._run("run_shape", title="My Boss Is A Banana", narration="A banana.")
        report = check_final_video(run_dir, "Banana HR")
        self.assertFalse(report["passed"])
        self.assertEqual(report["fruit"], "banana")
        self.assertEqual(
            [check["name"] for check in report["checks"]],
            ["text_fruit_match", "technical_specs", "character_colour", "caption_fit", "motion"],
        )
        for check in report["checks"]:
            self.assertIsInstance(check["passed"], bool)
            self.assertTrue(check["detail"])

    def test_cli_returns_non_zero_when_the_run_cannot_pass(self):
        run_dir = self._run("run_cli", title="My Boss Is A Banana", narration="A banana.")
        self.assertEqual(main([str(run_dir), "Banana HR"]), 1)

    def test_cli_rejects_bad_arguments(self):
        self.assertEqual(main([]), 2)
        self.assertEqual(main(["only-one-arg"]), 2)


# ---------------------------------------------------------------------------
# End-to-end against synthetic video files
# ---------------------------------------------------------------------------


@unittest.skipUnless(_ffmpeg_available(), "ffmpeg/ffprobe not available")
class TestSyntheticVideos(unittest.TestCase):
    def setUp(self):
        self._temp = tempfile.TemporaryDirectory()
        self.root = Path(self._temp.name)
        self.final_root = self.root / "Final Videos"
        self.scripts_root = self.root / "Scripts"
        self.final_root.mkdir()
        self.scripts_root.mkdir()

    def tearDown(self):
        self._temp.cleanup()

    def _build(
        self,
        name: str,
        *,
        archetype: str,
        title: str,
        narration: str,
        size: tuple[int, int] = SMALL_SIZE,
        fps: float = 4.0,
        seconds: float = 2.0,
        character: tuple[int, int, int] = BANANA_YELLOW,
        animated: bool = True,
        clipped_caption: bool = False,
        centred_caption: bool = True,
        with_audio: bool = True,
        corrupt_video: bool = False,
    ) -> Path:
        run_dir = self.final_root / name
        video_path = self.root / f"{name}.mp4"
        if corrupt_video:
            video_path.write_bytes(b"not really an mp4")
        else:
            count = max(2, int(round(seconds * fps)))
            frames = _frame_sequence(
                size,
                count,
                character=character,
                animated=animated,
                clipped_caption=clipped_caption,
                centred_caption=centred_caption,
            )
            _write_video(video_path, frames, fps=fps, with_audio=with_audio)
        _write_run(
            run_dir,
            title=title,
            narration=narration,
            archetype_name=archetype,
            video=video_path,
            scripts_root=self.scripts_root,
        )
        return run_dir

    def test_short_native_video_passes_every_check_except_length(self):
        """216x384 is deliberately undersized: only the size gate may complain."""
        run_dir = self._build(
            "small_ok",
            archetype="Banana HR",
            title="My Boss Is A Banana",
            narration="Your manager is a banana on a treadmill.",
        )
        report = check_final_video(run_dir, "Banana HR")
        checks = _checks_by_name(report)
        self.assertTrue(checks["text_fruit_match"]["passed"], checks["text_fruit_match"]["detail"])
        self.assertTrue(checks["character_colour"]["passed"], checks["character_colour"]["detail"])
        self.assertTrue(checks["caption_fit"]["passed"], checks["caption_fit"]["detail"])
        self.assertTrue(checks["motion"]["passed"], checks["motion"]["detail"])
        self.assertFalse(checks["technical_specs"]["passed"])
        self.assertIn("resolution", checks["technical_specs"]["detail"])
        self.assertFalse(report["passed"])

    def test_wrong_coloured_character_fails_colour_gate(self):
        run_dir = self._build(
            "small_red",
            archetype="Banana HR",
            title="My Boss Is A Banana",
            narration="Your manager is a banana on a treadmill.",
            character=BLOB_RED,
        )
        checks = _checks_by_name(check_final_video(run_dir, "Banana HR"))
        self.assertFalse(checks["character_colour"]["passed"])
        self.assertIn("banana", checks["character_colour"]["detail"])
        self.assertFalse(check_final_video(run_dir, "Banana HR")["passed"])

    def test_red_character_satisfies_the_apple_window(self):
        run_dir = self._build(
            "small_apple",
            archetype="Apple Gym",
            title="The Apple Joined The Gym",
            narration="The apple rolled onto the treadmill and signed the form.",
            character=BLOB_RED,
        )
        checks = _checks_by_name(check_final_video(run_dir, "Apple Gym"))
        self.assertTrue(checks["character_colour"]["passed"], checks["character_colour"]["detail"])

    def test_clipped_caption_fails_the_fit_gate(self):
        run_dir = self._build(
            "small_clipped",
            archetype="Banana HR",
            title="My Boss Is A Banana",
            narration="Your manager is a banana on a treadmill.",
            clipped_caption=True,
        )
        checks = _checks_by_name(check_final_video(run_dir, "Banana HR"))
        self.assertFalse(checks["caption_fit"]["passed"])
        self.assertIn("edge", checks["caption_fit"]["detail"])

    def test_frozen_scene_fails_the_motion_gate(self):
        run_dir = self._build(
            "small_frozen",
            archetype="Banana HR",
            title="My Boss Is A Banana",
            narration="Your manager is a banana on a treadmill.",
            animated=False,
        )
        checks = _checks_by_name(check_final_video(run_dir, "Banana HR"))
        self.assertFalse(checks["motion"]["passed"])
        self.assertIn("frozen", checks["motion"]["detail"])

    def test_missing_audio_stream_fails_the_technical_gate(self):
        run_dir = self._build(
            "small_mute",
            archetype="Banana HR",
            title="My Boss Is A Banana",
            narration="Your manager is a banana on a treadmill.",
            with_audio=False,
        )
        checks = _checks_by_name(check_final_video(run_dir, "Banana HR"))
        self.assertFalse(checks["technical_specs"]["passed"])
        self.assertIn("audio", checks["technical_specs"]["detail"])

    def test_corrupt_video_fails_without_raising(self):
        run_dir = self._build(
            "small_corrupt",
            archetype="Banana HR",
            title="My Boss Is A Banana",
            narration="Your manager is a banana on a treadmill.",
            corrupt_video=True,
        )
        report = check_final_video(run_dir, "Banana HR")
        checks = _checks_by_name(report)
        self.assertFalse(report["passed"])
        self.assertFalse(checks["technical_specs"]["passed"])
        self.assertIn("ffprobe", checks["technical_specs"]["detail"])
        self.assertFalse(checks["character_colour"]["passed"])
        self.assertIn("ffprobe", checks["character_colour"]["detail"])

    def test_full_size_video_passes_the_whole_gate(self):
        """1080x1920, 13s, audio, yellow banana character, caption clear of the edges."""
        run_dir = self._build(
            "full_ok",
            archetype="Banana HR",
            title="My Boss Is A Banana",
            narration="Your manager is a banana. Rule: no fruit on treadmills.",
            size=(1080, 1920),
            fps=2.0,
            seconds=13.0,
        )
        report = check_final_video(run_dir, "Banana HR")
        detail = {check["name"]: check["detail"] for check in report["checks"]}
        self.assertTrue(report["passed"], detail)
        for check in report["checks"]:
            self.assertTrue(check["passed"], f"{check['name']}: {check['detail']}")

    def test_internal_checker_error_fails_loudly_instead_of_silently_passing(self):
        # A checker that crashes internally must not be swallowed into a silent
        # pass: check_final_video records a failing internal_error check and
        # returns passed=False rather than raising.
        run_dir = self._build(
            "full_err",
            archetype="Banana HR",
            title="My Boss Is A Banana",
            narration="Your manager is a banana. Rule: no fruit on treadmills.",
            size=(1080, 1920),
            fps=2.0,
            seconds=13.0,
        )
        with patch(
            "pipeline.content_qa._character_colour_check", side_effect=RuntimeError("boom")
        ):
            report = check_final_video(run_dir, "Banana HR")
        self.assertFalse(report["passed"])
        names = [check["name"] for check in report["checks"]]
        self.assertIn("content_qa_internal_error", names)

    def test_wrong_fruit_title_fails_real_video(self):
        run_dir = self._build(
            "full_wrong_fruit",
            archetype="Orange DMV",
            title="Grapes Unionize And Break Every Rule",
            narration="The grapes formed a union this morning and rolled into the juicer.",
            size=(1080, 1920),
            fps=2.0,
            seconds=13.0,
        )
        report = check_final_video(run_dir, "Orange DMV")
        checks = _checks_by_name(report)
        self.assertFalse(checks["text_fruit_match"]["passed"])
        self.assertIn("orange", checks["text_fruit_match"]["detail"])
        self.assertFalse(report["passed"])

    def test_cli_prints_a_table_and_exits_non_zero_on_failure(self):
        run_dir = self._build(
            "cli_fail",
            archetype="Banana HR",
            title="Grapes On A Treadmill",
            narration="The grapes rolled onto the treadmill.",
        )
        self.assertEqual(main([str(run_dir), "Banana HR"]), 1)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()

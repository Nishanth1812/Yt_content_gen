"""Tests for the design system and the ASS caption engine.

The caption rules come from the short-form research: three words per card
(two to five allowed), at most two lines, at most 28 characters per line, a
minimum cue of 0.70 s, a ceiling of about 17 characters per second, and a
break at any silence of 0.60 s or more.

The karaoke colouring is verified against a REAL libass render: the spoken
word has to be painted in the accent colour while the unspoken words stay in
the base colour, and the accent pixel count has to grow as the narration
advances.
"""

from __future__ import annotations

import pytest

import shutil
import subprocess
import tempfile
import unittest
import os
from pathlib import Path

import numpy as np
from PIL import Image

from pipeline.design_system import (
    CANVAS_HEIGHT,
    CANVAS_WIDTH,
    CaptionCard,
    CaptionStyle,
    DesignTheme,
    SafeArea,
    WordTiming,
    ass_time,
    build_ass_document,
    card_bottom_y,
    chunk_words,
    compute_margin_v,
    ensure_fonts,
    font_family_name,
    font_path_for,
    get_theme,
    measure_card_block_center,
    resolve_font,
    write_ass,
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


def words(*triples: tuple[str, float, float]) -> list[WordTiming]:
    return [WordTiming(text, start, end) for text, start, end in triples]


def _ass_seconds(stamp: str) -> float:
    """Parse an ASS ``H:MM:SS.cc`` timestamp into seconds."""
    hours, minutes, rest = stamp.split(":")
    seconds, centis = rest.split(".")
    return (
        int(hours) * 3600
        + int(minutes) * 60
        + int(seconds)
        + int(centis) / 100.0
    )


class TestChunking(unittest.TestCase):
    def setUp(self) -> None:
        self.style = get_theme("default").caption

    def test_empty_input(self):
        self.assertEqual(chunk_words([], self.style), ())

    def test_cards_are_ordered_and_do_not_overlap(self):
        cards = chunk_words(
            words(
                ("The", 0.1, 0.3), ("elevator", 0.3, 0.9), ("skipped", 0.9, 1.5),
                ("a", 1.5, 1.7), ("floor", 1.7, 2.1), ("stopped", 2.1, 2.7),
            ),
            self.style,
        )
        self.assertGreaterEqual(len(cards), 2)
        previous_end = 0.0
        for card in cards:
            self.assertGreaterEqual(card.start, previous_end - 1e-6)
            self.assertGreater(card.end, card.start)
            previous_end = card.end

    def test_silence_breaks_the_card(self):
        cards = chunk_words(
            words(
                ("One", 0.0, 0.4), ("two", 0.4, 0.8), ("three", 0.8, 1.2),
                ("Four", 2.4, 2.8), ("five", 2.8, 3.2),
            ),
            self.style,
        )
        starts = {round(card.start, 2) for card in cards}
        self.assertIn(2.4, starts, "a 1.2s silence must break the card")

    def test_sentence_ends_break_the_card(self):
        cards = chunk_words(
            words(
                ("Nobody", 0.0, 0.5), ("said", 0.5, 0.8), ("a", 0.8, 0.95),
                ("word.", 0.95, 1.3), ("Then", 1.4, 1.8), ("it", 1.8, 2.1),
                ("stopped.", 2.1, 2.7),
            ),
            self.style,
        )
        starts = {round(card.start, 2) for card in cards}
        self.assertIn(1.4, starts, "a sentence ending must break the card")

    def test_word_cap(self):
        cards = chunk_words(
            words(*[(f"word{index}", index * 0.2, index * 0.2 + 0.18) for index in range(20)]),
            self.style,
        )
        for card in cards:
            self.assertLessEqual(len(card.words), self.style.max_words_per_card_hard)

    def test_every_cue_is_readable(self):
        cards = chunk_words(
            words(
                ("The", 0.10, 0.30), ("elevator", 0.30, 0.95), ("skipped", 0.95, 1.55),
                ("a", 1.55, 1.70), ("floor.", 1.70, 2.10),
                ("Nobody", 3.00, 3.55), ("said", 3.55, 3.95), ("a", 3.95, 4.10),
                ("word.", 4.10, 4.50),
                ("Then", 4.60, 4.95), ("the", 4.95, 5.20), ("timestamp", 5.20, 5.95),
                ("changed", 5.95, 6.45), ("by", 6.45, 6.65), ("itself.", 6.65, 7.10),
            ),
            self.style,
        )
        self.assertTrue(cards)
        for card in cards:
            span = card.end - card.start
            self.assertGreaterEqual(span, self.style.min_cue_seconds - 1e-6, card.text)
            self.assertLessEqual(card.line_count(self.style), self.style.max_lines, card.text)
            density = len(card.text) / span
            self.assertLessEqual(density, self.style.max_chars_per_second + 1e-6, card.text)

    def test_cards_are_balanced_by_time_not_by_word_count(self):
        cards = chunk_words(
            words(
                ("The", 0.10, 0.30), ("elevator", 0.30, 0.95), ("skipped", 0.95, 1.55),
                ("a", 1.55, 1.70), ("floor.", 1.70, 2.10),
            ),
            self.style,
        )
        self.assertEqual(len(cards), 2)
        self.assertEqual(cards[0].text, "The elevator")
        self.assertEqual(cards[1].text, "skipped a floor.")

    def test_density_ceiling(self):
        # A dense burst still has to respect the word cap, even when the
        # density ceiling is physically impossible to honour.
        cards = chunk_words(
            words(*[(f"w{index}", index * 0.05, index * 0.05 + 0.04) for index in range(20)]),
            self.style,
        )
        self.assertTrue(cards)
        for card in cards:
            self.assertLessEqual(len(card.words), self.style.max_words_per_card_hard)
            self.assertGreater(card.end, card.start)

    def test_normal_speech_stays_inside_the_density_ceiling(self):
        # 2.2 words per second with ordinary words lands around 9 chars/s.
        cards = chunk_words(
            words(
                ("The", 0.00, 0.35), ("elevator", 0.35, 0.95), ("stopped", 0.95, 1.60),
                ("between", 1.60, 2.25), ("floors", 2.25, 2.80), ("again", 2.80, 3.30),
            ),
            self.style,
        )
        for card in cards:
            span = card.end - card.start
            self.assertLessEqual(len(card.text) / span, self.style.max_chars_per_second + 1e-6)


class TestAssDocument(unittest.TestCase):
    def setUp(self) -> None:
        self.theme = get_theme("default")
        self.cards = chunk_words(
            words(
                ("The", 0.10, 0.30), ("elevator", 0.30, 0.95), ("skipped", 0.95, 1.55),
                ("a", 1.55, 1.70), ("floor.", 1.70, 2.10),
            ),
            self.theme.caption,
        )
        self.document = build_ass_document(self.cards, self.theme, hook_text="THE ELEVATOR SKIPPED")

    def test_play_resolution(self):
        self.assertIn("PlayResX: 1080", self.document)
        self.assertIn("PlayResY: 1920", self.document)
        self.assertIn("ScriptType: v4.00+", self.document)

    def test_styles_are_present(self):
        self.assertIn("[V4+ Styles]", self.document)
        self.assertIn("Style: Caption,", self.document)
        self.assertIn("Style: Hook,", self.document)

    def test_events_are_present(self):
        self.assertIn("[Events]", self.document)
        self.assertIn("Dialogue:", self.document)
        # One event per word, plus the hook card.
        expected = sum(len(card.words) for card in self.cards) + 1
        self.assertEqual(self.document.count("Dialogue:"), expected)

    def test_active_word_uses_a_colour_override(self):
        # The highlight leads the speech, so it is expressed as a colour
        # override on the active word rather than as karaoke tags.
        self.assertIn("{\\c&H0000D7FF&}", self.document)
        self.assertIn("{\\c&H00FFFFFF&}", self.document)

    def test_each_word_gets_its_own_event(self):
        spans = [
            line
            for line in self.document.splitlines()
            if line.startswith("Dialogue: 0,")
        ]
        self.assertEqual(len(spans), sum(len(card.words) for card in self.cards))
        # The events must not overlap.
        times = []
        for line in spans:
            start, end = line.split(",")[1], line.split(",")[2]
            times.append((_ass_seconds(start), _ass_seconds(end)))
        for (_, end), (next_start, _) in zip(times, times[1:]):
            self.assertGreaterEqual(next_start, end - 1e-3)

    def test_colours_are_ass_encoded(self):
        # ASS colours are &HAABBGGRR: #FFD700 -> &H0000D7FF, #0A0A0A -> &H000A0A0A.
        self.assertIn("&H0000D7FF", self.document)
        self.assertIn("&H000A0A0A", self.document)
        self.assertIn("&H00FFFFFF", self.document)

    def test_hook_is_at_most_two_lines(self):
        hook_lines = [
            line
            for line in self.document.splitlines()
            if line.startswith("Dialogue: 1,")
        ]
        self.assertEqual(len(hook_lines), 1)
        payload = hook_lines[0].split(",", 9)[-1]
        self.assertLessEqual(len(payload.split("\\N")), 2, payload)

    def test_special_characters_are_escaped(self):
        cards = chunk_words(words(("brace", 0.0, 0.4), ("{x}", 0.4, 0.8)), self.theme.caption)
        document = build_ass_document(cards, self.theme)
        self.assertIn("\\{", document)

    def test_write_ass_creates_the_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "captions.ass"
            write_ass(self.cards, target, self.theme, hook_text="HOOK")
            self.assertTrue(target.is_file())
            self.assertIn("Dialogue:", target.read_text(encoding="utf-8"))


class TestTimeFormatting(unittest.TestCase):
    def test_ordinary_values(self):
        self.assertEqual(ass_time(0.0), "0:00:00.00")
        self.assertEqual(ass_time(1.5), "0:00:01.50")
        self.assertEqual(ass_time(61.25), "0:01:01.25")

    def test_never_rounds_into_the_next_second(self):
        self.assertEqual(ass_time(59.995), "0:00:59.99")
        self.assertEqual(ass_time(60.0), "0:01:00.00")
        self.assertEqual(ass_time(0.999), "0:00:00.99")


class TestGeometry(unittest.TestCase):
    def setUp(self) -> None:
        self.style = get_theme("default").caption

    def test_block_centre_lands_on_target(self):
        for lines in (1, 2):
            centre = measure_card_block_center(self.style, lines)
            self.assertAlmostEqual(centre, self.style.block_center_y, delta=6)

    def test_margin_v_is_positive(self):
        self.assertGreater(compute_margin_v(self.style, 1), 0)

    def test_card_stays_above_the_max_height(self):
        bottom = card_bottom_y(self.style, 2)
        self.assertLessEqual(bottom, self.style.max_height)

    def test_safe_area_usable_box(self):
        area = get_theme("default").safe_area
        x0, y0, x1, y1 = area.usable_box()
        self.assertEqual(x0, area.left)
        self.assertEqual(x1, CANVAS_WIDTH - area.right)
        self.assertEqual(y0, area.top)
        self.assertEqual(y1, CANVAS_HEIGHT - area.bottom)

    def test_crosspost_safe_area_is_the_union(self):
        area = get_theme("default").safe_area
        self.assertGreaterEqual(area.top, 270)
        self.assertGreaterEqual(area.bottom, 670)
        self.assertGreaterEqual(area.right, 180)


class TestFonts(unittest.TestCase):
    def test_project_fonts_are_present(self):
        resolved = ensure_fonts(auto_fetch=False)
        self.assertIn(
            "caption",
            resolved,
            "Montserrat caption font is missing; run scripts/fetch_fonts.py",
        )
        self.assertIn(
            "hook",
            resolved,
            "Anton hook font is missing; run scripts/fetch_fonts.py",
        )

    def test_caption_family_is_montserrat(self):
        resolved = ensure_fonts(auto_fetch=False)
        self.assertIn(
            "caption",
            resolved,
            "Montserrat caption font is missing; run scripts/fetch_fonts.py",
        )
        self.assertEqual(font_family_name(get_theme("default").caption), "Montserrat")

    @pytest.mark.media
    @pytest.mark.skipif(not (Path(__file__).resolve().parents[1] / "assets/fonts").exists() or not list((Path(__file__).resolve().parents[1] / "assets/fonts").glob("*Montserrat*")), reason="Montserrat fonts are unavailable; run scripts/fetch_fonts.py")
    def test_resolve_font_finds_a_real_file(self):
        path = resolve_font("Montserrat ExtraBold")
        self.assertIsNotNone(path)
        self.assertTrue(path.is_file())

    def test_unknown_font_returns_none(self):
        self.assertIsNone(resolve_font("Definitely Not A Real Face 12345", fallbacks=()))


class TestKaraokeRendering(unittest.TestCase):
    """Prove the karaoke timing with a real libass render."""

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="ass_render_"))
        self.theme = get_theme("default")
        self.cards = chunk_words(
            words(
                ("THE", 0.20, 0.70), ("ELEVATOR", 0.70, 1.60), ("SKIPPED", 1.60, 2.40),
                ("A", 2.40, 2.70), ("FLOOR", 2.70, 3.40),
            ),
            self.theme.caption,
        )
        self.ass = self.tmp / "captions.ass"
        write_ass(self.cards, self.ass, self.theme)
        self.fonts = ensure_fonts(auto_fetch=False)

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _render(self, timestamp: float) -> Image.Image:
        frame = self.tmp / f"frame_{timestamp:.2f}.png"
        video_filter = f"ass={self.ass.name}"
        if self.fonts:
            video_filter += ":fontsdir=."
        command = [
            ffmpeg(), "-y", "-v", "error",
            "-f", "lavfi", "-i", "color=c=0x202020:s=1080x1920:r=30:d=4",
            "-ss", f"{timestamp:.3f}",
            "-vf", video_filter,
            "-frames:v", "1",
            str(frame),
        ]
        subprocess.run(command, check=True, capture_output=True, cwd=str(self.tmp))
        return Image.open(frame)

    @staticmethod
    def _counts(image: Image.Image) -> tuple[int, int]:
        data = np.asarray(image.convert("RGB")).astype(int)
        band = data[820:1180, :, :]
        accent = int((np.abs(band - np.array([255, 215, 0])).sum(axis=2) < 90).sum())
        base = int((np.abs(band - np.array([255, 255, 255])).sum(axis=2) < 90).sum())
        return accent, base

    def test_the_accent_follows_the_spoken_word(self):
        early_accent, early_base = self._counts(self._render(0.45))
        mid_accent, mid_base = self._counts(self._render(1.00))
        late_accent, late_base = self._counts(self._render(2.90))

        self.assertGreater(early_accent, 0, "no accent pixels early in the cue")
        self.assertGreater(early_base, 0, "no base-coloured caption pixels")
        self.assertGreater(mid_accent, 0, "no accent pixels mid cue")
        self.assertGreater(late_accent, 0, "no accent pixels late in the cue")
        # The base colour must dominate: only the active word is accented.
        self.assertGreater(early_base, early_accent)
        self.assertGreater(late_base, late_accent)

    def test_the_accent_moves_across_the_card(self):
        # Sample inside ONE card so the movement is the highlight itself and
        # not a change of card.
        first = self.cards[0]
        self.assertGreaterEqual(len(first.words), 2)
        moments = [
            (first.words[0].start + 0.10, "the first word"),
            (first.words[1].start + 0.10, "the second word"),
        ]
        spans = []
        for timestamp, label in moments:
            image = self._render(timestamp)
            data = np.asarray(image.convert("RGB")).astype(int)
            band = data[820:1180, :, :]
            mask = np.abs(band - np.array([255, 215, 0])).sum(axis=2) < 90
            columns = np.nonzero(mask)[1]
            self.assertTrue(len(columns), f"no accent pixels for {label}")
            spans.append((int(columns.min()), int(columns.max())))
        self.assertLess(
            spans[0][1], spans[1][0], f"the highlight did not move right: {spans}"
        )


if __name__ == "__main__":
    unittest.main()

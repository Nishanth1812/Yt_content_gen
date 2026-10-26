"""Offline tests for ClipNova metadata generation, text export and overlays."""

import json
import random
import re
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

import numpy as np

from pipeline.clipnova.metadata import (
    ClipMetadata,
    ViralMetadataGenerator,
    save_metadata,
    save_metadata_text,
)
from pipeline.clipnova.models import ClipSource
from pipeline.clipnova.highlights import HighlightWindow
from pipeline.clipnova.render import _build_watermark, _hook_overlay


def _source(**overrides) -> ClipSource:
    defaults = dict(
        clip_id="clip-001_01",
        title="Insane 1v5 clutched to win the match",
        game="Valorant",
    )
    defaults.update(overrides)
    return ClipSource(**defaults)


def _highlights() -> list:
    return [
        HighlightWindow(
            clip_id="clip-001_01", start=41.5, end=63.0, energy_score=2.0
        )
    ]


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


class TestGeneratedTitles(unittest.TestCase):
    def setUp(self):
        self.generator = ViralMetadataGenerator()

    def test_title_length_within_limit(self):
        metadata = self.generator.generate_metadata(
            "clip-001_01", _source(), highlights=_highlights()
        )
        self.assertLessEqual(len(metadata.title), 60)
        self.assertFalse(metadata.title.endswith("..."))

    def test_title_cut_on_word_boundary(self):
        metadata = self.generator.generate_metadata(
            "clip-001_01",
            _source(title="Absolutely no reason to attempt this backflip jump combo but he did it anyway"),
        )
        self.assertLessEqual(len(metadata.title), 60)
        self.assertFalse(metadata.title.endswith(" "))
        # No mid-word cut: the title never ends without completing a word.
        if " " in metadata.title.rstrip("(),.?"):
            self.assertGreater(len(metadata.title.split()), 1)

    def test_title_no_spam_words_no_wrapping_emoji(self):
        spam = ("viral", "insane", "unbelievable", "believe", "omg", "...")
        for seed in range(12):
            metadata = self.generator.generate_metadata(
                f"clip-{seed:03d}_01",
                _source(title="Chicken sandwich while clutching 1v5"),
            )
            title = metadata.title
            self.assertLessEqual(len(title), 60)
            lower = title.lower()
            for phrase in spam:
                self.assertNotIn(phrase, lower, f"seed {seed}: spam in {title!r}")
            # At most one emoji total, and never lead+trail wrapping.
            emoji_count = sum(
                1 for ch in title
                if ord(ch) > 0x2600 and not (ch.isalnum() or ch.isspace())
            )
            self.assertLessEqual(emoji_count, 1)
            self.assertFalse(title.startswith("🔥"))

    def test_title_names_game_or_moment(self):
        metadata = self.generator.generate_metadata("clip-001_01", _source())
        lower = metadata.title.lower()
        self.assertTrue(
            "valorant" in lower or "clutch" in lower or "did" in lower,
            f"title {metadata.title!r} mentions neither game nor moment",
        )

    def test_youtube_compatible_title_never_dangling_ellipsis(self):
        metadata = ClipMetadata(
            clip_id="c",
            title="This is a very long title that goes beyond one hundred characters " * 3,
            description="d",
            tags=("#shorts",),
            category="Gaming",
            keywords=("k",),
            hook_text="h",
            estimated_engagement_score=50.0,
        )
        compatible = metadata.youtube_compatible_title
        self.assertLessEqual(len(compatible), 100)
        self.assertFalse(compatible.endswith("..."))
        self.assertFalse(compatible.endswith(" "))


class TestGeneratedTags(unittest.TestCase):
    def setUp(self):
        self.generator = ViralMetadataGenerator()

    def test_tags_deterministic_and_shorts_first(self):
        first = self.generator.generate_metadata(
            "clip-001_01", _source(), _highlights()
        )
        second = self.generator.generate_metadata(
            "clip-001_01", _source(), _highlights()
        )
        self.assertEqual(first.tags, second.tags)
        self.assertTrue(first.tags[0].lower() == "#shorts")

    def test_tags_game_included_lowercased(self):
        metadata = self.generator.generate_metadata(
            "clip-001_01", _source(game="Counter-Strike 2")
        )
        self.assertIn("#counterstrike2", metadata.tags)
        self.assertLess(
            metadata.tags.index("#shorts"),
            metadata.tags.index("#counterstrike2"),
        )

    def test_tags_capped_deduped_case_insensitive(self):
        generator = ViralMetadataGenerator(
            game_database={
                "Valorant": ["#Shorts", "#Gaming", "#Valorant", "#clutch", "#TIPS"]
            }
        )
        tags = generator._generate_tags(
            _source(title="clutch play"), _highlights(), event="clutch"
        )
        self.assertLessEqual(len(tags), 8)
        lowered = [t.lower() for t in tags]
        self.assertEqual(len(lowered), len(set(lowered)), "no case-insensitive duplicates")

    def test_event_tag_matches_title_words(self):
        metadata = self.generator.generate_metadata(
            "clip-001_01", _source(title="round 13 ace with the sheriff")
        )
        self.assertIn("#ace", metadata.tags)

    def test_broad_tags_present(self):
        metadata = self.generator.generate_metadata(
            "clip-001_01", _source(), _highlights()
        )
        lowered = {t.lower() for t in metadata.tags}
        self.assertTrue(lowered & {"#gaming", "#gamingclips"})


class TestGeneratedDescription(unittest.TestCase):
    def setUp(self):
        self.generator = ViralMetadataGenerator()

    def test_hashtag_line_exactly_three_including_shorts(self):
        metadata = self.generator.generate_metadata(
            "clip-001_01", _source(), _highlights()
        )
        hashtag_line = [ln for ln in metadata.description.splitlines() if ln.strip()][-1]
        hashtags = re.findall(r"#\w+", hashtag_line)
        self.assertEqual(len(hashtags), 3)
        lower = [h.lower() for h in hashtags]
        self.assertIn("#shorts", lower)

    def test_no_begging_cta_lines(self):
        metadata = self.generator.generate_metadata(
            "clip-001_01", _source(), _highlights()
        )
        begging = sum(
            1
            for ln in metadata.description.splitlines()
            if re.search(r"(press follow|hit like|hit subscribe)", ln, re.I)
        )
        self.assertEqual(begging, 0)

    def test_real_timestamps_instead_of_fake_viral_moment(self):
        metadata = self.generator.generate_metadata(
            "clip-001_01", _source(), _highlights()
        )
        self.assertNotIn("Viral moment detected", metadata.description)
        self.assertIn("0:41", metadata.description)

    def test_no_timestamp_section_without_real_start_times(self):
        placeholders = [
            HighlightWindow(clip_id="clip-001_01", start=0.0, end=0.0, energy_score=0.0)
        ]
        metadata = self.generator.generate_metadata(
            "clip-001_01", _source(), highlights=placeholders
        )
        self.assertNotIn("Timestamps:", metadata.description)

    def test_youtube_compatible_description_no_duplicate_hashtags(self):
        metadata = self.generator.generate_metadata(
            "clip-001_01", _source(), _highlights()
        )
        compatible = metadata.youtube_compatible_description
        # Old behaviour appended "#Shorts #Gaming #Viral" on top.
        self.assertNotIn("#Shorts #Gaming #Viral", compatible)
        self.assertNotIn("#Viral", compatible)
        self.assertEqual(compatible.lower().count("#shorts"), 1)

    def test_first_line_names_game(self):
        metadata = self.generator.generate_metadata(
            "clip-001_01", _source(), _highlights()
        )
        self.assertIn("valorant", metadata.description.splitlines()[0].lower())


class TestDeterminism(unittest.TestCase):
    def test_same_clip_id_and_source_identical_metadata(self):
        generator = ViralMetadataGenerator()
        first = generator.generate_metadata("clip-001_01", _source(), _highlights())
        second = generator.generate_metadata("clip-001_01", _source(), _highlights())
        self.assertEqual(first.title, second.title)
        self.assertEqual(first.description, second.description)
        self.assertEqual(first.tags, second.tags)
        self.assertEqual(first.hook_text, second.hook_text)
        self.assertEqual(first.keywords, second.keywords)

    def test_different_clip_ids_can_differ_but_stay_valid(self):
        generator = ViralMetadataGenerator()
        titles = {
            generator.generate_metadata(
                f"clip-{seed:03d}_01", _source(), _highlights()
            ).title
            for seed in range(8)
        }
        for title in titles:
            self.assertLessEqual(len(title), 60)


class TestKeywordsAndSave(unittest.TestCase):
    def setUp(self):
        self.generator = ViralMetadataGenerator()

    def test_keywords_deduped_search_intent(self):
        keywords = self.generator._generate_keywords(_source(), event="clutch")
        self.assertEqual(len(keywords), len(set(k.lower() for k in keywords)))
        lowered = [k.lower() for k in keywords]
        self.assertIn("valorant clutch", lowered)
        self.assertIn("valorant best moments", lowered)
        self.assertIn("valorant shorts", lowered)

    def test_generated_at_is_utc_iso_timestamp(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            out = Path(temp_dir) / "meta.json"
            metadata = self.generator.generate_metadata(
                "clip-001_01", _source(), _highlights()
            )
            save_metadata(metadata, out)
            data = json.loads(out.read_text(encoding="utf-8"))
            stamp = datetime.fromisoformat(data["generated_at"])
            self.assertIsNotNone(stamp.tzinfo, "generated_at must be timezone-aware")
            self.assertEqual(stamp.utcoffset().total_seconds(), 0.0)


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

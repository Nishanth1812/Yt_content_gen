"""Offline tests for metadata-generator title coherence.

Focus: the animated-fruit lane must never emit a title candidate that omits
its archetype's fruit noun (content QA's ``text_fruit_match`` rejects those
videos at a later stage, so the titles have to be fixed at the source).
"""

import re
import unittest
from unittest.mock import patch

from core.constraints import FRUIT_ARCHETYPE_FRUITS, fruits_mentioned
from pipeline import metadata_generator as mg
from pipeline.story_generator import StoryOutput

FRUIT_ARCHETYPES = sorted(FRUIT_ARCHETYPE_FRUITS)


def _story(fruit_word, category="mystery", hook=None, script=None):
    """Build a small story output the metadata generator can work from."""
    hook = hook or f"The {fruit_word} at work is done pretending today"
    script = script or (
        f"Nobody warns you about the {fruit_word} shift. "
        f"The {fruit_word} said one thing and broke the rule. "
        "Watch the last line before you argue."
    )
    return StoryOutput(
        voice_script=script,
        subtitle_script=[],
        hook_line=hook,
        duration_seconds=22.0,
        content_category=category,
    )


class TestFruitLaneTitleCoherence(unittest.TestCase):
    """Every candidate for a fruit archetype must name that archetype's fruit."""

    def test_fruit_pattern_bank_matches_constraints(self):
        self.assertEqual(
            FRUIT_ARCHETYPES,
            ["Apple Gym", "Banana HR", "Grapes Union", "Lemon Weather",
             "Orange DMV", "Pineapple Bouncer"],
        )

    def test_each_fruit_archetype_names_its_fruit_in_every_candidate(self):
        for archetype in FRUIT_ARCHETYPES:
            with self.subTest(archetype=archetype):
                fruit = FRUIT_ARCHETYPE_FRUITS[archetype]
                candidates = mg._build_title_candidates(_story(fruit), archetype)
                self.assertTrue(candidates)
                for candidate in candidates:
                    self.assertIn(
                        fruit,
                        fruits_mentioned(candidate),
                        f"{archetype}: candidate lost its fruit: {candidate!r}",
                    )

    def test_fruit_candidates_never_exceed_the_short_cap(self):
        fruit_word = FRUIT_ARCHETYPE_FRUITS["Banana HR"]
        candidates = mg._build_title_candidates(_story(fruit_word), "Banana HR")
        for candidate in candidates:
            self.assertLessEqual(len(candidate), mg.FRUIT_TITLE_MAX_LEN)

    def test_every_fruit_candidate_names_only_its_own_fruit(self):
        # content QA also rejects "mentions other fruit", so a candidate must
        # not smuggle in a second lane fruit while carrying its own.
        for archetype in FRUIT_ARCHETYPES:
            with self.subTest(archetype=archetype):
                fruit = FRUIT_ARCHETYPE_FRUITS[archetype]
                candidates = mg._build_title_candidates(_story(fruit), archetype)
                for candidate in candidates:
                    self.assertEqual(
                        fruits_mentioned(candidate),
                        {fruit},
                        f"{archetype}: candidate is not single-fruit: {candidate!r}",
                    )

    def test_hook_missing_fruit_is_repaired_not_dropped(self):
        candidates = mg._build_title_candidates(
            _story("pineapple", hook="They erased the picture but not this error"),
            "Pineapple Bouncer",
        )
        self.assertTrue(candidates)
        for candidate in candidates:
            self.assertIn("pineapple", fruits_mentioned(candidate))

    def test_llm_title_without_fruit_is_repaired(self):
        story = _story("pineapple")
        with patch(
            "core.gemini_client.generate_gemini_text",
            return_value=(
                "TITLE: They Erased the Picture But I Found the Slide\n"
                "DESCRIPTION:\nline one\nline two\nline three\n"
                "HASHTAGS: #shorts #storytime #pineapple"
            ),
        ), patch("core.model_config.GEMINI_MODEL", "stub-model"):
            metadata = mg.generate_metadata_with_llm(story, "Pineapple Bouncer")
        self.assertIn("pineapple", fruits_mentioned(metadata.title))

    def test_llm_title_with_fruit_passes_through(self):
        story = _story("lemon")
        with patch(
            "core.gemini_client.generate_gemini_text",
            return_value=(
                "TITLE: The Lemon Knew Too Much\n"
                "DESCRIPTION:\nline one\nline two\nline three\n"
                "HASHTAGS: #shorts #storytime #lemon"
            ),
        ), patch("core.model_config.GEMINI_MODEL", "stub-model"):
            metadata = mg.generate_metadata_with_llm(story, "Lemon Weather")
        self.assertEqual(metadata.title, "The Lemon Knew Too Much")

    def test_llm_unrepairable_title_falls_back_to_compliant_candidate(self):
        # A provider reply with no TITLE section at all: the pipeline must
        # still land on a candidate that names the fruit.
        story = _story("grapes")
        with patch(
            "core.gemini_client.generate_gemini_text",
            return_value=(
                "DESCRIPTION:\nline one\nline two\nline three\n"
                "HASHTAGS: #shorts #storytime"
            ),
        ), patch("core.model_config.GEMINI_MODEL", "stub-model"):
            metadata = mg.generate_metadata_with_llm(story, "Grapes Union")
        self.assertIn("grapes", fruits_mentioned(metadata.title))

    def test_llm_title_naming_a_foreign_fruit_is_replaced(self):
        # "Pineapple" for an Apple archetype would pass a naive presence check
        # but content QA flags the other fruit, so it must not survive.
        story = _story("apple")
        with patch(
            "core.gemini_client.generate_gemini_text",
            return_value=(
                "TITLE: The Pineapple Never Blinks At Dawn\n"
                "DESCRIPTION:\nline one\nline two\nline three\n"
                "HASHTAGS: #shorts #storytime #apple"
            ),
        ), patch("core.model_config.GEMINI_MODEL", "stub-model"):
            metadata = mg.generate_metadata_with_llm(story, "Apple Gym")
        self.assertEqual(fruits_mentioned(metadata.title), {"apple"})

    def test_llm_title_with_own_and_foreign_fruit_is_replaced(self):
        story = _story("apple")
        with patch(
            "core.gemini_client.generate_gemini_text",
            return_value=(
                "TITLE: The Apple Watches The Pineapple\n"
                "DESCRIPTION:\nline one\nline two\nline three\n"
                "HASHTAGS: #shorts #storytime #apple"
            ),
        ), patch("core.model_config.GEMINI_MODEL", "stub-model"):
            metadata = mg.generate_metadata_with_llm(story, "Apple Gym")
        self.assertEqual(fruits_mentioned(metadata.title), {"apple"})


class TestTitleSanitization(unittest.TestCase):
    """Titles stay <=60 chars, cut at word boundaries, clean of shouting/emoji."""

    def test_truncate_title_cuts_on_word_boundary_without_junk(self):
        long_title = (
            "The Pineapple Bouncer Saw Everything In The Building "
            "That Night And Lied About It"
        )
        out = mg._truncate_title(long_title)
        self.assertLessEqual(len(out), 60)
        words = long_title.split()
        self.assertIn(out, {" ".join(words[:i]) for i in range(1, len(words) + 1)})
        self.assertFalse(re.search(r"[,.;:!?\u2026-]$", out))

    def test_truncate_title_never_exceeds_cap_even_on_one_token(self):
        out = mg._truncate_title("Supercalifragilisticexpialidocious" * 3)
        self.assertLessEqual(len(out), 60)
        self.assertTrue(out)

    def test_sanitize_title_demotes_shouting_and_strips_emoji(self):
        # One shouted word is allowed (e.g. a leading POV:); a second is demoted.
        self.assertEqual(mg._sanitize_title("NOBODY SAW THIS RULE BREAK"), "NOBODY Saw This Rule Break")
        self.assertEqual(mg._sanitize_title("POV: you missed \U0001F631 it"), "POV: you missed it")

    def test_candidates_respect_the_60_char_cap(self):
        story = _story("", hook="The midnight shift hid one rule nobody wrote down")
        for archetype in ("Unsettling Mystery", "Apple Gym"):
            with self.subTest(archetype=archetype):
                for candidate in mg._build_title_candidates(story, archetype):
                    self.assertLessEqual(len(candidate), mg.TITLE_MAX_LEN)

    def test_at_least_eight_distinct_candidates(self):
        fruit = mg._build_title_candidates(_story("pineapple"), "Pineapple Bouncer")
        self.assertGreaterEqual(len(fruit), 8)
        self.assertEqual(len({c.lower() for c in fruit}), len(fruit))
        plain = mg._build_title_candidates(
            _story("", hook="The midnight shift hid one rule nobody wrote down"),
            "Unsettling Mystery",
        )
        self.assertGreaterEqual(len(plain), 8)
        self.assertEqual(len({c.lower() for c in plain}), len(plain))


class TestHashtagRules(unittest.TestCase):
    """Exactly 8 clean tags, #shorts first, deterministic per video."""

    def test_template_tags_have_required_shape(self):
        meta = mg.generate_metadata(_story("pineapple"), "Pineapple Bouncer")
        tags = meta.tags
        self.assertEqual(len(tags), 8)
        self.assertEqual(tags[0], "shorts")
        self.assertEqual(len(set(tags)), len(tags))
        for tag in tags:
            self.assertRegex(tag, r"^[a-z0-9]+$")
        self.assertLessEqual(len(set(tags) & {"fyp", "viral", "foryou"}), 1)
        niche = set(mg.TAGS_BY_ARCHETYPE["Pineapple Bouncer"])
        self.assertGreaterEqual(len(set(tags) & niche), 2)

    def test_description_shows_exactly_three_hashtags_with_shorts(self):
        meta = mg.generate_metadata(_story("pineapple"), "Pineapple Bouncer")
        shown = re.findall(r"#\w+", meta.description)
        self.assertEqual(len(shown), 3)
        self.assertEqual(shown, [f"#{t}" for t in meta.tags[:3]])
        self.assertIn("#shorts", shown)

    def test_description_is_summary_then_one_question_cta(self):
        meta = mg.generate_metadata(_story("lemon"), "Lemon Weather")
        lines = meta.description.splitlines()
        self.assertTrue(lines[0].strip())
        self.assertTrue(lines[1].strip().endswith("?"))
        self.assertEqual(lines[1].strip(), mg.COMMENT_CTA_LINES["mystery"])

    def test_banned_and_spammy_tags_are_capped(self):
        raw = ["#Shorts", "#fyp", "#viral", "#foryou", "#Storytime",
               "#storytime", "#PlotFlicks", "!!", "no spaces allowed"]
        tags = mg._build_hashtags("Unsettling Mystery", "mystery", "seed-title", extra_tags=tuple(raw))
        self.assertEqual(len(tags), 8)
        self.assertEqual(tags[0], "shorts")
        self.assertEqual(len(set(tags)), 8)
        self.assertLessEqual(len(set(tags) & {"fyp", "viral", "foryou"}), 1)

    def test_same_seed_text_yields_same_tags(self):
        a = mg._build_hashtags("Unsettling Mystery", "mystery", "same title")
        b = mg._build_hashtags("Unsettling Mystery", "mystery", "same title")
        self.assertEqual(a, b)

    def test_generate_metadata_is_reproducible_for_the_same_story(self):
        story = _story("pineapple")
        meta_a = mg.generate_metadata(story, "Pineapple Bouncer")
        meta_b = mg.generate_metadata(story, "Pineapple Bouncer")
        self.assertEqual(meta_a.title, meta_b.title)
        self.assertEqual(meta_a.tags, meta_b.tags)
        self.assertEqual(meta_a.description, meta_b.description)


class TestLLMParsing(unittest.TestCase):
    """LLM replies with markdown/numbering/quotes are parsed offline."""

    def _generate(self, reply, archetype):
        story = _story("", hook="The midnight rule broke everyone")
        with patch(
            "core.gemini_client.generate_gemini_text", return_value=reply,
        ), patch("core.model_config.GEMINI_MODEL", "stub-model"):
            return mg.generate_metadata_with_llm(story, archetype)

    def test_numbered_titles_pick_the_best_option(self):
        reply = (
            "TITLE:\n"
            '1. "Wait and see"\n'
            "2. Why did the rule fail at 0:12?\n"
            "DESCRIPTION:\n"
            "A midnight rule failed on camera.\n"
            "Would you have caught it?\n"
            "HASHTAGS: #shorts #storytime #midnight #mystery\n"
        )
        meta = self._generate(reply, "Unsettling Mystery")
        self.assertEqual(meta.title, "Why did the rule fail at 0:12?")
        self.assertEqual(len(meta.tags), 8)
        self.assertEqual(meta.tags[0], "shorts")

    def test_markdown_bullets_and_bold_are_parsed(self):
        reply = (
            '- **Title:** "Nobody Noticed The Door At 3AM"\n'
            "- **Description:** The door hid one impossible rule.\n"
            "- **Hashtags:** #shorts #storytime #hiddendoor #midnightrules\n"
        )
        meta = self._generate(reply, "Unsettling Mystery")
        self.assertEqual(meta.title, "Nobody Noticed The Door At 3AM")
        self.assertEqual(meta.tags[0], "shorts")

    def test_plain_title_header_with_quotes(self):
        reply = (
            'TITLE: "The Rule Was Never Real At Midnight"\n'
            "DESCRIPTION:\nOne impossible rule on camera.\n"
            "HASHTAGS: #shorts #storytime #mystery #surrealanimation\n"
        )
        meta = self._generate(reply, "Unsettling Mystery")
        self.assertEqual(meta.title, "The Rule Was Never Real At Midnight")

    def test_llm_metadata_is_reproducible_for_the_same_reply(self):
        reply = (
            "TITLE:\n1. Why did the rule fail at 0:12?\n"
            "DESCRIPTION:\nA midnight rule failed on camera.\n"
            "HASHTAGS: #shorts #storytime #midnight #mystery\n"
        )
        a = self._generate(reply, "Unsettling Mystery")
        b = self._generate(reply, "Unsettling Mystery")
        self.assertEqual(a.title, b.title)
        self.assertEqual(a.tags, b.tags)
        self.assertEqual(a.description, b.description)


class TestNonFruitLaneUnchanged(unittest.TestCase):
    """The fruit rule must not leak into non-fruit archetypes."""

    def test_non_fruit_hook_without_fruit_word_survives_untouched(self):
        hook = "I was never the same after that hallway"
        story = _story("", hook=hook, script="The door opened and nobody left.")
        candidates = mg._build_title_candidates(story, "Creepy Personal Story")
        self.assertTrue(candidates)
        self.assertEqual(candidates[0], hook)
        # No fruit template leaked into the non-fruit lane.
        for candidate in candidates:
            self.assertEqual(fruits_mentioned(candidate), set())

    def test_fruit_helper_is_noop_for_non_fruit_archetype(self):
        candidates = ["Wait for the last 5 seconds", "This changes everything"]
        self.assertEqual(
            mg._enforce_fruit_titles(list(candidates), "Creepy Personal Story"),
            candidates,
        )


if __name__ == "__main__":
    unittest.main()

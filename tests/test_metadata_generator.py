"""Offline tests for metadata-generator title coherence.

Focus: the animated-fruit lane must never emit a title candidate that omits
its archetype's fruit noun (content QA's ``text_fruit_match`` rejects those
videos at a later stage, so the titles have to be fixed at the source).
"""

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

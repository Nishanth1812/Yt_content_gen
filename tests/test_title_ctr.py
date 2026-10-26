"""Tests for ``pipeline.title_ctr`` scoring/selection.

Besides the scorer's own contract, this file guards the coupling the fruit lane
depends on: the metadata generator feeds fruit-lane candidates through
``select_best_title``, so the *selected* title must still name the archetype's
fruit (content QA's ``text_fruit_match`` rejects anything else).
"""

import unittest

from core.constraints import FRUIT_ARCHETYPE_FRUITS, fruits_mentioned
from pipeline import metadata_generator as mg
from pipeline.story_generator import StoryOutput
from pipeline.title_ctr import (
    generate_ctr_optimized_titles,
    get_ctr_score,
    score_title,
    select_best_title,
)


def _story(fruit_word, category="surreal"):
    return StoryOutput(
        voice_script=(
            f"The {fruit_word} broke the rule and nobody stopped it. "
            f"Watch the {fruit_word} twice before you argue."
        ),
        subtitle_script=[],
        hook_line=f"The {fruit_word} runs this building now",
        duration_seconds=22.0,
        content_category=category,
    )


class TestScoreTitle(unittest.TestCase):
    def test_score_is_bounded_and_has_expected_keys(self):
        result = score_title("Nobody warned me about this", "mystery")
        self.assertGreaterEqual(result["score"], 0.0)
        self.assertLessEqual(result["score"], 100.0)
        for key in (
            "score", "strong_hook_words", "word_count", "is_question",
            "has_number", "curiosity_gap", "emotional_triggers", "category",
            "recommendations",
        ):
            self.assertIn(key, result)

    def test_empty_title_scores_zero(self):
        self.assertEqual(score_title("   ", "mystery")["score"], 0)

    def test_question_and_number_raise_the_score(self):
        plain = score_title("Nobody warned me about mist", "mystery")["score"]
        boosted = score_title("Why did this trap fail at 0:12?", "mystery")["score"]
        self.assertGreater(boosted, plain)

    def test_get_ctr_score_matches_score_title(self):
        title = "The last line changes everything"
        self.assertEqual(
            get_ctr_score(title, "mystery"),
            score_title(title, "mystery")["score"],
        )


class TestSelectBestTitle(unittest.TestCase):
    def test_returns_member_of_the_input_list(self):
        titles = ["Part 1 of the story", "I lied about my terminal illness"]
        best_title, score_data = select_best_title(titles, "mystery")
        self.assertIn(best_title, titles)
        self.assertIn("score", score_data)

    def test_empty_input_falls_back_to_default(self):
        best_title, score_data = select_best_title([], "mystery")
        self.assertEqual(best_title, "Watch this twice")
        self.assertIn("score", score_data)

    def test_single_candidate_is_returned_verbatim(self):
        best_title, _ = select_best_title(["Only one title"], "mystery")
        self.assertEqual(best_title, "Only one title")


class TestGenerateCtrOptimizedTitles(unittest.TestCase):
    def test_shape_and_best_title_membership(self):
        result = generate_ctr_optimized_titles(
            "I lied about my terminal illness", "mystery"
        )
        self.assertIn("best_title", result)
        self.assertIn("all_titles", result)
        self.assertIn("recommendations", result)
        self.assertTrue(result["all_titles"])

    def test_empty_hook_still_returns_a_usable_title(self):
        result = generate_ctr_optimized_titles("", "mystery")
        self.assertTrue(result["best_title"])
        self.assertTrue(result["all_titles"])


class TestFruitLaneSelectionKeepsTheFruit(unittest.TestCase):
    """The title picked from fruit-lane candidates must stay single-fruit."""

    def test_selected_title_names_only_its_archetype_fruit(self):
        for archetype, fruit in FRUIT_ARCHETYPE_FRUITS.items():
            with self.subTest(archetype=archetype):
                candidates = mg._build_title_candidates(_story(fruit), archetype)
                self.assertTrue(candidates)
                best_title, _ = select_best_title(candidates, "surreal")
                self.assertEqual(
                    fruits_mentioned(best_title),
                    {fruit},
                    f"{archetype}: selected a non-coherent title: {best_title!r}",
                )

    def test_generate_metadata_title_names_only_its_archetype_fruit(self):
        for archetype, fruit in FRUIT_ARCHETYPE_FRUITS.items():
            with self.subTest(archetype=archetype):
                metadata = mg.generate_metadata(_story(fruit), archetype)
                self.assertEqual(
                    fruits_mentioned(metadata.title),
                    {fruit},
                    f"{archetype}: metadata title is not coherent: {metadata.title!r}",
                )


if __name__ == "__main__":
    unittest.main()

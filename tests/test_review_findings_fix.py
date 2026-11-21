"""Focused regressions for four independent story-review findings.

1. Apostrophes in contractions/possessives are not quoted dialogue.
2. A legacy story-engine candidate lets the documented ``constraints.trend_topic``
   fallback apply, while a candidate with its own topic still wins.
3. Obvious platform promotion ("follow me on Instagram") is banned without
   banning ordinary noir dialogue ("Follow me," she said).
4. A standalone "The end." is banned even when a closing quote/bracket follows,
   while "the end of the hall" stays valid.

No network, no paid calls, no uploads: everything here is lexical or uses the
real deterministic helpers with injected candidate objects.
"""

from __future__ import annotations

import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest import mock

import run_pipeline
import tests.test_story_engine as story_tests
from core.archetypes import ARCHETYPES
from core.constraints import CONSTRAINTS, banned_element_present
from pipeline import story_engine
from pipeline.quality_validator import validate_story_content
from pipeline.sideplot_story_workflow import (
    StoryRequest,
    fallback_draft,
    review_notes,
    validate_draft,
)
from pipeline.story_engine import (
    QualityResult,
    StoryCandidate,
    contract_to_story_output,
    validate_contract,
)


ARCHETYPE = ARCHETYPES[0]


def _constraints_with_topic(topic: str) -> SimpleNamespace:
    """Real constraint values plus the legacy, optional trend_topic field."""
    return SimpleNamespace(**vars(CONSTRAINTS), trend_topic=topic)


def _final_line(text: str):
    beats = list(story_tests._beats())
    beats[-1] = replace(beats[-1], text=text)
    return story_tests._rendered(tuple(beats))


class DialogueQuoteFindingTests(unittest.TestCase):
    """Finding 1: contractions/possessives must not look like quoted dialogue."""

    def test_contractions_and_possessives_produce_no_dialogue(self) -> None:
        narration = "I couldn't believe the manager's note. It's a fake, he said."
        self.assertEqual(story_engine._dialogue_tag_stats(narration), (0, 0))

    def test_contraction_inside_real_single_quoted_dialogue_is_one_span(self) -> None:
        narration = (
            "The keeper said, 'I couldn't do it,' and the manager's shadow nodded."
        )
        self.assertEqual(story_engine._dialogue_tag_stats(narration), (1, 1))

    def test_repeated_speaker_attribution_still_tags_every_quote(self) -> None:
        narration = "The keeper said, 'One,' the clerk said, 'Two,' and I said, 'Three.'"
        self.assertEqual(story_engine._dialogue_tag_stats(narration), (3, 3))
        result = validate_contract(_final_line(narration))
        self.assertTrue(result.passed, result.errors)
        self.assertFalse(any("speaker tags" in w for w in result.warnings))

    def test_multiline_single_quoted_dialogue_stays_one_span(self) -> None:
        narration = "The keeper said, 'I couldn't go\ninto the hall,' and left."
        self.assertEqual(story_engine._dialogue_tag_stats(narration), (1, 1))

    def test_straight_and_curly_double_quotes_are_still_counted(self) -> None:
        narration = (
            'The keeper said, "It\'s fine," and the manager said, '
            "\u201cI couldn't care less.\u201d"
        )
        self.assertEqual(story_engine._dialogue_tag_stats(narration), (2, 2))

    def test_sideplot_craft_advisory_ignores_apostrophes(self) -> None:
        request = StoryRequest(topic="the lighthouse keeper", genre="mystery").normalized()
        draft = fallback_draft(request)
        draft["narration"] = "I couldn't believe the manager's note. It's a fake."
        self.assertFalse(any("speaker tags" in n for n in review_notes(draft, request)))

    def test_sideplot_craft_advisory_still_counts_real_dialogue(self) -> None:
        request = StoryRequest(topic="the lighthouse keeper", genre="mystery").normalized()
        draft = fallback_draft(request)
        lines = draft["narration"].splitlines()

        # A contraction inside a real quote must not hide the quote: with no
        # tag the advisory still fires.
        lines[2] = "'I couldn't do it,'"
        draft["narration"] = "\n".join(lines)
        self.assertTrue(any("speaker tags" in n for n in review_notes(draft, request)))

        # ...and the quote is correctly excused once it has a speaker tag.
        lines[2] = "'I couldn't do it,' the keeper said."
        draft["narration"] = "\n".join(lines)
        self.assertFalse(any("speaker tags" in n for n in review_notes(draft, request)))

    def test_sideplot_advisory_three_repeated_said_tags_do_not_warn(self) -> None:
        """Three properly attributed quotes must not trip the advisory.

        The old code counted *distinct* attribution words, so three "said" tags
        looked like one tag for three quotes and produced a false warning.
        """
        request = StoryRequest(topic="the lighthouse keeper", genre="mystery").normalized()
        draft = fallback_draft(request)
        draft["narration"] = (
            "The keeper said, 'One,' the clerk said, 'Two,' and I said, 'Three.'"
        )
        self.assertFalse(any("speaker tags" in n for n in review_notes(draft, request)))

    def test_sideplot_advisory_untagged_quotes_still_warn(self) -> None:
        """Genuinely untagged quotes must still produce the advisory."""
        request = StoryRequest(topic="the lighthouse keeper", genre="mystery").normalized()
        draft = fallback_draft(request)
        draft["narration"] = "'One,' 'Two,' and 'Three.'"
        self.assertTrue(any("speaker tags" in n for n in review_notes(draft, request)))


class TrendFallbackFindingTests(unittest.TestCase):
    """Finding 2: legacy candidates must reach the constraints fallback."""

    def _stories_for(self, trends: str) -> list:
        constraints = _constraints_with_topic("office signage")
        candidate = StoryCandidate(
            contract=story_tests._contract(),
            score=80.0,
            quality=QualityResult(True, (), ()),
            trend=trends,
        )
        with mock.patch.object(
            story_engine, "generate_candidates", return_value=[candidate]
        ):
            stories, rejected = run_pipeline.generate_story_engine_candidates(
                ARCHETYPE, constraints, [], count=1, provider="fake"
            )
        self.assertEqual(rejected, [])
        return stories

    def test_legacy_candidate_uses_constraint_topic(self) -> None:
        # StoryCandidate defaults .trend to ""; the real helper must turn that
        # into None so contract_to_story_output applies the documented fallback.
        stories = self._stories_for("")
        self.assertEqual(len(stories), 1)
        self.assertEqual(stories[0].trend_topic, "office signage")

    def test_candidate_with_its_own_topic_wins(self) -> None:
        stories = self._stories_for("Midnight elevator")
        self.assertEqual(stories[0].trend_topic, "Midnight elevator")

    def test_direct_helper_semantics_for_empty_vs_missing_topic(self) -> None:
        constraints = _constraints_with_topic("office signage")
        fallback = contract_to_story_output(
            story_tests._contract(), ARCHETYPE, constraints, trend_topic=None
        )
        explicit = contract_to_story_output(
            story_tests._contract(), ARCHETYPE, constraints, trend_topic=""
        )
        self.assertEqual(fallback.trend_topic, "office signage")
        self.assertEqual(explicit.trend_topic, "")


class PlatformPromoFindingTests(unittest.TestCase):
    """Finding 3: obvious platform asks are banned, noir dialogue is not."""

    def test_platform_follows_are_banned_phrases(self) -> None:
        for phrase in (
            "Follow me on Instagram for more.",
            "follow my TikTok for updates.",
            "Find me on YouTube after the shift.",
            "Follow me on my Instagram for more.",
        ):
            with self.subTest(phrase=phrase):
                result = validate_contract(_final_line(phrase))
                self.assertFalse(result.passed)
                self.assertTrue(any("banned phrase" in e for e in result.errors))

    def test_noir_follow_me_dialogue_is_still_valid(self) -> None:
        result = validate_contract(
            _final_line("Follow me, he whispered, and the manager's door closed.")
        )
        self.assertTrue(result.passed, result.errors)

    def test_sideplot_flags_platform_promo_but_not_dialogue(self) -> None:
        request = StoryRequest(topic="the lighthouse keeper", genre="mystery").normalized()
        promo = fallback_draft(request)
        promo["payoff"] = "Follow me on Instagram for more stories."
        self.assertTrue(any("call to action" in p.lower() for p in validate_draft(promo, request)))

        dialogue = fallback_draft(request)
        dialogue["payoff"] = "Follow me, she whispered, and the lights went out."
        self.assertFalse(
            any("call to action" in p.lower() for p in validate_draft(dialogue, request))
        )


class StandaloneTheEndFindingTests(unittest.TestCase):
    """Finding 4: a wrapped "The end." is an outro; "of the hall" is not."""

    def test_wrapped_outro_is_banned_in_both_gates(self) -> None:
        for ending in ("The end.", "'The end.'", '"The end."', "[The end.]"):
            with self.subTest(ending=ending):
                narration = f"He leaned in, {ending}"
                self.assertTrue(banned_element_present(narration, "the end"))

                contract = _final_line(narration)
                engine = validate_contract(contract)
                self.assertFalse(engine.passed)
                self.assertTrue(any("banned phrase" in e for e in engine.errors))

                story = contract_to_story_output(contract, ARCHETYPE, CONSTRAINTS)
                content = validate_story_content(story, CONSTRAINTS)
                self.assertFalse(content.passed)
                self.assertIn("banned", content.reason.lower())

    def test_ordinary_narration_still_passes_both_gates(self) -> None:
        for narration in (
            "I found the badge at the end of the hall.",
            "We reached the end.",
        ):
            with self.subTest(narration=narration):
                self.assertFalse(banned_element_present(narration, "the end"))
                contract = _final_line(narration)
                self.assertTrue(validate_contract(contract).passed)
                story = contract_to_story_output(contract, ARCHETYPE, CONSTRAINTS)
                self.assertTrue(validate_story_content(story, CONSTRAINTS).passed)


if __name__ == "__main__":
    unittest.main()

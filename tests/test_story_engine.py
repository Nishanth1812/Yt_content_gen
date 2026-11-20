"""Offline tests for the retention-driven story engine."""

from __future__ import annotations

import json
import re
import unittest
from dataclasses import replace
from unittest import mock

from core.archetypes import ARCHETYPES
from pipeline import story_engine
from pipeline.story_engine import (
    BEAT_ROLES,
    HOOK_TYPES,
    StoryBeat,
    StoryContract,
    build_candidate_plan,
    build_story_prompt,
    generate_candidates,
    parse_contract,
    score_contract,
    validate_contract,
)


ARCHETYPE = ARCHETYPES[0]


def _beats() -> tuple[StoryBeat, ...]:
    return (
        StoryBeat(
            role="hook",
            text="I, the banana, approved a shift that never existed.",
            visual_direction="Tight on a banana holding a clipboard.",
            target_seconds=1.0,
        ),
        StoryBeat(
            role="promise",
            text="By 9:15 the manager made me sign for it.",
            visual_direction="Clock hits 9:15 above the desk.",
            target_seconds=4.0,
        ),
        StoryBeat(
            role="escalation",
            text="He slid a second clipboard across the desk, already stamped.",
            visual_direction="Clipboard slides into frame, stamp wet.",
            target_seconds=8.0,
        ),
        StoryBeat(
            role="turn",
            text="The signature on page two was mine, dated 2019.",
            visual_direction="Close-up on the signature and the date.",
            target_seconds=12.0,
        ),
        StoryBeat(
            role="payoff",
            text="I had quit that job six years before I started.",
            visual_direction="Banana looks up, office lights die.",
            target_seconds=17.0,
        ),
        StoryBeat(
            role="reframe",
            text="So who keeps approving my shifts?",
            visual_direction="Wide shot of the empty office.",
            target_seconds=21.0,
        ),
    )


def _narration(beats: tuple[StoryBeat, ...]) -> str:
    return " ".join(beat.text for beat in beats)


def _contract() -> StoryContract:
    beats = _beats()
    return StoryContract(
        concept="A banana HR manager discovers he has been approving his own shifts from a job he quit.",
        hook="I approved a shift that never existed.",
        hook_type="confession",
        beats=beats,
        narration=_narration(beats),
        audience_promise="You will never trust an office signature again.",
        comment_prompt="Would you sign it or walk out?",
        loop_trigger="The last line turns the first line into a lie on rewatch.",
        send_trigger="For anyone who has covered a shift that never existed.",
        on_screen_hook="My shift never existed",
        visual_beats=(
            {"start": 0, "end": 3, "direction": "Banana at the desk, clipboard up."},
        ),
        audio_direction="Deadpan close-mic delivery over a low synth bed.",
        self_critique={
            "novelty": 8,
            "retention_risk": "The turn may land a beat late.",
            "claim_risk": "none",
        },
    )


def _rendered(beats: tuple[StoryBeat, ...], base: StoryContract | None = None) -> StoryContract:
    """Rebuild the contract around new beats, keeping narration coherent."""
    return replace(base or _contract(), beats=beats, narration=_narration(beats))


class PromptTests(unittest.TestCase):
    def setUp(self) -> None:
        self.prompt = build_story_prompt(
            ARCHETYPE, trend="banana layoffs", hook_type="confession"
        )

    def test_prompt_contains_beat_roles(self) -> None:
        for role in BEAT_ROLES:
            self.assertIn(role, self.prompt)
        self.assertIn("hook, promise, escalation, turn, payoff, reframe", self.prompt)

    def test_prompt_contains_hook_rules(self) -> None:
        self.assertIn("HOOK RULES", self.prompt)
        self.assertIn("3-6 words", self.prompt)
        self.assertIn("FIRST 3 SECONDS", self.prompt)

    def test_prompt_contains_banned_phrases(self) -> None:
        for phrase in (
            "in this video",
            "let me explain",
            "subscribe",
            "follow me",
            "like and share",
            "part 1",
            "link in bio",
        ):
            self.assertIn(phrase, self.prompt)

    def test_prompt_contains_json_shape_keys(self) -> None:
        for key in (
            "concept",
            "hook_type",
            "on_screen_hook",
            "audience_promise",
            "beats",
            "narration",
            "comment_prompt",
            "loop_trigger",
            "send_trigger",
            "visual_beats",
            "audio_direction",
            "self_critique",
        ):
            self.assertIn(f'"{key}"', self.prompt)

    def test_prompt_contains_word_budget(self) -> None:
        self.assertIn("WORD BUDGET", self.prompt)
        # 36 s * 2.2 wps = 79.2 -> 80 words, +/-15% -> 70-90.
        self.assertIn("80 words", self.prompt)
        self.assertIn("BETWEEN 70 AND 90 WORDS", self.prompt)
        self.assertIn("2.2 words per second", self.prompt)

    def test_prompt_separates_on_screen_hook(self) -> None:
        self.assertIn("ON-SCREEN HOOK", self.prompt)
        self.assertIn("SEPARATE from the spoken hook", self.prompt)
        self.assertIn("ON MUTE", self.prompt)

    def test_prompt_carries_assignment(self) -> None:
        self.assertIn("Hook type (MANDATORY): confession", self.prompt)
        self.assertIn("banana layoffs", self.prompt)

    def test_prompt_custom_word_budget_follows_target(self) -> None:
        prompt = build_story_prompt(ARCHETYPE, target_seconds=45.0)
        # 45 * 2.2 = 99 -> nearest 5 is 100.
        self.assertIn("100 words", prompt)

    def test_prompt_word_band_overrides_the_duration_budget(self) -> None:
        prompt = build_story_prompt(
            ARCHETYPE,
            target_seconds=18.0,
            words_per_second=3.3,
            word_band=(30, 60),
        )
        # The stated band is the constraint band: the pipeline's own content
        # gate enforces the same limit, so a wider slack would only move the
        # rejection to a later stage.
        self.assertIn("BETWEEN 30 AND 60 WORDS", prompt)
        self.assertNotIn("BETWEEN 70 AND 90 WORDS", prompt)

    def test_prompt_uses_the_measured_delivery_rate(self) -> None:
        prompt = build_story_prompt(
            ARCHETYPE, target_seconds=18.0, words_per_second=3.3
        )
        self.assertIn("3.3 words per second", prompt)


class CandidatePlanTests(unittest.TestCase):
    def test_three_candidates_get_distinct_hooks_and_trends(self) -> None:
        plans = build_candidate_plan(["alpha", "beta", "gamma"], 3)
        self.assertEqual(len(plans), 3)
        self.assertEqual(len({plan["hook_type"] for plan in plans}), 3)
        self.assertEqual(len({plan["trend"] for plan in plans}), 3)
        self.assertTrue(all(plan["hook_type"] in HOOK_TYPES for plan in plans))

    def test_count_five_keeps_first_three_hooks_distinct(self) -> None:
        hooks = ("open_loop", "question", "confession")
        plans = build_candidate_plan([], 5, hook_types=hooks)
        first_three = [plan["hook_type"] for plan in plans[:3]]
        self.assertEqual(len(set(first_three)), 3)
        self.assertEqual(len(plans), 5)
        self.assertTrue(all(plan["trend"] == "" for plan in plans))

    def test_zero_or_negative_count(self) -> None:
        self.assertEqual(build_candidate_plan(["a"], 0), [])
        self.assertEqual(build_candidate_plan(["a"], -4), [])


class ParseContractTests(unittest.TestCase):
    def setUp(self) -> None:
        self.raw = json.dumps(_contract().to_dict())

    def test_fenced_payload(self) -> None:
        contract = parse_contract(f"```json\n{self.raw}\n```")
        self.assertIsNotNone(contract)
        self.assertEqual(contract.concept, _contract().concept)

    def test_payload_with_leading_prose(self) -> None:
        contract = parse_contract(f"Sure, here is the story package:\n{self.raw}\nEnjoy.")
        self.assertIsNotNone(contract)
        self.assertEqual(contract.narration, _contract().narration)

    def test_garbage_returns_none(self) -> None:
        self.assertIsNone(parse_contract("this is not json at all"))
        self.assertIsNone(parse_contract(""))
        self.assertIsNone(parse_contract("{broken: [json"))
        self.assertIsNone(parse_contract("[1, 2, 3]"))


class RoundTripTests(unittest.TestCase):
    def test_contract_round_trips(self) -> None:
        contract = _contract()
        payload = contract.to_dict()
        rebuilt = StoryContract.from_dict(payload)
        self.assertEqual(rebuilt, contract)
        self.assertEqual(rebuilt.to_dict(), payload)

    def test_from_dict_tolerates_missing_optional_fields(self) -> None:
        minimal = StoryContract.from_dict(
            {"concept": "x", "hook": "y", "hook_type": "question", "beats": []}
        )
        self.assertIsNotNone(minimal)
        assert minimal is not None
        self.assertEqual(minimal.narration, "")
        self.assertEqual(minimal.visual_beats, ())
        self.assertEqual(minimal.self_critique, {})

    def test_from_dict_rejects_non_mapping(self) -> None:
        self.assertIsNone(StoryContract.from_dict(["nope"]))
        self.assertIsNone(StoryContract.from_dict("nope"))


class ValidateContractTests(unittest.TestCase):
    def test_accepts_valid_contract(self) -> None:
        result = validate_contract(_contract())
        self.assertTrue(result.passed, msg=result.errors)
        self.assertEqual(result.errors, ())
        self.assertIn("word_count", result.metrics)

    def test_rejects_empty_hook(self) -> None:
        result = validate_contract(replace(_contract(), hook=""))
        self.assertFalse(result.passed)
        self.assertTrue(any("hook is required" in error for error in result.errors))

    def test_rejects_long_hook(self) -> None:
        hook = "one two three four five six seven eight nine ten eleven twelve"
        result = validate_contract(replace(_contract(), hook=hook))
        self.assertFalse(result.passed)
        self.assertTrue(any("12 words" in error for error in result.errors))

    def test_rejects_bad_hook_type(self) -> None:
        result = validate_contract(replace(_contract(), hook_type="vibes"))
        self.assertFalse(result.passed)
        self.assertTrue(any("hook_type" in error for error in result.errors))

    def test_rejects_missing_payoff(self) -> None:
        beats = tuple(beat for beat in _beats() if beat.role != "payoff")
        result = validate_contract(_rendered(beats))
        self.assertFalse(result.passed)
        self.assertTrue(any("payoff" in error for error in result.errors))

    def test_rejects_narration_drift(self) -> None:
        result = validate_contract(
            replace(_contract(), narration="A completely different spoken script.")
        )
        self.assertFalse(result.passed)
        self.assertTrue(any("narration does not match" in error for error in result.errors))

    def test_rejects_banned_phrase(self) -> None:
        beats = list(_beats())
        beats[-1] = replace(beats[-1], text="So subscribe before the shift ends.")
        result = validate_contract(_rendered(tuple(beats)))
        self.assertFalse(result.passed)
        self.assertTrue(any("banned phrase" in error for error in result.errors))

    def test_rejects_emoji(self) -> None:
        beats = list(_beats())
        beats[-1] = replace(beats[-1], text="So who keeps approving my shifts? \U0001f525")
        result = validate_contract(_rendered(tuple(beats)))
        self.assertFalse(result.passed)
        self.assertTrue(any("emoji" in error for error in result.errors))

    def test_rejects_bracket_stage_direction(self) -> None:
        beats = list(_beats())
        beats[1] = replace(beats[1], text="[door slams] By 9:15 the manager made me sign for it.")
        result = validate_contract(_rendered(tuple(beats)))
        self.assertFalse(result.passed)
        self.assertTrue(any("stage direction" in error for error in result.errors))

    def test_rejects_missing_comment_prompt(self) -> None:
        result = validate_contract(replace(_contract(), comment_prompt=""))
        self.assertFalse(result.passed)
        self.assertTrue(any("comment_prompt is required" in error for error in result.errors))

    def test_rejects_type_yes_comment(self) -> None:
        result = validate_contract(
            replace(_contract(), comment_prompt="Type YES if you agree?")
        )
        self.assertFalse(result.passed)
        self.assertTrue(any("engagement bait" in error for error in result.errors))

    def test_rejects_high_claim_risk(self) -> None:
        result = validate_contract(
            replace(
                _contract(),
                self_critique={"novelty": 7, "retention_risk": "x", "claim_risk": "high"},
            )
        )
        self.assertFalse(result.passed)
        self.assertTrue(any("claim_risk" in error for error in result.errors))

    def test_missing_visual_beats_is_a_warning_not_an_error(self) -> None:
        result = validate_contract(replace(_contract(), visual_beats=()))
        self.assertTrue(result.passed, msg=result.errors)
        self.assertTrue(any("visual_beats" in warning for warning in result.warnings))

    def test_missing_rehook_is_a_warning(self) -> None:
        # Same word count, but no 'turn' and no 'escalation' beat at all.
        beats = tuple(
            replace(beat, role="promise")
            if beat.role in {"turn", "escalation"}
            else beat
            for beat in _beats()
        )
        result = validate_contract(_rendered(beats))
        self.assertTrue(result.passed, msg=result.errors)
        self.assertTrue(any("re-hook" in warning for warning in result.warnings))

    def test_word_band_uses_constraints(self) -> None:
        from core.constraints import ContentConstraints

        tight = ContentConstraints(min_word_count=90, max_word_count=120)
        result = validate_contract(_contract(), tight)
        self.assertFalse(result.passed)
        self.assertTrue(any("expected 90-120" in error for error in result.errors))


class ScoreContractTests(unittest.TestCase):
    def test_empty_contract_scores_zero(self) -> None:
        self.assertEqual(score_contract(StoryContract()), 0.0)

    def test_good_contract_beats_weak_contract(self) -> None:
        weak_beats = (
            StoryBeat(
                role="hook",
                text="It happened.",
                visual_direction="A wall.",
                target_seconds=1.0,
            ),
            StoryBeat(
                role="payoff",
                text="Then more stuff happened.",
                visual_direction="The same wall.",
                target_seconds=3.0,
            ),
        )
        weak = StoryContract(
            concept="stuff",
            hook="It happened.",
            hook_type="question",
            beats=weak_beats,
            narration=_narration(weak_beats),
        )
        good_score = score_contract(_contract())
        weak_score = score_contract(weak)
        self.assertGreater(good_score, weak_score)
        self.assertLessEqual(good_score, 100.0)
        self.assertGreaterEqual(good_score, 60.0)

    def test_scoring_is_deterministic(self) -> None:
        contract = _contract()
        self.assertEqual(score_contract(contract), score_contract(contract))


class EstimatedDurationTests(unittest.TestCase):
    def test_matches_word_rate(self) -> None:
        contract = _contract()
        expected = contract.total_words() / 2.2
        self.assertGreater(contract.total_words(), 0)
        self.assertAlmostEqual(
            contract.estimated_duration(), expected, delta=expected * 0.10
        )

    def test_zero_rate_is_safe(self) -> None:
        self.assertEqual(_contract().estimated_duration(0.0), 0.0)


    def test_fruit_lane_story_must_name_its_character(self) -> None:
        from core.archetypes import ARCHETYPES

        banana = next(a for a in ARCHETYPES if a.name == "Banana HR")
        result = validate_contract(_contract(), None, banana.name)
        self.assertTrue(result.passed, result.errors)
        self.assertTrue(
            any("banana" in error for error in result.errors) is False, result.errors
        )

    def test_fruit_lane_story_without_the_character_is_rejected(self) -> None:
        from core.archetypes import ARCHETYPES

        banana = next(a for a in ARCHETYPES if a.name == "Banana HR")
        beats = tuple(
            b.__class__(
                role=b.role,
                text=b.text.replace("banana", "manager"),
                visual_direction=b.visual_direction,
                target_seconds=b.target_seconds,
            )
            for b in _beats()
        )
        broken = _rendered(beats)
        result = validate_contract(broken, None, banana.name)
        self.assertFalse(result.passed)
        self.assertTrue(any("banana" in error for error in result.errors), result.errors)

    def test_a_named_object_counts_as_a_concrete_detail(self) -> None:
        # A digit or a quote is not the only way to be concrete.
        beats = tuple(
            b.__class__(
                role=b.role,
                text=b.text.replace("9:15", "the projector"),
                visual_direction=b.visual_direction,
                target_seconds=b.target_seconds,
            )
            for b in _beats()
        )
        result = validate_contract(_rendered(beats), None)
        self.assertFalse(
            any("concrete detail" in error for error in result.errors),
            result.errors,
        )


class GenerateCandidatesTests(unittest.TestCase):
    def setUp(self) -> None:
        story_engine._STORY_CACHE.clear()
        story_engine._SEEN_CONCEPTS.clear()
        self.raw = json.dumps(_contract().to_dict())

    def test_one_call_per_candidate(self) -> None:
        with mock.patch.object(
            story_engine, "generate_gemini_text", return_value=self.raw
        ) as fake:
            candidates = generate_candidates(
                ARCHETYPE, trends=["alpha", "beta", "gamma"], count=3
            )
        self.assertEqual(len(candidates), 3)
        self.assertEqual(fake.call_count, 3)
        self.assertTrue(all(candidate.quality.passed for candidate in candidates))
        self.assertTrue(all(candidate.score > 0 for candidate in candidates))

    def test_multi_candidate_run_never_consults_the_cache(self) -> None:
        with mock.patch.object(
            story_engine, "generate_gemini_text", return_value=self.raw
        ), mock.patch.object(story_engine, "_read_cache") as cache_reader:
            candidates = generate_candidates(ARCHETYPE, count=3)
        self.assertEqual(len(candidates), 3)
        cache_reader.assert_not_called()

    def test_single_candidate_run_consults_the_cache(self) -> None:
        with mock.patch.object(
            story_engine, "generate_gemini_text", return_value=self.raw
        ), mock.patch.object(
            story_engine, "_read_cache", wraps=story_engine._read_cache
        ) as cache_reader:
            generate_candidates(ARCHETYPE, count=1)
        cache_reader.assert_called_once()

    def test_unparseable_candidate_is_absent_without_raising(self) -> None:
        with mock.patch.object(
            story_engine, "generate_gemini_text", return_value="not json at all"
        ) as fake:
            candidates = generate_candidates(ARCHETYPE, count=2)
        self.assertEqual(candidates, [])
        # One initial attempt plus one stricter retry per candidate.
        self.assertEqual(fake.call_count, 4)

    def test_failed_candidate_does_not_drop_the_next_one(self) -> None:
        with mock.patch.object(
            story_engine,
            "generate_gemini_text",
            side_effect=["garbage", "garbage", self.raw],
        ):
            candidates = generate_candidates(ARCHETYPE, count=2)
        self.assertEqual(len(candidates), 1)
        self.assertTrue(candidates[0].quality.passed)

    def test_router_exception_is_swallowed(self) -> None:
        with mock.patch.object(
            story_engine,
            "generate_gemini_text",
            side_effect=RuntimeError("providers down"),
        ):
            self.assertEqual(generate_candidates(ARCHETYPE, count=1), [])

    def test_used_concepts_are_passed_to_the_prompt(self) -> None:
        with mock.patch.object(
            story_engine, "generate_gemini_text", return_value=self.raw
        ) as fake:
            generate_candidates(
                ARCHETYPE,
                count=1,
                used_concepts=["the pineapple bouncer who lost his clipboard"],
            )
        prompt = fake.call_args.args[1]
        self.assertIn("the pineapple bouncer who lost his clipboard", prompt)
        self.assertIn("DO NOT reuse", prompt)

    def test_plan_assignment_restores_missing_hook_type(self) -> None:
        payload = _contract().to_dict()
        payload["hook_type"] = ""
        with mock.patch.object(
            story_engine, "generate_gemini_text", return_value=json.dumps(payload)
        ):
            candidates = generate_candidates(ARCHETYPE, count=1)
        self.assertEqual(len(candidates), 1)
        self.assertIn(candidates[0].contract.hook_type, HOOK_TYPES)


class ContractConversionTests(unittest.TestCase):
    """The bridge from the research contract to the pipeline's StoryOutput."""

    def setUp(self) -> None:
        from core.constraints import CONSTRAINTS

        self.constraints = CONSTRAINTS
        self.story = story_engine.contract_to_story_output(
            _contract(), ARCHETYPE, self.constraints
        )

    def test_blueprint_has_all_six_stages(self) -> None:
        blueprint = self.story.blueprint

        self.assertIsNotNone(blueprint)
        self.assertTrue(blueprint.is_complete())
        self.assertEqual(len(blueprint.to_stage_list()), 6)
        self.assertEqual(blueprint.archetype_name, ARCHETYPE.name)
        self.assertEqual(blueprint.content_category, ARCHETYPE.content_category)
        self.assertTrue(blueprint.concrete_detail)

    def test_one_performance_segment_per_beat(self) -> None:
        segments = self.story.performance_plan.segments

        self.assertEqual(len(segments), len(_contract().beats))
        self.assertEqual(
            [segment.text for segment in segments],
            [beat.text for beat in _contract().beats],
        )
        self.assertEqual([segment.segment_id for segment in segments][:2], ["segment_01", "segment_02"])

    def test_story_roles_are_mapped_to_production_roles(self) -> None:
        roles = [segment.beat_role for segment in self.story.performance_plan.segments]

        # promise -> setup, payoff -> reveal; hook/escalation/turn/reframe keep
        # their names because the performance plan knows them.
        self.assertEqual(roles[0], "hook")
        self.assertIn("setup", roles)
        self.assertIn("reveal", roles)
        self.assertNotIn("promise", roles)
        self.assertNotIn("payoff", roles)

    def test_duration_and_subtitles_are_proportional(self) -> None:
        expected = round(len(re.findall(r"\b[\w'-]+\b", self.story.voice_script)) / 2.2, 2)

        self.assertAlmostEqual(self.story.duration_seconds, expected, places=2)
        self.assertLessEqual(self.story.subtitle_script[0][2], 3.0)
        self.assertAlmostEqual(
            self.story.subtitle_script[-1][2], self.story.duration_seconds, places=2
        )
        for text, start, end in self.story.subtitle_script:
            self.assertTrue(text)
            self.assertLess(start, end)

    def test_visual_mode_follows_the_archetype(self) -> None:
        self.assertEqual(self.story.visual_mode, "animated_fruit")
        for beat in self.story.visual_beats:
            self.assertTrue(beat["direction"].strip())
        self.assertAlmostEqual(
            self.story.visual_beats[-1]["end"],
            self.story.duration_seconds,
            places=2,
        )

    def test_on_screen_hook_travels_with_the_story(self) -> None:
        self.assertEqual(
            getattr(self.story, "on_screen_hook", ""),
            _contract().on_screen_hook,
        )

    def test_trend_topic_comes_from_the_optional_constraint(self) -> None:
        self.assertEqual(self.story.trend_topic, "")

        from types import SimpleNamespace

        story = story_engine.contract_to_story_output(
            _contract(), ARCHETYPE, SimpleNamespace(trend_topic="office signage")
        )
        self.assertEqual(story.trend_topic, "office signage")

    def test_non_contract_input_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            story_engine.contract_to_story_output(None, ARCHETYPE, self.constraints)


class StoryCraftTests(unittest.TestCase):
    """Craft guidance and warnings must not turn creative choices into hard failures."""

    def test_prompt_carries_story_craft_rules(self) -> None:
        prompt = build_story_prompt(ARCHETYPE)
        for expected in (
            "STORY CRAFT", "payoff CLOSES", "narrator can read it aloud",
            "named before", "every account of", "purple prose",
        ):
            self.assertIn(expected, prompt)

    def test_question_payoff_is_a_warning_not_a_hard_failure(self) -> None:
        beats = list(_beats())
        beats[4] = replace(beats[4], text="But who keeps approving my shifts?")
        result = validate_contract(_rendered(tuple(beats)))
        self.assertTrue(result.passed, result.errors)
        self.assertTrue(any("payoff is a question" in warning for warning in result.warnings))

    def test_worn_phrase_is_a_warning_not_a_hard_failure(self) -> None:
        beats = list(_beats())
        beats[0] = replace(
            beats[0], text="Every account of the banana begins with an open door."
        )
        result = validate_contract(_rendered(tuple(beats)))
        self.assertTrue(result.passed, result.errors)
        self.assertTrue(any("worn phrase" in warning for warning in result.warnings))

    def test_unattributed_dialogue_is_a_warning(self) -> None:
        beats = list(_beats())
        beats[-1] = replace(beats[-1], text="The 'approved' shifts keep coming.")
        result = validate_contract(_rendered(tuple(beats)))
        self.assertTrue(result.passed, result.errors)
        self.assertTrue(any("speaker tags" in warning for warning in result.warnings))

    def test_tagged_dialogue_does_not_warn(self) -> None:
        beats = list(_beats())
        beats[-1] = replace(beats[-1], text="The keeper said, 'Approved,' again.")
        result = validate_contract(_rendered(tuple(beats)))
        self.assertFalse(any("speaker tags" in warning for warning in result.warnings))

    def test_earned_ending_scores_above_a_dangling_question(self) -> None:
        beats = list(_beats())
        beats[4] = replace(beats[4], text="But who keeps approving my shifts?")
        dangling = _rendered(tuple(beats))
        self.assertGreater(score_contract(_contract()), score_contract(dangling))


class ReviewFindingRegressionTests(unittest.TestCase):
    """The independent-review findings, pinned against regression."""

    def setUp(self) -> None:
        story_engine._STORY_CACHE.clear()
        story_engine._SEEN_CONCEPTS.clear()

    @staticmethod
    def _three_said_quotes() -> StoryContract:
        beats = list(_beats())
        beats[-1] = replace(
            beats[-1],
            text="The keeper said, 'One,' the clerk said, 'Two,' and I said, 'Three.'",
        )
        return _rendered(tuple(beats))

    def test_score_dimensions_fill_the_zero_to_one_hundred_scale(self) -> None:
        self.assertEqual(sum(story_engine.SCORE_MAXIMA.values()), 100.0)
        self.assertLessEqual(score_contract(_contract()), 100.0)

    def test_distinct_tag_words_do_not_hide_repeated_said(self) -> None:
        contract = self._three_said_quotes()
        # Three quotes, one tag word repeated three times: the old code counted
        # distinct words (one) and both warned and docked the craft score.
        self.assertEqual(story_engine._dialogue_tag_stats(contract.narration), (3, 3))
        result = validate_contract(contract)
        self.assertTrue(result.passed, result.errors)
        self.assertFalse(any("speaker tags" in warning for warning in result.warnings))

        untagged = replace(
            contract, narration=contract.narration.replace(" said", "")
        )
        self.assertEqual(story_engine._dialogue_tag_stats(untagged.narration), (3, 0))
        self.assertGreater(
            story_engine._score_craft(contract), story_engine._score_craft(untagged)
        )

    def test_a_distant_tag_does_not_attribute_a_quote(self) -> None:
        narration = (
            "The keeper said, 'Approved.' "
            + " ".join(f"beat {index}" for index in range(30))
            + " 'Again.'"
        )
        self.assertEqual(story_engine._dialogue_tag_stats(narration), (2, 1))

    def test_restrained_declarative_payoff_is_not_penalized(self) -> None:
        beats = list(_beats())
        restrained = replace(
            beats[4], text="I had quit that job six years before I started."
        )
        loud = replace(
            beats[4], text="I had quit that job six years before I started!"
        )
        quiet_contract = _rendered(tuple(beats[:4] + [restrained] + beats[5:]))
        loud_contract = _rendered(tuple(beats[:4] + [loud] + beats[5:]))
        self.assertEqual(score_contract(quiet_contract), score_contract(loud_contract))

    def test_actual_generator_prompt_has_one_copy_of_each_rule_block(self) -> None:
        with mock.patch.object(
            story_engine, "generate_gemini_text", return_value=json.dumps(_contract().to_dict())
        ) as fake:
            generate_candidates(ARCHETYPE, count=1, used_concepts=["a prior concept"])
        prompt = fake.call_args.args[1]
        self.assertEqual(prompt.count("STORY CRAFT ("), 1)
        self.assertEqual(prompt.count("ORIGINALITY (HARD REQUIREMENT)"), 1)
        self.assertIn("a prior concept", prompt)
        self.assertIn("DO NOT reuse", prompt)

    def test_noir_follow_me_dialogue_is_not_a_banned_promo(self) -> None:
        beats = list(_beats())
        beats[-1] = replace(
            beats[-1], text="Follow me, he whispered, and the lights went out."
        )
        result = validate_contract(_rendered(tuple(beats)))
        self.assertTrue(result.passed, result.errors)

    def test_platform_follow_me_promo_is_still_banned(self) -> None:
        beats = list(_beats())
        beats[-1] = replace(
            beats[-1], text="Follow me for more before the shift ends."
        )
        result = validate_contract(_rendered(tuple(beats)))
        self.assertFalse(result.passed)
        self.assertTrue(any("banned phrase" in error for error in result.errors))


if __name__ == "__main__":
    unittest.main()

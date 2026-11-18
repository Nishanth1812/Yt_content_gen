"""Offline contract tests for the coherent animated-fruit story lane.

Covers:
  * one complete, single-fruit six-beat template per fruit archetype,
  * the fruit-coherence content gate,
  * the AI JSON-blob / hook-resolution fixes,
  * preferring coherent AI candidates over mixed-fruit ones.
"""

import json
import unittest
from unittest.mock import patch

from core.archetypes import ARCHETYPES
from core.constraints import (
    CONSTRAINTS,
    FRUIT_ARCHETYPE_FRUITS,
    fruit_coherence_issue,
    fruits_mentioned,
)
from pipeline.ai_story_generator import (
    _derive_hook_line,
    _raw_to_story,
    _salvage_contract,
    _stories_from_raw,
    batch_generate_stories,
)
from pipeline.dynamic_story_generator import (
    FRUIT_ARCHETYPE_BANKS,
    FRUIT_STORY_TEMPLATES,
    STAGE_ORDER,
    _build_beats,
    generate_dynamic_story,
    select_fruit_template,
)
from pipeline.quality_validator import validate_story_content
from pipeline.story_contract import contract_to_marked_text
from pipeline.story_generator import StoryBlueprint, StoryOutput
from pipeline.viral_strategy import score_story

FRUIT_ARCHETYPES = [a for a in ARCHETYPES if a.content_category == "fruit_animated"]


def _contract(narration, hook, fruit_word):
    return {
        "concept": f"{fruit_word} story",
        "hook": hook,
        "stages": {
            stage: f"The {fruit_word} {stage}s the situation today."
            for stage in ("declare", "assess", "isolate", "process", "build", "reveal")
        },
        "narration": narration,
    }


class TestFruitStoryTemplates(unittest.TestCase):
    def test_all_six_fruit_archetypes_have_variants(self):
        self.assertEqual(len(FRUIT_ARCHETYPES), 6)
        self.assertEqual(
            sorted(FRUIT_ARCHETYPE_FRUITS),
            sorted(a.name for a in FRUIT_ARCHETYPES),
        )
        for archetype in FRUIT_ARCHETYPES:
            self.assertIn(archetype.name, FRUIT_STORY_TEMPLATES)
            self.assertGreaterEqual(len(FRUIT_STORY_TEMPLATES[archetype.name]), 2)

    def test_each_variant_is_coherent_and_passes_the_content_gate(self):
        for archetype in FRUIT_ARCHETYPES:
            expected = FRUIT_ARCHETYPE_FRUITS[archetype.name]
            for index, beats in enumerate(FRUIT_STORY_TEMPLATES[archetype.name]):
                with self.subTest(archetype=archetype.name, variant=index + 1):
                    self.assertEqual(len(beats), 6)

                    # Every beat names this fruit and no other fruit.
                    for beat in beats:
                        self.assertEqual(fruits_mentioned(beat), {expected}, beat)

                    script = " ".join(beats)
                    self.assertIsNone(fruit_coherence_issue(archetype.name, script))

                    # 4-8 word hook, comment-bait question at the end.
                    self.assertGreaterEqual(len(beats[0].split()), 4)
                    self.assertLessEqual(len(beats[0].split()), 8)
                    self.assertTrue(beats[-1].strip().endswith("?"))

                    word_count = len(script.split())
                    self.assertGreaterEqual(word_count, CONSTRAINTS.min_word_count)
                    self.assertLessEqual(word_count, CONSTRAINTS.max_word_count)
                    self.assertLessEqual(word_count, 50)

    def test_generated_template_story_passes_gates_and_scores(self):
        for archetype in FRUIT_ARCHETYPES:
            for seed in range(len(FRUIT_STORY_TEMPLATES[archetype.name])):
                with self.subTest(archetype=archetype.name, seed=seed):
                    story = generate_dynamic_story(archetype, CONSTRAINTS, seed=seed)

                    self.assertEqual(story.content_category, "fruit_animated")
                    self.assertEqual(story.blueprint.archetype_name, archetype.name)
                    self.assertTrue(story.blueprint.is_complete())

                    result = validate_story_content(story, CONSTRAINTS)
                    self.assertTrue(result.passed, result.reason)

                    audit = score_story(story, CONSTRAINTS)
                    self.assertGreaterEqual(
                        audit.score, CONSTRAINTS.minimum_viral_score, audit.risks
                    )

    def test_seed_selects_a_stable_variant(self):
        archetype = next(a for a in FRUIT_ARCHETYPES if a.name == "Banana HR")
        first = generate_dynamic_story(archetype, CONSTRAINTS, seed=1)
        second = generate_dynamic_story(archetype, CONSTRAINTS, seed=1)
        self.assertEqual(first.voice_script, second.voice_script)
        self.assertIn("banana", first.voice_script.lower())

    def test_select_fruit_template_rejects_unknown_archetype(self):
        self.assertIsNone(select_fruit_template("Not A Fruit"))

    def test_string_seed_is_accepted_deterministic_and_valid(self):
        # int(seed) used to crash here even though random.Random accepts str.
        archetype = next(a for a in FRUIT_ARCHETYPES if a.name == "Banana HR")
        first = generate_dynamic_story(archetype, CONSTRAINTS, seed="banana-1")
        second = generate_dynamic_story(archetype, CONSTRAINTS, seed="banana-1")
        self.assertEqual(first.voice_script, second.voice_script)
        self.assertTrue(validate_story_content(first, CONSTRAINTS).passed)

        templates = select_fruit_template("Banana HR", seed="banana-1")
        self.assertIsNotNone(templates)
        self.assertEqual(len(templates), 6)
        self.assertEqual(templates, select_fruit_template("Banana HR", seed="banana-1"))

    def test_other_random_accepted_seed_types_keep_working(self):
        # Preserve the seed types random.Random has always accepted; integer
        # seeds keep their canonical one-to-one variant mapping (tested above).
        for seed in (b"banana", 1.5):
            with self.subTest(seed=seed):
                beats = select_fruit_template("Banana HR", seed=seed)
                self.assertIsNotNone(beats)
                self.assertEqual(len(beats), 6)
                self.assertEqual(beats, select_fruit_template("Banana HR", seed=seed))


class TestFruitArchetypeBeatBanks(unittest.TestCase):
    """Regression tests for the shared-bank fruit-mismatch bug.

    The lane used to pick beats from one ``fruit_animated`` bank that mixed all
    six fruits, so an "Apple Gym" story could come out talking about a
    pineapple.  Each archetype now owns its own bank and ``_build_beats``
    selects it by ARCHETYPE NAME.
    """

    def test_every_archetype_has_its_own_single_fruit_bank(self):
        self.assertEqual(
            sorted(FRUIT_ARCHETYPE_BANKS),
            sorted(FRUIT_ARCHETYPE_FRUITS),
        )
        for archetype in FRUIT_ARCHETYPES:
            expected = FRUIT_ARCHETYPE_FRUITS[archetype.name]
            bank = FRUIT_ARCHETYPE_BANKS[archetype.name]
            with self.subTest(archetype=archetype.name):
                # Six-stage structure, with 4+ lines in every stage.
                self.assertEqual(sorted(bank), sorted(STAGE_ORDER))
                for stage in STAGE_ORDER:
                    self.assertGreaterEqual(len(bank[stage]), 4, stage)
                    for line in bank[stage]:
                        self.assertEqual(
                            fruits_mentioned(line),
                            {expected},
                            f"{archetype.name}/{stage}: {line}",
                        )

    def test_build_beats_never_mixes_fruits_for_any_archetype(self):
        """The exact bug: beats for an archetype only ever name its own fruit."""
        for archetype in FRUIT_ARCHETYPES:
            expected = FRUIT_ARCHETYPE_FRUITS[archetype.name]
            for seed in range(8):
                with self.subTest(archetype=archetype.name, seed=seed):
                    beats = _build_beats(
                        "fruit_animated", archetype=archetype, seed=seed
                    )
                    self.assertEqual([beat.stage for beat in beats], STAGE_ORDER)

                    detected: set[str] = set()
                    for beat in beats:
                        found = fruits_mentioned(beat.text)
                        self.assertLessEqual(
                            found,
                            {expected},
                            f"{archetype.name} beat mentions {found}: {beat.text}",
                        )
                        detected |= found

                    self.assertEqual(detected, {expected})
                    # The assembled narration the gate actually reads is clean.
                    script = " ".join(beat.text for beat in beats)
                    self.assertIsNone(
                        fruit_coherence_issue(archetype.name, script), script
                    )

    def test_build_beats_accepts_archetype_name_and_safe_default(self):
        # Bank lookup works from just the archetype name...
        beats = _build_beats(
            "fruit_animated", archetype_name="Apple Gym", seed=0
        )
        detected = set()
        for beat in beats:
            detected |= fruits_mentioned(beat.text)
        self.assertEqual(detected, {"apple"})

        # ...and omitting the archetype entirely still returns a full,
        # non-crashing six-beat story (the safe default for old callers).
        fallback = _build_beats("fruit_animated", seed=0)
        self.assertEqual(len(fallback), 6)
        self.assertEqual([beat.stage for beat in fallback], STAGE_ORDER)


class TestFruitCoherenceGate(unittest.TestCase):
    def _story(self, script, archetype_name):
        return StoryOutput(
            voice_script=script,
            subtitle_script=[(script, 0.0, 2.0)],
            hook_line=script.split(".")[0],
            duration_seconds=15.0,
            content_category="fruit_animated",
            blueprint=StoryBlueprint(
                archetype_name=archetype_name,
                content_category="fruit_animated",
                declare=script.split(".")[0],
                assess="a",
                isolate="b",
                process="c",
                build="d",
                reveal="e",
                concrete_detail="c",
                comment_bait="e",
            ),
            concrete_detail="c",
            comment_bait="e",
        )

    def test_wrong_fruit_is_rejected(self):
        script = (
            "The orange waited in line. The orange waited all day long. "
            "Then the orange saw the clerk. The clerk called the orange over. "
            "The orange showed its tiny stem. Would you approve this orange?"
        )
        result = validate_story_content(self._story(script, "Banana HR"), CONSTRAINTS)
        self.assertFalse(result.passed)
        self.assertIn("banana", result.reason.lower())

    def test_mixed_fruits_are_rejected(self):
        script = (
            "The banana ran the office. The banana banned desk snacks. "
            "Then an orange walked in wearing a suit. The banana called security. "
            "The orange showed a licence. Would you let this orange stay?"
        )
        result = validate_story_content(self._story(script, "Banana HR"), CONSTRAINTS)
        self.assertFalse(result.passed)
        self.assertIn("orange", result.reason.lower())

    def test_coherent_fruit_story_passes(self):
        archetype = next(a for a in FRUIT_ARCHETYPES if a.name == "Grapes Union")
        story = generate_dynamic_story(archetype, CONSTRAINTS, seed=0)
        self.assertTrue(validate_story_content(story, CONSTRAINTS).passed)

    def test_non_fruit_archetype_is_ignored(self):
        script = (
            "The frame was missing. The clip looked normal at first. "
            "Then the timestamp changed. Nobody could explain the error. "
            "The same error appeared twice. The camera had never stopped. "
            "The room stayed silent for another minute."
        )
        result = validate_story_content(self._story(script, "Not A Fruit"), CONSTRAINTS)
        self.assertTrue(result.passed, result.reason)

    def test_orange_colour_word_is_not_flagged_for_apple_gym(self):
        script = (
            "The apple ran the gym. The apple lifted every weight. "
            "Then an orange glow filled the room and the bright orange sky "
            "lit up the dusk at dawn. The apple kept training. Would you join?"
        )
        self.assertIsNone(fruit_coherence_issue("Apple Gym", script))

    def test_real_orange_fruit_is_still_flagged_for_apple_gym(self):
        script = (
            "The apple ran the gym. The orange waited at the DMV. "
            "The apple lifted weights all day. The orange showed its stem. "
            "Would you join this gym?"
        )
        self.assertIsNotNone(fruit_coherence_issue("Apple Gym", script))


class TestDeriveHookLineNoneSafe(unittest.TestCase):
    def test_derive_hook_line_none_does_not_raise(self):
        self.assertEqual(_derive_hook_line(None, None, 8), "")


class TestAIJsonRecovery(unittest.TestCase):
    def test_truncated_json_never_becomes_the_hook(self):
        archetype = next(a for a in FRUIT_ARCHETYPES if a.name == "Banana HR")
        truncated = (
            '{"concept": "Banana boss", "hook": "Your new manager is a banana", '
            '"stages": {"declare": "Your new manager is a banana.", '
            '"assess": "The banana scheduled a meeting.'
        )

        stories = _stories_from_raw(truncated, archetype, CONSTRAINTS, count=1)

        self.assertEqual(len(stories), 1)
        hook = stories[0].hook_line
        self.assertFalse(hook.strip().startswith("{"))
        self.assertLessEqual(len(hook.split()), CONSTRAINTS.opening_hook_max_words)
        self.assertIsNone(fruit_coherence_issue(archetype.name, stories[0].voice_script))
        self.assertTrue(validate_story_content(stories[0], CONSTRAINTS).passed)

    def test_salvage_recovers_narration_from_truncated_json(self):
        truncated = (
            '{"concept": "x", "hook": "A short hook", '
            '"narration": "The banana runs the office. The banana bans snacks.", '
            '"stages": {"declare": "The banana runs the office.'
        )
        contract = _salvage_contract(truncated)
        self.assertIsNotNone(contract)
        self.assertIn("The banana runs the office", contract["narration"])

    def test_over_long_contract_hook_is_replaced_with_a_short_one(self):
        archetype = next(a for a in FRUIT_ARCHETYPES if a.name == "Banana HR")
        contract = _contract(
            "The banana runs the office. The banana schedules meetings all day. "
            "Then the banana bans desk snacks. The banana fires the printer. "
            "The banana promotes the stapler. Would you work for a banana boss?",
            "The banana has taken over this entire office and now runs every meeting",
            "banana",
        )

        story = _raw_to_story(
            contract_to_marked_text(contract), archetype, CONSTRAINTS, contract
        )

        self.assertLessEqual(
            len(story.hook_line.split()), CONSTRAINTS.opening_hook_max_words
        )
        self.assertFalse(story.hook_line.strip().startswith("{"))
        self.assertTrue(validate_story_content(story, CONSTRAINTS).passed)

    def test_valid_contract_hook_is_kept(self):
        archetype = next(a for a in FRUIT_ARCHETYPES if a.name == "Banana HR")
        contract = _contract(
            "The banana runs the office. The banana schedules meetings all day. "
            "Then the banana bans desk snacks. The banana fires the printer. "
            "The banana promotes the stapler. Would you work for a banana boss?",
            "The banana runs the office",
            "banana",
        )
        story = _raw_to_story(
            contract_to_marked_text(contract), archetype, CONSTRAINTS, contract
        )
        self.assertEqual(story.hook_line, "The banana runs the office")


class TestAIFruitCandidateSelection(unittest.TestCase):
    def test_wrong_fruit_ai_candidate_is_replaced_by_the_fruit_template(self):
        archetype = next(a for a in FRUIT_ARCHETYPES if a.name == "Banana HR")
        raw = json.dumps(
            _contract(
                "The orange waits in line. The orange keeps waiting all day. "
                "Then the orange sees the clerk. The clerk calls the orange forward. "
                "The orange shows its stem. Would you approve this orange?",
                "The orange waits in line",
                "orange",
            )
        )

        stories = _stories_from_raw(raw, archetype, CONSTRAINTS, count=1)

        self.assertEqual(len(stories), 1)
        self.assertIsNone(fruit_coherence_issue(archetype.name, stories[0].voice_script))
        self.assertNotIn("orange", stories[0].voice_script.lower())
        self.assertTrue(validate_story_content(stories[0], CONSTRAINTS).passed)

    def test_coherent_ai_candidate_is_kept(self):
        archetype = next(a for a in FRUIT_ARCHETYPES if a.name == "Banana HR")
        narration = (
            "The banana runs the office. The banana schedules meetings all day. "
            "Then the banana bans desk snacks. The banana fires the printer. "
            "The banana promotes the stapler. Would you work for a banana boss?"
        )
        raw = json.dumps(_contract(narration, "The banana runs the office", "banana"))

        stories = _stories_from_raw(raw, archetype, CONSTRAINTS, count=1)

        self.assertEqual(len(stories), 1)
        self.assertEqual(stories[0].voice_script, narration)
        self.assertTrue(validate_story_content(stories[0], CONSTRAINTS).passed)

    def test_legacy_stage_marker_response_is_still_parsed_as_prose(self):
        archetype = next(a for a in FRUIT_ARCHETYPES if a.name == "Banana HR")
        marked = (
            "[DECLARE] The banana runs the office.\n"
            "[ASSESS] The banana bans all desk snacks.\n"
            "[ISOLATE] Then the banana fires the printer.\n"
            "[PROCESS] The banana promotes the stapler.\n"
            "[BUILD] By five the banana owns the floor.\n"
            "[REVEAL] Would you work for a banana boss?"
        )

        stories = _stories_from_raw(marked, archetype, CONSTRAINTS, count=1)

        self.assertEqual(len(stories), 1)
        self.assertIn("banana", stories[0].voice_script.lower())
        self.assertFalse(stories[0].voice_script.strip().startswith("["))

    def test_batch_generation_uses_one_call_per_candidate_and_stays_coherent(self):
        archetype = next(a for a in FRUIT_ARCHETYPES if a.name == "Pineapple Bouncer")
        truncated = (
            '{"concept": "Door", "hook": "A pineapple guards the door", '
            '"stages": {"declare": "A pineapple guards the club door.'
        )

        with (
            patch("pipeline.ai_story_generator._call_llm", return_value=truncated) as call,
            patch("pipeline.ai_story_generator._save_story_cache"),
        ):
            stories = batch_generate_stories(
                archetype,
                CONSTRAINTS,
                provider="offline-test-fruit",
                count=3,
            )

        self.assertEqual(len(stories), 3)
        self.assertEqual(call.call_count, 3)
        for story in stories:
            self.assertIsNone(
                fruit_coherence_issue(archetype.name, story.voice_script)
            )
            self.assertTrue(validate_story_content(story, CONSTRAINTS).passed)


def test_batch_generate_stories_empty_candidates_use_canned(capsys):
    archetype = next(a for a in FRUIT_ARCHETYPES if a.name == "Apple Gym")
    with (
        patch("pipeline.ai_story_generator._call_llm", return_value=None),
        patch("pipeline.ai_story_generator._save_story_cache"),
    ):
        stories = batch_generate_stories(
            archetype,
            CONSTRAINTS,
            provider="offline-test-fruit",
            count=3,
        )

    assert len(stories) == 3
    for story in stories:
        assert story.voice_script, "every slot must keep a non-empty voice_script"
    out = capsys.readouterr().out
    assert "Warning: AI candidate 1/3 failed (empty reply); using canned template" in out
    assert "Warning: AI candidate 3/3 failed (empty reply); using canned template" in out


class TestFruitNarrativeVariety(unittest.TestCase):
    """Real story variety: six authored narratives, one per canonical seed."""

    def test_each_archetype_has_six_distinct_stories(self):
        for archetype in FRUIT_ARCHETYPES:
            with self.subTest(archetype=archetype.name):
                variants = FRUIT_STORY_TEMPLATES[archetype.name]
                self.assertGreaterEqual(len(variants), 6)
                hooks = [variant[0] for variant in variants]
                payoffs = [variant[-1] for variant in variants]
                self.assertEqual(len(hooks), len(set(hooks)), "repeated opening hook")
                self.assertEqual(len(payoffs), len(set(payoffs)), "repeated payoff question")

    def test_six_canonical_seeds_yield_six_distinct_scripts(self):
        for archetype in FRUIT_ARCHETYPES:
            with self.subTest(archetype=archetype.name):
                scripts = {
                    generate_dynamic_story(archetype, CONSTRAINTS, seed=seed).voice_script
                    for seed in range(6)
                }
                self.assertEqual(len(scripts), 6, archetype.name)

    def test_new_stories_have_concrete_openings_escalation_and_question_payoffs(self):
        for archetype in FRUIT_ARCHETYPES:
            for index, variant in enumerate(FRUIT_STORY_TEMPLATES[archetype.name]):
                if index < 4:  # the four original, already-covered stories
                    continue
                with self.subTest(archetype=archetype.name, variant=index):
                    self.assertGreaterEqual(len(variant[0].split()), 4)
                    self.assertLessEqual(
                        len(variant[0].split()), CONSTRAINTS.opening_hook_max_words
                    )
                    self.assertTrue(
                        any(line.startswith(("Then ", "By ", "At ")) for line in variant[2:5]),
                        "middle beats must escalate the anomaly",
                    )
                    self.assertTrue(variant[-1].strip().endswith("?"))


if __name__ == "__main__":
    unittest.main()

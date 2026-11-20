"""Integration tests for the measured production lane.

These exercise the module-level entry points ``run_pipeline.main`` uses, so the
alignment → captions → shot-plan contract is pinned without rendering a video.
"""

from __future__ import annotations

import json
import re
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from core.archetypes import ARCHETYPES
from core.constraints import CONSTRAINTS
from pipeline.audio.aligner import AlignedWord, WordAlignment
from pipeline.design_system import get_theme
from pipeline.story_engine import StoryBeat, StoryContract, contract_to_story_output

import run_pipeline


FRUIT_ARCHETYPE = next(
    item for item in ARCHETYPES if item.content_category == "fruit_animated"
)

BEATS = (
    StoryBeat("hook", "The banana signed my termination at 4:59.", "banana at a desk"),
    StoryBeat("promise", "Then asked me to train my own replacement.", "clipboard slides in"),
    StoryBeat("escalation", "The replacement is a pineapple with my badge.", "pineapple in the hallway"),
    StoryBeat("turn", "My badge still opens the executive floor.", "badge reader flashes green"),
    StoryBeat("payoff", "So the pineapple reports to me in the mirror.", "mirror shot, two reflections"),
    StoryBeat("reframe", "The badge photo is a pineapple, not me.", "close-up on the photo"),
)


def _contract() -> StoryContract:
    return StoryContract(
        concept="A banana trains its own replacement",
        hook="The banana signed my termination at 4:59",
        hook_type="open_loop",
        beats=BEATS,
        narration=" ".join(beat.text for beat in BEATS),
        audience_promise="A workplace twist with a mirror payoff.",
        comment_prompt="Would you train your own replacement?",
        loop_trigger="The badge photo gains a second meaning.",
        send_trigger="Send it to anyone who trains their replacement.",
        on_screen_hook="FIRED AT 4:59",
        visual_beats=tuple(
            {"direction": beat.visual_direction, "start": index * 3, "end": index * 3 + 3}
            for index, beat in enumerate(BEATS)
        ),
        audio_direction="Deadpan, hushed, no music sting.",
        self_critique={"claim_risk": "none"},
    )


def _align_to(script: str, step: float = 0.42) -> WordAlignment:
    words: list[AlignedWord] = []
    cursor = 0.2
    for token in script.split():
        words.append(AlignedWord(token, round(cursor, 3), round(cursor + step * 0.85, 3)))
        cursor += step
    return WordAlignment(
        words=tuple(words),
        script_ratio=1.0,
        method="unit-test",
        audio_duration=round(cursor, 3),
    )


class ContractConversionTests(unittest.TestCase):
    def test_blueprint_is_complete_and_every_beat_is_a_segment(self) -> None:
        story = contract_to_story_output(_contract(), FRUIT_ARCHETYPE, CONSTRAINTS)

        self.assertIsNotNone(story.blueprint)
        self.assertTrue(story.blueprint.is_complete())
        for _stage, text in story.blueprint.to_stage_list():
            self.assertTrue(text.strip())

        segments = story.performance_plan.segments
        self.assertEqual(len(segments), len(BEATS))
        roles = [segment.beat_role for segment in segments]
        self.assertEqual(roles[0], "hook")
        self.assertIn("setup", roles)  # promise is spoken as setup
        self.assertEqual(roles[-2], "reveal")  # payoff closes the loop
        for segment, beat in zip(segments, BEATS):
            self.assertEqual(segment.text, beat.text)

    def test_subtitles_are_short_and_end_at_the_estimated_duration(self) -> None:
        story = contract_to_story_output(_contract(), FRUIT_ARCHETYPE, CONSTRAINTS)

        self.assertGreaterEqual(len(story.subtitle_script), 3)
        first_text, first_start, first_end = story.subtitle_script[0]
        self.assertTrue(first_text)
        self.assertEqual(first_start, 0.0)
        self.assertLessEqual(first_end, 3.0)
        self.assertAlmostEqual(
            story.subtitle_script[-1][2], story.duration_seconds, places=2
        )
        self.assertAlmostEqual(
            story.duration_seconds,
            round(len(re.findall(r"\b[\w'-]+\b", story.voice_script)) / 2.2, 2),
            places=2,
        )

    def test_visual_mode_and_on_screen_hook(self) -> None:
        story = contract_to_story_output(_contract(), FRUIT_ARCHETYPE, CONSTRAINTS)

        self.assertEqual(story.visual_mode, "animated_fruit")
        self.assertEqual(run_pipeline.on_screen_hook(story), "FIRED AT 4:59")
        for beat in story.visual_beats:
            self.assertTrue(beat["direction"].strip())

    def test_legacy_story_without_on_screen_hook_falls_back(self) -> None:
        legacy = SimpleNamespace(hook_line="Legacy hook line")

        self.assertEqual(run_pipeline.on_screen_hook(legacy), "Legacy hook line")


class CaptionArtifactTests(unittest.TestCase):
    def setUp(self) -> None:
        self.story = contract_to_story_output(_contract(), FRUIT_ARCHETYPE, CONSTRAINTS)
        self.theme = get_theme("default")

    def test_measured_alignment_drives_cards_and_ass(self) -> None:
        alignment = _align_to(self.story.voice_script)
        with tempfile.TemporaryDirectory() as directory:
            ass_path = Path(directory) / "captions.ass"
            artifact = run_pipeline.build_caption_artifact(
                self.story, alignment, self.theme, ass_path
            )

            self.assertTrue(artifact["measured"])
            self.assertGreater(artifact["caption_count"], 0)
            self.assertEqual(
                artifact["caption_count"], len(artifact["captions"])
            )
            self.assertTrue(ass_path.is_file())
            ass_text = ass_path.read_text(encoding="utf-8")
            self.assertIn("[Script Info]", ass_text)
            self.assertGreaterEqual(ass_text.count("Dialogue:"), artifact["caption_count"])

            cards = artifact["cards"]
            for previous, following in zip(cards, cards[1:]):
                self.assertLessEqual(previous.end, following.start + 1e-6)
            for text, start, end in artifact["captions"]:
                self.assertTrue(text)
                self.assertLess(start, end)
                self.assertLessEqual(end, alignment.audio_duration + 0.01)

            # The hook is measured from the spoken hook, not guessed.
            self.assertGreater(artifact["hook_end"], 0.0)
            self.assertLessEqual(artifact["hook_end"], alignment.audio_duration)

    def test_missing_alignment_falls_back_to_estimated_timings(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            artifact = run_pipeline.build_caption_artifact(
                self.story, None, self.theme, Path(directory) / "captions.ass"
            )

        self.assertFalse(artifact["measured"])
        self.assertGreater(artifact["caption_count"], 0)
        self.assertGreater(artifact["hook_end"], 0.0)

    def test_caption_style_reports_the_safe_area_tokens(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            artifact = run_pipeline.build_caption_artifact(
                self.story, None, self.theme, Path(directory) / "captions.ass"
            )

        self.assertIn("block_centre_y", artifact["caption_style"])
        self.assertIn("max_height", artifact["caption_style"])


class ShotPlanIntegrationTests(unittest.TestCase):
    def test_plan_from_measured_alignment_validates_clean(self) -> None:
        story = contract_to_story_output(_contract(), FRUIT_ARCHETYPE, CONSTRAINTS)
        alignment = _align_to(story.voice_script, step=0.36)
        duration = alignment.audio_duration

        plan = run_pipeline.build_production_shot_plan(
            story,
            alignment,
            ["bed.mp4"],
            duration,
            width=1080,
            height=1920,
            fps=30,
            theme=get_theme("default"),
            sequential_asset=True,
        )

        self.assertEqual(plan.validate(), [])
        self.assertEqual(plan.shots[0].start, 0.0)
        self.assertAlmostEqual(plan.shots[-1].end, duration, places=3)
        for shot in plan.shots:
            self.assertLessEqual(round(shot.end - shot.start, 3), 4.0)
            self.assertAlmostEqual(shot.source_in, shot.start, places=3)


class UsedConceptStoreTests(unittest.TestCase):
    def test_concepts_are_appended_once_across_stores(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            run_scripts = Path(directory) / "run"
            layout = SimpleNamespace(scripts_root=Path(directory) / "global")
            paths = run_pipeline.used_concept_paths(run_scripts, layout)

            run_pipeline.remember_used_concepts(["The banana tribunal"], paths)
            merged = run_pipeline.remember_used_concepts(
                ["the banana tribunal", "The pineapple audit"], paths
            )

            self.assertEqual(
                [item.casefold() for item in merged],
                ["the banana tribunal", "the pineapple audit"],
            )
            for path in paths:
                payload = json.loads(path.read_text(encoding="utf-8"))
                self.assertEqual(payload["concepts"], merged)
            self.assertEqual(
                [item.casefold() for item in run_pipeline.load_used_concepts(paths)],
                ["the banana tribunal", "the pineapple audit"],
            )


class CraftScoreSelectionTests(unittest.TestCase):
    """The craft score breaks ties without replacing the established ranking."""

    @staticmethod
    def _audit(score, alignment=1.0):
        return SimpleNamespace(score=score, metrics={"trend_alignment": alignment})

    def test_craft_score_breaks_a_viral_and_trend_tie(self):
        weaker = SimpleNamespace(contract_score=40.0)
        stronger = SimpleNamespace(contract_score=80.0)
        best, audit, ordered = run_pipeline._reselect_with_craft_tiebreak(
            [
                (weaker, self._audit(72.0)),
                (stronger, self._audit(72.0)),
            ]
        )
        self.assertIs(best, stronger)
        self.assertIs(ordered[0][0], stronger)

    def test_viral_score_still_outranks_a_higher_craft_score(self):
        winner = SimpleNamespace(contract_score=10.0)
        craftier = SimpleNamespace(contract_score=95.0)
        best, _, _ = run_pipeline._reselect_with_craft_tiebreak(
            [
                (winner, self._audit(80.0)),
                (craftier, self._audit(70.0)),
            ]
        )
        self.assertIs(best, winner)

    def test_trend_alignment_stays_the_primary_key(self):
        aligned = SimpleNamespace(contract_score=10.0)
        off_topic = SimpleNamespace(contract_score=99.0)
        best, _, _ = run_pipeline._reselect_with_craft_tiebreak(
            [
                (aligned, self._audit(60.0, alignment=1.0)),
                (off_topic, self._audit(95.0, alignment=0.0)),
            ]
        )
        self.assertIs(best, aligned)

    def test_lanes_without_a_craft_score_keep_their_existing_order(self):
        first = SimpleNamespace(hook_line="first")
        second = SimpleNamespace(hook_line="second")
        best, _, ordered = run_pipeline._reselect_with_craft_tiebreak(
            [
                (first, self._audit(75.0)),
                (second, self._audit(70.0)),
            ]
        )
        self.assertIs(best, first)
        self.assertFalse(any(hasattr(story, "contract_score") for story, _ in ordered))

        # Exactly tied viral scores keep the caller's order (stable fallback).
        best, _, _ = run_pipeline._reselect_with_craft_tiebreak(
            [
                (first, self._audit(70.0)),
                (second, self._audit(70.0)),
            ]
        )
        self.assertIs(best, first)

    def test_engine_candidates_carry_the_contract_score_into_selection(self):
        from pipeline import story_engine

        contract = _contract()
        candidate = story_engine.StoryCandidate(
            contract=contract,
            score=68.5,
            quality=story_engine.validate_contract(contract, CONSTRAINTS),
        )
        passed = SimpleNamespace(passed=True, reason="")
        with mock.patch.object(
            story_engine, "generate_candidates", return_value=[candidate]
        ), mock.patch.object(
            run_pipeline, "validate_story_content", return_value=passed
        ):
            stories, rejected = run_pipeline.generate_story_engine_candidates(
                FRUIT_ARCHETYPE, CONSTRAINTS, ["office signage"], 1, "gemini"
            )

        self.assertEqual(len(stories), 1)
        self.assertEqual(rejected, [])
        self.assertEqual(getattr(stories[0], "contract_score", None), 68.5)


if __name__ == "__main__":
    unittest.main()

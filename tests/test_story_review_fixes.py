"""Focused regressions for the final independent story review.

Covers the two reported gaps:

* ``"the end"`` bans a formulaic standalone outro, not ordinary narration such
  as "at the end of the hall", in both the engine gate and the content gates;
* a candidate's assigned trend survives generation, conversion and scoring, so
  candidates are ranked against their own topic rather than the primary trend.
"""

from __future__ import annotations

import json
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import mock

import run_pipeline
from core.archetypes import ARCHETYPES, StoryArchetype
from core.constraints import CONSTRAINTS, banned_element_present
from pipeline import story_engine
from pipeline.ai_story_generator import (
    batch_generate_stories,
    build_candidate_trend_plan,
)
from pipeline.quality_validator import validate_output, validate_story_content
from pipeline.story_engine import (
    StoryBeat,
    StoryCandidate,
    StoryContract,
    contract_to_story_output,
    generate_candidates,
    validate_contract,
)
from pipeline.viral_strategy import select_best_story


TREND_ARCHETYPE = StoryArchetype(
    name="Midnight Files",
    description="A calm documentary uncovering one impossible detail in ordinary footage.",
    preferred_visual="archive_still",
    content_category="mystery",
    mood="uncanny",
    music_mood="tense",
)


def _beats(topic: str = "") -> tuple[StoryBeat, ...]:
    opening = (
        f"I, the banana, found the {topic} file missing."
        if topic
        else "I, the banana, approved a shift that never existed."
    )
    return (
        StoryBeat(
            role="hook",
            text=opening,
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


def _contract(topic: str = "") -> StoryContract:
    beats = _beats(topic)
    concept = (
        f"A banana HR manager uncovers the {topic} file and a phantom shift."
        if topic
        else "A banana HR manager discovers he has been approving his own shifts from a job he quit."
    )
    return StoryContract(
        concept=concept,
        hook="I approved a shift that never existed.",
        hook_type="confession",
        beats=beats,
        narration=" ".join(beat.text for beat in beats),
        audience_promise="You will never trust an office signature again.",
        comment_prompt="Would you sign it or walk out?",
        loop_trigger="The last line turns the first line into a lie on rewatch.",
        send_trigger="For anyone who has covered a shift that never existed.",
        on_screen_hook="My shift never existed",
        visual_beats=(
            {"start": 0, "end": 3, "direction": "Banana at the desk, clipboard up."},
        ),
        audio_direction="Deadpan close-mic delivery over a low synth bed.",
        self_critique={"claim_risk": "none"},
    )


def _rebuilt(payoff_text: str, topic: str = "") -> StoryContract:
    beats = list(_beats(topic))
    beats[4] = replace(beats[4], text=payoff_text)
    return replace(_contract(topic), beats=tuple(beats), narration=" ".join(b.text for b in beats))


def _with_final_line(line: str) -> StoryContract:
    """Put ``line`` at the very end of the narration (an outro closes a script)."""
    beats = list(_beats())
    beats[-1] = replace(beats[-1], text=line)
    return replace(_contract(), beats=tuple(beats), narration=" ".join(b.text for b in beats))


def _validate_with_fake_video(story, duration: float = 20.0):
    class FakeClip:
        def __init__(self):
            self.duration = duration
            self.size = (1080, 1920)
            self.fps = 30.0

        def close(self):
            return None

    config = SimpleNamespace(target_resolution=(1080, 1920), target_fps=30)
    with TemporaryDirectory() as directory:
        video = Path(directory) / "video.mp4"
        video.write_bytes(b"placeholder")
        with mock.patch("pipeline.quality_validator.VideoFileClip", return_value=FakeClip()):
            return validate_output(story, str(video), CONSTRAINTS, config)


class EndingAndDialogueGateTests(unittest.TestCase):
    """Craft and ending gates must not reject valid narration."""

    def test_duplicate_tagged_dialogue_is_not_false_flagged(self):
        contract = _rebuilt(
            "The keeper said, 'One,' the clerk said, 'Two,' and I said, 'Three.'"
        )
        # Three quoted spans, three nearby tags even though the tag word repeats.
        self.assertEqual(story_engine._dialogue_tag_stats(contract.narration), (3, 3))
        result = validate_contract(contract)
        self.assertTrue(result.passed, result.errors)
        self.assertFalse(any("speaker tags" in w for w in result.warnings))
        untagged = replace(contract, narration=contract.narration.replace(" said", ""))
        self.assertGreater(
            story_engine._score_craft(contract), story_engine._score_craft(untagged)
        )

    def test_the_end_of_the_hall_passes_both_content_gates(self):
        contract = _rebuilt("I found the badge at the end of the hall.")
        engine = validate_contract(contract)
        self.assertTrue(engine.passed, engine.errors)

        story = contract_to_story_output(contract, ARCHETYPES[0], CONSTRAINTS)
        content = validate_story_content(story, CONSTRAINTS)
        self.assertTrue(content.passed, content.reason)

        output = _validate_with_fake_video(story)
        self.assertTrue(output.passed, output.reason)

        self.assertFalse(banned_element_present("at the end of the hall", "the end"))

    def test_standalone_outro_is_banned_in_both_gates(self):
        contract = _with_final_line("So who keeps approving my shifts? The end.")
        engine = validate_contract(contract)
        self.assertFalse(engine.passed)
        self.assertTrue(any("banned phrase" in e for e in engine.errors))

        story = contract_to_story_output(contract, ARCHETYPES[0], CONSTRAINTS)
        content = validate_story_content(story, CONSTRAINTS)
        self.assertFalse(content.passed)
        self.assertIn("banned", content.reason.lower())

        output = _validate_with_fake_video(story)
        self.assertFalse(output.passed)
        self.assertIn("closure", output.reason.lower())

        self.assertTrue(banned_element_present("The end.", "the end"))


class CandidateTrendTests(unittest.TestCase):
    """Per-candidate topics must survive the whole generation/scoring chain."""

    def setUp(self) -> None:
        story_engine._STORY_CACHE.clear()
        story_engine._SEEN_CONCEPTS.clear()

    def test_two_topics_survive_generation_conversion_and_selection(self):
        first = _contract("Midnight elevator")
        second = _contract("Silent call challenge")

        def fake_request(prompt, provider):
            payload = second if "Silent call challenge" in prompt else first
            return json.dumps(payload.to_dict())

        with mock.patch.object(story_engine, "_request_story", side_effect=fake_request):
            candidates = generate_candidates(
                ARCHETYPES[0],
                trends=["Midnight elevator", "Silent call challenge"],
                count=2,
            )

        self.assertEqual(len(candidates), 2)
        self.assertEqual(
            [c.trend for c in candidates],
            ["Midnight elevator", "Silent call challenge"],
        )
        self.assertTrue(all(c.quality.passed for c in candidates))

        stories = [
            contract_to_story_output(
                c.contract,
                ARCHETYPES[0],
                CONSTRAINTS,
                trend_topic=c.trend,
                contract_score=c.score,
            )
            for c in candidates
        ]
        self.assertEqual(
            [s.trend_topic for s in stories],
            ["Midnight elevator", "Silent call challenge"],
        )
        self.assertTrue(all(hasattr(s, "contract_score") for s in stories))

        # Selection must score each story against its OWN topic, not the run's
        # primary trend, even though required_trend is the primary here.
        _, _, scored = select_best_story(
            stories, CONSTRAINTS, required_trend="Midnight elevator"
        )
        alignment = {
            story.trend_topic: audit.metrics["trend_alignment"]
            for story, audit in scored
        }
        self.assertEqual(alignment["Midnight elevator"], 1.0)
        self.assertEqual(alignment["Silent call challenge"], 1.0)

    def test_engine_candidates_keep_their_own_trend_and_score(self):
        first = _contract("Midnight elevator")
        second = _contract("Silent call challenge")
        candidates = [
            StoryCandidate(
                contract=first,
                score=60.0,
                quality=validate_contract(first),
                trend="Midnight elevator",
            ),
            StoryCandidate(
                contract=second,
                score=70.0,
                quality=validate_contract(second),
                trend="Silent call challenge",
            ),
        ]
        passed = SimpleNamespace(passed=True, reason="")
        with mock.patch.object(
            story_engine, "generate_candidates", return_value=candidates
        ), mock.patch.object(
            run_pipeline, "validate_story_content", return_value=passed
        ):
            stories, rejected = run_pipeline.generate_story_engine_candidates(
                ARCHETYPES[0],
                CONSTRAINTS,
                ["Midnight elevator", "Silent call challenge"],
                2,
                "gemini",
            )

        self.assertEqual(rejected, [])
        self.assertEqual(
            [s.trend_topic for s in stories],
            ["Midnight elevator", "Silent call challenge"],
        )
        self.assertEqual([s.contract_score for s in stories], [60.0, 70.0])

    def test_legacy_single_trend_and_fruit_archetype(self):
        banana = next(a for a in ARCHETYPES if a.name == "Banana HR")
        self.assertEqual(
            build_candidate_trend_plan(None, "office signage", 3), ["office signage"]
        )
        contract = _contract()
        passed = SimpleNamespace(passed=True, reason="")

        # A legacy caller may not set StoryCandidate.trend at all.
        legacy = StoryCandidate(
            contract=contract,
            score=55.0,
            quality=validate_contract(contract, CONSTRAINTS, banana.name),
        )
        with mock.patch.object(
            story_engine, "generate_candidates", return_value=[legacy]
        ), mock.patch.object(
            run_pipeline, "validate_story_content", return_value=passed
        ):
            stories, _ = run_pipeline.generate_story_engine_candidates(
                banana, CONSTRAINTS, [], 1, "gemini"
            )
        self.assertEqual(stories[0].trend_topic, "")
        self.assertEqual(stories[0].contract_score, 55.0)

        # A single trend is still shared by a fruit-lane candidate when the
        # caller explicitly supplies it on the candidate.
        with_trend = replace(legacy, trend="office signage")
        with mock.patch.object(
            story_engine, "generate_candidates", return_value=[with_trend]
        ), mock.patch.object(
            run_pipeline, "validate_story_content", return_value=passed
        ):
            stories, _ = run_pipeline.generate_story_engine_candidates(
                banana, CONSTRAINTS, ["office signage"], 1, "gemini"
            )
        self.assertEqual(stories[0].trend_topic, "office signage")

        # The old constraint-level source is still honoured when no candidate
        # trend is supplied directly.
        story = contract_to_story_output(
            contract, banana, SimpleNamespace(trend_topic="office signage")
        )
        self.assertEqual(story.trend_topic, "office signage")

    def test_ai_generator_fallback_template_keeps_its_assigned_trend(self):
        raw = json.dumps(
            {
                "concept": "Elevator frame",
                "hook": "The elevator skipped a floor",
                "stages": {
                    "declare": "The elevator skipped a floor.",
                    "assess": "The footage looked normal.",
                    "isolate": "Then the timestamp changed.",
                    "process": "Nobody saw the doors open.",
                    "build": "The same floor appeared twice.",
                    "reveal": "The camera showed an empty hallway.",
                },
                "narration": (
                    "The midnight elevator stopped between floors. The footage looked "
                    "normal at first. Then the timestamp changed. Nobody saw the doors "
                    "open. The same floor appeared twice. The camera showed an empty "
                    "hallway. Would you step inside?"
                ),
            }
        )
        with mock.patch(
            "pipeline.ai_story_generator._call_llm", side_effect=[raw, None]
        ):
            stories = batch_generate_stories(
                TREND_ARCHETYPE,
                CONSTRAINTS,
                provider="gemini",
                trending_topics=[
                    "Midnight elevator — uncanny footage",
                    "Silent call challenge — social tension",
                ],
                count=2,
                primary_trend="Midnight elevator",
                candidate_trends=["Midnight elevator", "Silent call challenge"],
            )

        self.assertEqual(
            [s.trend_topic for s in stories],
            ["Midnight elevator", "Silent call challenge"],
        )


if __name__ == "__main__":
    unittest.main()

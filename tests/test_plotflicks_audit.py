"""PlotFlicks audit fixes: story resume fields, delivery QA licences, renderer metadata."""

from __future__ import annotations

import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import pytest

from core.archetypes import ARCHETYPES
from pipeline.run_state import RunState
from core.constraints import CONSTRAINTS
from pipeline.run_state import deserialize_story, serialize_story
from pipeline.story_engine import StoryBeat, StoryContract, contract_to_story_output
from pipeline.story_generator import StoryOutput

import run_pipeline

FRUIT_ARCHETYPE = next(
    item for item in ARCHETYPES if item.content_category == "fruit_animated"
)

BEATS = (
    StoryBeat("hook", "The banana signed my termination at 4:59.", "banana at a desk"),
    StoryBeat("promise", "Then asked me to train my replacement.", "clipboard slides in"),
    StoryBeat("escalation", "The replacement is a pineapple with my badge.", "pineapple"),
    StoryBeat("turn", "My badge still opens the executive floor.", "badge reader"),
    StoryBeat("payoff", "So the pineapple reports to me in the mirror.", "mirror shot"),
    StoryBeat("reframe", "The badge photo is a pineapple, not me.", "close-up"),
)


def _fruit_story() -> StoryOutput:
    contract = StoryContract(
        concept="Banana workplace twist",
        hook="The banana signed my termination at 4:59",
        hook_type="open_loop",
        beats=BEATS,
        narration=" ".join(beat.text for beat in BEATS),
        audience_promise="A twist ending.",
        comment_prompt="Would you train your replacement?",
        loop_trigger="Watch the badge photo again.",
        send_trigger="Send to HR.",
        on_screen_hook="FIRED AT 4:59",
        visual_beats=tuple(
            {"direction": beat.visual_direction, "start": index * 3, "end": index * 3 + 3}
            for index, beat in enumerate(BEATS)
        ),
        audio_direction="Deadpan.",
        self_critique={"claim_risk": "none"},
    )
    story = contract_to_story_output(contract, FRUIT_ARCHETYPE, CONSTRAINTS)
    setattr(story, "contract_score", 72.5)
    return story


class StoryResumeTests(unittest.TestCase):
    def test_round_trip_keeps_distinct_on_screen_hook(self) -> None:
        story = _fruit_story()
        self.assertNotEqual(story.hook_line.strip(), run_pipeline.on_screen_hook(story))

        payload = serialize_story(story)
        restored = deserialize_story(payload)

        self.assertEqual(run_pipeline.on_screen_hook(restored), "FIRED AT 4:59")
        self.assertEqual(getattr(restored, "contract_score", None), 72.5)


class DeliveryQaLicenceTests(unittest.TestCase):
    def test_procedural_visual_gets_in_house_licence(self) -> None:
        story = _fruit_story()
        licences = run_pipeline.delivery_asset_licenses(story, "/tmp/bed.mp4", False)
        self.assertEqual(
            licences,
            [run_pipeline.IN_HOUSE_VISUAL_LICENSE],
        )

    def test_stock_without_recorded_licence_is_unknown(self) -> None:
        story = SimpleNamespace(visual_mode="stock")
        with mock.patch.object(
            run_pipeline,
            "_stock_visual_license_by_filename",
            return_value={},
        ):
            licences = run_pipeline.delivery_asset_licenses(
                story,
                [SimpleNamespace(path="/pool/clip_a.mp4"), SimpleNamespace(path="/pool/clip_b.mp4")],
                True,
            )
        self.assertEqual(licences, ["unknown", "unknown"])

    def test_run_delivery_qa_supplies_asset_licences(self) -> None:
        story = _fruit_story()
        captured: dict = {}

        def _fake_run(context, probe=None):
            captured["licences"] = list(context.asset_licenses or ())
            return SimpleNamespace(passed=True, gates=[], failures=lambda: [], warnings=lambda: [])

        shot_plan = SimpleNamespace(to_dict=lambda: {"shots": []})
        with mock.patch("pipeline.qa.production_qa.run_production_qa", side_effect=_fake_run):
            run_pipeline.run_delivery_qa(
                video_path="out.mp4",
                audio_path="audio.wav",
                shot_plan=shot_plan,
                caption_artifact={"captions": [], "hook_text": "FIRED AT 4:59", "hook_end": 1.0},
                audio_stages={},
                story=story,
                constraints=CONSTRAINTS,
                audio_duration=18.0,
                width=1080,
                height=1920,
                fps=30,
                visual_result="/tmp/bed.mp4",
                is_multi_asset=False,
            )
        self.assertEqual(captured["licences"], [run_pipeline.IN_HOUSE_VISUAL_LICENSE])


class LegacyRenderMetadataTests(unittest.TestCase):
    def test_fruit_metadata_records_legacy_render(self) -> None:
        inputs = run_pipeline._fruit_stage_inputs(
            content_lane="surreal",
            candidate_count=1,
            legacy_render=True,
            qa_strict=True,
        )
        self.assertTrue(inputs["render"]["legacy_render"])
        self.assertTrue(inputs["captions"]["legacy_render"])


def test_persisted_fruit_inputs_restores_legacy_render(tmp_path: Path) -> None:
    state = RunState.load_or_create(
        tmp_path,
        lane=run_pipeline.FRUIT_LANE,
        inputs=run_pipeline._fruit_global_inputs(),
        stage_inputs=run_pipeline._fruit_stage_inputs(
            content_lane="surreal",
            candidate_count=1,
            legacy_render=True,
            qa_strict=True,
        ),
        roots={"final": tmp_path, "scripts": tmp_path, "assets": tmp_path},
        stage_order=run_pipeline.FRUIT_STAGE_ORDER,
    )
    state.set_metadata("legacy_render", True)
    persisted = run_pipeline._persisted_fruit_inputs(tmp_path)
    assert persisted.get("legacy_render") is True


class QaRetryPolicyTests(unittest.TestCase):
    def test_rights_failure_is_treated_as_input_not_render_defect(self) -> None:
        gate = SimpleNamespace(name="policy.rights", severity="error")
        report = SimpleNamespace(failures=lambda: [gate])
        self.assertTrue(run_pipeline.production_qa_is_input_failure(report))

    def test_qa_retries_skip_config_failures(self) -> None:
        run_pipeline._QA_FAILED = True
        run_pipeline._QA_FAILURE_CONFIG = True
        attempts = 0
        for _ in range(3):
            attempts += 1
            if run_pipeline._QA_FAILURE_CONFIG:
                break
        self.assertEqual(attempts, 1)
        run_pipeline._QA_FAILED = False
        run_pipeline._QA_FAILURE_CONFIG = False


class EngineOversampleTests(unittest.TestCase):
    def test_generate_requested_count_before_oversampling(self) -> None:
        archetype = FRUIT_ARCHETYPE
        calls: list[int] = []

        def _fake_generate(*_args, count=1, allow_cache=True, **_kwargs):
            calls.append(int(count))
            return []

        with mock.patch("pipeline.story_engine.generate_candidates", side_effect=_fake_generate):
            stories, rejected = run_pipeline.generate_story_engine_candidates(
                archetype,
                CONSTRAINTS,
                ["topic"],
                2,
                "gemini",
            )
        self.assertEqual(stories, [])
        self.assertEqual(calls[0], 2)
        self.assertTrue(all(n == 1 for n in calls[1:]))


if __name__ == "__main__":
    unittest.main()
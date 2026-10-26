"""Tests for beat-driven PlotFlicks edit planning."""

import unittest
from types import SimpleNamespace

from pipeline.audio.timeline import AudioTimeline, TimedNarrationSegment
from pipeline.editorial_plan import build_editorial_plan
from pipeline.edit_timeline import (
    MAX_SHOT_SECONDS,
    MIN_SHOT_SECONDS,
    build_edit_timeline,
)
from pipeline.performance_plan import NarrationSegment, PerformancePlan


def make_plan():
    return PerformancePlan(
        segments=(
            NarrationSegment("hook", "The door opened.", beat_role="hook"),
            NarrationSegment(
                "middle",
                "Then the timestamp changed.",
                beat_role="escalation",
            ),
            NarrationSegment(
                "reveal",
                "It was dated tomorrow.",
                beat_role="reveal",
            ),
        ),
        visual_beats=(
            {"segment_id": "hook", "direction": "show the door", "query": "dark hallway"},
            {"segment_id": "reveal", "direction": "hold on the timestamp", "effect": "reveal"},
        ),
    )


def make_single_segment_story(role: str):
    return PerformancePlan(
        segments=(NarrationSegment("only", "One long line.", beat_role=role),),
        visual_beats=({"segment_id": "only", "direction": "wide shot", "query": "hall"},),
    )


class TestEditTimeline(unittest.TestCase):
    def test_maps_story_roles_to_measured_audio_intervals(self):
        story = SimpleNamespace(performance_plan=make_plan())
        audio = AudioTimeline(
            duration_seconds=6.0,
            segments=(
                TimedNarrationSegment("hook", 0.0, 1.0, "neutral", "hook"),
                TimedNarrationSegment("middle", 1.0, 4.5, "neutral", "escalation"),
                TimedNarrationSegment("reveal", 4.5, 6.0, "neutral", "reveal"),
            ),
        )

        timeline = build_edit_timeline(story, audio, ["a.mp4", "b.mp4", "c.mp4"])

        self.assertEqual((timeline.beats[0].start, timeline.beats[0].end), (0.0, 1.0))
        self.assertEqual(timeline.beats[0].query, "dark hallway")
        self.assertEqual(timeline.beats[-1].effect, "reveal")

    def test_does_not_schedule_effects_outside_video(self):
        story = SimpleNamespace(performance_plan=make_plan())
        audio = AudioTimeline(
            duration_seconds=2.0,
            segments=(
                TimedNarrationSegment("hook", 0.0, 0.75, "neutral", "hook"),
                TimedNarrationSegment("middle", 0.75, 1.5, "neutral", "escalation"),
                TimedNarrationSegment("reveal", 1.5, 2.0, "neutral", "reveal"),
            ),
        )

        timeline = build_edit_timeline(story, audio, ["a.mp4"])

        self.assertTrue(
            all(
                0.0 <= beat.start < beat.end <= timeline.duration_seconds
                for beat in timeline.beats
            )
        )

    def test_editorial_plan_overrides_default_effects(self):
        story = SimpleNamespace(performance_plan=make_plan())
        audio = AudioTimeline(
            duration_seconds=6.0,
            segments=(
                TimedNarrationSegment("hook", 0.0, 1.0, "neutral", "hook"),
                TimedNarrationSegment("middle", 1.0, 4.5, "neutral", "escalation"),
                TimedNarrationSegment("reveal", 4.5, 6.0, "neutral", "reveal"),
            ),
        )
        editorial_plan = build_editorial_plan(
            "plotflicks",
            6.0,
            [
                ("hook", 0.0, 1.0),
                ("setup", 1.0, 4.5),
                ("reveal", 4.5, 6.0),
            ],
        )

        timeline = build_edit_timeline(
            story,
            audio,
            ["a.mp4"],
            editorial_plan=editorial_plan,
        )

        # The 3.5s setup beat is over the 3.0s setup ceiling, so it splits into
        # two shots; the first keeps the role effect, the second stays neutral.
        self.assertEqual(
            [beat.effect for beat in timeline.beats],
            ["hook_zoom", "none", "none", "reveal"],
        )

    def test_long_segment_splits_into_retention_sized_shots(self):
        story = SimpleNamespace(performance_plan=make_single_segment_story("escalation"))
        audio = AudioTimeline(
            duration_seconds=6.0,
            segments=(
                TimedNarrationSegment("only", 0.0, 6.0, "neutral", "escalation"),
            ),
        )

        timeline = build_edit_timeline(story, audio, ["a.mp4", "b.mp4"])

        limit = MAX_SHOT_SECONDS["escalation"]
        self.assertGreater(len(timeline.beats), 1)
        self.assertTrue(all(beat.end - beat.start <= limit + 1e-9 for beat in timeline.beats))
        self.assertTrue(all(beat.end - beat.start >= MIN_SHOT_SECONDS - 1e-9 for beat in timeline.beats))
        self.assertEqual(timeline.beats[0].start, 0.0)
        self.assertEqual(timeline.beats[-1].end, 6.0)
        for previous, current in zip(timeline.beats, timeline.beats[1:]):
            self.assertAlmostEqual(previous.end, current.start, places=9)
        self.assertAlmostEqual(
            sum(beat.end - beat.start for beat in timeline.beats),
            6.0,
            places=9,
        )

    def test_split_keeps_first_effect_and_role_caption_style(self):
        story = SimpleNamespace(performance_plan=make_single_segment_story("reveal"))
        audio = AudioTimeline(
            duration_seconds=7.5,
            segments=(
                TimedNarrationSegment("only", 0.0, 7.5, "neutral", "reveal"),
            ),
        )
        editorial_plan = build_editorial_plan(
            "plotflicks",
            7.5,
            [("hook", 0.0, 0.5), ("reveal", 0.5, 7.5)],
        )

        timeline = build_edit_timeline(
            story,
            audio,
            ["a.mp4"],
            editorial_plan=editorial_plan,
        )

        self.assertGreater(len(timeline.beats), 1)
        self.assertEqual(timeline.beats[0].effect, "reveal")
        self.assertTrue(all(beat.effect != "reveal" for beat in timeline.beats[1:]))
        self.assertEqual(
            {beat.caption_style for beat in timeline.beats},
            {timeline.beats[0].caption_style},
        )
        self.assertEqual(timeline.beats[0].transition, "cut")
        self.assertTrue(all(beat.transition == "cut" for beat in timeline.beats[1:]))
        self.assertEqual(
            [beat.effect for beat in timeline.beats[1:]],
            ["none", "push_in"],
        )

    def test_consecutive_sub_beats_use_different_assets(self):
        story = SimpleNamespace(performance_plan=make_single_segment_story("escalation"))
        audio = AudioTimeline(
            duration_seconds=6.0,
            segments=(
                TimedNarrationSegment("only", 0.0, 6.0, "neutral", "escalation"),
            ),
        )

        timeline = build_edit_timeline(story, audio, ["a.mp4", "b.mp4"])

        assets = [beat.asset_path for beat in timeline.beats]
        self.assertGreater(len(assets), 1)
        for previous, current in zip(assets, assets[1:]):
            self.assertNotEqual(previous, current)
        self.assertEqual(set(assets), {"a.mp4", "b.mp4"})

    def test_short_segment_stays_a_single_shot(self):
        story = SimpleNamespace(performance_plan=make_single_segment_story("hook"))
        audio = AudioTimeline(
            duration_seconds=1.2,
            segments=(
                TimedNarrationSegment("only", 0.0, 1.2, "neutral", "hook"),
            ),
        )

        timeline = build_edit_timeline(story, audio, ["a.mp4"])

        self.assertEqual(len(timeline.beats), 1)
        self.assertEqual((timeline.beats[0].start, timeline.beats[0].end), (0.0, 1.2))


if __name__ == "__main__":
    unittest.main()

"""Tests for beat-driven PlotFlicks edit planning."""

import unittest
from types import SimpleNamespace

from pipeline.audio.timeline import AudioTimeline, TimedNarrationSegment
from pipeline.editorial_plan import build_editorial_plan
from pipeline.edit_timeline import build_edit_timeline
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

        self.assertEqual(
            [beat.effect for beat in timeline.beats],
            ["hook_zoom", "none", "reveal"],
        )


if __name__ == "__main__":
    unittest.main()

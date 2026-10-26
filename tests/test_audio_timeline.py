"""Tests for measured narration timing and caption alignment."""

import unittest

from pipeline.audio.timeline import (
    build_audio_timeline,
)
from pipeline.audio.timing import align_subtitle_script
from pipeline.performance_plan import NarrationSegment, PerformancePlan


class TestAudioTimeline(unittest.TestCase):
    def test_segmented_narration_tracks_real_durations_and_pauses(self):
        plan = PerformancePlan(
            segments=(
                NarrationSegment(
                    "hook",
                    "The door opened.",
                    pause_after=0.25,
                    beat_role="hook",
                ),
                NarrationSegment(
                    "reveal",
                    "The timestamp was tomorrow.",
                    pause_before=0.5,
                    beat_role="reveal",
                ),
            )
        )

        result = build_audio_timeline(plan, {"hook": 1.2, "reveal": 1.8})

        self.assertEqual(result.segments[0].start, 0.0)
        self.assertEqual(result.segments[0].end, 1.2)
        self.assertEqual(result.segments[1].start, 1.95)
        self.assertEqual(result.duration_seconds, 3.75)

    def test_timeline_rejects_zero_segment_duration(self):
        plan = PerformancePlan(
            segments=(NarrationSegment("hook", "The door opened.", beat_role="hook"),)
        )

        with self.assertRaisesRegex(ValueError, "duration"):
            build_audio_timeline(plan, {"hook": 0.0})

    def test_caption_intervals_use_measured_segment_bounds(self):
        timeline = build_audio_timeline(
            PerformancePlan(
                segments=(
                    NarrationSegment("hook", "The door opened.", beat_role="hook"),
                    NarrationSegment("reveal", "The timestamp changed.", beat_role="reveal"),
                )
            ),
            {"hook": 1.0, "reveal": 2.0},
        )

        captions = align_subtitle_script(
            [("The door opened.", 0.0, 1.0), ("The timestamp changed.", 1.0, 3.0)],
            source_duration=3.0,
            audio_duration=3.0,
            timeline=timeline,
        )

        self.assertEqual(captions[0], ("The door opened.", 0.0, 1.0))
        self.assertEqual(captions[1], ("The timestamp changed.", 1.0, 3.0))
        self.assertTrue(all(0.0 <= item[1] <= item[2] <= 3.0 for item in captions))

    def test_caption_count_mismatch_scales_without_reusing_final_segment(self):
        timeline = build_audio_timeline(
            PerformancePlan(
                segments=(
                    NarrationSegment("hook", "The door opened.", beat_role="hook"),
                    NarrationSegment("reveal", "The timestamp changed.", beat_role="reveal"),
                )
            ),
            {"hook": 1.0, "reveal": 3.0},
        )

        captions = align_subtitle_script(
            [
                ("The door opened.", 0.0, 1.0),
                ("The timestamp changed.", 1.0, 2.0),
                ("Would you rewind?", 2.0, 3.0),
            ],
            source_duration=3.0,
            audio_duration=4.0,
            timeline=timeline,
        )

        self.assertEqual(len(captions), 3)
        self.assertTrue(all(captions[index][2] <= captions[index + 1][1] for index in range(2)))

if __name__ == "__main__":
    unittest.main()

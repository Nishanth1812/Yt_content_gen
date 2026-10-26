"""Tests for the measured shot planner.

The planner is the only place that decides where cuts land, and production QA
fails ``video.shot_coverage`` on any gap, so these tests pin the two rules that
matter: the plan is contiguous over the measured timeline, and no shot is
longer than the cap.
"""

from __future__ import annotations

import unittest
from types import SimpleNamespace

from pipeline.audio.aligner import AlignedWord, WordAlignment
from pipeline.shot_planner import build_shot_plan, plan_from_story


def _alignment(words: list[str], step: float = 0.40) -> WordAlignment:
    """A dense alignment: one word every ``step`` seconds, 90% voiced."""
    aligned: list[AlignedWord] = []
    cursor = 0.0
    for word in words:
        aligned.append(AlignedWord(word, round(cursor, 3), round(cursor + step * 0.9, 3)))
        cursor += step
    return WordAlignment(
        words=tuple(aligned),
        script_ratio=1.0,
        method="test",
        audio_duration=round(cursor, 3),
    )


def _story() -> SimpleNamespace:
    return SimpleNamespace(
        subtitle_script=[],
        performance_plan=None,
        visual_beats=[],
    )


SENTENCES = (
    "The banana signed the form. "
    "Then the printer jammed twice. "
    "The pineapple walked in wearing my badge. "
    "I checked the photo at nine fifteen. "
    "The photo was never mine."
).split()


class SentenceFallbackTests(unittest.TestCase):
    def setUp(self) -> None:
        self.alignment = _alignment(list(SENTENCES))
        self.duration = self.alignment.audio_duration

    def test_sentence_fallback_plan_is_contiguous(self) -> None:
        plan = build_shot_plan(
            self.alignment, _story(), ["asset.mp4"], self.duration
        )

        self.assertEqual(plan.validate(), [])
        self.assertGreaterEqual(len(plan.shots), 2)
        self.assertEqual(plan.shots[0].start, 0.0)
        self.assertAlmostEqual(plan.shots[-1].end, self.duration, places=3)
        for previous, following in zip(plan.shots, plan.shots[1:]):
            self.assertAlmostEqual(previous.end, following.start, places=3)

    def test_every_shot_has_a_known_vocabulary(self) -> None:
        plan = build_shot_plan(
            self.alignment, _story(), ["asset.mp4"], self.duration
        )

        for shot in plan.shots:
            self.assertIn(shot.motion, {"push_in", "pull_out", "pan_left", "pan_right", "static"})
            self.assertIn(shot.transition, {"cut", "crossfade", "dip_to_black"})
            self.assertIn(shot.grade, {"default", "warm", "cool", "none"})
            self.assertTrue(shot.caption_text)

    def test_empty_alignment_still_produces_a_legal_plan(self) -> None:
        plan = build_shot_plan(None, _story(), ["asset.mp4"], 9.0, max_shot_seconds=4.0)

        self.assertEqual(plan.validate(), [])
        self.assertAlmostEqual(plan.shots[-1].end, 9.0, places=3)
        self.assertGreaterEqual(len(plan.shots), 3)

    def test_plan_from_story_is_an_alias(self) -> None:
        plan = plan_from_story(self.alignment, _story(), ["asset.mp4"], self.duration)

        self.assertEqual(plan.validate(), [])

    def test_rejects_zero_duration(self) -> None:
        with self.assertRaises(ValueError):
            build_shot_plan(self.alignment, _story(), ["asset.mp4"], 0.0)

    def test_rejects_missing_assets(self) -> None:
        with self.assertRaises(ValueError):
            build_shot_plan(self.alignment, _story(), [], self.duration)


class OverCapTests(unittest.TestCase):
    def test_long_windows_are_split_under_the_cap(self) -> None:
        # No punctuation at all: the planner must still split at the cap.
        alignment = _alignment([f"word{index}" for index in range(30)], step=0.4)
        duration = alignment.audio_duration
        plan = build_shot_plan(
            alignment,
            _story(),
            ["asset.mp4"],
            duration,
            max_shot_seconds=4.0,
            min_shot_seconds=0.8,
        )

        self.assertEqual(plan.validate(), [])
        self.assertGreater(len(plan.shots), 1)
        for shot in plan.shots:
            self.assertLessEqual(
                round(shot.end - shot.start, 3), 4.0, f"shot too long: {shot}"
            )

    def test_measured_duration_wins_at_the_tail(self) -> None:
        alignment = _alignment([f"word{index}" for index in range(13)], step=0.5)
        duration = 6.37
        plan = build_shot_plan(
            alignment, _story(), ["asset.mp4"], duration, max_shot_seconds=4.0
        )

        self.assertEqual(plan.validate(), [])
        self.assertAlmostEqual(plan.shots[-1].end, duration, places=3)


class AssetAssignmentTests(unittest.TestCase):
    def test_single_asset_gets_distinct_source_offsets(self) -> None:
        alignment = _alignment([f"word{index}" for index in range(30)], step=0.4)
        plan = build_shot_plan(
            alignment,
            _story(),
            ["only.mp4"],
            alignment.audio_duration,
            max_shot_seconds=4.0,
        )

        self.assertGreater(len(plan.shots), 1)
        offsets = [shot.source_in for shot in plan.shots]
        self.assertEqual(len(set(offsets)), len(offsets), offsets)
        for shot in plan.shots:
            self.assertGreaterEqual(shot.source_in, 0.0)

    def test_assets_are_used_round_robin(self) -> None:
        alignment = _alignment([f"word{index}" for index in range(30)], step=0.4)
        assets = ["a.mp4", "b.mp4", "c.mp4"]
        plan = build_shot_plan(
            alignment, _story(), assets, alignment.audio_duration, max_shot_seconds=4.0
        )

        used = [shot.asset_path for shot in plan.shots[:3]]
        self.assertEqual(used, assets)

    def test_sequential_asset_reads_the_timeline_not_a_take(self) -> None:
        alignment = _alignment([f"word{index}" for index in range(30)], step=0.4)
        plan = build_shot_plan(
            alignment,
            _story(),
            ["bed.mp4"],
            alignment.audio_duration,
            max_shot_seconds=4.0,
            sequential_asset=True,
        )

        for shot in plan.shots:
            self.assertAlmostEqual(shot.source_in, shot.start, places=3)


if __name__ == "__main__":
    unittest.main()

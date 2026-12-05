from dataclasses import FrozenInstanceError

import pytest

from pipeline.edit_timeline import Timeline, TimelineInterval, TimelineValidationError, validate_timeline
from pipeline.render.shot_plan import Shot, ShotPlan, timeline_from_shot_plan


def test_shot_plan_compilation_is_deterministic_and_maps_source_offset():
    plan = ShotPlan(shots=(Shot(asset_path="clip.mp4", start=0, end=5, source_in=60),), duration=5)
    first = timeline_from_shot_plan(plan)
    second = timeline_from_shot_plan(plan)
    assert first == second
    interval = first.visuals[0]
    assert (interval.source_in_ms, interval.source_out_ms) == (60_000, 65_000)
    assert (interval.destination_start_ms, interval.destination_end_ms) == (0, 5_000)


def test_timeline_and_intervals_are_immutable():
    timeline = Timeline(duration_ms=100, visuals=(TimelineInterval(0, 100, 0, 100, "clip"),))
    with pytest.raises((FrozenInstanceError, AttributeError, TypeError)):
        timeline.duration_ms = 200


@pytest.mark.parametrize("interval", [
    TimelineInterval(-1, 10, 0, 11, "clip"),
    TimelineInterval(10, 0, 0, 10, "clip"),
    TimelineInterval(0, 10, -1, 9, "clip"),
    TimelineInterval(0, 11, 0, 10, "clip"),
])
def test_invalid_intervals_fail(interval):
    with pytest.raises(TimelineValidationError):
        validate_timeline(Timeline(duration_ms=10, visuals=(interval,)))


def test_unexplained_gap_fails_but_explicit_hold_survives():
    gap = Timeline(duration_ms=1100, visuals=(TimelineInterval(0, 500, 0, 500, "a"), TimelineInterval(0, 500, 600, 1100, "b")))
    with pytest.raises(TimelineValidationError):
        validate_timeline(gap)
    plan = ShotPlan(shots=(Shot(asset_path="clip.mp4", start=0, end=1, source_in=0),), duration=1)
    timeline = timeline_from_shot_plan(plan, holds=((900, 1000),))
    assert timeline.holds[0].duration_ms == 100

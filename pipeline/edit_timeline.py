"""Beat-driven visual edit plan built from measured narration timing."""

from __future__ import annotations

from dataclasses import dataclass
from math import ceil
from typing import Any, Iterable

from pipeline.audio.timeline import AudioTimeline
from pipeline.editorial_plan import EditorialBeat, EditorialPlan, build_editorial_plan
from pipeline.performance_plan import PerformancePlan


# Retention ceilings: no single static shot should outlive the viewer's attention
# for its production role.  One measured narration segment can therefore produce
# several edit beats that cover the same audio.
MAX_SHOT_SECONDS = {
    # plotflicks
    "hook": 1.6,
    "setup": 3.0,
    "context": 3.0,
    "escalation": 2.2,
    "turn": 2.2,
    "reveal": 3.0,
    "reframe": 3.0,
    # clipnova
    "anticipation": 2.2,
    "action": 2.2,
    "reaction": 2.2,
    "payoff": 3.0,
}
DEFAULT_MAX_SHOT_SECONDS = 3.0
# Never cut faster than this inside one narration segment; below it the viewer
# reads the cuts as flicker and captions outrun the voice.
MIN_SHOT_SECONDS = 0.8


class TimelineValidationError(ValueError):
    """Raised when an edit timeline cannot be rendered safely."""


@dataclass(frozen=True)
class TimelineInterval:
    source_in_ms: int
    source_out_ms: int
    destination_start_ms: int
    destination_end_ms: int
    asset_path: str

    @property
    def duration_ms(self) -> int:
        return self.destination_end_ms - self.destination_start_ms


@dataclass(frozen=True)
class TimelineHold:
    start_ms: int
    end_ms: int

    @property
    def duration_ms(self) -> int:
        return self.end_ms - self.start_ms


@dataclass(frozen=True)
class Timeline:
    duration_ms: int
    visuals: tuple[TimelineInterval, ...]
    holds: tuple[TimelineHold, ...] = ()


def validate_timeline(timeline: Timeline) -> None:
    """Validate half-open source and destination ranges and full visual coverage."""
    if timeline.duration_ms <= 0:
        raise TimelineValidationError("timeline duration must be positive")
    segments = sorted((v.destination_start_ms, v.destination_end_ms) for v in timeline.visuals)
    for v in timeline.visuals:
        if v.source_in_ms < 0 or v.source_out_ms <= v.source_in_ms:
            raise TimelineValidationError("invalid source interval")
        if v.destination_start_ms < 0 or v.destination_end_ms <= v.destination_start_ms:
            raise TimelineValidationError("invalid destination interval")
        if v.source_out_ms - v.source_in_ms != v.duration_ms:
            raise TimelineValidationError("source and destination durations differ")
    cursor = 0
    for start, end in segments:
        if start < cursor:
            raise TimelineValidationError("overlapping destination intervals")
        if start > cursor:
            raise TimelineValidationError(f"unexplained visual gap of {start - cursor} ms")
        if end <= start:
            raise TimelineValidationError("invalid hold interval")
        cursor = end
    if cursor != timeline.duration_ms:
        raise TimelineValidationError("unexplained visual gap at timeline end")
    for hold in timeline.holds:
        if hold.start_ms < 0 or hold.end_ms <= hold.start_ms or hold.end_ms > timeline.duration_ms:
            raise TimelineValidationError("invalid explicit hold interval")


@dataclass(frozen=True)
class EditBeat:
    start: float
    end: float
    asset_path: str
    direction: str
    query: str
    transition: str
    effect: str
    caption_style: str


@dataclass(frozen=True)
class EditTimeline:
    duration_seconds: float
    beats: tuple[EditBeat, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "duration_seconds": self.duration_seconds,
            "beats": [
                {
                    "start": beat.start,
                    "end": beat.end,
                    "asset_path": beat.asset_path,
                    "direction": beat.direction,
                    "query": beat.query,
                    "transition": beat.transition,
                    "effect": beat.effect,
                    "caption_style": beat.caption_style,
                }
                for beat in self.beats
            ],
        }


def _visual_metadata(plan: PerformancePlan, segment_id: str, index: int) -> dict[str, Any]:
    for beat in plan.visual_beats:
        if str(beat.get("segment_id", "")).strip() == segment_id:
            return dict(beat)
    if index < len(plan.visual_beats):
        return dict(plan.visual_beats[index])
    return {}


def _default_effect(role: str) -> str:
    return {
        "hook": "hook_zoom",
        "escalation": "push_in",
        "turn": "pattern_interrupt",
        "reveal": "reveal",
        "reframe": "reveal",
    }.get(role, "none")


def _default_caption_style(role: str, index: int) -> str:
    if index == 0 or role == "hook":
        return "hook"
    if role in {"reveal", "reframe"}:
        return "reveal"
    return "kinetic"


def _build_plotflicks_editorial_plan(
    story: Any,
    audio_timeline: AudioTimeline,
) -> EditorialPlan:
    plan = getattr(story, "performance_plan", None)
    plan_segments = plan.segments if isinstance(plan, PerformancePlan) else ()
    segment_roles = {segment.segment_id: segment.beat_role for segment in plan_segments}
    intervals = [
        (
            segment_roles.get(timed.segment_id, timed.beat_role),
            timed.start,
            timed.end,
        )
        for timed in audio_timeline.segments
    ]
    return build_editorial_plan(
        "plotflicks",
        audio_timeline.duration_seconds,
        intervals,
    )


def _split_interval(
    start: float,
    end: float,
    max_shot_seconds: float,
    min_shot_seconds: float = MIN_SHOT_SECONDS,
) -> tuple[tuple[float, float], ...]:
    """Split one interval into near-equal contiguous shots within length limits."""
    duration = float(end) - float(start)
    limit = max(float(max_shot_seconds), 1e-6)
    floor = max(float(min_shot_seconds), 1e-6)
    if duration <= limit or duration <= floor:
        return ((float(start), float(end)),)

    count = max(1, int(ceil(duration / limit - 1e-9)))
    while count > 1 and duration / count < floor:
        count -= 1
    if count <= 1:
        return ((float(start), float(end)),)

    step = duration / count
    bounds = [float(start) + step * index for index in range(count)]
    bounds.append(float(end))
    return tuple(
        (bounds[index], bounds[index + 1]) for index in range(count)
    )


def _beat_for_interval(
    editorial_plan: EditorialPlan,
    start: float,
    end: float,
) -> EditorialBeat:
    midpoint = (start + end) / 2.0
    for beat in editorial_plan.beats:
        if beat.start <= midpoint <= beat.end:
            return beat
    return min(
        editorial_plan.beats,
        key=lambda beat: abs(((beat.start + beat.end) / 2.0) - midpoint),
    )


def build_edit_timeline(
    story: Any,
    audio_timeline: AudioTimeline,
    assets: Iterable[str],
    editorial_plan: EditorialPlan | None = None,
) -> EditTimeline:
    """Map production beats to measured intervals and selected assets.

    A measured narration segment produces one beat per retention-sized shot
    (``MAX_SHOT_SECONDS`` per role).  Sub-beats partition their segment exactly,
    so the beats stay contiguous and together cover the same audio; only the
    first sub-beat carries the role's transition/effect, and assets advance one
    per sub-beat so neighbouring shots never repeat the same visual.
    """
    plan = getattr(story, "performance_plan", None)
    if not isinstance(plan, PerformancePlan):
        raise ValueError("Edit timeline requires a PerformancePlan")
    if not audio_timeline.segments:
        raise ValueError("Edit timeline requires measured audio segments")

    plan_segments = {segment.segment_id: segment for segment in plan.segments}
    active_editorial_plan = editorial_plan or _build_plotflicks_editorial_plan(
        story,
        audio_timeline,
    )
    asset_paths = [str(asset) for asset in assets if str(asset).strip()]
    beats: list[EditBeat] = []
    asset_cursor = 0
    for index, timed in enumerate(audio_timeline.segments):
        source = plan_segments.get(timed.segment_id)
        role = source.beat_role if source else timed.beat_role
        metadata = _visual_metadata(plan, timed.segment_id, index)
        direction = str(metadata.get("direction", "")).strip() or f"{role} visual beat"
        query = str(metadata.get("query", "")).strip()
        start = max(0.0, min(audio_timeline.duration_seconds, timed.start))
        end = max(start, min(audio_timeline.duration_seconds, timed.end))
        if end <= start:
            continue
        editorial_beat = _beat_for_interval(active_editorial_plan, start, end)
        shot_limit = MAX_SHOT_SECONDS.get(role, DEFAULT_MAX_SHOT_SECONDS)
        for shot_index, (shot_start, shot_end) in enumerate(
            _split_interval(start, end, shot_limit)
        ):
            asset_path = (
                asset_paths[asset_cursor % len(asset_paths)] if asset_paths else ""
            )
            asset_cursor += 1
            if shot_index == 0:
                transition = editorial_beat.transition
                effect = editorial_beat.effect
                caption_style = editorial_beat.caption_style
            else:
                # Only the first shot opens the segment; later cuts stay hard and
                # alternate push-in / neutral so consecutive cuts do not repeat.
                transition = "cut"
                effect = "none" if shot_index % 2 == 1 else "push_in"
                caption_style = editorial_beat.caption_style
            beats.append(
                EditBeat(
                    start=shot_start,
                    end=shot_end,
                    asset_path=asset_path,
                    direction=direction,
                    query=query,
                    transition=transition,
                    effect=effect,
                    caption_style=caption_style,
                )
            )

    return EditTimeline(
        duration_seconds=float(audio_timeline.duration_seconds),
        beats=tuple(beats),
    )

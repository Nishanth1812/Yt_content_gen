"""Beat-driven visual edit plan built from measured narration timing."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable

from pipeline.audio.timeline import AudioTimeline, TimedNarrationSegment
from pipeline.performance_plan import PerformancePlan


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


def build_edit_timeline(
    story: Any,
    audio_timeline: AudioTimeline,
    assets: Iterable[str],
) -> EditTimeline:
    """Map production beats to measured intervals and selected assets."""
    plan = getattr(story, "performance_plan", None)
    if not isinstance(plan, PerformancePlan):
        raise ValueError("Edit timeline requires a PerformancePlan")
    if not audio_timeline.segments:
        raise ValueError("Edit timeline requires measured audio segments")

    plan_segments = {segment.segment_id: segment for segment in plan.segments}
    asset_paths = [str(asset) for asset in assets if str(asset).strip()]
    beats: list[EditBeat] = []
    for index, timed in enumerate(audio_timeline.segments):
        source = plan_segments.get(timed.segment_id)
        role = source.beat_role if source else timed.beat_role
        metadata = _visual_metadata(plan, timed.segment_id, index)
        effect = str(metadata.get("effect", "")).strip() or _default_effect(role)
        transition = str(metadata.get("transition", "")).strip()
        if not transition:
            transition = "cut" if index == 0 else "crossfade"
        direction = str(metadata.get("direction", "")).strip() or f"{role} visual beat"
        query = str(metadata.get("query", "")).strip()
        start = max(0.0, min(audio_timeline.duration_seconds, timed.start))
        end = max(start, min(audio_timeline.duration_seconds, timed.end))
        if end <= start:
            continue
        beats.append(
            EditBeat(
                start=start,
                end=end,
                asset_path=asset_paths[index % len(asset_paths)] if asset_paths else "",
                direction=direction,
                query=query,
                transition=transition,
                effect=effect,
                caption_style=_default_caption_style(role, index),
            )
        )

    return EditTimeline(
        duration_seconds=float(audio_timeline.duration_seconds),
        beats=tuple(beats),
    )

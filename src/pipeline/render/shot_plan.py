"""Measured shot plan data model for the FFmpeg short renderer.

A :class:`ShotPlan` is the contract between whoever *measures* the edit (beat
detection, asset selection, caption timing) and the renderer.  It carries
absolute timeline positions so the renderer never has to guess pacing: it only
normalises, joins and composites.  Everything here is plain data (frozen
dataclasses, JSON round-trippable) so a plan can be written next to a run's
artifacts and replayed later.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

MOTIONS: tuple[str, ...] = ("push_in", "pull_out", "pan_left", "pan_right", "static")
TRANSITIONS: tuple[str, ...] = ("cut", "crossfade", "dip_to_black")
GRADES: tuple[str, ...] = ("default", "warm", "cool", "none")

#: Tolerance (seconds) allowed between one shot's end and the next shot's start.
CONTIGUITY_TOLERANCE = 0.05


@dataclass(frozen=True)
class Shot:
    """A single asset occupying ``[start, end)`` on the finished video timeline."""

    asset_path: str
    start: float
    end: float
    motion: str = "push_in"
    transition: str = "cut"
    transition_duration: float = 0.20
    grade: str = "default"
    source_in: float = 0.0
    beat_role: str = ""
    caption_text: str = ""

    @property
    def duration(self) -> float:
        """Timeline length of the shot in seconds."""
        return max(0.0, float(self.end) - float(self.start))

    def to_dict(self) -> dict[str, Any]:
        """Serialise to plain JSON-compatible data."""
        return {
            "asset_path": self.asset_path,
            "start": self.start,
            "end": self.end,
            "motion": self.motion,
            "transition": self.transition,
            "transition_duration": self.transition_duration,
            "grade": self.grade,
            "source_in": self.source_in,
            "beat_role": self.beat_role,
            "caption_text": self.caption_text,
        }

    @classmethod
    def from_dict(cls, payload: Any) -> "Shot":
        """Rebuild a shot from :meth:`to_dict` output, tolerating missing keys."""
        data = dict(payload or {})
        return cls(
            asset_path=str(data.get("asset_path", "")),
            start=float(data.get("start", 0.0)),
            end=float(data.get("end", 0.0)),
            motion=str(data.get("motion", "push_in")),
            transition=str(data.get("transition", "cut")),
            transition_duration=float(data.get("transition_duration", 0.20)),
            grade=str(data.get("grade", "default")),
            source_in=float(data.get("source_in", 0.0)),
            beat_role=str(data.get("beat_role", "")),
            caption_text=str(data.get("caption_text", "")),
        )


@dataclass(frozen=True)
class ShotPlan:
    """Ordered shots plus the deliverable geometry they should be rendered at."""

    shots: tuple[Shot, ...]
    duration: float
    width: int = 1080
    height: int = 1920
    fps: int = 30

    @property
    def shot_duration_sum(self) -> float:
        """Sum of the individual shot durations (before transitions overlap)."""
        return sum(shot.duration for shot in self.shots)

    def to_dict(self) -> dict[str, Any]:
        """Serialise to plain JSON-compatible data."""
        return {
            "shots": [shot.to_dict() for shot in self.shots],
            "duration": self.duration,
            "width": self.width,
            "height": self.height,
            "fps": self.fps,
        }

    @classmethod
    def from_dict(cls, payload: Any) -> "ShotPlan":
        """Rebuild a plan from :meth:`to_dict` output, tolerating missing keys."""
        data = dict(payload or {})
        raw_shots = data.get("shots") or ()
        shots = tuple(Shot.from_dict(item) for item in raw_shots)
        duration = data.get("duration")
        if duration is None:
            duration = max((shot.end for shot in shots), default=0.0)
        return cls(
            shots=shots,
            duration=float(duration),
            width=int(data.get("width", 1080)),
            height=int(data.get("height", 1920)),
            fps=int(data.get("fps", 30)),
        )

    def validate(self) -> list[str]:
        """Return human-readable problems with the plan; empty list means ok."""
        problems: list[str] = []
        if not self.shots:
            problems.append("plan contains no shots")
            return problems
        if self.width <= 0 or self.height <= 0:
            problems.append(f"invalid frame size {self.width}x{self.height}")
        if self.fps <= 0:
            problems.append(f"invalid fps {self.fps}")
        if float(self.duration) <= 0.0:
            problems.append("plan duration must be positive")

        previous_end: float | None = None
        for index, shot in enumerate(self.shots):
            label = f"shot {index}"
            if not str(shot.asset_path or "").strip():
                problems.append(f"{label} has no asset_path")
            if shot.end <= shot.start:
                problems.append(
                    f"{label} ends at or before it starts "
                    f"(start={shot.start:.3f}s, end={shot.end:.3f}s)"
                )
            if shot.start < -CONTIGUITY_TOLERANCE:
                problems.append(f"{label} starts before zero ({shot.start:.3f}s)")
            if shot.motion not in MOTIONS:
                problems.append(
                    f"{label} has unknown motion {shot.motion!r} "
                    f"(expected one of {', '.join(MOTIONS)})"
                )
            if shot.transition not in TRANSITIONS:
                problems.append(
                    f"{label} has unknown transition {shot.transition!r} "
                    f"(expected one of {', '.join(TRANSITIONS)})"
                )
            if shot.grade not in GRADES:
                problems.append(
                    f"{label} has unknown grade {shot.grade!r} "
                    f"(expected one of {', '.join(GRADES)})"
                )
            if shot.transition_duration < 0.0:
                problems.append(f"{label} has a negative transition_duration")
            if previous_end is not None:
                gap = float(shot.start) - previous_end
                if gap > CONTIGUITY_TOLERANCE:
                    problems.append(
                        f"coverage gap of {gap:.3f}s before {label} "
                        f"(previous shot ends at {previous_end:.3f}s, "
                        f"{label} starts at {shot.start:.3f}s)"
                    )
                elif gap < -CONTIGUITY_TOLERANCE:
                    problems.append(
                        f"{label} overlaps the previous shot by {-gap:.3f}s "
                        f"(previous ends at {previous_end:.3f}s, "
                        f"{label} starts at {shot.start:.3f}s)"
                    )
            previous_end = max(previous_end or shot.end, shot.end)

        last_end = float(self.shots[-1].end)
        if self.duration - last_end > CONTIGUITY_TOLERANCE:
            problems.append(
                f"coverage gap at the end of the plan: last shot ends at "
                f"{last_end:.3f}s but duration is {float(self.duration):.3f}s"
            )
        if last_end - self.duration > CONTIGUITY_TOLERANCE:
            problems.append(
                f"last shot overruns the plan by {last_end - float(self.duration):.3f}s"
            )
        return problems


def timeline_from_shot_plan(plan: ShotPlan, holds: tuple[tuple[int, int], ...] = ()):
    """Compile a measured shot plan into immutable integer-millisecond ranges."""
    from pipeline.edit_timeline import Timeline, TimelineHold, TimelineInterval, TimelineValidationError, validate_timeline

    problems = plan.validate()
    if problems:
        raise TimelineValidationError("; ".join(problems))
    visuals = tuple(
        TimelineInterval(
            source_in_ms=round(shot.source_in * 1000),
            source_out_ms=round((shot.source_in + shot.duration) * 1000),
            destination_start_ms=round(shot.start * 1000),
            destination_end_ms=round(shot.end * 1000),
            asset_path=shot.asset_path,
        )
        for shot in plan.shots
    )
    timeline = Timeline(
        duration_ms=round(plan.duration * 1000),
        visuals=visuals,
        holds=tuple(TimelineHold(int(start), int(end)) for start, end in holds),
    )
    validate_timeline(timeline)
    return timeline

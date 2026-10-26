"""Shared, role-based editing decisions for generated vertical videos."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable


_PIPELINES = {"plotflicks", "clipnova"}
_ROLE_POLICIES = {
    "plotflicks": {
        "hook": ("cut", "hook_zoom", "hook", 0.05),
        "setup": ("crossfade", "none", "kinetic", 0.03),
        "escalation": ("cut", "push_in", "kinetic", 0.04),
        "turn": ("cut", "pattern_interrupt", "kinetic", 0.04),
        "reveal": ("cut", "reveal", "reveal", 0.02),
        "reframe": ("crossfade", "none", "reveal", 0.02),
        "context": ("cut", "none", "kinetic", 0.03),
    },
    "clipnova": {
        "context": ("cut", "none", "hook", 0.02),
        "anticipation": ("cut", "none", "kinetic", 0.02),
        "action": ("cut", "action_punch_in", "kinetic", 0.04),
        "reaction": ("cut", "none", "kinetic", 0.02),
        "payoff": ("crossfade", "none", "reveal", 0.01),
    },
}
_DEFAULT_POLICY = ("cut", "none", "kinetic", 0.03)
# The opening beat always uses the hook policy, even for pipelines (clipnova)
# that do not declare one, so the first frame punches in.
_HOOK_POLICY = ("cut", "hook_zoom", "hook", 0.05)
# The closing beat always lands on the pipeline's payoff role.
_FINAL_ROLE_BY_PIPELINE = {"plotflicks": "reveal", "clipnova": "payoff"}
# Beats shorter than this cannot carry a caption card or a readable cut.
MIN_BEAT_SECONDS = 0.3
# Tolerance used when checking that consecutive beats touch exactly.
_CONTIGUITY_TOLERANCE_SECONDS = 1e-3


@dataclass(frozen=True)
class EditorialBeat:
    """One time-bounded edit decision with a named production role."""

    start: float
    end: float
    role: str
    transition: str = "cut"
    effect: str = "none"
    caption_style: str = "kinetic"
    motion_limit: float = 0.03

    def to_dict(self) -> dict[str, Any]:
        return {
            "start": self.start,
            "end": self.end,
            "role": self.role,
            "transition": self.transition,
            "effect": self.effect,
            "caption_style": self.caption_style,
            "motion_limit": self.motion_limit,
        }


@dataclass(frozen=True)
class EditorialPlan:
    """Validated edit guidance that renderers can consume independently."""

    pipeline: str
    duration_seconds: float
    beats: tuple[EditorialBeat, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "pipeline": self.pipeline,
            "duration_seconds": self.duration_seconds,
            "beats": [beat.to_dict() for beat in self.beats],
        }


@dataclass(frozen=True)
class EditorialPlanValidationResult:
    passed: bool
    reason: str
    errors: tuple[str, ...] = ()


def _make_beat(pipeline: str, role: str, start: float, end: float) -> EditorialBeat:
    normalized_role = str(role or "context").strip().lower() or "context"
    policy = _ROLE_POLICIES[pipeline].get(normalized_role)
    if policy is None:
        policy = _HOOK_POLICY if normalized_role == "hook" else _DEFAULT_POLICY
    transition, effect, caption_style, motion_limit = policy
    return EditorialBeat(
        start=start,
        end=end,
        role=normalized_role,
        transition=transition,
        effect=effect,
        caption_style=caption_style,
        motion_limit=motion_limit,
    )


def build_editorial_plan(
    pipeline: str,
    duration_seconds: float,
    intervals: Iterable[tuple[str, float, float]],
) -> EditorialPlan:
    """Normalize editorial intervals into a renderer-safe plan.

    Caller roles are preserved, except that the plan always opens on a hook and
    always closes on the pipeline's payoff role.  A single-beat plan keeps the
    hook: there is no room to stage both a hook and a reveal.
    """
    normalized_pipeline = str(pipeline).strip().lower()
    if normalized_pipeline not in _PIPELINES:
        raise ValueError(f"Unsupported editorial pipeline: {pipeline!r}")

    duration = max(0.01, float(duration_seconds))
    beats: list[EditorialBeat] = []
    for role, raw_start, raw_end in intervals:
        start = max(0.0, min(duration, float(raw_start)))
        end = max(0.0, min(duration, float(raw_end)))
        if end <= start:
            continue
        beats.append(_make_beat(normalized_pipeline, role, start, end))

    if not beats:
        beats.append(_make_beat(normalized_pipeline, "hook", 0.0, duration))

    if beats[0].role != "hook":
        beats[0] = _make_beat(normalized_pipeline, "hook", beats[0].start, beats[0].end)
    final_role = _FINAL_ROLE_BY_PIPELINE[normalized_pipeline]
    if len(beats) > 1 and beats[-1].role != final_role:
        beats[-1] = _make_beat(
            normalized_pipeline,
            final_role,
            beats[-1].start,
            beats[-1].end,
        )

    return EditorialPlan(
        pipeline=normalized_pipeline,
        duration_seconds=duration,
        beats=tuple(beats),
    )


def validate_editorial_plan(plan: EditorialPlan | None) -> EditorialPlanValidationResult:
    """Return explicit validation errors without modifying the supplied plan."""
    if plan is None:
        return EditorialPlanValidationResult(False, "Editorial plan is missing", ("plan",))
    if plan.pipeline not in _PIPELINES:
        return EditorialPlanValidationResult(False, "Editorial plan has an unsupported pipeline", ("pipeline",))
    if plan.duration_seconds <= 0.0:
        return EditorialPlanValidationResult(False, "Editorial plan has no duration", ("duration",))
    if not plan.beats:
        return EditorialPlanValidationResult(False, "Editorial plan has no beats", ("beats",))

    errors: list[str] = []
    for index, beat in enumerate(plan.beats):
        if not 0.0 <= beat.start < beat.end <= plan.duration_seconds:
            errors.append(f"beat {index} is outside the plan duration")
        if beat.end - beat.start < MIN_BEAT_SECONDS:
            errors.append(
                f"beat {index} is shorter than {MIN_BEAT_SECONDS:g}s"
            )
        if not beat.role:
            errors.append(f"beat {index} has no role")
        if not 0.0 <= beat.motion_limit <= 0.10:
            errors.append(f"beat {index} has an invalid motion limit")

    for index in range(1, len(plan.beats)):
        previous = plan.beats[index - 1]
        current = plan.beats[index]
        if current.start < previous.end - _CONTIGUITY_TOLERANCE_SECONDS:
            errors.append(f"beat {index} overlaps beat {index - 1}")
        elif current.start > previous.end + _CONTIGUITY_TOLERANCE_SECONDS:
            errors.append(f"beat {index} does not continue beat {index - 1}")

    if errors:
        return EditorialPlanValidationResult(False, errors[0], tuple(errors))
    return EditorialPlanValidationResult(True, "Editorial plan is valid")

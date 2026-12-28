"""Validated production plan shared by narration, editing, and QA."""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from typing import Any, Mapping


_SENTENCE_PATTERN = re.compile(r"(?<=[.!?])\s+")
_MAX_PAUSE_SECONDS = 2.0
_BEAT_ROLES = {"hook", "setup", "escalation", "turn", "reveal", "reframe"}
_FALLBACK_CUES = {
    "hook": ("curious, hushed", "measured", 0.65, 0.0, 0.12),
    "setup": ("observational", "natural", 0.40, 0.0, 0.05),
    "escalation": ("uneasy, increasingly urgent", "tight", 0.70, 0.0, 0.08),
    "turn": ("suddenly alarmed", "sharper", 0.82, 0.04, 0.10),
    "reveal": ("quietly horrified", "slow, deliberate", 0.92, 0.08, 0.18),
    "reframe": ("low, reflective", "softly deliberate", 0.68, 0.06, 0.0),
}


def _tts_prosody(text: str) -> str:
    """Conservative TTS-only pacing cues; never changes the words themselves.

    A run-on clause split and an em-dash pause after a short punchy beat give
    Fish Audio natural breath points to follow. The original segment text (kept
    on ``NarrationSegment.text``) is still what captions and alignment use.
    """
    sentences = [s for s in re.split(r"(?<=[.!?…])\s+", text.strip()) if s]
    if not sentences:
        return text
    expanded: list[str] = []
    for sentence in sentences:
        match = re.search(r",\s+(and|but)\s+", sentence) if len(sentence.split()) > 12 else None
        if match is None:
            expanded.append(sentence)
            continue
        rest = sentence[match.end():]
        expanded.append(f"{sentence[:match.start()].rstrip()}.")
        expanded.append(rest[:1].upper() + rest[1:])
    parts = [expanded[0]]
    for previous, sentence in zip(expanded, expanded[1:]):
        if parts[-1] == previous and len(previous.split()) <= 5:
            parts[-1] = previous.rstrip(".!?…") + " \u2014"
            parts.append(sentence[:1].lower() + sentence[1:])
        else:
            parts.append(sentence)
    return " ".join(parts)


@dataclass(frozen=True)
class NarrationSegment:
    """One spoken production beat with a controlled delivery direction."""

    segment_id: str
    text: str
    emotion: str = "neutral"
    delivery: str = "natural"
    intensity: float = 0.5
    pause_before: float = 0.0
    pause_after: float = 0.0
    emphasis: tuple[str, ...] = ()
    beat_role: str = "setup"

    def cue_text(self) -> str:
        """Return Fish Audio S2-compatible text without leaking raw cue syntax.

        The text gets a light micro-pacing pass so the synthesiser has natural
        breath/pause cues to follow; the original ``text`` is kept for captions
        and alignment. The cue tag is added after pacing so the tag itself is
        never rewritten.
        """
        text = _tts_prosody(self.text.strip())
        cue = re.sub(r"[\[\]\r\n]", " ", self.emotion).strip()
        cue = re.sub(r"\s+", " ", cue)
        if not cue or cue.lower() == "neutral":
            return text
        return f"[{cue}] {text}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.segment_id,
            "text": self.text,
            "emotion": self.emotion,
            "delivery": self.delivery,
            "intensity": self.intensity,
            "pause_before": self.pause_before,
            "pause_after": self.pause_after,
            "emphasis": list(self.emphasis),
            "beat_role": self.beat_role,
        }


@dataclass(frozen=True)
class PlanValidationResult:
    passed: bool
    reason: str
    errors: tuple[str, ...] = ()


@dataclass(frozen=True)
class PerformancePlan:
    """Narration and production cues derived from a story contract."""

    segments: tuple[NarrationSegment, ...] = ()
    visual_beats: tuple[dict[str, Any], ...] = ()
    audio_cues: tuple[dict[str, Any], ...] = ()
    loop_trigger: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "segments": [segment.to_dict() for segment in self.segments],
            "visual_beats": [dict(beat) for beat in self.visual_beats],
            "audio_cues": [dict(cue) for cue in self.audio_cues],
            "loop_trigger": self.loop_trigger,
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any] | None) -> "PerformancePlan | None":
        if not isinstance(payload, Mapping):
            return None
        raw_segments = payload.get("segments", [])
        segments: list[NarrationSegment] = []
        if isinstance(raw_segments, list):
            for raw in raw_segments:
                if not isinstance(raw, Mapping):
                    continue
                segments.append(_segment_from_payload(raw, len(segments)))
        visual_beats = _mapping_tuple(payload.get("visual_beats"))
        audio_cues = _mapping_tuple(payload.get("audio_cues"))
        return cls(
            segments=tuple(segments),
            visual_beats=visual_beats,
            audio_cues=audio_cues,
            loop_trigger=str(payload.get("loop_trigger", "")).strip(),
        )


def _clamp_float(value: Any, default: float, minimum: float, maximum: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        number = default
    return max(minimum, min(maximum, number))


def _normalize_emphasis(value: Any) -> tuple[str, ...]:
    if isinstance(value, str):
        values = value.split(",")
    elif isinstance(value, (list, tuple)):
        values = value
    else:
        values = ()
    return tuple(str(item).strip() for item in values if str(item).strip())[:8]


def _segment_from_payload(payload: Mapping[str, Any], index: int) -> NarrationSegment:
    raw_id = payload.get("id", payload.get("segment_id", ""))
    segment_id = str(raw_id).strip() or f"segment_{index + 1:02d}"
    raw_text = payload.get("text", payload.get("spoken_text", ""))
    text = re.sub(r"\s+", " ", str(raw_text).strip())
    emotion = str(payload.get("emotion", "neutral")).strip() or "neutral"
    delivery = str(payload.get("delivery", "natural")).strip() or "natural"
    role = str(payload.get("beat_role", "setup")).strip().lower() or "setup"
    if role not in _BEAT_ROLES:
        role = "setup"
    return NarrationSegment(
        segment_id=segment_id,
        text=text,
        emotion=emotion[:64],
        delivery=delivery[:80],
        intensity=_clamp_float(payload.get("intensity", 0.5), 0.5, 0.0, 1.0),
        pause_before=_clamp_float(payload.get("pause_before", 0.0), 0.0, 0.0, _MAX_PAUSE_SECONDS),
        pause_after=_clamp_float(payload.get("pause_after", 0.0), 0.0, 0.0, _MAX_PAUSE_SECONDS),
        emphasis=_normalize_emphasis(payload.get("emphasis", ())),
        beat_role=role,
    )


def _mapping_tuple(value: Any) -> tuple[dict[str, Any], ...]:
    if not isinstance(value, list):
        return ()
    return tuple(dict(item) for item in value if isinstance(item, Mapping))


def _fallback_segments(narration: str) -> tuple[NarrationSegment, ...]:
    sentences = [
        sentence.strip()
        for sentence in _SENTENCE_PATTERN.split(str(narration or "").strip())
        if sentence.strip()
    ]
    if not sentences and str(narration or "").strip():
        sentences = [str(narration).strip()]
    if not sentences:
        return ()

    roles = ["hook", "setup", "escalation", "turn", "reveal", "reframe"]

    def role_for(index: int) -> str:
        if index == 0:
            return "hook"
        if index == len(sentences) - 1:
            return "reveal"
        return roles[min(index, len(roles) - 1)]

    return tuple(
        NarrationSegment(
            segment_id=f"segment_{index + 1:02d}",
            text=sentence,
            emotion=_FALLBACK_CUES[role_for(index)][0],
            delivery=_FALLBACK_CUES[role_for(index)][1],
            intensity=_FALLBACK_CUES[role_for(index)][2],
            pause_before=_FALLBACK_CUES[role_for(index)][3],
            pause_after=_FALLBACK_CUES[role_for(index)][4],
            beat_role=role_for(index),
        )
        for index, sentence in enumerate(sentences)
    )


def build_performance_plan(
    payload: Mapping[str, Any] | None,
    narration: str,
) -> PerformancePlan:
    """Normalize a model contract, falling back to deterministic sentence beats."""
    payload = payload if isinstance(payload, Mapping) else {}
    raw_segments = payload.get("narration_segments", payload.get("segments", []))
    segments: tuple[NarrationSegment, ...] = ()
    if isinstance(raw_segments, list):
        normalized = [
            _segment_from_payload(raw, index)
            for index, raw in enumerate(raw_segments)
            if isinstance(raw, Mapping)
        ]
        segments = tuple(segment for segment in normalized if segment.text)
    if not segments:
        segments = _fallback_segments(narration)

    if segments and segments[0].beat_role != "hook":
        first = segments[0]
        segments = (replace(first, beat_role="hook"),) + segments[1:]

    return PerformancePlan(
        segments=segments,
        visual_beats=_mapping_tuple(payload.get("visual_beats")),
        audio_cues=_mapping_tuple(payload.get("audio_cues")),
        loop_trigger=str(payload.get("loop_trigger", "")).strip(),
    )


def ensure_performance_plan(story: Any) -> PerformancePlan:
    """Attach a deterministic performance plan to legacy story objects."""
    existing = getattr(story, "performance_plan", None)
    if isinstance(existing, PerformancePlan):
        return existing

    narration = str(getattr(story, "voice_script", "") or "")
    plan = build_performance_plan({}, narration)
    visual_beats = tuple(
        dict(beat)
        for beat in (getattr(story, "visual_beats", ()) or ())
        if isinstance(beat, Mapping)
    )
    plan = replace(
        plan,
        visual_beats=visual_beats,
        loop_trigger=str(getattr(story, "loop_trigger", "") or "").strip(),
    )
    setattr(story, "performance_plan", plan)
    return plan


def validate_performance_plan(plan: PerformancePlan | None) -> PlanValidationResult:
    if plan is None or not plan.segments:
        return PlanValidationResult(False, "Performance plan has no narration segments", ("segments",))

    errors: list[str] = []
    ids: set[str] = set()
    for segment in plan.segments:
        if not segment.segment_id.strip() or segment.segment_id in ids:
            errors.append(f"duplicate or empty segment id: {segment.segment_id!r}")
        ids.add(segment.segment_id)
        if not segment.text.strip():
            errors.append(f"segment {segment.segment_id} has no text")
        if not 0.0 <= segment.pause_before <= _MAX_PAUSE_SECONDS:
            errors.append(f"segment {segment.segment_id} has invalid pause_before")
        if not 0.0 <= segment.pause_after <= _MAX_PAUSE_SECONDS:
            errors.append(f"segment {segment.segment_id} has invalid pause_after")
        if not 0.0 <= segment.intensity <= 1.0:
            errors.append(f"segment {segment.segment_id} has invalid intensity")

    if errors:
        return PlanValidationResult(False, errors[0], tuple(errors))
    return PlanValidationResult(True, "Performance plan is valid")

"""Measured narration timing and deterministic segment composition."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from pipeline.performance_plan import PerformancePlan


@dataclass(frozen=True)
class TimedNarrationSegment:
    segment_id: str
    start: float
    end: float
    emotion: str
    beat_role: str
    source_path: str = ""

    @property
    def duration_seconds(self) -> float:
        return self.end - self.start

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.segment_id,
            "start": self.start,
            "end": self.end,
            "emotion": self.emotion,
            "beat_role": self.beat_role,
            "source_path": self.source_path,
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "TimedNarrationSegment":
        return cls(
            segment_id=str(payload.get("id", payload.get("segment_id", ""))),
            start=float(payload.get("start", 0.0)),
            end=float(payload.get("end", 0.0)),
            emotion=str(payload.get("emotion", "neutral")),
            beat_role=str(payload.get("beat_role", "body")),
            source_path=str(payload.get("source_path", "")),
        )


@dataclass(frozen=True)
class AudioTimeline:
    duration_seconds: float
    segments: tuple[TimedNarrationSegment, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "duration_seconds": self.duration_seconds,
            "segments": [segment.to_dict() for segment in self.segments],
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any] | None) -> "AudioTimeline | None":
        if not isinstance(payload, Mapping):
            return None
        segments = tuple(
            TimedNarrationSegment.from_dict(item)
            for item in payload.get("segments", ())
            if isinstance(item, Mapping)
        )
        return cls(
            duration_seconds=float(payload.get("duration_seconds", 0.0)),
            segments=segments,
        )


def build_audio_timeline(
    plan: PerformancePlan,
    measured_durations: Mapping[str, float],
    source_paths: Mapping[str, str | Path] | None = None,
) -> AudioTimeline:
    """Build absolute segment intervals from measured provider durations."""
    if not plan.segments:
        raise ValueError("Audio timeline requires at least one narration segment")

    source_paths = source_paths or {}
    cursor = 0.0
    timed: list[TimedNarrationSegment] = []
    for segment in plan.segments:
        try:
            duration = float(measured_durations[segment.segment_id])
        except (KeyError, TypeError, ValueError):
            raise ValueError(f"Missing measured duration for segment {segment.segment_id}") from None
        if duration <= 0.0:
            raise ValueError(f"Segment {segment.segment_id} has invalid duration {duration}")

        cursor += max(0.0, float(segment.pause_before))
        start = cursor
        end = start + duration
        timed.append(
            TimedNarrationSegment(
                segment_id=segment.segment_id,
                start=start,
                end=end,
                emotion=segment.emotion,
                beat_role=segment.beat_role,
                source_path=str(source_paths.get(segment.segment_id, "")),
            )
        )
        cursor = end + max(0.0, float(segment.pause_after))

    return AudioTimeline(duration_seconds=cursor, segments=tuple(timed))


def compose_segment_audio(
    segment_paths: Mapping[str, str | Path],
    plan: PerformancePlan,
    output_path: str | Path,
) -> Path:
    """Concatenate provider files with the pauses declared by the plan."""
    from pydub import AudioSegment

    output = Path(output_path)
    output.parent.mkdir(parents=True, exist_ok=True)
    combined = AudioSegment.empty()
    for segment in plan.segments:
        source = Path(segment_paths[segment.segment_id])
        if not source.is_file():
            raise FileNotFoundError(f"Missing audio file for segment {segment.segment_id}: {source}")
        if segment.pause_before > 0:
            combined += AudioSegment.silent(duration=int(segment.pause_before * 1000))
        audio = AudioSegment.from_file(source)
        fade_ms = min(30, len(audio) // 2)
        if fade_ms:
            audio = audio.fade_in(fade_ms).fade_out(fade_ms)
        combined += audio
        if segment.pause_after > 0:
            combined += AudioSegment.silent(duration=int(segment.pause_after * 1000))

    if len(combined) <= 0:
        raise ValueError("Composed narration has no audio duration")
    export_format = output.suffix.lstrip(".") or "wav"
    combined.export(output, format=export_format)
    return output

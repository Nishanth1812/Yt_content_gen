"""Dependency-light quality gates for narration files and edit timelines."""

from __future__ import annotations

import math
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Sequence

from pipeline.audio.timeline import AudioTimeline


@dataclass(frozen=True)
class AudioQAResult:
    passed: bool
    reason: str
    measured_duration: float | None = None
    loudness_measured: bool = False
    loudness_dbfs: float | None = None


def _wav_duration(path: Path) -> float:
    with wave.open(str(path), "rb") as source:
        frame_rate = source.getframerate()
        if frame_rate <= 0:
            raise ValueError("WAV file has no valid sample rate")
        return source.getnframes() / float(frame_rate)


def _audio_duration(path: Path) -> float:
    if path.suffix.lower() == ".wav":
        try:
            return _wav_duration(path)
        except (wave.Error, EOFError, OSError):
            # FFmpeg/Pydub may write WAVE_FORMAT_EXTENSIBLE files that the
            # stdlib wave reader rejects even though the media is valid.
            pass

    try:
        from pydub import AudioSegment
    except ImportError as error:
        raise RuntimeError("pydub is required to measure compressed audio") from error

    audio = AudioSegment.from_file(path)
    return len(audio) / 1000.0


def validate_audio_artifact(
    path: str | Path,
    expected_duration: float,
    *,
    tolerance_seconds: float = 0.25,
) -> AudioQAResult:
    """Validate existence, non-empty media, and measured duration.

    Loudness is deliberately optional: a missing analyzer never becomes a
    fabricated number or a false pass/fail signal.
    """
    audio_path = Path(path)
    if not audio_path.exists():
        return AudioQAResult(False, f"Audio file not found: {audio_path}")
    if not audio_path.is_file():
        return AudioQAResult(False, f"Audio path is not a file: {audio_path}")
    if audio_path.stat().st_size <= 0:
        return AudioQAResult(False, f"Audio file is empty: {audio_path}")

    try:
        measured = float(_audio_duration(audio_path))
    except Exception as error:
        return AudioQAResult(False, f"Could not measure audio duration: {error}")

    if not math.isfinite(measured) or measured <= 0.0:
        return AudioQAResult(False, f"Audio duration is invalid: {measured}", measured)

    expected = float(expected_duration)
    tolerance = max(0.0, float(tolerance_seconds))
    if not math.isfinite(expected) or expected <= 0.0:
        return AudioQAResult(False, f"Expected audio duration is invalid: {expected}", measured)
    if abs(measured - expected) > tolerance:
        return AudioQAResult(
            False,
            f"Audio duration mismatch: measured {measured:.2f}s, expected {expected:.2f}s",
            measured,
        )

    return AudioQAResult(
        True,
        f"Audio duration within tolerance: {measured:.2f}s",
        measured,
    )


def _caption_values(caption: Sequence[object]) -> tuple[str, float, float]:
    if len(caption) < 3:
        raise ValueError("caption must contain text, start, and end")
    return str(caption[0]), float(caption[1]), float(caption[2])


def validate_timeline_bounds(
    timeline: AudioTimeline,
    captions: Iterable[Sequence[object]],
) -> AudioQAResult:
    """Ensure narration intervals and captions stay within the audio bounds."""
    duration = float(timeline.duration_seconds)
    if not math.isfinite(duration) or duration <= 0.0:
        return AudioQAResult(False, f"Timeline duration is invalid: {duration}")

    previous_end = 0.0
    for segment in timeline.segments:
        start = float(segment.start)
        end = float(segment.end)
        if not (math.isfinite(start) and math.isfinite(end)):
            return AudioQAResult(False, f"Timeline segment {segment.segment_id} has non-finite bounds")
        if start < 0.0 or end > duration or end <= start:
            return AudioQAResult(
                False,
                f"Timeline segment {segment.segment_id} is out of bounds",
            )
        if start < previous_end - 1e-6:
            return AudioQAResult(
                False,
                f"Timeline segment {segment.segment_id} overlaps the previous segment",
            )
        previous_end = end

    previous_caption_end = 0.0
    for index, caption in enumerate(captions):
        try:
            text, start, end = _caption_values(caption)
        except (TypeError, ValueError) as error:
            return AudioQAResult(False, f"Caption {index} is invalid: {error}")
        if not (math.isfinite(start) and math.isfinite(end)):
            return AudioQAResult(False, f"Caption {index} has non-finite bounds")
        if start < 0.0 or end > duration or end <= start:
            label = text[:40] or str(index)
            return AudioQAResult(False, f"Caption bounds exceed audio duration: {label}")
        if start < previous_caption_end - 1e-6:
            return AudioQAResult(
                False,
                f"Caption {index} overlaps the previous caption",
            )
        previous_caption_end = end

    return AudioQAResult(True, "Audio timeline and captions are within bounds")

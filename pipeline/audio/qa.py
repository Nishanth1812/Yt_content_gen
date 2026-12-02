"""Dependency-light quality gates for narration files and edit timelines."""

from __future__ import annotations

import hashlib
import math
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Sequence

from pipeline.audio.timeline import AudioTimeline
from pipeline.qa.gates import GateContext, GateResult, Status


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


def audio_timeline_gate(ctx: GateContext) -> GateResult:
    """Check timeline bounds and require recognized, measured speech evidence.

    Context extras: audio_timeline, captions, and alignment.
    """
    if ctx.video_path is None:
        return GateResult("audio_timeline", Status.ERROR, "Missing final video path", {}, True)
    for field in ("audio_timeline", "captions", "alignment"):
        if field not in ctx.extra or ctx.extra[field] is None:
            return GateResult("audio_timeline", Status.ERROR, f"Missing required context field: {field}", {}, True)
    timeline = ctx.extra.get("audio_timeline")
    captions = list(ctx.extra.get("captions") or ())
    alignment = ctx.extra.get("alignment")
    segments = getattr(timeline, "segments", ())
    evidence = {"segment_count": len(segments), "caption_count": len(captions),
                "duration_seconds": getattr(timeline, "duration_seconds", None),
                "timing_provenance": getattr(alignment, "timing_provenance", None),
                "recognized_word_count": len(getattr(alignment, "words", ())),
                "script_ratio": getattr(alignment, "script_ratio", None)}
    artifact = ctx.video_path
    try:
        if not artifact:
            raise ValueError("missing artifact path")
        digest = hashlib.sha256()
        with Path(artifact).open("rb") as source:
            for chunk in iter(lambda: source.read(1024 * 1024), b""):
                digest.update(chunk)
        evidence["sha256"] = digest.hexdigest()
    except (OSError, ValueError, TypeError) as error:
        return GateResult("audio_timeline", Status.ERROR, "Cannot read final video for SHA-256", evidence, True)
    if not segments or not captions:
        return GateResult("audio_timeline", Status.FAIL, "Missing narration segments or captions", evidence, True)
    if evidence["timing_provenance"] is None:
        return GateResult("audio_timeline", Status.ERROR, "Missing alignment timing provenance", evidence, True)
    if evidence["timing_provenance"] != "measured" or not evidence["recognized_word_count"]:
        return GateResult("audio_timeline", Status.FAIL, "Missing measured recognized speech", evidence, True)
    ratio = evidence["script_ratio"]
    if not isinstance(ratio, (int, float)) or not math.isfinite(ratio) or ratio < 0.6:
        return GateResult("audio_timeline", Status.FAIL, "Recognized speech does not match the script", evidence, True)
    result = validate_timeline_bounds(timeline, captions)
    return GateResult("audio_timeline", Status.PASS if result.passed else Status.FAIL, result.reason, evidence, True)

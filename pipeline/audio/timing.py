"""Deterministic caption timing helpers shared by the render pipeline."""

from __future__ import annotations

from typing import Iterable


def align_subtitle_script(
    subtitle_script: Iterable[tuple[str, float, float]],
    source_duration: float,
    audio_duration: float,
    timeline=None,
) -> list[tuple[str, float, float]]:
    """Scale caption intervals to the measured final voice/audio duration.

    The TTS input preserves the narration's word sequence, so a single
    duration scale keeps sentence and word-highlight captions aligned while
    accommodating different voice engines and speaking rates.
    """
    items = list(subtitle_script or [])
    source = max(float(source_duration or 0.0), 0.0)
    target = max(float(audio_duration or 0.0), 0.0)
    if not items or source <= 0.0 or target <= 0.0:
        return items

    timeline_segments = tuple(getattr(timeline, "segments", ()) or ())
    if timeline_segments:
        aligned = []
        for index, (text, _start, _end) in enumerate(items):
            segment = timeline_segments[min(index, len(timeline_segments) - 1)]
            start = max(0.0, min(target, float(segment.start)))
            end = max(start, min(target, float(segment.end)))
            aligned.append((text, start, end))
        return aligned

    factor = target / source
    aligned: list[tuple[str, float, float]] = []
    previous_end = 0.0
    for text, start, end in items:
        aligned_start = max(0.0, min(target, float(start) * factor))
        aligned_end = max(aligned_start, min(target, float(end) * factor))
        aligned_start = max(previous_end, aligned_start)
        aligned_end = max(aligned_start, aligned_end)
        aligned.append((text, aligned_start, aligned_end))
        previous_end = aligned_end
    return aligned

"""Measured shot planner: alignment words in, a contiguous :class:`ShotPlan` out.

The renderer (:mod:`pipeline.render.ffmpeg_renderer`) never guesses pacing: it
consumes absolute shot windows. This module is the one place that decides those
windows, and it decides them from the *measured* word alignment rather than a
character count or a word-per-second estimate.

Rules encoded here:

* shot boundaries are beat boundaries when the story's beats can be matched to
  the alignment, otherwise the alignment's sentence ends;
* no shot is longer than ``max_shot_seconds`` (split at a word boundary);
* shots are contiguous: ``shot[0].start == 0``, ``shot[i].end == shot[i+1].start``
  and the last shot ends exactly at the measured duration, because
  ``pipeline.qa.production_qa`` fails ``video.shot_coverage`` on any gap;
* assets are assigned round-robin so every asset is used before any repeat, and
  a single asset is re-used with a different ``source_in`` per shot;
* motion, transition and grade vary per shot and per beat role.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any, Mapping, Sequence

from pipeline.audio.aligner import AlignedWord, WordAlignment
from pipeline.render.ffmpeg_renderer import probe_video
from pipeline.render.shot_plan import GRADES, MOTIONS, Shot, ShotPlan

__all__ = ["build_shot_plan", "plan_from_story"]

DEFAULT_MAX_SHOT_SECONDS = 4.0
DEFAULT_MIN_SHOT_SECONDS = 0.8

#: Roles that earn a crossfade instead of a hard cut.
_CROSSFADE_ROLES = frozenset({"turn", "reveal"})
_CROSSFADE_SECONDS = 0.16

#: Motion per beat role, restricted to the renderer's own motion vocabulary.
_ROLE_MOTION: dict[str, str] = {
    role: motion
    for role, motion in {
        "hook": "push_in",
        "promise": "push_in",
        "escalation": "push_in",
        "turn": "pan_right",
        "payoff": "pull_out",
        "reveal": "pull_out",
        "reframe": "pull_out",
    }.items()
    if motion in MOTIONS
}

_SENTENCE_ENDINGS = (".", "!", "?", "\u2026")

#: Grade cycle for the shots between the dominant opening and closing grade.
_GRADE_CYCLE = tuple(grade for grade in ("warm", "cool", "default") if grade in GRADES)
_DOMINANT_GRADE = "default"

#: Nominal step between source offsets so one asset yields different frames.
_SOURCE_STEP = 1.7


def _clean_text(value: Any) -> str:
    return " ".join(str(value or "").split())


def _as_word_alignment(alignment: Any) -> WordAlignment:
    """Coerce a ``WordAlignment`` or its ``to_dict()`` payload into the type."""
    if isinstance(alignment, WordAlignment):
        return alignment
    if isinstance(alignment, Mapping):
        return WordAlignment.from_dict(alignment)
    words = getattr(alignment, "words", None)
    if words is not None:
        return WordAlignment(
            words=tuple(words),
            script_ratio=float(getattr(alignment, "script_ratio", 0.0) or 0.0),
            method=str(getattr(alignment, "method", "") or ""),
            audio_duration=float(getattr(alignment, "audio_duration", 0.0) or 0.0),
        )
    return WordAlignment(words=(), script_ratio=0.0, method="", audio_duration=0.0)


def _usable_words(alignment: WordAlignment, duration: float) -> tuple[AlignedWord, ...]:
    """Alignment words clipped to the delivered timeline, in time order."""
    words: list[AlignedWord] = []
    for word in alignment.words:
        text = _clean_text(getattr(word, "text", ""))
        if not text:
            continue
        try:
            start = max(0.0, float(word.start))
            end = max(start, float(word.end))
        except (TypeError, ValueError):
            continue
        if end <= start:
            continue
        words.append(
            AlignedWord(
                text=text,
                start=min(start, duration),
                end=min(end, duration),
                confidence=float(getattr(word, "confidence", 1.0) or 0.0),
            )
        )
    words.sort(key=lambda item: (item.start, item.end))
    return tuple(words)


def _sentence_ends(words: Sequence[AlignedWord], duration: float) -> list[float]:
    """End times of the words that close a sentence."""
    return [
        float(word.end)
        for word in words
        if word.text.rstrip().endswith(_SENTENCE_ENDINGS) and 0.0 < word.end < duration
    ]


def _normalise_windows(
    windows: Sequence[tuple[float, float, str]], duration: float
) -> list[tuple[float, float, str]]:
    """Clamp, sort and extend beat windows so they describe the whole timeline."""
    cleaned: list[tuple[float, float, str]] = []
    for start, end, role in sorted(windows, key=lambda item: (item[0], item[1])):
        start = max(0.0, min(float(duration), float(start)))
        end = max(0.0, min(float(duration), float(end)))
        if end - start <= 0.01:
            continue
        if cleaned:
            start = max(start, cleaned[-1][0])
            end = max(end, cleaned[-1][1])
            if end - cleaned[-1][1] <= 1e-6:
                continue
        cleaned.append((start, end, _clean_text(role).lower()))
    if not cleaned:
        return []
    first_start, first_end, first_role = cleaned[0]
    if first_start > 0.0:
        cleaned[0] = (0.0, first_end, first_role)
    last_start, last_end, last_role = cleaned[-1]
    if last_end < duration:
        cleaned[-1] = (last_start, float(duration), last_role)

    # Beat matches can stop a fraction of a beat early (a punctuated word is a
    # different token to the aligner). Extend each beat over its own trailing
    # silence so the role lookup never lands in an unowned gap.
    contiguous: list[tuple[float, float, str]] = [cleaned[0]]
    for start, end, role in cleaned[1:]:
        previous_start, previous_end, previous_role = contiguous[-1]
        if start > previous_end:
            contiguous[-1] = (previous_start, start, previous_role)
        elif start < previous_end:
            start = previous_end
        if end > start:
            contiguous.append((start, end, role))
    return contiguous


def _beat_windows(
    story: Any,
    alignment: WordAlignment,
    words: Sequence[AlignedWord],
    duration: float,
) -> list[tuple[float, float, str]]:
    """Beat windows matched to the measured alignment, or ``[]``.

    Two sources are tried in order: the performance plan's narration segments
    (the production beats, matched to the aligned word stream by
    :meth:`WordAlignment.spans_for`) and the story's ``visual_beats`` (which
    carry explicit start/end seconds).
    """
    plan = getattr(story, "performance_plan", None)
    segments = tuple(getattr(plan, "segments", ()) or ())
    texts = [_clean_text(getattr(segment, "text", "")) for segment in segments]
    if segments and words and all(texts):
        try:
            spans = WordAlignment(
                words=tuple(words),
                script_ratio=alignment.script_ratio,
                method=alignment.method,
                audio_duration=duration,
            ).spans_for(texts)
        except Exception:  # noqa: BLE001 - a bad match must not break planning
            spans = ()
        windows = [
            (start, end, _clean_text(getattr(segment, "beat_role", "")))
            for segment, (start, end) in zip(segments, spans)
        ]
        normalised = _normalise_windows(windows, duration)
        if normalised:
            return normalised

    raw_beats = getattr(story, "visual_beats", ()) or ()
    windows = []
    for index, beat in enumerate(raw_beats):
        if not isinstance(beat, Mapping):
            continue
        try:
            start = float(beat.get("start", 0.0))
            end = float(beat.get("end", 0.0))
        except (TypeError, ValueError):
            continue
        role = _clean_text(beat.get("role", beat.get("beat_role", "")))
        if not role:
            role = _role_by_position(index, len(raw_beats))
        windows.append((start, end, role))
    return _normalise_windows(windows, duration)


def _role_by_position(index: int, count: int) -> str:
    """Beat role implied by position when the story carries no role field."""
    if index == 0:
        return "hook"
    if index == count - 1:
        return "payoff"
    return "escalation"


def _sentence_windows(
    words: Sequence[AlignedWord], duration: float
) -> list[tuple[float, float, str]]:
    """Fallback: one window per spoken sentence, roles assigned by position."""
    if not words:
        return []
    runs: list[tuple[float, float]] = []
    start = 0.0
    for word in words:
        if word.text.rstrip().endswith(_SENTENCE_ENDINGS):
            runs.append((start, float(word.end)))
            start = float(word.end)
    if duration - start > 0.05:
        runs.append((start, float(duration)))
    runs = [(run_start, run_end) for run_start, run_end in runs if run_end - run_start > 0.05]
    if not runs:
        return []
    return _normalise_windows(
        [
            (run_start, run_end, _role_by_position(index, len(runs)))
            for index, (run_start, run_end) in enumerate(runs)
        ],
        duration,
    )


def _role_at(windows: Sequence[tuple[float, float, str]], time_value: float) -> str:
    """Role of the beat covering ``time_value`` (nearest preceding beat)."""
    role = ""
    for start, _end, window_role in windows:
        if start <= time_value + 1e-6:
            role = window_role
        else:
            break
    return role


def _clean_boundaries(
    points: Sequence[float], duration: float, min_shot_seconds: float
) -> list[float]:
    """Drop cut points that would create a shot shorter than the minimum."""
    kept = [0.0]
    for point in sorted(float(value) for value in points):
        if not 0.0 < point < duration:
            continue
        if point - kept[-1] < min_shot_seconds:
            continue
        if duration - point < min_shot_seconds:
            continue
        if point - kept[-1] <= 1e-6:
            continue
        kept.append(point)
    kept.append(float(duration))
    return kept


def _word_cut(
    cut: float, word_ends: Sequence[float], start: float, min_shot: float
) -> float:
    """Snap a cut back to the nearest word end inside ``(start + min, cut]``."""
    floor = start + min_shot
    candidates = [value for value in word_ends if floor < value <= cut]
    if not candidates:
        return cut
    return max(candidates)


def _split_long_shots(
    boundaries: Sequence[float],
    word_ends: Sequence[float],
    min_shot_seconds: float,
    max_shot_seconds: float,
) -> list[tuple[float, float]]:
    """Split every window longer than the cap at a word boundary."""
    pieces: list[tuple[float, float]] = []
    for start, end in zip(boundaries, boundaries[1:]):
        cursor = float(start)
        limit = float(end)
        while limit - cursor > max_shot_seconds:
            cut = cursor + max_shot_seconds
            if limit - cut < min_shot_seconds:
                cut = limit - min_shot_seconds
            cut = _word_cut(cut, word_ends, cursor, min_shot_seconds)
            if cut <= cursor:
                cut = min(limit, cursor + max_shot_seconds)
            pieces.append((cursor, cut))
            cursor = cut
        if limit - cursor > 1e-6:
            pieces.append((cursor, limit))
    return pieces


def _asset_path(asset: Any) -> str:
    """Path of an asset given a path or an object that carries one."""
    for attribute in ("path", "asset_path", "file_path"):
        value = getattr(asset, attribute, None)
        if isinstance(value, (str, Path)) and str(value).strip():
            return str(value)
    if isinstance(asset, Mapping):
        for key in ("path", "asset_path", "file_path"):
            value = asset.get(key)
            if isinstance(value, (str, Path)) and str(value).strip():
                return str(value)
    return str(asset)


def _asset_duration(path: str, fallback: float, cache: dict[str, float]) -> float:
    """Measured asset duration via ffprobe, falling back to the video length."""
    if path in cache:
        return cache[path]
    measured = 0.0
    try:
        measured = float(probe_video(path).get("duration_seconds") or 0.0)
    except Exception:  # noqa: BLE001 - a missing probe must not stop planning
        measured = 0.0
    if measured <= 0.0:
        measured = max(0.1, float(fallback))
    cache[path] = measured
    return measured


def _motion_for(role: str, previous: str) -> str:
    """Motion for one shot: role-driven, never a repeat of the same pan."""
    if role == "turn":
        return "pan_left" if previous == "pan_right" else "pan_right"
    motion = _ROLE_MOTION.get(role)
    if motion:
        if motion in ("pan_left", "pan_right") and motion == previous:
            motion = "pan_left" if motion == "pan_right" else "pan_right"
        return motion
    # Anything else: alternate a still frame with a gentle pan.
    return "pan_right" if previous in ("static", "pan_left") else "static"


def _transition_for(role: str, index: int) -> tuple[str, float]:
    """``(transition, duration)``; only turn/reveal beats earn a crossfade."""
    if index > 0 and role in _CROSSFADE_ROLES:
        return "crossfade", _CROSSFADE_SECONDS
    return "cut", _CROSSFADE_SECONDS


def _grade_for(index: int, count: int) -> str:
    """Dominant grade at the ends, a varied but non-repeating cycle inside."""
    if count <= 2 or index in (0, count - 1):
        return _DOMINANT_GRADE
    return _GRADE_CYCLE[(index - 1) % len(_GRADE_CYCLE)]


def _caption_text(
    words: Sequence[AlignedWord], start: float, end: float, budget: int
) -> str:
    spoken = [
        word.text
        for word in words
        if word.start >= start - 0.01 and word.start < end
    ]
    return " ".join(spoken[:budget])


def build_shot_plan(
    alignment: Any,
    story: Any,
    assets: Sequence[Any],
    duration: float,
    *,
    fps: int = 30,
    width: int = 1080,
    height: int = 1920,
    theme: Any = None,
    max_shot_seconds: float = DEFAULT_MAX_SHOT_SECONDS,
    min_shot_seconds: float = DEFAULT_MIN_SHOT_SECONDS,
    sequential_asset: bool = False,
) -> ShotPlan:
    """Build a contiguous, measured :class:`ShotPlan` for one rendered short.

    ``duration`` must be the MEASURED audio duration: it is the timeline the
    final file is muxed against, so the plan has to end exactly there.

    ``sequential_asset`` describes one continuous source (a procedural bed)
    whose shots are windows into the same timeline rather than re-used takes:
    ``source_in`` then follows each shot's own start instead of stepping
    through the asset.
    """
    total = float(duration or 0.0)
    if total <= 0.0:
        raise ValueError("build_shot_plan needs a positive measured duration")

    asset_paths = [_asset_path(asset) for asset in (assets or ())]
    asset_paths = [path for path in asset_paths if path and path != "None"]
    if not asset_paths:
        raise ValueError("build_shot_plan needs at least one asset")

    max_shot = max(0.3, float(max_shot_seconds or DEFAULT_MAX_SHOT_SECONDS))
    min_shot = max(0.1, min(float(min_shot_seconds or DEFAULT_MIN_SHOT_SECONDS), max_shot / 2.0))

    parsed = _as_word_alignment(alignment)
    words = _usable_words(parsed, total)
    word_ends = [float(word.end) for word in words]

    windows = _beat_windows(story, parsed, words, total)
    if not windows:
        windows = _sentence_windows(words, total)

    points: list[float] = [end for _start, end, _role in windows]
    points.extend(_sentence_ends(words, total))
    if not words:
        # No alignment at all: fall back to the cap alone so the lane still
        # produces a legal plan instead of a single unbroken shot.
        step = max_shot
        points.extend(step * index for index in range(1, int(total / step) + 1))

    boundaries = _clean_boundaries(points, total, min_shot)
    pieces = _split_long_shots(boundaries, word_ends, min_shot, max_shot)

    caption_budget = 6
    caption_style = getattr(theme, "caption", None)
    if caption_style is not None:
        try:
            caption_budget = max(3, int(getattr(caption_style, "max_words_per_card", 3)) * 2)
        except (TypeError, ValueError):
            caption_budget = 6

    durations: dict[str, float] = {}
    shots: list[Shot] = []
    previous_motion = ""
    for index, (start, end) in enumerate(pieces):
        role = _role_at(windows, start)
        motion = _motion_for(role, previous_motion)
        transition, transition_duration = _transition_for(role, index)
        path = asset_paths[index % len(asset_paths)]
        shot_duration = float(end) - float(start)
        asset_length = _asset_duration(path, total, durations)
        span = max(0.1, asset_length - shot_duration)
        if sequential_asset:
            source_in = round(max(0.0, min(float(start), span)), 3)
        else:
            source_in = round((index * _SOURCE_STEP) % span, 3)
        shots.append(
            Shot(
                asset_path=path,
                start=round(float(start), 3),
                end=round(float(end), 3),
                motion=motion,
                transition=transition,
                transition_duration=transition_duration,
                grade=_grade_for(index, len(pieces)),
                source_in=source_in,
                beat_role=role,
                caption_text=_caption_text(words, start, end, caption_budget),
            )
        )
        previous_motion = motion

    # Rounding must never open a gap: pin every join and the final end.
    if shots:
        shots[0] = _replace_span(shots[0], 0.0, shots[0].end)
        for position in range(1, len(shots)):
            shots[position] = _replace_span(
                shots[position], shots[position - 1].end, shots[position].end
            )
        last = shots[-1]
        shots[-1] = _replace_span(last, last.start, float(total))

    return ShotPlan(
        shots=tuple(shots),
        duration=float(total),
        width=int(width),
        height=int(height),
        fps=int(fps),
    )


def _replace_span(shot: Shot, start: float, end: float) -> Shot:
    """Return ``shot`` with a corrected window (keeps the plan contiguous)."""
    return replace(shot, start=round(float(start), 3), end=round(float(end), 3))


def plan_from_story(
    alignment: Any,
    story: Any,
    assets: Sequence[Any],
    duration: float,
    **kwargs: Any,
) -> ShotPlan:
    """Alias kept for callers that read better as "plan from the story"."""
    return build_shot_plan(alignment, story, assets, duration, **kwargs)

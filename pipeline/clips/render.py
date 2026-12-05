"""Render, quality-check and describe source-driven vertical clips.

This module owns the last mile of the clips pipeline: cut a source to the exact
measured interval, keep the whole active frame (HUDs included), burn in timed
verbatim captions from measured speech or supply documented silence, export a
legible cover, and check the result before it leaves the working directory.

The source and selection modules are imported only under ``TYPE_CHECKING`` so
this slice can be built and tested before the parallel slices land. The code
duck-types the documented contracts; fixtures may be ``SimpleNamespace``.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Sequence

from PIL import Image, ImageStat

from pipeline.render.ffmpeg_renderer import (
    RenderError,
    ffmpeg_bin,
    ffprobe_bin,
    probe_video,
)

if TYPE_CHECKING:  # pragma: no cover - parallel modules may not exist yet
    from .selection import ClipWindow, Transcript
    from .sources import SourceMedia

__all__ = [
    "AUDIO_INCOMPLETE",
    "AUDIO_SILENCE",
    "AUDIO_SOURCE",
    "AUDIO_SPEECH",
    "CaptionEvent",
    "ClipQA",
    "RenderedClip",
    "format_metadata",
    "render_clip",
    "validate_clip",
]

# Delivery contract from the plan.
OUTPUT_WIDTH = 1080
OUTPUT_HEIGHT = 1920
OUTPUT_FPS = 30

# Platform safe area, in pixels from each edge of the finished frame.
SAFE_LEFT = 120
SAFE_RIGHT = 120
SAFE_TOP = 200
SAFE_BOTTOM = 320

# Caption typography. 26 chars at 60 px stay inside the 840 px usable width,
# including a margin for wide glyphs and emoji.
CAPTION_FONT_SIZE = 60
CAPTION_MAX_CHARS_PER_LINE = 26
CAPTION_MAX_LINES = 2
CAPTION_MAX_WORDS = 5
CAPTION_MAX_CUE_MS = 5000
CAPTION_SILENCE_GAP_MS = 600
CAPTION_MIN_MS = 40

# Spoken excerpts borrow a little room around the named window, clamped to the
# source; the rendered interval is stored on RenderedClip so QA uses the same
# bounds as the cut and the captions.
SPOKEN_LEAD_MS = 150
SPOKEN_TAIL_MS = 250

# QA tolerances.
MAX_DURATION_DELTA_S = 0.25
MAX_AV_DELTA_S = 0.25
BLACK_MIN_SECONDS = 2.0
COVER_BLACK_LUMA = 24.0

# Audio provenance values, recorded on every RenderedClip.
AUDIO_SPEECH = "measured_speech"
AUDIO_SOURCE = "source_audio_no_speech"
AUDIO_SILENCE = "source_silence"
AUDIO_INCOMPLETE = "incomplete_transcript"

# Metadata limits from the plan.
YOUTUBE_TITLE_LIMIT = 100
YOUTUBE_DESCRIPTION_BYTES = 5000
INSTAGRAM_CAPTION_LIMIT = 2200


# --------------------------------------------------------------------------- #
# Data contracts
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class CaptionEvent:
    """One timed, verbatim caption cue, relative to the rendered cut."""

    text: str
    start_ms: int
    end_ms: int
    lines: tuple[str, ...]
    words: tuple[str, ...] = ()


@dataclass(frozen=True)
class RenderedClip:
    """The export and the facts needed to check and describe it."""

    master: Path
    cover: Path
    caption_events: tuple[CaptionEvent, ...]
    audio_provenance: str
    start_ms: int
    end_ms: int
    mode: str
    video_id: str = ""
    work_dir: Path | None = None
    warnings: tuple[str, ...] = ()

    @property
    def duration_ms(self) -> int:
        return max(0, int(self.end_ms) - int(self.start_ms))


@dataclass(frozen=True)
class ClipQA:
    """Result of decoding and measuring a rendered clip.

    ``holds`` are recoverable conditions (for example dialogue that has no
    measured captions yet): they fail the gate so the export stays in working
    state, but they are warnings rather than broken-media errors.
    """

    errors: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
    holds: tuple[str, ...] = ()

    @property
    def passed(self) -> bool:
        return not self.errors and not self.holds


# --------------------------------------------------------------------------- #
# Small plumbing
# --------------------------------------------------------------------------- #


def _run(args: Sequence[str], *, label: str, cwd: Path | None = None,
         timeout: float = 600.0) -> subprocess.CompletedProcess[str]:
    """Run an ffmpeg-family command and raise RenderError with its tail."""
    try:
        completed = subprocess.run(
            list(args),
            cwd=str(cwd) if cwd is not None else None,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            timeout=timeout,
        )
    except FileNotFoundError as exc:
        raise RenderError(f"{label}: executable not found ({exc})") from exc
    except (OSError, subprocess.SubprocessError) as exc:
        raise RenderError(f"{label}: could not run ffmpeg ({exc})") from exc
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout or "").strip()
        tail = " | ".join(detail.splitlines()[-8:]) if detail else "no output"
        raise RenderError(f"{label} failed (exit {completed.returncode}): {tail}")
    return completed


def _ffprobe(path: Path) -> dict:
    completed = _run(
        [
            ffprobe_bin(),
            "-v", "quiet",
            "-print_format", "json",
            "-show_format",
            "-show_streams",
            str(path),
        ],
        label=f"ffprobe {path.name}",
        timeout=120.0,
    )
    try:
        payload = json.loads(completed.stdout or "{}")
    except json.JSONDecodeError as exc:
        raise RenderError(f"ffprobe returned malformed JSON for {path}: {exc}") from exc
    return payload if isinstance(payload, dict) else {}


def _rotation_degrees(payload: dict) -> float:
    """Display-matrix rotation of the first video stream (0 when absent)."""
    for stream in payload.get("streams") or ():
        if stream.get("codec_type") != "video":
            continue
        for side in stream.get("side_data_list") or ():
            if side.get("rotation") is not None:
                try:
                    return float(side["rotation"])
                except (TypeError, ValueError):
                    return 0.0
        try:
            return float((stream.get("tags") or {}).get("rotate") or 0.0)
        except (TypeError, ValueError):
            return 0.0
    return 0.0


def _stream_durations(payload: dict) -> tuple[float, float]:
    """Best-effort ``(video_seconds, audio_seconds)`` from an ffprobe payload."""

    def duration_of(codec_type: str) -> float:
        for stream in payload.get("streams") or ():
            if stream.get("codec_type") != codec_type:
                continue
            try:
                value = float(stream.get("duration") or 0.0)
            except (TypeError, ValueError):
                value = 0.0
            if value <= 0.0:
                numerator, _, denominator = str(stream.get("time_base") or "0/1").partition("/")
                try:
                    scale = float(numerator) / float(denominator or 1)
                    value = float(stream.get("duration_ts") or 0.0) * scale
                except (TypeError, ValueError, ZeroDivisionError):
                    value = 0.0
            return max(0.0, value)
        return 0.0

    return duration_of("video"), duration_of("audio")


def _display_geometry(path: Path) -> tuple[dict, int, int]:
    """Measured facts plus dimensions after display-matrix rotation."""
    info = probe_video(path)
    rotation = _rotation_degrees(_ffprobe(path))
    width, height = int(info["width"]), int(info["height"])
    if abs(rotation) % 180 >= 45:
        width, height = height, width
    return info, width, height


# --------------------------------------------------------------------------- #
# Captions
# --------------------------------------------------------------------------- #


def escape_ass_text(text: str) -> str:
    """Escape ASS override/line-break characters so libass paints them literally."""
    safe = str(text or "").replace("\\", "\\\\").replace("{", "\\{").replace("}", "\\}")
    safe = safe.replace("\n", "\\N").replace("\r", "")
    if safe.startswith(" "):
        safe = "\\" + safe
    if safe.endswith(" "):
        safe = safe[:-1] + "\\ "
    return safe


def _wrap_words(words: Sequence[str]) -> tuple[str, ...]:
    """Greedy wrap into lines of at most CAPTION_MAX_CHARS_PER_LINE chars."""
    lines: list[str] = []
    for raw in words:
        token = str(raw or "").strip()
        if not token:
            continue
        # A single overlong token is hard-split so it still fits the box.
        chunks = [
            token[i:i + CAPTION_MAX_CHARS_PER_LINE]
            for i in range(0, len(token), CAPTION_MAX_CHARS_PER_LINE)
        ] or [token]
        for chunk in chunks:
            if lines and len(lines[-1]) + 1 + len(chunk) <= CAPTION_MAX_CHARS_PER_LINE:
                lines[-1] += " " + chunk
            else:
                lines.append(chunk)
    return tuple(lines)


def _ends_sentence(text: str) -> bool:
    return str(text or "").rstrip().endswith((".", "!", "?", "…"))


def _words_in_cut(transcript: Transcript | None, start_ms: int,
                  end_ms: int) -> tuple:
    """Measured words whose utterance overlaps the cut, in source order."""
    if transcript is None:
        return ()
    found = []
    for sentence in getattr(transcript, "sentences", ()) or ():
        for word in getattr(sentence, "words", ()) or ():
            try:
                word_start = int(word.start_ms)
                word_end = int(word.end_ms)
            except (AttributeError, TypeError, ValueError):
                continue
            if word_end > start_ms and word_start < end_ms:
                found.append(word)
    found.sort(key=lambda word: (int(word.start_ms), int(word.end_ms)))
    return tuple(found)


def _build_caption_events(transcript: Transcript | None, start_ms: int,
                          end_ms: int) -> tuple[CaptionEvent, ...]:
    """Verbatim, cut-relative cues in at most two safe-area lines."""
    duration = max(0, int(end_ms) - int(start_ms))
    timed: list[tuple[str, int, int]] = []
    for word in _words_in_cut(transcript, start_ms, end_ms):
        text = str(getattr(word, "text", "") or "").strip()
        if not text:
            continue
        cue_start = max(0, int(word.start_ms) - start_ms)
        cue_end = min(duration, int(word.end_ms) - start_ms)
        if cue_end <= cue_start:
            cue_end = min(duration, cue_start + CAPTION_MIN_MS)
        if cue_end > cue_start:
            timed.append((text, cue_start, cue_end))
    if not timed:
        return ()

    groups: list[list[tuple[str, int, int]]] = []
    current: list[tuple[str, int, int]] = []
    for word in timed:
        gap = word[1] - current[-1][2] if current else 0
        candidate = current + [word]
        too_long = (
            len(candidate) > CAPTION_MAX_WORDS
            or len(_wrap_words([item[0] for item in candidate])) > CAPTION_MAX_LINES
            or candidate[-1][2] - candidate[0][1] > CAPTION_MAX_CUE_MS
        )
        if current and (too_long or gap > CAPTION_SILENCE_GAP_MS
                        or _ends_sentence(current[-1][0])):
            groups.append(current)
            current = [word]
            if _ends_sentence(word[0]):
                groups.append(current)
                current = []
        else:
            current = candidate
            if _ends_sentence(word[0]):
                groups.append(current)
                current = []
    if current:
        groups.append(current)

    events: list[CaptionEvent] = []
    for group in groups:
        lines = _wrap_words([item[0] for item in group])
        if not lines:
            continue
        cue_start = max(0, min(duration, group[0][1]))
        cue_end = min(duration, group[-1][2])
        if cue_end <= cue_start:
            cue_end = min(duration, cue_start + CAPTION_MIN_MS)
        if cue_end <= cue_start:
            continue
        events.append(CaptionEvent(
            text=" ".join(item[0] for item in group),
            start_ms=cue_start,
            end_ms=cue_end,
            lines=lines,
            words=tuple(item[0] for item in group),
        ))
    return tuple(events)


def _write_ass(work_dir: Path, events: Sequence[CaptionEvent]) -> Path:
    from pipeline.design_system import ass_time

    path = work_dir / "captions.ass"
    has_devanagari = any("\u0900" <= char <= "\u097f" for event in events for line in event.lines for char in line)
    font_name = "Nirmala UI" if has_devanagari and Path("C:/Windows/Fonts/Nirmala.ttc").is_file() else "Arial"
    header = [
        "[Script Info]",
        "ScriptType: v4.00+",
        f"PlayResX: {OUTPUT_WIDTH}",
        f"PlayResY: {OUTPUT_HEIGHT}",
        "WrapStyle: 2",
        "ScaledBorderAndShadow: yes",
        "",
        "[V4+ Styles]",
        (
            "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, "
            "OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, "
            "ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
            "Alignment, MarginL, MarginR, MarginV, Encoding"
        ),
        (
            f"Style: Caption,{font_name},{CAPTION_FONT_SIZE},"
            "&H00FFFFFF,&H00FFFFFF,&H00000000,&H80000000,-1,0,0,0,"
            f"100,100,0,0,1,4,2,2,{SAFE_LEFT},{SAFE_RIGHT},{SAFE_BOTTOM},1"
        ),
        "",
        "[Events]",
        (
            "Format: Layer, Start, End, Style, Name, MarginL, MarginR, "
            "MarginV, Effect, Text"
        ),
    ]
    lines = list(header)
    for event in events:
        payload = r"\N".join(escape_ass_text(line) for line in event.lines)
        lines.append(
            f"Dialogue: 0,{ass_time(event.start_ms / 1000.0)},"
            f"{ass_time(event.end_ms / 1000.0)},Caption,,"
            f"{SAFE_LEFT},{SAFE_RIGHT},{SAFE_BOTTOM},,{payload}"
        )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


# --------------------------------------------------------------------------- #
# Framing and provenance
# --------------------------------------------------------------------------- #


def _framing_filter(media: SourceMedia, display_width: int,
                    display_height: int) -> str:
    """Fit the full active frame, cropping only when a vertical source allows it.

    Horizontal sources and gaming footage are letterboxed so HUDs, facecams and
    scoreboards at the edges survive. A non-gaming vertical source is cropped to
    fill only when the crop loses at most 5% along either axis.
    """
    fit = (
        f"scale={OUTPUT_WIDTH}:{OUTPUT_HEIGHT}:force_original_aspect_ratio=decrease,"
        f"pad={OUTPUT_WIDTH}:{OUTPUT_HEIGHT}:(ow-iw)/2:(oh-ih)/2:color=black"
    )
    if display_width <= 0 or display_height <= 0 or display_width > display_height:
        return fit
    if str(getattr(media, "kind", "") or "").strip().lower() == "gaming":
        return fit
    target_ratio = OUTPUT_WIDTH / OUTPUT_HEIGHT
    source_ratio = display_width / display_height
    if source_ratio > target_ratio:
        lost = 1.0 - (display_height * target_ratio) / display_width
    else:
        lost = 1.0 - (display_width / target_ratio) / display_height
    if lost > 0.05:
        return fit
    return (
        f"scale={OUTPUT_WIDTH}:{OUTPUT_HEIGHT}:"
        "force_original_aspect_ratio=increase,"
        f"crop={OUTPUT_WIDTH}:{OUTPUT_HEIGHT}"
    )


def _audio_provenance(media: SourceMedia, transcript: Transcript | None,
                      window: ClipWindow, start_ms: int, end_ms: int,
                      events: Sequence[CaptionEvent]) -> str:
    has_audio = bool(getattr(media, "has_audio", False))
    if not has_audio:
        return AUDIO_SILENCE
    speech_words = _words_in_cut(transcript, start_ms, end_ms)
    if speech_words:
        return AUDIO_SPEECH if events else AUDIO_INCOMPLETE
    # A completed empty transcript is distinct from a missing one: for a visual
    # cut it proves the footage is speech-free. When transcription is absent we
    # cannot rule speech out, so the preview is held for a later retry.
    mode = str(getattr(window, "mode", "") or "").strip().lower()
    if mode == "spoken" or transcript is None:
        return AUDIO_INCOMPLETE
    return AUDIO_SOURCE


def _cut_bounds(media: SourceMedia, window: ClipWindow,
                measured_duration: float) -> tuple[int, int]:
    start_ms = max(0, int(getattr(window, "start_ms", 0)))
    end_ms = int(getattr(window, "end_ms", 0))
    source_ms = max(
        0,
        int(round(float(getattr(media, "duration_seconds", 0.0) or 0.0) * 1000)),
    )
    measured_ms = int(measured_duration * 1000) if measured_duration > 0.0 else 0
    if measured_ms > 0:
        source_ms = min(source_ms, measured_ms) if source_ms > 0 else measured_ms
    mode = str(getattr(window, "mode", "") or "").strip().lower()
    if mode == "spoken":
        start_ms = max(0, start_ms - SPOKEN_LEAD_MS)
        end_ms = end_ms + SPOKEN_TAIL_MS
    if source_ms > 0:
        end_ms = min(end_ms, source_ms)
    if end_ms <= start_ms:
        raise RenderError(
            f"empty cut for {getattr(window, 'video_id', '')}: "
            f"{start_ms}-{end_ms} ms"
        )
    return start_ms, end_ms


# --------------------------------------------------------------------------- #
# Rendering
# --------------------------------------------------------------------------- #


def _mean_luma(path: Path) -> float:
    with Image.open(path) as image:
        return float(ImageStat.Stat(image.convert("L")).mean[0])


def _extract_cover(master: Path, target: Path, duration_ms: int) -> Path:
    """Pick a legible, non-black frame from the lead-in or the highlight."""
    if target.exists():
        target.unlink()
    fractions = (0.02, 0.15, 0.4, 0.65, 0.9)
    for fraction in fractions:
        timestamp = max(0.0, min(duration_ms / 1000.0 - 0.04,
                                 duration_ms / 1000.0 * fraction))
        _run(
            [
                ffmpeg_bin(), "-y", "-nostdin", "-v", "error",
                "-ss", f"{timestamp:.3f}",
                "-i", str(master),
                "-frames:v", "1",
                "-q:v", "2",
                str(target),
            ],
            label="cover extraction",
            timeout=300.0,
        )
        if target.is_file() and target.stat().st_size > 0:
            try:
                luma = _mean_luma(target)
            except OSError:
                luma = 0.0
            if luma >= COVER_BLACK_LUMA:
                return target
    raise RenderError(
        f"no legible, non-black cover frame in {master} "
        f"(tried lead-in and highlight frames)"
    )


def _render_command(media: SourceMedia, master: Path, start_ms: int,
                    duration_ms: int, video_filter: str, has_audio: bool,
                    ass_name: str | None) -> list[str]:
    duration_s = duration_ms / 1000.0
    command = [
        ffmpeg_bin(), "-y", "-nostdin", "-v", "error",
        "-ss", f"{start_ms / 1000.0:.3f}",
        "-i", str(getattr(media, "path", "")),
    ]
    if not has_audio:
        command += [
            "-f", "lavfi",
            "-t", f"{duration_s:.3f}",
            "-i", "anullsrc=channel_layout=stereo:sample_rate=48000",
        ]

    video_chain = [video_filter, f"fps={OUTPUT_FPS}", "setsar=1", "format=yuv420p"]
    if ass_name:
        video_chain.append(f"ass={ass_name}")
    audio_source = "0:a:0" if has_audio else "1:a:0"
    # loudnorm on digital silence yields NaN samples that the AAC encoder
    # rejects, so generated silence is passed through untouched.
    normalize = (
        ",loudnorm=I=-14:TP=-1:LRA=11" if has_audio else ""
    )
    audio_chain = (
        f"[{audio_source}]apad,atrim=0:{duration_s:.3f},"
        f"asetpts=PTS-STARTPTS{normalize}[a]"
    )
    filter_complex = ";".join([
        f"[0:v]{','.join(video_chain)}[v]",
        audio_chain,
    ])
    command += [
        "-filter_complex", filter_complex,
        "-map", "[v]", "-map", "[a]",
        "-t", f"{duration_s:.3f}",
        "-r", str(OUTPUT_FPS),
        "-fps_mode", "cfr",
        "-c:v", "libx264", "-preset", "medium", "-crf", "20",
        "-pix_fmt", "yuv420p", "-profile:v", "high", "-level:v", "4.1",
        "-g", str(OUTPUT_FPS * 2), "-keyint_min", str(OUTPUT_FPS * 2),
        "-sc_threshold", "0", "-bf", "2", "-refs", "4",
        "-c:a", "aac", "-profile:a", "aac_low", "-b:a", "192k",
        "-ar", "48000", "-ac", "2",
        "-movflags", "+faststart",
        str(master),
    ]
    return command


def render_clip(media: SourceMedia, transcript: Transcript | None,
                window: ClipWindow, work_dir: Path) -> RenderedClip:
    """Cut, caption, export and cover one measured clip window."""
    work = Path(work_dir)
    work.mkdir(parents=True, exist_ok=True)
    source = Path(getattr(media, "path", ""))
    if not source.is_file():
        raise RenderError(f"source media not found: {source}")

    info, display_width, display_height = _display_geometry(source)
    start_ms, end_ms = _cut_bounds(media, window, float(info["duration_seconds"]))
    duration_ms = end_ms - start_ms
    mode = str(getattr(window, "mode", "") or "").strip().lower()
    video_id = str(getattr(media, "video_id", "") or getattr(window, "video_id", ""))
    events = _build_caption_events(transcript, start_ms, end_ms)
    provenance = _audio_provenance(media, transcript, window, start_ms, end_ms, events)
    has_audio = bool(getattr(media, "has_audio", False)) and bool(info["has_audio"])
    if not has_audio:
        # The delivered track is generated silence regardless of stale metadata.
        provenance = AUDIO_SILENCE

    safe_id = re.sub(r"[^A-Za-z0-9_-]", "_",
                     f"{video_id}_{mode}_{start_ms}_{end_ms}") or "clip"
    master = work / f"{safe_id}.mp4"
    cover = work / f"{safe_id}.jpg"
    if master.exists():
        master.unlink()

    ass_name = None
    if events:
        _write_ass(work, events)
        ass_name = "captions.ass"

    video_filter = _framing_filter(media, display_width, display_height)
    command = _render_command(
        media, master, start_ms, duration_ms, video_filter, has_audio, ass_name
    )
    _run(command, cwd=work, label="clip render", timeout=1800.0)
    if not master.is_file() or master.stat().st_size == 0:
        raise RenderError(f"clip render produced no output at {master}")

    _extract_cover(master, cover, duration_ms)
    warnings: list[str] = []
    if mode == "visual":
        warnings.append(f"visual highlight flagged for editorial review: {master}")
    return RenderedClip(
        master=master,
        cover=cover,
        caption_events=events,
        audio_provenance=provenance,
        start_ms=start_ms,
        end_ms=end_ms,
        mode=mode,
        video_id=video_id,
        work_dir=work,
        warnings=tuple(warnings),
    )


# --------------------------------------------------------------------------- #
# Quality gate
# --------------------------------------------------------------------------- #


def _black_seconds(master: Path) -> float:
    completed = _run(
        [
            ffmpeg_bin(), "-nostdin", "-v", "info",
            "-i", str(master),
            "-vf", f"blackdetect=d={BLACK_MIN_SECONDS}:pix_th=0.10",
            "-an", "-f", "null", "-",
        ],
        label="black detection",
        timeout=600.0,
    )
    longest = 0.0
    for match in re.finditer(r"black_duration:([0-9.]+)", completed.stderr or ""):
        try:
            longest = max(longest, float(match.group(1)))
        except ValueError:
            continue
    return longest


def validate_clip(rendered: RenderedClip, window: ClipWindow) -> ClipQA:
    """Decode and probe an export, returning errors, warnings and holds."""
    errors: list[str] = []
    warnings: list[str] = list(rendered.warnings)
    holds: list[str] = []
    master = Path(rendered.master)
    cover = Path(rendered.cover)

    if not master.is_file():
        return ClipQA(errors=(f"master not found: {master}",),
                      warnings=tuple(warnings), holds=tuple(holds))

    try:
        info = probe_video(master)
    except RenderError as exc:
        return ClipQA(errors=(f"cannot probe master: {exc}",),
                      warnings=tuple(warnings), holds=tuple(holds))

    if int(info["width"]) != OUTPUT_WIDTH or int(info["height"]) != OUTPUT_HEIGHT:
        errors.append(
            f"expected {OUTPUT_WIDTH}x{OUTPUT_HEIGHT}, got "
            f"{info['width']}x{info['height']}: {master}"
        )
    if abs(float(info["fps"]) - OUTPUT_FPS) > 0.5:
        errors.append(f"expected {OUTPUT_FPS} fps, got {info['fps']}: {master}")
    if str(info["video_codec"]).lower() not in {"h264", "avc1"}:
        errors.append(f"unexpected video codec {info['video_codec']!r}: {master}")
    if not info["has_audio"] or str(info["audio_codec"]).lower() != "aac":
        errors.append(f"expected an AAC audio stream, found {info['audio_codec']!r}: {master}")

    expected = rendered.duration_ms / 1000.0
    measured = float(info["duration_seconds"])
    if expected <= 0.0 or abs(measured - expected) > MAX_DURATION_DELTA_S:
        errors.append(
            f"duration {measured:.3f}s differs from cut {expected:.3f}s: {master}"
        )
    payload = _ffprobe(master)
    video_duration, audio_duration = _stream_durations(payload)
    if video_duration > 0.0 and audio_duration > 0.0 and abs(
        video_duration - audio_duration
    ) > MAX_AV_DELTA_S:
        errors.append(
            f"audio/video duration difference {abs(video_duration - audio_duration):.3f}s: {master}"
        )

    try:
        _run([ffmpeg_bin(), "-nostdin", "-v", "error", "-i", str(master),
              "-f", "null", "-"], label="decode check", timeout=600.0)
    except RenderError as exc:
        errors.append(f"master does not decode: {exc}")

    try:
        if _black_seconds(master) >= BLACK_MIN_SECONDS:
            errors.append(f"continuous black for 2s or more: {master}")
    except RenderError as exc:
        errors.append(f"black-frame check failed: {exc}")

    if not cover.is_file():
        errors.append(f"cover not found: {cover}")
    else:
        try:
            if _mean_luma(cover) < COVER_BLACK_LUMA:
                errors.append(f"black or unreadable cover: {cover}")
        except OSError as exc:
            errors.append(f"cover cannot be read ({exc}): {cover}")

    for index, event in enumerate(rendered.caption_events):
        if not (0 <= event.start_ms < event.end_ms <= rendered.duration_ms):
            errors.append(
                f"caption cue {index} outside the trim "
                f"({event.start_ms}-{event.end_ms} of {rendered.duration_ms} ms): {master}"
            )
        if len(event.lines) > CAPTION_MAX_LINES or any(
            len(line) > CAPTION_MAX_CHARS_PER_LINE for line in event.lines
        ):
            errors.append(f"caption cue {index} does not fit the safe-area box: {master}")

    mode = rendered.mode or str(getattr(window, "mode", "") or "").lower()

    def hold(message: str) -> None:
        # Recoverable, but the export must not be promoted: consumers that gate
        # on ``errors`` alone need to see it too.
        holds.append(message)
        errors.append(message)

    if rendered.audio_provenance == AUDIO_INCOMPLETE:
        hold(f"dialogue without measured captions; holding for transcript retry: {master}")
    elif rendered.audio_provenance == AUDIO_SILENCE:
        warnings.append(f"source silence documented; silent AAC track: {master}")
    elif rendered.audio_provenance == AUDIO_SOURCE:
        warnings.append(f"speech-free source audio; captions intentionally empty: {master}")
    if mode == "spoken" and rendered.audio_provenance != AUDIO_SPEECH:
        hold(f"spoken window lacks measured captions: {master}")
    warnings.append(f"review payoff, context, overlays and crop by eye: {master}")
    return ClipQA(errors=tuple(errors), warnings=tuple(warnings), holds=tuple(holds))


# --------------------------------------------------------------------------- #
# Copy-ready metadata
# --------------------------------------------------------------------------- #


def _clean_copy(value: object) -> str:
    return " ".join(str(value or "").split())


def _truncate_chars(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    if limit <= 1:
        return text[:limit]
    return text[:limit - 1].rstrip() + "…"


def _truncate_utf8(text: str, limit_bytes: int) -> str:
    if len(text.encode("utf-8")) <= limit_bytes:
        return text
    budget = max(0, limit_bytes - 3)
    cut = text[:budget]
    while cut and len(cut.encode("utf-8")) > budget:
        cut = cut[:-1]
    return cut.rstrip() + "…"


def _timestamp_label(start_ms: int) -> str:
    total = max(0, int(start_ms) // 1000)
    hours, rest = divmod(total, 3600)
    minutes, seconds = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{seconds:02d}" if hours else f"{minutes}:{seconds:02d}"


def _source_url(media: SourceMedia, start_ms: int) -> str:
    url = _clean_copy(getattr(media, "url", ""))
    if not url:
        url = f"https://www.youtube.com/watch?v={_clean_copy(getattr(media, 'video_id', ''))}"
    separator = "&" if "?" in url else "?"
    return f"{url}{separator}t={max(0, int(start_ms) // 1000)}s"


def _hook_text(transcript: Transcript | None, start_ms: int, end_ms: int) -> str:
    words = _words_in_cut(transcript, start_ms, end_ms)[:10]
    text = " ".join(_clean_copy(getattr(word, "text", "")) for word in words)
    return text or f"Moment at {_timestamp_label(start_ms)}"


def format_metadata(media: SourceMedia, window: ClipWindow, credit_line: str,
                    *, transcript: Transcript | None = None) -> str:
    """Build YouTube/Instagram copy with source attribution and limits."""
    start_ms = max(0, int(getattr(window, "start_ms", 0)))
    timestamp = _timestamp_label(start_ms)
    source = _source_url(media, start_ms)
    creator = _truncate_chars(
        _clean_copy(getattr(media, "creator", "")) or "Unknown creator", 120
    )
    credit = _clean_copy(credit_line)
    attribution = f"Source: {creator} | {source} | from {timestamp}"
    if credit:
        attribution += f" | Credit: {credit}"
    if len(attribution.encode("utf-8")) > YOUTUBE_DESCRIPTION_BYTES or len(attribution) > INSTAGRAM_CAPTION_LIMIT:
        raise ValueError("required source attribution exceeds platform limits")

    title_source = _clean_copy(getattr(media, "title", "")) or "Clip"
    title = _truncate_chars(f"{title_source} — {timestamp}", YOUTUBE_TITLE_LIMIT)
    hook = _hook_text(transcript, start_ms, int(getattr(window, "end_ms", start_ms)))

    body = f"{hook}\nClip from {timestamp} in the source video."
    reserved = len(("\n\n" + attribution).encode("utf-8"))
    body = _truncate_utf8(body, max(0, YOUTUBE_DESCRIPTION_BYTES - reserved))
    description = f"{body}\n\n{attribution}" if body else attribution
    caption_reserve = len(attribution) + 2
    caption_body = _truncate_chars(hook, max(0, INSTAGRAM_CAPTION_LIMIT - caption_reserve))
    caption = f"{caption_body}\n\n{attribution}" if caption_body else attribution

    parts = [
        "YOUTUBE SHORTS\n==============",
        f"TITLE: {title}",
        "DESCRIPTION:\n" + description,
        "INSTAGRAM REELS\n================",
        "CAPTION:\n" + caption,
        "SOURCE / RIGHTS CREDIT\n----------------------",
        attribution,
    ]
    return "\n".join(parts) + "\n"

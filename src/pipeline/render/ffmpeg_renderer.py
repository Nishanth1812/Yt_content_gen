"""FFmpeg-native renderer for vertical short-form video.

The renderer is deliberately dumb: it consumes a :class:`~pipeline.render.shot_plan.ShotPlan`
(absolute timeline positions, already measured upstream) and an optional libass
``.ass`` subtitle file, then does three passes of plain ``ffmpeg``:

1. normalise every shot into an identical intermediate segment
   (same codec, GOP, size and frame rate so they can be joined losslessly),
2. join the segments (concat demuxer for pure cuts, ``xfade`` chains for
   crossfades, or a mix of both),
3. composite the subtitle track and audio into the delivered file.

No MoviePy, no per-frame Python: every pixel operation is a filtergraph string
passed to ``ffmpeg`` as a single ``argv`` element, so there is no shell quoting
to get wrong.
"""

from __future__ import annotations

import json
import os
import shutil
import tempfile
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable, Sequence

from core.subprocess_runner import RunResult, SubprocessFailed, SubprocessTimeout, run_checked
from ..audio.mixdown import resolve_ffmpeg_binary, resolve_ffprobe_binary
from .shot_plan import Shot, ShotPlan
from ..edit_timeline import Timeline, validate_timeline

__all__ = [
    "RenderError",
    "RenderOptions",
    "RenderResult",
    "build_render_command",
    "render_timeline",
    "extract_cover",
    "ffmpeg_bin",
    "ffprobe_bin",
    "grade_filter",
    "motion_filter",
    "probe_video",
    "render_short",
]

#: Transition names that require an ``xfade`` join.
X_FADE_TRANSITIONS: tuple[str, ...] = ("crossfade", "dip_to_black")

#: Above this many inputs an xfade chain gets slow and fragile; concat instead.
MAX_XFADE_INPUTS = 24

#: Upscale factor applied before ``zoompan`` (zoompan jitters on small frames).
ZOOM_UPSCALE = 2

_IMAGE_SUFFIXES = frozenset({".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"})
_IMAGE_CODECS = frozenset({"png", "mjpeg", "bmp", "webp", "tiff"})

_GRADES: dict[str, str] = {
    "default": (
        "eq=contrast=1.06:brightness=0.012:saturation=1.12,"
        "unsharp=5:5:0.6:5:5:0.0,vignette=PI/5"
    ),
    "warm": (
        "eq=contrast=1.08:brightness=0.015:saturation=1.18:"
        "gamma_r=1.04:gamma_b=0.96,unsharp=5:5:0.6:5:5:0.0"
    ),
    "cool": (
        "eq=contrast=1.05:brightness=0.010:saturation=1.10:"
        "gamma_r=0.96:gamma_b=1.05,unsharp=5:5:0.6:5:5:0.0"
    ),
    "none": "",
}


class RenderError(RuntimeError):
    """Raised when a render cannot be completed."""


@dataclass(frozen=True)
class RenderResult:
    """Facts about a finished render, measured from the delivered file."""

    output_path: str
    duration_seconds: float
    width: int
    height: int
    fps: float
    has_audio: bool
    video_codec: str = ""
    audio_codec: str = ""
    shot_count: int = 0
    warnings: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        """Serialise to plain JSON-compatible data."""
        return {
            "output_path": self.output_path,
            "duration_seconds": self.duration_seconds,
            "width": self.width,
            "height": self.height,
            "fps": self.fps,
            "has_audio": self.has_audio,
            "video_codec": self.video_codec,
            "audio_codec": self.audio_codec,
            "shot_count": self.shot_count,
            "warnings": list(self.warnings),
        }


@dataclass(frozen=True)
class RenderOptions:
    """Encoder settings for :func:`render_short`.

    ``width``/``height``/``fps`` are only used when the incoming plan leaves
    them unset (``<= 0``): the plan is the authoritative description of the
    deliverable, the options are the fallback.
    """

    width: int = 1080
    height: int = 1920
    fps: int = 30
    crf: int = 18
    preset: str = "slow"
    video_bitrate: str = ""
    audio_bitrate: str = "256k"
    audio_sample_rate: int = 48000
    target_lufs: float = -14.0
    true_peak_db: float = -1.0
    workdir: str = ""
    keep_intermediates: bool = False


@dataclass(frozen=True)
class _AssetInfo:
    """What ffprobe told us about a shot asset."""

    path: Path
    is_image: bool
    duration: float
    has_video: bool


@dataclass(frozen=True)
class _Segment:
    """A normalised shot segment on disk."""

    index: int
    path: Path
    duration: float
    shot: Shot


# --------------------------------------------------------------------------- #
# Binary discovery
# --------------------------------------------------------------------------- #


@lru_cache(maxsize=1)
def ffmpeg_bin() -> str:
    """Absolute path to ``ffmpeg``; raise :class:`RenderError` when missing."""
    try:
        return resolve_ffmpeg_binary()
    except RuntimeError as exc:
        raise RenderError(str(exc)) from exc


@lru_cache(maxsize=1)
def ffprobe_bin() -> str:
    """Absolute path to ``ffprobe``; raise :class:`RenderError` when missing."""
    try:
        return resolve_ffprobe_binary()
    except RuntimeError as exc:
        raise RenderError(str(exc)) from exc


# --------------------------------------------------------------------------- #
# Filtergraph builders
# --------------------------------------------------------------------------- #


def motion_filter(motion: str, frames: int, fps: int, width: int, height: int) -> str:
    """Build the Kenyan-Burns style motion chain for one shot.

    The asset is upscaled before ``zoompan`` and scaled back afterwards because
    zoompan's integer rounding is visible when it works on a small frame.

    Returns an empty string for ``static`` (no motion filter at all).
    ``d=1`` is intentional: the input is already a frame stream at ``fps``
    (looped image or looped video), so one input frame must yield one output
    frame while ``on`` keeps counting across the whole shot.
    """
    frames = max(1, int(frames))
    up_w = int(width) * ZOOM_UPSCALE
    up_h = int(height) * ZOOM_UPSCALE
    pan_x = "iw/2-(iw/zoom/2)"
    pan_y = "ih/2-(ih/zoom/2)"

    if motion == "push_in":
        expression = (
            f"zoompan=z='min(1.0+on*0.0006,1.25)':d=1:x='{pan_x}':y='{pan_y}'"
            f":s={int(width)}x{int(height)}:fps={int(fps)}"
        )
    elif motion == "pull_out":
        expression = (
            f"zoompan=z='max(1.25-on*0.0006,1.0)':d=1:x='{pan_x}':y='{pan_y}'"
            f":s={int(width)}x{int(height)}:fps={int(fps)}"
        )
    elif motion == "pan_left":
        expression = (
            f"zoompan=z='1.15':x='(iw-iw/zoom)*(1-on/{frames})':y='{pan_y}'"
            f":d=1:s={int(width)}x{int(height)}:fps={int(fps)}"
        )
    elif motion == "pan_right":
        expression = (
            f"zoompan=z='1.15':x='(iw-iw/zoom)*(on/{frames})':y='{pan_y}'"
            f":d=1:s={int(width)}x{int(height)}:fps={int(fps)}"
        )
    elif motion == "static":
        return ""
    else:
        raise RenderError(
            f"unknown motion {motion!r} "
            f"(expected one of push_in, pull_out, pan_left, pan_right, static)"
        )

    return (
        f"scale={up_w}:{up_h},{expression},scale={int(width)}:{int(height)}"
    )


def grade_filter(grade: str) -> str:
    """Build the colour-grade chain for one shot (empty string means none)."""
    if grade not in _GRADES:
        raise RenderError(
            f"unknown grade {grade!r} (expected one of {', '.join(_GRADES)})"
        )
    return _GRADES[grade]


def _segment_filter(
    shot: Shot, width: int, height: int, fps: int
) -> str:
    """Full ``-vf`` for one normalised segment."""
    chain = [
        f"scale={width}:{height}:force_original_aspect_ratio=increase",
        f"crop={width}:{height}",
        f"fps={fps}",
        "setsar=1",
        "format=yuv420p",
    ]
    frames = max(1, round(shot.duration * fps))
    motion = motion_filter(shot.motion, frames, fps, width, height)
    if motion:
        chain.append(motion)
    grade = grade_filter(shot.grade)
    if grade:
        chain.append(grade)
    chain.append("format=yuv420p")
    return ",".join(chain)


# --------------------------------------------------------------------------- #
# Subprocess plumbing
# --------------------------------------------------------------------------- #


def _run(
    args: Sequence[str],
    *,
    cwd: Path | str | None = None,
    label: str,
    timeout: float = 1800.0,
) -> RunResult:
    """Run a media command with a bounded process tree."""
    try:
        return run_checked(list(args), cwd=str(cwd) if cwd is not None else None,
                           label=label, timeout_s=timeout)
    except SubprocessFailed as exc:
        error = RenderError(f"{label} failed (exit {exc.returncode}): {_stderr_lines(exc.stderr_tail)}")
        error.stderr_tail = exc.stderr_tail
        raise error from exc
    except SubprocessTimeout as exc:
        error = RenderError(
            f"{label}: could not run ffmpeg (timed out after {timeout:g}s): {_stderr_lines(exc.stderr_tail)}"
        )
        error.stderr_tail = exc.stderr_tail
        raise error from exc
    except FileNotFoundError as exc:
        raise RenderError(f"{label}: executable not found ({exc})") from exc
    except OSError as exc:
        raise RenderError(f"{label}: could not run ffmpeg ({exc})") from exc


def _stderr_lines(stderr_tail: str) -> str:
    """Last six stderr lines joined for a one-line error message (the pre-P1c format)."""
    lines = (stderr_tail or "").strip().splitlines()
    return " | ".join(lines[-6:]) if lines else "no output"


def _ffprobe_json(path: Path) -> dict[str, Any]:
    completed = _run(
        [
            ffprobe_bin(),
            "-v",
            "quiet",
            "-print_format",
            "json",
            "-show_format",
            "-show_streams",
            str(path),
        ],
        label=f"ffprobe {Path(path).name}",
        timeout=120.0,
    )
    try:
        payload = json.loads(completed.stdout or "{}")
    except json.JSONDecodeError as exc:
        raise RenderError(f"ffprobe returned malformed JSON for {path}: {exc}") from exc
    if not isinstance(payload, dict):
        raise RenderError(f"ffprobe returned no data for {path}")
    return payload


def _as_float(value: Any, default: float = 0.0) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return number if number == number else default  # reject NaN


def _fraction(value: Any, default: float = 0.0) -> float:
    """Parse an ffprobe rational such as ``30000/1001`` into a float."""
    text = str(value or "").strip()
    if "/" in text:
        numerator, _, denominator = text.partition("/")
        denominator_value = _as_float(denominator, 0.0)
        if denominator_value == 0.0:
            return default
        return _as_float(numerator, 0.0) / denominator_value
    return _as_float(text, default)


def _duration_of(payload: dict[str, Any]) -> float:
    """Best-effort duration for a container, falling back to its video stream."""
    container = payload.get("format") or {}
    duration = _as_float(container.get("duration"), 0.0)
    if duration <= 0.0:
        for stream in payload.get("streams") or ():
            duration = _as_float(stream.get("duration"), 0.0)
            if duration > 0.0:
                break
    return max(0.0, duration)


def probe_video(path: str | Path) -> dict:
    """Return duration, geometry, frame rate and codec facts for a media file."""
    target = Path(path)
    if not target.is_file():
        raise RenderError(f"cannot probe missing file: {target}")
    payload = _ffprobe_json(target)
    streams = payload.get("streams") or ()
    video = next((s for s in streams if s.get("codec_type") == "video"), {})
    audio = next((s for s in streams if s.get("codec_type") == "audio"), {})
    container = payload.get("format") or {}
    fps = _fraction(video.get("avg_frame_rate"), 0.0) or _fraction(
        video.get("r_frame_rate"), 0.0
    )
    size_bytes = int(_as_float(container.get("size"), 0.0)) or target.stat().st_size
    return {
        "duration_seconds": _duration_of(payload),
        "width": int(video.get("width") or 0),
        "height": int(video.get("height") or 0),
        "fps": round(fps, 6),
        "has_audio": bool(audio),
        "video_codec": str(video.get("codec_name") or ""),
        "audio_codec": str(audio.get("codec_name") or ""),
        "bitrate": int(_as_float(container.get("bit_rate"), 0.0)),
        "size_bytes": size_bytes,
    }


def _inspect_asset(path: Path) -> _AssetInfo:
    """Classify a shot asset as still image or video and measure its duration."""
    if not path.is_file():
        raise RenderError(f"asset not found: {path}")
    payload = _ffprobe_json(path)
    streams = payload.get("streams") or ()
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    if video is None:
        raise RenderError(f"asset has no video stream: {path}")
    codec = str(video.get("codec_name") or "").lower()
    duration = _duration_of(payload)
    is_image = path.suffix.lower() in _IMAGE_SUFFIXES or codec in _IMAGE_CODECS
    if not is_image and duration <= 0.0:
        # A container ffprobe cannot put a clock on behaves like a still.
        is_image = True
    return _AssetInfo(
        path=path, is_image=is_image, duration=duration, has_video=True
    )


# --------------------------------------------------------------------------- #
# Phase 1 - normalise each shot into a segment
# --------------------------------------------------------------------------- #


def _segment_input_args(shot: Shot, info: _AssetInfo, fps: int) -> list[str]:
    """Build the ``-i`` half of the segment command (seek/loop handling)."""
    if info.is_image:
        return [
            "-loop",
            "1",
            "-framerate",
            str(int(fps)),
            "-i",
            str(info.path),
        ]

    source_in = max(0.0, min(float(shot.source_in), max(0.0, info.duration - 0.1)))
    args: list[str] = []
    if info.duration < source_in + shot.duration + 0.05:
        # The asset cannot cover the shot: loop it and let -t do the cutting.
        args += ["-stream_loop", "-1"]
    if source_in > 0.0:
        args += ["-ss", f"{source_in:.3f}"]
    args += ["-i", str(info.path)]
    return args


def _segment_command(
    shot: Shot,
    info: _AssetInfo,
    out_path: Path,
    *,
    options: RenderOptions,
    width: int,
    height: int,
    fps: int,
) -> list[str]:
    """One ffmpeg invocation producing ``seg_<i>.mp4``."""
    gop = max(2, int(round(fps * 2)))
    command = [
        ffmpeg_bin(),
        "-y",
        "-v",
        "error",
        *_segment_input_args(shot, info, fps),
        "-t",
        f"{shot.duration:.3f}",
        "-vf",
        _segment_filter(shot, width, height, fps),
        "-an",
        "-c:v",
        "libx264",
        "-preset",
        options.preset,
        "-crf",
        str(int(options.crf)),
        "-pix_fmt",
        "yuv420p",
        "-profile:v",
        "high",
        "-g",
        str(gop),
        "-keyint_min",
        str(gop),
        "-sc_threshold",
        "0",
        "-video_track_timescale",
        "90000",
        "-movflags",
        "+faststart",
        str(out_path),
    ]
    return command


def _render_segments(
    plan: ShotPlan,
    *,
    options: RenderOptions,
    width: int,
    height: int,
    fps: int,
    workdir: Path,
    notify: Callable[[str], None],
    warnings: list[str],
) -> list[_Segment]:
    """Phase 1: render every usable shot, skipping assets that cannot be read."""
    segments: list[_Segment] = []
    total = len(plan.shots)
    for index, shot in enumerate(plan.shots):
        notify(f"shot {index + 1}/{total}")
        asset = Path(shot.asset_path)
        out_path = workdir / f"seg_{index:03d}.mp4"
        try:
            info = _inspect_asset(asset)
            command = _segment_command(
                shot,
                info,
                out_path,
                options=options,
                width=width,
                height=height,
                fps=fps,
            )
            _run(command, cwd=workdir, label=f"shot {index + 1} ({asset.name})")
            if not out_path.is_file() or out_path.stat().st_size == 0:
                raise RenderError("ffmpeg produced no segment file")
            duration = _duration_of(_ffprobe_json(out_path)) or shot.duration
        except RenderError as exc:
            warnings.append(f"skipped shot {index + 1}: {exc}")
            continue
        segments.append(
            _Segment(index=index, path=out_path, duration=duration, shot=shot)
        )
    return segments


# --------------------------------------------------------------------------- #
# Phase 2 - join the segments
# --------------------------------------------------------------------------- #


def _clamp_crossfade(duration: float, left: float, right: float, fps: int) -> float:
    """Keep a crossfade inside both neighbours and at least one frame long."""
    floor = 1.0 / max(1, fps)
    ceiling = max(floor, min(left, right) * 0.5)
    return max(floor, min(float(duration), ceiling))


def _xfade_chain(group: Sequence[_Segment], fps: int) -> tuple[str, str, float]:
    """Build the filter_complex chain for one crossfade run.

    Returns ``(chain, final_label, output_duration)``.  ``offset`` is measured
    on the *accumulated* output timeline, so every transition lands one
    crossfade-duration before the end of the material joined so far.
    """
    parts: list[str] = []
    label = "[0:v]"
    current = float(group[0].duration)
    for position, segment in enumerate(group[1:], start=1):
        crossfade = _clamp_crossfade(
            segment.shot.transition_duration, current, segment.duration, fps
        )
        offset = max(0.0, current - crossfade)
        transition = (
            "fade" if segment.shot.transition == "crossfade" else "fadeblack"
        )
        out_label = f"[vx{position}]"
        parts.append(
            f"{label}[{position}:v]xfade=transition={transition}"
            f":duration={crossfade:.3f}:offset={offset:.3f}{out_label}"
        )
        label = out_label
        current = current + segment.duration - crossfade
    return ";".join(parts), label, current


def _concat_file(workdir: Path, name: str, paths: Sequence[Path]) -> Path:
    """Write a concat-demuxer list pointing at absolute segment paths."""
    listing = workdir / name
    lines = []
    for path in paths:
        escaped = path.resolve().as_posix().replace("'", "'\\''")
        lines.append(f"file '{escaped}'")
    listing.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return listing


def _concat_copy(
    listing: Path, out_path: Path, *, label: str, workdir: Path
) -> None:
    _run(
        [
            ffmpeg_bin(),
            "-y",
            "-v",
            "error",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            str(listing),
            "-c",
            "copy",
            "-movflags",
            "+faststart",
            str(out_path),
        ],
        cwd=workdir,
        label=label,
    )


def _xfade_group(
    group: Sequence[_Segment],
    out_path: Path,
    *,
    options: RenderOptions,
    width: int,
    height: int,
    fps: int,
    workdir: Path,
) -> None:
    """Join one crossfade run into a single re-encoded file."""
    chain, label, _ = _xfade_chain(group, fps)
    gop = max(2, int(round(fps * 2)))
    command = [ffmpeg_bin(), "-y", "-v", "error"]
    for segment in group:
        command += ["-i", str(segment.path)]
    command += [
        "-filter_complex",
        chain,
        "-map",
        label,
        "-an",
        "-c:v",
        "libx264",
        "-preset",
        options.preset,
        "-crf",
        str(int(options.crf)),
        "-pix_fmt",
        "yuv420p",
        "-profile:v",
        "high",
        "-g",
        str(gop),
        "-keyint_min",
        str(gop),
        "-sc_threshold",
        "0",
        "-video_track_timescale",
        "90000",
        "-r",
        str(int(fps)),
        "-fps_mode",
        "cfr",
        "-movflags",
        "+faststart",
        str(out_path),
    ]
    _run(command, cwd=workdir, label="joining crossfades")


def _split_runs(segments: Sequence[_Segment]) -> list[list[_Segment]]:
    """Group consecutive shots so a ``cut`` always starts a new group."""
    groups: list[list[_Segment]] = [[segments[0]]]
    for segment in segments[1:]:
        if segment.shot.transition in X_FADE_TRANSITIONS:
            groups[-1].append(segment)
        else:
            groups.append([segment])
    return groups


def _join_segments(
    segments: Sequence[_Segment],
    workdir: Path,
    *,
    options: RenderOptions,
    width: int,
    height: int,
    fps: int,
    notify: Callable[[str], None],
    warnings: list[str],
) -> Path:
    """Phase 2: produce ``visual.mp4`` from the normalised segments."""
    notify("joining segments")
    visual_path = workdir / "visual.mp4"
    if len(segments) == 1:
        return segments[0].path

    groups = _split_runs(segments)
    if len(groups) == 1:
        group = groups[0]
        if len(group) > MAX_XFADE_INPUTS:
            warnings.append(
                f"{len(group)} shots exceed the {MAX_XFADE_INPUTS}-input xfade "
                "limit; joining them with hard cuts"
            )
            listing = _concat_file(workdir, "concat.txt", [s.path for s in group])
            _concat_copy(listing, visual_path, label="joining segments", workdir=workdir)
            return visual_path
        _xfade_group(
            group,
            visual_path,
            options=options,
            width=width,
            height=height,
            fps=fps,
            workdir=workdir,
        )
        return visual_path

    # Mixed cuts and crossfades: render each run on its own, then concat.
    joined: list[Path] = []
    for run_index, group in enumerate(groups):
        if len(group) == 1:
            joined.append(group[0].path)
            continue
        if len(group) > MAX_XFADE_INPUTS:
            warnings.append(
                f"run {run_index + 1} has {len(group)} shots, above the "
                f"{MAX_XFADE_INPUTS}-input xfade limit; using hard cuts"
            )
            run_path = workdir / f"run_{run_index:03d}.mp4"
            listing = _concat_file(
                workdir, f"run_{run_index:03d}.txt", [s.path for s in group]
            )
            _concat_copy(
                listing, run_path, label=f"joining run {run_index + 1}", workdir=workdir
            )
            joined.append(run_path)
            continue
        run_path = workdir / f"run_{run_index:03d}.mp4"
        _xfade_group(
            group,
            run_path,
            options=options,
            width=width,
            height=height,
            fps=fps,
            workdir=workdir,
        )
        joined.append(run_path)

    listing = _concat_file(workdir, "concat.txt", joined)
    _concat_copy(listing, visual_path, label="joining segments", workdir=workdir)
    return visual_path


# --------------------------------------------------------------------------- #
# Phase 3 - final composite
# --------------------------------------------------------------------------- #


def _measure_audio(audio: Path, options: RenderOptions) -> dict[str, object] | None:
    """Pass 1 of the two-pass loudnorm: measure ``audio`` (None when it cannot be measured)."""
    if options.target_lufs >= 0.0:
        return None
    from pipeline.audio.mixdown import _last_loudnorm_json, _loudnorm_filter

    try:
        completed = _run(
            [ffmpeg_bin(), "-hide_banner", "-nostats", "-i", str(audio), "-af",
             _loudnorm_filter(options.target_lufs, options.true_peak_db, 11.0), "-f", "null", "-"],
            label="loudnorm pass 1", timeout=300.0)
        return _last_loudnorm_json(completed.stderr_tail or "")
    except (RenderError, RuntimeError):
        return None


def _audio_filter(options: RenderOptions, measured: dict[str, object] | None = None) -> str:
    """Loudness-normalise the mix to the delivery target (two-pass when ``measured``)."""
    if options.target_lufs >= 0.0:
        return ""
    if measured:
        from pipeline.audio.mixdown import _loudnorm_filter

        return _loudnorm_filter(options.target_lufs, options.true_peak_db, 11.0, measured,
                                linear=True, print_format="summary")
    parts = [f"loudnorm=I={options.target_lufs:.1f}"]
    if options.true_peak_db < 0.0:
        parts.append(f"TP={options.true_peak_db:.1f}")
    parts.append("LRA=11")
    return ":".join(parts)


def _stage_fonts(workdir: Path) -> bool:
    """Copy the project typefaces next to the subtitle file for libass.

    libass resolves a style's font by name and only searches the directory it
    is given. The design system targets Montserrat and Anton, which are not
    installed system-wide, so they are staged into the render directory and
    handed over with ``fontsdir=.``. Returns True when at least one face was
    staged.
    """
    source_dir = Path(__file__).resolve().parents[3] / "assets" / "fonts"
    if not source_dir.is_dir():
        return False
    staged = False
    for font in source_dir.glob("*.ttf"):
        try:
            shutil.copyfile(font, workdir / font.name)
            staged = True
        except OSError:
            continue
    return staged


def _final_command(
    visual_path: Path,
    audio_path: Path | None,
    ass_name: str | None,
    out_path: Path,
    *,
    options: RenderOptions,
    fps: int,
    audio_duration: float,
    visual_duration: float,
    fonts_dir: bool = False,
    measured_loudness: dict[str, object] | None = None,
) -> list[str]:
    gop = max(2, int(round(fps * 2)))
    command = [ffmpeg_bin(), "-y", "-v", "error", "-i", str(visual_path)]
    if audio_path is not None:
        command += ["-i", str(audio_path)]

    filters: list[str] = []
    if ass_name:
        # Relative name + cwd keeps the Windows drive colon out of the graph.
        # libass can only see faces in a directory it is told about, so the
        # project font directory is staged next to the subtitle file and
        # handed over as `fontsdir=.`.
        filters.append(f"ass={ass_name}:fontsdir=." if fonts_dir else f"ass={ass_name}")
    if audio_path is not None and audio_duration > visual_duration + 0.05:
        # Audio outlasts the picture: freeze the last frame instead of
        # truncating the track with -shortest.
        filters.append(
            f"tpad=stop_mode=clone:stop_duration={audio_duration - visual_duration + 0.02:.3f}"
        )
    # Filter graphs reset colour metadata; restate bt709 limited range so players never guess.
    filters.append("setparams=color_primaries=bt709:color_trc=bt709:colorspace=bt709:range=tv")
    command += ["-vf", ",".join(filters)]

    command += ["-map", "0:v:0"]
    if audio_path is not None:
        command += ["-map", "1:a:0"]

    command += [
        "-c:v",
        "libx264",
        "-profile:v",
        "high",
        "-level:v",
        "4.1",
        "-preset",
        options.preset,
    ]
    if options.video_bitrate:
        command += ["-b:v", options.video_bitrate]
    else:
        command += ["-crf", str(int(options.crf))]
    command += [
        "-pix_fmt",
        "yuv420p",
        "-color_primaries",
        "bt709",
        "-color_trc",
        "bt709",
        "-colorspace",
        "bt709",
        "-color_range",
        "tv",
        "-g",
        str(gop),
        "-keyint_min",
        str(gop),
        "-sc_threshold",
        "0",
        "-bf",
        "2",
        "-refs",
        "4",
        "-r",
        str(int(fps)),
        "-fps_mode",
        "cfr",
    ]
    if audio_path is not None:
        audio_filter = _audio_filter(options, measured_loudness)
        if audio_filter:
            command += ["-af", audio_filter]
        command += [
            "-c:a",
            "aac",
            "-profile:a",
            "aac_low",
            "-b:a",
            options.audio_bitrate,
            "-ar",
            str(int(options.audio_sample_rate)),
            "-ac",
            "2",
            "-shortest",
        ]
    else:
        command += ["-an"]
    command += ["-movflags", "+faststart", str(out_path)]
    return command


# --------------------------------------------------------------------------- #
# Public API
# --------------------------------------------------------------------------- #


def build_render_command(timeline: Timeline, output: Path) -> list[str]:
    """Build a deterministic FFmpeg argv for a measured visual timeline."""
    validate_timeline(timeline)
    if not timeline.visuals:
        raise RenderError("timeline has no visual intervals")
    visual_end = max(item.destination_end_ms for item in timeline.visuals)
    if timeline.duration_ms - visual_end > 50:
        raise RenderError("visual timeline ends more than 50 ms before audio")

    fps = 30
    command = [ffmpeg_bin(), "-y", "-v", "error"]
    for item in timeline.visuals:
        command += ["-ss", f"{item.source_in_ms / 1000:.3f}", "-t", f"{item.duration_ms / 1000:.3f}", "-i", str(item.asset_path)]
    if len(timeline.visuals) == 1:
        filters = "[0:v]setpts=PTS-STARTPTS,fps=30,format=yuv420p[vout]"
    else:
        labels = "".join(f"[{i}:v]setpts=PTS-STARTPTS,fps=30,format=yuv420p[v{i}];" for i in range(len(timeline.visuals)))
        labels += "".join(f"[v{i}]" for i in range(len(timeline.visuals)))
        filters = labels + f"concat=n={len(timeline.visuals)}:v=1:a=0[vout]"
    command += ["-filter_complex", filters, "-map", "[vout]", "-an", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-r", str(fps), "-fps_mode", "cfr", "-movflags", "+faststart", str(output)]
    return command


def render_timeline(timeline: Timeline, output: Path) -> Path:
    """Render a timeline using the shared checked subprocess runner."""
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    _run(build_render_command(timeline, output), label="timeline render")
    return output


def _resolve_audio(audio_path: str | Path | None) -> Path | None:
    if audio_path is None:
        return None
    candidate = Path(audio_path)
    return candidate if candidate.is_file() else None


def render_short(
    plan: ShotPlan,
    audio_path: str | Path,
    output_path: str | Path,
    ass_path: str | Path | None = None,
    options: RenderOptions | None = None,
    progress: Callable[[str], None] | None = None,
) -> RenderResult:
    """Render ``plan`` to a vertical short with FFmpeg.

    Missing or undecodable shot assets are skipped and reported in
    :attr:`RenderResult.warnings`; only a plan with no usable shot raises.
    """
    notify = progress or (lambda _message: None)
    settings = options or RenderOptions()

    if not plan.shots:
        raise RenderError("shot plan contains no shots")
    problems = plan.validate()
    warnings: list[str] = [f"plan: {problem}" for problem in problems]

    width = int(plan.width) if int(plan.width) > 0 else int(settings.width)
    height = int(plan.height) if int(plan.height) > 0 else int(settings.height)
    fps = int(plan.fps) if int(plan.fps) > 0 else int(settings.fps)
    if fps <= 0:
        raise RenderError("cannot render without a frame rate")

    output = Path(output_path).resolve()
    output.parent.mkdir(parents=True, exist_ok=True)

    if settings.workdir:
        workdir = Path(settings.workdir).resolve()
        workdir.mkdir(parents=True, exist_ok=True)
        owned_workdir: Path | None = None
    else:
        owned_workdir = Path(tempfile.mkdtemp(prefix="ffshort_render_"))
        workdir = owned_workdir

    try:
        segments = _render_segments(
            plan,
            options=settings,
            width=width,
            height=height,
            fps=fps,
            workdir=workdir,
            notify=notify,
            warnings=warnings,
        )
        if not segments:
            raise RenderError(
                "no shot could be rendered; "
                + ("; ".join(warnings) if warnings else "check the asset paths")
            )

        visual_path = _join_segments(
            segments,
            workdir,
            options=settings,
            width=width,
            height=height,
            fps=fps,
            notify=notify,
            warnings=warnings,
        )
        visual_duration = (
            _duration_of(_ffprobe_json(visual_path))
            if len(segments) > 1
            else segments[0].duration
        )

        notify("encoding final")
        audio = _resolve_audio(audio_path)
        if audio is None and audio_path is not None:
            warnings.append(f"audio missing, rendering silent: {audio_path}")
        audio_duration = 0.0
        if audio is not None:
            try:
                audio_duration = _duration_of(_ffprobe_json(audio))
            except RenderError as exc:
                warnings.append(f"audio unreadable, rendering silent: {exc}")
                audio = None

        ass_name: str | None = None
        fonts_staged = False
        if ass_path is not None:
            source = Path(ass_path)
            if source.is_file():
                ass_name = "captions.ass"
                shutil.copyfile(source, workdir / ass_name)
                fonts_staged = _stage_fonts(workdir)
            else:
                warnings.append(f"subtitle file missing, rendering without captions: {source}")

        temp_output = output.parent / f".{output.stem}.rendering{output.suffix or '.mp4'}"
        if temp_output.exists():
            temp_output.unlink()
        command = _final_command(
            visual_path,
            audio,
            ass_name,
            temp_output,
            options=settings,
            fps=fps,
            audio_duration=audio_duration,
            visual_duration=visual_duration,
            fonts_dir=fonts_staged,
            measured_loudness=_measure_audio(audio, settings) if audio is not None else None,
        )
        try:
            _run(command, cwd=workdir, label="final encode")
        except RenderError:
            if temp_output.exists():
                temp_output.unlink()
            raise
        if not temp_output.is_file() or temp_output.stat().st_size == 0:
            raise RenderError("final encode produced no output file")
        os.replace(temp_output, output)
    finally:
        if (
            owned_workdir is not None
            and not settings.keep_intermediates
            and owned_workdir.is_dir()
        ):
            shutil.rmtree(owned_workdir, ignore_errors=True)

    measured = probe_video(output)
    notify("done")
    return RenderResult(
        output_path=str(output),
        duration_seconds=float(measured["duration_seconds"]),
        width=int(measured["width"]),
        height=int(measured["height"]),
        fps=float(measured["fps"]),
        has_audio=bool(measured["has_audio"]),
        video_codec=str(measured["video_codec"]),
        audio_codec=str(measured["audio_codec"]),
        shot_count=len(segments),
        warnings=tuple(warnings),
    )


def extract_cover(
    video_path: str | Path,
    output_path: str | Path,
    timestamp: float = 0.5,
    width: int = 1080,
    height: int = 1920,
) -> str:
    """Write a single cropped still from ``video_path`` and return its path."""
    source = Path(video_path)
    if not source.is_file():
        raise RenderError(f"cannot extract a cover from missing video: {source}")
    target = Path(output_path).resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        target.unlink()
    _run(
        [
            ffmpeg_bin(),
            "-y",
            "-v",
            "error",
            "-ss",
            f"{max(0.0, float(timestamp)):.3f}",
            "-i",
            str(source),
            "-frames:v",
            "1",
            "-vf",
            (
                f"scale={int(width)}:{int(height)}:force_original_aspect_ratio=increase,"
                f"crop={int(width)}:{int(height)}"
            ),
            "-q:v",
            "2",
            str(target),
        ],
        label="cover extraction",
        timeout=300.0,
    )
    if not target.is_file() or target.stat().st_size == 0:
        raise RenderError(f"cover extraction produced no image at {target}")
    return str(target)

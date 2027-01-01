"""Content QA gate for finished fruit videos.

The technical QA (:mod:`pipeline.quality_validator`, ``qa_report.json``) only
looks at measurable properties of the render: audio length, timeline bounds,
frame luminance/detail.  A video whose *story* is about the wrong fruit, whose
main character is the wrong colour, and whose captions are clipped by the frame
edge can therefore score a clean pass.

This module adds the content-level gates that would have caught those cases:

* ``text_fruit_match``  - title + narration name the archetype's fruit and no other.
* ``technical_specs``   - 1080x1920, audio stream present; fruit 12-30s,
                          Sideplot/Roblox 12-32s so a 28-32s channel cut passes.
* ``character_colour``  - dominant hue of the main character region matches the fruit.
* ``caption_fit``       - no near-white glyph-like band touching the 20px frame
                          edges. Sampled-pixel heuristic only: scene brightness
                          is judged per edge so a bright upper half cannot hide
                          a clip at the dark bottom. A finding is caption-like
                          pixels to verify, not proof of clipping.
* ``motion``            - the sampled frames are not frozen.

Usage::

    from pipeline.content_qa import check_final_video
    report = check_final_video(run_dir, "Banana HR")

    .venv-impl/Scripts/python.exe -m pipeline.content_qa <run_dir> <archetype>
"""

from __future__ import annotations

import glob
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path

from pipeline.qa.gates import GateContext, GateResult, Status

__all__ = [
    "ALL_FRUITS",
    "FRUIT_HUE_WINDOWS",
    "archetype_fruit",
    "check_final_video",
    "check_lane_neutral",
    "main",
]


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

#: Every fruit that appears in the fruit_animated content lane.  A run must
#: mention exactly one of these (its own) and none of the others.
ALL_FRUITS: tuple[str, ...] = ("banana", "orange", "apple", "grapes", "lemon", "pineapple")

#: Regex per fruit.  ``\b`` boundaries matter: "pineapple" must not read as "apple".
FRUIT_PATTERNS: dict[str, str] = {
    "banana": r"\bbananas?\b",
    "orange": r"\boranges?\b",
    "apple": r"\bapples?\b",
    "grapes": r"\bgrapes?\b",
    "lemon": r"\blemons?\b",
    "pineapple": r"\bpineapples?\b",
}

#: Acceptable hue windows (degrees) for the main character, per fruit.  Deliberately
#: wide - the gate asks "roughly the right colour", not "pixel-perfect brand colour".
#: Windows may wrap through 0 degrees (apple).
FRUIT_HUE_WINDOWS: dict[str, tuple[tuple[float, float], ...]] = {
    "banana": ((35.0, 78.0),),
    "lemon": ((40.0, 82.0),),
    "pineapple": ((30.0, 70.0),),
    "orange": ((15.0, 48.0),),
    "apple": ((332.0, 360.0), (0.0, 22.0)),
    "grapes": ((245.0, 318.0),),
}

TARGET_SIZE = (1080, 1920)
MIN_DURATION = 12.0
MAX_DURATION = 30.0
#: Sideplot noir stays under ~25s; Roblox shorts target 28-32s. Content QA for
#: those lanes must accept the whole channel window, including a 31s master.
SIDEPLOT_MIN_DURATION = 12.0
SIDEPLOT_MAX_DURATION = 32.0
SAMPLE_COUNT = 6
#: Hard ceiling for ffprobe / frame-grab / freezedetect. A hung binary must
#: fail the gate instead of stalling the publish lane.
CONTENT_QA_TIMEOUT_SECONDS = 180.0

#: A 20px band on a 1080x1920 frame, expressed as a fraction so small synthetic
#: test videos get a proportionally small band instead of a quarter of the frame.
EDGE_BAND_FRACTION = 20.0 / 1920.0
#: "Bright" on the 0-1 HSV value scale.
CAPTION_BRIGHT_VALUE = 0.78
#: Captions are near-white; this keeps a bright *coloured* background from
#: being mistaken for clipped text.
CAPTION_MAX_SATURATION = 0.35
#: Fraction of an edge band that must be caption-like before it counts as clipped.
CAPTION_PIXEL_FRACTION = 0.01
#: A clipped glyph makes a short horizontal stroke, not a full-width bright
#: bar. The old "15% of the whole width per row" rule missed short words such
#: as "GO!". Require a single contiguous near-white run of this fraction of the
#: frame width instead; that still rejects a tiny corner accent or scattered
#: bright pixels while seeing a narrow glyph stroke.
CAPTION_MIN_TEXT_RUN_FRACTION = 0.06
#: A uniform near-white scene lights every edge row. If this much of the
#: frame *behind one edge* is near-white and low-saturation, the brightness is
#: the scene itself, not clipped text: the sampled pixels cannot prove clipping
#: in that case. Applied per edge, never across the whole frame, so a bright
#: upper half cannot silence a real clip on a dark lower edge.
CAPTION_SCENE_BRIGHT_FRACTION = 0.50
#: A caption line has vertical extent. Require this many text-like rows so a
#: stray highlight or a single antialiased edge row is not called a caption.
CAPTION_MIN_DENSE_ROWS = 2
#: Sampled pixels alone cannot prove a caption is clipped: a bright scene can
#: look like a clipped glyph and a glyph on a bright scene can be missed. Say so
#: in every finding so the report is not read as proof.
CAPTION_HEURISTIC_NOTE = (
    "sampled-pixel heuristic only: bright scenes can mimic clipped glyphs and "
    "glyphs on bright scenes can be missed; verify manually"
)
#: Fraction of an edge band that must be occupied by the main character before it
#: counts as the character running off the frame edge.  Deliberately higher than
#: the caption fraction: small scene/accent slivers that happen to share the
#: character hue must not be mistaken for the character leaving the frame.
CHARACTER_EDGE_FRACTION = 0.02

#: Centre crop used to isolate the main character, as (y0, y1, x0, x1) fractions.
CHARACTER_CROP = (0.28, 0.72, 0.20, 0.80)
#: Saturation/value floors for "this pixel is part of a saturated object".
CHARACTER_MIN_SATURATION = 0.40
CHARACTER_MIN_VALUE = 0.30
#: Minimum pixels for a crop to be considered to hold a character.
CHARACTER_MIN_PIXELS = 150
#: Background hues are sampled from the frame border and excluded from the crop.
BACKGROUND_BAND_FRACTION = 0.06
BACKGROUND_HUE_TOLERANCE = 18.0
#: Share of sampled frames that must show the fruit colour.
MIN_COLOUR_MATCH_RATIO = 0.5

#: Mean absolute pixel difference (0-255 scale) between two sampled frames.
MIN_MOTION_DIFF = 1.0

HUE_BINS = 36
HUE_BIN_WIDTH = 360.0 / HUE_BINS


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------


def archetype_fruit(archetype_name: str) -> str | None:
    """Derive the fruit word from an archetype name, e.g. ``'Banana HR' -> 'banana'``.

    Returns ``None`` when the name carries no known fruit.
    """
    if not archetype_name:
        return None
    text = str(archetype_name).casefold()
    # Longest pattern first so "pineapple" is never shadowed by the apple rule.
    for fruit in sorted(ALL_FRUITS, key=len, reverse=True):
        if re.search(FRUIT_PATTERNS[fruit], text):
            return fruit
    return None


def _mentioned_fruits(text: str) -> list[str]:
    haystack = (text or "").casefold()
    return [fruit for fruit in ALL_FRUITS if re.search(FRUIT_PATTERNS[fruit], haystack)]


def _stringify(value: object) -> str:
    """Flatten a JSON value into prose (used for narration payloads)."""
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, Mapping):
        return " ".join(_stringify(item) for item in value.values())
    if isinstance(value, Sequence):
        return " ".join(_stringify(item) for item in value)
    return str(value)


def _find_video(run_dir: Path) -> Path | None:
    """Return the rendered mp4 in a run directory (the biggest one wins)."""
    if not run_dir.exists():
        return None
    candidates = [
        path
        for path in run_dir.glob("*.mp4")
        if path.is_file() and not path.name.startswith(".") and "temp" not in path.name.casefold()
    ]
    if not candidates:
        return None
    return max(candidates, key=lambda path: (path.stat().st_size, path.name))


def _read_json(path: Path) -> dict | None:
    try:
        with path.open(encoding="utf-8", errors="replace") as handle:
            payload = json.load(handle)
    except (OSError, ValueError, json.JSONDecodeError):
        return None
    return payload if isinstance(payload, dict) else None


def _metadata_title(text: str) -> str | None:
    """Pull the title out of ``metadata.txt`` (``TITLE:`` line, or the line after it)."""
    lines = text.splitlines()
    for index, line in enumerate(lines):
        if not re.search(r"TITLE\s*:", line, re.IGNORECASE):
            continue
        remainder = line.split(":", 1)[1] if ":" in line else ""
        if remainder.strip():
            return remainder.strip()
        for follow in lines[index + 1 :]:
            if follow.strip():
                return follow.strip()
    return None


def _scripts_root_for(run_dir: Path) -> Path | None:
    """Locate the sibling ``Scripts`` folder for a ``Final Videos/<run_id>`` dir."""
    final_root = run_dir.parent
    if final_root.name.casefold() == "final videos":
        return final_root.parent / "Scripts"
    if run_dir.parent.exists() and (run_dir.parent.parent / "Scripts").exists():
        return run_dir.parent.parent / "Scripts"
    return None


# ---------------------------------------------------------------------------
# Text (title + narration)
# ---------------------------------------------------------------------------


def _collect_text(run_dir: Path) -> dict:
    """Gather the title and the narration text for a run."""
    title: str | None = None
    metadata_path = run_dir / "metadata.txt"
    if metadata_path.exists():
        title = _metadata_title(metadata_path.read_text(encoding="utf-8", errors="replace"))

    narration_parts: list[str] = []
    sources: list[str] = []
    script_path = None
    scripts_root = _scripts_root_for(run_dir)
    if scripts_root is not None:
        candidate = scripts_root / run_dir.name / "selected_script.json"
        if candidate.exists():
            script_path = candidate

    if script_path is not None:
        payload = _read_json(script_path) or {}
        selected = payload.get("selected") if isinstance(payload.get("selected"), Mapping) else {}
        blueprint = selected.get("blueprint") if isinstance(selected.get("blueprint"), Mapping) else {}

        # ``narration`` is the documented key; older runs only carry voice_script.
        for key in ("narration", "voice_script"):
            value = _stringify(selected.get(key)).strip()
            if value:
                narration_parts.append(value)
                sources.append(key)
                break
        stages = blueprint.get("stages")
        if isinstance(stages, Mapping):
            stage_text = _stringify(list(stages.values())).strip()
            if stage_text:
                narration_parts.append(stage_text)
                sources.append("blueprint.stages")
        if not narration_parts:
            subtitle = _stringify(selected.get("subtitle_script")).strip()
            if subtitle:
                narration_parts.append(subtitle)
                sources.append("subtitle_script")

    return {
        "title": title,
        "narration": " ".join(narration_parts).strip(),
        "narration_sources": sources,
        "script_path": script_path,
    }


def _text_check(run_dir: Path, archetype_name: str, fruit: str | None) -> dict:
    name = "text_fruit_match"
    if fruit is None:
        return {
            "name": name,
            "passed": False,
            "detail": f"cannot derive a fruit from archetype '{archetype_name}'",
        }

    text = _collect_text(run_dir)
    title = text["title"] or ""
    narration = text["narration"]

    if not title and not narration:
        return {
            "name": name,
            "passed": False,
            "detail": "no title in metadata.txt and no narration in selected_script.json",
        }

    missing = []
    if not _mentioned_fruits(title):
        missing.append("title")
    if not narration or fruit not in _mentioned_fruits(narration):
        missing.append("narration")

    own_hits = fruit in _mentioned_fruits(f"{title} {narration}")
    foreign = sorted(
        {other for other in _mentioned_fruits(f"{title} {narration}") if other != fruit}
    )

    problems: list[str] = []
    if not own_hits or missing:
        problems.append(f"never mentions '{fruit}' in {'/'.join(missing) or 'title/narration'}")
    if foreign:
        problems.append("mentions other fruit: " + ", ".join(foreign))

    if problems:
        return {"name": name, "passed": False, "detail": "; ".join(problems)}

    sources = ", ".join(text["narration_sources"]) or "narration"
    return {
        "name": name,
        "passed": True,
        "detail": f"'{fruit}' in title and narration ({sources}); no other fruit named",
    }


# ---------------------------------------------------------------------------
# ffmpeg / ffprobe plumbing
# ---------------------------------------------------------------------------


def _candidate_bin_dirs() -> list[Path]:
    dirs: list[Path] = []
    local_appdata = os.environ.get("LOCALAPPDATA", "")
    if os.name == "nt" and local_appdata:
        packages = Path(local_appdata) / "Microsoft" / "WinGet" / "Packages"
        # Newest ffmpeg build first.
        dirs.extend(sorted(packages.glob("Gyan.FFmpeg*/**/bin"), reverse=True))
    dirs.extend([Path(r"C:\ffmpeg\bin"), Path(r"C:\ProgramData\chocolatey\bin")])
    return dirs


def _find_tool(name: str) -> str | None:
    """Find ffmpeg/ffprobe on PATH, via env override, or in the usual install spots."""
    suffix = ".exe" if os.name == "nt" else ""
    override = os.environ.get(f"{name.upper()}_BIN") or os.environ.get("CONTENT_QA_FFMPEG_DIR")
    if override:
        candidate = Path(override)
        if candidate.is_dir():
            candidate = candidate / f"{name}{suffix}"
        if candidate.exists():
            return str(candidate)

    found = shutil.which(name)
    if found:
        return found

    for directory in _candidate_bin_dirs():
        candidate = directory / f"{name}{suffix}"
        if candidate.exists():
            return str(candidate)
    return None


def _run_media(command: list[str], *, timeout: float = CONTENT_QA_TIMEOUT_SECONDS, text: bool = False):
    """Run ffmpeg/ffprobe with a hard timeout so a hung binary cannot stall QA."""
    try:
        return subprocess.run(
            command,
            capture_output=True,
            check=False,
            timeout=timeout,
            text=text,
        )
    except subprocess.TimeoutExpired as error:
        raise RuntimeError(f"{Path(command[0]).name} timed out after {timeout:g}s") from error


def _probe_video(video_path: Path) -> dict:
    """ffprobe a finished video: size, duration and audio presence."""
    ffprobe = _find_tool("ffprobe")
    if ffprobe is None:
        return {"error": "ffprobe not found on PATH"}

    command = [
        ffprobe,
        "-v",
        "error",
        "-show_streams",
        "-show_format",
        "-of",
        "json",
        str(video_path),
    ]
    try:
        result = _run_media(command)
    except RuntimeError as error:
        return {"error": str(error)}
    if result.returncode != 0:
        message = result.stderr.decode("utf-8", errors="replace").strip()
        return {"error": f"ffprobe failed: {message or 'unreadable file'}"}

    try:
        payload = json.loads(result.stdout.decode("utf-8", errors="replace") or "{}")
    except json.JSONDecodeError as error:
        return {"error": f"ffprobe returned unreadable JSON: {error}"}

    streams = payload.get("streams") or []
    video = next((item for item in streams if item.get("codec_type") == "video"), None)
    audio = next((item for item in streams if item.get("codec_type") == "audio"), None)
    if video is None:
        return {"error": "no video stream found", "has_audio": audio is not None}

    duration = None
    for source in (payload.get("format", {}).get("duration"), video.get("duration")):
        try:
            duration = float(source)
            break
        except (TypeError, ValueError):
            continue

    return {
        "width": int(video.get("width") or 0),
        "height": int(video.get("height") or 0),
        "duration": duration,
        "has_audio": audio is not None,
        "video_codec": video.get("codec_name"),
        "audio_codec": (audio or {}).get("codec_name"),
    }


def _grab_frame(ffmpeg: str, video_path: Path, width: int, height: int, timestamp: float):
    """Decode one frame as raw RGB (fast: no PNG round-trip)."""
    import numpy as np

    command = [
        ffmpeg,
        "-v",
        "error",
        "-nostdin",
        "-ss",
        f"{timestamp:.3f}",
        "-i",
        str(video_path),
        "-frames:v",
        "1",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "rgb24",
        "-",
    ]
    result = _run_media(command)
    expected = width * height * 3
    stdout = result.stdout if isinstance(result.stdout, (bytes, bytearray)) else str(result.stdout).encode("utf-8", "replace")
    if len(stdout) < expected:
        return None
    return np.frombuffer(stdout[:expected], dtype=np.uint8).reshape(height, width, 3)


def _sample_frames(
    video_path: Path,
    width: int,
    height: int,
    duration: float,
    count: int = SAMPLE_COUNT,
) -> list[tuple[float, np.ndarray]]:
    """Grab ``count`` evenly spaced frames from the finished video."""
    ffmpeg = _find_tool("ffmpeg")
    if ffmpeg is None:
        return []
    frames: list[tuple[float, np.ndarray]] = []
    for index in range(count):
        timestamp = duration * (index + 0.5) / count
        frame = _grab_frame(ffmpeg, video_path, width, height, timestamp)
        if frame is not None:
            frames.append((timestamp, frame))
    return frames


# ---------------------------------------------------------------------------
# HSV measurements
# ---------------------------------------------------------------------------


def _to_hsv(frame: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Vectorised RGB->HSV.  Returns (hue degrees 0-360, saturation, value)."""
    import numpy as np

    scaled = frame.astype(np.float32) / 255.0
    red, green, blue = scaled[..., 0], scaled[..., 1], scaled[..., 2]
    maximum = scaled.max(axis=2)
    minimum = scaled.min(axis=2)
    delta = maximum - minimum
    safe_delta = np.where(delta == 0.0, 1.0, delta)

    hue = np.zeros_like(maximum)
    with np.errstate(invalid="ignore", divide="ignore"):
        red_mask = (delta > 1e-6) & (maximum == red)
        hue[red_mask] = np.mod(60.0 * ((green - blue) / safe_delta), 360.0)[red_mask]
        green_mask = (delta > 1e-6) & (maximum == green)
        hue[green_mask] = (60.0 * ((blue - red) / safe_delta) + 120.0)[green_mask]
        blue_mask = (delta > 1e-6) & (maximum == blue)
        hue[blue_mask] = (60.0 * ((red - green) / safe_delta) + 240.0)[blue_mask]

    saturation = np.where(maximum > 0.0, delta / np.maximum(maximum, 1e-6), 0.0)
    return hue, saturation, maximum


def _dominant_hue(hue: np.ndarray, mask: np.ndarray) -> tuple[float | None, float]:
    """Most common hue inside ``mask`` plus its share."""
    import numpy as np

    if int(mask.sum()) < CHARACTER_MIN_PIXELS:
        return None, 0.0
    histogram, edges = np.histogram(hue[mask], bins=HUE_BINS, range=(0.0, 360.0))
    index = int(np.argmax(histogram))
    share = float(histogram[index]) / float(max(int(mask.sum()), 1))
    return float(edges[index] + HUE_BIN_WIDTH / 2.0) % 360.0, share


def _background_hues(hue: np.ndarray, saturation: np.ndarray, value: np.ndarray) -> list[float]:
    """Modal hues of the frame border, used to reject the scene background."""
    import numpy as np

    height, width = hue.shape
    band = max(2, int(BACKGROUND_BAND_FRACTION * width))
    ring = np.zeros((height, width), dtype=bool)
    ring[:band, :] = True
    ring[-band:, :] = True
    ring[:, :band] = True
    ring[:, -band:] = True

    selected = (saturation > 0.35) & (value > 0.20) & ring
    if int(selected.sum()) < 500:
        return []
    histogram, edges = np.histogram(hue[selected], bins=HUE_BINS, range=(0.0, 360.0))
    hues: list[float] = []
    for index in np.argsort(histogram)[::-1][:2]:
        if histogram[index] > 0.15 * int(selected.sum()):
            hues.append(float(edges[index] + HUE_BIN_WIDTH / 2.0) % 360.0)
    return hues


def _hue_matches_fruit(hue: float, fruit: str) -> bool:
    for low, high in FRUIT_HUE_WINDOWS[fruit]:
        if low <= hue <= high:
            return True
    return False


def _character_hue(frame: np.ndarray) -> float | None:
    """Dominant hue of the main character region, background hues excluded.

    The frame background is sampled from the border and removed from the
    centre-crop character mask, so a light/bright background never masquerades
    as the character and never hides a genuinely distinct one.

    When background exclusion removes every candidate pixel - a bright blue or
    orange background with no distinct character, or a character that blends
    into its background - the frame is treated as unreadable (None) instead of
    falling back to the raw mask.  The old fallback read the background colour
    as the character, which both falsely rejected real characters on bright
    backgrounds and let a bright blue/orange backdrop pass for the wrong fruit.
    """
    import numpy as np

    hue, saturation, value = _to_hsv(frame)
    height, width = hue.shape
    y0, y1 = int(CHARACTER_CROP[0] * height), int(CHARACTER_CROP[1] * height)
    x0, x1 = int(CHARACTER_CROP[2] * width), int(CHARACTER_CROP[3] * width)
    crop_hue = hue[y0:y1, x0:x1]
    crop_saturation = saturation[y0:y1, x0:x1]
    crop_value = value[y0:y1, x0:x1]

    mask = (crop_saturation > CHARACTER_MIN_SATURATION) & (crop_value > CHARACTER_MIN_VALUE)
    if int(mask.sum()) < CHARACTER_MIN_PIXELS:
        return None

    background_hues = _background_hues(hue, saturation, value)
    foreground = mask.copy()
    for background in background_hues:
        distance = np.minimum(
            np.abs(crop_hue - background), 360.0 - np.abs(crop_hue - background)
        )
        foreground &= distance >= BACKGROUND_HUE_TOLERANCE
    if int(foreground.sum()) < CHARACTER_MIN_PIXELS:
        # No distinct character remains once the background is removed.  Do not
        # fall back to the raw mask: that would read the background colour
        # (e.g. a bright blue/orange backdrop) as the character.
        return None

    dominant, _ = _dominant_hue(crop_hue, foreground)
    return dominant


# ---------------------------------------------------------------------------
# Individual checks
# ---------------------------------------------------------------------------


def duration_limits(*, lane: str | None = None, lane_neutral: bool = False) -> tuple[float, float]:
    """Fruit stays 12-30s; Sideplot/Roblox content QA accepts the 28-32s channel cut."""
    name = (lane or "").strip().lower()
    if lane_neutral or name in {"sideplot", "roblox"}:
        return SIDEPLOT_MIN_DURATION, SIDEPLOT_MAX_DURATION
    return MIN_DURATION, MAX_DURATION


def _technical_check(
    video_path: Path | None,
    probe: dict | None,
    *,
    lane: str | None = None,
    lane_neutral: bool = False,
) -> dict:
    name = "technical_specs"
    if video_path is None:
        return {"name": name, "passed": False, "detail": "no rendered .mp4 found in the run directory"}
    if not probe or probe.get("error"):
        detail = (probe or {}).get("error") or "video could not be probed"
        return {"name": name, "passed": False, "detail": f"{video_path.name}: {detail}"}

    reasons: list[str] = []
    if (probe["width"], probe["height"]) != TARGET_SIZE:
        reasons.append(f"resolution {probe['width']}x{probe['height']} (want 1080x1920)")

    min_duration, max_duration = duration_limits(lane=lane, lane_neutral=lane_neutral)
    duration = probe.get("duration")
    if duration is None:
        reasons.append("duration unknown")
    elif not (min_duration <= duration <= max_duration):
        reasons.append(
            f"duration {duration:.2f}s outside {min_duration:.0f}-{max_duration:.0f}s"
        )

    if not probe.get("has_audio"):
        reasons.append("no audio stream")

    if reasons:
        return {"name": name, "passed": False, "detail": "; ".join(reasons)}

    return {
        "name": name,
        "passed": True,
        "detail": (
            f"{probe['width']}x{probe['height']}, {duration:.2f}s, "
            f"audio={probe.get('audio_codec') or 'yes'}"
        ),
    }


def _character_colour_check(frames: list[tuple[float, np.ndarray]], fruit: str | None, error: str | None) -> dict:
    name = "character_colour"
    if fruit is None:
        return {"name": name, "passed": False, "detail": "no fruit to compare against"}
    if not frames:
        return {"name": name, "passed": False, "detail": error or "no frames sampled"}

    measurements: list[tuple[float, float, bool]] = []
    for timestamp, frame in frames:
        hue = _character_hue(frame)
        if hue is None:
            continue
        measurements.append((timestamp, hue, _hue_matches_fruit(hue, fruit)))

    if not measurements:
        return {
            "name": name,
            "passed": False,
            "detail": "could not isolate the main character region in any sampled frame",
        }

    hits = [item for item in measurements if item[2]]
    ratio = len(hits) / len(measurements)
    window = ", ".join(f"{low:.0f}-{high:.0f}" for low, high in FRUIT_HUE_WINDOWS[fruit])
    observed = ", ".join(f"{timestamp:.1f}s:{hue:.0f}" for timestamp, hue, _ in measurements)

    if ratio < MIN_COLOUR_MATCH_RATIO:
        return {
            "name": name,
            "passed": False,
            "detail": (
                f"dominant character hue {observed} (deg) does not match {fruit} "
                f"(expect hue {window}); {len(hits)}/{len(measurements)} frames matched"
            ),
        }
    return {
        "name": name,
        "passed": True,
        "detail": (
            f"{ratio:.0%} of frames show {fruit} hue {window}; observed {observed}"
        ),
    }


def _edge_band_rows(height: int) -> int:
    return max(2, int(round(EDGE_BAND_FRACTION * height)))


def _longest_true_run(row: np.ndarray) -> int:
    """Longest stretch of consecutive True cells in one boolean row."""
    longest = current = 0
    for value in row:
        current = current + 1 if value else 0
        if current > longest:
            longest = current
    return longest


def _edge_scene_is_bright(caption: np.ndarray, side: str, height: int) -> bool:
    """Is the half of the frame behind ``side`` broadly near-white?

    The guard is deliberately PER EDGE. A thin clipped caption leaves the rest
    of its half dark, while a genuinely bright scene (a white backdrop, a
    sunlit sky) lights that whole half. Judging the frame as one number let a
    bright upper half silence a real clipped glyph on a dark lower edge - the
    exact failure this replaces.

    This is only a false-positive guard: sampled pixels cannot prove either
    case, so a PASS here is not proof that no caption touches the edge.
    """
    half = caption[: height // 2, :] if side == "top" else caption[height // 2:, :]
    return bool(half.size) and float(half.mean()) >= CAPTION_SCENE_BRIGHT_FRACTION


def _caption_fit_check(frames: list[tuple[float, np.ndarray]], error: str | None) -> dict:
    import numpy as np

    name = "caption_fit"
    if not frames:
        return {"name": name, "passed": False, "detail": error or "no frames sampled"}

    height, width = frames[0][1].shape[:2]
    rows = _edge_band_rows(height)
    cols = max(2, int(round(EDGE_BAND_FRACTION * width)))
    offenders: list[str] = []
    worst_top = worst_bottom = worst_left = worst_right = 0.0

    for timestamp, frame in frames:
        hue, saturation, value = _to_hsv(frame)
        caption = (value >= CAPTION_BRIGHT_VALUE) & (saturation <= CAPTION_MAX_SATURATION)

        # Bright, near-white caption pixels must not touch the top or bottom
        # frame edge. A short word such as "GO!" makes a narrow glyph stroke,
        # so look for a contiguous run of that colour rather than a row that is
        # 15% bright across the whole width. Require several text-like rows and
        # a minimum band coverage: a corner accent or scattered highlight is
        # not clipped text on that evidence alone. The scene-brightness guard is
        # applied per edge so a bright upper half cannot hide a clip at the
        # dark bottom (and vice versa).
        min_run = max(3, int(CAPTION_MIN_TEXT_RUN_FRACTION * width))
        for side, band in (("top", caption[:rows, :]), ("bottom", caption[-rows:, :])):
            fraction = float(band.mean()) if band.size else 0.0
            text_rows = sum(1 for row in band if _longest_true_run(row) >= min_run)
            if side == "top":
                worst_top = max(worst_top, fraction)
            else:
                worst_bottom = max(worst_bottom, fraction)
            if (
                not _edge_scene_is_bright(caption, side, height)
                and fraction >= CAPTION_PIXEL_FRACTION
                and text_rows >= CAPTION_MIN_DENSE_ROWS
            ):
                offenders.append(
                    f"{timestamp:.1f}s caption-like near-white band at the {side} "
                    f"edge {fraction:.1%} ({CAPTION_HEURISTIC_NOTE})"
                )

        # The main character must not run off the frame edge either: pixels that
        # share the dominant character hue and reach an edge band mean the
        # character is cut off by the frame.
        character = _character_hue(frame)
        if character is not None:
            edge_bands = (
                ("top", hue[:rows, :], saturation[:rows, :], value[:rows, :]),
                ("bottom", hue[-rows:, :], saturation[-rows:, :], value[-rows:, :]),
                ("left", hue[:, :cols], saturation[:, :cols], value[:, :cols]),
                ("right", hue[:, -cols:], saturation[:, -cols:], value[:, -cols:]),
            )
            for side, band_hue, band_sat, band_val in edge_bands:
                distance = np.minimum(
                    np.abs(band_hue - character), 360.0 - np.abs(band_hue - character)
                )
                on_edge = (
                    (distance < BACKGROUND_HUE_TOLERANCE)
                    & (band_sat > CHARACTER_MIN_SATURATION)
                    & (band_val > CHARACTER_MIN_VALUE)
                )
                fraction = float(on_edge.mean()) if on_edge.size else 0.0
                if side == "left":
                    worst_left = max(worst_left, fraction)
                elif side == "right":
                    worst_right = max(worst_right, fraction)
                if fraction >= CHARACTER_EDGE_FRACTION:
                    offenders.append(f"{timestamp:.1f}s character {side} {fraction:.1%}")

    if offenders:
        return {
            "name": name,
            "passed": False,
            "detail": "content touches the frame edge: " + "; ".join(offenders),
        }
    return {
        "name": name,
        "passed": True,
        "detail": (
            f"no clipped caption or edge-runoff character in the edge bands "
            f"(worst top {worst_top:.2%}, bottom {worst_bottom:.2%}, "
            f"left {worst_left:.2%}, right {worst_right:.2%}); "
            f"{CAPTION_HEURISTIC_NOTE}"
        ),
    }


def _motion_check(frames: list[tuple[float, np.ndarray]], error: str | None) -> dict:
    import numpy as np

    name = "motion"
    if len(frames) < 2:
        return {"name": name, "passed": False, "detail": error or "fewer than two frames sampled"}

    differences: list[float] = []
    for (_, first), (_, second) in zip(frames, frames[1:]):
        differences.append(float(np.abs(first.astype(np.int16) - second.astype(np.int16)).mean()))

    peak = max(differences)
    rendered = ", ".join(f"{value:.2f}" for value in differences)
    if peak < MIN_MOTION_DIFF:
        return {
            "name": name,
            "passed": False,
            "detail": f"frozen scene: peak frame difference {peak:.2f} < {MIN_MOTION_DIFF:.2f} ({rendered})",
        }
    return {
        "name": name,
        "passed": True,
        "detail": f"peak frame difference {peak:.2f} >= {MIN_MOTION_DIFF:.2f} ({rendered})",
    }


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------


def check_final_video(
    run_dir: str | Path,
    archetype_name: str | None,
    *,
    video_path: Path | None = None,
    raise_errors: bool = False,
    lane: str | None = None,
) -> dict:
    """Run the content QA gates over one finished fruit video.

    Returns ``{"passed": bool, "checks": [{"name", "passed", "detail"}, ...]}``.
    Every check runs even when an earlier one failed, so a report explains the
    whole story rather than stopping at the first problem.

    ``archetype_name=None`` selects the lane-neutral checks (technical specs,
    caption fit, motion): no fruit text match and no character colour, so
    Sideplot can use this gate too.
    """
    run_path = Path(run_dir)
    neutral = archetype_name is None
    fruit = None if neutral else archetype_fruit(archetype_name)
    video_path = Path(video_path) if video_path is not None else _find_video(run_path)

    checks: list[dict] = [] if neutral else [_text_check(run_path, archetype_name, fruit)]

    probe = _probe_video(video_path) if video_path is not None else None
    checks.append(_technical_check(video_path, probe, lane=lane, lane_neutral=neutral))

    frames: list[tuple[float, np.ndarray]] = []
    sample_error: str | None = None
    if video_path is None:
        sample_error = "no rendered .mp4 found in the run directory"
    elif not probe or probe.get("error"):
        sample_error = (probe or {}).get("error") or "video could not be probed"
    elif not probe.get("width") or not probe.get("height") or not probe.get("duration"):
        sample_error = "video metadata incomplete (width/height/duration)"
    elif _find_tool("ffmpeg") is None:
        sample_error = "ffmpeg not found on PATH"
    else:
        try:
            frames = _sample_frames(
                video_path,
                probe["width"],
                probe["height"],
                probe["duration"],
            )
        except Exception as exc:  # pragma: no cover - defensive: never crash the gate
            if raise_errors:
                raise
            sample_error = f"frame sampling failed: {exc!r}"
        if not frames and sample_error is None:
            sample_error = "no frames could be decoded"

    # Run every content check, but never let an internal checker error crash the
    # gate: an internal error is recorded as a failing check so run_pipeline.py
    # sees a real failure (passed=False) instead of silently passing the video.
    internal_errors: list[str] = []
    for label, factory in (
        *([] if neutral else [("character_colour", lambda: _character_colour_check(frames, fruit, sample_error))]),
        ("caption_fit", lambda: _caption_fit_check(frames, sample_error)),
        ("motion", lambda: _motion_check(frames, sample_error)),
    ):
        try:
            result = factory()
        except Exception as exc:  # pragma: no cover - defensive: fail loud on internal errors
            if raise_errors:
                raise
            internal_errors.append(f"{label}: {exc!r}")
            result = None
        if result is not None:
            checks.append(result)
    if internal_errors:
        checks.append(
            {
                "name": "content_qa_internal_error",
                "passed": False,
                "detail": "internal checker error: " + "; ".join(internal_errors),
            }
        )

    return {
        "passed": all(check["passed"] for check in checks),
        "checks": checks,
        "fruit": fruit,
        "run_dir": str(run_path),
        "video": str(video_path) if video_path is not None else None,
    }


def check_lane_neutral(
    run_dir: str | Path,
    *,
    video_path: Path | None = None,
    raise_errors: bool = False,
    lane: str | None = "sideplot",
) -> dict:
    """Content QA that makes no fruit assumptions (Sideplot / Roblox)."""
    return check_final_video(run_dir, None, video_path=video_path, raise_errors=raise_errors, lane=lane)


def _freeze_intervals(video_path: Path) -> list[dict]:
    """Measure freezes throughout the decoded video using FFmpeg."""
    ffmpeg = _find_tool("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("ffmpeg not found")
    probe = _probe_video(video_path)
    if not probe or probe.get("error") or not probe.get("duration"):
        raise RuntimeError("cannot measure video duration")
    result = _run_media(
        [ffmpeg, "-nostdin", "-i", str(video_path), "-vf",
         "freezedetect=n=-60dB:d=2", "-an", "-f", "null", "-"],
        text=True,
    )
    if result.returncode != 0:
        raise RuntimeError("freezedetect failed")
    intervals = []
    start = None
    for line in result.stderr.splitlines():
        match = re.search(r"freeze_(start|end):\s*([0-9.]+)", line)
        if not match:
            continue
        value = float(match.group(2))
        if match.group(1) == "start":
            start = value
        elif start is not None:
            intervals.append({"start": start, "end": value, "duration": value - start})
            start = None
    if start is not None:
        end = float(probe["duration"])
        intervals.append({"start": start, "end": end, "duration": end - start})
    return intervals


def content_gate(ctx: GateContext) -> GateResult:
    """Run content checks on the exact artifact supplied by the caller."""
    exemptions = ctx.extra.get("intentional_still_intervals", [])
    if not isinstance(exemptions, list):
        raise ValueError("intentional_still_intervals must be a list")
    for exemption in exemptions:
        if not isinstance(exemption, dict):
            raise ValueError("intentional still exemption must be an object")
        start, end, reason = (exemption.get(key) for key in ("start", "end", "reason"))
        if (any(isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(x)
                for x in (start, end)) or not 0 <= start < end
                or not isinstance(reason, str) or not reason.strip()):
            raise ValueError("intentional still exemption requires 0 <= start < end and a non-empty reason")

    if ctx.video_path is None:
        raise ValueError("content gate requires video_path")
    path = Path(ctx.video_path)
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    # Only the fruit lane (or a caller naming an archetype) gets the fruit text/colour checks.
    archetype = ctx.extra.get("archetype_name")
    if archetype is None and ctx.lane == "fruit":
        archetype = ""
    report = check_final_video(ctx.run_dir, archetype, video_path=path, raise_errors=True, lane=ctx.lane)
    intervals = _freeze_intervals(path)
    def covered(interval):
        cursor = interval["start"]
        for exemption in sorted(exemptions, key=lambda item: item["start"]):
            if exemption["start"] > cursor:
                break
            cursor = max(cursor, exemption["end"])
            if cursor >= interval["end"]:
                return True
        return False

    unexpected = [interval for interval in intervals if not covered(interval)]
    passed = report["passed"] and not unexpected
    return GateResult("content", Status.PASS if passed else Status.FAIL,
                      "content checks passed" if passed else "content checks failed",
                      {"video_path": str(path), "sha256": digest.hexdigest(),
                       "checks": report["checks"], "freeze_intervals": intervals,
                       "intentional_still_intervals": exemptions}, True)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _console_safe(text: str) -> str:
    """Keep emoji-heavy metadata from crashing a cp1252 console."""
    encoding = getattr(sys.stdout, "encoding", None) or "utf-8"
    try:
        return str(text).encode(encoding, errors="replace").decode(encoding, errors="replace")
    except (LookupError, UnicodeError):
        return str(text).encode("ascii", errors="replace").decode("ascii")


def _print_report(report: dict, archetype_name: str) -> None:
    print(_console_safe(f"Content QA - {report['run_dir']}"))
    print(
        _console_safe(
            f"Archetype: {archetype_name}    Fruit: {report['fruit'] or 'unknown'}    "
            f"Video: {Path(report['video']).name if report['video'] else 'none'}"
        )
    )
    print()

    name_width = max(len(check["name"]) for check in report["checks"]) + 2
    print(f"{'CHECK':<{name_width}}{'RESULT':<8}DETAIL")
    print("-" * (name_width + 8 + 6))
    failures = 0
    for check in report["checks"]:
        verdict = "PASS" if check["passed"] else "FAIL"
        if not check["passed"]:
            failures += 1
        detail = " ".join(str(check["detail"]).split())
        if len(detail) > 150:
            detail = detail[:147] + "..."
        print(_console_safe(f"{check['name']:<{name_width}}{verdict:<8}{detail}"))
    print()
    verdict = "PASS" if report["passed"] else "FAIL"
    print(_console_safe(f"CONTENT QA: {verdict} ({failures}/{len(report['checks'])} checks failed)"))


def main(argv: Sequence[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) != 2:
        print("usage: python -m pipeline.content_qa <run_dir> <archetype>")
        return 2

    run_dir, archetype_name = args
    report = check_final_video(run_dir, archetype_name)
    _print_report(report, archetype_name)
    if not report["passed"]:
        print("CONTENT QA FAILED")
    return 0 if report["passed"] else 1


if __name__ == "__main__":  # pragma: no cover - exercised by the CLI
    raise SystemExit(main())

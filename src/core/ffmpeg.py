"""Locate ffmpeg/ffprobe once so raw ``subprocess`` callers keep working.

Resolution order: ``FFMPEG_BINARY`` (file or directory), ``PATH``, then the
WinGet install directory. ``bootstrap_path()`` prepends the resolved directory
to ``PATH`` and exports ``FFMPEG_BINARY`` instead of rewriting call sites.
"""
from __future__ import annotations

import glob
import os
import shutil
from pathlib import Path

_EXE = ".exe" if os.name == "nt" else ""
_WINGET_GLOB = os.path.join(
    os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local")),
    "Microsoft", "WinGet", "Packages", "Gyan.FFmpeg*", "*", "bin",
)


class FFmpegNotFound(RuntimeError):
    """ffmpeg/ffprobe cannot be located."""


def _find(name: str) -> str | None:
    override = os.environ.get("FFMPEG_BINARY", "").strip()
    if override:
        path = Path(override)
        if path.is_dir():
            path = path / (name + _EXE)
        elif name != "ffmpeg":  # override names ffmpeg; its sibling is ffprobe
            path = path.with_name(name + path.suffix)
        if path.is_file():
            return str(path)
    found = shutil.which(name)
    if found:
        return found
    for directory in sorted(glob.glob(_WINGET_GLOB), reverse=True):
        candidate = Path(directory) / (name + _EXE)
        if candidate.is_file():
            return str(candidate)
    return None


def resolve_ffmpeg() -> str | None:
    return _find("ffmpeg")


def resolve_ffprobe() -> str | None:
    return _find("ffprobe")


def bootstrap_path() -> str | None:
    """Make ffmpeg/ffprobe reachable for child processes; returns the ffmpeg path or None."""
    ffmpeg = resolve_ffmpeg()
    if not ffmpeg:
        return None
    directory = str(Path(ffmpeg).parent)
    parts = os.environ.get("PATH", "").split(os.pathsep)
    if directory not in parts:
        os.environ["PATH"] = directory + os.pathsep + os.environ.get("PATH", "")
    os.environ["FFMPEG_BINARY"] = ffmpeg
    return ffmpeg


def preflight() -> dict[str, str]:
    """Return both binary paths or raise a clear error naming what to fix."""
    ffmpeg, ffprobe = resolve_ffmpeg(), resolve_ffprobe()
    missing = [n for n, p in (("ffmpeg", ffmpeg), ("ffprobe", ffprobe)) if not p]
    if missing:
        raise FFmpegNotFound(
            f"{' and '.join(missing)} not found. Install FFmpeg (winget install Gyan.FFmpeg), "
            "put it on PATH, or set FFMPEG_BINARY to the ffmpeg executable or its bin directory."
        )
    return {"ffmpeg": ffmpeg, "ffprobe": ffprobe}

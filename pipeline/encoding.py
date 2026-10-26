"""Portable FFmpeg encoder capability detection and selection."""

from __future__ import annotations

import re
import subprocess
from functools import lru_cache


def parse_encoder_names(output: str) -> set[str]:
    """Extract encoder names from ``ffmpeg -encoders`` output."""
    names: set[str] = set()
    for line in (output or "").splitlines():
        match = re.match(r"^\s*[A-Z.]{6}\s+(\S+)", line)
        if match:
            names.add(match.group(1))
    return names


@lru_cache(maxsize=1)
def detect_encoder_names() -> frozenset[str]:
    """Return available FFmpeg encoders; missing FFmpeg means no capabilities."""
    try:
        result = subprocess.run(
            ["ffmpeg", "-hide_banner", "-encoders"],
            capture_output=True,
            text=True,
            check=False,
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return frozenset()
    return frozenset(parse_encoder_names(result.stdout))


@lru_cache(maxsize=8)
def probe_encoder_runtime(encoder: str) -> bool:
    """Verify that FFmpeg can actually initialize an encoder.

    ``ffmpeg -encoders`` only reports compiled-in encoders. NVENC can still
    be listed when the NVIDIA driver/CUDA runtime is absent, so a tiny null
    encode is required before selecting it for a full render.
    """
    if encoder != "h264_nvenc":
        return True
    try:
        result = subprocess.run(
            [
                "ffmpeg",
                "-hide_banner",
                "-loglevel",
                "error",
                "-f",
                "lavfi",
                "-i",
                "color=c=black:s=16x16:r=1",
                "-frames:v",
                "1",
                "-c:v",
                encoder,
                "-f",
                "null",
                "-",
            ],
            capture_output=True,
            text=True,
            check=False,
            timeout=15,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return result.returncode == 0


def choose_encoder(
    available: set[str] | frozenset[str],
    requested: str,
    hardware_enabled: bool,
    verify_hardware: bool = False,
) -> str:
    """Choose a safe encoder without making hardware acceleration mandatory."""
    if hardware_enabled and requested in {"libx264", "h264"}:
        if "h264_nvenc" in available:
            if not verify_hardware or probe_encoder_runtime("h264_nvenc"):
                return "h264_nvenc"
    if requested in available or not available:
        return requested
    if "libx264" in available:
        return "libx264"
    return requested

"""Portable roots for finished channel exports."""
import os
from pathlib import Path


def _is_windows() -> bool:
    return os.name == "nt"


def output_root() -> Path:
    configured = os.getenv("YT_OUTPUT_ROOT")
    if configured:
        return Path(configured).expanduser()
    return Path("C:/Yt_Videos") if _is_windows() else Path.home() / "Yt_Videos"


def channel_export_dir(channel: str) -> Path:
    return output_root() / channel

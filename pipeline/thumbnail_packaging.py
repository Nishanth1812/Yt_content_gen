"""Renderer-neutral thumbnail artifact packaging."""

from __future__ import annotations

from pathlib import Path
from typing import Mapping

from PIL import Image

from pipeline.thumbnail_system import build_thumbnail_brief, compose_thumbnail_candidates, save_thumbnail_package


def package_thumbnail_frames(
    frames: Mapping[str, Image.Image],
    output_dir: Path,
    stem: str,
    hook: str,
    category: str,
) -> dict[str, object]:
    """Create and serialize a distinct thumbnail package from sampled frames."""
    brief = build_thumbnail_brief(hook, category)
    package = compose_thumbnail_candidates(brief, frames)
    paths = save_thumbnail_package(package, output_dir, stem)
    return {
        "thumbnail": str(paths.primary),
        "candidates": [str(path) for path in paths.candidates],
        "thumbnail_report": str(paths.report),
        "thumbnail_report_version": 1,
        "selected_mode": package.primary.mode,
    }

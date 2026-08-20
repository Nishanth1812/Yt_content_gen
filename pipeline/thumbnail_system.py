"""Create distinct, factual vertical thumbnail packages from video frames."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

import numpy as np
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont

from pipeline.visual_quality import measure_frame_quality


THUMBNAIL_MODES = ("evidence_closeup", "story_tension", "clean_cinematic")
DEFAULT_THUMBNAIL_SIZE = (2160, 3840)


@dataclass(frozen=True)
class ThumbnailBrief:
    copy: str
    category: str
    focal_role: str


@dataclass(frozen=True)
class ThumbnailCandidate:
    mode: str
    image: Image.Image
    score: float
    source_role: str


@dataclass(frozen=True)
class ThumbnailPackage:
    brief: ThumbnailBrief
    candidates: tuple[ThumbnailCandidate, ...]
    primary: ThumbnailCandidate


@dataclass(frozen=True)
class ThumbnailPaths:
    primary: Path
    candidates: tuple[Path, ...]
    report: Path


def build_thumbnail_brief(hook: str, category: str, focal_role: str = "reveal") -> ThumbnailBrief:
    words = re.findall(r"[A-Za-z0-9']+", str(hook or ""))[:4]
    return ThumbnailBrief(
        copy=" ".join(words).upper(),
        category=str(category or "general").strip().lower() or "general",
        focal_role=str(focal_role or "reveal").strip().lower() or "reveal",
    )


def _cover(image: Image.Image, size: tuple[int, int], zoom: float = 1.0) -> Image.Image:
    source = image.convert("RGB")
    width, height = size
    scale = max(width / source.width, height / source.height) * zoom
    resized = source.resize((round(source.width * scale), round(source.height * scale)), Image.Resampling.LANCZOS)
    left = max(0, (resized.width - width) // 2)
    top = max(0, (resized.height - height) // 2)
    return resized.crop((left, top, left + width, top + height))


def _font(size: int) -> ImageFont.ImageFont:
    for name in ("arialbd.ttf", "DejaVuSans-Bold.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


def _copy_overlay(image: Image.Image, copy: str, top: bool) -> Image.Image:
    if not copy:
        return image
    result = image.convert("RGBA")
    draw = ImageDraw.Draw(result)
    width, height = result.size
    font = _font(max(16, width // 13))
    box = draw.textbbox((0, 0), copy, font=font, stroke_width=1)
    text_width = box[2] - box[0]
    text_height = box[3] - box[1]
    padding = max(8, width // 30)
    x = max(padding, (width - text_width) // 2)
    y = padding if top else height - text_height - (padding * 2)
    draw.rounded_rectangle(
        (x - padding, y - padding, x + text_width + padding, y + text_height + padding),
        radius=padding,
        fill=(0, 0, 0, 175),
    )
    draw.text((x, y), copy, font=font, fill=(255, 255, 255), stroke_width=max(1, width // 180), stroke_fill=(0, 0, 0))
    return result.convert("RGB")


def _compose_mode(mode: str, source: Image.Image, brief: ThumbnailBrief, size: tuple[int, int]) -> Image.Image:
    if mode == "evidence_closeup":
        image = ImageEnhance.Contrast(_cover(source, size, zoom=1.22)).enhance(1.18)
        return _copy_overlay(image, brief.copy, top=False)
    if mode == "story_tension":
        left = _cover(source, size, zoom=1.06)
        right = _cover(source, size, zoom=1.35).filter(ImageFilter.GaussianBlur(radius=max(1, size[0] // 80)))
        canvas = left.copy()
        split = int(size[0] * 0.62)
        canvas.paste(right.crop((int(size[0] * 0.40), 0, size[0], size[1])).resize((size[0] - split, size[1])), (split, 0))
        ImageDraw.Draw(canvas).rectangle((split - max(1, size[0] // 180), 0, split, size[1]), fill=(255, 180, 40))
        return _copy_overlay(canvas, brief.copy, top=True)
    image = ImageEnhance.Color(_cover(source, size, zoom=1.0)).enhance(1.12)
    shade = Image.new("RGBA", size, (0, 0, 0, 0))
    ImageDraw.Draw(shade).rectangle((0, int(size[1] * 0.74), size[0], size[1]), fill=(0, 0, 0, 65))
    return Image.alpha_composite(image.convert("RGBA"), shade).convert("RGB")


def _score(image: Image.Image) -> float:
    quality = measure_frame_quality(np.asarray(image.convert("RGB")))
    return quality.contrast + quality.detail - (1000.0 if quality.near_black else 0.0)


def compose_thumbnail_candidates(
    brief: ThumbnailBrief,
    source_frames: Mapping[str, Image.Image],
    target_size: tuple[int, int] = DEFAULT_THUMBNAIL_SIZE,
) -> ThumbnailPackage:
    if not source_frames:
        raise ValueError("Thumbnail composition requires at least one source frame")
    source_role, source = next(iter(source_frames.items()))
    candidates = tuple(
        ThumbnailCandidate(mode, _compose_mode(mode, source, brief, target_size), 0.0, source_role)
        for mode in THUMBNAIL_MODES
    )
    scored = tuple(
        ThumbnailCandidate(item.mode, item.image, _score(item.image), item.source_role)
        for item in candidates
    )
    primary = max(scored, key=lambda item: item.score)
    return ThumbnailPackage(brief=brief, candidates=scored, primary=primary)


def save_thumbnail_package(package: ThumbnailPackage, output_dir: Path, stem: str) -> ThumbnailPaths:
    output_dir.mkdir(parents=True, exist_ok=True)
    candidate_paths: list[Path] = []
    for candidate in package.candidates:
        path = output_dir / f"{stem}_thumbnail_{candidate.mode}.jpg"
        candidate.image.save(path, "JPEG", quality=95, optimize=True)
        candidate_paths.append(path)
    primary = output_dir / f"{stem}_thumbnail_primary.jpg"
    package.primary.image.save(primary, "JPEG", quality=95, optimize=True)
    report = output_dir / "thumbnail_report.json"
    report.write_text(json.dumps({
        "selected_mode": package.primary.mode,
        "copy": package.brief.copy,
        "category": package.brief.category,
        "candidates": [{"mode": item.mode, "score": item.score, "source_role": item.source_role} for item in package.candidates],
    }, indent=2), encoding="utf-8")
    return ThumbnailPaths(primary=primary, candidates=tuple(candidate_paths), report=report)

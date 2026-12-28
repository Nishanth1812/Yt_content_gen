"""Topic-matched user and Pexels visuals for brief-driven videos."""

from __future__ import annotations

import math
import os
import re
from pathlib import Path

from core.paths import output_root
from core.config import PipelineConfig
from pipeline.artifacts import ContentLayout
from pipeline.video_brief import VideoBrief


def _queries(brief: VideoBrief) -> list[str]:
    phrases = [brief.topic]
    for segment in re.split(r"(?<=[.!?])\s+", brief.script):
        phrase = " ".join(segment.split()[:6]).strip(" ,.!?;:")
        if phrase and phrase.casefold() not in {item.casefold() for item in phrases}:
            phrases.append(phrase)
        if len(phrases) == 4:
            break
    return phrases


def get_brief_visuals(
    brief: VideoBrief, duration: float, output_dir: str | Path
) -> tuple[list[object], list[dict]]:
    """Fetch approved portrait stock and prepare the timeline's visual clips."""
    from pipeline.asset_manager import AssetManager
    from pipeline.advanced_visual_assembler import ClipSegment

    queries = _queries(brief)
    api_key = os.getenv("PEXELS_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("PEXELS_API_KEY is required for automatic stock sourcing")

    content_root = getattr(PipelineConfig, "content_root", "") or os.getenv(
        "CONTENT_ROOT", str(output_root() / "Content")
    )
    manager = AssetManager(str(ContentLayout.from_value(content_root).asset_visuals))
    manager.scan_and_index()
    target_count = min(8, max(1, math.ceil(float(duration) / 7.5)))
    cached_count = sum(
        1
        for video in manager.index.get("videos", [])
        if (manager.assets_dir / str(video.get("filename", ""))).is_file()
        and isinstance(video.get("source"), dict)
        and video["source"].get("provider") == "pexels"
        and video["source"].get("query") in queries
    )
    needed = max(0, target_count - len(brief.visuals) - cached_count)
    if needed:
        manager.download_topic_visuals(api_key, queries, max_total=needed)

    assets: list[tuple[str, str, dict]] = []
    for video in manager.index.get("videos", []):
        path = manager.assets_dir / str(video.get("filename", ""))
        source = video.get("source")
        if (
            path.is_file()
            and isinstance(source, dict)
            and source.get("provider") == "pexels"
            and source.get("query") in queries
        ):
            assets.append((str(path), str(video.get("theme", "")), source))

    for supplied in brief.visuals:
        if supplied.suffix.lower() in {".mp4", ".mov", ".mkv", ".webm"}:
            assets.insert(0, (str(supplied), "supplied", {
                "provider": "user", "path": str(supplied)
            }))
        elif supplied.suffix.lower() in {".jpg", ".jpeg", ".png", ".webp"}:
            assets.insert(0, (
                str(_image_as_video(supplied, output_dir, duration)),
                "supplied",
                {"provider": "user", "path": str(supplied)},
            ))
        else:
            raise ValueError(f"Unsupported supplied visual format: {supplied.suffix}")

    # Put fresh topic matches ahead of older stock; retain distinct assets.
    deduped = []
    seen = set()
    for asset in assets:
        if asset[0] not in seen:
            deduped.append(asset)
            seen.add(asset[0])
    count = min(target_count, len(deduped))
    if count == 0:
        raise RuntimeError(f"Pexels returned no usable portrait visuals for: {brief.topic}")

    selected = deduped[:count]
    segment_duration = float(duration) / count
    clips = [
        ClipSegment(
            path=path,
            start_time=0.0,
            duration=segment_duration,
            theme=theme,
            intensity=min(4, 2 + index * 2 // count),
        )
        for index, (path, theme, _source) in enumerate(selected)
    ]
    sources = [
        {"path": path, **source}
        for path, _theme, source in selected
    ]
    return clips, sources


def _image_as_video(image_path: Path, output_dir: str | Path, duration: float) -> Path:
    from moviepy.editor import ImageClip

    target = Path(output_dir) / f"still_{image_path.stem}.mp4"
    if target.is_file():
        return target
    target.parent.mkdir(parents=True, exist_ok=True)
    clip = ImageClip(str(image_path)).set_duration(float(duration)).set_fps(30)
    try:
        clip.write_videofile(
            str(target),
            codec="libx264",
            audio=False,
            fps=30,
            preset="ultrafast",
            logger=None,
        )
    finally:
        clip.close()
    return target

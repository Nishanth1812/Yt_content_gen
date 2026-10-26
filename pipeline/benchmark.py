"""Read-only performance summaries for completed pipeline manifests."""

from __future__ import annotations

import json
from pathlib import Path
from statistics import median
from typing import Any


def summarize_manifests(root: str | Path) -> dict[str, Any]:
    """Aggregate timings and cache data without running or mutating the pipeline."""
    base = Path(root)
    final_root = base if base.name.lower() == "final videos" else base / "Final Videos"
    manifest_paths = sorted(final_root.glob("*/manifest.json")) if final_root.exists() else []
    durations: dict[str, list[float]] = {}
    cache_hits = 0
    video_bytes = 0
    valid_runs = 0
    invalid_manifests = 0

    for manifest_path in manifest_paths:
        try:
            payload = json.loads(manifest_path.read_text(encoding="utf-8"))
            stages = payload.get("stages", {})
            if not isinstance(stages, dict):
                raise ValueError("stages must be an object")
            valid_runs += 1
        except (OSError, TypeError, ValueError, json.JSONDecodeError):
            invalid_manifests += 1
            continue

        for stage_name, stage in stages.items():
            if not isinstance(stage, dict):
                continue
            duration = stage.get("duration_seconds")
            if isinstance(duration, (int, float)):
                durations.setdefault(stage_name, []).append(float(duration))
            if stage.get("cache_hit"):
                cache_hits += 1

        video_path = payload.get("outputs", {}).get("video")
        if isinstance(video_path, str) and video_path:
            candidate = Path(video_path)
            if not candidate.is_absolute():
                candidate = manifest_path.parent / candidate
            try:
                video_bytes += candidate.stat().st_size
            except OSError:
                pass

    return {
        "run_count": valid_runs,
        "invalid_manifests": invalid_manifests,
        "stage_medians_seconds": {
            stage: round(median(values), 3)
            for stage, values in sorted(durations.items())
            if values
        },
        "cache_hits": cache_hits,
        "video_bytes": video_bytes,
    }

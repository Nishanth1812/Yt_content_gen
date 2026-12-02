"""Read-only performance summaries for completed pipeline runs.

A run folder with ``run_state.json`` is read from it. Durations and resumes come from
``events.jsonl``, and the video from its first complete ``.mp4`` artifact, looking in the ``render``
stage first and then the latest stage that recorded one. A folder migrated from a legacy
``manifest.json`` also keeps that file's durations for each stage that has no event yet; the legacy
file is never modified. A folder with only ``manifest.json`` is read as before.
"""

from __future__ import annotations

import json
from pathlib import Path
from statistics import median
from typing import Any

from pipeline.run_state import MANIFEST_FILENAME as STATE_FILENAME

LEGACY_FILENAME = "manifest.json"
Entries = list[tuple[Any, Any]]


def _size(path: Path | None) -> int:
    return path.stat().st_size if path is not None and path.is_file() else 0


def _legacy_entries(run_dir: Path) -> tuple[Entries, int]:
    payload = json.loads((run_dir / LEGACY_FILENAME).read_text(encoding="utf-8"))
    stages = payload.get("stages", {})
    if not isinstance(stages, dict):
        raise ValueError("stages must be an object")
    video = payload.get("outputs", {}).get("video")
    video_path = Path(video) if isinstance(video, str) and video else None
    if video_path is not None and not video_path.is_absolute():
        video_path = run_dir / video_path
    return list(stages.items()), _size(video_path)


def _event_entries(run_dir: Path) -> Entries:
    events = run_dir / "events.jsonl"
    entries: Entries = []
    for line in events.read_text(encoding="utf-8").splitlines() if events.is_file() else []:
        try:
            event = json.loads(line)
        except ValueError:
            continue  # a torn or foreign line never invalidates the run
        if not isinstance(event, dict) or not isinstance(event.get("stage"), str):
            continue
        if event.get("event") == "stage_completed":
            entries.append((event["stage"], {"duration_seconds": event.get("duration_s")}))
        elif event.get("event") == "stage_resumed":
            entries.append((event["stage"], {"cache_hit": True}))
    return entries


def _video_bytes(stages: dict[str, Any]) -> int:
    """Size of the first complete ``.mp4`` artifact: ``render`` first, then the latest stage."""
    for name in ["render"] + list(reversed(list(stages))):
        record = stages.get(name)
        if not isinstance(record, dict) or record.get("state") != "complete":
            continue
        for artifact in record.get("artifacts", []):
            if isinstance(artifact, dict) and str(artifact.get("path", "")).endswith(".mp4"):
                return int(artifact.get("size", 0))
    return 0


def _run_state_entries(run_dir: Path) -> tuple[Entries, int]:
    state = json.loads((run_dir / STATE_FILENAME).read_text(encoding="utf-8"))
    stages = state.get("stages")
    if not isinstance(stages, dict):
        raise ValueError("stages must be an object")
    entries = _event_entries(run_dir)
    video = _video_bytes(stages)
    if state.get("migrated_from") and (run_dir / LEGACY_FILENAME).is_file():
        measured = {name for name, _ in entries}
        legacy, legacy_video = _legacy_entries(run_dir)
        entries += [(name, stats) for name, stats in legacy if name not in measured]
        video = video or legacy_video
    return entries, video


def summarize_manifests(root: str | Path) -> dict[str, Any]:
    """Aggregate timings and cache data without running or mutating the pipeline."""
    base = Path(root)
    final_root = base if base.name.lower() == "final videos" else base / "Final Videos"
    run_dirs = sorted(p for p in final_root.iterdir() if p.is_dir()) if final_root.exists() else []
    durations: dict[str, list[float]] = {}
    cache_hits = 0
    video_bytes = 0
    valid_runs = 0
    invalid_manifests = 0

    for run_dir in run_dirs:
        if (run_dir / STATE_FILENAME).is_file():
            reader = _run_state_entries
        elif (run_dir / LEGACY_FILENAME).is_file():
            reader = _legacy_entries
        else:
            continue
        try:
            entries, run_video_bytes = reader(run_dir)
            valid_runs += 1
        except (AttributeError, KeyError, OSError, TypeError, ValueError):
            invalid_manifests += 1
            continue

        video_bytes += run_video_bytes
        for stage_name, stage in entries:
            if not isinstance(stage, dict):
                continue
            duration = stage.get("duration_seconds")
            if isinstance(duration, (int, float)):
                durations.setdefault(stage_name, []).append(float(duration))
            if stage.get("cache_hit"):
                cache_hits += 1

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

"""Read-only metric snapshots and small, versioned creative registries."""

from __future__ import annotations

import json
import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Literal, Mapping

from filelock import FileLock
from intelligence.contracts import Experiment, Format, MetricSnapshot, RegistrySnapshot
from pipeline.artifacts import atomic_write_json

PUBLIC_METRICS = ("views", "likes", "comments")
PRIVATE_METRICS = (
    "views",
    "engagedViews",
    "averageViewDuration",
    "averageViewPercentage",
    "likes",
    "shares",
)


def _as_datetime(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return result.replace(tzinfo=timezone.utc) if result.tzinfo is None else result.astimezone(timezone.utc)


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        number = float(value)
    except (OverflowError, ValueError):
        return None
    return number if math.isfinite(number) else None


def metric_snapshots(
    publications: Iterable[Mapping[str, Any]],
    report: Mapping[str, Any] | None,
    *,
    measured_at: datetime | str,
    tier: Literal["public", "private"] = "public",
) -> tuple[MetricSnapshot, ...]:
    """Snapshot explicitly supplied publication IDs; absent values remain ``None``.

    Public mode only exposes views, likes and comments, even when the input report
    also contains private watch-time or retention data.
    """
    measured = _as_datetime(measured_at) if isinstance(measured_at, str) else measured_at
    if not isinstance(measured, datetime):
        raise ValueError("measured_at must be a valid timestamp")
    measured = measured.replace(tzinfo=timezone.utc) if measured.tzinfo is None else measured.astimezone(timezone.utc)
    if tier not in {"public", "private"}:
        raise ValueError("tier must be public or private")
    allowed = PUBLIC_METRICS if tier == "public" else PRIVATE_METRICS
    rows = report.get("videos", []) if isinstance(report, Mapping) else []
    by_id = {
        str(row.get("videoId")): row
        for row in rows
        if isinstance(row, Mapping) and row.get("videoId")
    } if isinstance(rows, list) else {}
    snapshots = []
    seen = set()
    for publication in publications:
        video_id = str(publication.get("video_id", publication.get("videoId", ""))).strip()
        if not video_id or video_id in seen:
            continue
        seen.add(video_id)
        row = by_id.get(video_id)
        values = {}
        for metric in allowed:
            value = row.get(metric) if row else None
            if metric == "comments" and row:
                value = row.get("comments", row.get("commentCount"))
            values[metric] = _number(value)
        units = {
            name: "seconds" if name == "averageViewDuration"
            else "percent" if name == "averageViewPercentage"
            else "count"
            for name in values
        }
        uploaded = _as_datetime(
            publication.get("uploaded_at") or publication.get("published_at")
            or (row.get("publishedAt") if row else None)
        )
        age = max(0, int((measured - uploaded).total_seconds())) if uploaded else None
        available = row is not None and any(value is not None for value in values.values())
        snapshots.append(
            MetricSnapshot(
                platform_video_id=video_id,
                measured_at=measured.isoformat(),
                upload_age_seconds=age,
                values=values,
                units=units,
                source=f"youtube_analytics_{tier}" if row else "missing",
                availability="available" if available else "missing",
            )
        )
    return tuple(snapshots)


def metric_snapshots_from_local(
    *,
    measured_at: datetime | str,
    tier: Literal["public", "private"] = "public",
    state_path: str | Path | None = None,
    report_path: str | Path | None = None,
    limit: int = 10,
) -> tuple[MetricSnapshot, ...]:
    """Backfill known completed Sideplot receipts from the existing local report.

    This path only reads local artifacts. It never refreshes analytics or reads
    authorization/token files; unverified or wrong-channel reports become missing.
    """
    from backend.sideplot_youtube_schedule import DEFAULT_STATE_PATH, load_state
    from backend.youtube_analytics import (
        PLANNING_REPORT_PATH,
        channel_identity_status,
        read_report,
    )

    state = load_state(Path(state_path) if state_path is not None else DEFAULT_STATE_PATH)
    videos = state.get("videos", {})
    publications = [
        {
            "video_id": str(record.get("video_id")),
            "uploaded_at": record.get("uploaded_at"),
        }
        for record in videos.values()
        if isinstance(record, Mapping)
        and str(record.get("status", "")).lower() == "completed"
        and record.get("video_id")
    ] if isinstance(videos, Mapping) else []
    selected_ids = set(backfill_video_ids(publications, limit=limit))
    publications = [item for item in publications if item["video_id"] in selected_ids]
    report = read_report(Path(report_path) if report_path is not None else PLANNING_REPORT_PATH)
    if report is not None and channel_identity_status(report) != "verified":
        report = None
    return metric_snapshots(publications, report, measured_at=measured_at, tier=tier)


def backfill_video_ids(
    publications: Iterable[Mapping[str, Any]],
    *,
    limit: int = 10,
) -> tuple[str, ...]:
    """Select only known publication IDs; absent report rows remain missing snapshots."""
    matched_by_id = {}
    for publication in publications:
        video_id = str(publication.get("video_id", publication.get("videoId", ""))).strip()
        if video_id:
            uploaded_at = str(publication.get("uploaded_at") or publication.get("published_at") or "")
            matched_by_id[video_id] = max(uploaded_at, matched_by_id.get(video_id, ""))
    matched = [(uploaded_at, video_id) for video_id, uploaded_at in matched_by_id.items()]
    matched.sort(key=lambda item: item[0], reverse=True)
    return tuple(video_id for _, video_id in matched[:max(0, limit)])


class Registry:
    """Explicit-path JSON registry; malformed state fails closed instead of resetting."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path).expanduser().resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = FileLock(str(self.path) + ".lock")

    def load(self) -> RegistrySnapshot:
        if not self.path.exists():
            return RegistrySnapshot()
        try:
            return RegistrySnapshot.model_validate_json(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise ValueError("creative registry is unreadable or invalid") from exc

    def save(self, *, formats: Iterable[Format], experiments: Iterable[Experiment]) -> RegistrySnapshot:
        incoming_formats = list(formats)
        incoming_experiments = list(experiments)
        if len({item.format_id for item in incoming_formats}) != len(incoming_formats):
            raise ValueError("format IDs must be unique")
        if len({item.experiment_id for item in incoming_experiments}) != len(incoming_experiments):
            raise ValueError("experiment IDs must be unique")
        with self.lock:
            current = self.load()
            formats_by_id = {item.format_id: item for item in current.formats}
            experiments_by_id = {item.experiment_id: item for item in current.experiments}
            for item in incoming_formats:
                if item.format_id in formats_by_id and formats_by_id[item.format_id] != item:
                    raise ValueError(f"format {item.format_id!r} already exists")
                formats_by_id[item.format_id] = item
            for item in incoming_experiments:
                if item.experiment_id in experiments_by_id and experiments_by_id[item.experiment_id] != item:
                    raise ValueError(f"experiment {item.experiment_id!r} already exists")
                experiments_by_id[item.experiment_id] = item
            known_formats = set(formats_by_id)
            if any(set(item.format_ids) - known_formats for item in experiments_by_id.values()):
                raise ValueError("experiments may only reference registered formats")
            snapshot = RegistrySnapshot(
                formats=list(formats_by_id.values()),
                experiments=list(experiments_by_id.values()),
            )
            atomic_write_json(self.path, snapshot.model_dump())
        return snapshot


class MetricSnapshotStore:
    """Append-only JSON history keyed by video ID and measurement timestamp."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path).expanduser().resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = FileLock(str(self.path) + ".lock")

    def load(self) -> tuple[MetricSnapshot, ...]:
        if not self.path.exists():
            return ()
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(data, list):
                raise ValueError("snapshot history must be a JSON list")
            return tuple(MetricSnapshot.model_validate(item) for item in data)
        except (OSError, ValueError, TypeError) as exc:
            raise ValueError("metric snapshot history is unreadable or invalid") from exc

    def append(self, snapshots: Iterable[MetricSnapshot]) -> tuple[MetricSnapshot, ...]:
        incoming = list(snapshots)
        with self.lock:
            current = list(self.load())
            keys = {(item.platform_video_id, item.measured_at) for item in current}
            for item in incoming:
                key = (item.platform_video_id, item.measured_at)
                if key not in keys:
                    current.append(item)
                    keys.add(key)
            atomic_write_json(self.path, [item.model_dump() for item in current])
            return tuple(current)

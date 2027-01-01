"""Closed loop: snapshot published videos at 48 h and 7 d, then turn outcomes into learnings.

Reads the topic ledger (published entries carrying ``video_id``, ``published_at``, ``lane`` and
``arm_labels``), joins metrics from a YouTube Analytics report JSON and/or a YouTube Studio CSV,
stores matched-age snapshots, and feeds them to ``propose_learnings`` so title/topic generation can
read ``active_learnings(lane)``. Covers Sideplot. Everything works offline: with no
report, CSV or credentials it simply records nothing.

    .venv-impl/Scripts/python.exe scripts/analytics_snapshot.py --report r.json --csv studio.csv
    .venv-impl/Scripts/python.exe scripts/analytics_snapshot.py --live      # Sideplot channel only
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Mapping

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "src"))

from backend.youtube_analytics import (  # noqa: E402
    SNAPSHOT_AGES_HOURS,
    SNAPSHOT_GRACE_HOURS,
    import_studio_csv,
    snapshots_due,
)
from filelock import FileLock  # noqa: E402

from core.atomic_io import atomic_write_json  # noqa: E402
from intelligence.contracts import MetricSnapshot  # noqa: E402
from intelligence.services.learning import (  # noqa: E402
    LearningsCorrupt,
    propose_learnings,
    store_learnings,
)
from pipeline.topic_ledger import TopicLedger  # noqa: E402

LANES = ("sideplot",)
ARM_DIMENSIONS = ("title_pattern", "hook_style", "cover_layout", "pacing_preset")
METRICS = ("stayed_to_watch_percent", "averageViewPercentage", "ctr_percent", "views")
#: Below this many snapshotted videos a lane is a young channel: lower cohort floor, labelled directional.
YOUNG_CHANNEL_VIDEOS = 10
LEARNING_TTL_DAYS = 60
_METRIC_UNITS = {"views": "count", "impressions": "count", "averageViewDuration": "seconds",
                 "likes": "count", "shares": "count"}


class SnapshotHistoryCorrupt(ValueError):
    """Snapshot history exists but cannot be read; existing bytes must stay."""


def default_snapshot_path() -> Path:
    return REPO_ROOT / "output" / "state" / "analytics_snapshots.json"


def _load(path: Path) -> list[dict[str, Any]]:
    """Load snapshot rows. Missing files are empty; corrupt files raise."""
    if not path.is_file():
        if path.exists():
            raise SnapshotHistoryCorrupt(
                f"analytics snapshot history is unreadable; refusing to overwrite: {path}"
            )
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError) as exc:
        raise SnapshotHistoryCorrupt(
            f"analytics snapshot history is unreadable or invalid; refusing to overwrite: {path}"
        ) from exc
    if not isinstance(data, dict):
        raise SnapshotHistoryCorrupt(
            f"analytics snapshot history has an unexpected structure; refusing to overwrite: {path}"
        )
    rows = data.get("snapshots")
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        raise SnapshotHistoryCorrupt(
            f"analytics snapshot history has an unexpected structure; refusing to overwrite: {path}"
        )
    return rows


def _as_dt(value: Any) -> datetime:
    parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed.astimezone(timezone.utc)


def _metrics_for(video_id: str, report: Mapping[str, Any] | None, studio: Mapping[str, Mapping[str, float]]) -> dict[str, float | None]:
    row = next((v for v in (report or {}).get("videos", []) if isinstance(v, Mapping) and v.get("videoId") == video_id), {})
    values: dict[str, float | None] = {k: row.get(k) for k in ("views", "averageViewPercentage", "averageViewDuration", "likes", "shares")}
    for key, value in (studio.get(video_id) or {}).items():
        values[key] = value  # Studio is the only source for CTR and swipe-away
    return {k: (float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None) for k, v in values.items()}


def take_snapshots(
    *,
    report: Mapping[str, Any] | None = None,
    studio: Mapping[str, Mapping[str, float]] | None = None,
    ledger: TopicLedger | None = None,
    store_path: Path | None = None,
    now: datetime | None = None,
) -> list[dict[str, Any]]:
    """Record every due 48 h / 7 d snapshot for published ledger entries; returns the new rows."""
    now = now or datetime.now(timezone.utc)
    ledger = ledger or TopicLedger()
    path = store_path or default_snapshot_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with FileLock(str(path) + ".lock"):
        rows = _load(path)
        taken: dict[str, set[int]] = {}
        for row in rows:
            taken.setdefault(row["snapshot"]["platform_video_id"], set()).add(row["age_hours"])
        new: list[dict[str, Any]] = []
        for entry in ledger.entries():
            video_id, published = entry.get("video_id"), entry.get("published_at")
            if entry.get("lane") not in LANES or not video_id or not published:
                continue
            for hours in snapshots_due(published, taken.get(video_id, ()), now):
                values = _metrics_for(str(video_id), report, studio or {})
                has_data = any(v is not None for v in values.values())
                age = max(0, int((now - _as_dt(published)).total_seconds()))
                snap = MetricSnapshot(
                    platform_video_id=str(video_id), measured_at=now.isoformat(), upload_age_seconds=age, values=values,
                    units={k: _METRIC_UNITS.get(k, "percent") for k in values},
                    source="youtube_analytics+studio_csv" if studio and video_id in studio else "youtube_analytics",
                    availability="available" if has_data else "missing",
                )
                if not has_data:  # nothing to record yet; stay due so a later run can retry inside the grace window
                    continue
                row = {"lane": entry["lane"], "entry_id": entry.get("id"), "age_hours": hours,
                       "arm_labels": entry.get("arm_labels") or {}, "snapshot": snap.model_dump()}
                new.append(row)
                taken.setdefault(str(video_id), set()).add(hours)
        if new:
            atomic_write_json(path, {"schema": "analytics_snapshots/v1", "snapshots": rows + new})
        return new


def derive_learnings(lane: str, *, store_path: Path | None = None, now: datetime | None = None) -> list:
    """Cohort stored snapshots by experiment arm and propose matched-age learnings for ``lane``."""
    now = now or datetime.now(timezone.utc)
    rows = [r for r in _load(store_path or default_snapshot_path()) if r.get("lane") == lane]
    videos = {r["snapshot"]["platform_video_id"] for r in rows}
    young = len(videos) < YOUNG_CHANNEL_VIDEOS
    expiry = (now + timedelta(days=LEARNING_TTL_DAYS)).isoformat()
    proposals = []
    for hours in SNAPSHOT_AGES_HOURS:
        at_age = [r for r in rows if r["age_hours"] == hours]
        for dim in ARM_DIMENSIONS:
            cohorts: dict[str, list[MetricSnapshot]] = {}
            for row in at_age:
                label = (row.get("arm_labels") or {}).get(dim)
                if label and label != "unknown":
                    cohorts.setdefault(f"{dim}={label}", []).append(MetricSnapshot.model_validate(row["snapshot"]))
            for metric in METRICS:
                found = propose_learnings(
                    cohorts, metric=metric, target_age_seconds=hours * 3600,
                    tolerance_seconds=SNAPSHOT_GRACE_HOURS[hours] * 3600 + 3600,
                    scope=f"{lane}:{dim}", expiry=expiry, min_cohort_size=2 if young else 3,
                )
                for proposal in found:
                    if young:
                        proposal = proposal.model_copy(update={
                            "hypothesis": f"DIRECTIONAL (young channel, {len(videos)} videos): {proposal.hypothesis}"})
                    proposals.append(proposal)
    return proposals


def run(*, report=None, studio=None, ledger=None, snapshot_path=None, learnings_path=None, now=None) -> dict[str, Any]:
    """Snapshot, derive and store learnings for both lanes. Never raises on missing data.

    Corrupt snapshot or learnings history is not treated as missing: the existing
    file is left in place and the error is raised.
    """
    new = take_snapshots(report=report, studio=studio, ledger=ledger, store_path=snapshot_path, now=now)
    summary: dict[str, Any] = {"new_snapshots": len(new), "learnings": {}}
    for lane in LANES:
        proposals = derive_learnings(lane, store_path=snapshot_path, now=now)
        if proposals:
            store_learnings(proposals, path=learnings_path)
        summary["learnings"][lane] = len(proposals)
    return summary


def _live_report() -> dict[str, Any] | None:
    """Sideplot Analytics report via the read-only token; None when credentials/network are unavailable."""
    try:
        from backend import youtube_analytics as ya
        from googleapiclient.discovery import build

        creds = ya._credentials(ya.TOKEN_PATH, ya.CLIENT_SECRETS, False)
        return ya.fetch_report(build("youtube", "v3", credentials=creds), build("youtubeAnalytics", "v2", credentials=creds))
    except Exception as exc:  # noqa: BLE001 - offline / no token is a normal state
        print(f"live analytics unavailable ({type(exc).__name__}); using supplied files only")
        return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--report", type=Path, help="YouTube Analytics report JSON (backend.youtube_analytics output)")
    parser.add_argument("--csv", type=Path, help="YouTube Studio table export for CTR / swipe-away")
    parser.add_argument("--live", action="store_true", help="fetch the Sideplot report with the read-only token")
    args = parser.parse_args(argv)
    report = None
    if args.report:
        report = json.loads(args.report.read_text(encoding="utf-8"))
    elif args.live:
        report = _live_report()
    studio = import_studio_csv(args.csv) if args.csv else {}
    try:
        summary = run(report=report, studio=studio)
    except (SnapshotHistoryCorrupt, LearningsCorrupt) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

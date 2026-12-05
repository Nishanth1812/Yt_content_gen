"""Callable daily research job; schedulers can invoke it without touching video production."""

from __future__ import annotations

import argparse
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Iterable, Mapping

from filelock import FileLock
from intelligence.contracts.research import ResearchDossier, ResearchRequest
from intelligence.contracts.runs import MetricSnapshot
from intelligence.services.analytics import MetricSnapshotStore, metric_snapshots_from_local
from intelligence.services.research import ResearchCache, ResearchResult, run_research_slices
from pipeline.artifacts import atomic_write_json


def run_daily_research_job(
    run_id: str,
    adapters: Mapping[str, Callable[[ResearchRequest], ResearchDossier]],
    *,
    artifact_path: str | Path,
    cache: ResearchCache | None = None,
    window: str = "7d",
    snapshots: Iterable[MetricSnapshot] = (),
    snapshot_store: MetricSnapshotStore | None = None,
    analytics_limitations: Iterable[str] = (),
) -> ResearchResult:
    """Run independent research slices and persist evidence-backed output only.

    This is a callable job for an existing scheduler; it does not install or
    create a schedule, trigger publishing, or alter the legacy production path.
    """
    path = Path(artifact_path).expanduser().resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    with FileLock(str(path) + ".lock"):
        if path.exists():
            raise FileExistsError(f"research artifact already exists: {path}")
        result = run_research_slices(run_id, adapters, window=window, cache=cache)
        current_snapshots = tuple(snapshots)
        if snapshot_store is not None and current_snapshots:
            snapshot_store.append(current_snapshots)
        atomic_write_json(
            path,
            {
                "schema": "sideplot_research_job/v1",
                "run_id": result.run_id,
                "status": "skipped" if result.skipped else "ready",
                "skip_reason": result.skip_reason,
                "dossiers": [dossier.model_dump() for dossier in result.dossiers],
                "opportunities": list(result.opportunities),
                "hypotheses": list(result.hypotheses),
                "failed_slices": list(result.failed_slices),
                "metric_snapshots": [snapshot.model_dump() for snapshot in current_snapshots],
                "analytics_limitations": list(analytics_limitations),
            },
        )
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run a source-backed Sideplot research pass.")
    parser.add_argument("--query", action="append", default=[], help="public YouTube research query; repeat as needed")
    parser.add_argument("--run-id", default=None)
    parser.add_argument("--output", type=Path, default=None, help="new report path; existing files are never overwritten")
    parser.add_argument("--cache", type=Path, default=None, help="trusted SQLite cache path")
    parser.add_argument("--snapshots", type=Path, default=None, help="append-only public metric history path")
    parser.add_argument("--window-days", type=int, default=90)
    parser.add_argument("--max-calls", type=int, default=12)
    args = parser.parse_args(argv)

    run_id = args.run_id or uuid.uuid4().hex
    root = Path.home() / "SideplotResearch"
    output = args.output or root / "runs" / f"{run_id}.json"
    adapters = {}
    cache = None
    snapshot_time = datetime.now(timezone.utc)
    analytics_limitations = []
    try:
        snapshots = metric_snapshots_from_local(measured_at=snapshot_time, tier="public")
    except Exception as exc:
        snapshots = ()
        analytics_limitations.append(f"local analytics unavailable ({type(exc).__name__})")
    snapshot_store = (
        MetricSnapshotStore(args.snapshots or root / "metric_snapshots.json")
        if snapshots or args.snapshots
        else None
    )
    if args.query:
        from pipeline.sideplot_niche_research import NicheResearchConfig, build_service
        from intelligence.services.research import youtube_niche_adapter

        config = NicheResearchConfig(
            queries=tuple(args.query), window_days=args.window_days, max_calls=args.max_calls
        )
        try:
            service = build_service()
            adapters["trend_demand"] = youtube_niche_adapter(service, config)
            cache = ResearchCache(args.cache or root / "research.sqlite3")
        except Exception as exc:  # No auth flow; record only the failure class.
            adapters["trend_demand"] = lambda request, error_type=type(exc).__name__: _unavailable_dossier(
                request, error_type
            )
    try:
        result = run_daily_research_job(
            run_id,
            adapters,
            artifact_path=output,
            cache=cache,
            snapshots=snapshots,
            snapshot_store=snapshot_store,
            analytics_limitations=analytics_limitations,
        )
    except FileExistsError as exc:
        parser.error(str(exc))
    print(f"research {run_id}: {'skipped' if result.skipped else 'ready'}; {len(result.opportunities)} source-backed opportunities")
    return 0


def _unavailable_dossier(request, error_type):
    from intelligence.contracts.research import ResearchDossier

    return ResearchDossier(
        run_id=request.run_id,
        slice=request.slice,
        limitations=[f"existing YouTube read-only service unavailable ({error_type})"],
    )


if __name__ == "__main__":
    raise SystemExit(main())

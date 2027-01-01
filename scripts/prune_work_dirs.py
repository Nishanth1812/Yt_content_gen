"""Prune temp/work directories of runs that are already published.

DRY RUN BY DEFAULT: prints what it would delete. ``--apply`` actually deletes.
Never touches finished exports (``Content/Final Videos`` / ``C:/Yt_Videos``) or
anything not under the allowed work roots; a run is pruned only when its queue
job is SCHEDULED/CANCELLED, its ``run_dir`` is a proven exact path with no job
still active under that directory, and its files are older than ``--older-than-days``.

    python scripts/prune_work_dirs.py --root output/tmp --older-than-days 14
    python scripts/prune_work_dirs.py --root output/tmp --apply
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

PROTECTED_PARTS = {"final videos", "yt_videos"}
PRUNE_TERMINAL_STATES = ("SCHEDULED", "CANCELLED")
ACTIVE_STATES = ("QUEUED", "CLAIMED", "UPLOADING", "UNCERTAIN")


def _rows(db_path, sql, params=()):
    from backend.publish_state import _rows as state_rows

    return state_rows(db_path, sql, params)


def _resolve_run_dir(*, video_path: str, legacy: dict | None) -> Path | None:
    if legacy:
        raw = legacy.get("run_dir")
        if raw:
            return Path(raw).resolve()
    if not video_path:
        return None
    video = Path(video_path).resolve()
    return video.parent if video.is_file() or video.name == "master.mp4" else None


def _legacy_index(db_path) -> dict[str, dict]:
    index: dict[str, dict] = {}
    for row in _rows(db_path, "SELECT data FROM legacy_records"):
        try:
            data = json.loads(row["data"])
        except (KeyError, json.JSONDecodeError):
            continue
        if not isinstance(data, dict):
            continue
        job_id = data.get("job_id") or f"legacy:{data.get('id', '')}"
        index[str(job_id)] = data
    return index


def _job_paths(db_path) -> list[tuple[str, str, Path | None]]:
    rows = _rows(db_path, "SELECT job_id, video_path, state FROM jobs")
    legacy = _legacy_index(db_path)
    jobs: list[tuple[str, str, Path | None]] = []
    for row in rows:
        run_dir = _resolve_run_dir(
            video_path=row["video_path"],
            legacy=legacy.get(row["job_id"]),
        )
        jobs.append((row["state"], row["video_path"], run_dir))
    return jobs


def _path_is_under(child: Path, parent: Path) -> bool:
    try:
        child.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def _has_active_dependent(jobs: list[tuple[str, str, Path | None]], run_dir: Path) -> bool:
    resolved = run_dir.resolve()
    for state, video_path, other_run in jobs:
        if state in ACTIVE_STATES:
            if other_run is not None and (
                other_run == resolved or _path_is_under(other_run, resolved)
            ):
                return True
            try:
                video = Path(video_path).resolve()
            except OSError:
                continue
            if video == resolved or _path_is_under(video, resolved):
                return True
    return False


def proven_prunable_run_dirs(db_path) -> set[Path]:
    """Exact run directories eligible for pruning (terminal queue, no active dependents)."""
    jobs = _job_paths(db_path)
    eligible: set[Path] = set()
    for state, _video_path, run_dir in jobs:
        if state not in PRUNE_TERMINAL_STATES or run_dir is None:
            continue
        if not run_dir.is_dir():
            continue
        if PROTECTED_PARTS & {p.lower() for p in run_dir.parts}:
            continue
        if _has_active_dependent(jobs, run_dir):
            continue
        eligible.add(run_dir)
    return eligible


def published_run_names(db_path) -> set[str]:
    """Backward-compatible name set derived from proven terminal run directories."""
    return {path.name for path in proven_prunable_run_dirs(db_path)}


def _is_protected(path: Path) -> bool:
    parts = {p.lower() for p in path.resolve().parts}
    return bool(PROTECTED_PARTS & parts)


def _under_work_root(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except ValueError:
        return False


def _legacy_name_set(candidates) -> bool:
    return bool(candidates) and all(isinstance(item, str) for item in candidates)


def find_prunable(
    roots,
    eligible,
    older_than_days: float,
    now: float | None = None,
    *,
    exclude_names: set[str] | None = None,
) -> list[Path]:
    """Return prune targets under ``roots``.

    When ``eligible`` is a set of strings, match direct children by folder name
  (legacy dry-run inventory). Otherwise ``eligible`` must be exact resolved
    run-directory paths.
    """
    now = now or time.time()
    exclude_names = {name for name in (exclude_names or ())}
    out: list[Path] = []
    age_seconds = older_than_days * 86400
    roots = [Path(root) for root in roots]

    if _legacy_name_set(eligible):
        names = set(eligible)
        for root in roots:
            root = Path(root)
            if not root.is_dir() or _is_protected(root):
                continue
            for child in sorted(root.iterdir()):
                if not child.is_dir():
                    continue
                if child.name in exclude_names:
                    continue
                if child.name not in names:
                    continue
                if child.is_symlink() or _is_protected(child):
                    continue
                if now - child.stat().st_mtime <= age_seconds:
                    continue
                out.append(child)
        return out

    eligible_paths = {Path(item).resolve() for item in eligible}
    for run_dir in sorted(eligible_paths):
        if not run_dir.is_dir() or run_dir.is_symlink() or _is_protected(run_dir):
            continue
        if run_dir.name in exclude_names:
            continue
        if now - run_dir.stat().st_mtime <= age_seconds:
            continue
        if not any(_under_work_root(run_dir, root) for root in roots if root.is_dir() and not _is_protected(root)):
            continue
        out.append(run_dir)
    return out


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--root", action="append", type=Path, required=True, help="work root to scan (repeatable)")
    parser.add_argument("--older-than-days", type=float, default=14)
    parser.add_argument("--exclude", action="append", default=[], help="folder name to never delete (repeatable)")
    parser.add_argument("--apply", action="store_true", help="delete (default is a dry run)")
    args = parser.parse_args(argv)
    from backend.publish_state import default_publish_db

    db_path = default_publish_db()
    eligible = proven_prunable_run_dirs(db_path)
    exclude_names = set(args.exclude)
    targets = find_prunable(
        args.root,
        eligible,
        args.older_than_days,
        exclude_names=exclude_names,
    )
    errors: list[tuple[Path, OSError]] = []
    for path in targets:
        print(("DELETE " if args.apply else "would delete ") + str(path))
        if args.apply:
            try:
                shutil.rmtree(path)
            except OSError as exc:
                errors.append((path, exc))
    summary = (
        f"{len(targets)} folder(s) {'deleted' if args.apply else 'would be deleted (dry run; pass --apply)'}"
    )
    if errors:
        print(summary, file=sys.stderr)
        for path, exc in errors:
            print(f"ERROR failed to delete {path}: {exc}", file=sys.stderr)
        return 1
    print(summary)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
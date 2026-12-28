"""Prune temp/work directories of runs that are already published.

DRY RUN BY DEFAULT: prints what it would delete. ``--apply`` actually deletes.
Never touches finished exports (``Content/Final Videos`` / ``C:/Yt_Videos``) or
anything not under the allowed work roots; a run is pruned only when its queue
job is SCHEDULED/CANCELLED and its files are older than ``--older-than-days``.

    python scripts/prune_work_dirs.py --root output/tmp --older-than-days 14
    python scripts/prune_work_dirs.py --root output/tmp --apply
"""
from __future__ import annotations

import argparse
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

PROTECTED_PARTS = {'final videos', 'yt_videos'}


def published_run_names(db_path) -> set[str]:
    """Names of run folders whose queue job no longer needs its files (uploaded or cancelled)."""
    from backend.publish_state import _rows
    rows = _rows(db_path, "SELECT video_path FROM jobs WHERE state IN ('SCHEDULED','CANCELLED')")
    names: set[str] = set()
    for row in rows:
        path = Path(row['video_path'])
        names.update({path.parent.name, path.stem})
    return names


def find_prunable(roots, published: set[str], older_than_days: float, now: float | None = None) -> list[Path]:
    now = now or time.time()
    out = []
    for root in roots:
        root = Path(root)
        if not root.is_dir() or PROTECTED_PARTS & {p.lower() for p in root.resolve().parts}:
            continue
        for child in sorted(root.iterdir()):
            if (child.is_dir() and child.name in published
                    and now - child.stat().st_mtime > older_than_days * 86400
                    and not PROTECTED_PARTS & {p.lower() for p in child.resolve().parts}):
                out.append(child)
    return out


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('--root', action='append', type=Path, required=True, help='work root to scan (repeatable)')
    parser.add_argument('--older-than-days', type=float, default=14)
    parser.add_argument('--apply', action='store_true', help='delete (default is a dry run)')
    args = parser.parse_args(argv)
    from backend.publish_state import default_publish_db
    targets = find_prunable(args.root, published_run_names(default_publish_db()), args.older_than_days)
    for path in targets:
        print(('DELETE ' if args.apply else 'would delete ') + str(path))
        if args.apply:
            shutil.rmtree(path, ignore_errors=True)
    print(f'{len(targets)} folder(s) {"deleted" if args.apply else "would be deleted (dry run; pass --apply)"}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

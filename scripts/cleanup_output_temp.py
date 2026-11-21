"""Remove stale intermediate renders from ``output/temp``.

The render stages write mixed/music WAVs into ``output/temp`` and leave them
behind on success, so the directory slowly accumulates hundreds of megabytes of
audio nobody will ever read again. Nothing in the pipeline reads that folder
back: every stage regenerates what it needs.

Usage (from the repo root):

    .venv-impl/Scripts/python.exe scripts/cleanup_output_temp.py            # report only
    .venv-impl/Scripts/python.exe scripts/cleanup_output_temp.py --delete   # actually delete

``--keep-hours`` protects files touched by a run that is still in flight.
"""

from __future__ import annotations

import argparse
import time
from pathlib import Path

TEMP_DIR = Path("output") / "temp"
DEFAULT_KEEP_HOURS = 24.0


def stale_files(directory: Path, keep_hours: float) -> list[Path]:
    """Files in ``directory`` older than ``keep_hours``, newest first."""
    if not directory.is_dir():
        return []
    cutoff = time.time() - keep_hours * 3600
    files = [path for path in directory.iterdir() if path.is_file() and path.stat().st_mtime < cutoff]
    return sorted(files, key=lambda path: path.stat().st_mtime, reverse=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--delete", action="store_true", help="delete instead of only reporting")
    parser.add_argument("--keep-hours", type=float, default=DEFAULT_KEEP_HOURS, help="protect files newer than this many hours")
    parser.add_argument("--temp-dir", default=str(TEMP_DIR), help="directory to clean")
    args = parser.parse_args(argv)

    directory = Path(args.temp_dir)
    files = stale_files(directory, args.keep_hours)
    total = sum(path.stat().st_size for path in files)
    print(f"{len(files)} stale file(s) in {directory}: {total / 1024 ** 2:.1f} MiB")
    for path in files[:20]:
        print(f"  {path.name}  {path.stat().st_size / 1024 ** 2:.1f} MiB")
    if len(files) > 20:
        print(f"  ... and {len(files) - 20} more")

    if not args.delete:
        print("Report only. Re-run with --delete to remove them.")
        return 0

    removed = 0
    for path in files:
        try:
            path.unlink()
            removed += 1
        except OSError as error:
            print(f"  could not delete {path.name}: {error}")
    print(f"Deleted {removed} file(s), freeing about {total / 1024 ** 2:.1f} MiB.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

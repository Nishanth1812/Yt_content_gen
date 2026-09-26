"""Command line entry point for Sideplot production packages."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from pipeline.sideplot_runner import run_sideplot


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Render a Sideplot production package")
    parser.add_argument("--package", type=Path, required=True, help="Sideplot JSON production package")
    parser.add_argument("--force-refresh", action="store_true", help="regenerate cached narration and reacquire remote assets")
    parser.add_argument("--resume", metavar="RUN_ID", help="resume a failed Sideplot run")
    parser.add_argument("--output-root", type=Path, default=None)
    args = parser.parse_args(argv)
    try:
        output = run_sideplot(args.package, force_refresh=args.force_refresh, output_root=args.output_root, resume_run_id=args.resume)
        print(f"{output}")
        return 0
    except Exception as error:
        print(f"Sideplot render failed: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

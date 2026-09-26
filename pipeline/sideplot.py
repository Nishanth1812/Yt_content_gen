"""Command line entry point for Sideplot production packages."""

from __future__ import annotations

import argparse
import os
import shutil
import sys
from pathlib import Path

from pipeline.sideplot_package import load_package
from pipeline.sideplot_runner import run_sideplot


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Render a Sideplot production package")
    parser.add_argument("--package", type=Path, required=True, help="Sideplot JSON production package")
    parser.add_argument("--force-refresh", action="store_true", help="regenerate cached narration and reacquire remote assets")
    parser.add_argument("--resume", metavar="RUN_ID", help="resume a failed Sideplot run")
    parser.add_argument("--output-root", type=Path, default=None)
    args = parser.parse_args(argv)
    try:
        package = load_package(args.package)  # fail structural/path checks before API preflight
        if args.force_refresh and args.resume:
            raise ValueError("--force-refresh cannot be combined with --resume")
        if args.resume and (Path(args.resume).name != args.resume or not args.resume.replace("_", "").replace("-", "").isalnum()):
            raise ValueError("--resume must be a run ID, not a path")
        missing = [tool for tool in ("ffmpeg", "ffprobe") if not shutil.which(tool)]
        if missing:
            raise RuntimeError("Required media tools are missing from PATH: " + ", ".join(missing))
        if not os.getenv("OPENROUTER_API_KEY", "").strip():
            raise RuntimeError("OPENROUTER_API_KEY is required for Fish narration")
        captions = package.get("captions", {})
        if captions.get("enabled", True) and not captions.get("word_timing_file") and not os.getenv("ELEVENLABS_API_KEY", "").strip():
            raise RuntimeError("ELEVENLABS_API_KEY is required for word-timed captions, or provide captions.word_timing_file")
        output = run_sideplot(args.package, force_refresh=args.force_refresh, output_root=args.output_root, resume_run_id=args.resume)
        print(f"{output}")
        return 0
    except Exception as error:
        print(f"Sideplot render failed: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

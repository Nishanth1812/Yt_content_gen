"""Run ClipNova from a user-supplied YouTube video or list."""

import argparse
import sys
from pathlib import Path
from typing import Sequence


def load_environment() -> None:
    from dotenv import load_dotenv

    load_dotenv(Path(__file__).resolve().parents[2] / ".env")


def _max_clips(value: str) -> int:
    try:
        count = int(value)
    except ValueError:
        count = 0
    if not 1 <= count <= 10:
        raise argparse.ArgumentTypeError("enter a number from 1 to 10")
    return count


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Turn supplied gaming or non-gaming YouTube videos into ClipNova exports."
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--url", help="one YouTube video URL")
    mode.add_argument("--urls", type=Path, help="UTF-8 list with one YouTube URL per line")
    mode.add_argument("--resume", metavar="RUN_ID", help="retry a saved run")
    parser.add_argument("--kind", choices=("gaming", "non-gaming"), help="editorial preference for --url")
    parser.add_argument("--max-clips-per-source", type=_max_clips, help="maximum exports per video (default: 3)")
    parser.add_argument("--credit-line", help="additional credit for every export")
    parser.add_argument("--source-files", type=Path, help="JSON map of YouTube IDs to local copies and attribution")
    parser.add_argument("--output-root", type=Path, help="isolated root for Working and Videos")
    args = parser.parse_args(argv)
    if args.resume and any(
        value is not None for value in (
            args.kind, args.max_clips_per_source, args.credit_line, args.source_files
        )
    ):
        parser.error("--resume uses saved source and editorial options")
    if args.kind and args.url is None:
        parser.error("--kind applies to --url. For a list, put a tab and the kind after the URL.")
    return args


def main(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(argv)
    load_environment()
    from pipeline.clips.runner import RunOptions, run_clips
    from pipeline.clips.sources import apply_source_files, read_sources, source_request

    try:
        requests = ()
        intake_errors = ()
        if args.url is not None:
            requests = (source_request(args.url, args.kind),)
        elif args.urls is not None:
            batch = read_sources(args.urls)
            requests, intake_errors = batch.requests, batch.errors
        if args.source_files is not None:
            requests = apply_source_files(requests, args.source_files)

        result = run_clips(RunOptions(
            sources=requests,
            intake_errors=intake_errors,
            max_clips_per_source=args.max_clips_per_source or 3,
            credit_line=args.credit_line or "",
            output_root=args.output_root,
            resume_run_id=args.resume,
        ))
    except (OSError, RuntimeError, ValueError) as error:
        print(f"ClipNova: {error}", file=sys.stderr)
        return 1

    print(f"Run: {result.run_id}")
    for folder in result.exported:
        print(f"Exported: {folder}")
    for folder in result.reused:
        print(f"Reused: {folder}")
    for video_id in result.no_qualifying:
        print(f"No qualifying clip: {video_id}")
    for message in result.failures:
        print(f"Failed: {message}", file=sys.stderr)
    print(f"Report: {result.report_path}")
    return int(bool(result.failures))


if __name__ == "__main__":
    raise SystemExit(main())

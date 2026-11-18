"""Command line entry point for Sideplot: script in, reviewed Reel/Short out."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from backend.youtube_analytics import refresh_planning_report
from pipeline.sideplot_build import build_from_script
from pipeline.sideplot_feedback import planning_cues
from pipeline.sideplot_runner import run_sideplot


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Render a Sideplot production package")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--script", type=Path, help="Finished Sideplot script; the plan and assets are built from it")
    source.add_argument("--package", type=Path, help="Sideplot JSON production package")
    parser.add_argument("--topic", default="", help="Topic label; defaults to the script's own subject")
    parser.add_argument("--content-id", default="", help="Stable id for caches and output folders")
    parser.add_argument("--series", default="", help="Series name recorded in the package")
    parser.add_argument("--overrides", type=Path, default=None, help="Optional overrides JSON")
    parser.add_argument("--caption-timing", choices=("scribe", "narration"), default=None, help="Word timing source for captions")
    parser.add_argument("--dry-run", action="store_true", help="Write the package and research report without rendering")
    parser.add_argument(
        "--refresh-analytics", action="store_true",
        help="Refresh up to eight eligible YouTube retention curves before planning (read-only).",
    )
    parser.add_argument("--no-generated-cards", action="store_true", help="Fail instead of generating a card when no material is found")
    parser.add_argument("--thumbnail", action="store_true", help="Generate a 9:16 cover image with the configured image model")
    parser.add_argument("--thumbnail-model", default="", help="Image model for --thumbnail (default inclusionai/ming-image-0.1-design)")
    parser.add_argument("--thumbnail-title", default="", help="Title set on the generated cover")
    parser.add_argument("--force-refresh", action="store_true", help="regenerate cached narration and reacquire remote assets")
    parser.add_argument("--resume", metavar="RUN_ID", help="resume a failed Sideplot run")
    parser.add_argument("--output-root", type=Path, default=None)
    args = parser.parse_args(argv)
    try:
        if args.package:
            output = run_sideplot(args.package, force_refresh=args.force_refresh, output_root=args.output_root, resume_run_id=args.resume)
            print(f"{output}")
            return 0
        overrides = json.loads(args.overrides.read_text(encoding="utf-8")) if args.overrides else {}
        if args.caption_timing:
            overrides["caption_timing"] = args.caption_timing
        if args.resume:
            print("Resume applies to package runs; a script build always starts a new run.", file=sys.stderr)
            return 2
        if args.refresh_analytics:
            try:
                result = refresh_planning_report()
                print(f"analytics: refreshed {result['withCurves']}/{result['requested']} selected curves (maximum 8 requests)")
            except Exception:
                print("warning: analytics refresh failed; using cached guidance if it is fresh", file=sys.stderr)
        cues = planning_cues()
        print(f"planning: {cues.guidance}")
        result = build_from_script(
            args.script,
            output_root=args.output_root,
            topic=args.topic,
            content_id=args.content_id,
            series=args.series,
            cues=cues,
            overrides=overrides,
            force=args.force_refresh,
            allow_generated_cards=not args.no_generated_cards,
            dry_run=args.dry_run,
        )
        print(f"package: {result.package_path}")
        for warning in result.research.get("warnings", []):
            print(f"warning: {warning}")
        if args.thumbnail:
            cover = _thumbnail(result, args)
            print(f"thumbnail: {cover}")
        print(f"{result.output_dir}")
        return 0
    except Exception as error:
        print(f"Sideplot render failed: {error}", file=sys.stderr)
        return 1


def _thumbnail(result, args) -> Path:
    """Render a cover for a finished run, or for a plan that stopped at --dry-run."""
    from pipeline.sideplot_thumbnail import generate_cover

    title = args.thumbnail_title or result.plan.metadata.get("youtube_title") or result.plan.topic
    return generate_cover(
        result.output_dir,
        title=title,
        topic=result.plan.topic,
        model=args.thumbnail_model,
        reference_frame=result.output_dir / "cover.jpg" if (result.output_dir / "cover.jpg").is_file() else None,
    )


if __name__ == "__main__":
    raise SystemExit(main())
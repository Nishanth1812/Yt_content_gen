"""Command line entry point for Sideplot: script in, reviewed Reel/Short out."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from backend.youtube_analytics import refresh_planning_report
from pipeline.qa.gates import PublishBlocked
from pipeline.sideplot_build import build_from_script
from pipeline.sideplot_feedback import planning_cues
from pipeline.sideplot_runner import run_sideplot
from pipeline.sideplot_upload import publish_upload, require_lane_gates


def _refresh_analytics(args) -> bool:
    """Refresh cached retention curves before any script or package work.

    Refresh is mandatory for production script and package runs; ``--refresh-analytics``
    is kept only for backwards compatibility as a no-op. A failed refresh blocks
    a production run: the caller stops before ``planning_cues``, ``build_from_script``
    or ``run_sideplot`` and returns a nonzero code, so no work is ever done against
    stale or cached guidance. ``--dry-run`` logs the failure and continues with
    unavailable cues instead of aborting solely because analytics refresh failed.
    """
    try:
        result = refresh_planning_report()
    except Exception as error:
        if getattr(args, "dry_run", False):
            print(
                f"warning: analytics refresh failed; continuing dry-run with unavailable cues: {error}",
                file=sys.stderr,
            )
            args.analytics_unavailable = True
            return True
        print(
            f"error: analytics refresh failed; stopping before Sideplot work: {error}",
            file=sys.stderr,
        )
        return False
    print(
        f"analytics: refreshed {result['withCurves']}/{result['requested']} selected curves (maximum 8 requests)"
    )
    return True


def _planning_cues_for(args):
    """Local planning cues, or an explicit unavailable record after a dry-run refresh miss."""
    from pipeline.sideplot_feedback import unavailable

    if getattr(args, "analytics_unavailable", False):
        return unavailable("analytics refresh failed; dry-run continued without cues", status="unavailable")
    return planning_cues()


#: Lane gates that a slim render-only QA report is not allowed to skip at export.
REQUIRED_EXPORT_GATES = ("content", "claims", "story_timing")


def _require_export_lane_gates(run_dir: Path) -> None:
    """Refuse export unless the QA report ran the full Sideplot lane gates."""
    require_lane_gates(run_dir)


def _wants_export(args) -> bool:
    """True when a successful run should be exported.

    Export goes to the configured Sideplot videos directory by default;
    ``--videos-root`` overrides that root, and ``--output-root`` never stops
    the export. Dry runs never export.
    """
    return not args.dry_run


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Render a Sideplot production package")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--script", type=Path, help="Finished Sideplot script; the plan and assets are built from it")
    source.add_argument(
        "--approved-script",
        type=Path,
        help="approved-script handoff folder or approval.json; verifies the narration hash before building",
    )
    source.add_argument("--package", type=Path, help="Sideplot JSON production package")
    parser.add_argument(
        "--lane",
        choices=("auto", "roblox", "noir"),
        default="auto",
        help="auto sends a town-rule Roblox script to the animation pipeline; --lane noir keeps the older stock renderer",
    )
    parser.add_argument("--topic", default="", help="Topic label; defaults to the script's own subject")
    parser.add_argument("--content-id", default="", help="Stable id for caches and output folders")
    parser.add_argument("--series", default="", help="Series name recorded in the package")
    intent = parser.add_mutually_exclusive_group()
    intent.add_argument(
        "--fiction", action="store_true",
        help="declare this script is fiction; keep its disclosure even if genre keywords look factual",
    )
    intent.add_argument(
        "--factual", action="store_true",
        help="declare this script is factual; never label it fiction from a keyword guess",
    )
    parser.add_argument("--overrides", type=Path, default=None, help="Optional overrides JSON")
    parser.add_argument("--caption-timing", choices=("scribe", "narration"), default=None, help="Word timing source for captions")
    parser.add_argument("--dry-run", action="store_true", help="Write the package and research report without rendering")
    parser.add_argument(
        "--refresh-analytics", action="store_true",
        help="Deprecated no-op: analytics now refresh by default before every run (read-only).",
    )
    parser.add_argument("--no-generated-cards", action="store_true", help="Fail instead of generating a card when no material is found")
    parser.add_argument("--thumbnail", action="store_true", help="Generate a 9:16 cover image with the configured image model")
    parser.add_argument("--thumbnail-model", default="", help="Image model for --thumbnail (default inclusionai/ming-image-0.1-design)")
    parser.add_argument("--thumbnail-title", default="", help="Title set on the generated cover")
    parser.add_argument("--force-refresh", action="store_true", help="regenerate cached narration and reacquire remote assets")
    parser.add_argument("--resume", metavar="RUN_ID", help="resume a failed Sideplot run")
    parser.add_argument(
        "--output-root",
        type=Path,
        default=None,
        help="scratch root for the review run; export still goes to the configured Sideplot videos directory",
    )
    parser.add_argument(
        "--publish",
        action="store_true",
        help="export master.mp4, cover.jpg and copy-ready metadata.txt into the next upload folder "
        "(harmless: export is the default, never duplicated)",
    )
    parser.add_argument(
        "--videos-root",
        type=Path,
        default=None,
        help="explicit root for the export folder; overrides the configured Sideplot videos directory",
    )
    args = parser.parse_args(argv)
    from core.paths import output_root
    print(f"Output root: {output_root()}")
    if args.videos_root is not None:
        print(f"Sideplot export directory: {args.videos_root}")
    try:
        script_path = args.script
        if args.approved_script:
            from pipeline.sideplot_build import load_approved_script

            script_path = load_approved_script(args.approved_script)
        lane = args.lane
        if lane == "auto" and args.script:
            preview = Path(args.script).read_text(encoding="utf-8").lstrip() if Path(args.script).is_file() else ""
            lane = "roblox" if Path(args.script).suffix.lower() == ".json" or preview.startswith("In this town,") else "noir"
        if args.script and lane == "roblox" and not args.package:
            if args.fiction or args.factual:
                parser.error("--fiction/--factual apply to --lane noir script builds")
            from pipeline.roblox.build import build_from_script as build_roblox_from_script

            output = build_roblox_from_script(
                script_path,
                topic=args.topic,
                title=args.thumbnail_title,
                output_root=args.output_root,
                videos_root=args.videos_root,
                dry_run=args.dry_run,
                export=_wants_export(args),
            )
            print(output)
            return 0
        if args.package:
            if args.fiction or args.factual:
                parser.error("--fiction/--factual apply to --script builds; a package already carries its own copy")
            if not _refresh_analytics(args):
                return 1
            # The runner writes the sanitized evidence into the build report on
            # every path, so the CLI only reads it once for the printed line and
            # passes the same cues through; it never writes a second copy.
            cues = _planning_cues_for(args)
            print(f"planning: {cues.guidance}")
            output = run_sideplot(args.package, force_refresh=args.force_refresh, output_root=args.output_root, resume_run_id=args.resume, cues=cues)
            print(f"{output}")
            if _wants_export(args):
                _require_export_lane_gates(Path(output))
                print(f"upload: {publish_upload(output, args.videos_root)}")
            return 0
        overrides = json.loads(args.overrides.read_text(encoding="utf-8")) if args.overrides else {}
        if args.caption_timing:
            overrides["caption_timing"] = args.caption_timing
        if args.resume:
            print("Resume applies to package runs; a script build always starts a new run.", file=sys.stderr)
            return 2
        if not _refresh_analytics(args):
            return 1
        # One local read feeds both the printed guidance and the plan, so the
        # reviewer and plan.json can never disagree about the evidence.
        cues = _planning_cues_for(args)
        print(f"planning: {cues.guidance}")
        # Only an explicit flag declares intent. An unset flag falls through to
        # the planner's existing genre inference, so old commands are unchanged.
        fiction = True if args.fiction else False if args.factual else None
        result = build_from_script(
            script_path,
            output_root=args.output_root,
            topic=args.topic,
            content_id=args.content_id,
            series=args.series,
            fiction=fiction,
            overrides=overrides,
            force=args.force_refresh,
            allow_generated_cards=not args.no_generated_cards,
            dry_run=args.dry_run,
            cues=cues,
        )
        print(f"package: {result.package_path}")
        # build_from_script delegates to run_sideplot, which annotates the
        # build_report.json itself. No second, late write from the CLI.
        for warning in result.research.get("warnings", []):
            print(f"warning: {warning}")
        if args.thumbnail:
            cover = _thumbnail(result, args)
            print(f"thumbnail: {cover}")
        print(f"{result.output_dir}")
        if _wants_export(args):
            _require_export_lane_gates(Path(result.output_dir))
            print(f"upload: {publish_upload(result.output_dir, args.videos_root)}")
        return 0
    except PublishBlocked as error:
        print(f"Upload blocked by QA: {error}", file=sys.stderr)
        return 1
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

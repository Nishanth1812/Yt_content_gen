"""Build a Roblox-animated Sideplot video from a finished script."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from core.paths import channel_export_dir
from pipeline.roblox.scene import render_scene
from pipeline.roblox.script import load_script

REPO = Path(__file__).resolve().parents[3]
MAKE_DIR = REPO / "roblox" / "videos"


def _load_make():
    videos = str(MAKE_DIR)
    if videos not in sys.path:
        sys.path.insert(0, videos)
    import make  # noqa: WPS433 - the Roblox builder is a script, not a package
    return make


def write_story_work(work: Path, slug: str, story: dict) -> Path:
    work = Path(work)
    work.mkdir(parents=True, exist_ok=True)
    (work / "stories.json").write_text(json.dumps({slug: story}, indent=2), encoding="utf-8")
    (work / f"{slug}.js").write_text(render_scene(story), encoding="utf-8")
    return work


def build_from_script(
    script_path: str | Path,
    *,
    topic: str = "",
    slug: str = "",
    title: str = "",
    output_root: str | Path | None = None,
    videos_root: str | Path | None = None,
    dry_run: bool = False,
    export: bool = True,
) -> Path:
    """Parse the script, animate it with the Roblox kit, and optionally export Video_N."""
    script_path = Path(script_path)
    slug, story = load_script(script_path, slug=slug, topic=topic, title=title)
    work = Path(output_root) if output_root else (MAKE_DIR / "out" / "pipeline" / slug)
    write_story_work(work, slug, story)
    os.environ["ROBLOX_STORY_ROOT"] = str(work)
    make = _load_make()
    make.HERE = work
    make.lint(slug)
    if dry_run:
        print(f"dry-run: {work}")
        return work
    import asyncio

    asyncio.run(make.voice(slug))
    make.render(slug)
    make.cover(slug)
    run_dir = work / "out" / slug
    if export:
        root = Path(videos_root) if videos_root else channel_export_dir("Sideplot")
        root.mkdir(parents=True, exist_ok=True)
        make.export(slug, root=root)
        exported = max(
            (path for path in root.iterdir() if path.is_dir() and path.name.startswith("Video_")),
            key=lambda path: int(path.name.split("_", 1)[1]),
        )
        make.qa_run(slug, exported)
        from pipeline.roblox.qa import check_part

        check_part(run_dir / "run", set())
        return exported
    return run_dir


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description="Render a Roblox-animated Sideplot video from a script")
    parser.add_argument("--script", type=Path, required=True, help="Finished narration script or Roblox story JSON")
    parser.add_argument("--topic", default="", help="Topic label recorded in the story alt text")
    parser.add_argument("--slug", default="", help="Story id; defaults to the script filename")
    parser.add_argument("--title", default="", help="Chosen title; must include one emoji and one capitalized word")
    parser.add_argument("--output-root", type=Path, default=None, help="Work folder for this run")
    parser.add_argument("--videos-root", type=Path, default=None, help="Export root; defaults to the Sideplot channel folder")
    parser.add_argument("--dry-run", action="store_true", help="Parse, write the scene and lint without voicing or rendering")
    parser.add_argument("--no-export", action="store_true", help="Leave the master in the work folder")
    args = parser.parse_args(argv)
    try:
        output = build_from_script(
            args.script,
            topic=args.topic,
            slug=args.slug,
            title=args.title,
            output_root=args.output_root,
            videos_root=args.videos_root,
            dry_run=args.dry_run,
            export=not args.no_export,
        )
    except Exception as error:
        print(f"Roblox pipeline failed: {error}", file=sys.stderr)
        return 1
    print(output)
    return 0

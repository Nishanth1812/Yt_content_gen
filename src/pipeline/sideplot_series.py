"""Render a whole series of Sideplot scripts in one command and keep the output tidy.

    python -m pipeline.sideplot_series --dir examples/scripts/night_shift_rules --series "The Night Shift Rules"

Scripts are ``part_01.txt`` ... ``part_NN.txt`` (an optional ``part_NN.overrides.json`` sits
beside each). Every part renders in its own process with retries for flaky networks. The
newest render is published to ``Videos/<Series>/part_NN`` and older runs and stale builds are
removed, so the output folder never fills with superseded attempts.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from core.subprocess_runner import SubprocessFailed, SubprocessTimeout, run_checked
from pipeline.artifacts import slugify
from pipeline.sideplot_build import sideplot_dirs
from pipeline.sideplot_planner import _detect_genre

_PUBLISHED = ("master.mp4", "cover.jpg", "metadata.json")


def _providers_for(script_text: str) -> str:
    """Fiction wants moody licensed stock; the archive providers surface unrelated documents."""
    return "pexels" if _detect_genre(script_text)[1].get("fiction") else ""


def _overrides_for(script: Path, fiction: bool, folder: Path) -> Path | None:
    """The part's own overrides plus the series-wide look and voice, so every part matches."""
    if not fiction:
        return None
    own = script.with_suffix(".overrides.json")
    data = json.loads(own.read_text(encoding="utf-8")) if own.is_file() else {}
    data.setdefault("look", "noir")
    data["voice"] = {"emotion_profile": "story", **(data.get("voice") or {})}
    merged = folder / f"{script.stem}.overrides.json"
    merged.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return merged


def _render(script: Path, series: str, part: int, total: int, retries: int, providers: str) -> Path:
    cmd = [
        sys.executable, "-m", "pipeline.sideplot", "--lane", "noir", "--script", str(script), "--topic", series,
        "--content-id", f"{slugify(series)}-part-{part:02d}", "--series", f"{series} {part}/{total}",
    ]
    with tempfile.TemporaryDirectory() as folder:
        overrides = _overrides_for(script, providers == "pexels", Path(folder))
        if overrides:
            cmd += ["--overrides", str(overrides)]
        return _attempts(cmd, part, retries, providers)


def _attempts(cmd: list[str], part: int, retries: int, providers: str) -> Path:
    env = {**os.environ, "PYTHONUNBUFFERED": "1", "PYTHONUTF8": "1"}
    if providers:
        env["SIDEPLOT_SEARCH_PROVIDERS"] = providers
    for attempt in range(1, retries + 1):
        try:
            run = run_checked(cmd, env=env, timeout_s=3600, label="sideplot series")
        except (SubprocessFailed, SubprocessTimeout) as error:
            # A non-zero exit or a timeout is one failed attempt; retry, and raise after the last one.
            tail = error.stderr_tail.splitlines()
            print(f"part {part:02d}: attempt {attempt}/{retries} failed: {(tail or ['no output'])[-1][:160]}", flush=True)
            continue
        lines = [line.strip() for line in run.stdout.splitlines() if line.strip()]
        out = Path(lines[-1]) if lines else None
        if out and (out / "master.mp4").is_file():
            return out
        print(f"part {part:02d}: attempt {attempt}/{retries} failed: {(lines or run.stderr_tail.splitlines() or ['no output'])[-1][:160]}", flush=True)
    raise RuntimeError(f"part {part:02d} failed after {retries} attempts")


def _publish(run: Path, destination: Path) -> None:
    destination.mkdir(parents=True, exist_ok=True)
    for name in _PUBLISHED:
        if (run / name).is_file():
            shutil.copy2(run / name, destination / (f"{destination.name}.mp4" if name == "master.mp4" else name))
    # Older attempts of this part sit beside `run` under Videos/<content-id>/; they are superseded.
    for attempt in [d for d in run.parent.iterdir() if d.is_dir()]:
        shutil.rmtree(attempt, ignore_errors=True)
    if not any(run.parent.iterdir()):
        run.parent.rmdir()


def _prune_builds(work_root: Path, content_id: str) -> None:
    builds = sorted((d for d in (work_root / content_id).glob("*") if d.is_dir()), key=lambda d: d.stat().st_mtime)
    for stale in builds[:-1]:
        shutil.rmtree(stale, ignore_errors=True)


def run_series(directory: Path, series: str, jobs: int = 2, retries: int = 3) -> dict[int, Path]:
    scripts = sorted(directory.glob("part_*.txt"), key=lambda p: int(re.search(r"(\d+)", p.stem).group(1)))
    if not scripts:
        raise FileNotFoundError(f"No part_NN.txt scripts in {directory}")
    folders = sideplot_dirs()
    series_dir = folders["videos"] / re.sub(r"[^A-Za-z0-9]+", "_", series).strip("_")
    total = len(scripts)
    # Judge the genre once across the whole series so every part gets the same sources and look.
    providers = _providers_for(" ".join(script.read_text(encoding="utf-8") for script in scripts))

    def one(script: Path) -> tuple[int, Path]:
        part = int(re.search(r"(\d+)", script.stem).group(1))
        run = _render(script, series, part, total, retries, providers)
        destination = series_dir / f"part_{part:02d}"
        _publish(run, destination)
        _prune_builds(folders["work"], f"{slugify(series)}-part-{part:02d}")
        print(f"part {part:02d}: ready -> {destination}", flush=True)
        return part, destination

    with ThreadPoolExecutor(max_workers=max(1, jobs)) as pool:
        return dict(pool.map(one, scripts))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Render a numbered series of Sideplot scripts.")
    parser.add_argument("--dir", type=Path, required=True, help="Folder holding part_01.txt ... part_NN.txt")
    parser.add_argument("--series", required=True, help="Series name, used for titles, ids and the output folder")
    parser.add_argument("--jobs", type=int, default=2, help="Parts rendered at once (default 2)")
    parser.add_argument("--retries", type=int, default=3, help="Attempts per part for network failures")
    args = parser.parse_args(argv)
    results = run_series(args.dir, args.series, args.jobs, args.retries)
    print(f"{len(results)} parts ready")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

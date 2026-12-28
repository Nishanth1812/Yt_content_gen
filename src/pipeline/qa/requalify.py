"""Re-run the lane QA gates on an existing, not-yet-uploaded master.

Read-only on the master video. By default the verdict is written next to the
original as ``qa_report.requalified.json``; ``--write`` replaces ``qa_report.json``.

Optional inputs in the run directory: ``qa_context.json`` (QaContext fields:
captions, script, on_screen_hook, hook_audio_end, asset_licenses, ...) and
``qa_extra.json`` (evidence for the story gates: hook_start_s, anomaly_start_s, ...).

    .venv-impl/Scripts/python.exe -m pipeline.qa.requalify <run_dir> [--lane sideplot] [--write]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from pipeline.qa.gates import GateContext, QaReport, finalize_qa_report, gates_for_lane, run_gates

_UPLOAD_MARKERS = ("upload_receipt.json", "youtube_upload.json", "upload_result.json", "published.json")


def _json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def requalify(run_dir: Path | str, *, video_path: Path | str | None = None, lane: str | None = None,
              write: bool = False, allow_uploaded: bool = False) -> QaReport:
    run_dir = Path(run_dir)
    if not allow_uploaded and any((run_dir / name).exists() for name in _UPLOAD_MARKERS):
        raise ValueError("run already has an upload marker; pass allow_uploaded=True to re-QA it anyway")
    try:
        previous = QaReport.load(run_dir / "qa_report.json")
    except (OSError, ValueError, TypeError, KeyError):
        previous = None
    lane = lane or (previous.lane if previous else "sideplot")
    video = Path(video_path) if video_path else run_dir / "master.mp4"
    if not video.is_file() and previous:
        recorded = next((r.evidence.get("video_path") for r in previous.results if r.evidence.get("video_path")), None)
        video = Path(recorded) if recorded else video
    if not video.is_file():
        raise FileNotFoundError(f"master video not found: {video}")
    extra = _json(run_dir / "qa_extra.json")
    context = _json(run_dir / "qa_context.json")
    if context:
        extra["production_context"] = context
    run_id = previous.run_id if previous else run_dir.name
    report = run_gates(gates_for_lane(lane), GateContext(run_id, lane, run_dir, video, extra))
    if write:
        finalize_qa_report(report, run_dir)
    else:
        report.write(run_dir / "qa_report.requalified.json")
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("run_dir", type=Path)
    parser.add_argument("--video", type=Path)
    parser.add_argument("--lane")
    parser.add_argument("--write", action="store_true", help="replace qa_report.json with the new verdict")
    parser.add_argument("--allow-uploaded", action="store_true")
    args = parser.parse_args(argv)
    try:
        report = requalify(args.run_dir, video_path=args.video, lane=args.lane, write=args.write,
                           allow_uploaded=args.allow_uploaded)
    except (OSError, ValueError) as exc:
        print(f"requalify failed: {exc}")
        return 2
    for result in report.results:
        print(f"{result.status.value:5} {result.gate_id}: {result.message}")
    print("BLOCKS PUBLISH" if report.blocks_publish else "publishable")
    return 1 if report.blocks_publish else 0


if __name__ == "__main__":
    sys.exit(main())

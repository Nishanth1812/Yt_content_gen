"""Publish checks for Roblox story parts: the Sideplot gates, with named format waivers.

usage: python -m pipeline.roblox.qa <run_dir> --waive GATE [--waive GATE ...]

The gates were tuned for the noir format. A waiver must be named by the operator, is written
into the report, and can never cover the claims ledger, rights or black/frozen frames.
The printed --waive-gate flags are what src/backend/sideplot_youtube_schedule.py needs.
"""

from __future__ import annotations

import argparse
import json
from dataclasses import replace
from pathlib import Path

from pipeline.qa.gates import HARD_BLOCKERS, QaReport, Status, finalize_qa_report
from pipeline.qa.requalify import requalify

NEVER_WAIVE = {"policy.rights", "video.black_frames", "video.final_black", "video.frozen_frames"}


def _failures(result) -> list[str]:
    """Names of the checks that make this gate block."""
    if result.gate_id == "production":
        gates = result.evidence.get("measurements", {}).get("gates", [])
        names = [g["name"] for g in gates
                 if g.get("status") != "pass" and (g["name"] in HARD_BLOCKERS or
                     (g.get("severity") == "error" and g.get("status") == "fail"))]
    elif result.gate_id == "content":
        names = [f"content.{c['name']}" for c in result.evidence.get("checks", []) if not c["passed"]]
    else:
        return [result.gate_id]
    return names


def apply_waivers(report: QaReport, waived: set[str]) -> tuple[QaReport, list[str]]:
    """Downgrade gates whose every failure is waived; raise ValueError on anything else."""
    results, used = [], []
    for result in report.results:
        blocking = result.status == Status.ERROR or (result.status == Status.FAIL and result.blocks_publish)
        if not blocking:
            results.append(result)
            continue
        names = _failures(result)
        # A production/content checker ERROR is never downgraded: not when
        # _failures() named nothing, and not when the operator waived every
        # named check. An empty waiver set likewise leaves ERROR blocking.
        if result.status == Status.ERROR:
            raise ValueError(f"{result.gate_id} blocks publishing: {', '.join(names) or result.message}")
        allowed = waived - NEVER_WAIVE
        if result.gate_id not in {"production", "content"}:
            allowed = set()
        left = [n for n in names if n not in allowed]
        if left or not names:
            raise ValueError(f"{result.gate_id} blocks publishing: {', '.join(left) or result.message}")
        used += names
        note = f"operator waiver: {', '.join(names)}"
        results.append(replace(result, status=Status.WARN, message=f"{result.message}; {note}", blocks_publish=False))
    return replace(report, results=results), sorted(used)


def check_part(run_dir: Path, waived: set[str]) -> list[str]:
    """Run the gates on run_dir/master.mp4 and write the report the scheduler reads."""
    run_dir = Path(run_dir).resolve()
    judged, used = apply_waivers(requalify(run_dir, lane="sideplot"), waived)
    path = finalize_qa_report(judged, run_dir)
    data = json.loads(path.read_text(encoding="utf-8"))
    production = next(r for r in judged.results if r.gate_id == "production")
    failed = [n for n in used if not n.startswith("content.")]
    data.update(
        status="READY_FOR_REVIEW",
        master_sha256=production.evidence["sha256"],
        summary={"status": "PASS", "operator_waivers": used},
        production_qa={"passed": not failed, "failures": [{"name": n} for n in failed]},
    )
    path.write_text(json.dumps(data, indent=1), encoding="utf-8")
    return used


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("run_dir", type=Path)
    parser.add_argument("--waive", action="append", default=[])
    args = parser.parse_args(argv)
    try:
        used = check_part(args.run_dir, set(args.waive))
    except ValueError as exc:
        print(exc)
        return 1
    print("ready; waived:", ", ".join(used) or "nothing")
    print(" ".join(f"--waive-gate {n}" for n in used if not n.startswith("content.")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

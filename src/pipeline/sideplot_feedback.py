"""Local, read-only YouTube retention feedback for Sideplot story planning.

Two jobs, both offline:

* :func:`planning_cues` turns the cached curves into evidence-bound planning
  cues, carrying the provenance (sample size, cohort window, snapshot and curve
  dates, caveats) and an explicit confidence level.
* :func:`annotate_plan` records that evidence on a :class:`~pipeline
  .sideplot_planner.ScriptPlan` and adds at most a couple of advisory warnings
  when the plan measurably conflicts with a cue the sample actually supports.

Nothing here rewrites a script, reorders scenes or edits narration: a sample
this small supports a test, not a prescription. Nothing leaves the machine
either, and a missing, stale or disagreeing report degrades to "no analytics"
instead of failing a build.

Run ``python -m pipeline.sideplot_feedback`` to read the current evidence
without building anything. The same command prints provenance-bound, per-video
feedback (``--video-id`` narrows it to one video); that output stays local and
never feeds a model or a plan.
"""

from __future__ import annotations

import argparse
import json
import os
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from backend.youtube_analytics import (
    PLANNING_REPORT_PATH,
    RetentionEvidence,
    VideoFeedback,
    directional_retention_evidence,
    read_report,
    refresh_planning_report,
    retention_evidence,
    video_feedback,
)

#: Mirrors ``backend.sideplot_youtube_schedule.DEFAULT_STATE_PATH``. This reader
#: is strictly read-only and does not import or touch the scheduler.
DEFAULT_SCHEDULE_STATE_PATH = Path.home() / ".sideplot_youtube_schedule_state.json"

#: The spoken hook has to land inside this window; the delivered-video gate
#: uses the same number, so the plan is measured against the render gate.
HOOK_CLIP_SECONDS = 3.0
#: Setup scenes before the first turn/reveal before a mid-video cue applies.
MID_SETUP_SCENES = 3
#: Purposes that count as the turn or later in a Sideplot story arc.
TURN_PURPOSES = frozenset({"turn", "reveal", "payoff"})


@dataclass(frozen=True)
class PlanningCues:
    """What the local retention sample supports saying about this plan."""

    evidence: RetentionEvidence
    warnings: tuple[str, ...] = field(default_factory=tuple)

    @property
    def confidence(self) -> str:
        return self.evidence.confidence

    @property
    def guidance(self) -> str:
        """The printed evidence line; identical to ``planning_guidance()``."""
        return self.evidence.guidance

    @property
    def usable(self) -> bool:
        return self.evidence.usable

    def for_plan(self, plan: Any) -> PlanningCues:
        """The same evidence, with the warnings this particular plan earns.

        Warnings are a pure function of the evidence and the plan, so a caller
        that read the report before the plan existed (the CLI) gets the same
        advice as one that read it afterwards.
        """
        return PlanningCues(evidence=self.evidence, warnings=_plan_warnings(plan, self.evidence))

    def to_dict(self) -> dict[str, Any]:
        return {"evidence": self.evidence.to_dict(), "warnings": list(self.warnings)}


def unavailable(reason: str, *, status: str = "no_report") -> PlanningCues:
    """Cues for "no analytics": nothing is prescribed and nothing is hidden."""
    return PlanningCues(evidence=RetentionEvidence(status=status, reason=reason))


def analytics_block(cues: Any, *, source: str = "") -> dict[str, Any]:
    """A sanitized, self-contained record of what local analytics support.

    Only provenance and advice enter a build report: no video id, video title,
    channel id or network call. ``available`` says whether real curves were
    read; ``usable`` says whether the confidence gate permits an editorial cue;
    ``advisory_only`` makes the non-prescriptive status explicit to reviewers.
    """
    evidence = getattr(cues, "evidence", None)
    if evidence is None or not hasattr(evidence, "to_dict"):
        return {
            "available": False,
            "advisory_only": True,
            "source": source,
            "status": "unavailable",
            "confidence": "none",
            "usable": False,
            "guidance": "",
            "evidence": {},
        }
    payload = evidence.to_dict()
    return {
        "available": payload.get("status") in ("ready", "directional"),
        "directional": payload.get("status") == "directional",
        "advisory_only": True,
        "source": source or payload.get("source", "") or Path(PLANNING_REPORT_PATH).name,
        "source_date": payload.get("as_of", ""),
        "curves_refreshed_at": payload.get("curves_refreshed_at", ""),
        "status": payload.get("status", ""),
        "confidence": payload.get("confidence", "none"),
        "usable": bool(getattr(cues, "usable", False)),
        "guidance": str(getattr(cues, "guidance", "") or ""),
        "evidence": payload,
    }


def record_analytics(cues: Any, output_dir: str | Path, *, source: str = "") -> Path | None:
    """Attach :func:`analytics_block` to an already finished ``build_report.json``.

    This is the backward-compatible fallback for callers holding a report that
    predates the runner's own annotation. Normal runs do not need it:
    ``pipeline.sideplot_runner.run_sideplot`` writes the same block into the
    report it persists, on every call path (CLI, script build and direct API),
    so there is no late or duplicate write. This helper adds one key, never
    overwrites an existing analytics block, and is a no-op when there is no
    build report (for example a dry run). It writes only inside the rendered
    output directory, never in the workspace or cache, so refreshing guidance
    cannot invalidate paid media.
    """
    path = Path(output_dir) / "build_report.json"
    if not path.is_file():
        return None
    try:
        report = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(report, dict) or "analytics" in report:
        return None
    report["analytics"] = analytics_block(cues, source=source)
    temporary = path.with_name(path.name + ".tmp")
    try:
        temporary.write_text(
            json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        os.replace(temporary, path)
    finally:
        if temporary.exists():
            temporary.unlink()
    return path


def _plan_warnings(plan: Any, evidence: RetentionEvidence) -> tuple[str, ...]:
    """Advisory warnings for the places this plan conflicts with a real cue.

    The rule is deliberately narrow: the cue has to be one the sample supports
    (``evidence.usable``) and the plan has to be measurable against it. The
    message names the sample so a reviewer can judge the evidence, not just the
    advice.
    """
    scenes = tuple(getattr(plan, "scenes", ()) or ())
    if evidence.status != "ready" or not evidence.usable or not scenes:
        return ()
    provenance = (
        f"Retention cue ({evidence.sample_size} videos, curves {evidence.curves_refreshed_at}, "
        f"weakest segment {evidence.weakest} for {evidence.agreement:.0%} of them)"
    )
    weakest = evidence.weakest
    if weakest == "10%":
        opening = scenes[0].estimated_duration
        if opening > HOOK_CLIP_SECONDS:
            return (
                f"{provenance}: the opening shot runs {opening:.1f}s, past the {HOOK_CLIP_SECONDS:.1f}s hook window. "
                "Tighten the first line in the next script; the plan is unchanged.",
            )
        return ()
    if weakest == "50%":
        setup = 0
        for scene in scenes:
            if scene.purpose in TURN_PURPOSES:
                break
            setup += 1
        if setup >= MID_SETUP_SCENES:
            return (
                f"{provenance}: {setup} shots run before the first turn. Check that the escalation starts earlier in "
                "the next script; the plan is unchanged.",
            )
        return ()
    closing = scenes[-1]
    if closing.purpose not in TURN_PURPOSES:
        return (
            f"{provenance}: the video ends on a '{closing.purpose}' shot. Land the reveal or its implication on the "
            "final beat in the next script; the plan is unchanged.",
        )
    return ()


def planning_cues(
    report_path: str | Path = PLANNING_REPORT_PATH, *, today=None, plan: Any | None = None
) -> PlanningCues:
    """Read the local curves and, when a plan is given, the warnings they imply."""
    evidence = retention_evidence(report_path, today=today)
    if getattr(evidence, "status", "") == "small_sample":
        # Young channel: fall back to a labelled "directional" read (3+ videos, lower floors).
        directional = directional_retention_evidence(report_path, today=today)
        if directional.status == "directional":
            evidence = directional
    cues = PlanningCues(evidence=evidence)
    return cues.for_plan(plan) if plan is not None else cues


def annotate_plan(
    plan: Any,
    cues: PlanningCues | None = None,
    *,
    report_path: str | Path = PLANNING_REPORT_PATH,
    today=None,
) -> Any:
    """Return a copy of ``plan`` that carries its analytics evidence.

    The evidence block is recorded on ``plan.retention["analytics"]`` so a
    reviewer reading ``plan.json`` or ``research_report.json`` sees the sample
    size, the cohort, the snapshot dates and the caveats next to any advice.
    Advisory warnings are appended; scenes, narration and durations are never
    touched.
    """
    resolved = (cues or planning_cues(report_path, today=today)).for_plan(plan)
    retention: dict[str, Any] = dict(getattr(plan, "retention", None) or {})
    retention["analytics"] = resolved.evidence.to_dict()
    warnings = tuple(getattr(plan, "warnings", ()) or ()) + tuple(resolved.warnings)
    return replace(plan, retention=retention, warnings=warnings)


def per_video_feedback(
    report_path: str | Path = PLANNING_REPORT_PATH,
    *,
    state_file: str | Path | None = None,
    today=None,
    video_id: str | None = None,
) -> tuple[VideoFeedback, ...]:
    """Read the local report and (read-only) schedule state for per-video feedback.

    A missing or malformed report degrades to empty feedback. An absent state
    file means "no schedule record"; a present but unreadable, malformed or
    wrong-shaped state says it is unusable instead of claiming no record
    matches. Nothing is guessed and no file is written. The scheduler is never
    imported or modified.
    """
    report = read_report(report_path)
    if report is None:
        return ()
    path = Path(state_file) if state_file is not None else DEFAULT_SCHEDULE_STATE_PATH
    state = None
    state_problem = ""
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        pass  # no state file is a valid, empty schedule state
    except OSError:
        state_problem = "schedule state file could not be read"
    else:
        try:
            state = json.loads(raw)
        except ValueError:
            state_problem = "schedule state file is not valid JSON"
        else:
            if state is None:
                state_problem = "schedule state is not a JSON object"
    return video_feedback(
        report, state=state, today=today, video_id=video_id, state_problem=state_problem
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--refresh",
        action="store_true",
        help="Refresh up to eight eligible videos (one read-only Analytics request per video).",
    )
    parser.add_argument(
        "--report",
        type=Path,
        default=PLANNING_REPORT_PATH,
        help="Local analytics report to read (default: the standard Sideplot report).",
    )
    parser.add_argument(
        "--video-id",
        help="Limit per-video feedback to this video id (local only; never sent to a model).",
    )
    parser.add_argument(
        "--state-file",
        type=Path,
        default=None,
        help="Read-only Sideplot schedule state JSON used to confirm publication status.",
    )
    args = parser.parse_args(argv)
    if args.refresh:
        try:
            result = refresh_planning_report(args.report)
        except Exception as exc:
            print(f"Retention refresh failed; no report was updated. {exc}")
            return 1
        print(
            f"Refreshed curves for {result['withCurves']}/{result['requested']} selected videos; "
            "the request cap is eight videos."
        )
    cues = planning_cues(args.report)
    print(cues.guidance)

    print("\nPer-video feedback (local analytics only):")
    feedback = per_video_feedback(
        args.report, video_id=args.video_id, state_file=args.state_file
    )
    if not feedback:
        if args.video_id:
            print(f"  Unavailable: no video {args.video_id} in the local report, or no readable report.")
        else:
            print("  Unavailable: no readable local report or no videos in it.")
    else:
        for item in feedback:
            print(item.formatted)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
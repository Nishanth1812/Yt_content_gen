"""Operator entry point for the opt-in agentic editorial workflow.

The legacy pipeline remains the default: with no explicit opt-in this command
only reports a skip and creates no store, scope, model, or file. Opt in with
``SIDEPLOT_MODE=agentic`` or ``--agentic`` to run research -> strategy ->
approved-script handoff through the existing production workflow.
"""

from __future__ import annotations

import argparse
import os
import sys
import uuid
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, TextIO

from intelligence.mode import AGENTIC_MODE, MODE_ENV_VAR, mode_gate
from intelligence.models import ProviderConfigurationError, build_provider_model
from intelligence.services.checkpoints import CheckpointStore
from intelligence.tools.safe import ToolAccessError, ToolScope
from intelligence.workflows.production import (
    ResearchReportError,
    load_source_backed_trend_dossier,
    run_agentic_editorial_production,
)
from pipeline.sideplot_build import sideplot_dirs

_SUCCESS = frozenset({"approved", "skipped"})
_SCOPE_RELATIVE = Path("agentic") / "tools"
_CHECKPOINT_RELATIVE = Path("agentic") / "checkpoints"
_HANDOFF_RELATIVE = Path("agentic") / "handoffs"


def _topic_ledger(path: Path | None = None):
    try:
        from pipeline.topic_ledger import TopicLedger

        return TopicLedger(path)
    except Exception:  # noqa: BLE001 - the ledger is an aid, never a reason to fail the run
        return None


def _active_learnings(lane: str):
    try:
        from intelligence.services.learning import active_learnings

        return tuple(active_learnings(lane))
    except Exception:  # noqa: BLE001
        return ()


def _record_premise(ledger, result: Mapping[str, Any]) -> None:
    """Record the approved premise so the next run's duplicate-premise gate can see it."""
    try:
        approval = result.get("approval_record") or {}
        premise = approval.get("premise") or approval.get("original_angle")
        if premise:
            ledger.record({"id": f"approved-{result.get('production_id')}", "lane": "sideplot",
                           "premise": premise, "status": "generated", "assets": []})
    except Exception:  # noqa: BLE001
        pass


def main(
    argv: Sequence[str] | None = None,
    *,
    environ: Mapping[str, str] | None = None,
    runner: Callable[..., dict[str, Any]] | None = None,
    store_factory: Callable[[Path], Any] | None = None,
    scope_factory: Callable[[Path], Any] | None = None,
    model_factory: Callable[[str], Any] | None = None,
    dirs: Mapping[str, Path] | None = None,
    stdout: TextIO | None = None,
    stderr: TextIO | None = None,
) -> int:
    """Run the production workflow; every dependency is injectable for tests."""
    parser = argparse.ArgumentParser(
        prog="python -m intelligence",
        description=(
            "Run the opt-in Sideplot agentic research -> strategy -> "
            "approved-script handoff. The default legacy mode only reports a skip."
        ),
    )
    parser.add_argument(
        "--run-id",
        default=None,
        help="existing run id; a fresh one is generated when omitted",
    )
    parser.add_argument(
        "--production-id",
        default=None,
        help="production id for the approved-script handoff",
    )
    parser.add_argument(
        "--agentic",
        action="store_true",
        help=f"opt in without exporting {MODE_ENV_VAR}",
    )
    parser.add_argument(
        "--research-report",
        default=None,
        help=(
            "path to an existing sideplot_research_job/v1 report; a source-backed "
            "trend_demand dossier is injected as the research step"
        ),
    )
    args = parser.parse_args(argv)

    out: TextIO = stdout if stdout is not None else sys.stdout
    err: TextIO = stderr if stderr is not None else sys.stderr

    env: Mapping[str, str] | None
    if args.agentic:
        env = dict(os.environ if environ is None else environ)
        env[MODE_ENV_VAR] = AGENTIC_MODE
    else:
        env = environ

    # Gate before any factory, store, scope, model, or path is created.
    if mode_gate(env) != AGENTIC_MODE:
        print(
            f"status=skipped reason=legacy_mode_default run_id={args.run_id or ''}",
            file=out,
        )
        return 0

    if not args.production_id:
        print("ERROR: --production-id is required in agentic mode", file=err)
        return 2

    research_dossier = None
    if args.research_report:
        # Validate and select before any store, scope, model or path is created:
        # a bad report must not reach strategy or script models.
        try:
            research_dossier = load_source_backed_trend_dossier(args.research_report)
        except ResearchReportError as exc:
            print(f"ERROR: research report: {exc}", file=err)
            return 2

    run_id = args.run_id or uuid.uuid4().hex
    layout = dirs if dirs is not None else sideplot_dirs()
    work = Path(layout["work"])
    cache = Path(layout["cache"])

    tools_root = work / _SCOPE_RELATIVE
    tools_root.mkdir(parents=True, exist_ok=True)
    store = (store_factory or CheckpointStore)(cache / _CHECKPOINT_RELATIVE)
    scope = (scope_factory or ToolScope)(tools_root)
    output_root = work / _HANDOFF_RELATIVE

    # Injected dirs (tests, sandboxes) get their own ledger; real runs share the repo-wide one.
    ledger = _topic_ledger(cache / "topic_ledger.json" if dirs is not None else None)
    try:
        result = (runner or run_agentic_editorial_production)(
            run_id=run_id,
            production_id=args.production_id,
            model_factory=model_factory or build_provider_model,
            store=store,
            scope=scope,
            output_root=output_root,
            environ=env,
            research_dossier=research_dossier,
            # Makes the editorial duplicate-premise gate real instead of a no-op.
            prior_premises=tuple(ledger.recent("premise", lane="sideplot", limit=200)) if ledger else (),
            learnings=_active_learnings("sideplot"),
        )
    except ProviderConfigurationError as exc:
        print(f"ERROR: provider configuration: {exc}", file=err)
        return 1
    except ToolAccessError as exc:
        print(f"ERROR: tool scope: {exc}", file=err)
        return 1

    status = str(result.get("status", ""))
    if status == "approved" and ledger is not None:
        _record_premise(ledger, result)
    print(f"status={status} run_id={run_id} production_id={args.production_id}", file=out)
    handoff = result.get("handoff_path")
    if handoff:
        print(f"handoff={handoff}", file=out)
    if status in _SUCCESS:
        reason = result.get("reason")
        if reason:
            print(f"reason={reason}", file=out)
        return 0
    message = (
        result.get("error")
        or result.get("reason")
        or "agentic production did not approve a script"
    )
    print(f"ERROR: {status}: {message}", file=err)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())

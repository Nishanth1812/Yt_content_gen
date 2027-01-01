"""Research-to-approved-script orchestration for the opt-in content workflow."""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from intelligence.contracts import ContentBrief, LearningProposal, ResearchDossier
from intelligence.mode import AGENTIC_MODE, mode_gate
from intelligence.models import ProviderBoundaryError, ProviderConfigurationError, ProviderTransportError
from intelligence.services.budgets import BudgetController, BudgetExceeded
from intelligence.services.editorial import NoViableOpportunity, run_editorial_workflow
from intelligence.services.policy import PolicyViolation
from intelligence.services.tracing import TraceRecorder
from intelligence.tools.safe import ToolAccessError, ToolScope
from intelligence.workflows.foundation import foundation_lease_ttl_seconds, run_foundation_workflow
from intelligence.services.checkpoints import CheckpointCorrupt, CheckpointStore

RESEARCH_REPORT_SCHEMA = "sideplot_research_job/v1"


class ResearchReportError(ValueError):
    """A supplied research report cannot yield a trusted trend-demand dossier."""


def require_source_backed_trend_dossier(dossier: Any) -> ResearchDossier:
    """Return the dossier only when it is a sourced ``trend_demand`` dossier."""
    if not isinstance(dossier, ResearchDossier):
        raise ResearchReportError("research dossier must be a ResearchDossier")
    if dossier.slice != "trend_demand":
        raise ResearchReportError(
            f"expected a trend_demand research dossier, got {dossier.slice!r}"
        )
    if not dossier.sources:
        raise ResearchReportError("trend_demand research dossier has no evidence sources")
    return dossier


def load_source_backed_trend_dossier(path: str | Path) -> ResearchDossier:
    """Load a ``sideplot_research_job/v1`` report and select its sourced dossier.

    The load is entirely offline: no provider, model or tool is involved. Any
    malformed input fails closed with ``ResearchReportError`` so the production
    flow cannot silently fall back to an empty, LLM-only dossier.
    """
    report_path = Path(path).expanduser()
    try:
        payload = json.loads(report_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ResearchReportError(f"cannot read research report: {exc}") from exc
    if not isinstance(payload, dict):
        raise ResearchReportError("research report must be a JSON object")
    if payload.get("schema") != RESEARCH_REPORT_SCHEMA:
        raise ResearchReportError(
            f"unsupported research report schema: {payload.get('schema')!r}"
        )
    raw_dossiers = payload.get("dossiers")
    if not isinstance(raw_dossiers, list):
        raise ResearchReportError("research report dossiers must be a list")
    dossiers: list[ResearchDossier] = []
    for raw in raw_dossiers:
        try:
            dossiers.append(ResearchDossier.model_validate(raw))
        except Exception as exc:
            raise ResearchReportError(
                f"invalid research dossier in report: {type(exc).__name__}"
            ) from exc
    for dossier in dossiers:
        try:
            return require_source_backed_trend_dossier(dossier)
        except ResearchReportError:
            continue
    raise ResearchReportError("research report has no source-backed trend_demand dossier")


def _budget_for_run(
    *,
    run_id: str,
    store: CheckpointStore,
    budgets: BudgetController | None,
) -> BudgetController:
    """Use an explicit controller, otherwise restore the saved production budget.

    CLI resume does not pass a controller, so foundation and editorial must keep
    the checkpointed ceiling and charges. Tests and callers that inject a
    controller keep that object unchanged.
    """
    if budgets is not None:
        return budgets
    snapshot = None
    load = getattr(store, "load", None)
    if callable(load):
        state = load(run_id)
        if state is not None:
            snapshot = getattr(state, "budget_snapshot", None)
    return BudgetController.from_snapshot(snapshot)


def run_agentic_editorial_production(
    *,
    run_id: str,
    production_id: str,
    model_factory: Callable[[str], Any],
    store: CheckpointStore,
    scope: ToolScope,
    output_root: str | Path,
    tracer: TraceRecorder | None = None,
    budgets: BudgetController | None = None,
    environ: Mapping[str, str] | None = None,
    prior_premises: tuple[str, ...] = (),
    learnings: Sequence[LearningProposal] = (),
    research_dossier: ResearchDossier | None = None,
) -> dict[str, Any]:
    """Run the persisted research/strategy stages, then approve and export a script.

    This is opt-in orchestration only. It never renders or publishes. The
    existing FFmpeg pipeline can consume the returned handoff explicitly.
    Caller-supplied, already-computed learnings are forwarded unchanged to the
    strategy step; none are derived from analytics or snapshots here.
    """
    mode = mode_gate(environ)
    if mode != AGENTIC_MODE:
        return {"status": "skipped", "reason": "legacy_mode_default", "run_id": run_id}
    if scope is None:
        raise ToolAccessError("agentic editorial production requires an explicit ToolScope")
    if research_dossier is not None:
        try:
            require_source_backed_trend_dossier(research_dossier)
        except ResearchReportError as exc:
            return {
                "status": "failed_permanent",
                "error": f"invalid research dossier: {exc}",
                "run_id": run_id,
            }

    try:
        budget = _budget_for_run(run_id=run_id, store=store, budgets=budgets)
    except CheckpointCorrupt as exc:
        return {
            "status": "failed",
            "error": f"corrupt checkpoint; refusing to overwrite: {exc}",
            "run_id": run_id,
        }
    foundation = run_foundation_workflow(
        run_id=run_id,
        production_id=production_id,
        model_factory=model_factory,
        store=store,
        tracer=tracer,
        budgets=budget,
        environ=environ,
        scope=scope,
        learnings=learnings,
        research_dossier=research_dossier,
    )
    if foundation.get("status") != "completed":
        return foundation

    state = foundation.get("state")
    if state is None:
        state = store.load(run_id)
    records = getattr(state, "completed_steps", {}) if state is not None else {}
    research_record = records.get("research")
    strategy_record = records.get("strategy")
    if research_record is None or strategy_record is None:
        return {"status": "failed_permanent", "error": "research/strategy checkpoints are incomplete", "run_id": run_id}
    try:
        dossier = ResearchDossier.model_validate(research_record.output)
        brief = ContentBrief.model_validate(strategy_record.output)
    except Exception as exc:
        return {"status": "failed_permanent", "error": f"invalid checkpoint output: {type(exc).__name__}", "run_id": run_id}
    if brief.status == "no_viable_opportunity":
        return {"status": "skipped", "reason": "NO_VIABLE_OPPORTUNITY", "run_id": run_id}

    owner = f"editorial-{uuid.uuid4().hex}"
    if not store.acquire_lease(run_id, owner, ttl_seconds=foundation_lease_ttl_seconds()):
        return {"status": "failed", "error": "active lease held by another worker", "run_id": run_id}
    try:
        model = model_factory("script")
        result = run_editorial_workflow(
            brief,
            dossier,
            model=model,
            scope=scope,
            output_root=output_root,
            prior_premises=prior_premises,
            budgets=budget,
        )
        return {
            "status": result.status,
            "run_id": run_id,
            "production_id": production_id,
            "handoff_path": str(result.handoff_path) if result.handoff_path else None,
            "approval_record": result.approval_record,
            "reason": result.error,
        }
    except BudgetExceeded as exc:
        return {"status": "held_budget", "error": str(exc), "run_id": run_id}
    except PolicyViolation as exc:
        return {"status": "held_policy", "error": str(exc), "run_id": run_id}
    except ProviderBoundaryError as exc:
        return {
            "status": "failed_retryable" if exc.retryable else "failed_permanent",
            "error": str(exc),
            "run_id": run_id,
        }
    except (ProviderConfigurationError, ProviderTransportError) as exc:
        return {"status": "failed_permanent" if isinstance(exc, ProviderConfigurationError) else "failed_retryable", "error": str(exc), "run_id": run_id}
    except Exception as exc:
        return {"status": "failed_permanent", "error": f"{type(exc).__name__}: {exc}", "run_id": run_id}
    finally:
        try:
            store.save_budget(run_id, budget.snapshot())
        finally:
            try:
                store.release_lease(run_id, owner)
            except Exception:
                pass

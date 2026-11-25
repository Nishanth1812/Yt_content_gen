"""Deterministic Agno foundation workflow with typed handoff and resume.

Ordering, persistence, budgets and policy are owned by function steps. Agents are
invoked only from those steps; there is no supervisor and no free agent chat.
Publishing, scheduling and secret tools are not reachable from this module.

Reliability contract: every exception is contained inside a step, bookkeeping
(status, failure count, trace, budget snapshot) is written before the step stops,
and ``completed`` is returned only when the persisted next step is ``done``.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping
from typing import Any

from agno.workflow import Step, StepInput, StepOutput, Workflow

from intelligence.agents.factory import build_agent
from intelligence.agents.registry import get_spec
from intelligence.contracts import ResearchDossier, ResearchRequest, StrategyInput
from intelligence.mode import AGENTIC_MODE, mode_gate
from intelligence.services.budgets import BudgetController, BudgetExceeded
from intelligence.services.checkpoints import (
    DONE,
    STEP_ORDER,
    CheckpointCorrupt,
    CheckpointStore,
)
from intelligence.services.policy import PolicyViolation, validate_agent_output
from intelligence.services.tracing import TraceRecorder
from intelligence.tools.safe import ToolScope
from pipeline.artifacts import content_hash

_OWNER = "foundation-runner"
_FOUNDATION_AGENTS = ("research", "strategy")

# Declared per-agent deadlines bound the lease so a second worker cannot acquire
# mid-run. The margin covers Agno's bounded model retries and backoff.
LEASE_MARGIN_SECONDS = 120
MAX_TRANSIENT_FAILURES = 3

TERMINAL_STATUSES = frozenset(
    {"failed_permanent", "held_policy", "held_budget", "rejected", "cancelled"}
)


def foundation_lease_ttl_seconds() -> int:
    """Lease TTL covering declared step deadlines plus a retry/backoff margin."""
    return (
        sum(get_spec(agent_id).deadline_seconds for agent_id in _FOUNDATION_AGENTS)
        + LEASE_MARGIN_SECONDS
    )


def _context(step_input: StepInput) -> dict[str, Any]:
    data = step_input.additional_data or {}
    if "ctx" not in data:
        raise RuntimeError("foundation workflow requires a run context")
    return data["ctx"]


def _traced(
    tracer: TraceRecorder | None, event: str, ctx: dict[str, Any], **extra: Any
) -> None:
    if tracer is None:
        return
    try:
        tracer.record(
            {
                "event": event,
                "run_id": ctx["run_id"],
                "production_id": ctx["production_id"],
                **extra,
            }
        )
    except Exception:
        # Tracing is best-effort and must never escape a step into Agno's retry.
        pass


def _run_output(run_output: Any) -> tuple[Any, BaseException | None]:
    """Separate a transient Agno provider error from a completed output.

    Agno 3.2.1 returns a ``RunOutput`` with status ERROR and an error string as
    content when a provider call fails (rather than raising). A schema/policy
    violation of a *completed* output is raised later by ``validate_agent_output``.
    """
    status = getattr(run_output, "status", None)
    if status is not None and str(getattr(status, "value", status)).upper() == "ERROR":
        return None, RuntimeError(str(getattr(run_output, "content", "provider error")))
    return getattr(run_output, "content", None), None


def _classify_failure(error: BaseException | None) -> str:
    """Separate permanent contract/policy faults from transient provider faults."""
    if isinstance(error, BudgetExceeded):
        return "held_budget"
    if isinstance(error, (PolicyViolation, CheckpointCorrupt)):
        return "failed_permanent" if isinstance(error, CheckpointCorrupt) else "held_policy"
    text = str(error or "").lower()
    if "expected " in text and " got " in text:
        return "failed_permanent"  # schema/contract mismatch, not transport
    if "schema" in text or "validation" in text:
        return "failed_permanent"
    return "failed_retryable"


def build_foundation_workflow(
    *,
    model_factory: Callable[[str], Any],
    store: CheckpointStore,
    tracer: TraceRecorder | None = None,
    budgets: BudgetController | None = None,
    environ: Mapping[str, str] | None = None,
    scope: ToolScope | None = None,
) -> Workflow:
    """Build the deterministic workflow; legacy mode refuses to build agents."""
    mode = mode_gate(environ)
    if mode != AGENTIC_MODE:
        raise PolicyViolation(
            "foundation workflow requires SIDEPLOT_MODE=agentic; no agent is built in legacy mode"
        )
    budget = budgets or BudgetController()
    trusted_scope = scope or ToolScope.default()

    def _failed(
        ctx: dict[str, Any], step: str, error: BaseException | str, status: str | None = None
    ) -> StepOutput:
        """Persist status/failure count/trace without ever raising."""
        message = str(error)
        resolved = status or _classify_failure(error if isinstance(error, BaseException) else None)
        state = None
        try:
            state = store.load(ctx["run_id"])
        except Exception:
            pass
        if resolved == "failed_retryable" and state is not None:
            if state.failure_count + 1 >= MAX_TRANSIENT_FAILURES:
                resolved = "failed_permanent"
                message = f"retry limit exceeded after {MAX_TRANSIENT_FAILURES} failures: {message}"
        try:
            store.record_failure(ctx["run_id"], resolved, message)
        except Exception:
            pass
        _traced(tracer, "step_failed", ctx, step=step, error=message, status=resolved)
        return StepOutput(content={"error": message}, success=False, error=message, stop=True)

    def _persist_budget(ctx: dict[str, Any]) -> None:
        try:
            store.save_budget(ctx["run_id"], budget.snapshot())
        except Exception:
            pass

    def _active(ctx: dict[str, Any], step: str) -> tuple[bool, Any]:
        try:
            state = store.load(ctx["run_id"])
        except CheckpointCorrupt:
            return False, None
        if state is None or state.status in TERMINAL_STATUSES:
            return False, state
        if state.next_step != step or step in state.completed_steps:
            return False, state
        return True, state

    def _invoke(
        ctx: dict[str, Any], agent_id: str, request: Any
    ) -> tuple[Any, BaseException | None, Any]:
        """Reserve first, call once, and record exactly once in all outcomes."""
        reservation = budget.reserve(agent_id)
        started = time.monotonic()
        error: BaseException | None = None
        output: Any = None
        agent: Any = None
        try:
            agent = build_agent(agent_id, model_factory(agent_id), scope=trusted_scope)
            output, run_error = _run_output(agent.run(request))
            if run_error is not None:
                error = run_error
        except Exception as exc:
            error = exc
        finally:
            budget.record(
                reservation,
                elapsed_seconds=time.monotonic() - started,
                failed=error is not None,
            )
            _persist_budget(ctx)
        return output, error, agent

    def prepare(step_input: StepInput) -> StepOutput:
        ctx = _context(step_input)
        active, state = _active(ctx, "prepare")
        if not active:
            if state is None:
                return _failed(ctx, "prepare", "missing run state", "failed_permanent")
            return StepOutput(content={"skipped": "prepare"})
        store.record_step(
            ctx["run_id"],
            "prepare",
            artifact_id="foundation-prepared",
            artifact_hash=content_hash({"run_id": ctx["run_id"]}),
            output={"prepared": True},
        )
        store.update_status(ctx["run_id"], "researching")
        _traced(tracer, "step_complete", ctx, step="prepare", result="ok")
        return StepOutput(content={"prepared": True})

    def research(step_input: StepInput) -> StepOutput:
        ctx = _context(step_input)
        active, _ = _active(ctx, "research")
        if not active:
            return StepOutput(content={"skipped": "research"})
        if not store.renew_lease(ctx["run_id"], _OWNER, foundation_lease_ttl_seconds()):
            return _failed(ctx, "research", "lease lost before research", "failed_permanent")
        try:
            request = ResearchRequest(
                run_id=ctx["run_id"], slice="trend_demand", capability_refs=ctx.get("capabilities", [])
            )
            output, error, agent = _invoke(ctx, "research", request)
            if error is not None:
                return _failed(ctx, "research", error)
            validate_agent_output("research", output, mode)
            digest = content_hash(output.model_dump())
            store.record_step(
                ctx["run_id"],
                "research",
                artifact_id="research-dossier",
                artifact_hash=digest,
                output=output.model_dump(),
            )
            ctx["artifacts"]["research"] = output
            _traced(
                tracer,
                "step_complete",
                ctx,
                step="research",
                agent_id="research",
                model_profile=getattr(getattr(agent, "model", None), "id", "unknown"),
                instruction_version="v1",
                artifact_refs=["research-dossier"],
                result="ok",
            )
            return StepOutput(content=output)
        except Exception as exc:
            return _failed(ctx, "research", exc)

    def strategy(step_input: StepInput) -> StepOutput:
        ctx = _context(step_input)
        active, state = _active(ctx, "strategy")
        if not active:
            return StepOutput(content={"skipped": "strategy"})
        record = state.completed_steps.get("research")
        if record is None:
            return _failed(ctx, "strategy", "no research artifact", "failed_permanent")
        if not store.renew_lease(ctx["run_id"], _OWNER, foundation_lease_ttl_seconds()):
            return _failed(ctx, "strategy", "lease lost before strategy", "failed_permanent")
        try:
            dossier = ResearchDossier.model_validate(record.output)
            request = StrategyInput(dossier=dossier, capabilities=ctx.get("capabilities_snapshot", {}))
            output, error, agent = _invoke(ctx, "strategy", request)
            if error is not None:
                return _failed(ctx, "strategy", error)
            validate_agent_output("strategy", output, mode)
            digest = content_hash(output.model_dump())
            store.record_step(
                ctx["run_id"],
                "strategy",
                artifact_id="content-brief",
                artifact_hash=digest,
                output=output.model_dump(),
            )
            ctx["artifacts"]["strategy"] = output
            _traced(
                tracer,
                "step_complete",
                ctx,
                step="strategy",
                agent_id="strategy",
                model_profile=getattr(getattr(agent, "model", None), "id", "unknown"),
                instruction_version="v1",
                artifact_refs=["content-brief"],
                result="ok",
            )
            return StepOutput(content=output)
        except Exception as exc:
            return _failed(ctx, "strategy", exc)

    def finalize(step_input: StepInput) -> StepOutput:
        ctx = _context(step_input)
        active, state = _active(ctx, "finalize")
        if not active:
            return StepOutput(content={"skipped": "finalize"})
        record = state.completed_steps.get("strategy")
        digest = record.artifact_hash if record else content_hash(ctx["artifacts"])
        store.record_step(
            ctx["run_id"],
            "finalize",
            artifact_id="foundation-package",
            artifact_hash=digest,
            output={"steps": list(STEP_ORDER)},
        )
        store.update_status(ctx["run_id"], "editorial")
        _traced(tracer, "step_complete", ctx, step="finalize", result="ok")
        return StepOutput(content={"status": "ready_for_editorial"})

    return Workflow(
        id="sideplot-foundation",
        name="sideplot-foundation",
        description="Opt-in typed foundation: prepare, research, strategy, finalize",
        steps=[
            Step(name="prepare", executor=prepare),
            Step(name="research", executor=research),
            Step(name="strategy", executor=strategy),
            Step(name="finalize", executor=finalize),
        ],
        telemetry=False,
    )


def run_foundation_workflow(
    *,
    run_id: str,
    production_id: str,
    model_factory: Callable[[str], Any],
    store: CheckpointStore,
    tracer: TraceRecorder | None = None,
    budgets: BudgetController | None = None,
    environ: Mapping[str, str] | None = None,
    scope: ToolScope | None = None,
) -> dict[str, Any]:
    """Public entry point: legacy default skips every agent and every side effect."""
    mode = mode_gate(environ)
    if mode != AGENTIC_MODE:
        return {"status": "skipped", "reason": "legacy_mode_default", "run_id": run_id}

    try:
        state = store.load(run_id)
    except CheckpointCorrupt as exc:
        return {
            "status": "failed",
            "error": f"corrupt checkpoint; refusing to overwrite: {exc}",
            "run_id": run_id,
        }
    if state is None:
        store.new_state(run_id, production_id, mode=mode)
        state = store.load(run_id)
    controller = budgets or BudgetController.from_snapshot(
        state.budget_snapshot if state else None
    )

    if not store.acquire_lease(run_id, _OWNER, ttl_seconds=foundation_lease_ttl_seconds()):
        return {
            "status": "failed",
            "error": "active lease held by another worker",
            "run_id": run_id,
        }

    ctx: dict[str, Any] = {
        "run_id": run_id,
        "production_id": production_id,
        "artifacts": {},
        "capabilities": [],
        "capabilities_snapshot": {},
    }
    try:
        workflow = build_foundation_workflow(
            model_factory=model_factory,
            store=store,
            tracer=tracer,
            budgets=controller,
            environ=environ,
            scope=scope,
        )
        result = workflow.run(
            input={"run_id": run_id, "production_id": production_id},
            additional_data={"ctx": ctx},
        )
        state = store.load(run_id)
        if state is None:
            return {"status": "failed", "error": "state lost", "run_id": run_id}
        if state.next_step != DONE:
            return {
                "status": "failed",
                "error": state.error or "workflow stopped before completion",
                "run_id": run_id,
                "state": state,
            }
        return {
            "status": "completed",
            "run_id": run_id,
            "artifacts": ctx["artifacts"],
            "state": state,
            "content": result.content,
        }
    except CheckpointCorrupt as exc:
        return {
            "status": "failed",
            "error": f"corrupt checkpoint; refusing to overwrite: {exc}",
            "run_id": run_id,
        }
    except BudgetExceeded as exc:
        return {"status": "failed", "error": f"held_budget: {exc}", "run_id": run_id}
    finally:
        try:
            store.release_lease(run_id, _OWNER)
        except Exception:
            pass

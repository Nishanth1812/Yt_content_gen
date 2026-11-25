"""Deterministic Agno foundation workflow with typed handoff and resume.

Ordering, persistence, budgets and policy are owned by function steps. Agents are
invoked only from those steps; there is no supervisor and no free agent chat.
Publishing, scheduling and secret tools are not reachable from this module.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping
from typing import Any

from agno.workflow import Step, StepInput, StepOutput, Workflow

from intelligence.agents.factory import build_agent
from intelligence.contracts import ResearchDossier, ResearchRequest, StrategyInput
from intelligence.mode import AGENTIC_MODE, mode_gate
from intelligence.services.budgets import BudgetController
from intelligence.services.checkpoints import STEP_ORDER, CheckpointStore
from intelligence.services.policy import validate_agent_output
from intelligence.services.tracing import TraceRecorder
from pipeline.artifacts import content_hash

_OWNER = "foundation-runner"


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
    tracer.record(
        {
            "event": event,
            "run_id": ctx["run_id"],
            "production_id": ctx["production_id"],
            **extra,
        }
    )


def build_foundation_workflow(
    *,
    model_factory: Callable[[str], Any],
    store: CheckpointStore,
    tracer: TraceRecorder | None = None,
    budgets: BudgetController | None = None,
    environ: Mapping[str, str] | None = None,
) -> Workflow:
    """Build the deterministic workflow; mode is checked by the public runner."""
    budget = budgets or BudgetController()
    mode = mode_gate(environ)

    def prepare(step_input: StepInput) -> StepOutput:
        ctx = _context(step_input)
        state = store.load(ctx["run_id"])
        if state is None:
            return StepOutput(
                content={"error": "missing run state"}, success=False, error="missing run state", stop=True
            )
        if state.next_step != "prepare":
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
        state = store.load(ctx["run_id"])
        if state is None or state.next_step != "research" or "research" in state.completed_steps:
            return StepOutput(content={"skipped": "research"})

        started = time.monotonic()
        try:
            request = ResearchRequest(
                run_id=ctx["run_id"], slice="trend_demand", capability_refs=ctx.get("capabilities", [])
            )
            agent = build_agent("research", model_factory("research"))
            output = agent.run(request).content
            validate_agent_output("research", output, AGENTIC_MODE)
            elapsed = time.monotonic() - started
            budget.charge("research", elapsed_seconds=elapsed)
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
                model_profile=agent.model.id,
                instruction_version="v1",
                artifact_refs=["research-dossier"],
                elapsed_seconds=round(elapsed, 3),
                result="ok",
            )
            return StepOutput(content=output)
        except Exception as exc:
            budget.charge("research", elapsed_seconds=time.monotonic() - started, failed=True)
            store.update_status(ctx["run_id"], "failed_retryable", error=str(exc))
            _traced(tracer, "step_failed", ctx, step="research", error=str(exc))
            return StepOutput(content={"error": str(exc)}, success=False, error=str(exc), stop=True)

    def strategy(step_input: StepInput) -> StepOutput:
        ctx = _context(step_input)
        state = store.load(ctx["run_id"])
        if state is None or state.next_step != "strategy" or "strategy" in state.completed_steps:
            return StepOutput(content={"skipped": "strategy"})
        record = state.completed_steps.get("research")
        if record is None:
            return StepOutput(
                content={"error": "no research artifact"}, success=False, error="no research artifact", stop=True
            )

        started = time.monotonic()
        try:
            dossier = ResearchDossier.model_validate(record.output)
            request = StrategyInput(dossier=dossier, capabilities=ctx.get("capabilities_snapshot", {}))
            agent = build_agent("strategy", model_factory("strategy"))
            output = agent.run(request).content
            validate_agent_output("strategy", output, mode)
            elapsed = time.monotonic() - started
            budget.charge("strategy", elapsed_seconds=elapsed)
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
                model_profile=agent.model.id,
                instruction_version="v1",
                artifact_refs=["content-brief"],
                elapsed_seconds=round(elapsed, 3),
                result="ok",
            )
            return StepOutput(content=output)
        except Exception as exc:
            budget.charge("strategy", elapsed_seconds=time.monotonic() - started, failed=True)
            store.update_status(ctx["run_id"], "failed_retryable", error=str(exc))
            _traced(tracer, "step_failed", ctx, step="strategy", error=str(exc))
            return StepOutput(content={"error": str(exc)}, success=False, error=str(exc), stop=True)

    def finalize(step_input: StepInput) -> StepOutput:
        ctx = _context(step_input)
        state = store.load(ctx["run_id"])
        if state is None or state.next_step != "finalize":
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
) -> dict[str, Any]:
    """Public entry point: legacy default skips every agent and every side effect."""
    mode = mode_gate(environ)
    if mode != AGENTIC_MODE:
        return {"status": "skipped", "reason": "legacy_mode_default", "run_id": run_id}

    if store.load(run_id) is None:
        store.new_state(run_id, production_id, mode=mode)
    if not store.acquire_lease(run_id, _OWNER, ttl_seconds=300):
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
            budgets=budgets,
            environ=environ,
        )
        result = workflow.run(
            input={"run_id": run_id, "production_id": production_id},
            additional_data={"ctx": ctx},
        )
        state = store.load(run_id)
        if state is None:
            return {"status": "failed", "error": "state lost", "run_id": run_id}
        if state.status == "failed_retryable":
            return {
                "status": "failed",
                "error": state.error or "step failed",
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
    finally:
        store.release_lease(run_id, _OWNER)

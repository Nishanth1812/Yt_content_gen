"""Phase 1: deterministic Agno Workflow with typed execution, failure and resume."""

import os
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from agno.run.agent import RunErrorEvent
from agno.workflow import Workflow

from intelligence.agents.registry import get_spec
from intelligence.contracts import ContentBrief, LearningProposal, ResearchDossier
from intelligence.models import FakeModel, ProviderConfigurationError
from intelligence.services.budgets import Budget, BudgetController
from intelligence.services.checkpoints import STEP_ORDER, CheckpointStore
from intelligence.services.policy import PolicyViolation
from intelligence.services.tracing import TraceRecorder
from intelligence.tools.safe import ToolAccessError, ToolScope
from intelligence.workflows.foundation import (
    MAX_TRANSIENT_FAILURES,
    _classify_failure,
    _run_output,
    build_foundation_workflow,
    run_foundation_workflow,
)
from intelligence.workflows.production import run_agentic_editorial_production

RESEARCH_PAYLOAD = {"run_id": "r1", "slice": "trend_demand"}

SOURCED_RESEARCH_PAYLOAD = {
    "run_id": "research-run",
    "slice": "trend_demand",
    "sources": [
        {
            "source_id": "src-1",
            "canonical_url": "https://example.com/source",
            "title": "A source",
            "publisher": "Example",
            "fetched_at": "2026-11-26T00:00:00Z",
            "excerpt": "A cited extract",
            "content_hash": "a" * 64,
            "access_method": "read_only_adapter",
            "reliability": "high",
        }
    ],
    "opportunities": [
        {"opportunity_id": "o1", "premise": "A sourced signal", "source_ids": ["src-1"]}
    ],
}

STRATEGY_PAYLOAD = {
    "production_id": "p1",
    "opportunity_id": "o1",
    "format_id": "explainer",
    "premise": "A testable premise",
    "original_angle": "An original angle",
    "audience_intent": "curiosity",
    "payoff": "A clear reveal",
    "experiment_id": "exp-1",
    "target_duration_ms": 30000,
    "evidence_ids": [],
    "budget_units": 1,
}

VALID_OUTPUTS = {
    "research": ResearchDossier(**RESEARCH_PAYLOAD),
    "strategy": ContentBrief(**STRATEGY_PAYLOAD),
}


def proposal(proposal_id="learn-1", *, expiry="2999-01-01T00:00:00Z", status="proposed"):
    return LearningProposal(
        proposal_id=proposal_id,
        evidence_ids=["v1", "v2"],
        cohort_size=2,
        hypothesis="Descriptive only, not causal.",
        confidence=0.9,
        scope="experiment=hook-test",
        expiry=expiry,
        status=status,
    )


class _StubRunOutput:
    """The slice of Agno's RunOutput the workflow reads, without a provider."""

    def __init__(self, content, tools=None, status=None, events=None):
        self.content = content
        self.tools = tools or []
        self.status = status
        self.events = events or []


class _StubAgent:
    def __init__(self, model, output):
        self.model = model
        self.output = output
        self.calls = 0

    def run(self, request):
        self.calls += 1
        return self.output


class _CapturingAgent(_StubAgent):
    """Stub agent that records the typed request handed to it."""

    def __init__(self, model, output):
        super().__init__(model, output)
        self.requests = []

    def run(self, request):
        self.requests.append(request)
        return super().run(request)


class _FakeClock:
    def __init__(self) -> None:
        self.now = datetime(2026, 1, 1, tzinfo=timezone.utc)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += timedelta(seconds=seconds)


class FoundationWorkflowTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.store = CheckpointStore(self.root)
        self.tracer = TraceRecorder(self.root / "trace.jsonl")
        self.environ = {"SIDEPLOT_MODE": "agentic"}
        self.scope = ToolScope(self.root / "workspace")

    def tearDown(self):
        self.tmp.cleanup()

    def _run(
        self,
        models,
        environ=None,
        run_id="r1",
        budgets=None,
        scope=None,
        learnings=(),
        research_dossier=None,
    ):
        return run_foundation_workflow(
            run_id=run_id,
            production_id="p1",
            model_factory=lambda agent_id: models[agent_id],
            store=self.store,
            tracer=self.tracer,
            environ=self.environ if environ is None else environ,
            budgets=budgets,
            scope=self.scope if scope is None else scope,
            learnings=learnings,
            research_dossier=research_dossier,
        )

    def _run_capturing_requests(self, learnings=()):
        agents = {}

        def fake_build(agent_id, model, **kwargs):
            agents[agent_id] = _CapturingAgent(model, _StubRunOutput(VALID_OUTPUTS[agent_id]))
            return agents[agent_id]

        with patch("intelligence.workflows.foundation.build_agent", side_effect=fake_build):
            result = self._run(
                {"research": FakeModel({}), "strategy": FakeModel({})}, learnings=learnings
            )
        return result, agents

    def _run_with_error_event(self, error_type, message="provider failure"):
        """Drive the real entry point with an offline Agno ERROR event.

        Agno 3.2.1 catches model exceptions and returns ``status=ERROR`` with a
        ``RunErrorEvent`` whose ``error_type`` carries the original failure class.
        The workflow must recover that typed cause instead of guessing.
        """

        def fake_build(agent_id, model, **kwargs):
            output = _StubRunOutput(
                content=message,
                status="ERROR",
                events=[
                    RunErrorEvent(
                        content=message, error_type=error_type, error_id=error_type
                    )
                ],
            )
            return _StubAgent(model, output)

        with patch("intelligence.workflows.foundation.build_agent", side_effect=fake_build):
            return self._run(
                {
                    "research": FakeModel(RESEARCH_PAYLOAD),
                    "strategy": FakeModel(STRATEGY_PAYLOAD),
                }
            )

    def test_workflow_is_a_deterministic_agno_workflow(self):
        from intelligence.workflows.foundation import build_foundation_workflow

        models = {
            "research": FakeModel(RESEARCH_PAYLOAD),
            "strategy": FakeModel(STRATEGY_PAYLOAD),
        }
        workflow = build_foundation_workflow(
            model_factory=lambda agent_id: models[agent_id],
            store=self.store,
            tracer=self.tracer,
            environ=self.environ,
            scope=self.scope,
        )
        self.assertIsInstance(workflow, Workflow)
        self.assertEqual(len(workflow.steps), len(STEP_ORDER))

    def test_typed_execution_against_fake_providers(self):
        models = {
            "research": FakeModel(RESEARCH_PAYLOAD),
            "strategy": FakeModel(STRATEGY_PAYLOAD),
        }
        result = self._run(models)
        self.assertEqual(result["status"], "completed")
        artifacts = result["artifacts"]
        self.assertIsInstance(artifacts["research"], ResearchDossier)
        self.assertIsInstance(artifacts["strategy"], ContentBrief)
        self.assertEqual(models["research"].calls, 1)
        self.assertEqual(models["strategy"].calls, 1)
        self.assertEqual(result["state"].next_step, "done")

    def test_caller_supplied_learnings_reach_the_strategy_request(self):
        active = proposal()
        result, agents = self._run_capturing_requests(learnings=(active,))
        self.assertEqual(result["status"], "completed")
        self.assertEqual(agents["strategy"].requests[0].learnings, [active.model_dump()])

    def test_omitted_learnings_keep_the_strategy_request_empty(self):
        result, agents = self._run_capturing_requests()
        self.assertEqual(result["status"], "completed")
        self.assertEqual(agents["strategy"].requests[0].learnings, [])

    def test_expired_and_retired_learnings_are_not_forwarded(self):
        active = proposal()
        result, agents = self._run_capturing_requests(
            learnings=(
                active,
                proposal("learn-expired", expiry="2000-01-01T00:00:00Z"),
                proposal("learn-retired", status="retired"),
            )
        )
        self.assertEqual(result["status"], "completed")
        self.assertEqual(agents["strategy"].requests[0].learnings, [active.model_dump()])

    def test_legacy_default_skips_every_agent(self):
        models = {
            "research": FakeModel(RESEARCH_PAYLOAD),
            "strategy": FakeModel(STRATEGY_PAYLOAD),
        }
        result = self._run(models, environ={"SIDEPLOT_MODE": "legacy"})
        self.assertEqual(result["status"], "skipped")
        self.assertEqual(result["reason"], "legacy_mode_default")
        self.assertEqual(models["research"].calls, 0)
        self.assertEqual(models["strategy"].calls, 0)

    def test_legacy_default_skips_even_with_caller_supplied_learnings(self):
        models = {
            "research": FakeModel(RESEARCH_PAYLOAD),
            "strategy": FakeModel(STRATEGY_PAYLOAD),
        }
        result = self._run(
            models, environ={"SIDEPLOT_MODE": "legacy"}, learnings=(proposal(),)
        )
        self.assertEqual(result["status"], "skipped")
        self.assertEqual(result["reason"], "legacy_mode_default")
        self.assertEqual(models["research"].calls, 0)
        self.assertEqual(models["strategy"].calls, 0)
        self.assertIsNone(self.store.load("r1"))

    def test_bounded_failure_then_resume_from_checkpoint(self):
        first = {
            "research": FakeModel(RESEARCH_PAYLOAD),
            "strategy": FakeModel(STRATEGY_PAYLOAD, fail=True),
        }
        failed = self._run(first)
        self.assertEqual(failed["status"], "failed")
        state = self.store.load("r1")
        self.assertEqual(state.next_step, "strategy")
        self.assertIn("research", state.completed_steps)

        # A real workflow object is rebuilt on resume; the research model must
        # not be invoked again because its step is checkpointed.
        second = {
            "research": FakeModel(RESEARCH_PAYLOAD, fail=True),
            "strategy": FakeModel(STRATEGY_PAYLOAD),
        }
        resumed = self._run(second)
        self.assertEqual(resumed["status"], "completed")
        self.assertEqual(second["research"].calls, 0)
        self.assertEqual(second["strategy"].calls, 1)
        self.assertEqual(self.store.load("r1").next_step, "done")

    def test_resume_rejects_a_second_live_worker(self):
        models = {
            "research": FakeModel(RESEARCH_PAYLOAD),
            "strategy": FakeModel(STRATEGY_PAYLOAD),
        }
        self.store.new_state("r1", "p1", mode="agentic")
        self.assertTrue(self.store.acquire_lease("r1", "worker-a", ttl_seconds=60))
        result = self._run(models)
        self.assertEqual(result["status"], "failed")
        self.assertIn("lease", result["error"].lower())

    def test_direct_builder_refuses_legacy_without_constructing_an_agent(self):
        factory_calls = []

        def factory(agent_id):
            factory_calls.append(agent_id)
            return FakeModel(RESEARCH_PAYLOAD)

        with self.assertRaises(PolicyViolation):
            build_foundation_workflow(
                model_factory=factory,
                store=self.store,
                environ={"SIDEPLOT_MODE": "legacy"},
            )
        self.assertEqual(factory_calls, [])
        # Opt-in still builds the four deterministic steps.
        workflow = build_foundation_workflow(
            model_factory=factory,
            store=self.store,
            environ=self.environ,
            scope=self.scope,
        )
        self.assertEqual(len(workflow.steps), 4)

    def test_agentic_mode_requires_an_explicit_scope_even_with_an_injected_environ(self):
        def factory(agent_id):
            raise AssertionError("no model may be built without a scope")

        for label, environ in (
            ("injected", self.environ),
            ("process", {**os.environ, "SIDEPLOT_MODE": "agentic"}),
        ):
            with self.subTest(environ=label):
                with self.assertRaises(ToolAccessError):
                    build_foundation_workflow(
                        model_factory=factory,
                        store=self.store,
                        environ=environ,
                    )
                with self.assertRaises(ToolAccessError):
                    run_foundation_workflow(
                        run_id="r1",
                        production_id="p1",
                        model_factory=factory,
                        store=self.store,
                        environ=environ,
                    )
        self.assertIsNone(self.store.load("r1"))

    def test_legacy_default_still_skips_without_a_scope(self):
        result = run_foundation_workflow(
            run_id="r1",
            production_id="p1",
            model_factory=lambda agent_id: FakeModel(RESEARCH_PAYLOAD),
            store=self.store,
            environ={"SIDEPLOT_MODE": "legacy"},
        )
        self.assertEqual(result["status"], "skipped")
        self.assertIsNone(self.store.load("r1"))

    def test_exhausted_budget_makes_no_extra_call_and_never_reports_completed(self):
        models = {
            "research": FakeModel(RESEARCH_PAYLOAD),
            "strategy": FakeModel(STRATEGY_PAYLOAD),
        }
        controller = BudgetController(Budget(max_charges=1))
        result = self._run(models, budgets=controller)
        self.assertNotEqual(result["status"], "completed")
        self.assertEqual(models["research"].calls, 1)
        self.assertEqual(models["strategy"].calls, 0)
        state = self.store.load("r1")
        self.assertEqual(state.status, "held_budget")
        self.assertEqual(state.next_step, "strategy")
        self.assertEqual(state.budget_snapshot["charges"], 1)
        events = [
            line
            for line in (self.root / "trace.jsonl").read_text(encoding="utf-8").splitlines()
            if "step_failed" in line
        ]
        self.assertTrue(events)
        self.assertIn("held_budget", events[-1])

    def test_budget_ceiling_is_persisted_across_resume(self):
        first = {
            "research": FakeModel(RESEARCH_PAYLOAD),
            "strategy": FakeModel(STRATEGY_PAYLOAD, fail=True),
        }
        controller = BudgetController(Budget(max_charges=2))
        self.assertEqual(self._run(first, budgets=controller)["status"], "failed")

        second = {
            "research": FakeModel(RESEARCH_PAYLOAD),
            "strategy": FakeModel(STRATEGY_PAYLOAD),
        }
        # No controller supplied: the snapshot must restore the original ceiling.
        result = self._run(second)
        self.assertEqual(result["status"], "failed")
        self.assertEqual(self.store.load("r1").status, "held_budget")
        self.assertEqual(second["research"].calls, 0)
        self.assertEqual(second["strategy"].calls, 0)

    def test_policy_invalid_output_is_permanent_and_resume_cannot_retry_it(self):
        models = {
            "research": FakeModel(RESEARCH_PAYLOAD),
            "strategy": FakeModel(STRATEGY_PAYLOAD),
        }
        with patch(
            "intelligence.workflows.foundation.validate_agent_output",
            side_effect=PolicyViolation("bad schema"),
        ):
            result = self._run(models)
        self.assertEqual(result["status"], "failed")
        state = self.store.load("r1")
        self.assertEqual(state.status, "held_policy")
        self.assertEqual(state.failure_count, 1)

        retry = {
            "research": FakeModel(RESEARCH_PAYLOAD),
            "strategy": FakeModel(STRATEGY_PAYLOAD),
        }
        self.assertEqual(self._run(retry)["status"], "failed")
        self.assertEqual(retry["research"].calls, 0)
        self.assertEqual(self.store.load("r1").failure_count, 1)

    def test_transient_failures_are_bounded_across_resumes(self):
        for _ in range(MAX_TRANSIENT_FAILURES):
            failed = self._run(
                {
                    "research": FakeModel(RESEARCH_PAYLOAD),
                    "strategy": FakeModel(STRATEGY_PAYLOAD, fail=True),
                }
            )
            self.assertEqual(failed["status"], "failed")
        state = self.store.load("r1")
        self.assertEqual(state.failure_count, MAX_TRANSIENT_FAILURES)
        self.assertEqual(state.status, "failed_permanent")

        final = {
            "research": FakeModel(RESEARCH_PAYLOAD),
            "strategy": FakeModel(STRATEGY_PAYLOAD),
        }
        self.assertEqual(self._run(final)["status"], "failed")
        self.assertEqual(final["research"].calls, 0)
        self.assertEqual(final["strategy"].calls, 0)

    def test_corrupt_checkpoint_fails_closed_without_overwriting_or_calling(self):
        models = {
            "research": FakeModel(RESEARCH_PAYLOAD),
            "strategy": FakeModel(STRATEGY_PAYLOAD),
        }
        self.store.new_state("r1", "p1", mode="agentic")
        path = self.root / "r1" / "state.json"
        path.write_text('{"run_id": "r1", "tr', encoding="utf-8")
        original = path.read_bytes()
        result = self._run(models)
        self.assertNotEqual(result["status"], "completed")
        self.assertIn("corrupt", result["error"].lower())
        self.assertEqual(path.read_bytes(), original)
        self.assertEqual(models["research"].calls, 0)
        self.assertEqual(models["strategy"].calls, 0)

    def test_declared_deadline_is_bound_to_the_model_transport_and_closed_after(self):
        class Transport:
            def __init__(self):
                self.timeout = None
                self.max_retries = 9
                self.http_client = None
                self.id = "stub/transport"

        captured = []

        def fake_build(agent_id, model, **kwargs):
            captured.append((agent_id, model))
            return _StubAgent(model, _StubRunOutput(VALID_OUTPUTS[agent_id]))

        with patch("intelligence.workflows.foundation.build_agent", side_effect=fake_build):
            result = self._run({"research": Transport(), "strategy": Transport()})

        self.assertEqual(result["status"], "completed")
        research_model = captured[0][1]
        self.assertEqual(research_model.timeout, get_spec("research").deadline_seconds)
        self.assertEqual(research_model.max_retries, 0)
        self.assertIsNotNone(research_model.http_client)
        self.assertTrue(research_model.http_client.is_closed)

    def test_tool_calls_reported_by_the_run_charge_the_shared_budget(self):
        tools = [object() for _ in range(5)]

        def fake_build(agent_id, model, **kwargs):
            reported = tools if agent_id == "research" else []
            return _StubAgent(model, _StubRunOutput(VALID_OUTPUTS[agent_id], tools=reported))

        controller = BudgetController(Budget(max_tool_calls=3, max_charges=10))
        with patch("intelligence.workflows.foundation.build_agent", side_effect=fake_build):
            result = self._run(
                {"research": FakeModel({}), "strategy": FakeModel({})},
                budgets=controller,
            )

        self.assertNotEqual(result["status"], "completed")
        state = self.store.load("r1")
        self.assertEqual(state.status, "held_budget")
        self.assertEqual(state.next_step, "strategy")
        self.assertEqual(state.budget_snapshot["tool_calls"], 5)
        self.assertEqual(state.budget_snapshot["charges"], 1)

    def test_long_call_inside_the_deadline_keeps_the_lease_from_a_second_worker(self):
        store = self.store
        clock = _FakeClock()
        deadline = get_spec("research").deadline_seconds
        probes = []

        class LongCallingModel(FakeModel):
            def invoke(self, **kwargs):
                # Consume almost the whole enforced deadline, then probe whether a
                # second worker could duplicate this billed call.
                clock.advance(deadline - 1)
                probes.append(store.acquire_lease("r1", "worker-b", ttl_seconds=60))
                return super().invoke(**kwargs)

        with patch("intelligence.services.checkpoints._now", clock):
            result = self._run(
                {
                    "research": LongCallingModel(RESEARCH_PAYLOAD),
                    "strategy": FakeModel(STRATEGY_PAYLOAD),
                }
            )

        self.assertEqual(result["status"], "completed")
        self.assertEqual(probes, [False])

    def test_transport_configuration_failure_is_permanent_and_never_retried(self):
        def factory(agent_id):
            raise ProviderConfigurationError(f"no transport for {agent_id}")

        result = run_foundation_workflow(
            run_id="r1",
            production_id="p1",
            model_factory=factory,
            store=self.store,
            tracer=self.tracer,
            environ=self.environ,
            scope=self.scope,
        )
        self.assertEqual(result["status"], "failed")
        state = self.store.load("r1")
        self.assertEqual(state.status, "failed_permanent")
        self.assertEqual(state.failure_count, 1)

    def test_trace_redaction_masks_prefixed_credential_keys_and_values(self):
        self.tracer.record(
            {
                "event": "step_failed",
                "run_id": "r1",
                "production_id": "p1",
                "OPENROUTER_API_KEY": "sk-or-v1-abcdefghijklmnop",
                "FLASK_SECRET_KEY": "flask-secret-value",
                "detail": (
                    "OPENROUTER_API_KEY=sk-or-v1-abcdefghijklmnop "
                    "FLASK_SECRET_KEY=flask-secret-value"
                ),
                "note": "gsk_abcdefghijklmnopqrstuvwx",
            }
        )
        line = (self.root / "trace.jsonl").read_text(encoding="utf-8")
        for secret in (
            "sk-or-v1-abcdefghijklmnop",
            "flask-secret-value",
            "gsk_abcdefghijklmnopqrstuvwx",
        ):
            self.assertNotIn(secret, line)
        self.assertIn("step_failed", line)

    def test_two_entry_point_callers_cannot_both_acquire_the_same_lease(self):
        """A hardcoded owner let a second worker re-acquire the first one's lease."""
        started = threading.Event()
        release = threading.Event()
        research_calls = []

        class BlockingModel(FakeModel):
            def invoke(self, **kwargs):
                research_calls.append("a")
                started.set()
                if not release.wait(timeout=10):
                    raise AssertionError("release gate was never opened")
                return super().invoke(**kwargs)

        def caller_a():
            return self._run(
                {
                    "research": BlockingModel(RESEARCH_PAYLOAD),
                    "strategy": FakeModel(STRATEGY_PAYLOAD),
                }
            )

        results = {}
        worker = threading.Thread(target=lambda: results.update(a=caller_a()))
        worker.start()
        self.assertTrue(started.wait(timeout=10), "caller A never reached research")
        try:
            # Caller B enters the production entry point while A holds the lease.
            results["b"] = self._run(
                {
                    "research": FakeModel(RESEARCH_PAYLOAD),
                    "strategy": FakeModel(STRATEGY_PAYLOAD),
                }
            )
        finally:
            release.set()
            worker.join(timeout=10)

        self.assertFalse(worker.is_alive())
        self.assertEqual(results["a"]["status"], "completed")
        self.assertEqual(results["b"]["status"], "failed")
        self.assertIn("lease", results["b"]["error"].lower())
        self.assertEqual(research_calls, ["a"])  # B never billed a duplicate call

    def test_agno_auth_error_event_is_permanent_and_never_retried(self):
        result = self._run_with_error_event("model_authentication_error", "invalid key")
        self.assertEqual(result["status"], "failed")
        state = self.store.load("r1")
        self.assertEqual(state.status, "failed_permanent")
        self.assertEqual(state.failure_count, 1)

        retry = {
            "research": FakeModel(RESEARCH_PAYLOAD),
            "strategy": FakeModel(STRATEGY_PAYLOAD),
        }
        self.assertEqual(self._run(retry)["status"], "failed")
        self.assertEqual(retry["research"].calls, 0)

    def test_agno_config_error_event_is_permanent(self):
        result = self._run_with_error_event(
            "ProviderConfigurationError", "OPENROUTER_API_KEY is not set"
        )
        self.assertEqual(result["status"], "failed")
        self.assertEqual(self.store.load("r1").status, "failed_permanent")

    def test_agno_context_error_event_is_permanent(self):
        result = self._run_with_error_event(
            "context_window_exceeded_error", "context window exceeded"
        )
        self.assertEqual(result["status"], "failed")
        self.assertEqual(self.store.load("r1").status, "failed_permanent")

    def test_agno_transport_error_event_is_retryable_and_bounded(self):
        result = self._run_with_error_event("providertransporterror", "connection reset")
        self.assertEqual(result["status"], "failed")
        state = self.store.load("r1")
        self.assertEqual(state.status, "failed_retryable")
        self.assertEqual(state.failure_count, 1)

    def test_unknown_agno_error_event_fails_closed(self):
        result = self._run_with_error_event("unrecognised_fault", "mystery provider fault")
        self.assertEqual(result["status"], "failed")
        self.assertEqual(self.store.load("r1").status, "failed_permanent")

    def test_untyped_agno_error_fails_closed_without_retry(self):
        _, error = _run_output(
            _StubRunOutput(content="untyped Agno error", status="ERROR")
        )
        self.assertEqual(_classify_failure(error), "failed_permanent")

    def test_injected_dossier_is_persisted_without_calling_the_research_agent(self):
        injected = ResearchDossier(**SOURCED_RESEARCH_PAYLOAD)
        result = self._run(
            {
                "research": FakeModel(RESEARCH_PAYLOAD, fail=True),
                "strategy": FakeModel(STRATEGY_PAYLOAD),
            },
            research_dossier=injected,
        )
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["artifacts"]["research"], injected)
        state = self.store.load("r1")
        self.assertEqual(state.next_step, "done")
        self.assertEqual(state.completed_steps["research"].output, injected.model_dump())

    def test_injected_dossier_survives_resume_without_repeating_research(self):
        injected = ResearchDossier(**SOURCED_RESEARCH_PAYLOAD)
        first = {
            "research": FakeModel(RESEARCH_PAYLOAD),
            "strategy": FakeModel(STRATEGY_PAYLOAD, fail=True),
        }
        self.assertNotEqual(self._run(first, research_dossier=injected)["status"], "completed")
        self.assertEqual(first["research"].calls, 0)

        second = {
            "research": FakeModel(RESEARCH_PAYLOAD, fail=True),
            "strategy": FakeModel(STRATEGY_PAYLOAD),
        }
        result = self._run(second)
        self.assertEqual(result["status"], "completed")
        self.assertEqual(second["research"].calls, 0)
        self.assertEqual(second["strategy"].calls, 1)
        self.assertEqual(
            self.store.load("r1").completed_steps["research"].output,
            injected.model_dump(),
        )

    def test_strategy_production_id_comes_from_the_caller_not_the_model(self):
        model_brief = {**STRATEGY_PAYLOAD, "production_id": "model-chosen-id"}
        result = self._run(
            {
                "research": FakeModel(RESEARCH_PAYLOAD),
                "strategy": FakeModel(model_brief),
            }
        )
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["artifacts"]["strategy"].production_id, "p1")
        checkpoint = self.store.load("r1").completed_steps["strategy"].output
        self.assertEqual(checkpoint["production_id"], "p1")

    def test_editorial_handoff_uses_the_callers_production_id_not_the_models(self):
        model_brief = {**STRATEGY_PAYLOAD, "production_id": "model-chosen-id"}
        models = {
            "research": FakeModel(RESEARCH_PAYLOAD),
            "strategy": FakeModel(model_brief),
            "script": FakeModel({}),
        }
        editorial_result = SimpleNamespace(
            status="approved", handoff_path=None, approval_record={}, error=None
        )
        with tempfile.TemporaryDirectory() as folder, patch(
            "intelligence.workflows.production.run_editorial_workflow",
            return_value=editorial_result,
        ) as editorial:
            result = run_agentic_editorial_production(
                run_id="r1",
                production_id="p1",
                model_factory=lambda agent_id: models[agent_id],
                store=self.store,
                scope=self.scope,
                output_root=Path(folder) / "handoff",
                environ=self.environ,
            )

        self.assertEqual(result["status"], "approved")
        self.assertEqual(result["production_id"], "p1")
        editorial.assert_called_once()
        self.assertEqual(editorial.call_args.args[0].production_id, "p1")
        self.assertEqual(
            self.store.load("r1").completed_steps["strategy"].output["production_id"],
            "p1",
        )


if __name__ == "__main__":
    unittest.main()

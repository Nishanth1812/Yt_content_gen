"""Phase 1: deterministic Agno Workflow with typed execution, failure and resume."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agno.workflow import Workflow

from intelligence.contracts import ContentBrief, ResearchDossier
from intelligence.models import FakeModel
from intelligence.services.budgets import Budget, BudgetController
from intelligence.services.checkpoints import STEP_ORDER, CheckpointStore
from intelligence.services.policy import PolicyViolation
from intelligence.services.tracing import TraceRecorder
from intelligence.workflows.foundation import (
    MAX_TRANSIENT_FAILURES,
    build_foundation_workflow,
    run_foundation_workflow,
)

RESEARCH_PAYLOAD = {"run_id": "r1", "slice": "trend_demand"}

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


class FoundationWorkflowTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.store = CheckpointStore(self.root)
        self.tracer = TraceRecorder(self.root / "trace.jsonl")
        self.environ = {"SIDEPLOT_MODE": "agentic"}

    def tearDown(self):
        self.tmp.cleanup()

    def _run(self, models, environ=None, run_id="r1", budgets=None):
        return run_foundation_workflow(
            run_id=run_id,
            production_id="p1",
            model_factory=lambda agent_id: models[agent_id],
            store=self.store,
            tracer=self.tracer,
            environ=self.environ if environ is None else environ,
            budgets=budgets,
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
        )
        self.assertEqual(len(workflow.steps), 4)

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


if __name__ == "__main__":
    unittest.main()

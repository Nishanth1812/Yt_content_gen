"""Phase 1: deterministic Agno Workflow with typed execution, failure and resume."""

import tempfile
import unittest
from pathlib import Path

from agno.workflow import Workflow

from intelligence.contracts import ContentBrief, ResearchDossier
from intelligence.models import FakeModel
from intelligence.services.checkpoints import STEP_ORDER, CheckpointStore
from intelligence.services.tracing import TraceRecorder
from intelligence.workflows.foundation import run_foundation_workflow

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

    def _run(self, models, environ=None, run_id="r1"):
        return run_foundation_workflow(
            run_id=run_id,
            production_id="p1",
            model_factory=lambda agent_id: models[agent_id],
            store=self.store,
            tracer=self.tracer,
            environ=self.environ if environ is None else environ,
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


if __name__ == "__main__":
    unittest.main()

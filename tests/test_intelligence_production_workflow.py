import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from intelligence.contracts import (
    Claim,
    ContentBrief,
    EvidenceSource,
    HookVariant,
    LearningProposal,
    ResearchDossier,
    VideoScript,
)
from intelligence.services.budgets import Budget, BudgetController
from intelligence.services.editorial import EditorialResult
from intelligence.tools.safe import ToolScope
from intelligence.workflows.production import (
    ResearchReportError,
    load_source_backed_trend_dossier,
    run_agentic_editorial_production,
)


def evidence():
    return EvidenceSource(
        source_id="src-1", canonical_url="https://example.com/source",
        title="Source", publisher="Example", fetched_at="2026-11-26T00:00:00Z",
        excerpt="A cited extract", content_hash="a" * 64,
        access_method="approved_fetch", reliability="high",
    )


def dossier():
    return ResearchDossier(
        run_id="run-1", slice="trend_demand", sources=[evidence()],
        claims=[Claim(claim_id="claim-1", statement="A sourced claim", source_ids=["src-1"], status="supported", materiality="low")],
        opportunities=[{"opportunity_id": "opp-1", "premise": "A signal from tomorrow", "source_ids": ["src-1"]}],
    )


def brief():
    return ContentBrief(
        production_id="prod-1", opportunity_id="opp-1", format_id="fiction",
        premise="A signal from tomorrow", original_angle="The device receives its own future call",
        audience_intent="curiosity", payoff="The message is sent by its future listener",
        experiment_id="exp-1", target_duration_ms=25000, evidence_ids=["src-1"],
    )


class ProductionWorkflowTest(unittest.TestCase):
    def test_foundation_artifacts_flow_into_script_handoff_and_shared_budget(self):
        data = dossier()
        selected = brief()
        state = SimpleNamespace(
            completed_steps={
                "research": SimpleNamespace(output=data.model_dump()),
                "strategy": SimpleNamespace(output=selected.model_dump()),
            },
            budget_snapshot=None,
        )

        class Store:
            def __init__(self):
                self.calls = []

            def acquire_lease(self, run_id, owner, ttl_seconds):
                self.calls.append(("acquire", run_id, owner, ttl_seconds))
                return True

            def release_lease(self, run_id, owner):
                self.calls.append(("release", run_id, owner))

            def save_budget(self, run_id, snapshot):
                self.calls.append(("budget", run_id, snapshot["charges"]))

        store = Store()
        budgets = BudgetController(Budget(max_charges=5))
        script = VideoScript(
            script_id="s1", version="v001",
            hook_variants=[
                HookVariant(hook_id="h1", mechanism="curiosity", opening_line="A hook"),
                HookVariant(hook_id="h2", mechanism="tension", opening_line="Another hook"),
                HookVariant(hook_id="h3", mechanism="surprise", opening_line="Final hook"),
            ],
            selected_hook_id="h1",
            beats=[], full_narration="approved", duration_ms=20000,
        )
        expected = EditorialResult("approved", selected, data, script, handoff_path=Path("handoff/script.txt"))
        with tempfile.TemporaryDirectory() as folder, \
                patch("intelligence.workflows.production.run_foundation_workflow", return_value={"status": "completed", "state": state}) as foundation, \
                patch("intelligence.workflows.production.run_editorial_workflow", return_value=expected) as editorial:
            scope = ToolScope(Path(folder) / "scope")
            result = run_agentic_editorial_production(
                run_id="run-1", production_id="prod-1", model_factory=lambda agent_id: object(),
                store=store, scope=scope, output_root=Path(folder) / "handoff",
                budgets=budgets, environ={"SIDEPLOT_MODE": "agentic"},
            )

        self.assertEqual(result["status"], "approved")
        foundation.assert_called_once()
        self.assertIsNone(foundation.call_args.kwargs["research_dossier"])
        self.assertEqual(editorial.call_args.args[:2], (selected, data))
        self.assertIs(editorial.call_args.kwargs["budgets"], budgets)
        self.assertEqual([call[0] for call in store.calls], ["acquire", "budget", "release"])

    def test_resume_without_controller_restores_saved_budget_for_foundation_and_editorial(self):
        data = dossier()
        selected = brief()
        snapshot = {
            "tool_calls": 3,
            "elapsed_seconds": 12.5,
            "charges": 4,
            "failures": 1,
            "budget": {"max_tool_calls": 10, "max_elapsed_seconds": 60.0, "max_charges": 5},
        }
        state = SimpleNamespace(
            completed_steps={
                "research": SimpleNamespace(output=data.model_dump()),
                "strategy": SimpleNamespace(output=selected.model_dump()),
            },
            budget_snapshot=snapshot,
        )

        class Store:
            def load(self, run_id):
                return state

            def acquire_lease(self, run_id, owner, ttl_seconds):
                return True

            def release_lease(self, run_id, owner):
                return None

            def save_budget(self, run_id, saved):
                self.saved = saved

        store = Store()
        script = VideoScript(
            script_id="s1", version="v001",
            hook_variants=[
                HookVariant(hook_id="h1", mechanism="curiosity", opening_line="A hook"),
                HookVariant(hook_id="h2", mechanism="tension", opening_line="Another hook"),
                HookVariant(hook_id="h3", mechanism="surprise", opening_line="Final hook"),
            ],
            selected_hook_id="h1",
            beats=[], full_narration="approved", duration_ms=20000,
        )
        expected = EditorialResult("approved", selected, data, script, handoff_path=Path("handoff/script.txt"))
        with tempfile.TemporaryDirectory() as folder, \
                patch("intelligence.workflows.production.run_foundation_workflow", return_value={"status": "completed", "state": state}) as foundation, \
                patch("intelligence.workflows.production.run_editorial_workflow", return_value=expected) as editorial:
            scope = ToolScope(Path(folder) / "scope")
            result = run_agentic_editorial_production(
                run_id="run-1", production_id="prod-1", model_factory=lambda agent_id: object(),
                store=store, scope=scope, output_root=Path(folder) / "handoff",
                environ={"SIDEPLOT_MODE": "agentic"},
            )

        self.assertEqual(result["status"], "approved")
        restored = foundation.call_args.kwargs["budgets"]
        self.assertIs(editorial.call_args.kwargs["budgets"], restored)
        self.assertEqual(restored.snapshot()["charges"], 4)
        self.assertEqual(restored.snapshot()["tool_calls"], 3)
        self.assertEqual(restored.snapshot()["budget"]["max_charges"], 5)
        self.assertEqual(store.saved["charges"], 4)

    def test_explicit_controller_is_preserved_on_resume(self):
        data = dossier()
        selected = brief()
        state = SimpleNamespace(
            completed_steps={
                "research": SimpleNamespace(output=data.model_dump()),
                "strategy": SimpleNamespace(output=selected.model_dump()),
            },
            budget_snapshot={
                "tool_calls": 9,
                "elapsed_seconds": 40.0,
                "charges": 8,
                "failures": 0,
                "budget": {"max_tool_calls": 10, "max_elapsed_seconds": 60.0, "max_charges": 9},
            },
        )

        class Store:
            def load(self, run_id):
                return state

            def acquire_lease(self, run_id, owner, ttl_seconds):
                return True

            def release_lease(self, run_id, owner):
                return None

            def save_budget(self, run_id, saved):
                return None

        budgets = BudgetController(Budget(max_charges=2))
        script = VideoScript(
            script_id="s1", version="v001",
            hook_variants=[
                HookVariant(hook_id="h1", mechanism="curiosity", opening_line="A hook"),
                HookVariant(hook_id="h2", mechanism="tension", opening_line="Another hook"),
                HookVariant(hook_id="h3", mechanism="surprise", opening_line="Final hook"),
            ],
            selected_hook_id="h1",
            beats=[], full_narration="approved", duration_ms=20000,
        )
        expected = EditorialResult("approved", selected, data, script, handoff_path=Path("handoff/script.txt"))
        with tempfile.TemporaryDirectory() as folder, \
                patch("intelligence.workflows.production.run_foundation_workflow", return_value={"status": "completed", "state": state}) as foundation, \
                patch("intelligence.workflows.production.run_editorial_workflow", return_value=expected) as editorial:
            scope = ToolScope(Path(folder) / "scope")
            result = run_agentic_editorial_production(
                run_id="run-1", production_id="prod-1", model_factory=lambda agent_id: object(),
                store=Store(), scope=scope, output_root=Path(folder) / "handoff",
                budgets=budgets, environ={"SIDEPLOT_MODE": "agentic"},
            )

        self.assertEqual(result["status"], "approved")
        self.assertIs(foundation.call_args.kwargs["budgets"], budgets)
        self.assertIs(editorial.call_args.kwargs["budgets"], budgets)
        self.assertEqual(budgets.snapshot()["charges"], 0)
        self.assertEqual(budgets.snapshot()["budget"]["max_charges"], 2)

    def test_foundation_failure_never_builds_the_script_agent(self):
        with patch("intelligence.workflows.production.run_foundation_workflow", return_value={"status": "failed"}) as foundation, \
                patch("intelligence.workflows.production.run_editorial_workflow") as editorial:
            result = run_agentic_editorial_production(
                run_id="run-1", production_id="prod-1", model_factory=lambda _agent: self.fail("unexpected model"),
                store=object(), scope=object(), output_root="unused",
                environ={"SIDEPLOT_MODE": "agentic"},
            )
        self.assertEqual(result["status"], "failed")
        foundation.assert_called_once()
        self.assertEqual(foundation.call_args.kwargs["learnings"], ())
        editorial.assert_not_called()

    def test_caller_supplied_learnings_are_forwarded_to_the_foundation(self):
        learning = LearningProposal(
            proposal_id="learn-1",
            evidence_ids=["v1", "v2"],
            cohort_size=2,
            hypothesis="Descriptive only, not causal.",
            confidence=0.9,
            scope="experiment=hook-test",
            expiry="2999-01-01T00:00:00Z",
        )
        with patch("intelligence.workflows.production.run_foundation_workflow", return_value={"status": "failed"}) as foundation:
            result = run_agentic_editorial_production(
                run_id="run-1", production_id="prod-1", model_factory=lambda _agent: self.fail("unexpected model"),
                store=object(), scope=object(), output_root="unused",
                environ={"SIDEPLOT_MODE": "agentic"}, learnings=(learning,),
            )
        self.assertEqual(result["status"], "failed")
        self.assertEqual(foundation.call_args.kwargs["learnings"], (learning,))

    def test_legacy_default_skips_with_learnings_without_any_agent_call(self):
        learning = LearningProposal(
            proposal_id="learn-1",
            evidence_ids=["v1", "v2"],
            cohort_size=2,
            hypothesis="Descriptive only, not causal.",
            confidence=0.9,
            scope="experiment=hook-test",
            expiry="2999-01-01T00:00:00Z",
        )
        with patch("intelligence.workflows.production.run_foundation_workflow") as foundation, \
                patch("intelligence.workflows.production.run_editorial_workflow") as editorial:
            result = run_agentic_editorial_production(
                run_id="run-1", production_id="prod-1", model_factory=lambda _agent: self.fail("unexpected model"),
                store=object(), scope=object(), output_root="unused",
                environ={"SIDEPLOT_MODE": "legacy"}, learnings=(learning,),
            )
        self.assertEqual(result["status"], "skipped")
        self.assertEqual(result["reason"], "legacy_mode_default")
        foundation.assert_not_called()
        editorial.assert_not_called()

    def test_injected_dossier_is_forwarded_into_foundation(self):
        data = dossier()
        with patch(
            "intelligence.workflows.production.run_foundation_workflow",
            return_value={"status": "failed"},
        ) as foundation, patch(
            "intelligence.workflows.production.run_editorial_workflow"
        ) as editorial:
            result = run_agentic_editorial_production(
                run_id="run-1",
                production_id="prod-1",
                model_factory=lambda _agent: self.fail("unexpected model"),
                store=object(),
                scope=object(),
                output_root="unused",
                environ={"SIDEPLOT_MODE": "agentic"},
                research_dossier=data,
            )
        self.assertEqual(result["status"], "failed")
        self.assertIs(foundation.call_args.kwargs["research_dossier"], data)
        editorial.assert_not_called()

    def test_invalid_injected_dossier_fails_before_foundation_or_script(self):
        empty = ResearchDossier(run_id="run-1", slice="trend_demand")
        with patch(
            "intelligence.workflows.production.run_foundation_workflow"
        ) as foundation, patch(
            "intelligence.workflows.production.run_editorial_workflow"
        ) as editorial:
            result = run_agentic_editorial_production(
                run_id="run-1",
                production_id="prod-1",
                model_factory=lambda _agent: self.fail("unexpected model"),
                store=object(),
                scope=object(),
                output_root="unused",
                environ={"SIDEPLOT_MODE": "agentic"},
                research_dossier=empty,
            )
        self.assertEqual(result["status"], "failed_permanent")
        self.assertIn("sources", result["error"])
        foundation.assert_not_called()
        editorial.assert_not_called()

    def test_loader_selects_the_source_backed_trend_dossier(self):
        payload = {
            "schema": "sideplot_research_job/v1",
            "run_id": "research-run",
            "status": "ready",
            "dossiers": [
                {"run_id": "research-run", "slice": "competitor_format", "sources": []},
                dossier().model_dump(),
            ],
        }
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "report.json"
            path.write_text(json.dumps(payload), encoding="utf-8")
            selected = load_source_backed_trend_dossier(path)
        self.assertEqual(selected.slice, "trend_demand")
        self.assertEqual(selected.sources[0].source_id, "src-1")

    def test_loader_fails_closed_on_malformed_or_empty_reports(self):
        payloads = (
            {"schema": "wrong/v1", "dossiers": []},
            {"schema": "sideplot_research_job/v1", "dossiers": "not-a-list"},
            {"schema": "sideplot_research_job/v1", "dossiers": []},
            {
                "schema": "sideplot_research_job/v1",
                "dossiers": [{"run_id": "research-run", "slice": "trend_demand", "sources": []}],
            },
        )
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "report.json"
            for payload in payloads:
                with self.subTest(payload=payload):
                    path.write_text(json.dumps(payload), encoding="utf-8")
                    with self.assertRaises(ResearchReportError):
                        load_source_backed_trend_dossier(path)
            path.write_text("{broken", encoding="utf-8")
            with self.assertRaises(ResearchReportError):
                load_source_backed_trend_dossier(path)
            with self.assertRaises(ResearchReportError):
                load_source_backed_trend_dossier(Path(folder) / "missing.json")


if __name__ == "__main__":
    unittest.main()

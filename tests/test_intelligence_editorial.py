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
    ResearchDossier,
    VideoScript,
)
from intelligence.services.editorial import (
    MAX_SCRIPT_REVISIONS,
    NoViableOpportunity,
    export_approved_script,
    generate_approved_script,
    run_editorial_workflow,
    validate_brief_evidence,
    validate_script_evidence,
)
from intelligence.services.policy import PolicyViolation
from intelligence.services.budgets import Budget, BudgetController, BudgetExceeded
from intelligence.tools.safe import ToolScope
from pipeline.sideplot_build import load_approved_script


def source():
    return EvidenceSource(
        source_id="src-1",
        canonical_url="https://example.com/source",
        title="Source",
        publisher="Example",
        fetched_at="2026-11-26T00:00:00+00:00",
        excerpt="Source extract",
        content_hash="a" * 64,
        access_method="approved_fetch",
        reliability="high",
    )


def dossier():
    return ResearchDossier(
        run_id="r1",
        slice="trend_demand",
        sources=[source()],
        claims=[Claim(
            claim_id="claim-1",
            statement="A sourced statement",
            source_ids=["src-1"],
            status="supported",
            materiality="medium",
        )],
        opportunities=[{
            "opportunity_id": "opp-1",
            "premise": "The station received a signal from tomorrow",
            "source_ids": ["src-1"],
        }],
    )


def brief(**changes):
    data = {
        "production_id": "prod-1",
        "opportunity_id": "opp-1",
        "format_id": "mystery",
        "premise": "The station received a signal from tomorrow",
        "original_angle": "A signal arrives before the transmitter is built",
        "audience_intent": "curiosity",
        "payoff": "The receiver hears its own future voice",
        "experiment_id": "exp-1",
        "target_duration_ms": 25000,
        "evidence_ids": ["src-1"],
        "budget_units": 1,
    }
    data.update(changes)
    return ContentBrief(**data)


def script(**changes):
    data = {
        "script_id": "script-1",
        "version": "v001",
        "hook_variants": [
            HookVariant(hook_id="h1", mechanism="anomaly", opening_line="The radio answered before anyone called."),
            HookVariant(hook_id="h2", mechanism="countdown", opening_line="At 3:12, the empty radio said her name."),
            HookVariant(hook_id="h3", mechanism="reversal", opening_line="The voice on the recording was still in the room."),
        ],
        "selected_hook_id": "h1",
        "beats": [{"beat_id": "b1", "claim_ids": ["claim-1"], "visual_intent": "A radio dial moves alone"}],
        "full_narration": "The radio answered before anyone called. A sourced statement followed. Then the voice came from tomorrow.",
        "duration_ms": 20000,
    }
    data.update(changes)
    return VideoScript(**data)


class EditorialWorkflowTest(unittest.TestCase):
    def test_brief_must_select_a_source_backed_opportunity(self):
        with self.assertRaisesRegex(PolicyViolation, "source-backed opportunity"):
            validate_brief_evidence(brief(evidence_ids=[]), dossier())
        with self.assertRaisesRegex(PolicyViolation, "not in the research dossier"):
            validate_brief_evidence(brief(opportunity_id="missing"), dossier())

    def test_script_claims_must_resolve_to_supported_claims_and_sources(self):
        validate_script_evidence(brief(), dossier(), script())
        with self.assertRaisesRegex(PolicyViolation, "unsupported claim"):
            validate_script_evidence(
                brief(), dossier(), script(beats=[{"beat_id": "b1", "claim_ids": ["invented"]}])
            )

    def test_repetitive_premise_is_blocked(self):
        with self.assertRaisesRegex(PolicyViolation, "repeats a prior premise"):
            validate_brief_evidence(
                brief(), dossier(),
                prior_premises=["The station received a signal from tomorrow"],
            )

    def test_no_viable_opportunity_skips_without_calling_generator(self):
        declined = brief(status="no_viable_opportunity")
        calls = []
        result = generate_approved_script(declined, dossier(), lambda request: calls.append(request))
        self.assertEqual(result.status, "skipped")
        self.assertEqual(calls, [])

    def test_revisions_are_bounded_and_approved_script_is_exported_once(self):
        calls = []

        def generate(request):
            calls.append(request)
            if len(calls) <= MAX_SCRIPT_REVISIONS:
                return script(beats=[{"beat_id": "b1", "claim_ids": ["not-supported"]}])
            return script()

        result = generate_approved_script(brief(), dossier(), generate)
        self.assertEqual(result.status, "approved")
        self.assertEqual(len(calls), MAX_SCRIPT_REVISIONS + 1)
        with tempfile.TemporaryDirectory() as raw:
            path, record = export_approved_script(result, raw)
            self.assertEqual(path.read_text(encoding="utf-8"), result.script.full_narration)
            self.assertEqual(record["status"], "approved")
            self.assertEqual(load_approved_script(path.parent), path.resolve())
            with self.assertRaises(FileExistsError):
                export_approved_script(result, raw)

    def test_permanent_failure_after_revision_cap_never_exports(self):
        calls = []
        with self.assertRaisesRegex(PolicyViolation, "revision limit"):
            generate_approved_script(
                brief(), dossier(),
                lambda request: calls.append(request) or script(beats=[{"beat_id": "b1", "claim_ids": ["bad"]}]),
            )
        self.assertEqual(len(calls), MAX_SCRIPT_REVISIONS + 1)

    def test_budget_exhaustion_blocks_script_generation(self):
        calls = []
        with self.assertRaises(BudgetExceeded):
            generate_approved_script(
                brief(), dossier(), lambda request: calls.append(request) or script(),
                budgets=BudgetController(Budget(max_charges=0)),
            )
        self.assertEqual(calls, [])

    def test_editorial_workflow_runs_script_agent_and_exports_verified_handoff(self):
        class ScriptAgent:
            def run(self, request):
                self.request = request
                return SimpleNamespace(status="COMPLETED", content=script())

        agent = ScriptAgent()
        with tempfile.TemporaryDirectory() as folder:
            scope = ToolScope(Path(folder) / "scope")
            with patch("intelligence.services.editorial.build_script", return_value=agent):
                result = run_editorial_workflow(
                    brief(), dossier(), model=object(), scope=scope,
                    output_root=Path(folder) / "handoffs",
                )
            self.assertEqual(result.status, "approved")
            self.assertTrue(result.handoff_path.is_file())
            self.assertEqual(result.approval_record["status"], "approved")
            self.assertEqual(agent.request.brief.production_id, "prod-1")

    def test_editorial_workflow_skips_no_viable_opportunity_without_building_agent(self):
        with patch("intelligence.services.editorial.build_script") as build:
            result = run_editorial_workflow(
                brief(status="no_viable_opportunity"), dossier(),
                model=object(), scope=object(), output_root="unused",
            )
        self.assertEqual(result.status, "skipped")
        build.assert_not_called()


if __name__ == "__main__":
    unittest.main()

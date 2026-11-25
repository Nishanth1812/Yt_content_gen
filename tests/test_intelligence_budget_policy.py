"""Phase 1: shared budgets and deterministic policy gates."""

import unittest

from intelligence.contracts import ResearchDossier
from intelligence.services.budgets import Budget, BudgetController, BudgetExceeded
from intelligence.services.policy import PolicyViolation, validate_agent_output


class TestIntelligenceBudgets(unittest.TestCase):
    def test_charges_accumulate_across_steps_and_failures(self):
        controller = BudgetController(
            Budget(max_tool_calls=4, max_elapsed_seconds=120, max_charges=6)
        )
        controller.charge("research", tool_calls=2, elapsed_seconds=10)
        controller.charge("strategy", tool_calls=1, elapsed_seconds=5, failed=True)
        self.assertEqual(controller.snapshot()["tool_calls"], 3)
        self.assertEqual(controller.snapshot()["charges"], 2)
        with self.assertRaises(BudgetExceeded):
            controller.charge("script", tool_calls=2, elapsed_seconds=1)

    def test_deadline_is_enforced(self):
        controller = BudgetController(Budget(max_tool_calls=10, max_elapsed_seconds=5, max_charges=5))
        controller.charge("research", elapsed_seconds=4)
        with self.assertRaises(BudgetExceeded):
            controller.charge("research", elapsed_seconds=4)


class TestIntelligencePolicy(unittest.TestCase):
    def test_valid_typed_output_passes_only_in_agentic_mode(self):
        dossier = ResearchDossier(run_id="r1", slice="trend_demand")
        validate_agent_output("research", dossier, mode="agentic")
        with self.assertRaises(PolicyViolation):
            validate_agent_output("research", dossier, mode="legacy")

    def test_wrong_output_type_is_rejected(self):
        with self.assertRaises(PolicyViolation):
            validate_agent_output("research", {"run_id": "r1"}, mode="agentic")

    def test_qa_verdict_without_evidence_is_rejected(self):
        from intelligence.contracts import QaReport

        report = QaReport(
            composition_version="v001",
            inspected_modalities=[],
            scores={},
            issues=[],
            hard_failures=[],
            verdict="pass",
        )
        with self.assertRaises(PolicyViolation):
            validate_agent_output("qa", report, mode="agentic")

    def test_forbidden_tool_names_are_rejected(self):
        from intelligence.services.policy import validate_tool_allowlist

        with self.assertRaises(PolicyViolation):
            validate_tool_allowlist("qa", {"publish"})


if __name__ == "__main__":
    unittest.main()

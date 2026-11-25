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

    def test_reserve_charges_once_and_records_failure_without_double_charge(self):
        controller = BudgetController(Budget(max_charges=2))
        reservation = controller.reserve("research")
        controller.record(reservation, elapsed_seconds=1.5, failed=True)
        self.assertEqual(controller.snapshot()["charges"], 1)
        self.assertEqual(controller.snapshot()["failures"], 1)
        self.assertEqual(controller.snapshot()["elapsed_seconds"], 1.5)
        controller.record(reservation, elapsed_seconds=1.0, failed=False)
        self.assertEqual(controller.snapshot()["charges"], 1)
        self.assertEqual(controller.snapshot()["failures"], 1)

    def test_reserve_refuses_a_call_past_the_ceiling(self):
        controller = BudgetController(Budget(max_charges=1))
        reservation = controller.reserve("research")
        controller.record(reservation, elapsed_seconds=1.0)
        with self.assertRaises(BudgetExceeded):
            controller.reserve("strategy")
        self.assertEqual(controller.snapshot()["charges"], 1)

    def test_snapshot_roundtrip_preserves_the_ceiling_across_resume(self):
        budget = Budget(max_charges=3, max_elapsed_seconds=30, max_tool_calls=5)
        controller = BudgetController(budget)
        reservation = controller.reserve("research")
        controller.record(reservation, elapsed_seconds=4.0, tool_calls=2)
        restored = BudgetController.from_snapshot(controller.snapshot(), budget=budget)
        self.assertEqual(restored.snapshot(), controller.snapshot())
        restored.reserve("strategy")
        self.assertEqual(restored.snapshot()["charges"], 2)

    def test_recorded_tool_calls_stop_the_next_reservation(self):
        # The tool-call ceiling is charged from the tool executions Agno reports
        # after a run, so it refuses the next reservation rather than pretending
        # to cancel a call already in flight.
        controller = BudgetController(Budget(max_tool_calls=3, max_charges=5))
        reservation = controller.reserve("research")
        controller.record(reservation, tool_calls=5)
        self.assertEqual(controller.snapshot()["tool_calls"], 5)
        with self.assertRaises(BudgetExceeded):
            controller.reserve("strategy")
        self.assertEqual(controller.snapshot()["charges"], 1)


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

    def test_script_requires_three_distinct_nonempty_hooks(self):
        from intelligence.contracts import HookVariant, VideoScript

        def variant(hook_id: str, opening: str) -> HookVariant:
            return HookVariant(
                hook_id=hook_id,
                mechanism="question",
                opening_line=opening,
            )

        three = ["Why did the tide turn?", "What hid in the static?", "Who rewrote the map?"]
        valid = VideoScript(
            script_id="s1",
            version="v001",
            hook_variants=[variant(f"h{i}", line) for i, line in enumerate(three)],
            selected_hook_id="h0",
        )
        validate_agent_output("script", valid, mode="agentic")

        bad_cases = {
            "empty": VideoScript(script_id="s1", version="v001"),
            "one_hook": VideoScript(
                script_id="s1", version="v001", hook_variants=[variant("h0", three[0])]
            ),
            "no_selection": VideoScript(
                script_id="s1",
                version="v001",
                hook_variants=[variant(f"h{i}", line) for i, line in enumerate(three)],
            ),
            "invalid_selection": VideoScript(
                script_id="s1",
                version="v001",
                hook_variants=[variant(f"h{i}", line) for i, line in enumerate(three)],
                selected_hook_id="missing",
            ),
            "near_duplicates": VideoScript(
                script_id="s1",
                version="v001",
                hook_variants=[
                    variant("h0", "Why did the tide turn at dawn?"),
                    variant("h1", "Why did the tide turn at dawn?"),
                    variant("h2", "Why did the tide turn at dusk?"),
                ],
                selected_hook_id="h0",
            ),
            "blank_content": VideoScript(
                script_id="s1",
                version="v001",
                hook_variants=[
                    variant("h0", "   "),
                    variant("h1", three[1]),
                    variant("h2", three[2]),
                ],
                selected_hook_id="h1",
            ),
        }
        for name, script in bad_cases.items():
            with self.subTest(case=name):
                with self.assertRaises(PolicyViolation):
                    validate_agent_output("script", script, mode="agentic")


if __name__ == "__main__":
    unittest.main()

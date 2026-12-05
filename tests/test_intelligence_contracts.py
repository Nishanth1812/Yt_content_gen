"""Phase 1: Pydantic contracts are strict, versioned and bounded (§7)."""

import unittest

from pydantic import ValidationError

from intelligence.contracts import (
    Claim,
    CompositionArtifact,
    ContentBrief,
    Contract,
    CreativePackage,
    EditInput,
    EvidenceSource,
    HookVariant,
    QaInput,
    QaReport,
    ResearchDossier,
    ResearchRequest,
    ReviewIssue,
    ScriptInput,
    StrategyInput,
    VideoScript,
)


PAIRS = (
    (ResearchRequest, ResearchDossier),
    (StrategyInput, ContentBrief),
    (ScriptInput, VideoScript),
    (EditInput, CompositionArtifact),
    (QaInput, QaReport),
)


class TestIntelligenceContracts(unittest.TestCase):
    def test_contract_forbids_extra_fields_and_is_versioned(self):
        with self.assertRaises(ValidationError):
            Contract(schema_version=2)
        with self.assertRaises(ValidationError):
            Contract(unexpected="x")

    def test_six_agent_io_pairs_are_typed_pydantic_models(self):
        self.assertEqual(len(PAIRS), 5)  # + DirectionInput/CreativePackage below
        for input_model, output_model in PAIRS:
            with self.subTest(input_model=input_model.__name__):
                self.assertTrue(hasattr(input_model, "model_validate"))
                self.assertTrue(hasattr(output_model, "model_validate"))
        from intelligence.contracts import DirectionInput

        self.assertTrue(hasattr(DirectionInput, "model_validate"))
        self.assertTrue(hasattr(CreativePackage, "model_validate"))

    def test_missing_data_is_nullable_not_zero(self):
        source = EvidenceSource(
            source_id="src-1",
            canonical_url="https://example.org/a",
            title="A source",
            publisher="Example",
            fetched_at="2026-11-25T00:00:00Z",
            published_at=None,
            excerpt="text",
            content_hash="abc",
            access_method="cached",
            reliability="medium",
        )
        self.assertIsNone(source.published_at)

    def test_claim_status_is_bounded(self):
        with self.assertRaises(ValidationError):
            Claim(
                claim_id="c1",
                statement="x",
                source_ids=["src-1"],
                status="definitely_true_without_evidence",
                uncertainty=0.1,
                materiality="high",
            )

    def test_review_issue_validates_ranges_and_ownership(self):
        issue = ReviewIssue(
            severity="blocking",
            category="fact",
            start_ms=100,
            end_ms=900,
            observation="Unsupported claim",
            required_action="Cite a source or remove",
            owner_stage="script",
        )
        self.assertEqual(issue.start_ms, 100)
        with self.assertRaises(ValidationError):
            ReviewIssue(
                severity="blocking",
                category="fact",
                start_ms=-1,
                observation="bad",
                required_action="fix",
                owner_stage="script",
            )
        with self.assertRaises(ValidationError):
            ReviewIssue(
                severity="blocking",
                category="fact",
                observation="bad",
                required_action="fix",
                owner_stage="supervisor",
            )

    def test_qa_report_verdict_and_score_constraints(self):
        report = QaReport(
            composition_version="v001",
            inspected_modalities=["text"],
            scores={"hook": 8.0},
            issues=[],
            hard_failures=[],
            verdict="insufficient_review",
        )
        self.assertEqual(report.verdict, "insufficient_review")
        with self.assertRaises(ValidationError):
            QaReport(
                composition_version="v001",
                inspected_modalities=["text"],
                scores={"hook": 11.0},
                issues=[],
                hard_failures=[],
                verdict="pass",
            )
        with self.assertRaises(ValidationError):
            QaReport(
                composition_version="v001",
                inspected_modalities=["text"],
                scores={},
                issues=[],
                hard_failures=[],
                verdict="approved_by_self",
            )

    def test_dossier_marks_missing_coverage_explicitly(self):
        dossier = ResearchDossier(run_id="r1", slice="trend_demand")
        self.assertEqual(dossier.coverage, "insufficient_coverage")
        self.assertIsNone(dossier.confidence)
        with self.assertRaises(ValidationError):
            ResearchDossier(run_id="r1", slice="trend_demand", coverage="guaranteed_viral")
        with self.assertRaises(ValidationError):
            ResearchDossier(run_id="r1", slice="trend_demand", confidence=1.5)


class TestVideoScriptHookContract(unittest.TestCase):
    """The hook gate is an output-contract invariant, not only a policy check."""

    @staticmethod
    def _variants(count: int = 3) -> list[HookVariant]:
        return [
            HookVariant(
                hook_id=f"h{i}",
                mechanism="question",
                opening_line=f"Distinct opening line number {i}?",
            )
            for i in range(count)
        ]

    def test_schema_requires_hook_fields_and_min_three_variants(self):
        schema = VideoScript.model_json_schema()
        required = set(schema.get("required", ()))
        self.assertIn("hook_variants", required)
        self.assertIn("selected_hook_id", required)

        properties = schema["properties"]
        self.assertEqual(properties["hook_variants"]["minItems"], 3)
        selected = properties["selected_hook_id"]
        self.assertNotIn("anyOf", selected)
        self.assertEqual(selected.get("type"), "string")

    def test_validation_rejects_missing_or_short_hook_data(self):
        base = {"script_id": "s1", "version": "v001"}

        with self.assertRaises(ValidationError):
            VideoScript(**base)
        with self.assertRaises(ValidationError):
            VideoScript(**base, hook_variants=self._variants())
        with self.assertRaises(ValidationError):
            VideoScript(**base, selected_hook_id="h0")
        with self.assertRaises(ValidationError):
            VideoScript(**base, hook_variants=self._variants(2), selected_hook_id="h0")
        with self.assertRaises(ValidationError):
            VideoScript(
                **base, hook_variants=self._variants(), selected_hook_id=None
            )

        valid = VideoScript(
            **base, hook_variants=self._variants(), selected_hook_id="h0"
        )
        self.assertEqual(len(valid.hook_variants), 3)


if __name__ == "__main__":
    unittest.main()

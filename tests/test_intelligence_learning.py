import unittest

from intelligence.contracts import MetricSnapshot
from intelligence.services.learning import MIN_COHORT_SIZE, propose_learnings


def snapshot(video_id, value, *, age=86_400, availability="available"):
    return MetricSnapshot(
        platform_video_id=video_id,
        measured_at="2026-11-26T00:00:00+00:00",
        upload_age_seconds=age,
        values={"views": value},
        units={"views": "count"},
        source="fixture",
        availability=availability,
    )


def compare(cohorts):
    return propose_learnings(
        cohorts,
        metric="views",
        target_age_seconds=86_400,
        tolerance_seconds=3_600,
        scope="experiment=hook-test; platform=youtube_shorts; format=mystery",
        expiry="2027-01-01T00:00:00Z",
    )


class LearningProposalTest(unittest.TestCase):
    def test_requires_minimum_age_matched_cohort_in_each_arm(self):
        self.assertEqual(MIN_COHORT_SIZE, 3)
        proposals = compare({
            "old": [snapshot(f"o{i}", 10) for i in range(3)],
            "new": [snapshot("n1", 20), snapshot("n2", 22)],
        })
        self.assertEqual(proposals, ())

    def test_missing_metrics_and_unmatched_ages_are_omitted_not_zeroed(self):
        proposals = compare({
            "old": [snapshot(f"o{i}", 10 + i) for i in range(3)],
            "new": [
                snapshot("n1", 30),
                snapshot("n2", 31),
                snapshot("n3", 32, age=200_000),
                snapshot("n5", None),
                snapshot("n6", 999, availability="missing"),
            ],
        })
        self.assertEqual(proposals, ())

    def test_proposal_is_descriptive_bounded_and_cites_only_matched_evidence(self):
        cohorts = {
            "baseline": [snapshot(f"b{i}", value) for i, value in enumerate((10, 12, 11))],
            "variant": [snapshot(f"v{i}", value) for i, value in enumerate((30, 32, 31))],
        }
        proposal = compare(cohorts)[0]
        self.assertEqual(proposal.status, "proposed")
        self.assertEqual(proposal.cohort_size, 6)
        self.assertEqual(set(proposal.evidence_ids), {"b0", "b1", "b2", "v0", "v1", "v2"})
        self.assertIn("descriptive only", proposal.hypothesis.lower())
        self.assertIn("not causal", proposal.hypothesis.lower())
        self.assertGreaterEqual(proposal.confidence, 0.8)
        self.assertLessEqual(proposal.confidence, 1.0)

    def test_weak_or_tied_differences_do_not_produce_a_learning(self):
        self.assertEqual(
            compare({
                "a": [snapshot(f"a{i}", value) for i, value in enumerate((9, 10, 11))],
                "b": [snapshot(f"b{i}", value) for i, value in enumerate((10, 11, 12))],
            }),
            (),
        )
        self.assertEqual(
            compare({
                "a": [snapshot(f"a{i}", 10 + i) for i in range(3)],
                "b": [snapshot(f"b{i}", 10 + i) for i in range(3)],
            }),
            (),
        )

    def test_results_are_deterministic(self):
        cohorts = {
            "baseline": [snapshot(f"b{i}", value) for i, value in enumerate((10, 12, 11))],
            "variant": [snapshot(f"v{i}", value) for i, value in enumerate((30, 32, 31))],
        }
        self.assertEqual(compare(cohorts), compare(cohorts))


if __name__ == "__main__":
    unittest.main()

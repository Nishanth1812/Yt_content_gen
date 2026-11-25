"""Phase 1: JSON/artifact-backed checkpoint state, resume and leases (§8.7, §14)."""

import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from intelligence.services.checkpoints import (
    CheckpointCorrupt,
    CheckpointExists,
    CheckpointStore,
    STEP_ORDER,
)


class _FakeClock:
    """Deterministic UTC clock so lease windows are tested without sleeping."""

    def __init__(self) -> None:
        self.now = datetime(2026, 1, 1, tzinfo=timezone.utc)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += timedelta(seconds=seconds)


class TestIntelligenceCheckpoints(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.store = CheckpointStore(self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def test_new_state_is_versioned_and_starts_at_first_step(self):
        state = self.store.new_state("run-1", "prod-1", mode="agentic")
        self.assertEqual(state.schema_version, 1)
        self.assertEqual(state.next_step, STEP_ORDER[0])
        self.assertEqual(state.completed_steps, {})

    def test_save_load_roundtrip(self):
        self.store.new_state("run-1", "prod-1", mode="agentic")
        loaded = self.store.load("run-1")
        self.assertIsNotNone(loaded)
        self.assertEqual(loaded.production_id, "prod-1")
        self.assertFalse((self.root / "run-1" / "state.json").read_text().endswith("{"))

    def test_record_step_advances_checkpoint(self):
        self.store.new_state("run-1", "prod-1", mode="agentic")
        self.store.record_step(
            "run-1", "prepare", artifact_id="art-1", artifact_hash="h1", output={"ok": True}
        )
        state = self.store.load("run-1")
        self.assertEqual(state.next_step, "research")
        self.assertIn("prepare", state.completed_steps)
        self.assertEqual(state.completed_steps["prepare"].artifact_hash, "h1")

    def test_invalidate_from_drops_downstream_and_enables_resume(self):
        self.store.new_state("run-1", "prod-1", mode="agentic")
        for step in ("prepare", "research", "strategy"):
            self.store.record_step("run-1", step, artifact_id=step, artifact_hash=step)
        self.assertEqual(self.store.load("run-1").next_step, "finalize")
        self.store.invalidate_from("run-1", "research")
        state = self.store.load("run-1")
        self.assertEqual(state.next_step, "research")
        self.assertIn("prepare", state.completed_steps)
        self.assertNotIn("research", state.completed_steps)
        self.assertNotIn("strategy", state.completed_steps)

    def test_hash_change_invalidates_a_completed_step(self):
        self.store.new_state("run-1", "prod-1", mode="agentic")
        self.store.record_step("run-1", "prepare", artifact_id="art-1", artifact_hash="h1")
        self.assertFalse(self.store.invalidate_if_hash_changed("run-1", "prepare", "h1"))
        self.assertTrue(self.store.invalidate_if_hash_changed("run-1", "prepare", "h2"))
        self.assertEqual(self.store.load("run-1").next_step, "prepare")

    def test_lease_blocks_second_worker(self):
        self.store.new_state("run-1", "prod-1", mode="agentic")
        self.assertTrue(self.store.acquire_lease("run-1", "worker-a", ttl_seconds=60))
        self.assertFalse(self.store.acquire_lease("run-1", "worker-b", ttl_seconds=60))
        self.store.release_lease("run-1", "worker-a")
        self.assertTrue(self.store.acquire_lease("run-1", "worker-b", ttl_seconds=60))

    def test_missing_run_returns_none(self):
        self.assertIsNone(self.store.load("does-not-exist"))

    def test_corrupt_checkpoint_is_distinct_from_missing(self):
        self.store.new_state("run-1", "prod-1", mode="agentic")
        path = self.root / "run-1" / "state.json"
        path.write_text('{"run_id": "run-1", "tra', encoding="utf-8")
        original = path.read_bytes()
        with self.assertRaises(CheckpointCorrupt):
            self.store.load("run-1")
        with self.assertRaises(CheckpointCorrupt):
            self.store.new_state("run-1", "prod-1", mode="agentic")
        self.assertEqual(path.read_bytes(), original)

    def test_schema_invalid_checkpoint_fails_closed(self):
        self.store.new_state("run-1", "prod-1", mode="agentic")
        path = self.root / "run-1" / "state.json"
        path.write_text('{"run_id": "run-1"}', encoding="utf-8")
        with self.assertRaises(CheckpointCorrupt):
            self.store.load("run-1")

    def test_failure_counts_and_budget_snapshot_are_persisted(self):
        self.store.new_state("run-1", "prod-1", mode="agentic")
        self.store.record_failure("run-1", "failed_retryable", "provider timeout")
        state = self.store.load("run-1")
        self.assertEqual(state.failure_count, 1)
        self.assertEqual(state.status, "failed_retryable")
        self.store.save_budget("run-1", {"charges": 2, "failures": 1})
        self.assertEqual(self.store.load("run-1").budget_snapshot["charges"], 2)

    def test_lease_ttl_covers_declared_deadlines_plus_margin(self):
        from intelligence.agents.registry import get_spec
        from intelligence.workflows.foundation import foundation_lease_ttl_seconds

        declared = sum(
            get_spec(agent_id).deadline_seconds for agent_id in ("research", "strategy")
        )
        ttl = foundation_lease_ttl_seconds()
        self.assertGreaterEqual(ttl, declared + 60)
        self.store.new_state("run-1", "prod-1", mode="agentic")
        self.assertTrue(self.store.acquire_lease("run-1", "worker-a", ttl_seconds=ttl))
        self.assertFalse(self.store.acquire_lease("run-1", "worker-b", ttl_seconds=ttl))

    def test_new_state_refuses_to_overwrite_an_existing_valid_checkpoint(self):
        self.store.new_state("run-1", "prod-1", mode="agentic")
        self.store.record_step("run-1", "prepare", artifact_id="a1", artifact_hash="h1")
        with self.assertRaises(CheckpointExists):
            self.store.new_state("run-1", "prod-2", mode="legacy")
        state = self.store.load("run-1")
        self.assertEqual(state.production_id, "prod-1")
        self.assertEqual(state.mode, "agentic")
        self.assertIn("prepare", state.completed_steps)

    def test_lease_ttl_is_derived_from_the_enforced_deadline(self):
        from intelligence.workflows import foundation

        with patch.object(
            foundation, "enforced_deadline_seconds", side_effect=lambda agent_id: 10
        ):
            self.assertEqual(
                foundation.foundation_lease_ttl_seconds(),
                20 + foundation.LEASE_MARGIN_SECONDS,
            )

    def test_lease_does_not_expire_during_a_call_that_uses_its_whole_deadline(self):
        from intelligence.models import enforced_deadline_seconds
        from intelligence.workflows.foundation import (
            LEASE_MARGIN_SECONDS,
            foundation_lease_ttl_seconds,
        )

        clock = _FakeClock()
        enforced = sum(
            enforced_deadline_seconds(agent_id) for agent_id in ("research", "strategy")
        )
        ttl = foundation_lease_ttl_seconds()
        self.assertEqual(ttl, enforced + LEASE_MARGIN_SECONDS)
        with patch("intelligence.services.checkpoints._now", clock):
            self.store.new_state("run-1", "prod-1", mode="agentic")
            self.assertTrue(self.store.acquire_lease("run-1", "worker-a", ttl_seconds=ttl))
            # A long call that consumes its entire enforced deadline must not
            # free the lease, or a second worker would duplicate billed work.
            clock.advance(enforced)
            self.assertFalse(
                self.store.acquire_lease("run-1", "worker-b", ttl_seconds=ttl)
            )
            clock.advance(LEASE_MARGIN_SECONDS + 1)
            self.assertTrue(
                self.store.acquire_lease("run-1", "worker-b", ttl_seconds=ttl)
            )


if __name__ == "__main__":
    unittest.main()

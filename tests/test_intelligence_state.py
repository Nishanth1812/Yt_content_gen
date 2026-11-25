"""Phase 1: JSON/artifact-backed checkpoint state, resume and leases (§8.7, §14)."""

import tempfile
import unittest
from pathlib import Path

from intelligence.services.checkpoints import CheckpointStore, STEP_ORDER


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


if __name__ == "__main__":
    unittest.main()

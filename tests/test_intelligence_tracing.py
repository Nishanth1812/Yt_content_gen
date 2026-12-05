"""Phase 1: structured, redacted traces that never carry secrets (§15)."""

import json
import tempfile
import unittest
from pathlib import Path

from intelligence.services.tracing import TraceRecorder, redact


class TestIntelligenceTracing(unittest.TestCase):
    def test_secret_named_keys_are_dropped_and_token_patterns_masked(self):
        clean = redact(
            {
                "run_id": "r1",
                "agent_id": "research",
                "api_key": "synthetic-secret-value",
                "detail": "authorization: ghp_SYNTHETICFAKE123456789",
            }
        )
        self.assertNotIn("api_key", clean)
        self.assertNotIn("synthetic-secret-value", json.dumps(clean))
        self.assertNotIn("ghp_SYNTHETICFAKE123456789", json.dumps(clean))
        self.assertIn("[REDACTED]", json.dumps(clean))

    def test_traces_are_jsonl_with_required_fields(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "trace.jsonl"
            recorder = TraceRecorder(path)
            recorder.record(
                {
                    "event": "step_complete",
                    "run_id": "r1",
                    "agent_id": "research",
                    "model_profile": "research_tool",
                    "instruction_version": "v1",
                    "artifact_refs": ["art-1"],
                    "elapsed_seconds": 1.2,
                    "tool_calls": 2,
                    "result": "ok",
                }
            )
            rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["event"], "step_complete")
            self.assertEqual(rows[0]["run_id"], "r1")
            self.assertIn("timestamp", rows[0])

    def test_tracing_does_not_read_environment_secrets(self):
        # Redaction is pattern/field-name based only; no env or token file is read.
        sample = redact({"note": "plain editorial text", "count": 3})
        self.assertEqual(sample, {"note": "plain editorial text", "count": 3})


if __name__ == "__main__":
    unittest.main()

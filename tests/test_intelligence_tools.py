"""Phase 1: least-privilege tool registry (§6) — no publish, secret or shell tools."""

import tempfile
import unittest
from pathlib import Path

from intelligence.agents.registry import AGENT_IDS
from intelligence.tools.registry import (
    FORBIDDEN_TOOL_NAMES,
    TOOL_ALLOWLIST,
    tool_names_for,
    tools_for,
)
from intelligence.tools.safe import (
    ToolAccessError,
    outlier_score,
    read_cached_source,
    timestamp_conversion,
)


class TestIntelligenceTools(unittest.TestCase):
    def test_no_agent_can_publish_schedule_read_tokens_or_run_shell(self):
        forbidden = {
            "publish",
            "schedule_upload",
            "token_read",
            "shell",
            "network_fetch",
            "sql_query",
        }
        self.assertTrue(forbidden.issubset(FORBIDDEN_TOOL_NAMES))
        for agent_id in AGENT_IDS:
            with self.subTest(agent_id=agent_id):
                names = tool_names_for(agent_id)
                self.assertFalse(names & forbidden)
                self.assertTrue(names.issubset(TOOL_ALLOWLIST[agent_id]))

    def test_composition_write_is_video_editor_only(self):
        self.assertIn("write_composition", tool_names_for("video_editor"))
        for agent_id in AGENT_IDS:
            if agent_id != "video_editor":
                self.assertNotIn("write_composition", tool_names_for(agent_id))

    def test_tools_for_returns_callables(self):
        for agent_id in AGENT_IDS:
            self.assertTrue(all(callable(fn) for fn in tools_for(agent_id)))

    def test_source_read_is_confined_to_allowlisted_root(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "cache"
            root.mkdir()
            (root / "ok.txt").write_text("safe text", encoding="utf-8")
            self.assertEqual(read_cached_source(root, "ok.txt"), "safe text")
            with self.assertRaises(ToolAccessError):
                read_cached_source(root, "../secret.txt")
            with self.assertRaises(ToolAccessError):
                read_cached_source(root, str(Path(tmp) / "outside.txt"))

    def test_outlier_score_requires_a_cohort_and_floor(self):
        low = outlier_score(10.0, [1.0, 2.0, 3.0])
        self.assertLess(low["confidence"], 0.5)
        self.assertEqual(low["cohort_size"], 3)
        good = outlier_score(100.0, [10.0, 12.0, 11.0, 9.0, 10.0, 13.0])
        self.assertGreater(good["ratio"], 1.0)
        self.assertEqual(good["cohort_size"], 6)

    def test_timestamp_conversion_uses_frames(self):
        self.assertEqual(timestamp_conversion(1000, 30), 30)
        self.assertEqual(timestamp_conversion(0, 30), 0)


if __name__ == "__main__":
    unittest.main()

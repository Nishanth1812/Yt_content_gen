"""Phase 1: least-privilege tool registry (§6) — no publish, secret or shell tools.

The read/write tools are application-owned closures: the trusted scope fixes the
root, so a model can only ever pass IDs or relative paths.
"""

import tempfile
import unittest
from pathlib import Path

from agno.tools.function import Function

from intelligence.agents.registry import AGENT_IDS
from intelligence.tools.registry import (
    FORBIDDEN_TOOL_NAMES,
    TOOL_ALLOWLIST,
    tool_names_for,
    tools_for,
)
from intelligence.tools.safe import (
    ToolAccessError,
    ToolScope,
    outlier_score,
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
        with tempfile.TemporaryDirectory() as tmp:
            scope = ToolScope(Path(tmp) / "workspace")
            for agent_id in AGENT_IDS:
                with self.subTest(agent_id=agent_id):
                    self.assertTrue(
                        all(callable(fn) for fn in tools_for(agent_id, scope))
                    )

    def test_source_read_is_confined_to_application_owned_root(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            root = base / "cache"
            root.mkdir()
            (root / "ok.txt").write_text("safe text", encoding="utf-8")
            (base / "secret.txt").write_text("outside", encoding="utf-8")
            scope = ToolScope(root)
            self.assertEqual(scope.read_cached_source("ok.txt"), "safe text")
            with self.assertRaises(ToolAccessError):
                scope.read_cached_source("../secret.txt")
            with self.assertRaises(ToolAccessError):
                scope.read_cached_source(str(base / "secret.txt"))

    def test_planning_report_requires_trusted_scope_and_relative_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            planning = base / "analytics"
            planning.mkdir()
            (planning / "report.json").write_text('{"videos": 2}', encoding="utf-8")
            scope = ToolScope(base / "workspace", planning_root=planning)
            self.assertEqual(scope.read_planning_report("report.json"), {"videos": 2})
            with self.assertRaises(ToolAccessError):
                scope.read_planning_report(str(planning / "report.json"))
            with self.assertRaises(ToolAccessError):
                scope.read_planning_report("../analytics/report.json")
            with self.assertRaises(ToolAccessError):
                scope.read_planning_report("missing.json")
            # An invalid scope (a file where a trusted root is required) is refused.
            (base / "file.txt").write_text("x", encoding="utf-8")
            with self.assertRaises(ToolAccessError):
                ToolScope(base / "workspace", planning_root=base / "file.txt")

    def test_composition_write_cannot_escape_the_workspace(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            root = base / "workspace"
            root.mkdir()
            scope = ToolScope(root)
            scope.write_composition("compositions/v001.json", "{}", "v001")
            self.assertTrue((root / "compositions" / "v001.json").is_file())
            with self.assertRaises(ToolAccessError):
                scope.write_composition("../planted.txt", "bad", "v001")
            with self.assertRaises(ToolAccessError):
                scope.write_composition(str(base / "planted.txt"), "bad", "v001")
            self.assertFalse((base / "planted.txt").exists())

    def test_model_facing_tools_never_expose_a_root(self):
        """No model-visible tool signature may accept a root or absolute path."""
        with tempfile.TemporaryDirectory() as tmp:
            scope = ToolScope(Path(tmp) / "workspace")
            for agent_id, tool_name in (
                ("research", "read_cached_source"),
                ("research", "read_planning_report"),
                ("video_editor", "read_composition"),
                ("video_editor", "write_composition"),
            ):
                with self.subTest(agent_id=agent_id, tool_name=tool_name):
                    tool = next(
                        fn for fn in tools_for(agent_id, scope) if fn.__name__ == tool_name
                    )
                    params = Function.from_callable(tool).parameters["properties"]
                    self.assertNotIn("root", params)
                    self.assertNotIn("path", params)
                    with self.assertRaises(TypeError):
                        tool(root=str(tmp))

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

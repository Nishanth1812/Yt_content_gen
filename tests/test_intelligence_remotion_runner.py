import contextlib
import io
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from intelligence.services.remotion_runner import (
    MAX_CAPTURE_BYTES,
    RemotionRenderError,
    render_remotion,
)


class FakeProcess:
    def __init__(self, command, *, timeout=False, output=b"preview bytes"):
        self.stdout = io.BytesIO(b"out " + b"x" * (MAX_CAPTURE_BYTES + 100))
        self.stderr = io.BytesIO(b"err " + b"y" * (MAX_CAPTURE_BYTES + 100))
        self.returncode = 0
        self.timeout = timeout
        self.killed = False
        if not timeout:
            out = Path(command[command.index("SideplotVertical") + 1])
            out.write_bytes(output)

    def wait(self, timeout=None):
        if self.timeout:
            raise subprocess.TimeoutExpired("remotion", timeout)
        return self.returncode

    def kill(self):
        self.killed = True
        self.timeout = False
        self.returncode = -9


class RemotionRunnerTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.workspace = Path(self.temp.name)
        # A real (empty) CLI file in a throwaway Remotion project keeps the
        # tests hermetic: CI has no node_modules and never runs node.
        self.remotion_root = self.workspace / "remotion"
        self.cli = (
            self.remotion_root / "node_modules" / "@remotion" / "cli" / "remotion-cli.js"
        )
        self.cli.parent.mkdir(parents=True)
        self.cli.write_text("// offline fixture CLI\n", encoding="utf-8")
        self.props = self.workspace / "props.json"
        self.props.write_text('{"title":"Offline fixture"}', encoding="utf-8")

    def tearDown(self):
        self.temp.cleanup()

    def _patched(self, popen):
        """Patch the CLI lookup, node lookup and worker process for one render."""
        stack = contextlib.ExitStack()
        stack.enter_context(
            patch(
                "intelligence.services.remotion_runner._remotion_root",
                return_value=self.remotion_root,
            )
        )
        stack.enter_context(
            patch("intelligence.services.remotion_runner.shutil.which", return_value=r"C:\node.exe")
        )
        stack.enter_context(
            patch("intelligence.services.remotion_runner.subprocess.Popen", side_effect=popen)
        )
        return stack

    def test_preview_uses_fixed_composition_and_local_cli_without_shell(self):
        created = []

        def popen(command, **kwargs):
            self.assertEqual(kwargs["shell"], False)
            self.assertEqual(command[command.index("render") + 1], "SideplotVertical")
            self.assertIn(str(self.cli), command)
            self.assertIn("--scale=0.5", command)
            self.assertIn("--is-production=false", command)
            result = FakeProcess(command)
            created.append((command, kwargs, result))
            return result

        with self._patched(popen):
            result = render_remotion(
                "preview", workspace=self.workspace, props_path=self.props,
                output_path=self.workspace / "preview.mp4",
            )
        self.assertEqual(result.status, "complete")
        self.assertEqual(result.output_path.read_bytes(), b"preview bytes")
        self.assertLessEqual(len(result.stdout.encode()), MAX_CAPTURE_BYTES)
        self.assertLessEqual(len(result.stderr.encode()), MAX_CAPTURE_BYTES)

    def test_still_operation_never_calls_final_render(self):
        def popen(command, **kwargs):
            self.assertIn("still", command)
            self.assertNotIn("render", command)
            return FakeProcess(command)

        with self._patched(popen):
            result = render_remotion(
                "still", workspace=self.workspace, props_path=self.props,
                output_path=self.workspace / "still.png",
            )
        self.assertEqual(result.status, "complete")

    def test_missing_local_cli_fails_closed_without_starting_node(self):
        missing_root = self.workspace / "remotion-without-node-modules"
        missing_root.mkdir()
        with patch(
            "intelligence.services.remotion_runner._remotion_root", return_value=missing_root
        ), patch("intelligence.services.remotion_runner.subprocess.Popen") as popen:
            with self.assertRaisesRegex(RemotionRenderError, "not installed"):
                render_remotion(
                    "preview", workspace=self.workspace, props_path=self.props,
                    output_path=self.workspace / "preview.mp4",
                )
        popen.assert_not_called()
        self.assertFalse((self.workspace / "preview.mp4").exists())

    def test_paths_must_stay_inside_workspace_and_output_must_be_new(self):
        with self.assertRaisesRegex(ValueError, "outside"):
            render_remotion(
                "preview", workspace=self.workspace, props_path=self.props,
                output_path=self.workspace.parent / "escape.mp4",
            )
        existing = self.workspace / "existing.mp4"
        existing.write_bytes(b"keep")
        with self.assertRaisesRegex(FileExistsError, "refusing to overwrite"):
            render_remotion(
                "preview", workspace=self.workspace, props_path=self.props,
                output_path=existing,
            )

    def test_unsupported_operation_is_rejected_before_process_creation(self):
        with patch("intelligence.services.remotion_runner.subprocess.Popen") as popen:
            with self.assertRaisesRegex(ValueError, "operation"):
                render_remotion(
                    "final", workspace=self.workspace, props_path=self.props,
                    output_path=self.workspace / "final.mp4",
                )
        popen.assert_not_called()

    def test_provider_secrets_are_removed_from_child_environment(self):
        seen = {}

        def popen(command, **kwargs):
            seen.update(kwargs["env"])
            return FakeProcess(command)

        with patch.dict(os.environ, {"OPENROUTER_API_KEY": "secret", "GROQ_API_KEY": "secret"}):
            with self._patched(popen):
                render_remotion(
                    "preview", workspace=self.workspace, props_path=self.props,
                    output_path=self.workspace / "preview.mp4",
                )
        self.assertNotIn("OPENROUTER_API_KEY", seen)
        self.assertNotIn("GROQ_API_KEY", seen)
        self.assertEqual(seen["REMOTION_TELEMETRY_DISABLED"], "1")

    def test_timeout_kills_worker_and_reports_bounded_error(self):
        processes = []

        def popen(command, **kwargs):
            process = FakeProcess(command, timeout=True)
            processes.append(process)
            return process

        with self._patched(popen):
            with self.assertRaisesRegex(RemotionRenderError, "timed out"):
                render_remotion(
                    "preview", workspace=self.workspace, props_path=self.props,
                    output_path=self.workspace / "preview.mp4",
                )
        self.assertTrue(processes[0].killed)


if __name__ == "__main__":
    unittest.main()

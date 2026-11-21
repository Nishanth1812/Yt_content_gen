"""The script-build CLI wires intent and local analytics evidence into the build."""

import json
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from pipeline import sideplot
from pipeline.sideplot import main
from pipeline.sideplot_feedback import unavailable

_CUES = unavailable("offline CLI test", status="disabled")


class SideplotCliIntentTests(unittest.TestCase):
    def _run(self, *extra: str):
        result = SimpleNamespace(package_path=Path("package.json"), research={}, output_dir=Path("out"))
        with patch(
            "pipeline.sideplot.planning_cues",
            return_value=_CUES,
        ), patch("pipeline.sideplot.build_from_script", return_value=result) as build:
            code = main(["--script", "story.txt", "--dry-run", *extra])
        return code, build.call_args.kwargs

    def test_default_leaves_intent_undeclared(self):
        code, kwargs = self._run()
        self.assertEqual(code, 0)
        self.assertIsNone(kwargs["fiction"])

    def test_fiction_flag_declares_intent(self):
        code, kwargs = self._run("--fiction")
        self.assertEqual(code, 0)
        self.assertIs(kwargs["fiction"], True)

    def test_factual_flag_declares_intent(self):
        code, kwargs = self._run("--factual")
        self.assertEqual(code, 0)
        self.assertIs(kwargs["fiction"], False)

    def test_conflicting_flags_are_rejected(self):
        with self.assertRaises(SystemExit) as caught:
            self._run("--fiction", "--factual")
        self.assertEqual(caught.exception.code, 2)

    def test_intent_flags_are_rejected_for_package_runs(self):
        result = SimpleNamespace(output_dir=Path("out"))
        with patch("pipeline.sideplot.run_sideplot", return_value=result):
            with self.assertRaises(SystemExit) as caught:
                main(["--package", "p.json", "--fiction"])
        self.assertEqual(caught.exception.code, 2)

    def test_cli_never_writes_the_analytics_block_itself(self):
        # The runner owns that write, on every call path; a second CLI write
        # would be a late duplicate and could disagree with the plan.
        self.assertFalse(hasattr(sideplot, "record_analytics"))

    def test_package_run_passes_cues_to_the_runner_without_a_second_write(self):
        with TemporaryDirectory() as folder:
            build_report = Path(folder) / "build_report.json"
            original = {"status": "READY_FOR_REVIEW"}
            build_report.write_text(json.dumps(original), encoding="utf-8")
            output = StringIO()
            with patch(
                "pipeline.sideplot.planning_cues", return_value=_CUES,
            ), patch("pipeline.sideplot.run_sideplot", return_value=Path(folder)) as runner, \
                    redirect_stdout(output):
                code = main(["--package", "p.json"])
            stored = json.loads(build_report.read_text(encoding="utf-8"))

        self.assertEqual(code, 0)
        self.assertIn("planning: offline CLI test", output.getvalue())
        runner.assert_called_once()
        self.assertIs(runner.call_args.kwargs["cues"], _CUES)
        self.assertEqual(stored, original, "CLI must not add analytics after the runner")

    def test_script_run_passes_cues_to_the_builder_without_a_second_write(self):
        with TemporaryDirectory() as folder:
            build_report = Path(folder) / "build_report.json"
            original = {"status": "READY_FOR_REVIEW"}
            build_report.write_text(json.dumps(original), encoding="utf-8")
            result = SimpleNamespace(package_path=Path("package.json"), research={}, output_dir=Path(folder))
            with patch(
                "pipeline.sideplot.planning_cues", return_value=_CUES,
            ), patch("pipeline.sideplot.build_from_script", return_value=result) as build, \
                    redirect_stdout(StringIO()):
                code = main(["--script", "story.txt", "--dry-run"])
            stored = json.loads(build_report.read_text(encoding="utf-8"))

        self.assertEqual(code, 0)
        self.assertIs(build.call_args.kwargs["cues"], _CUES)
        self.assertEqual(stored, original, "CLI must not add analytics after the runner")


if __name__ == "__main__":
    unittest.main()

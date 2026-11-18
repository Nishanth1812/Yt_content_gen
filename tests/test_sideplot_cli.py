"""The script-build CLI wires explicit fiction/factual intent to the planner."""

import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from pipeline.sideplot import main
from pipeline.sideplot_feedback import unavailable


class SideplotCliIntentTests(unittest.TestCase):
    def _run(self, *extra: str):
        result = SimpleNamespace(package_path=Path("package.json"), research={}, output_dir=Path("out"))
        with patch(
            "pipeline.sideplot.planning_cues",
            return_value=unavailable("offline CLI test", status="disabled"),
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


if __name__ == "__main__":
    unittest.main()

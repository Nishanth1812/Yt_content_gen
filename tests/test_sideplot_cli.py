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
from pipeline.sideplot_build import load_approved_script
from pipeline.sideplot_feedback import unavailable

_CUES = unavailable("offline CLI test", status="disabled")


class SideplotCliIntentTests(unittest.TestCase):
    def _run(self, *extra: str):
        result = SimpleNamespace(package_path=Path("package.json"), research={}, output_dir=Path("out"))
        with patch(
            "pipeline.sideplot.planning_cues",
            return_value=_CUES,
        ), patch("pipeline.sideplot.build_from_script", return_value=result) as build, \
                patch("pipeline.sideplot._refresh_analytics", return_value=True):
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
                    patch("pipeline.sideplot.publish_upload"), \
                    patch("pipeline.sideplot._refresh_analytics", return_value=True), \
                    redirect_stdout(output):
                # Scratch root: the export is the default now, and this test is
                # about the runner's cues plumbing, not about exporting.
                code = main(["--package", "p.json", "--output-root", "scratch"])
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
                    patch("pipeline.sideplot._refresh_analytics", return_value=True), \
                    redirect_stdout(StringIO()):
                code = main(["--script", "story.txt", "--dry-run"])
            stored = json.loads(build_report.read_text(encoding="utf-8"))

        self.assertEqual(code, 0)
        self.assertIs(build.call_args.kwargs["cues"], _CUES)
        self.assertEqual(stored, original, "CLI must not add analytics after the runner")

    def test_approved_script_is_verified_before_legacy_builder(self):
        with TemporaryDirectory() as folder:
            handoff = Path(folder) / "prod-1"
            handoff.mkdir()
            script = handoff / "script.txt"
            script.write_text("Approved narration.", encoding="utf-8")
            (handoff / "approval.json").write_text(
                json.dumps({
                    "schema": "approved_script/v1",
                    "production_id": "prod-1",
                    "status": "approved",
                    "script_sha256": __import__("hashlib").sha256(
                        b"Approved narration."
                    ).hexdigest(),
                }),
                encoding="utf-8",
            )
            self.assertEqual(load_approved_script(handoff), script.resolve())

            result = SimpleNamespace(package_path=Path("package.json"), research={}, output_dir=Path("out"))
            with patch("pipeline.sideplot.planning_cues", return_value=_CUES), \
                    patch("pipeline.sideplot.build_from_script", return_value=result) as build, \
                    patch("pipeline.sideplot._refresh_analytics", return_value=True), \
                    patch("pipeline.sideplot.publish_upload"), \
                    redirect_stdout(StringIO()):
                code = main(["--approved-script", str(handoff), "--fiction", "--dry-run"])
            self.assertEqual(code, 0)
            self.assertEqual(build.call_args.args[0], script.resolve())

    def test_approved_script_rejects_modified_narration_before_build(self):
        with TemporaryDirectory() as folder:
            handoff = Path(folder) / "prod-1"
            handoff.mkdir()
            (handoff / "script.txt").write_text("Modified narration.", encoding="utf-8")
            (handoff / "approval.json").write_text(
                json.dumps({
                    "schema": "approved_script/v1",
                    "production_id": "prod-1",
                    "status": "approved",
                    "script_sha256": "0" * 64,
                }),
                encoding="utf-8",
            )
            with patch("pipeline.sideplot._refresh_analytics", return_value=True), \
                    patch("pipeline.sideplot.build_from_script") as build, \
                    redirect_stdout(StringIO()):
                code = main(["--approved-script", str(handoff), "--dry-run"])
            self.assertEqual(code, 1)
            build.assert_not_called()


class SideplotCliExportTests(unittest.TestCase):
    """The CLI exports the minimal upload package by default, including when
    ``--output-root`` is given; ``--videos-root`` overrides the destination.
    Everything is mocked: nothing renders and nothing is copied for real."""

    def _script_run(self, *extra: str):
        result = SimpleNamespace(
            package_path=Path("package.json"), research={}, output_dir=Path("out")
        )
        output = StringIO()
        with patch(
            "pipeline.sideplot.planning_cues", return_value=_CUES
        ), patch("pipeline.sideplot.build_from_script", return_value=result), \
                patch("pipeline.sideplot.publish_upload") as publish, \
                patch("pipeline.sideplot._refresh_analytics", return_value=True), \
                redirect_stdout(output):
            code = main(["--script", "story.txt", *extra])
        return code, publish, output

    def _package_run(self, *extra: str):
        output = StringIO()
        with patch(
            "pipeline.sideplot.planning_cues", return_value=_CUES
        ), patch("pipeline.sideplot.run_sideplot", return_value=Path("out")), \
                patch("pipeline.sideplot.publish_upload") as publish, \
                patch("pipeline.sideplot._refresh_analytics", return_value=True), \
                redirect_stdout(output):
            code = main(["--package", "p.json", *extra])
        return code, publish, output

    def test_script_run_exports_by_default(self):
        code, publish, output = self._script_run()
        self.assertEqual(code, 0)
        publish.assert_called_once_with(Path("out"), None)
        self.assertIn("upload:", output.getvalue())
        self.assertIn("out", output.getvalue())

    def test_script_run_with_output_root_still_exports(self):
        code, publish, output = self._script_run("--output-root", "scratch")
        self.assertEqual(code, 0)
        publish.assert_called_once_with(Path("out"), None)
        self.assertIn("upload:", output.getvalue())

    def test_script_run_with_output_root_and_publish_exports_once(self):
        code, publish, _ = self._script_run("--output-root", "scratch", "--publish")
        self.assertEqual(code, 0)
        publish.assert_called_once_with(Path("out"), None)

    def test_videos_root_requests_the_export(self):
        code, publish, _ = self._script_run("--videos-root", "exports")
        self.assertEqual(code, 0)
        publish.assert_called_once_with(Path("out"), Path("exports"))

    def test_publish_and_videos_root_export_a_single_copy(self):
        code, publish, _ = self._script_run("--publish", "--videos-root", "exports")
        self.assertEqual(code, 0)
        publish.assert_called_once_with(Path("out"), Path("exports"))

    def test_dry_run_never_exports(self):
        code, publish, _ = self._script_run("--dry-run")
        self.assertEqual(code, 0)
        publish.assert_not_called()

    def test_package_run_exports_by_default(self):
        code, publish, output = self._package_run()
        self.assertEqual(code, 0)
        publish.assert_called_once_with(Path("out"), None)
        self.assertIn("upload:", output.getvalue())

    def test_package_run_with_output_root_still_exports(self):
        code, publish, _ = self._package_run("--output-root", "scratch")
        self.assertEqual(code, 0)
        publish.assert_called_once_with(Path("out"), None)

    def test_package_run_dry_run_never_exports(self):
        code, publish, _ = self._package_run("--dry-run")
        self.assertEqual(code, 0)
        publish.assert_not_called()


if __name__ == "__main__":
    unittest.main()

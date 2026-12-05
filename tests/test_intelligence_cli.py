"""The operator CLI stays inert by default and wires the agentic workflow explicitly."""

import io
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from intelligence.__main__ import main
from intelligence.models import ProviderConfigurationError


def _dirs(folder):
    root = Path(folder)
    return {
        "root": root,
        "work": root / "Work",
        "cache": root / "Cache",
        "videos": root / "Videos",
    }


def _forbidden():
    return Mock(side_effect=AssertionError("dependency must not be called"))


def _sourced_dossier(slice_name="trend_demand", *, sources=True):
    evidence = {
        "source_id": "src-1",
        "canonical_url": "https://example.com/source",
        "title": "A source",
        "publisher": "Example",
        "fetched_at": "2026-11-26T00:00:00Z",
        "excerpt": "A cited extract",
        "content_hash": "a" * 64,
        "access_method": "read_only_adapter",
        "reliability": "high",
    }
    return {
        "run_id": "research-run",
        "slice": slice_name,
        "sources": [evidence] if sources else [],
        "opportunities": (
            [{"opportunity_id": "opp-1", "premise": "A sourced signal", "source_ids": ["src-1"]}]
            if sources
            else []
        ),
    }


def _write_report(folder, *, dossiers, schema="sideplot_research_job/v1"):
    path = Path(folder) / "research.json"
    payload = {
        "schema": schema,
        "run_id": "research-run",
        "status": "ready",
        "dossiers": dossiers,
    }
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


class IntelligenceCliTests(unittest.TestCase):
    def test_legacy_default_skips_without_store_scope_model_or_file_touch(self):
        with tempfile.TemporaryDirectory() as folder:
            layout = _dirs(folder)
            stdout, stderr = io.StringIO(), io.StringIO()
            with patch("intelligence.__main__.sideplot_dirs", return_value=layout) as dirs:
                code = main(
                    [],
                    environ={},  # no SIDEPLOT_MODE => legacy default
                    runner=_forbidden(),
                    store_factory=_forbidden(),
                    scope_factory=_forbidden(),
                    model_factory=_forbidden(),
                    stdout=stdout,
                    stderr=stderr,
                )
            self.assertEqual(code, 0)
            self.assertIn("skipped", stdout.getvalue())
            self.assertIn("legacy_mode_default", stdout.getvalue())
            dirs.assert_not_called()
            for key in ("work", "cache", "videos"):
                self.assertFalse(layout[key].exists(), f"legacy mode touched {key}")

    def test_agentic_flag_wires_ids_paths_and_injected_dependencies(self):
        with tempfile.TemporaryDirectory() as folder:
            layout = _dirs(folder)
            handoff = layout["work"] / "agentic" / "handoffs" / "prod-7" / "script.txt"
            runner = Mock(
                return_value={
                    "status": "approved",
                    "run_id": "run-7",
                    "production_id": "prod-7",
                    "handoff_path": str(handoff),
                }
            )
            store_factory, scope_factory, model_factory = Mock(), Mock(), Mock()
            stdout, stderr = io.StringIO(), io.StringIO()
            code = main(
                ["--agentic", "--run-id", "run-7", "--production-id", "prod-7"],
                environ={"OPENROUTER_API_KEY": "sk-should-not-print"},
                runner=runner,
                store_factory=store_factory,
                scope_factory=scope_factory,
                model_factory=model_factory,
                dirs=layout,
                stdout=stdout,
                stderr=stderr,
            )
            self.assertEqual(code, 0)
            kwargs = runner.call_args.kwargs
            self.assertEqual(kwargs["run_id"], "run-7")
            self.assertEqual(kwargs["production_id"], "prod-7")
            self.assertIs(kwargs["model_factory"], model_factory)
            self.assertEqual(kwargs["environ"]["SIDEPLOT_MODE"], "agentic")
            self.assertIsNone(kwargs["research_dossier"])
            self.assertEqual(
                Path(kwargs["output_root"]), layout["work"] / "agentic" / "handoffs"
            )
            store_factory.assert_called_once_with(
                layout["cache"] / "agentic" / "checkpoints"
            )
            scope_factory.assert_called_once_with(layout["work"] / "agentic" / "tools")
            self.assertTrue((layout["work"] / "agentic" / "tools").is_dir())
            self.assertIn("approved", stdout.getvalue())
            self.assertIn(str(handoff), stdout.getvalue())
            self.assertNotIn("sk-should-not-print", stdout.getvalue() + stderr.getvalue())

    def test_environment_opt_in_generates_a_run_id_for_fresh_state(self):
        with tempfile.TemporaryDirectory() as folder:
            layout = _dirs(folder)
            runner = Mock(return_value={"status": "approved", "run_id": "generated-run"})
            with patch(
                "intelligence.__main__.uuid.uuid4",
                return_value=SimpleNamespace(hex="generated-run"),
            ):
                code = main(
                    ["--production-id", "prod-8"],
                    environ={"SIDEPLOT_MODE": "agentic"},
                    runner=runner,
                    store_factory=Mock(),
                    scope_factory=Mock(),
                    model_factory=Mock(),
                    dirs=layout,
                    stdout=io.StringIO(),
                    stderr=io.StringIO(),
                )
            self.assertEqual(code, 0)
            self.assertEqual(runner.call_args.kwargs["run_id"], "generated-run")
            self.assertEqual(runner.call_args.kwargs["production_id"], "prod-8")

    def test_agentic_mode_requires_a_production_id_before_any_dependency(self):
        with tempfile.TemporaryDirectory() as folder:
            layout = _dirs(folder)
            stderr = io.StringIO()
            code = main(
                ["--agentic"],
                environ={},
                runner=_forbidden(),
                store_factory=_forbidden(),
                scope_factory=_forbidden(),
                model_factory=_forbidden(),
                dirs=layout,
                stdout=io.StringIO(),
                stderr=stderr,
            )
            self.assertEqual(code, 2)
            self.assertIn("--production-id", stderr.getvalue())
            for key in ("work", "cache", "videos"):
                self.assertFalse(layout[key].exists(), f"missing id touched {key}")

    def test_provider_configuration_error_propagates_without_leaking_the_key(self):
        with tempfile.TemporaryDirectory() as folder:
            layout = _dirs(folder)
            stderr = io.StringIO()
            runner = Mock(
                side_effect=ProviderConfigurationError("OPENROUTER_API_KEY is not set")
            )
            code = main(
                ["--run-id", "run-9", "--production-id", "prod-9"],
                environ={
                    "SIDEPLOT_MODE": "agentic",
                    "OPENROUTER_API_KEY": "sk-secret-abc",
                },
                runner=runner,
                store_factory=Mock(),
                scope_factory=Mock(),
                model_factory=Mock(),
                dirs=layout,
                stdout=io.StringIO(),
                stderr=stderr,
            )
            self.assertEqual(code, 1)
            self.assertIn("OPENROUTER_API_KEY is not set", stderr.getvalue())
            self.assertNotIn("sk-secret-abc", stderr.getvalue())

    def test_workflow_reported_config_failure_exits_non_zero(self):
        with tempfile.TemporaryDirectory() as folder:
            layout = _dirs(folder)
            stderr = io.StringIO()
            runner = Mock(
                return_value={
                    "status": "failed_permanent",
                    "error": "groq SDK is not installed",
                    "run_id": "run-10",
                }
            )
            code = main(
                ["--agentic", "--run-id", "run-10", "--production-id", "prod-10"],
                environ={},
                runner=runner,
                store_factory=Mock(),
                scope_factory=Mock(),
                model_factory=Mock(),
                dirs=layout,
                stdout=io.StringIO(),
                stderr=stderr,
            )
            self.assertEqual(code, 1)
            self.assertIn("groq SDK is not installed", stderr.getvalue())

    def test_unapproved_status_is_not_reported_as_success(self):
        with tempfile.TemporaryDirectory() as folder:
            layout = _dirs(folder)
            stderr = io.StringIO()
            runner = Mock(
                return_value={"status": "held_budget", "error": "shared ceiling", "run_id": "r"}
            )
            code = main(
                ["--agentic", "--run-id", "r", "--production-id", "p"],
                environ={},
                runner=runner,
                store_factory=Mock(),
                scope_factory=Mock(),
                model_factory=Mock(),
                dirs=layout,
                stdout=io.StringIO(),
                stderr=stderr,
            )
            self.assertEqual(code, 1)
            self.assertIn("held_budget", stderr.getvalue())


class ResearchReportCliTests(unittest.TestCase):
    def test_source_backed_trend_dossier_is_selected_and_passed_to_runner(self):
        with tempfile.TemporaryDirectory() as folder:
            layout = _dirs(folder)
            report = _write_report(
                folder,
                dossiers=[
                    _sourced_dossier("competitor_format"),
                    _sourced_dossier("trend_demand"),
                ],
            )
            runner = Mock(return_value={"status": "approved"})
            code = main(
                [
                    "--agentic",
                    "--run-id",
                    "r-report",
                    "--production-id",
                    "p-report",
                    "--research-report",
                    str(report),
                ],
                environ={},
                runner=runner,
                store_factory=Mock(),
                scope_factory=Mock(),
                model_factory=Mock(),
                dirs=layout,
                stdout=io.StringIO(),
                stderr=io.StringIO(),
            )
            self.assertEqual(code, 0)
            dossier = runner.call_args.kwargs["research_dossier"]
            self.assertEqual(dossier.slice, "trend_demand")
            self.assertEqual(dossier.sources[0].source_id, "src-1")

    def test_malformed_report_fails_before_any_dependency_or_path_is_created(self):
        with tempfile.TemporaryDirectory() as folder:
            layout = _dirs(folder)
            report = Path(folder) / "bad.json"
            report.write_text("{not json", encoding="utf-8")
            stderr = io.StringIO()
            code = main(
                ["--agentic", "--production-id", "p", "--research-report", str(report)],
                environ={},
                runner=_forbidden(),
                store_factory=_forbidden(),
                scope_factory=_forbidden(),
                model_factory=_forbidden(),
                dirs=layout,
                stdout=io.StringIO(),
                stderr=stderr,
            )
            self.assertNotEqual(code, 0)
            self.assertIn("research report", stderr.getvalue())
            for key in ("work", "cache", "videos"):
                self.assertFalse(layout[key].exists(), f"bad report touched {key}")

    def test_report_without_a_source_backed_trend_dossier_fails_closed(self):
        with tempfile.TemporaryDirectory() as folder:
            layout = _dirs(folder)
            payloads = (
                {"schema": "wrong/v1", "dossiers": [_sourced_dossier()]},
                {
                    "schema": "sideplot_research_job/v1",
                    "dossiers": [_sourced_dossier("trend_demand", sources=False)],
                },
                {"schema": "sideplot_research_job/v1", "dossiers": []},
            )
            for payload in payloads:
                with self.subTest(schema=payload["schema"], dossiers=payload["dossiers"]):
                    report = Path(folder) / "no-source.json"
                    report.write_text(json.dumps(payload), encoding="utf-8")
                    stderr = io.StringIO()
                    code = main(
                        [
                            "--agentic",
                            "--production-id",
                            "p",
                            "--research-report",
                            str(report),
                        ],
                        environ={},
                        runner=_forbidden(),
                        store_factory=_forbidden(),
                        scope_factory=_forbidden(),
                        model_factory=_forbidden(),
                        dirs=layout,
                        stdout=io.StringIO(),
                        stderr=stderr,
                    )
                    self.assertNotEqual(code, 0)
                    self.assertIn("research report", stderr.getvalue())


if __name__ == "__main__":
    unittest.main()

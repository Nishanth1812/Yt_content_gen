import contextlib
import io
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from pipeline.clips.__main__ import main


class ClipsCliTests(unittest.TestCase):
    def test_resume_rejects_new_editorial_options(self):
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr), self.assertRaises(SystemExit) as result:
            main(["--resume", "run-1", "--max-clips-per-source", "3"])
        self.assertEqual(result.exception.code, 2)
        self.assertIn("--resume", stderr.getvalue())

    def test_kind_override_belongs_to_single_url(self):
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr), self.assertRaises(SystemExit) as result:
            main(["--urls", "mixed.txt", "--kind", "gaming"])
        self.assertEqual(result.exception.code, 2)
        self.assertIn("--kind", stderr.getvalue())

    def test_single_url_reports_paths_even_when_part_of_the_run_failed(self):
        summary = SimpleNamespace(
            run_id="run-test",
            exported=(Path("Video_1"),),
            reused=(),
            failures=("source: render failed",),
            no_qualifying=(),
            report_path=Path("report.json"),
        )
        output = io.StringIO()
        with patch("pipeline.clips.runner.run_clips", return_value=summary) as run:
            with patch("pipeline.clips.__main__.load_environment"):
                with contextlib.redirect_stdout(output), contextlib.redirect_stderr(io.StringIO()):
                    result = main(["--url", "https://youtu.be/abcdefghijk", "--kind", "gaming"])
        self.assertEqual(result, 1)
        self.assertEqual(run.call_args.args[0].sources[0].video_id, "abcdefghijk")
        self.assertEqual(run.call_args.args[0].sources[0].kind, "gaming")
        self.assertIn("Video_1", output.getvalue())
        self.assertIn("report.json", output.getvalue())

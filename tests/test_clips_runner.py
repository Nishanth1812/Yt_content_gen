"""Unit tests for the clips runner.

All stage modules (acquire, transcribe, select, render) are stubbed by patching
the runner's lazy import functions, so the tests are offline and deterministic.
"""

import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from filelock import FileLock

from pipeline.artifacts import atomic_write_json, file_hash
from pipeline.clips import runner


# --------------------------------------------------------------------------- #
# Stubs
# --------------------------------------------------------------------------- #


class StubSource:
    def __init__(self, video_id="vidA", url="https://youtu.be/" + "vidA", **kw):
        self.video_id = video_id
        self.url = url
        self.kind = kw.get("kind")
        self.local_path = kw.get("local_path")
        self.creator = kw.get("creator")
        self.title = kw.get("title")


class StubMedia:
    def __init__(self, video_id="vidA", path=None, duration_seconds=60.0,
                 has_audio=True, sha256="sha", kind="gaming", creator="creator",
                 title="title"):
        self.video_id = video_id
        self.url = ""
        self.kind = kind
        self.creator = creator
        self.title = title
        self.path = path
        self.duration_seconds = duration_seconds
        self.has_audio = has_audio
        self.sha256 = sha256


class StubWindow:
    def __init__(self, video_id="vidA", mode="spoken", start_ms=0, end_ms=30000,
                 rank=1, reason="some reason", evidence=()):
        self.video_id = video_id
        self.mode = mode
        self.start_ms = start_ms
        self.end_ms = end_ms
        self.rank = rank
        self.reason = reason
        self.evidence = evidence


class StubSelectionResult:
    def __init__(self, windows=(), errors=()):
        self.windows = tuple(windows)
        self.errors = tuple(errors)


class StubTranscript:
    pass


class StubRendered:
    def __init__(self, master, cover):
        self.master = master
        self.cover = cover
        self.video_id = "vidA"
        self.warnings = ()


class StubQA:
    def __init__(self, errors=(), warnings=(), holds=()):
        self.errors = tuple(errors)
        self.warnings = tuple(warnings)
        self.holds = tuple(holds)

    @property
    def passed(self):
        return not self.errors and not self.holds


class ClipsRunnerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="clips_runner_test_"))
        self.working_root = self.tmp / "Working"
        self.videos_root = self.tmp / "Videos"
        self.master = self._write_file("master.mp4", b"master-bytes")
        self.cover = self._write_file("cover.jpg", b"cover-bytes")
        self._install_stubs()

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    # -- helpers ---------------------------------------------------------- #

    def _write_file(self, name, content=b"x"):
        path = self.tmp / name
        path.write_bytes(content)
        return path

    def _options(self, **kw):
        kw.setdefault("output_root", self.tmp)
        return runner.RunOptions(**kw)

    def _install_stubs(self, **overrides):
        self.sources_calls = []
        self.acquire = overrides.get("acquire", lambda source, work_dir: StubMedia(path=self.master))
        self.transcribe = overrides.get("transcribe", lambda media, work_dir: StubTranscript())
        self.select = overrides.get("select", lambda media, transcript, max_clips, work_dir: StubSelectionResult(windows=(StubWindow(),)))
        self.render_clip = overrides.get("render_clip", lambda media, transcript, window, work_dir: StubRendered(self.master, self.cover))
        self.validate = overrides.get("validate", lambda rendered, window: StubQA())
        self.format_metadata = overrides.get("format_metadata", lambda media, window, credit_line: "Youtube title\n\nDescription text")

        def acquire_spy(source, work_dir):
            self.sources_calls.append(source)
            return self.acquire(source, work_dir)

        sources_ns = SimpleNamespace(acquire_source=acquire_spy)
        selection_ns = SimpleNamespace(
            transcribe_source=lambda media, work_dir: self.transcribe(media, work_dir),
            select_clips=lambda media, transcript, max_clips, work_dir: self.select(media, transcript, max_clips, work_dir),
        )
        render_ns = SimpleNamespace(
            render_clip=lambda media, transcript, window, work_dir: self.render_clip(media, transcript, window, work_dir),
            validate_clip=lambda rendered, window: self.validate(rendered, window),
            format_metadata=lambda media, window, credit_line, **kwargs: self.format_metadata(media, window, credit_line),
        )
        patchers = (
            patch.object(runner, "_import_sources", lambda: sources_ns),
            patch.object(runner, "_import_selection", lambda: selection_ns),
            patch.object(runner, "_import_render", lambda: render_ns),
        )
        for patcher in patchers:
            patcher.start()
            self.addCleanup(patcher.stop)

    def _make_state(self, run_id, candidates=()):
        run_dir = self.working_root / "runs" / run_id
        run_dir.mkdir(parents=True, exist_ok=True)
        atomic_write_json(run_dir / "state.json", {
            "schema_version": 1,
            "run_id": run_id,
            "stages": {name: {"status": "pending", "error": None} for name in runner.CLIPS_STAGES},
            "sources": {},
            "candidates": [],
        })
        for record in candidates:
            atomic_write_json(run_dir / "candidates" / f"{record['name']}.json", record)
        return run_dir

    def _make_export_folder(self, name="Video_2"):
        folder = self.videos_root / name
        folder.mkdir(parents=True, exist_ok=True)
        for file_name in runner.EXPORT_FILES:
            (folder / file_name).write_bytes(f"{name}-{file_name}".encode())
        return folder

    # -- tests ------------------------------------------------------------ #

    def test_resume_reloads_its_saved_inputs_and_only_retries_failed_sources(self):
        attempts = []

        def acquire(source, work_dir):
            attempts.append(source.video_id)
            if source.video_id == "vidB" and attempts.count("vidB") == 1:
                raise OSError("temporarily unavailable")
            return StubMedia(video_id=source.video_id, path=self.master)

        self._install_stubs(acquire=acquire)
        first = runner.run_clips(self._options(sources=(StubSource("vidA"), StubSource("vidB"))))
        self.assertEqual(len(first.exported), 1)
        self.assertEqual(len(first.failures), 1)
        resumed = runner.run_clips(self._options(resume_run_id=first.run_id))
        self.assertEqual(attempts, ["vidA", "vidB", "vidB"])
        self.assertEqual(len(resumed.reused), 1)
        self.assertEqual(len(resumed.exported), 1)
        self.assertEqual(resumed.failures, ())

    def test_resume_id_cannot_escape_its_runs_directory(self):
        with self.assertRaisesRegex(ValueError, "invalid clips run ID"):
            runner.run_clips(self._options(resume_run_id="../elsewhere"))

    def test_successful_run_exports_three_file_folders(self):
        summary = runner.run_clips(self._options(sources=(StubSource(),)))

        self.assertTrue(summary.run_id)
        self.assertEqual(len(summary.exported), 1)
        folder = summary.exported[0]
        self.assertEqual(folder, self.videos_root / "Video_1")
        self.assertEqual(set(os.listdir(folder)), {"master.mp4", "cover.jpg", "metadata.txt"})
        self.assertEqual((folder / "metadata.txt").read_text(encoding="utf-8"), "Youtube title\n\nDescription text")
        self.assertEqual(summary.failures, ())
        proof = summary.report_path.parent / "candidates" / "Video_1.json"
        evidence = json.loads(proof.read_text(encoding="utf-8"))
        self.assertTrue(evidence["passed"])
        self.assertEqual(evidence["master_sha256"], file_hash(folder / "master.mp4"))
        self.assertEqual(summary.no_qualifying, ())
        self.assertEqual(summary.reused, ())
        self.assertTrue(Path(summary.report_path).is_file())
        report = json.loads(Path(summary.report_path).read_text(encoding="utf-8"))
        self.assertEqual(report["exported"], [str(folder)])

    def test_failed_source_does_not_block_successful_one(self):
        def acquire(source, work_dir):
            if source.video_id == "bad":
                raise RuntimeError("acquire boom")
            return StubMedia(video_id=source.video_id)

        self._install_stubs(acquire=acquire)
        summary = runner.run_clips(self._options(
            sources=(StubSource("bad"), StubSource("good")),
        ))

        self.assertEqual(len(summary.exported), 1)
        self.assertTrue(any("bad" in failure and "acquire failed" in failure
                            for failure in summary.failures))
        self.assertNotIn("good", summary.no_qualifying)

    def test_zero_clip_run_is_a_normal_outcome(self):
        self._install_stubs(select=lambda *args: StubSelectionResult(windows=()))
        summary = runner.run_clips(self._options(sources=(StubSource("vidA"),)))
        self.assertEqual(summary.exported, ())
        self.assertEqual(summary.failures, ())
        self.assertEqual(summary.no_qualifying, ("vidA",))

    def test_asr_failure_still_exports_visual_candidates(self):
        def transcribe(media, work_dir):
            raise RuntimeError("asr unavailable")

        self._install_stubs(transcribe=transcribe)
        summary = runner.run_clips(self._options(sources=(StubSource(),)))

        self.assertEqual(len(summary.exported), 1)
        self.assertTrue(any("transcribe failed" in failure for failure in summary.failures))

    def test_qa_failure_blocks_export(self):
        self._install_stubs(validate=lambda rendered, window: StubQA(errors=("bad cut",)))
        summary = runner.run_clips(self._options(sources=(StubSource(),)))
        self.assertEqual(summary.exported, ())
        self.assertTrue(any("QA failed" in failure for failure in summary.failures))

    def test_global_dedup_suppresses_repeated_video(self):
        first = runner.run_clips(self._options(sources=(StubSource("vidA"),)))
        self.assertEqual(len(first.exported), 1)
        second = runner.run_clips(self._options(sources=(StubSource("vidA"),)))
        self.assertEqual(second.exported, ())
        self.assertEqual(second.reused, first.exported)

    def test_within_source_dedup_covers_overlap(self):
        def select(media, transcript, max_clips, work_dir):
            return StubSelectionResult(windows=(
                StubWindow(start_ms=0, end_ms=30000),
                StubWindow(start_ms=2000, end_ms=32000),  # overlaps the first
            ))

        self._install_stubs(select=select)
        summary = runner.run_clips(self._options(sources=(StubSource(),)))
        self.assertEqual(len(summary.exported), 1)

    def test_options_validation(self):
        for value in (0, 11, -1):
            with self.assertRaises(ValueError):
                runner.run_clips(self._options(max_clips_per_source=value))

    def test_resume_rejects_new_options(self):
        run_id = "clips-test-reject"
        self._make_state(run_id)
        with self.assertRaises(ValueError):
            runner.run_clips(self._options(
                resume_run_id=run_id,
                sources=(StubSource(),),
            ))
        with self.assertRaises(ValueError):
            runner.run_clips(self._options(resume_run_id="clips-missing"))

    def test_interrupted_promotion_reconciled_on_resume(self):
        # Folder exists intact (rename done) but the terminal record is gone.
        folder = self._make_export_folder("Video_2")
        run_id = "clips-test-interrupted"
        self._make_state(run_id, candidates=(
            {"name": "Video_2", "video_id": "vidA", "start_ms": 0, "end_ms": 30000,
             "folder": str(folder), "status": "staged"},
        ))
        summary = runner.run_clips(self._options(resume_run_id=run_id))
        self.assertEqual(summary.exported, ())
        self.assertIn(folder, summary.reused)
        # The interrupted folder was reconciled, not duplicated or overwritten.
        self.assertEqual(set(os.listdir(self.videos_root)), {"Video_2"})

    def test_corrupt_resume_artifacts_fail_loudly_without_overwrite(self):
        folder = self._make_export_folder("Video_2")
        (folder / "cover.jpg").unlink()
        run_id = "clips-test-corrupt"
        self._make_state(run_id, candidates=(
            {"name": "Video_2", "video_id": "vidA", "start_ms": 0, "end_ms": 30000,
             "folder": str(folder), "status": "promoted"},
        ))
        summary = runner.run_clips(self._options(resume_run_id=run_id))
        self.assertEqual(summary.exported, ())
        self.assertTrue(any("Video_2" in failure for failure in summary.failures))
        # Corrupt folder is not overwritten by a new export.
        self.assertFalse((folder / "cover.jpg").exists())
        self.assertEqual(set(os.listdir(self.videos_root)), {"Video_2"})

    def test_concurrent_invocation_is_blocked(self):
        # The channel lock lives in the work tree, so the export root stays a
        # clean list of finished video folders on every platform.
        lock_path = self.working_root / "clips.lock"
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        with FileLock(str(lock_path), timeout=1):
            with patch.object(runner, "CHANNEL_LOCK_TIMEOUT_SECONDS", 0.2):
                with self.assertRaises(RuntimeError):
                    runner.run_clips(self._options(sources=(StubSource(),)))


if __name__ == "__main__":
    unittest.main()

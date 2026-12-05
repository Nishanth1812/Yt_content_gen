"""Tests for read-only manifest performance summaries."""

import json
import tempfile
import unittest
from pathlib import Path

from pipeline.benchmark import summarize_manifests
from pipeline.run_state import RunState


def _complete(artifacts=()):
    return {"state": "complete", "attempt": 1, "operation_id": "op", "error": None, "artifacts": list(artifacts)}


def _write_state(run_dir, stages):
    state = {"schema_version": 2, "lane": "brief", "inputs_fingerprint": "f", "status": "complete",
             "stage_order": list(stages), "stages": stages}
    (run_dir / "run_state.json").write_text(json.dumps(state), encoding="utf-8")


def _legacy_brief_folder(run_dir):
    """A HEAD-era brief folder: legacy manifest with stage durations and a relative video."""
    run_dir.mkdir(parents=True)
    (run_dir / "final.mp4").write_bytes(b"x" * 9)
    legacy = {
        "schema_version": 1, "run_id": run_dir.name, "inputs": {"mode": "brief"},
        "stages": {
            "audio": {"status": "completed", "duration_seconds": 1.0, "cache_hit": False},
            "render": {"status": "completed", "duration_seconds": 9.0, "cache_hit": False},
        },
        "outputs": {"video": "final.mp4"},
    }
    raw = json.dumps(legacy).encode("utf-8")
    (run_dir / "manifest.json").write_bytes(raw)
    return raw


class TestBenchmark(unittest.TestCase):
    def test_summarizes_stage_medians_cache_hits_and_video_sizes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for index, render_seconds in enumerate((2.0, 4.0), start=1):
                run_dir = root / "Final Videos" / f"run-{index}"
                run_dir.mkdir(parents=True)
                video = run_dir / "short.mp4"
                video.write_bytes(b"video" * index)
                manifest = {
                    "run_id": f"run-{index}",
                    "stages": {
                        "audio": {
                            "status": "completed",
                            "duration_seconds": 1.0 + index,
                            "cache_hit": index == 2,
                        },
                        "render": {
                            "status": "completed",
                            "duration_seconds": render_seconds,
                            "cache_hit": False,
                        },
                    },
                    "outputs": {"video": str(video)},
                }
                (run_dir / "manifest.json").write_text(
                    json.dumps(manifest), encoding="utf-8"
                )

            summary = summarize_manifests(root)

        self.assertEqual(summary["run_count"], 2)
        self.assertEqual(summary["stage_medians_seconds"]["render"], 3.0)
        self.assertEqual(summary["cache_hits"], 1)
        self.assertEqual(summary["video_bytes"], 15)
        self.assertEqual(summary["invalid_manifests"], 0)

    def test_reads_v2_run_state_durations_resumes_and_render_size(self):
        """A brief run has no manifest.json: timings come from events.jsonl, size from artifacts."""
        with tempfile.TemporaryDirectory() as directory:
            run_dir = Path(directory) / "Final Videos" / "run-v2"
            run_dir.mkdir(parents=True)
            stage = lambda state, **extra: {"state": state, "attempt": 1, "operation_id": "op",
                                            "error": None, "artifacts": [], **extra}
            state = {
                "schema_version": 2, "lane": "brief", "inputs_fingerprint": "f", "status": "complete",
                "stage_order": ["audio", "render"],
                "stages": {
                    "audio": stage("complete"),
                    "render": stage("complete", artifacts=[
                        {"root": "final", "path": "final.mp4", "size": 11, "sha256": "x"}]),
                },
            }
            (run_dir / "run_state.json").write_text(json.dumps(state), encoding="utf-8")
            events = [
                {"event": "stage_completed", "stage": "audio", "duration_s": 2.0},
                {"event": "stage_resumed", "stage": "render"},
                {"event": "stage_completed", "stage": "render", "duration_s": 4.0},
            ]
            lines = [json.dumps(event) for event in events] + ["not json"]
            (run_dir / "events.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")

            summary = summarize_manifests(directory)

        self.assertEqual(summary["run_count"], 1)
        self.assertEqual(summary["invalid_manifests"], 0)
        self.assertEqual(summary["stage_medians_seconds"], {"audio": 2.0, "render": 4.0})
        self.assertEqual(summary["cache_hits"], 1)
        self.assertEqual(summary["video_bytes"], 11)

    def test_run_state_takes_precedence_over_legacy_manifest_in_the_same_folder(self):
        with tempfile.TemporaryDirectory() as directory:
            run_dir = Path(directory) / "Final Videos" / "run-both"
            run_dir.mkdir(parents=True)
            (run_dir / "manifest.json").write_text(
                json.dumps({"stages": {"render": {"duration_seconds": 9.0}}}), encoding="utf-8"
            )
            (run_dir / "run_state.json").write_text(
                json.dumps({"schema_version": 2, "stages": {}, "stage_order": []}), encoding="utf-8"
            )
            summary = summarize_manifests(directory)
        self.assertEqual(summary["run_count"], 1)
        self.assertEqual(summary["stage_medians_seconds"], {})

    def test_migrated_legacy_folder_keeps_its_durations_and_video(self):
        """A resume migrates a HEAD-era folder; benchmark must still report its legacy timings."""
        with tempfile.TemporaryDirectory() as directory:
            run_dir = Path(directory) / "Final Videos" / "run-legacy"
            raw = _legacy_brief_folder(run_dir)
            RunState.load_or_create(run_dir, lane="brief", inputs={"pipeline_version": 1})  # migration only

            summary = summarize_manifests(directory)
            legacy_bytes = (run_dir / "manifest.json").read_bytes()

        self.assertEqual(summary["run_count"], 1)
        self.assertEqual(summary["stage_medians_seconds"], {"audio": 1.0, "render": 9.0})
        self.assertEqual(summary["video_bytes"], 9)
        self.assertEqual(legacy_bytes, raw)  # the legacy file itself is never modified

    def test_migrated_legacy_fruit_folder_keeps_its_durations_and_video(self):
        """A HEAD-era Fruit folder (absolute ``outputs.video``) migrates and still reports timings."""
        fruit_order = ("trends", "scripts", "audio", "assets", "render", "qa", "package")
        with tempfile.TemporaryDirectory() as directory:
            run_dir = Path(directory) / "Final Videos" / "run-fruit"
            run_dir.mkdir(parents=True)
            video = run_dir / "Banana_HR_short.mp4"
            video.write_bytes(b"v" * 12)
            stage = {"status": "completed", "artifact": None, "cache_hit": False, "error": None,
                     "started_at": "2026-12-01T00:00:00+00:00",
                     "finished_at": "2026-12-01T00:00:00+00:00", "duration_seconds": 2.0}
            legacy = {
                "schema_version": 1, "run_id": run_dir.name,
                "created_at": "2026-12-01T00:00:00+00:00", "updated_at": "2026-12-01T00:00:00+00:00",
                "inputs": {"mode": "shorts", "content_lane": "surreal", "archetype_name": "Banana HR"},
                # HEAD's writer sorts keys, so the stage order is not in the file.
                "stages": {name: dict(stage, duration_seconds=float(index + 1))
                           for index, name in enumerate(fruit_order)},
                "outputs": {"video": str(video), "thumbnail": None, "metadata": None},
            }
            (run_dir / "manifest.json").write_text(
                json.dumps(legacy, sort_keys=True), encoding="utf-8")
            RunState.load_or_create(run_dir, lane="plotflicks", inputs={"pipeline_version": 1},
                                    stage_order=fruit_order)  # migration only

            summary = summarize_manifests(directory)

        self.assertEqual(summary["run_count"], 1)
        self.assertEqual(summary["invalid_manifests"], 0)
        self.assertEqual(
            summary["stage_medians_seconds"],
            {name: float(index + 1) for index, name in enumerate(fruit_order)},
        )
        self.assertEqual(summary["video_bytes"], 12)

    def test_migrated_folder_prefers_new_events_for_stages_it_has_measured(self):
        with tempfile.TemporaryDirectory() as directory:
            run_dir = Path(directory) / "Final Videos" / "run-mixed"
            _legacy_brief_folder(run_dir)
            RunState.load_or_create(run_dir, lane="brief", inputs={"pipeline_version": 1})
            event = {"event": "stage_completed", "stage": "render", "duration_s": 3.0}
            (run_dir / "events.jsonl").write_text(json.dumps(event) + "\n", encoding="utf-8")

            summary = summarize_manifests(directory)

        self.assertEqual(summary["stage_medians_seconds"], {"audio": 1.0, "render": 3.0})

    def test_video_is_found_in_a_stage_not_named_render(self):
        with tempfile.TemporaryDirectory() as directory:
            run_dir = Path(directory) / "Final Videos" / "run-encode"
            run_dir.mkdir(parents=True)
            _write_state(run_dir, {
                "assets": _complete([{"root": "assets", "path": "visuals/clip_01.mp4", "size": 50, "sha256": "a"}]),
                "encode": _complete([{"root": "final", "path": "final.mp4", "size": 14, "sha256": "b"}]),
            })

            summary = summarize_manifests(directory)

        # The assets clip is also an .mp4; the latest stage that recorded one wins over it.
        self.assertEqual(summary["video_bytes"], 14)

    def test_render_stage_video_wins_over_a_later_stage_video(self):
        with tempfile.TemporaryDirectory() as directory:
            run_dir = Path(directory) / "Final Videos" / "run-both-names"
            run_dir.mkdir(parents=True)
            _write_state(run_dir, {
                "render": _complete([{"root": "final", "path": "final.mp4", "size": 7, "sha256": "a"}]),
                "encode": _complete([{"root": "final", "path": "preview.mp4", "size": 99, "sha256": "b"}]),
            })

            summary = summarize_manifests(directory)

        self.assertEqual(summary["video_bytes"], 7)

    def test_empty_workspace_is_safe(self):
        with tempfile.TemporaryDirectory() as directory:
            summary = summarize_manifests(directory)
        self.assertEqual(summary["run_count"], 0)
        self.assertEqual(summary["stage_medians_seconds"], {})


if __name__ == "__main__":
    unittest.main()

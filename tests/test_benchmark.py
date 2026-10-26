"""Tests for read-only manifest performance summaries."""

import json
import tempfile
import unittest
from pathlib import Path

from pipeline.benchmark import summarize_manifests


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

    def test_empty_workspace_is_safe(self):
        with tempfile.TemporaryDirectory() as directory:
            summary = summarize_manifests(directory)
        self.assertEqual(summary["run_count"], 0)
        self.assertEqual(summary["stage_medians_seconds"], {})


if __name__ == "__main__":
    unittest.main()

"""Tests for the resumable content artifact layer."""

import json
import tempfile
import unittest
from pathlib import Path

from pipeline.artifacts import CacheStore, ContentLayout, RunManifest, content_hash
from pipeline.asset_manager import AssetManager
from core.config import PipelineConfig


class TestContentLayout(unittest.TestCase):
    def test_creates_requested_run_boundaries(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            layout = ContentLayout(Path(temp_dir))
            paths = layout.ensure_run("run-001")

            self.assertEqual(paths["scripts"], Path(temp_dir) / "Scripts" / "run-001")
            self.assertEqual(paths["assets"], Path(temp_dir) / "Assets" / "runs" / "run-001")
            self.assertEqual(paths["final"], Path(temp_dir) / "Final Videos" / "run-001")
            self.assertTrue(paths["scripts"].is_dir())
            self.assertTrue(paths["assets"].is_dir())
            self.assertTrue(paths["final"].is_dir())


class TestRunManifest(unittest.TestCase):
    def test_stage_updates_are_persisted_and_resumable(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            layout = ContentLayout(Path(temp_dir))
            manifest = RunManifest.create("run-002", layout, {"topic": "test"})
            manifest.start_stage("scripts")
            manifest.finish_stage("scripts", {"selected": "Scripts/run-002/selected.json"}, cache_hit=True)
            path = manifest.write()

            restored = RunManifest.load(path)
            self.assertEqual(restored.run_id, "run-002")
            self.assertEqual(restored.data["stages"]["scripts"]["status"], "completed")
            self.assertTrue(restored.data["stages"]["scripts"]["cache_hit"])
            self.assertEqual(restored.data["inputs"]["topic"], "test")

    def test_failed_stage_records_error(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            layout = ContentLayout(Path(temp_dir))
            manifest = RunManifest.create("run-003", layout)
            manifest.fail_stage("render", "encoder failed")

            self.assertEqual(manifest.data["stages"]["render"]["status"], "failed")
            self.assertEqual(manifest.data["stages"]["render"]["error"], "encoder failed")

    def test_custom_stages_are_registered(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            layout = ContentLayout(Path(temp_dir))
            manifest = RunManifest.create(
                "run-004", layout, {"mode": "clipnova"},
                stages=("fetch", "ingest", "render", "qa"),
            )
            self.assertEqual(
                tuple(manifest.data["stages"].keys()),
                ("fetch", "ingest", "render", "qa"),
            )
            self.assertEqual(
                manifest.data["stages"]["fetch"]["status"], "pending"
            )


class TestCacheStore(unittest.TestCase):
    def test_cache_round_trip_uses_stable_content_hash(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            cache = CacheStore(Path(temp_dir))
            key = cache.key_for("hello", {"voice": "test", "version": 1})
            cache.put_json(key, {"value": 42})

            self.assertEqual(cache.get_json(key), {"value": 42})
            self.assertEqual(key, cache.key_for("hello", {"version": 1, "voice": "test"}))
            self.assertEqual(len(content_hash("hello")), 64)

    def test_corrupt_cache_is_ignored(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            cache = CacheStore(Path(temp_dir))
            key = cache.key_for("bad")
            path = cache.path_for(key)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("not json", encoding="utf-8")

            self.assertIsNone(cache.get_json(key))


class TestPipelineDefaults(unittest.TestCase):
    def test_defaults_target_external_content_and_efficient_quality(self):
        self.assertEqual(Path(PipelineConfig.content_root).name.lower(), "content")
        self.assertEqual(PipelineConfig.video_preset, "quality")
        self.assertEqual(PipelineConfig.target_fps, 30)
        self.assertEqual(PipelineConfig.render_workers, 1)

    def test_asset_manager_defaults_to_content_asset_library(self):
        manager = AssetManager()
        self.assertEqual(Path(manager.assets_dir), Path(PipelineConfig.visuals_dir))


if __name__ == "__main__":
    unittest.main()

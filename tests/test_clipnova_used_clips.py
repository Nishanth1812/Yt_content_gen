"""Offline tests for the ClipNova used-clips registry."""

import tempfile
import unittest
from pathlib import Path

from pipeline.clipnova.models import ClipSource
from pipeline.clipnova.used_clips import (
    load_used_clip_keys,
    record_used_clip,
    source_key,
    used_clips_path,
)


class TestUsedClips(unittest.TestCase):
    def test_source_key_prefers_download_url(self):
        source = ClipSource(
            clip_id="yt-1", download_url="https://www.youtube.com/watch?v=abc"
        )
        self.assertEqual(source_key(source), "https://www.youtube.com/watch?v=abc")

    def test_source_key_falls_back_to_local_path(self):
        source = ClipSource(clip_id="local", local_path=Path("/tmp/clip.mp4"))
        self.assertEqual(source_key(source), str(Path("/tmp/clip.mp4")))

    def test_empty_registry_returns_empty_set(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            self.assertEqual(load_used_clip_keys(temp_dir), set())

    def test_record_appends_and_dedupes(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            source = ClipSource(
                clip_id="yt-1",
                download_url="https://www.youtube.com/watch?v=abc",
                title="Clip A",
            )
            record_used_clip(root, source)
            record_used_clip(root, source)

            keys = load_used_clip_keys(root)
            self.assertEqual(keys, {"https://www.youtube.com/watch?v=abc"})
            payload = used_clips_path(root).read_text(encoding="utf-8")
            self.assertIn("abc", payload)

    def test_corrupt_registry_returns_empty_set(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            path = used_clips_path(root)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("not json", encoding="utf-8")
            self.assertEqual(load_used_clip_keys(root), set())

"""Offline tests for the ClipNova clip URL list loader."""

import tempfile
import unittest
from pathlib import Path

from pipeline.clipnova.sources import ClipListError, load_clip_list


class TestClipListLoader(unittest.TestCase):
    def _write_list(self, root: Path, content: str) -> Path:
        path = root / "clips.txt"
        path.write_text(content, encoding="utf-8")
        return path

    def test_loads_urls_and_skips_blanks_and_comments(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = self._write_list(
                Path(temp_dir),
                "# comment\n\nhttps://example.com/video.mp4\nhttps://youtube.com/watch?v=abc\n",
            )

            sources = load_clip_list(path)

            self.assertEqual(len(sources), 2)
            self.assertEqual(sources[0].download_url, "https://example.com/video.mp4")
            self.assertTrue(sources[0].needs_download)
            self.assertEqual(sources[1].download_url, "https://youtube.com/watch?v=abc")

    def test_derived_clip_ids_are_unique(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = self._write_list(
                Path(temp_dir),
                "https://example.com/amazing-play\nhttps://example.com/amazing-play\n",
            )

            sources = load_clip_list(path)

            self.assertEqual(len(sources), 2)
            self.assertNotEqual(sources[0].clip_id, sources[1].clip_id)

    def test_url_without_meaningful_tail_gets_indexed_id(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = self._write_list(Path(temp_dir), "https://twitch.tv/clip/funny\n")

            sources = load_clip_list(path)

            self.assertEqual(sources[0].clip_id, "funny")

    def test_local_file_paths_are_supported(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            clip_path = root / "local-clip.mp4"
            clip_path.write_bytes(b"clip")
            list_path = root / "clips.txt"
            list_path.write_text(str(clip_path), encoding="utf-8")

            sources = load_clip_list(list_path, allow_local_paths=True)

            self.assertEqual(len(sources), 1)
            self.assertEqual(sources[0].local_path, clip_path.resolve())
            self.assertFalse(sources[0].needs_download)

    def test_rejects_non_http_line(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = self._write_list(Path(temp_dir), "not-a-url\n")

            with self.assertRaises(ClipListError):
                load_clip_list(path)

    def test_missing_file_raises_clip_list_error(self):
        with self.assertRaises(ClipListError):
            load_clip_list(Path("does-not-exist.txt"))

    def test_empty_list_raises_clip_list_error(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = self._write_list(Path(temp_dir), "# nothing here\n")

            with self.assertRaises(ClipListError):
                load_clip_list(path)


if __name__ == "__main__":
    unittest.main()
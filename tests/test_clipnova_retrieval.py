"""Offline tests for ClipNova safe staging and ingestion reporting."""

import tempfile
import unittest
from pathlib import Path

from pipeline.clipnova.models import ClipSource
from pipeline.clipnova.providers.local import LocalClipProvider
from pipeline.clipnova.retrieval import run_ingestion, stage_clip


def _source(path: Path, clip_id: str = "clip-001") -> ClipSource:
    return ClipSource(
        clip_id=clip_id,
        local_path=path,
        game="Example Game",
        title="Clutch finish",
    )


class TestClipNovaRetrieval(unittest.TestCase):
    def test_stage_clip_hashes_and_promotes_file(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            source_path = root / "source.mp4"
            source_path.write_bytes(b"clip")
            destination = root / "Working"

            staged = stage_clip(_source(source_path), destination)

            self.assertEqual(staged.status, "accepted")
            self.assertEqual(staged.path.read_bytes(), b"clip")
            self.assertEqual(len(staged.sha256), 64)
            self.assertEqual(staged.bytes_copied, len(b"clip"))
            self.assertFalse(any(destination.glob(".*.tmp-*")))

    def test_repeating_stage_deduplicates_by_checksum(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            source_path = root / "source.mp4"
            source_path.write_bytes(b"same clip")
            destination = root / "Working"
            source = _source(source_path)

            first = stage_clip(source, destination)
            second = stage_clip(source, destination)

            self.assertEqual(first.status, "accepted")
            self.assertEqual(second.status, "skipped")
            self.assertEqual(first.path, second.path)

    def test_ingestion_reports_provider_rejections_and_accepts_valid_files(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            valid_path = root / "valid.mp4"
            valid_path.write_bytes(b"clip")
            provider = LocalClipProvider(
                [_source(root / "missing.mp4", "missing"), _source(valid_path, "valid")],
                allowed_roots=[root],
            )

            report = run_ingestion(provider, root / "Working")

            self.assertEqual([item.clip.clip_id for item in report.accepted], ["valid"])
            self.assertEqual(report.skipped, ())
            self.assertIn("missing", report.rejected[0]["clip_id"])

    def test_source_outside_allowed_root_is_rejected_before_copy(self):
        with tempfile.TemporaryDirectory() as temp_dir, tempfile.TemporaryDirectory() as other_dir:
            allowed = Path(temp_dir)
            outside = Path(other_dir) / "outside.mp4"
            outside.write_bytes(b"clip")

            with self.assertRaises(ValueError):
                stage_clip(_source(outside), allowed / "Working", [allowed])


if __name__ == "__main__":
    unittest.main()
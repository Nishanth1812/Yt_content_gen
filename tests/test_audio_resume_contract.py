"""Audio-stage resumability requires timing metadata for new artifacts."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from pipeline.artifacts import ContentLayout, RunManifest


class TestAudioResumeContract(unittest.TestCase):
    def _manifest(self, artifact):
        directory = TemporaryDirectory()
        layout = ContentLayout(Path(directory.name))
        manifest = RunManifest.create("run-1", layout)
        audio_path = layout.ensure_run("run-1")["assets"] / "narration.wav"
        audio_path.write_bytes(b"audio")
        manifest.finish_stage("audio", {"path": str(audio_path), **artifact})
        return directory, manifest

    def test_new_audio_artifact_requires_timeline(self):
        directory, manifest = self._manifest({"audio_timeline": None})
        try:
            self.assertFalse(manifest.is_audio_resumable())
        finally:
            directory.cleanup()

    def test_new_audio_artifact_with_timeline_is_resumable(self):
        directory, manifest = self._manifest(
            {"audio_timeline": {"duration_seconds": 2.0, "segments": []}}
        )
        try:
            self.assertTrue(manifest.is_audio_resumable())
        finally:
            directory.cleanup()

    def test_legacy_one_track_audio_artifact_stays_resumable(self):
        directory, manifest = self._manifest({"duration_seconds": 2.0})
        try:
            self.assertTrue(manifest.is_audio_resumable())
        finally:
            directory.cleanup()


if __name__ == "__main__":
    unittest.main()

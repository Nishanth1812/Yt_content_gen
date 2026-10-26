"""Offline tests for ClipNova provider boundaries."""

import tempfile
import unittest
from pathlib import Path

from pipeline.clipnova.models import ClipSource
from pipeline.clipnova.providers.authorized import (
    AuthorizedProviderPlaceholder,
    ProviderConfigurationError,
)
from pipeline.clipnova.providers.local import LocalClipProvider


def _source(path: Path, clip_id: str = "clip-001") -> ClipSource:
    return ClipSource(
        clip_id=clip_id,
        local_path=path,
        game="Example Game",
        title="Clutch finish",
    )


class TestLocalClipProvider(unittest.TestCase):
    def test_existing_file_is_returned(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            clip_path = root / "clip.mp4"
            clip_path.write_bytes(b"clip")

            provider = LocalClipProvider([_source(clip_path)], allowed_roots=[root])

            self.assertEqual(tuple(provider.iter_sources()), (_source(clip_path),))
            self.assertEqual(provider.issues, ())

    def test_missing_file_is_reported_without_stopping_other_clips(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            valid_path = root / "valid.mp4"
            valid_path.write_bytes(b"clip")
            missing = _source(root / "missing.mp4")
            valid = _source(valid_path)

            provider = LocalClipProvider([missing, valid], allowed_roots=[root])

            self.assertEqual(tuple(provider.iter_sources()), (valid,))
            self.assertIn("does not exist", provider.issues[0].message)

    def test_path_outside_configured_root_is_rejected(self):
        with tempfile.TemporaryDirectory() as temp_dir, tempfile.TemporaryDirectory() as other_dir:
            allowed = Path(temp_dir)
            outside_path = Path(other_dir) / "outside.mp4"
            outside_path.write_bytes(b"clip")

            provider = LocalClipProvider([_source(outside_path)], allowed_roots=[allowed])

            self.assertEqual(tuple(provider.iter_sources()), ())
            self.assertIn("outside allowed roots", provider.issues[0].message)


class TestAuthorizedProviderPlaceholder(unittest.TestCase):
    def test_provider_is_explicitly_disabled_until_authorized_integration_exists(self):
        provider = AuthorizedProviderPlaceholder()

        with self.assertRaises(ProviderConfigurationError) as context:
            tuple(provider.iter_sources())

        self.assertIn("authorized", str(context.exception).lower())


if __name__ == "__main__":
    unittest.main()
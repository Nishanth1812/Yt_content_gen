import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from pipeline.sideplot_runner import acquire_assets


class SideplotAssetTests(unittest.TestCase):
    def test_remote_asset_cache_retains_rights_and_strips_signed_query(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            package = {
                "assets": [{"id": "visual", "type": "image", "acquisition": "direct_url", "role": "illustrative", "source_url": "https://example.org/visual.png?token=secret", "license": "CC BY", "author": "Artist"}],
                "scenes": [{"visual_asset_id": "visual"}], "sound_design": {},
            }
            calls = []

            def download(url, destination):
                calls.append(url)
                destination.parent.mkdir(parents=True, exist_ok=True)
                Image.new("RGB", (16, 16), "white").save(destination, format="PNG")

            with patch("pipeline.sideplot_runner._download", side_effect=download):
                _, first = acquire_assets(package, root / "run1", cache_dir=root / "cache")
                _, second = acquire_assets(package, root / "run2", cache_dir=root / "cache")
                acquire_assets(package, root / "run3", force=True, cache_dir=root / "cache")
            self.assertEqual(len(calls), 2)
            self.assertEqual(second[0]["license"], "CC BY")
            self.assertEqual(second[0]["author"], "Artist")
            self.assertEqual(second[0]["source_url"], "https://example.org/visual.png")
            self.assertNotIn("secret", str(first + second))

    def test_download_failure_names_asset_instead_of_substituting(self):
        with tempfile.TemporaryDirectory() as temp, patch("pipeline.sideplot_runner._download", side_effect=OSError("HTTP 403")):
            root = Path(temp)
            package = {"assets": [{"id": "required_map", "type": "image", "acquisition": "direct_url", "role": "illustrative", "source_url": "https://example.org/map.jpg", "license": "unknown"}], "scenes": [{"visual_asset_id": "required_map"}], "sound_design": {}}
            with self.assertRaisesRegex(RuntimeError, "required_map.*HTTP 403"):
                acquire_assets(package, root / "run", cache_dir=root / "cache")


if __name__ == "__main__":
    unittest.main()

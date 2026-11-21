import json
import tempfile
import unittest
from pathlib import Path

from pipeline.sideplot_package import load_package, validate_package


class SideplotPackageTests(unittest.TestCase):
    def package(self):
        return {
            "schema_version": 1,
            "content_id": "test_story",
            "series": "internet_sideplot",
            "topic": "A strange signal",
            "platforms": ["instagram_reels", "youtube_shorts"],
            "target_duration": 20,
            "format": {"resolution": "1080x1920", "fps": 30},
            "scenes": [{"id": "scene_01", "narration": "A strange signal continues.", "duration_hint": 5, "visual_asset_id": "radio"}],
            "assets": [{"id": "radio", "type": "image", "acquisition": "supplied", "role": "illustrative", "path": "radio.png", "license": "licensed", "author": "Sideplot"}],
            "captions": {"enabled": False, "style": "sideplot_default", "max_words": 5},
            "sound_design": {}, "branding": {"name": "Sideplot"},
            "metadata": {"youtube_title": "A Strange Signal", "youtube_description": "A story about the signal.", "instagram_caption": "A signal.", "instagram_alt_text": "A receiver displays a signal."},
        }

    def test_valid_package_resolves_supplied_paths_inside_package_directory(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "radio.png").write_bytes(b"image")
            path = root / "package.json"
            path.write_text(json.dumps(self.package()), encoding="utf-8")
            package = load_package(path)
            self.assertEqual(package["assets"][0]["resolved_path"], str(root / "radio.png"))

    def test_reports_unknown_assets_and_rejects_path_escape(self):
        data = self.package()
        data["scenes"][0]["visual_asset_id"] = "missing"
        data["assets"][0]["path"] = "../outside.png"
        errors = validate_package(data, Path("/tmp/package.json"), check_files=False)
        self.assertTrue(any("unknown asset" in error for error in errors))
        self.assertTrue(any("escapes the package directory" in error for error in errors))

    def test_rejects_unsupported_format_and_bad_audio_intervals(self):
        data = self.package()
        data["format"]["resolution"] = "1920x1080"
        data["sound_design"]["silence_events"] = [{"start": 4, "end": 2}]
        errors = validate_package(data, Path("/tmp/package.json"), check_files=False)
        self.assertTrue(any("1080x1920" in error for error in errors))
        self.assertTrue(any("silence_events" in error for error in errors))

    def test_hook_audio_must_reference_an_audio_asset_and_room_tone_needs_source(self):
        data = self.package()
        data["hook"] = {"audio_asset": "radio"}
        data["sound_design"]["room_tone"] = True
        errors = validate_package(data, Path("/tmp/package.json"), check_files=False)
        self.assertTrue(any("hook.audio_asset" in error and "audio" in error for error in errors))
        self.assertTrue(any("room_tone" in error and "ambience_asset_id" in error for error in errors))

    def test_declared_intent_is_validated_and_optional_for_legacy_packages(self):
        base = self.package()
        for value in (True, False):
            data = dict(base, intent={"fiction": value})
            self.assertEqual(validate_package(data, Path("/tmp/package.json"), check_files=False), [])
        # Older/hand-authored packages have no intent; their copy is untouched.
        self.assertEqual(validate_package(base, Path("/tmp/package.json"), check_files=False), [])
        for bad in ({"fiction": "yes"}, {"fiction": 1}, {}, "fiction", None):
            data = dict(base, intent=bad)
            errors = validate_package(data, Path("/tmp/package.json"), check_files=False)
            self.assertTrue(any("intent" in error for error in errors), bad)

    def test_uvb76_production_example_matches_schema(self):
        example = Path(__file__).resolve().parents[1] / "examples" / "sideplot_001.json"
        self.assertEqual(validate_package(json.loads(example.read_text(encoding="utf-8")), example, check_files=False), [])


if __name__ == "__main__":
    unittest.main()

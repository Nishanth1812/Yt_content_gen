import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from pipeline.sideplot_assets import AssetCandidate
from pipeline.sideplot_build import build_from_script
from pipeline.sideplot_package import validate_package

SCRIPT = """This sound has been broadcasting from Russia for decades.

The same strange signal repeats on 4625 kilohertz.

But every once in a while...

...someone starts talking.

The signal is still active today. You can literally tune in and hear it.
"""


class _FixtureProvider:
    """A provider that serves a generated still for every query."""

    name = "wikimedia"

    def __init__(self, folder: Path):
        self.folder = folder
        self.queries: list[str] = []
        self.counter = 0

    def search(self, query, *, media_type="image", limit=6):
        self.queries.append(query)
        self.counter += 1
        return [
            AssetCandidate(
                provider=self.name,
                media_type="image",
                url=f"https://upload.wikimedia.org/fixture-{self.counter}.jpg",
                title=f"{query} photograph",
                page_url=f"https://commons.wikimedia.org/wiki/File:{self.counter}",
                license="public_domain",
                author="Fixture",
                width=1600,
                height=1200,
                query=query,
                provenance="fixture",
            )
        ]


def _materialise(candidate, *, destination, cache_dir, force):
    destination.mkdir(parents=True, exist_ok=True)
    path = destination / f"fixture_{candidate.url.rsplit('-', 1)[-1].split('.')[0]}.jpg"
    Image.new("RGB", (1600, 1200), (40, 50, 70)).save(path, "JPEG")
    return path


class ScriptBuildTests(unittest.TestCase):
    def _build(self, folder: Path, **kwargs):
        script = folder / "script.txt"
        script.write_text(SCRIPT, encoding="utf-8")
        provider = _FixtureProvider(folder)
        with patch("pipeline.sideplot_assets._materialise", side_effect=_materialise), patch(
            "pipeline.sideplot_build.search_authentic_audio", return_value=[]
        ):
            return build_from_script(
                script,
                output_root=folder / "runs",
                topic="UVB-76 / The Buzzer",
                providers=[provider],
                dry_run=True,
                **kwargs,
            ), provider

    def test_a_plain_script_produces_a_valid_package_and_report(self):
        with tempfile.TemporaryDirectory() as raw:
            folder = Path(raw)
            result, provider = self._build(folder)
            self.assertTrue(result.package_path.is_file())
            package = json.loads(result.package_path.read_text(encoding="utf-8"))
            errors = validate_package(package, result.package_path)
            self.assertEqual(errors, [], f"emitted package must satisfy the contract: {errors}")
            self.assertTrue((result.workspace / "plan.json").is_file())
            self.assertTrue((result.workspace / "script.txt").is_file())
            report = json.loads((result.workspace / "research_report.json").read_text(encoding="utf-8"))
            self.assertEqual(report["status"], "planned")
            # One visual per shot, plus the music bed and any planned effects.
            self.assertGreaterEqual(len(report["assets"]), len(package["scenes"]) + 1)
            self.assertTrue(any(asset["role"] == "music" for asset in report["assets"]))
            self.assertTrue(provider.queries)

    def test_narration_reaches_the_package_unchanged(self):
        with tempfile.TemporaryDirectory() as raw:
            result, _ = self._build(Path(raw))
            package = json.loads(result.package_path.read_text(encoding="utf-8"))
            spoken = " ".join(scene["narration"] for scene in package["scenes"])
            self.assertIn("You can literally tune in and hear it.", spoken)
            self.assertEqual(package["scenes"][0]["narration"], SCRIPT.split("\n")[0].strip())

    def test_sound_design_stays_under_the_narration(self):
        with tempfile.TemporaryDirectory() as raw:
            result, _ = self._build(Path(raw))
            package = json.loads(result.package_path.read_text(encoding="utf-8"))
            sound = package["sound_design"]
            self.assertIn("music_asset_id", sound)
            self.assertLess(sound["duck_db"], 0)
            for event in sound.get("source_events", []):
                self.assertGreater(event["offset_end"], event["offset_start"])
                self.assertLessEqual(event["offset_end"], 3.0)

    def test_captions_default_to_measured_narration_timing(self):
        with tempfile.TemporaryDirectory() as raw:
            result, _ = self._build(Path(raw))
            package = json.loads(result.package_path.read_text(encoding="utf-8"))
            self.assertEqual(package["captions"]["timing"], "narration")
            self.assertLessEqual(len(package["captions"]["emphasis_words"]), 8)

    def test_overrides_replace_one_scene_and_the_music_bed(self):
        with tempfile.TemporaryDirectory() as raw:
            folder = Path(raw)
            replacement = folder / "supplied.jpg"
            Image.new("RGB", (1080, 1920), (10, 10, 10)).save(replacement, "JPEG")
            music = folder / "bed.mp3"
            music.write_bytes(b"ID3fixture")
            result, _ = self._build(
                folder,
                overrides={"scenes": {"2": {"use_asset": str(replacement), "text": "4625 kHz"}}, "music": str(music)},
            )
            package = json.loads(result.package_path.read_text(encoding="utf-8"))
            self.assertEqual(validate_package(package, result.package_path), [])
            supplied = next(asset for asset in package["assets"] if asset["id"] == "visual_02")
            self.assertEqual(supplied["license"], "supplied_by_operator")
            self.assertTrue((result.package_path.parent / supplied["path"]).is_file())
            scene_two = package["scenes"][1]
            self.assertEqual([overlay["text"] for overlay in scene_two["overlays"]], ["4625 kHz"])
            bed = next(asset for asset in package["assets"] if asset["id"] == "music_bed")
            self.assertEqual(bed["license"], "supplied_by_operator")

    def test_an_unknown_override_scene_is_rejected(self):
        with tempfile.TemporaryDirectory() as raw:
            with self.assertRaisesRegex(ValueError, "unknown scene"):
                self._build(Path(raw), overrides={"scenes": {"99": {"text": "nope"}}})

    def test_generated_cards_can_be_disabled(self):
        class _EmptyProvider:
            name = "wikimedia"

            def search(self, query, *, media_type="image", limit=6):
                return []

        with tempfile.TemporaryDirectory() as raw:
            folder = Path(raw)
            script = folder / "script.txt"
            script.write_text(SCRIPT, encoding="utf-8")
            with self.assertRaises(LookupError):
                build_from_script(
                    script,
                    output_root=folder / "runs",
                    topic="UVB-76",
                    providers=[_EmptyProvider()],
                    allow_generated_cards=False,
                    dry_run=True,
                )


if __name__ == "__main__":
    unittest.main()

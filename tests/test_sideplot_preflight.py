import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from pipeline.sideplot_runner import _caption_timing_mode, run_sideplot

# The renderer only asks for a key it will spend, so these packages stop at the
# acquisition stage: reaching it proves preflight let the run through.
REACHED_ACQUISITION = "reached acquisition"


def _package(captions: dict | None = None, *, word_timing_file: str = "") -> dict:
    caption_block = {"enabled": True, "style": "sideplot_default", "max_words": 5}
    caption_block.update(captions or {})
    if word_timing_file:
        caption_block["word_timing_file"] = word_timing_file
    return {
        "schema_version": 1,
        "content_id": "preflight",
        "series": "internet_sideplot",
        "topic": "A strange signal",
        "platforms": ["instagram_reels"],
        "target_duration": 20,
        "format": {"resolution": "1080x1920", "fps": 30},
        "hook": {"narration": "A strange signal continues.", "overlay_text": "THE SIGNAL"},
        "scenes": [
            {
                "id": "scene_01",
                "narration": "A strange signal continues.",
                "duration_hint": 5,
                "visual_asset_id": "radio",
            }
        ],
        "assets": [
            {
                "id": "radio",
                "type": "image",
                "acquisition": "supplied",
                "role": "illustrative",
                "path": "radio.png",
                "license": "licensed",
            }
        ],
        "captions": caption_block,
        "sound_design": {},
        "branding": {"name": "Sideplot"},
        "voice": {"provider": "openrouter"},
        "metadata": {
            "youtube_title": "A Strange Signal",
            "youtube_description": "A story about the signal.",
            "instagram_caption": "A signal.",
            "instagram_alt_text": "A receiver displays a signal.",
        },
    }


def _preflight(package: dict, *, nvidia_key: str, dotenv_body: str | None = None) -> str:
    """Run preflight with no media tools and no paid work, and return the error."""
    with tempfile.TemporaryDirectory() as raw:
        root = Path(raw)
        (root / "radio.png").write_bytes(b"image")
        (root / "word_timing.json").write_text(json.dumps({"words": []}), encoding="utf-8")
        if dotenv_body is not None:
            (root / ".env").write_text(dotenv_body, encoding="utf-8")
        package_path = root / "package.json"
        package_path.write_text(json.dumps(package), encoding="utf-8")
        environment = {
            "SIDEPLOT_TTS_PROVIDER": "",
            "OPENROUTER_API_KEY": "fixture",
            "ELEVENLABS_API_KEY": "",
            "PEXELS_API_KEY": "",
            "NVIDIA_API_KEY": nvidia_key,
        }
        with patch.dict(os.environ, environment, clear=False), patch(
            "pipeline.sideplot_runner.shutil.which", return_value="/usr/bin/ffmpeg"
        ), patch("pipeline.sideplot_runner.acquire_assets", side_effect=RuntimeError(REACHED_ACQUISITION)):
            try:
                run_sideplot(package_path, output_root=root / "out")
            except RuntimeError as error:
                return str(error)
    raise AssertionError("preflight let the run start without a required key")


class CaptionTimingModeTests(unittest.TestCase):
    def test_the_mode_follows_the_same_precedence_as_the_render(self):
        self.assertEqual(_caption_timing_mode(_package()), "scribe")
        self.assertEqual(_caption_timing_mode(_package({"timing": "narration"})), "narration")
        self.assertEqual(_caption_timing_mode(_package({"enabled": False})), "disabled")
        # A supplied transcript is always more exact than a fresh transcription.
        self.assertEqual(_caption_timing_mode(_package({"timing": "scribe"}, word_timing_file="word_timing.json")), "file")

    def test_an_unknown_timing_source_fails_instead_of_approximating(self):
        with self.assertRaisesRegex(ValueError, "captions.timing"):
            _caption_timing_mode(_package({"timing": "scribe_v2"}))


class CaptionPreflightTests(unittest.TestCase):
    def test_measured_word_timing_requires_the_transcription_key(self):
        message = _preflight(_package({"timing": "scribe"}), nvidia_key="")
        self.assertIn("NVIDIA_API_KEY", message)

    def test_measured_word_timing_starts_once_the_key_is_present(self):
        self.assertEqual(_preflight(_package({"timing": "scribe"}), nvidia_key="fixture"), REACHED_ACQUISITION)

    def test_process_environment_key_is_used_even_without_a_dotenv_entry(self):
        # A review that read only .env concluded the key was absent. On this
        # machine the key is a persisted user-level environment variable, and
        # run_sideplot reads it through os.getenv. An empty .env entry must not
        # block measured timing. Keep this boolean-only: the fixture value is
        # never logged, written into a report, or compared to a real key.
        message = _preflight(
            _package({"timing": "scribe"}),
            nvidia_key="fixture",
            dotenv_body="OPENROUTER_API_KEY=fixture\n",
        )
        self.assertEqual(message, REACHED_ACQUISITION)

    def test_the_default_package_starts_without_a_transcription_key(self):
        # New script builds default to scribe timing, so the key is not optional.
        self.assertIn("NVIDIA_API_KEY", _preflight(_package(), nvidia_key=""))

    def test_estimated_timing_needs_no_transcription_key(self):
        self.assertEqual(_preflight(_package({"timing": "narration"}), nvidia_key=""), REACHED_ACQUISITION)

    def test_disabled_captions_need_no_transcription_key(self):
        self.assertEqual(_preflight(_package({"enabled": False}), nvidia_key=""), REACHED_ACQUISITION)

    def test_a_supplied_word_timing_file_needs_no_transcription_key(self):
        package = _package({"timing": "scribe"}, word_timing_file="word_timing.json")
        self.assertEqual(_preflight(package, nvidia_key=""), REACHED_ACQUISITION)


if __name__ == "__main__":
    unittest.main()
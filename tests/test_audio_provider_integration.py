"""Tests for selecting OpenRouter TTS inside the audio processor."""

import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

from pipeline.audio.openrouter_tts import TTSResult
from pipeline.audio.processor import AudioProcessor, audio_cache_key


class _FakeRing:
    has_keys = True

    def __init__(self, key="test-key"):
        self.key = key

    def current(self):
        return self.key


class TestAudioProviderIntegration(unittest.TestCase):
    def _config(self, directory):
        return SimpleNamespace(
            tts_provider="openrouter",
            use_chatterbox=False,
            chatterbox_fallback=True,
            cache_enabled=False,
            assets_dir=str(directory),
            cache_dir=str(directory),
            use_background_music=False,
            audio_preset="dramatic",
        )

    def test_openrouter_is_preferred_when_a_key_is_configured(self):
        with TemporaryDirectory() as directory:
            output = Path(directory) / "openrouter.mp3"
            provider_instance = Mock()
            provider_instance.synthesize.return_value = TTSResult(
                path=output,
                duration_seconds=2.5,
                provider="openrouter",
                model="fish-audio/s2.1-pro-free:free",
            )
            processor = AudioProcessor(self._config(directory))
            processor.enable_processing = False
            processor.enable_sfx = False
            processor.enable_music = False

            with patch("pipeline.audio.processor.openrouter_keys", return_value=_FakeRing()), \
                 patch("pipeline.audio.processor.OpenRouterTTSProvider", return_value=provider_instance):
                path, duration, stages = processor.process(
                    "[whispering] The door opened.",
                    "Unsettling Mystery",
                    15.0,
                    output_dir=directory,
                )

            provider_instance.synthesize.assert_called_once()
            self.assertEqual(path, str(output))
            self.assertEqual(duration, 2.5)
            self.assertEqual(stages["tts_provider"], "openrouter")
            self.assertFalse(stages["fallback_used"])

    def test_openrouter_failure_falls_back_to_edge_tts(self):
        with TemporaryDirectory() as directory:
            output = Path(directory) / "edgetts_fallback.mp3"
            processor = AudioProcessor(self._config(directory))
            processor.enable_processing = False
            processor.enable_sfx = False
            processor.enable_music = False

            def fake_edge_tts(text, archetype, path, apply_processing=False):
                Path(path).write_bytes(b"fallback")
                return 2.0

            with patch("pipeline.audio.processor.openrouter_keys", return_value=_FakeRing()), \
                 patch(
                     "pipeline.audio.processor.OpenRouterTTSProvider.synthesize",
                     side_effect=RuntimeError("upstream unavailable"),
                 ), \
                 patch(
                     "pipeline.audio.processor.generate_enhanced_audio",
                     side_effect=fake_edge_tts,
                 ):
                path, duration, stages = processor.process(
                    "Run.",
                    "Mystery",
                    15.0,
                    output_dir=directory,
                )

            self.assertIn("edgetts_", Path(path).name)
            self.assertTrue(Path(path).exists())
            self.assertEqual(duration, 2.0)
            self.assertEqual(stages["tts_provider"], "edge-tts")
            self.assertTrue(stages["fallback_used"])

    def test_openrouter_model_and_voice_change_audio_cache_key(self):
        config = self._config(".")
        with patch.dict(
            os.environ,
            {
                "OPENROUTER_TTS_MODEL": "fish-audio/model-a",
                "OPENROUTER_TTS_VOICE": "voice-a",
            },
            clear=False,
        ):
            first = audio_cache_key("A script.", "Mystery", config, "tense")
        with patch.dict(
            os.environ,
            {
                "OPENROUTER_TTS_MODEL": "fish-audio/model-b",
                "OPENROUTER_TTS_VOICE": "voice-b",
            },
            clear=False,
        ):
            second = audio_cache_key("A script.", "Mystery", config, "tense")

        self.assertNotEqual(first, second)


if __name__ == "__main__":
    unittest.main()

"""Tests for the OpenRouter Fish Audio speech provider boundary."""

import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from pipeline.audio.openrouter_tts import (
    OpenRouterTTSConfig,
    OpenRouterTTSProvider,
    build_speech_payload,
)


class TestOpenRouterTTS(unittest.TestCase):
    def test_build_speech_payload_uses_fish_model_and_emotion_text(self):
        config = OpenRouterTTSConfig(
            model="fish-audio/s2.1-pro-free:free",
            voice="",
        )

        payload = build_speech_payload(
            "[whispering] The door opened.",
            config,
        )

        self.assertEqual(payload["model"], "fish-audio/s2.1-pro-free:free")
        self.assertTrue(payload["input"].startswith("[whispering]"))
        self.assertEqual(payload["response_format"], "mp3")
        self.assertNotIn("voice", payload)

    def test_provider_writes_nonempty_raw_audio_and_generation_id(self):
        response = Mock(
            status_code=200,
            content=b"ID3fake-mp3",
            headers={"X-Generation-Id": "gen-1"},
        )
        requester = Mock(return_value=response)

        with TemporaryDirectory() as directory:
            output = Path(directory) / "voice.mp3"
            provider = OpenRouterTTSProvider(
                api_key="test-key",
                config=OpenRouterTTSConfig(),
                requester=requester,
                duration_reader=lambda path: 1.25,
            )

            result = provider.synthesize("[scared] Run.", output)

            self.assertEqual(output.read_bytes(), b"ID3fake-mp3")
            self.assertEqual(result.generation_id, "gen-1")
            requester.assert_called_once()
            self.assertEqual(
                requester.call_args.kwargs["headers"]["Authorization"],
                "Bearer test-key",
            )

    def test_provider_rejects_empty_response_without_creating_output(self):
        response = Mock(status_code=200, content=b"", headers={})

        with TemporaryDirectory() as directory:
            output = Path(directory) / "voice.mp3"
            provider = OpenRouterTTSProvider(
                api_key="test-key",
                requester=Mock(return_value=response),
            )

            with self.assertRaisesRegex(RuntimeError, "empty"):
                provider.synthesize("Run.", output)

            self.assertFalse(output.exists())

    def test_config_reads_model_and_voice_from_environment(self):
        with patch.dict(
            os.environ,
            {
                "OPENROUTER_TTS_MODEL": "fish-audio/custom",
                "OPENROUTER_TTS_VOICE": "narrator",
                "OPENROUTER_TTS_RESPONSE_FORMAT": "mp3",
            },
            clear=False,
        ):
            config = OpenRouterTTSConfig.from_env()

        self.assertEqual(config.model, "fish-audio/custom")
        self.assertEqual(config.voice, "narrator")
        self.assertEqual(config.response_format, "mp3")


if __name__ == "__main__":
    unittest.main()

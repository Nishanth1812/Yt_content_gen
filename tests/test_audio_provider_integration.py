import pytest
"""Tests for selecting OpenRouter TTS inside the audio processor."""

import json
import math
import os
import shutil
import struct
import unittest
import wave
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

from pipeline.audio import mixdown
from pipeline.audio.aligner import AlignedWord, WordAlignment
from pipeline.audio.openrouter_tts import (
    OpenRouterTTSConfig,
    OpenRouterTTSProvider,
    TTSResult,
    build_speech_payload,
)
from pipeline.audio.processor import AudioProcessor, audio_cache_key
from pipeline.audio.voice_lock import DriftReport


class _FakeRing:
    has_keys = True

    def __init__(self, key="test-key"):
        self.key = key

    def current(self):
        return self.key


def _write_wav(path, seconds, sample_rate=48000, channels=1):
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    frames = int(max(0.05, float(seconds)) * sample_rate)
    with wave.open(str(target), "wb") as handle:
        handle.setnchannels(channels)
        handle.setsampwidth(2)
        handle.setframerate(sample_rate)
        handle.writeframes(b"\x00" * (frames * channels * 2))
    return target


def _fake_mix_master(voice, dst, **kwargs):
    shutil.copyfile(voice, dst)
    return mixdown.MixResult(
        path=str(dst),
        duration_seconds=0.0,
        loudness=mixdown.LoudnessMeasurement(
            integrated_lufs=-14.0, true_peak_db=-1.0, loudness_range=7.0
        ),
    )


def _pcm_tone(seconds=0.2, sample_rate=24000, frequency=220.0):
    """Headerless 16-bit mono PCM, as the provider's ``pcm`` format returns."""
    frames = int(seconds * sample_rate)
    samples = [
        int(12000 * math.sin(2 * math.pi * frequency * index / sample_rate))
        for index in range(frames)
    ]
    return struct.pack(f"<{frames}h", *samples)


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

    def _single_call_processor(self, directory, provider):
        processor = AudioProcessor(self._config(directory))
        processor.enable_processing = False
        processor.enable_sfx = False
        processor.enable_music = False
        alignment = WordAlignment(
            words=(
                AlignedWord(text="the", start=0.05, end=0.2),
                AlignedWord(text="door", start=0.25, end=0.6),
                AlignedWord(text="opened", start=0.65, end=1.0),
            ),
            script_ratio=1.0,
            method="faster-whisper",
            audio_duration=2.5,
        )
        return processor, alignment

    def test_openrouter_is_preferred_when_a_key_is_configured(self):
        with TemporaryDirectory() as directory:
            output = Path(directory) / "openrouter_single"
            audio = _write_wav(output.with_suffix(".wav"), 2.5)
            provider_instance = Mock()
            provider_instance.synthesize.return_value = TTSResult(
                path=audio,
                duration_seconds=2.5,
                provider="openrouter",
                model="fish-audio/s2.1-pro-free:free",
            )
            processor, alignment = self._single_call_processor(directory, provider_instance)

            with patch("pipeline.audio.processor.resolve_voice_anchor", return_value=None), \
                 patch.object(AudioProcessor, "_should_mint_anchor", return_value=False), \
                 patch("pipeline.audio.processor.openrouter_keys", return_value=_FakeRing()), \
                 patch("pipeline.audio.processor.OpenRouterTTSProvider", return_value=provider_instance), \
                 patch("pipeline.audio.processor.align_narration", return_value=alignment), \
                 patch(
                     "pipeline.audio.processor.measure_segment_drift",
                     return_value=DriftReport(
                         score=0.0,
                         max_distance=0.0,
                         mean_distance=0.0,
                         window_count=1,
                         threshold=0.15,
                     ),
                 ), \
                 patch("pipeline.audio.mixdown.mix_master", side_effect=_fake_mix_master):
                path, duration, stages = processor.process(
                    "[whispering] The door opened.",
                    "Unsettling Mystery",
                    15.0,
                    output_dir=directory,
                )

            # One request for the whole script: one consistent voice.
            provider_instance.synthesize.assert_called_once()
            self.assertEqual(stages["tts_mode"], "single")
            self.assertEqual(stages["tts_calls"], 1)
            self.assertEqual(Path(path).parent, Path(directory))
            self.assertEqual(Path(path).suffix, ".wav")
            self.assertTrue(Path(path).is_file())
            self.assertAlmostEqual(duration, 2.5, delta=0.1)
            self.assertEqual(stages["tts_provider"], "openrouter")
            self.assertFalse(stages["fallback_used"])

    def test_openrouter_failure_falls_back_to_edge_tts(self):
        with TemporaryDirectory() as directory:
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

    def test_openrouter_route_does_not_fall_back_to_chatterbox(self):
        with TemporaryDirectory() as directory:
            processor = self._config(directory)
            processor.use_chatterbox = True
            audio_processor = AudioProcessor(processor)
            audio_processor.enable_processing = False
            audio_processor.enable_sfx = False
            audio_processor.enable_music = False

            def fake_edge_tts(text, archetype, path, apply_processing=False):
                Path(path).write_bytes(b"fallback")
                return 2.0

            with patch(
                "pipeline.audio.processor.openrouter_keys",
                return_value=SimpleNamespace(has_keys=False),
            ), patch(
                "pipeline.chatterbox_audio_generator.generate_enhanced_chatterbox_audio"
            ) as chatterbox, patch(
                "pipeline.audio.processor.generate_enhanced_audio",
                side_effect=fake_edge_tts,
            ):
                path, duration, stages = audio_processor.process(
                    "Run.",
                    "Mystery",
                    15.0,
                    output_dir=directory,
                )

            chatterbox.assert_not_called()
            self.assertIn("edgetts_", Path(path).name)
            self.assertEqual(duration, 2.0)
            self.assertEqual(stages["tts_provider"], "edge-tts")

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

    def test_wav_response_format_never_reaches_the_api(self):
        with patch.dict(
            os.environ,
            {"OPENROUTER_TTS_RESPONSE_FORMAT": "wav"},
            clear=False,
        ):
            config = OpenRouterTTSConfig.from_env()

        # A rejected env value must fall back instead of raising or being sent.
        self.assertEqual(config.response_format, "mp3")
        self.assertEqual(config.response_format_fallback, "wav")
        payload = build_speech_payload("Run.", config)
        self.assertEqual(payload["response_format"], "mp3")
        self.assertNotIn("wav", json.dumps(payload))

        # A hand-built config cannot smuggle "wav" through either.
        forced = OpenRouterTTSConfig(response_format="wav")
        self.assertEqual(forced.response_format, "mp3")

        response = Mock(status_code=200, content=b"ID3fake-mp3", headers={})
        requester = Mock(return_value=response)
        with TemporaryDirectory() as directory:
            provider = OpenRouterTTSProvider(
                api_key="test-key",
                config=forced,
                requester=requester,
                duration_reader=lambda path: 1.0,
            )
            provider.synthesize("Run.", Path(directory) / "voice.mp3")

        sent = requester.call_args.kwargs["json"]
        self.assertEqual(sent["response_format"], "mp3")
        self.assertNotIn('"wav"', json.dumps(sent))

    @pytest.mark.ffmpeg
    def test_pcm_payload_is_converted_to_a_decodable_wav(self):
        response = Mock(status_code=200, content=_pcm_tone(), headers={})
        requester = Mock(return_value=response)

        with TemporaryDirectory() as directory:
            output = Path(directory) / "voice.mp3"
            provider = OpenRouterTTSProvider(
                api_key="test-key",
                config=OpenRouterTTSConfig(response_format="pcm"),
                requester=requester,
            )
            result = provider.synthesize("Run.", output)

            self.assertEqual(Path(result.path).suffix, ".wav")
            self.assertFalse(output.exists())
            self.assertFalse(Path(directory, "voice.pcm").exists())

            with wave.open(str(result.path), "rb") as decoded:
                self.assertEqual(decoded.getframerate(), 48000)
                self.assertEqual(decoded.getnchannels(), 2)
                self.assertGreater(decoded.getnframes(), 0)
            self.assertGreater(result.duration_seconds, 0.0)
            self.assertEqual(requester.call_args.kwargs["json"]["response_format"], "pcm")

    def test_heygen_free_pcm_is_read_at_44100_hz(self):
        model = "heygen/heygen-voice-1-turbo:free"
        response = Mock(status_code=200, content=_pcm_tone(sample_rate=44100), headers={})
        requester = Mock(return_value=response)

        with TemporaryDirectory() as directory:
            provider = OpenRouterTTSProvider(
                api_key="test-key",
                config=OpenRouterTTSConfig(model=model),
                requester=requester,
            )
            result = provider.synthesize("Run.", Path(directory) / "voice.mp3")

            self.assertEqual(requester.call_args.kwargs["json"]["response_format"], "pcm")
            with wave.open(str(result.path), "rb") as decoded:
                self.assertEqual(decoded.getframerate(), 48000)
                self.assertAlmostEqual(result.duration_seconds, 0.2, delta=0.01)


if __name__ == "__main__":
    unittest.main()

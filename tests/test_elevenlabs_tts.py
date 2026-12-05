"""Mocked tests for the ElevenLabs narration path (no network, no paid calls).

Covers the three guarantees the credit budget depends on:

* raw narration is cached by exact text plus every synthesis setting, in a
  shared directory that survives a changed render folder and a forced
  re-render;
* two identical concurrent requests reach the API once;
* the Sideplot and brief routes select ElevenLabs and make exactly one
  whole-script request, with no retry and no fallback provider.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import threading
import time
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from pipeline import brief_runner
from pipeline.audio import elevenlabs_tts
from pipeline.audio.elevenlabs_tts import (
    DEFAULT_MODEL,
    DEFAULT_OUTPUT_FORMAT,
    DEFAULT_VOICE_ID,
    LEGACY_NARRATOR_SEED,
    LEGACY_NARRATOR_SIMILARITY_BOOST,
    LEGACY_NARRATOR_STABILITY,
    SIDEPLOT_NARRATOR_MODEL,
    SIDEPLOT_NARRATOR_SEED,
    SIDEPLOT_NARRATOR_SIMILARITY_BOOST,
    SIDEPLOT_NARRATOR_STABILITY,
    SIDEPLOT_NARRATOR_USE_SPEAKER_BOOST,
    SIDEPLOT_NARRATOR_VOICE_ID,
    ElevenLabsTTSConfig,
    ElevenLabsTTSProvider,
    cache_key,
    format_emotion_tags,
    supports_emotion_tags,
    with_emotion_tags,
)
from pipeline.audio.openrouter_tts import TTSResult
from pipeline.audio.processor import AudioProcessor
from pipeline.sideplot_runner import (
    _caption_events,
    _caption_timing_mode,
    _delivery_stability,
    _elevenlabs_config,
    _elevenlabs_spoken_text,
    _generate_narration,
    _narration_model,
    _narration_provider,
    _narration_transcript,
    _submitted_directives,
    _v3_delivery_tags,
    run_sideplot,
)

#: Every env var that could leak a voice/model/delivery choice into a test.
TTL_ENV_KEYS = (
    "ELEVENLABS_TTS_VOICE_ID",
    "ELEVENLABS_TTS_MODEL",
    "ELEVENLABS_TTS_OUTPUT_FORMAT",
    "ELEVENLABS_TTS_STABILITY",
    "ELEVENLABS_TTS_SIMILARITY_BOOST",
    "ELEVENLABS_TTS_SPEAKER_BOOST",
    "ELEVENLABS_TTS_SEED",
    "SIDEPLOT_TTS_PROVIDER",
)


def _clean_tts_env() -> dict[str, str]:
    return {key: "" for key in TTL_ENV_KEYS}


def _sdk_client(calls, payload=b"ID3-elevenlabs-audio", error=None):
    """A stand-in for ``elevenlabs.ElevenLabs`` that records requests."""

    class _TextToSpeech:
        def convert(self, **kwargs):
            calls.append(kwargs)
            if error is not None:
                raise error
            return [payload]

    class _Client:
        def __init__(self, api_key=None, **_kwargs):
            self.api_key = api_key
            self.text_to_speech = _TextToSpeech()

    return _Client


def _processor_config(root: Path) -> SimpleNamespace:
    return SimpleNamespace(
        tts_provider="openrouter",
        use_chatterbox=False,
        cache_dir=str(root / "cache"),
        assets_dir=str(root / "assets"),
        audio_preset="dramatic",
        background_music_volume=0.18,
        music_fade_in=0.5,
        music_fade_out=1.2,
        tts_style_version="natural-sync-v2",
        master_music_gain_db=-2.0,
        master_sfx_gain_db=-6.0,
        alignment_model="tiny.en",
    )


class ElevenLabsProviderTests(unittest.TestCase):
    def setUp(self):
        self._temp = tempfile.TemporaryDirectory(prefix="elevenlabs_tts_tests_")
        self.root = Path(self._temp.name)
        self.cache = self.root / "shared_cache"
        self.calls: list[dict] = []

    def tearDown(self):
        self._temp.cleanup()

    def _provider(self, config=None, client=None, duration=2.5):
        return ElevenLabsTTSProvider(
            api_key="test-key",
            config=config or ElevenLabsTTSConfig(),
            cache_dir=self.cache,
            client_factory=client or _sdk_client(self.calls),
            duration_reader=lambda _path: duration,
        )

    def test_defaults_are_the_documented_premade_voice_model_and_format(self):
        config = ElevenLabsTTSConfig()
        self.assertEqual(config.voice_id, "JBFqnCBsd6RMkjVDRZzb")
        self.assertEqual(config.model, "eleven_flash_v2_5")
        self.assertEqual(config.output_format, "mp3_44100_128")
        self.assertEqual(config.suffix, ".mp3")
        # The generic default is untouched, so old callers keep their cache.
        self.assertIsNone(config.stability)
        self.assertIsNone(config.seed)

    def test_sideplot_narration_uses_the_selected_lily_identity(self):
        with patch.dict(os.environ, _clean_tts_env(), clear=False):
            config = ElevenLabsTTSConfig.for_sideplot_narration()
        self.assertEqual(config.voice_id, SIDEPLOT_NARRATOR_VOICE_ID)
        self.assertEqual(config.model, SIDEPLOT_NARRATOR_MODEL)
        self.assertEqual(config.output_format, DEFAULT_OUTPUT_FORMAT)
        self.assertEqual(config.stability, SIDEPLOT_NARRATOR_STABILITY)
        self.assertEqual(config.similarity_boost, SIDEPLOT_NARRATOR_SIMILARITY_BOOST)
        self.assertEqual(config.seed, SIDEPLOT_NARRATOR_SEED)
        self.assertEqual(
            config.voice_settings(),
            {
                "stability": SIDEPLOT_NARRATOR_STABILITY,
                "similarity_boost": SIDEPLOT_NARRATOR_SIMILARITY_BOOST,
                "use_speaker_boost": SIDEPLOT_NARRATOR_USE_SPEAKER_BOOST,
            },
        )
        # The generic identity is deliberately unchanged for other callers.
        self.assertEqual(ElevenLabsTTSConfig().voice_id, DEFAULT_VOICE_ID)
        self.assertEqual(ElevenLabsTTSConfig().model, DEFAULT_MODEL)

    def test_env_voice_and_model_overrides_are_preserved(self):
        with patch.dict(
            os.environ,
            {
                **_clean_tts_env(),
                "ELEVENLABS_TTS_VOICE_ID": "operator-voice",
                "ELEVENLABS_TTS_MODEL": "eleven_flash_v2_5",
            },
            clear=False,
        ):
            overridden = ElevenLabsTTSConfig.for_sideplot_narration()
            package_wins = ElevenLabsTTSConfig.for_sideplot_narration(
                voice_id="package-voice", model="eleven_v3"
            )
        self.assertEqual(overridden.voice_id, "operator-voice")
        self.assertEqual(overridden.model, "eleven_flash_v2_5")
        self.assertEqual(package_wins.voice_id, "package-voice")
        self.assertEqual(package_wins.model, "eleven_v3")

    def test_env_model_override_selects_the_matching_profile(self):
        """An explicit operator model must not be undone by the Lily default."""
        with patch.dict(
            os.environ,
            {**_clean_tts_env(), "ELEVENLABS_TTS_MODEL": DEFAULT_MODEL},
            clear=False,
        ):
            flash = ElevenLabsTTSConfig.for_sideplot_narration()
        self.assertEqual(flash.voice_id, SIDEPLOT_NARRATOR_VOICE_ID)
        self.assertEqual(flash.model, DEFAULT_MODEL)
        self.assertEqual(flash.stability, LEGACY_NARRATOR_STABILITY)
        self.assertEqual(flash.similarity_boost, LEGACY_NARRATOR_SIMILARITY_BOOST)
        self.assertIsNone(flash.use_speaker_boost)
        self.assertEqual(flash.seed, LEGACY_NARRATOR_SEED)
        # A voice-only env override keeps the new v3 Sideplot model/profile.
        with patch.dict(
            os.environ,
            {**_clean_tts_env(), "ELEVENLABS_TTS_VOICE_ID": "operator-voice"},
            clear=False,
        ):
            voice_only = ElevenLabsTTSConfig.for_sideplot_narration()
        self.assertEqual(voice_only.voice_id, "operator-voice")
        self.assertEqual(voice_only.model, SIDEPLOT_NARRATOR_MODEL)
        self.assertEqual(voice_only.stability, SIDEPLOT_NARRATOR_STABILITY)
        self.assertEqual(voice_only.seed, SIDEPLOT_NARRATOR_SEED)

    def test_profile_precedence_and_scope_are_documented(self):
        doc = (elevenlabs_tts.__doc__ or "").casefold()
        self.assertIn("explicit package value > explicit operator", doc)
        self.assertIn("scoped by the resolved model", doc)
        self.assertIn("already-paid cache entries resolve byte-for-byte", doc)

    def test_v3_tag_helpers_are_model_gated_and_never_leak_markup(self):
        self.assertTrue(supports_emotion_tags("eleven_v3"))
        self.assertTrue(supports_emotion_tags(" ELEVEN_V3 "))
        self.assertFalse(supports_emotion_tags(DEFAULT_MODEL))
        self.assertFalse(supports_emotion_tags("eleven_multilingual_v2"))
        self.assertFalse(supports_emotion_tags(None))
        self.assertEqual(
            format_emotion_tags(["dramatic", " [tense] ", "dramatic", "", 7]),
            "[dramatic] [tense] [7]",
        )
        self.assertEqual(
            with_emotion_tags("A line.", "eleven_v3", ["emphasis"]),
            "[emphasis] A line.",
        )
        self.assertEqual(
            with_emotion_tags("A line.", DEFAULT_MODEL, ["emphasis"]),
            "A line.",
        )
        self.assertEqual(format_emotion_tags("dramatic"), "")

    def test_sideplot_setting_precedence_package_over_env_over_profile(self):
        with patch.dict(
            os.environ,
            {**_clean_tts_env(), "ELEVENLABS_TTS_STABILITY": "0.9", "ELEVENLABS_TTS_SEED": "7"},
            clear=False,
        ):
            env_wins = ElevenLabsTTSConfig.for_sideplot_narration(story_stability=0.3)
            self.assertEqual(env_wins.stability, 0.9)
            self.assertEqual(env_wins.seed, 7)
            package_wins = ElevenLabsTTSConfig.for_sideplot_narration(stability=0.2, seed=11)
            self.assertEqual(package_wins.stability, 0.2)
            self.assertEqual(package_wins.seed, 11)
        with patch.dict(os.environ, _clean_tts_env(), clear=False):
            story = ElevenLabsTTSConfig.for_sideplot_narration(story_stability=0.33)
            self.assertEqual(story.stability, 0.33, "legacy non-v3 leaning still honoured")
            profile = ElevenLabsTTSConfig.for_sideplot_narration()
            self.assertEqual(profile.stability, SIDEPLOT_NARRATOR_STABILITY)
            self.assertEqual(profile.seed, SIDEPLOT_NARRATOR_SEED)
            boost_off = ElevenLabsTTSConfig.for_sideplot_narration(use_speaker_boost=False)
            self.assertIs(boost_off.use_speaker_boost, False)

    def test_seed_is_documented_as_a_hint_not_a_determinism_guarantee(self):
        doc = (elevenlabs_tts.__doc__ or "").casefold()
        self.assertIn("byte-for-byte reuse comes from that cache", doc)
        self.assertIn("does not promise identical audio", doc)
        self.assertNotIn("deterministic", doc)
        # The seed is still a real request setting and part of the paid cache
        # key; only the claim about byte-identical new takes is softened.
        config = ElevenLabsTTSConfig.for_sideplot_narration()
        self.assertEqual(config.seed, SIDEPLOT_NARRATOR_SEED)
        self.assertIn('"seed"', config.cache_signature())

    def test_narrator_settings_and_seed_change_only_the_narration_cache_key(self):
        base = ElevenLabsTTSConfig.for_sideplot_narration()
        self.assertNotEqual(cache_key("Line.", base), cache_key("Line.", replace(base, stability=0.3)))
        self.assertNotEqual(cache_key("Line.", base), cache_key("Line.", replace(base, seed=base.seed + 1)))
        self.assertNotEqual(cache_key("Line.", ElevenLabsTTSConfig()), cache_key("Line.", base))

    def test_sideplot_request_carries_settings_and_seed_with_no_emotion_tags(self):
        provider = self._provider(config=ElevenLabsTTSConfig.for_sideplot_narration())
        provider.synthesize("She knew. It was too late.", self.root / "out" / "narration")

        self.assertEqual(len(self.calls), 1)
        request = self.calls[0]
        self.assertNotIn("[", request["text"])
        self.assertEqual(request["voice_settings"].stability, SIDEPLOT_NARRATOR_STABILITY)
        self.assertEqual(request["seed"], SIDEPLOT_NARRATOR_SEED)

    def test_cache_hit_across_a_changed_render_folder(self):
        provider = self._provider()
        first = provider.synthesize("The door was already open.", self.root / "run_a" / "narration")
        self.assertFalse(provider.cache_hit)
        second = provider.synthesize("The door was already open.", self.root / "run_b" / "narration")

        self.assertEqual(len(self.calls), 1, "a second render folder must reuse the paid take")
        self.assertTrue(provider.cache_hit)
        self.assertTrue(first.path.is_file())
        self.assertTrue(second.path.is_file())
        self.assertAlmostEqual(second.duration_seconds, 2.5)

    def test_distinct_text_voice_and_model_all_miss(self):
        base = ElevenLabsTTSConfig()
        self._provider(base).synthesize("Line A.", self.root / "a" / "narration")
        self._provider(base).synthesize("Line B.", self.root / "b" / "narration")
        self._provider(replace(base, voice_id="EXAVITQu4vr4xnSDxMaL")).synthesize(
            "Line A.", self.root / "c" / "narration"
        )
        self._provider(replace(base, model="eleven_multilingual_v2")).synthesize(
            "Line A.", self.root / "d" / "narration"
        )

        self.assertEqual(len(self.calls), 4)
        self.assertNotEqual(cache_key("Line A.", base), cache_key("Line B.", base))
        self.assertNotEqual(
            cache_key("Line A.", base),
            cache_key("Line A.", replace(base, voice_id="EXAVITQu4vr4xnSDxMaL")),
        )
        self.assertNotEqual(
            cache_key("Line A.", base),
            cache_key("Line A.", replace(base, model="eleven_multilingual_v2")),
        )

    def test_voice_settings_change_the_cache_key(self):
        base = ElevenLabsTTSConfig()
        steadier = replace(base, stability=0.7, similarity_boost=0.5)
        self.assertNotEqual(cache_key("Line.", base), cache_key("Line.", steadier))

    def test_one_request_with_no_sdk_retry_and_no_delivery_tags(self):
        provider = self._provider()
        provider.synthesize("She knew it was too late.", self.root / "out" / "narration")

        self.assertEqual(len(self.calls), 1)
        request = self.calls[0]
        self.assertEqual(request["text"], "She knew it was too late.")
        self.assertNotIn("[", request["text"])
        self.assertEqual(request["voice_id"], DEFAULT_VOICE_ID)
        self.assertEqual(request["model_id"], DEFAULT_MODEL)
        self.assertEqual(request["output_format"], DEFAULT_OUTPUT_FORMAT)
        self.assertEqual(request["request_options"], {"max_retries": 0, "timeout_in_seconds": 120})
        self.assertNotIn("voice_settings", request)

    def test_empty_cached_file_is_retained_without_another_request(self):
        provider = self._provider()
        provider.synthesize("Line.", self.root / "a" / "narration")
        cached = next(self.cache.glob("*.mp3"))
        cached.write_bytes(b"")

        with self.assertRaisesRegex(RuntimeError, "retained to avoid another paid request"):
            provider.synthesize("Line.", self.root / "b" / "narration")
        self.assertEqual(len(self.calls), 1)
        self.assertTrue(cached.exists())

    def test_paid_audio_is_retained_when_local_validation_fails(self):
        provider = self._provider()
        provider._duration_reader = lambda _path: (_ for _ in ()).throw(RuntimeError("decoder unavailable"))
        with self.assertRaisesRegex(RuntimeError, "retained to avoid another paid request"):
            provider.synthesize("Line.", self.root / "a" / "narration")
        cached = next(self.cache.glob("*.mp3"))
        self.assertEqual(cached.read_bytes(), b"ID3-elevenlabs-audio")
        recovered = self._provider()
        recovered.synthesize("Line.", self.root / "b" / "narration")
        self.assertTrue(recovered.cache_hit)
        self.assertEqual(len(self.calls), 1)

    def test_headerless_output_format_is_rejected_before_a_request(self):
        with self.assertRaisesRegex(ValueError, "Unsupported ElevenLabs output_format"):
            ElevenLabsTTSConfig(output_format="pcm_44100")
        self.assertEqual(self.calls, [])

    def test_sideplot_caption_transcription_uses_mixed_narration_path(self):
        from pipeline.sideplot_runner import _caption_events

        package = {"captions": {"timing": "scribe"}, "scenes": [{"narration": "Hello."}]}
        with patch("pipeline.audio.scribe.transcribe_audio", return_value={"words": []}) as transcribe, \
             patch("pipeline.audio.scribe.captions_from_transcript", return_value=([("Hello.", 0.0, 1.0)], 1.0)):
            _caption_events(package, [], 1.0, self.root)
        transcribe.assert_called_once_with(self.root / "narration.wav", self.root / "transcripts")

    def test_failure_is_not_cached(self):
        failing = self._provider(
            client=_sdk_client(self.calls, error=RuntimeError("HTTP 401"))
        )
        with self.assertRaisesRegex(RuntimeError, "ElevenLabs narration failed"):
            failing.synthesize("Line.", self.root / "a" / "narration")

        self.assertEqual(list(self.cache.glob("*.mp3")), [])
        self.assertEqual(list(self.cache.glob("*.part")), [])

        healthy = self._provider()
        healthy.synthesize("Line.", self.root / "b" / "narration")
        self.assertEqual(len(self.calls), 2, "the retry must be an explicit new call")
        self.assertFalse(healthy.cache_hit)

    def test_missing_key_fails_before_any_request(self):
        provider = ElevenLabsTTSProvider(
            api_key="",
            config=ElevenLabsTTSConfig(),
            cache_dir=self.cache,
            client_factory=_sdk_client(self.calls),
            duration_reader=lambda _path: 2.5,
        )
        with self.assertRaisesRegex(RuntimeError, "ELEVENLABS_API_KEY"):
            provider.synthesize("Line.", self.root / "out" / "narration")
        self.assertEqual(self.calls, [])

    def test_concurrent_identical_requests_spend_once(self):
        started = threading.Barrier(2)

        def slow_client(api_key=None, **_kwargs):
            class _TextToSpeech:
                def convert(self, **kwargs):
                    self_calls.append(kwargs)
                    time.sleep(0.2)
                    return [b"ID3-elevenlabs-audio"]

            class _Client:
                def __init__(self):
                    self.text_to_speech = _TextToSpeech()

            return _Client()

        self_calls: list[dict] = []
        results: list[float] = []

        def run(folder: str) -> None:
            provider = ElevenLabsTTSProvider(
                api_key="test-key",
                config=ElevenLabsTTSConfig(),
                cache_dir=self.cache,
                client_factory=slow_client,
                duration_reader=lambda _path: 2.5,
            )
            started.wait()
            provider.synthesize("Same line.", self.root / folder / "narration")
            results.append(1.0)

        threads = [threading.Thread(target=run, args=(name,)) for name in ("a", "b")]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)

        self.assertEqual(len(self_calls), 1, "the file lock must prevent a double spend")
        self.assertEqual(len(results), 2)


class SideplotNarrationTests(unittest.TestCase):
    def setUp(self):
        self._temp = tempfile.TemporaryDirectory(prefix="sideplot_elevenlabs_")
        self.root = Path(self._temp.name)
        self.calls: list[dict] = []

    def tearDown(self):
        self._temp.cleanup()

    def test_provider_defaults_to_elevenlabs_and_honours_explicit_package_choice(self):
        with patch.dict(os.environ, {"SIDEPLOT_TTS_PROVIDER": ""}, clear=False):
            self.assertEqual(_narration_provider({"voice": {}}), "elevenlabs")
            self.assertEqual(
                _narration_provider({"voice": {"provider": "openrouter"}}), "openrouter"
            )
        with patch.dict(os.environ, {"SIDEPLOT_TTS_PROVIDER": "openrouter"}, clear=False):
            self.assertEqual(_narration_provider({"voice": {}}), "openrouter")
        with patch.dict(os.environ, _clean_tts_env(), clear=False):
            self.assertEqual(_narration_model({"voice": {}}, "elevenlabs"), SIDEPLOT_NARRATOR_MODEL)
            self.assertEqual(
                _narration_model({"voice": {"model": DEFAULT_MODEL}}, "elevenlabs"),
                DEFAULT_MODEL,
            )

    def test_unknown_provider_fails_instead_of_using_another_paid_route(self):
        with patch.dict(os.environ, {"SIDEPLOT_TTS_PROVIDER": "fish"}, clear=False):
            with self.assertRaisesRegex(ValueError, "SIDEPLOT_TTS_PROVIDER"):
                _narration_provider({"voice": {}})
        with patch.dict(os.environ, {"SIDEPLOT_TTS_PROVIDER": ""}, clear=False):
            with self.assertRaisesRegex(ValueError, "voice.provider"):
                _narration_provider({"voice": {"provider": "fish"}})

    def test_one_whole_script_request_and_force_rerender_reuses_the_cache(self):
        package = {
            "content_id": "fixture",
            "voice": {"provider": "elevenlabs"},
            "scenes": [
                {"id": "scene_01", "narration": "One.", "purpose": "hook"},
                {"id": "scene_02", "narration": "Two.", "purpose": "escalation"},
                {"id": "scene_03", "narration": "Three.", "purpose": "payoff"},
            ],
        }
        slices = []

        def fake_split(path, texts, out_dir):
            slices.append((Path(path), 1.5))
            return [(Path(path), 1.5) for _ in texts]

        environment = {
            **_clean_tts_env(),
            "ELEVENLABS_API_KEY": "test-key",
            "ELEVENLABS_TTS_CACHE_DIR": str(self.root / "cache"),
        }
        with patch.dict(os.environ, environment, clear=False):
            with patch("elevenlabs.ElevenLabs", _sdk_client(self.calls)), patch(
                "pipeline.audio.elevenlabs_tts.measure_audio_duration",
                lambda _path: 3.0,
            ), patch("pipeline.sideplot_runner._split_narration", fake_split):
                first, hits = _generate_narration(package, self.root / "run_a", force=False)
                second, second_hits = _generate_narration(
                    package, self.root / "run_b", force=True
                )

        self.assertEqual(len(self.calls), 1, "one whole-script request, even on a forced re-render")
        self.assertEqual(len(first), 3)
        self.assertEqual(len(second), 3)
        self.assertEqual(hits, 0)
        self.assertEqual(second_hits, 1)
        request = self.calls[0]
        self.assertEqual(request["voice_id"], SIDEPLOT_NARRATOR_VOICE_ID)
        self.assertEqual(request["model_id"], SIDEPLOT_NARRATOR_MODEL)
        self.assertIn("[dramatic]", request["text"])
        self.assertIn("[tense]", request["text"])
        self.assertIn("[emphasis]", request["text"])
        self.assertIn("[dramatic pause]", request["text"])
        self.assertIn("One.", request["text"])
        self.assertIn("Three.", request["text"])
        # The cache sidecar records the tagged text, never the clean caption
        # script, so provenance matches the request that was actually paid for.
        sidecar = next(self.root.joinpath("cache").glob("*.json"))
        metadata = json.loads(sidecar.read_text(encoding="utf-8"))
        self.assertEqual(metadata["text"], request["text"])
        self.assertEqual(metadata["model"], SIDEPLOT_NARRATOR_MODEL)
        self.assertEqual(metadata["voice_id"], SIDEPLOT_NARRATOR_VOICE_ID)
        self.assertIn("[dramatic]", metadata["directives"])

    def test_legacy_explicit_voice_and_model_keep_plain_prose_and_old_cache(self):
        """A pre-existing package's explicit George/Flash choice is honoured."""
        package = {
            "content_id": "legacy",
            "voice": {
                "provider": "elevenlabs",
                "voice_id": DEFAULT_VOICE_ID,
                "model": DEFAULT_MODEL,
                "stability": "0.55",
            },
            "scenes": [
                {"id": "s1", "narration": "One.", "purpose": "hook"},
                {"id": "s2", "narration": "Two.", "purpose": "payoff"},
            ],
        }
        with patch.dict(os.environ, {**_clean_tts_env(), "ELEVENLABS_API_KEY": "test-key",
                                     "ELEVENLABS_TTS_CACHE_DIR": str(self.root / "legacy_cache")}, clear=False):
            with patch("elevenlabs.ElevenLabs", _sdk_client(self.calls)), patch(
                "pipeline.audio.elevenlabs_tts.measure_audio_duration", lambda _path: 3.0
            ), patch("pipeline.sideplot_runner._split_narration", lambda path, texts, out: []):
                _generate_narration(package, self.root / "legacy_run", force=False)
        request = self.calls[0]
        self.assertEqual(request["voice_id"], DEFAULT_VOICE_ID)
        self.assertEqual(request["model_id"], DEFAULT_MODEL)
        self.assertNotIn("[", request["text"], "Flash must never receive bracketed markup")
        self.assertEqual(request["voice_settings"].stability, 0.55)

    def test_legacy_no_delivery_values_resolve_to_prechange_settings_and_key(self):
        """Review regression: explicit George/Flash must not inherit Lily's values."""
        package = {
            "voice": {
                "provider": "elevenlabs",
                "voice_id": DEFAULT_VOICE_ID,
                "model": DEFAULT_MODEL,
            },
            "scenes": [{"id": "s1", "narration": "One.", "purpose": "hook"}],
        }
        with patch.dict(os.environ, _clean_tts_env(), clear=False):
            config = _elevenlabs_config(package)
        # Literal pre-change values are the contract, not the profile constants.
        self.assertEqual(config.voice_id, DEFAULT_VOICE_ID)
        self.assertEqual(config.model, DEFAULT_MODEL)
        self.assertEqual(config.output_format, DEFAULT_OUTPUT_FORMAT)
        self.assertEqual(config.stability, 0.45)
        self.assertEqual(config.similarity_boost, 0.75)
        self.assertIsNone(config.use_speaker_boost)
        self.assertEqual(config.seed, 20261120)
        self.assertEqual(config.voice_settings(), {"stability": 0.45, "similarity_boost": 0.75})
        # The constants themselves are pinned so future edits cannot drift.
        self.assertEqual(LEGACY_NARRATOR_STABILITY, 0.45)
        self.assertEqual(LEGACY_NARRATOR_SIMILARITY_BOOST, 0.75)
        self.assertEqual(LEGACY_NARRATOR_SEED, 20261120)
        prechange = ElevenLabsTTSConfig(
            voice_id=DEFAULT_VOICE_ID,
            model=DEFAULT_MODEL,
            output_format=DEFAULT_OUTPUT_FORMAT,
            stability=0.45,
            similarity_boost=0.75,
            seed=20261120,
        )
        self.assertEqual(cache_key("One.", config), cache_key("One.", prechange))
        self.assertNotEqual(
            cache_key("One.", config),
            cache_key("One.", ElevenLabsTTSConfig.for_sideplot_narration()),
        )

    def test_legacy_package_reuses_the_prechange_paid_cache_entry(self):
        """A re-render of a legacy package must not charge a new request."""
        text = "One. Two."
        package = {
            "voice": {
                "provider": "elevenlabs",
                "voice_id": DEFAULT_VOICE_ID,
                "model": DEFAULT_MODEL,
            },
            "scenes": [
                {"id": "s1", "narration": "One.", "purpose": "hook"},
                {"id": "s2", "narration": "Two.", "purpose": "payoff"},
            ],
        }
        cache = self.root / "legacy_paid_cache"
        cache.mkdir(parents=True, exist_ok=True)
        with patch.dict(os.environ, _clean_tts_env(), clear=False):
            resolved = _elevenlabs_config(package)
            spoken = _elevenlabs_spoken_text(package, text, resolved)
            self.assertNotIn("[", spoken, "Flash must receive plain prose")
            key = cache_key(spoken, resolved)
        # The pre-change paid take, stored under the pre-change key.
        (cache / f"{key}.mp3").write_bytes(b"pre-paid-audio")
        environment = {
            **_clean_tts_env(),
            "ELEVENLABS_API_KEY": "test-key",
            "ELEVENLABS_TTS_CACHE_DIR": str(cache),
        }
        with patch.dict(os.environ, environment, clear=False):
            with patch("elevenlabs.ElevenLabs", _sdk_client(self.calls)), patch(
                "pipeline.audio.elevenlabs_tts.measure_audio_duration",
                lambda _path: 3.0,
            ), patch(
                "pipeline.sideplot_runner._split_narration", lambda path, texts, out: []
            ):
                _segments, hits = _generate_narration(
                    package, self.root / "legacy_rerender", force=False
                )
        self.assertEqual(hits, 1)
        self.assertEqual(self.calls, [], "the pre-change paid take must be reused")

    def test_default_v3_request_matches_the_approved_sample_tag_pattern(self):
        """Take C (2026-11-20): global prefix, turn emphasis, payoff pause."""
        excerpt = (
            "The lake behind my cabin has one dock. "
            "This week, a second set of footprints appeared. "
            "They led into the water. None came back. "
            "Then last night, footsteps on the dock. Slow. Wet. "
            "This morning the prints led back to my dock."
        )
        package = {
            "voice": {"provider": "elevenlabs"},
            "scenes": [
                {
                    "id": "s1",
                    "narration": (
                        "The lake behind my cabin has one dock. This week, a second "
                        "set of footprints appeared. They led into the water. None came back."
                    ),
                    "purpose": "hook",
                },
                {
                    "id": "s2",
                    "narration": "Then last night, footsteps on the dock. Slow. Wet.",
                    "purpose": "escalation",
                },
                {
                    "id": "s3",
                    "narration": "This morning the prints led back to my dock.",
                    "purpose": "payoff",
                },
            ],
        }
        with patch.dict(os.environ, _clean_tts_env(), clear=False):
            config = _elevenlabs_config(package)
            spoken = _elevenlabs_spoken_text(package, excerpt, config)
        self.assertTrue(spoken.startswith("[dramatic] [tense] "), spoken)
        self.assertIn("[emphasis] Then last night", spoken)
        self.assertIn("[dramatic pause] This morning", spoken)
        # The submitted request body matches the approved sample controls.
        self.assertEqual(config.model, "eleven_v3")
        self.assertEqual(config.voice_id, SIDEPLOT_NARRATOR_VOICE_ID)
        self.assertEqual(config.output_format, "mp3_44100_128")
        self.assertEqual(config.stability, 0.42)
        self.assertEqual(config.similarity_boost, 0.78)
        self.assertIs(config.use_speaker_boost, True)
        self.assertEqual(config.seed, 20261121)
        # Tag words are directives, never spoken prose.
        stripped = re.sub(r"\[[^\[\]]+\]\s*", "", spoken)
        self.assertIsNone(
            re.search(r"(?i)\b(dramatic|tense|emphasis|pause)\b", stripped), stripped
        )

    def test_submitted_directives_reflect_the_actual_tagged_text(self):
        """Report provenance must not claim per-beat tags that were not sent."""
        package = {
            "voice": {"tags": ["emphasis"]},
            "scenes": [{"narration": "One."}, {"narration": "Two."}],
        }
        with patch.dict(os.environ, _clean_tts_env(), clear=False):
            config = _elevenlabs_config(package)
            self.assertEqual(_submitted_directives(package, config), ["[emphasis]"])
            flash = ElevenLabsTTSConfig(model=DEFAULT_MODEL)
            self.assertEqual(_submitted_directives(package, flash), [])
        # Without explicit tags, a substituted script has no reliable beat map
        # and is deliberately sent untagged on v3.
        with patch.dict(os.environ, _clean_tts_env(), clear=False):
            no_tags = {**package, "voice": {}}
            substituted = _elevenlabs_spoken_text(no_tags, "Different script.", config)
            self.assertNotIn("[", substituted)

    def test_tagged_request_uses_a_different_cache_key_than_the_clean_script(self):
        with patch.dict(os.environ, _clean_tts_env(), clear=False):
            config = ElevenLabsTTSConfig.for_sideplot_narration()
        clean = "One. Two."
        tagged = with_emotion_tags(clean, config.model, ["dramatic", "tense"])
        self.assertNotEqual(cache_key(clean, config), cache_key(tagged, config))
        self.assertNotEqual(
            cache_key(tagged, config),
            cache_key(tagged, ElevenLabsTTSConfig.for_sideplot_narration(seed=config.seed + 1)),
        )

    def test_story_tone_is_carried_by_v3_tags_not_by_the_narrator_settings(self):
        calm = {
            "scenes": [{"emotion": "calm, neutral", "narration": "One.", "purpose": "hook"}],
            "voice": {"style": "calm documentary"},
        }
        uneasy = {
            "scenes": [
                {"emotion": "uneasy, quickening", "narration": "One.", "purpose": "escalation"},
                {"emotion": "dread", "narration": "Two.", "purpose": "reveal"},
            ],
            "voice": {"style": "calm documentary"},
        }
        with patch.dict(os.environ, _clean_tts_env(), clear=False):
            first, second = _elevenlabs_config(calm), _elevenlabs_config(uneasy)
        self.assertEqual(first.voice_id, second.voice_id)
        self.assertEqual(first.model, second.model)
        self.assertEqual(first.seed, second.seed)
        self.assertEqual(first.stability, second.stability, "one fixed Lily delivery")
        self.assertEqual(first.stability, SIDEPLOT_NARRATOR_STABILITY)
        # Story context still shapes delivery, through supported v3 directives.
        self.assertNotEqual(_v3_delivery_tags(calm), _v3_delivery_tags(uneasy))
        self.assertEqual(_v3_delivery_tags(uneasy), ["emphasis", "dramatic pause"])

    def test_legacy_non_v3_models_still_get_the_story_stability_leaning(self):
        package = {
            "voice": {"model": DEFAULT_MODEL},
            "scenes": [{"emotion": "uneasy, quickening", "narration": "One."}],
        }
        with patch.dict(os.environ, _clean_tts_env(), clear=False):
            config = _elevenlabs_config(package)
        self.assertEqual(config.stability, _delivery_stability(package))
        self.assertNotEqual(config.stability, SIDEPLOT_NARRATOR_STABILITY)

    def test_explicit_package_voice_settings_are_honoured(self):
        package = {
            "voice": {
                "stability": "0.2",
                "similarity_boost": "0.6",
                "seed": "99",
                "voice_id": "OTHER",
                "use_speaker_boost": False,
                "model": DEFAULT_MODEL,
            },
            "scenes": [],
        }
        with patch.dict(os.environ, _clean_tts_env(), clear=False):
            config = _elevenlabs_config(package)
        self.assertEqual(config.stability, 0.2)
        self.assertEqual(config.similarity_boost, 0.6)
        self.assertEqual(config.seed, 99)
        self.assertEqual(config.voice_id, "OTHER")
        self.assertIs(config.use_speaker_boost, False)
        self.assertEqual(config.model, DEFAULT_MODEL)

    def test_measured_caption_timing_is_default_and_narration_estimate_is_the_fallback(self):
        self.assertEqual(_caption_timing_mode({}), "scribe")
        self.assertEqual(_caption_timing_mode({"captions": {"timing": "narration"}}), "narration")
        self.assertEqual(_caption_timing_mode({"captions": {"enabled": False}}), "disabled")
        self.assertEqual(
            _caption_timing_mode({"captions": {"timing": "scribe", "word_timing_file": "w.json"}}),
            "file",
        )
        transcript = _narration_transcript(
            [{"narration": "One two three.", "start": 0.0, "narration_end": 1.0}]
        )
        self.assertEqual([w["text"] for w in transcript["words"]], ["One", "two", "three."])
        self.assertLessEqual(transcript["words"][-1]["end"], 1.001)

    def test_explicit_package_tags_override_the_story_beats(self):
        package = {
            "voice": {"tags": ["emphasis"]},
            "scenes": [
                {"narration": "One.", "purpose": "hook"},
                {"narration": "Two.", "purpose": "payoff"},
            ],
        }
        with patch.dict(os.environ, _clean_tts_env(), clear=False):
            config = _elevenlabs_config(package)
            spoken = _elevenlabs_spoken_text(
                package, " ".join(s["narration"] for s in package["scenes"]), config
            )
        self.assertTrue(spoken.startswith("[emphasis] "), spoken)
        self.assertIn("One", spoken)
        self.assertIn("two", spoken.casefold())
        self.assertEqual(_v3_delivery_tags({**package, "voice": {"tags": []}}), [])
        with patch.dict(os.environ, _clean_tts_env(), clear=False):
            disabled = _elevenlabs_spoken_text(
                {**package, "voice": {"tags": []}}, "One. Two.", config
            )
        self.assertNotIn("[", disabled)
        self.assertIn("One", disabled)

    def test_caption_script_stays_clean_while_the_v3_request_is_tagged(self):
        package = {
            "captions": {"timing": "narration"},
            "voice": {},
            "scenes": [
                {"id": "s1", "narration": "The dock was empty.", "purpose": "hook",
                 "start": 0.0, "narration_end": 1.0},
                {"id": "s2", "narration": "Then it wasn't.", "purpose": "payoff",
                 "start": 1.0, "narration_end": 2.0},
            ],
        }
        with patch.dict(os.environ, _clean_tts_env(), clear=False):
            config = _elevenlabs_config(package)
            spoken = _elevenlabs_spoken_text(
                package, " ".join(s["narration"] for s in package["scenes"]), config
            )
            captions, mode = _caption_events(package, package["scenes"], 2.0, self.root)
        self.assertEqual(mode, "narration")
        self.assertIn("[dramatic]", spoken)
        self.assertIn("[dramatic pause]", spoken)
        self.assertTrue(captions)
        for text, _start, _end in captions:
            self.assertNotIn("[", text, "captions must never contain provider markup")
        joined = " ".join(text for text, _start, _end in captions)
        self.assertIn("The dock was empty.", joined)
        self.assertNotIn("dramatic", joined)

    def test_env_override_changes_the_whole_script_request_and_gates_tags(self):
        package = {
            "content_id": "env-override",
            "voice": {"provider": "elevenlabs"},
            "scenes": [
                {"id": "s1", "narration": "One.", "purpose": "hook"},
                {"id": "s2", "narration": "Two.", "purpose": "payoff"},
            ],
        }
        environment = {
            **_clean_tts_env(),
            "ELEVENLABS_API_KEY": "test-key",
            "ELEVENLABS_TTS_CACHE_DIR": str(self.root / "env_cache"),
            "ELEVENLABS_TTS_VOICE_ID": "operator-voice",
            "ELEVENLABS_TTS_MODEL": DEFAULT_MODEL,
        }
        with patch.dict(os.environ, environment, clear=False):
            with patch("elevenlabs.ElevenLabs", _sdk_client(self.calls)), patch(
                "pipeline.audio.elevenlabs_tts.measure_audio_duration", lambda _path: 3.0
            ), patch("pipeline.sideplot_runner._split_narration", lambda path, texts, out: []):
                _generate_narration(package, self.root / "run", force=False)
        request = self.calls[0]
        self.assertEqual(request["voice_id"], "operator-voice")
        self.assertEqual(request["model_id"], DEFAULT_MODEL)
        self.assertNotIn("[", request["text"], "an operator's non-v3 model gets plain prose")


class BriefNarrationTests(unittest.TestCase):
    def setUp(self):
        self._temp = tempfile.TemporaryDirectory(prefix="brief_elevenlabs_")
        self.root = Path(self._temp.name)

    def tearDown(self):
        self._temp.cleanup()

    def test_brief_defaults_to_elevenlabs(self):
        with patch.dict(os.environ, {"SIDEPLOT_TTS_PROVIDER": ""}, clear=False):
            self.assertEqual(brief_runner._narration_provider(), "elevenlabs")
        self.assertEqual(brief_runner._narration_model("elevenlabs"), DEFAULT_MODEL)
        self.assertEqual(brief_runner._narration_model("openrouter"), brief_runner.FISH_MODEL)

    def test_brief_preflight_checks_the_selected_provider_key(self):
        with patch.dict(
            os.environ,
            {
                "ELEVENLABS_API_KEY": "",
                "OPENROUTER_API_KEY": "o",
                "PEXELS_API_KEY": "p",
                "NVIDIA_API_KEY": "n",
            },
            clear=False,
        ), patch("pipeline.brief_runner.shutil.which", return_value="/ffmpeg"):
            with self.assertRaisesRegex(RuntimeError, "ELEVENLABS_API_KEY"):
                brief_runner._preflight("elevenlabs")
            brief_runner._preflight("openrouter")

    def test_processor_makes_exactly_one_elevenlabs_request(self):
        processor = AudioProcessor(_processor_config(self.root))
        processor._music_mood = "tense"
        calls: list[tuple[str, Path]] = []

        def synthesize(text, output):
            produced = Path(output)
            produced.parent.mkdir(parents=True, exist_ok=True)
            produced.write_bytes(b"fake-mp3")
            calls.append((text, produced))
            return TTSResult(
                path=produced,
                duration_seconds=3.0,
                provider="elevenlabs",
                model=DEFAULT_MODEL,
            )

        fake_provider = SimpleNamespace(synthesize=synthesize)
        with patch.dict(os.environ, {"ELEVENLABS_API_KEY": "test-key"}, clear=False):
            with patch(
                "pipeline.audio.processor.ElevenLabsTTSProvider",
                return_value=fake_provider,
            ) as provider_class, patch.object(
                AudioProcessor,
                "_canonical_narration",
                lambda self, source, out_dir, suffix: str(source),
            ), patch.object(
                AudioProcessor,
                "_narration_duration",
                lambda self, path, fallback: 3.0,
            ):
                narration, duration = processor._generate_tts(
                    "Line one. Line two.",
                    "story",
                    10.0,
                    None,
                    self.root / "out",
                    tts_provider="elevenlabs",
                )

        self.assertEqual(len(calls), 1, "no per-segment retry for ElevenLabs")
        self.assertEqual(calls[0][0], "Line one. Line two.")
        self.assertEqual(narration, str(calls[0][1]))
        self.assertEqual(duration, 3.0)
        self.assertEqual(provider_class.call_count, 1)
        self.assertEqual(processor._tts_metadata["tts_provider"], "elevenlabs")
        self.assertEqual(processor._tts_metadata["tts_model"], DEFAULT_MODEL)
        self.assertFalse(processor._tts_metadata["fallback_used"])
        self.assertEqual(processor._tts_calls, 1)
        self.assertEqual(processor._tts_mode, "single")

    def test_elevenlabs_failure_raises_instead_of_falling_back(self):
        processor = AudioProcessor(_processor_config(self.root))
        processor._music_mood = "tense"
        failing = SimpleNamespace(
            synthesize=lambda text, output: (_ for _ in ()).throw(
                RuntimeError("ElevenLabs narration failed: HTTP 401")
            )
        )
        with patch.dict(os.environ, {"ELEVENLABS_API_KEY": "test-key"}, clear=False):
            with patch(
                "pipeline.audio.processor.ElevenLabsTTSProvider", return_value=failing
            ), patch("pipeline.audio.processor.generate_enhanced_audio") as edge_tts:
                with self.assertRaisesRegex(RuntimeError, "ElevenLabs narration failed"):
                    processor._generate_tts(
                        "Line.",
                        "story",
                        10.0,
                        None,
                        self.root / "out",
                        tts_provider="elevenlabs",
                    )
        edge_tts.assert_not_called()


class SideplotPreflightTests(unittest.TestCase):
    def setUp(self):
        self._temp = tempfile.TemporaryDirectory(prefix="sideplot_preflight_")
        self.root = Path(self._temp.name)
        self.package = {
            "_package_path": str(self.root / "sideplot.json"),
            "content_id": "fixture",
            "assets": [],
            "scenes": [],
            "voice": {},
            "captions": {"enabled": True, "timing": "scribe"},
        }

    def tearDown(self):
        self._temp.cleanup()

    def _run(self, environment: dict[str, str]) -> None:
        with patch.dict(os.environ, environment, clear=False), patch(
            "pipeline.sideplot_runner.load_package", return_value=dict(self.package)
        ), patch("pipeline.sideplot_runner.shutil.which", return_value="/ffmpeg"):
            run_sideplot(self.package["_package_path"])

    def test_elevenlabs_route_requires_the_elevenlabs_key(self):
        with self.assertRaisesRegex(RuntimeError, "ELEVENLABS_API_KEY"):
            self._run(
                {
                    "SIDEPLOT_TTS_PROVIDER": "elevenlabs",
                    "ELEVENLABS_API_KEY": "",
                    "OPENROUTER_API_KEY": "openrouter-key",
                    "NVIDIA_API_KEY": "nvidia-key",
                }
            )

    def test_openrouter_route_still_requires_the_openrouter_key(self):
        with self.assertRaisesRegex(RuntimeError, "OPENROUTER_API_KEY"):
            self._run(
                {
                    "SIDEPLOT_TTS_PROVIDER": "openrouter",
                    "OPENROUTER_API_KEY": "",
                    "ELEVENLABS_API_KEY": "elevenlabs-key",
                    "NVIDIA_API_KEY": "nvidia-key",
                }
            )

    def test_scribe_captions_require_the_nvidia_key_not_elevenlabs(self):
        with self.assertRaisesRegex(RuntimeError, "NVIDIA_API_KEY"):
            self._run(
                {
                    "SIDEPLOT_TTS_PROVIDER": "elevenlabs",
                    "ELEVENLABS_API_KEY": "elevenlabs-key",
                    "NVIDIA_API_KEY": "",
                }
            )


if __name__ == "__main__":
    unittest.main()

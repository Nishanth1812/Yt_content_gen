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

import os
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
    SIDEPLOT_NARRATOR_SEED,
    SIDEPLOT_NARRATOR_SIMILARITY_BOOST,
    SIDEPLOT_NARRATOR_STABILITY,
    ElevenLabsTTSConfig,
    ElevenLabsTTSProvider,
    cache_key,
)
from pipeline.audio.openrouter_tts import TTSResult
from pipeline.audio.processor import AudioProcessor
from pipeline.sideplot_runner import (
    _caption_timing_mode,
    _delivery_stability,
    _elevenlabs_config,
    _generate_narration,
    _narration_model,
    _narration_provider,
    _narration_transcript,
    run_sideplot,
)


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

    def test_sideplot_narration_uses_one_stable_supported_identity(self):
        config = ElevenLabsTTSConfig.for_sideplot_narration()
        self.assertEqual(config.voice_id, DEFAULT_VOICE_ID)
        self.assertEqual(config.model, DEFAULT_MODEL)
        self.assertEqual(config.output_format, DEFAULT_OUTPUT_FORMAT)
        self.assertEqual(config.stability, SIDEPLOT_NARRATOR_STABILITY)
        self.assertEqual(config.similarity_boost, SIDEPLOT_NARRATOR_SIMILARITY_BOOST)
        self.assertEqual(config.seed, SIDEPLOT_NARRATOR_SEED)
        self.assertEqual(
            config.voice_settings(),
            {"stability": SIDEPLOT_NARRATOR_STABILITY, "similarity_boost": SIDEPLOT_NARRATOR_SIMILARITY_BOOST},
        )

    def test_sideplot_setting_precedence_package_over_env_over_story(self):
        with patch.dict(
            os.environ,
            {"ELEVENLABS_TTS_STABILITY": "0.9", "ELEVENLABS_TTS_SEED": "7"},
            clear=False,
        ):
            env_wins = ElevenLabsTTSConfig.for_sideplot_narration(story_stability=0.3)
            self.assertEqual(env_wins.stability, 0.9)
            self.assertEqual(env_wins.seed, 7)
            package_wins = ElevenLabsTTSConfig.for_sideplot_narration(stability=0.2, seed=11)
            self.assertEqual(package_wins.stability, 0.2)
            self.assertEqual(package_wins.seed, 11)
        with patch.dict(
            os.environ,
            {"ELEVENLABS_TTS_STABILITY": "", "ELEVENLABS_TTS_SEED": ""},
            clear=False,
        ):
            story = ElevenLabsTTSConfig.for_sideplot_narration(story_stability=0.33)
            self.assertEqual(story.stability, 0.33)
            self.assertEqual(story.seed, SIDEPLOT_NARRATOR_SEED)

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
        self.assertEqual(_narration_model({"voice": {}}, "elevenlabs"), DEFAULT_MODEL)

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
                {"id": "scene_01", "narration": "One."},
                {"id": "scene_02", "narration": "Two."},
            ],
        }
        slices = []

        def fake_split(path, texts, out_dir):
            slices.append((Path(path), 1.5))
            return [(Path(path), 1.5) for _ in texts]

        environment = {
            "ELEVENLABS_API_KEY": "test-key",
            "ELEVENLABS_TTS_CACHE_DIR": str(self.root / "cache"),
            "SIDEPLOT_TTS_PROVIDER": "",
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
        self.assertEqual(len(first), 2)
        self.assertEqual(len(second), 2)
        self.assertEqual(hits, 0)
        self.assertEqual(second_hits, 1)
        self.assertNotIn("[", self.calls[0]["text"])

    def test_story_emotion_sets_delivery_without_changing_the_narrator(self):
        calm = {"scenes": [{"emotion": "calm, neutral"}], "voice": {"style": "calm documentary"}}
        uneasy = {
            "scenes": [{"emotion": "uneasy, quickening"} for _ in range(4)],
            "voice": {"style": "calm documentary"},
        }
        self.assertNotEqual(_delivery_stability(calm), _delivery_stability(uneasy))
        with patch.dict(
            os.environ,
            {"ELEVENLABS_TTS_STABILITY": "", "ELEVENLABS_TTS_SEED": ""},
            clear=False,
        ):
            first, second = _elevenlabs_config(calm), _elevenlabs_config(uneasy)
        self.assertEqual(first.voice_id, second.voice_id)
        self.assertEqual(first.model, second.model)
        self.assertEqual(first.seed, second.seed)
        self.assertNotEqual(first.stability, second.stability)

    def test_explicit_package_voice_settings_are_honoured(self):
        package = {
            "voice": {"stability": "0.2", "similarity_boost": "0.6", "seed": "99", "voice_id": "OTHER"},
            "scenes": [],
        }
        with patch.dict(
            os.environ,
            {"ELEVENLABS_TTS_STABILITY": "", "ELEVENLABS_TTS_SEED": ""},
            clear=False,
        ):
            config = _elevenlabs_config(package)
        self.assertEqual(config.stability, 0.2)
        self.assertEqual(config.similarity_boost, 0.6)
        self.assertEqual(config.seed, 99)
        self.assertEqual(config.voice_id, "OTHER")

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
            {"ELEVENLABS_API_KEY": "", "PEXELS_API_KEY": "p", "NVIDIA_API_KEY": "n"},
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

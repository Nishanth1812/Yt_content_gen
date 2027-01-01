"""Tests for deterministic audio cache inputs and measured audio stages."""

import shutil
import pytest
import unittest
import wave
from tempfile import TemporaryDirectory
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from core.config import PipelineConfig
from pipeline.audio import mixdown
from pipeline.audio.aligner import AlignedWord, WordAlignment
from pipeline.audio.openrouter_tts import TTSResult
from pipeline.audio.processor import AudioProcessor, audio_cache_key
from pipeline.audio.timing import align_subtitle_script
from pipeline.audio.voice_lock import DEFAULT_DRIFT_THRESHOLD, DriftReport
from pipeline.text_cleanup import preprocess_script_for_drama


#: Every key the stage result must expose after the voice-lock rewrite.
REQUIRED_STAGE_KEYS = (
    "tts",
    "processing",
    "sfx",
    "music",
    "cache_hit",
    "tts_provider",
    "tts_model",
    "fallback_used",
    "audio_timeline",
    "alignment",
    "alignment_method",
    "script_ratio",
    "drift",
    "tts_calls",
    "tts_mode",
    "loudness",
    "voice_anchor",
)


def _write_wav(path, seconds, sample_rate=48000, channels=1):
    """Write a decodable silent WAV (keeps the tests offline and fast)."""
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
    """Stand-in for ``mixdown.mix_master`` that keeps the voice track intact."""
    shutil.copyfile(voice, dst)
    measurement = mixdown.LoudnessMeasurement(
        integrated_lufs=-14.0, true_peak_db=-1.0, loudness_range=7.0
    )
    return mixdown.MixResult(
        path=str(dst),
        duration_seconds=2.0,
        loudness=measurement,
    )


def _word_alignment(texts, duration=2.0):
    """Build a synthetic word-level alignment covering ``texts`` in order."""
    words = []
    cursor = 0.05
    step = max(0.02, (duration - 0.1) / max(1, sum(len(t.split()) for t in texts)))
    for text in texts:
        for token in text.split():
            words.append(
                AlignedWord(text=token.strip(".,!?"), start=round(cursor, 3), end=round(cursor + step, 3))
            )
            cursor += step
    return WordAlignment(
        words=tuple(words),
        script_ratio=0.42,
        method="faster-whisper",
        audio_duration=duration,
    )


class TestAudioCacheKey(unittest.TestCase):
    def test_same_audio_inputs_share_a_key(self):
        first = audio_cache_key("A short script.", "Unsettling Mystery", PipelineConfig, "tense")
        second = audio_cache_key("A short script.", "Unsettling Mystery", PipelineConfig, "tense")
        self.assertEqual(first, second)

    def test_voice_or_music_changes_the_key(self):
        voice_key = audio_cache_key("A short script.", "Unsettling Mystery", PipelineConfig, "tense")
        mood_key = audio_cache_key("A short script.", "Unsettling Mystery", PipelineConfig, "uplifting")
        self.assertNotEqual(voice_key, mood_key)

    def test_voice_reference_changes_the_key(self):
        with TemporaryDirectory() as directory:
            prompt = Path(directory) / "voice.wav"
            prompt.write_bytes(b"reference-a")
            first = audio_cache_key(
                "A short script.", "Unsettling Mystery", PipelineConfig, "tense", str(prompt)
            )
            prompt.write_bytes(b"reference-b")
            second = audio_cache_key(
                "A short script.", "Unsettling Mystery", PipelineConfig, "tense", str(prompt)
            )
        self.assertNotEqual(first, second)

    def test_loudness_target_changes_the_key(self):
        loud = audio_cache_key(
            "A short script.",
            "Unsettling Mystery",
            PipelineConfig,
            "tense",
            target_loudness=-14.0,
        )
        quiet = audio_cache_key(
            "A short script.",
            "Unsettling Mystery",
            PipelineConfig,
            "tense",
            target_loudness=-16.0,
        )
        self.assertNotEqual(loud, quiet)

    def test_voice_anchor_bytes_change_the_key(self):
        with TemporaryDirectory() as directory:
            anchor = Path(directory) / "voice_anchor.wav"
            anchor.write_bytes(b"anchor-a")
            first = audio_cache_key(
                "A short script.",
                "Unsettling Mystery",
                PipelineConfig,
                "tense",
                voice_anchor_path=str(anchor),
            )
            anchor.write_bytes(b"anchor-b")
            second = audio_cache_key(
                "A short script.",
                "Unsettling Mystery",
                PipelineConfig,
                "tense",
                voice_anchor_path=str(anchor),
            )
        self.assertNotEqual(first, second)

    def test_mix_gains_and_alignment_model_change_the_key(self):
        base = audio_cache_key(
            "A short script.",
            "Unsettling Mystery",
            PipelineConfig,
            "tense",
            music_gain_db=-2.0,
            sfx_gain_db=-6.0,
            alignment_model="tiny.en",
        )
        louder_music = audio_cache_key(
            "A short script.",
            "Unsettling Mystery",
            PipelineConfig,
            "tense",
            music_gain_db=-4.0,
            sfx_gain_db=-6.0,
            alignment_model="tiny.en",
        )
        bigger_model = audio_cache_key(
            "A short script.",
            "Unsettling Mystery",
            PipelineConfig,
            "tense",
            music_gain_db=-2.0,
            sfx_gain_db=-6.0,
            alignment_model="small.en",
        )
        self.assertNotEqual(base, louder_music)
        self.assertNotEqual(base, bigger_model)


class TestAudioStageResult(unittest.TestCase):
    def _config(self, directory):
        return SimpleNamespace(
            tts_provider="openrouter",
            use_chatterbox=False,
            cache_enabled=False,
            assets_dir=str(directory),
            cache_dir=str(directory),
            use_background_music=False,
            audio_preset="dramatic",
        )

    def test_stage_result_exposes_alignment_drift_and_loudness(self):
        with TemporaryDirectory() as directory:
            output = Path(directory) / "openrouter_single"
            audio = _write_wav(output.with_suffix(".wav"), 2.0)
            provider = Mock()
            provider.synthesize.return_value = TTSResult(
                path=audio,
                duration_seconds=2.0,
                provider="openrouter",
                model="fish-audio/model",
            )
            alignment = _word_alignment(
                ["The door opened.", "The timestamp changed."]
            )
            drift = DriftReport(
                score=0.95,
                max_distance=0.95,
                mean_distance=0.96,
                window_count=1,
                threshold=DEFAULT_DRIFT_THRESHOLD,
            )
            processor = AudioProcessor(self._config(directory))
            processor.enable_processing = False
            processor.enable_sfx = False
            processor.enable_music = False

            with patch(
                "pipeline.audio.processor.resolve_voice_anchor", return_value=None
            ), patch.object(
                AudioProcessor, "_should_mint_anchor", return_value=False
            ), patch(
                "pipeline.audio.processor.openrouter_keys",
                return_value=SimpleNamespace(has_keys=True, current=lambda: "key"),
            ), patch(
                "pipeline.audio.processor.OpenRouterTTSProvider", return_value=provider
            ), patch(
                "pipeline.audio.processor.align_narration", return_value=alignment
            ), patch(
                "pipeline.audio.processor.measure_segment_drift", return_value=drift
            ), patch(
                "pipeline.audio.mixdown.mix_master", side_effect=_fake_mix_master
            ):
                path, duration, stages = processor.process(
                    "The door opened. The timestamp changed.",
                    "Unsettling Mystery",
                    2.0,
                    output_dir=directory,
                )

            for key in REQUIRED_STAGE_KEYS:
                self.assertIn(key, stages)

            self.assertTrue(Path(path).is_file())
            self.assertAlmostEqual(duration, 2.0, delta=0.05)
            self.assertEqual(stages["tts_mode"], "single")
            self.assertEqual(stages["tts_calls"], 1)
            self.assertEqual(stages["tts_provider"], "openrouter")
            self.assertEqual(stages["alignment_method"], "faster-whisper")
            self.assertAlmostEqual(stages["script_ratio"], 0.42)
            self.assertEqual(stages["alignment"]["method"], "faster-whisper")
            self.assertTrue(stages["drift"]["passed"])
            self.assertAlmostEqual(stages["drift"]["max_distance"], 0.95)
            self.assertIsNotNone(stages["audio_timeline"])
            self.assertEqual(len(stages["audio_timeline"]["segments"]), 2)
            self.assertEqual(stages["loudness"]["integrated_lufs"], -14.0)
            self.assertEqual(stages["loudness"]["true_peak_db"], -1.0)
            self.assertEqual(stages["loudness"]["loudness_range"], 7.0)

    def test_failed_drift_is_reported_not_hidden(self):
        with TemporaryDirectory() as directory:
            output = Path(directory) / "openrouter_single"
            audio = _write_wav(output.with_suffix(".wav"), 2.0)
            provider = Mock()
            provider.synthesize.return_value = TTSResult(
                path=audio,
                duration_seconds=2.0,
                provider="openrouter",
                model="fish-audio/model",
            )
            drift = DriftReport(
                score=0.72,
                max_distance=0.72,
                mean_distance=0.70,
                window_count=3,
                threshold=DEFAULT_DRIFT_THRESHOLD,
            )
            processor = AudioProcessor(self._config(directory))
            processor.enable_processing = False
            processor.enable_sfx = False
            processor.enable_music = False

            with patch(
                "pipeline.audio.processor.resolve_voice_anchor", return_value=None
            ), patch.object(
                AudioProcessor, "_should_mint_anchor", return_value=False
            ), patch(
                "pipeline.audio.processor.openrouter_keys",
                return_value=SimpleNamespace(has_keys=True, current=lambda: "key"),
            ), patch(
                "pipeline.audio.processor.OpenRouterTTSProvider", return_value=provider
            ), patch(
                "pipeline.audio.processor.align_narration",
                return_value=_word_alignment(
                    ["The door opened.", "The timestamp changed."]
                ),
            ), patch(
                "pipeline.audio.processor.measure_segment_drift", return_value=drift
            ), patch(
                "pipeline.audio.mixdown.mix_master", side_effect=_fake_mix_master
            ):
                _, _, stages = processor.process(
                    "The door opened. The timestamp changed.",
                    "Unsettling Mystery",
                    2.0,
                    output_dir=directory,
                )

            self.assertFalse(stages["drift"]["passed"])
            self.assertAlmostEqual(stages["drift"]["max_distance"], 0.72)


class TestVoiceAnchorMinting(unittest.TestCase):
    """A fresh checkout has no anchor media: mint it once, then pin it."""

    SCRIPT = "The door opened. The timestamp changed."

    def _config(self, directory, provider="openrouter"):
        return SimpleNamespace(
            tts_provider=provider,
            use_chatterbox=False,
            cache_enabled=False,
            assets_dir=str(directory),
            cache_dir=str(directory),
            use_background_music=False,
            audio_preset="dramatic",
        )

    def _processor(self, directory, provider="openrouter"):
        processor = AudioProcessor(self._config(directory, provider))
        processor.enable_processing = False
        processor.enable_sfx = False
        processor.enable_music = False
        return processor

    @pytest.mark.ffmpeg
    def test_missing_anchor_is_minted_and_used_as_reference(self):
        with TemporaryDirectory() as directory:
            task_dir = Path(directory)
            calls = []

            def synthesize(text, output_path):
                calls.append(str(text))
                audio = _write_wav(Path(str(output_path) + ".wav"), 2.0)
                return TTSResult(
                    path=audio,
                    duration_seconds=2.0,
                    provider="openrouter",
                    model="fish-audio/model",
                )

            provider = Mock()
            provider.config = SimpleNamespace(model="fish-audio/model")
            provider.synthesize.side_effect = synthesize
            processor = self._processor(directory)

            with patch(
                "pipeline.audio.processor.resolve_voice_anchor", return_value=None
            ), patch(
                "pipeline.audio.processor.openrouter_keys",
                return_value=SimpleNamespace(has_keys=True, current=lambda: "key"),
            ), patch(
                "pipeline.audio.processor.OpenRouterTTSProvider", return_value=provider
            ) as provider_class, patch(
                "pipeline.audio.processor.align_narration",
                return_value=_word_alignment(["The door opened.", "The timestamp changed."]),
            ), patch(
                "pipeline.audio.processor.measure_segment_drift",
                return_value=DriftReport(
                    score=0.96,
                    max_distance=0.96,
                    mean_distance=0.97,
                    window_count=1,
                    threshold=DEFAULT_DRIFT_THRESHOLD,
                ),
            ), patch(
                "pipeline.audio.mixdown.mix_master", side_effect=_fake_mix_master
            ):
                path, _, stages = processor.process(
                    self.SCRIPT,
                    "Unsettling Mystery",
                    2.0,
                    output_dir=directory,
                )

            anchor_wav = task_dir / "audio" / "voice_anchor.wav"
            anchor_txt = task_dir / "audio" / "voice_anchor.txt"
            self.assertTrue(Path(path).is_file())
            self.assertTrue(anchor_wav.is_file())
            self.assertTrue(anchor_txt.is_file())
            self.assertEqual(stages["voice_anchor"], str(anchor_wav))

            # The minted anchor is canonical: 44.1 kHz, 16-bit, mono.
            with wave.open(str(anchor_wav), "rb") as handle:
                self.assertEqual(handle.getframerate(), 44100)
                self.assertEqual(handle.getnchannels(), 1)
                self.assertEqual(handle.getsampwidth(), 2)

            # One call for the anchor, one for the whole-script narration...
            self.assertEqual(len(calls), 2)
            self.assertEqual(calls[1], self.SCRIPT)
            self.assertNotEqual(calls[0], self.SCRIPT)
            self.assertEqual(anchor_txt.read_text(encoding="utf-8").strip(), calls[0])

            # ...and the narration provider was configured with that anchor.
            narration_config = provider_class.call_args.kwargs["config"]
            self.assertEqual(narration_config.reference_audio, str(anchor_wav))
            self.assertTrue(narration_config.reference_text)
            self.assertEqual(stages["tts_mode"], "single")

    def test_minting_is_attempted_once_and_never_breaks_the_run(self):
        with TemporaryDirectory() as directory:
            provider = Mock()
            provider.config = SimpleNamespace(model="fish-audio/model")
            provider.synthesize.side_effect = RuntimeError("upstream 502")
            processor = self._processor(directory)

            with patch(
                "pipeline.audio.processor.openrouter_keys",
                return_value=SimpleNamespace(has_keys=True, current=lambda: "key"),
            ), patch(
                "pipeline.audio.processor.OpenRouterTTSProvider", return_value=provider
            ):
                self.assertIsNone(processor._mint_voice_anchor(None, "fish-audio/model"))
                # Second attempt is a no-op, not another provider call.
                self.assertIsNone(processor._mint_voice_anchor(None, "fish-audio/model"))

            provider.synthesize.assert_called_once()
            self.assertFalse((Path(directory) / "audio" / "voice_anchor.wav").exists())

    def test_non_openrouter_provider_never_mints(self):
        with TemporaryDirectory() as directory:
            processor = self._processor(directory, provider="edge-tts")
            with patch(
                "pipeline.audio.processor.openrouter_keys",
                return_value=SimpleNamespace(has_keys=True, current=lambda: "key"),
            ):
                self.assertFalse(processor._should_mint_anchor(None))


class TestAudioCaptionTiming(unittest.TestCase):
    def test_caption_intervals_scale_to_measured_audio_duration(self):
        captions = [("First", 0.0, 2.0), ("Second", 2.0, 4.0)]

        aligned = align_subtitle_script(captions, 4.0, 5.0)

        self.assertEqual(aligned, [("First", 0.0, 2.5), ("Second", 2.5, 5.0)])

    def test_tts_preprocessing_preserves_caption_words(self):
        script = "Then I saw the door. Suddenly it opened."

        self.assertEqual(preprocess_script_for_drama(script), script)


if __name__ == "__main__":
    unittest.main()

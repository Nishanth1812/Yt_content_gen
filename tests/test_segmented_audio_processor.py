"""Tests for segmented narration through the audio processor."""

import shutil
import unittest
import wave
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

from pipeline.audio import mixdown
from pipeline.audio.aligner import AlignedWord, WordAlignment
from pipeline.audio.openrouter_tts import TTSResult
from pipeline.audio.processor import AudioProcessor
from pipeline.audio.voice_lock import DriftReport
from pipeline.performance_plan import NarrationSegment, PerformancePlan

SCRIPT = "The door opened. The timestamp changed."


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


def _script_alignment(texts, duration=3.0):
    """Synthetic measured alignment: one ordered word per token."""
    words = []
    cursor = 0.05
    step = max(0.02, (duration - 0.1) / max(1, sum(len(text.split()) for text in texts)))
    for text in texts:
        for token in text.split():
            words.append(
                AlignedWord(
                    text=token.strip(".,!?"),
                    start=round(cursor, 3),
                    end=round(cursor + step, 3),
                )
            )
            cursor += step
    return WordAlignment(
        words=tuple(words),
        script_ratio=0.9,
        method="faster-whisper",
        audio_duration=duration,
    )


def _fake_mix_master(voice, dst, **kwargs):
    shutil.copyfile(voice, dst)
    return mixdown.MixResult(
        path=str(dst),
        duration_seconds=0.0,
        loudness=mixdown.LoudnessMeasurement(
            integrated_lufs=-14.0, true_peak_db=-1.0, loudness_range=7.0
        ),
    )


def _recording_provider(durations, fail_single=False):
    """Provider double: records text, writes real 48 kHz WAVs."""
    calls: list[str] = []
    remaining = list(durations)
    provider = Mock()
    provider.config = SimpleNamespace(model="fish-audio/model")

    def synthesize(text, output_path):
        calls.append(str(text))
        if fail_single and len(calls) == 1:
            raise RuntimeError("upstream 502")
        seconds = remaining.pop(0) if remaining else 1.0
        path = _write_wav(Path(str(output_path) + ".wav"), seconds)
        return TTSResult(
            path=path,
            duration_seconds=seconds,
            provider="openrouter",
            model="fish-audio/model",
        )

    provider.synthesize.side_effect = synthesize
    return provider, calls


class TestSegmentedAudioProcessor(unittest.TestCase):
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

    def _process(self, directory, provider, plan=None):
        processor = AudioProcessor(self._config(directory))
        processor.enable_processing = False
        processor.enable_sfx = False
        processor.enable_music = False
        alignment = _script_alignment(SCRIPT.split(". ")[:2])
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
            "pipeline.audio.processor.measure_segment_drift",
            return_value=DriftReport(
                score=0.0,
                max_distance=0.0,
                mean_distance=0.0,
                window_count=1,
                threshold=0.15,
            ),
        ), patch(
            "pipeline.audio.mixdown.mix_master", side_effect=_fake_mix_master
        ):
            return processor.process(
                SCRIPT,
                "Mystery",
                15.0,
                performance_plan=plan,
                output_dir=directory,
            )

    def test_processor_synthesizes_each_performance_segment(self):
        plan = PerformancePlan(
            segments=(
                NarrationSegment("hook", "The door opened.", beat_role="hook"),
                NarrationSegment("reveal", "The timestamp changed.", beat_role="reveal"),
            )
        )
        provider, calls = _recording_provider([1.0, 2.0], fail_single=True)

        with TemporaryDirectory() as directory:
            path, duration, stages = self._process(directory, provider, plan)
            self.assertTrue(Path(path).is_file())

        # One whole-script attempt, then one call per performance segment.
        self.assertEqual(provider.synthesize.call_count, 3)
        self.assertEqual(calls[0], SCRIPT)
        self.assertEqual(calls[1], plan.segments[0].cue_text())
        self.assertEqual(calls[2], plan.segments[1].cue_text())
        self.assertAlmostEqual(duration, 3.0, delta=0.1)
        self.assertEqual(stages["tts_provider"], "openrouter")
        self.assertEqual(stages["tts_mode"], "segmented")
        self.assertEqual(stages["tts_calls"], 3)
        self.assertEqual(len(stages["audio_timeline"]["segments"]), 2)
        self.assertEqual(
            [segment["id"] for segment in stages["audio_timeline"]["segments"]],
            ["hook", "reveal"],
        )

    def test_segmented_fallback_produces_timeline_and_alignment(self):
        provider, _ = _recording_provider([1.0, 2.0], fail_single=True)

        with TemporaryDirectory() as directory:
            _, _, stages = self._process(directory, provider, plan=None)

        self.assertEqual(stages["tts_mode"], "segmented")
        self.assertIsNotNone(stages["audio_timeline"])
        self.assertEqual(len(stages["audio_timeline"]["segments"]), 2)
        self.assertEqual(
            [segment["id"] for segment in stages["audio_timeline"]["segments"]],
            ["segment_01", "segment_02"],
        )
        self.assertIsNotNone(stages["alignment"])
        self.assertEqual(stages["alignment_method"], "faster-whisper")
        self.assertGreater(stages["script_ratio"], 0.0)
        self.assertGreater(stages["alignment"]["audio_duration"], 0.0)
        # Measured spans are ordered and inside the narration duration.
        segments = stages["audio_timeline"]["segments"]
        self.assertLessEqual(segments[0]["end"], segments[1]["end"])
        self.assertLessEqual(
            segments[-1]["end"], stages["audio_timeline"]["duration_seconds"] + 1e-6
        )

    def test_single_call_wins_when_the_provider_succeeds(self):
        provider, calls = _recording_provider([3.0])

        with TemporaryDirectory() as directory:
            _, _, stages = self._process(directory, provider, plan=None)

        self.assertEqual(provider.synthesize.call_count, 1)
        self.assertEqual(calls, [SCRIPT])
        self.assertEqual(stages["tts_mode"], "single")
        self.assertEqual(stages["tts_calls"], 1)
        self.assertEqual(len(stages["audio_timeline"]["segments"]), 2)


if __name__ == "__main__":
    unittest.main()

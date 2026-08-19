"""Tests for segmented narration through the audio processor."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

from pipeline.audio.openrouter_tts import TTSResult
from pipeline.audio.processor import AudioProcessor
from pipeline.performance_plan import NarrationSegment, PerformancePlan


class TestSegmentedAudioProcessor(unittest.TestCase):
    def test_processor_synthesizes_each_performance_segment(self):
        plan = PerformancePlan(
            segments=(
                NarrationSegment("hook", "The door opened.", beat_role="hook"),
                NarrationSegment("reveal", "The timestamp changed.", beat_role="reveal"),
            )
        )
        config = SimpleNamespace(
            tts_provider="openrouter",
            use_chatterbox=False,
            cache_enabled=False,
            assets_dir=".",
            cache_dir=".",
            use_background_music=False,
        )
        provider = Mock()
        provider.synthesize.side_effect = [
            TTSResult(Path("hook.mp3"), 1.0, "openrouter", "fish-audio/model"),
            TTSResult(Path("reveal.mp3"), 2.0, "openrouter", "fish-audio/model"),
        ]

        processor = AudioProcessor(config)
        processor.enable_processing = False
        processor.enable_sfx = False
        processor.enable_music = False
        with TemporaryDirectory() as directory, \
             patch("pipeline.audio.processor.openrouter_keys", return_value=SimpleNamespace(has_keys=True, current=lambda: "key")), \
             patch("pipeline.audio.processor.OpenRouterTTSProvider", return_value=provider), \
             patch("pipeline.audio.processor.compose_segment_audio", return_value=Path(directory) / "narration.wav"):
            path, duration, stages = processor.process(
                "The door opened. The timestamp changed.",
                "Mystery",
                15.0,
                performance_plan=plan,
                output_dir=directory,
            )

        self.assertEqual(provider.synthesize.call_count, 2)
        self.assertEqual(duration, 3.0)
        self.assertEqual(stages["tts_provider"], "openrouter")
        self.assertEqual(len(stages["audio_timeline"]["segments"]), 2)
        self.assertEqual(path, str(Path(directory) / "narration.wav"))


if __name__ == "__main__":
    unittest.main()

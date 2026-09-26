import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from pydub import AudioSegment, generators

from pipeline.sideplot_runner import _mix_audio


class SideplotAudioTests(unittest.TestCase):
    def test_silence_event_mutes_source_bed_but_keeps_narration(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            narration = root / "narration.wav"
            source = root / "source.wav"
            output = root / "mix.wav"
            with generators.Sine(220).to_audio_segment(duration=2000).apply_gain(-10).export(narration, format="wav"):
                pass
            with generators.Sine(880).to_audio_segment(duration=2000).apply_gain(-10).export(source, format="wav"):
                pass
            package = {"sound_design": {"source_events": [{"asset_id": "buzz", "start": 0, "end": 2, "gain_db": 12}], "silence_events": [{"start": .8, "end": 1.2}]}}
            scenes = [{"id": "scene", "start": 0, "end": 2, "narration_end": 2, "narration_path": str(narration)}]
            _mix_audio(package, scenes, {"buzz": source}, 2, output)
            with output.open("rb") as source_file:
                mixed = AudioSegment.from_file(source_file)
            source_band_before = mixed[:700].high_pass_filter(500).rms
            source_band_during = mixed[850:1150].high_pass_filter(500).rms
            voice_band_during = mixed[850:1150].low_pass_filter(500).rms
            self.assertGreater(source_band_before, 50)
            self.assertLess(source_band_during, source_band_before / 2)
            self.assertGreater(voice_band_during, 50)


if __name__ == "__main__":
    unittest.main()

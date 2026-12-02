import pytest
import tempfile
import unittest
from pathlib import Path

from pydub import AudioSegment
from pydub.generators import Sine

from pipeline.sideplot_runner import _split_narration


class SplitNarrationTest(unittest.TestCase):
    @pytest.mark.ffmpeg
    def test_slices_sum_to_total_and_snap_to_silence(self):
        tone = lambda hz, ms: Sine(hz).to_audio_segment(duration=ms).apply_gain(-6)
        gap = AudioSegment.silent(duration=500)
        take = tone(220, 1500) + gap + tone(330, 2000) + gap + tone(440, 2000)
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "take.wav"
            take.export(src, format="wav")
            slices = _split_narration(src, ["a" * 14, "b" * 19, "c" * 19], Path(tmp) / "out")
        self.assertEqual(len(slices), 3)
        self.assertAlmostEqual(sum(d for _, d in slices), len(take) / 1000, places=2)
        # Boundaries sit inside the silences at 1.5-2.0s and 4.0-4.5s.
        self.assertTrue(1.5 <= slices[0][1] <= 2.0)
        self.assertTrue(4.0 <= slices[0][1] + slices[1][1] <= 4.5)


if __name__ == "__main__":
    unittest.main()

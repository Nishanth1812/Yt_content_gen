import pytest
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from pydub import AudioSegment, generators
from pydub.effects import compress_dynamic_range

from core.config import SIDEPLOT_PROFILE
from pipeline.audio.elevenlabs_tts import (
    SIDEPLOT_NARRATOR_MODEL,
    SIDEPLOT_NARRATOR_VOICE_ID,
    ElevenLabsTTSConfig,
)
from pipeline.sideplot_runner import (
    _compress_narration,
    _elevenlabs_spoken_text,
    _mix_audio,
    _split_narration,
)


class SideplotAudioTests(unittest.TestCase):
    def test_compress_narration_preserves_32_bit_samples(self):
        segment = generators.Sine(220).to_audio_segment(duration=100).set_sample_width(4)
        options = {"threshold": -22.0, "ratio": 3.0, "attack": 5.0, "release": 60.0}
        reference = compress_dynamic_range(segment, **options)
        result = _compress_narration(segment, **options)
        self.assertEqual(result.sample_width, reference.sample_width)
        self.assertEqual(result.raw_data, reference.raw_data)

    def test_compress_narration_matches_pydub_sample_for_sample(self):
        # The vectorised compressor must stay bit-identical to the pydub
        # original: any drift changes the delivered narration bed.
        segment = generators.Sine(220).to_audio_segment(duration=2500).apply_gain(-18)
        options = {"threshold": -22.0, "ratio": 3.0, "attack": 5.0, "release": 60.0}
        reference = compress_dynamic_range(segment, **options)
        accelerated = _compress_narration(segment, **options)
        self.assertEqual(reference._data, accelerated._data)

    def test_compress_narration_matches_pydub_across_signals_and_settings(self):
        # The vectorised envelope (above-threshold loop + below-threshold hold)
        # and the vectorised log/pow must stay bit-identical to pydub across
        # stereo, mono, quiet material and several compressor settings.
        options = [
            {"threshold": -22.0, "ratio": 3.0, "attack": 5.0, "release": 60.0},
            {"threshold": -30.0, "ratio": 6.0, "attack": 2.0, "release": 20.0},
            {"threshold": -12.0, "ratio": 2.0, "attack": 10.0, "release": 100.0},
        ]
        stereo = (
            generators.Sine(220).to_audio_segment(duration=900).apply_gain(-6)
            .overlay(generators.Sine(440).to_audio_segment(duration=900).apply_gain(-24))
            .set_channels(2)
        )
        signals = [
            ("stereo", stereo),
            ("quiet", AudioSegment.silent(duration=600, frame_rate=44100).set_channels(2)),
            ("mono", generators.Sine(330).to_audio_segment(duration=700).apply_gain(-15)),
        ]
        for name, signal in signals:
            for option in options:
                with self.subTest(signal=name, **option):
                    reference = compress_dynamic_range(signal, **option)
                    accelerated = _compress_narration(signal, **option)
                    self.assertEqual(reference._data, accelerated._data)

    def test_v3_directives_are_added_only_to_the_spoken_request(self):
        package = {
            "voice": {},
            "scenes": [
                {"id": "s1", "narration": "The dock was empty.", "purpose": "hook"},
                {"id": "s2", "narration": "Then it wasn't.", "purpose": "payoff"},
            ],
        }
        script = " ".join(scene["narration"] for scene in package["scenes"])
        v3 = ElevenLabsTTSConfig(
            voice_id=SIDEPLOT_NARRATOR_VOICE_ID, model=SIDEPLOT_NARRATOR_MODEL
        )
        flash = ElevenLabsTTSConfig(model="eleven_flash_v2_5")

        spoken = _elevenlabs_spoken_text(package, script, v3)
        plain = _elevenlabs_spoken_text(package, script, flash)

        self.assertIn("[dramatic]", spoken)
        self.assertIn("[dramatic pause]", spoken)
        self.assertNotIn("[", plain, "non-v3 models must never see markup")
        # Timing, slicing and captions keep the clean script, not the tags.
        self.assertNotIn("[", script)
        self.assertTrue(all("[" not in scene["narration"] for scene in package["scenes"]))

    def test_explicit_tags_never_leak_to_flash(self):
        """Even a package carrying v3 tags is stripped for a non-v3 model."""
        package = {
            "voice": {"tags": ["dramatic", "emphasis"]},
            "scenes": [{"id": "s1", "narration": "One.", "purpose": "hook"}],
        }
        flash = ElevenLabsTTSConfig(model="eleven_flash_v2_5")
        v3 = ElevenLabsTTSConfig(model=SIDEPLOT_NARRATOR_MODEL)
        self.assertNotIn("[", _elevenlabs_spoken_text(package, "One.", flash))
        self.assertIn("[dramatic]", _elevenlabs_spoken_text(package, "One.", v3))

    @pytest.mark.ffmpeg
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
            package = {"sound_design": {"duck_db": -6, "source_events": [{"asset_id": "buzz", "start": 0, "end": 2, "gain_db": 12}], "silence_events": [{"start": .8, "end": 1.2}]}}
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

    def test_sideplot_mix_targets_delivery_loudness_with_normalizer_headroom(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            narration = root / "narration.wav"
            output = root / "mix.wav"
            with generators.Sine(220).to_audio_segment(duration=1000).apply_gain(-10).export(narration, format="wav"):
                pass

            def copy_normalized(source, destination, **_kwargs):
                Path(destination).write_bytes(Path(source).read_bytes())

            scenes = [{"id": "scene", "start": 0, "end": 1, "narration_end": 1, "narration_path": str(narration)}]
            with patch("pipeline.audio.mixdown.normalize_loudness", side_effect=copy_normalized) as normalize:
                _mix_audio({"sound_design": {}}, scenes, {}, 1, output)

            self.assertEqual(
                normalize.call_args.kwargs["target_lufs"],
                SIDEPLOT_PROFILE.target_lufs + 0.25,
            )

    def test_slice_bounds_snap_to_silence_and_keep_a_minimum_length(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            audio = root / "voice.wav"
            with AudioSegment.silent(duration=3000, frame_rate=48000).set_channels(2).export(audio, format="wav"):
                pass
            with patch("pydub.silence.detect_silence", return_value=[(900, 1100), (2000, 2200)]):
                slices = _split_narration(audio, ["one two", "three four", "five six"], root / "slices")

            self.assertEqual(len(slices), 3)
            self.assertTrue(all(seconds >= 0.6 - 1e-6 for _, seconds in slices), slices)
            # The first bound is the 1.0s pause; the second snaps to the 2.1s
            # pause rather than the 2.0s proportional estimate (no mid-word cut).
            self.assertAlmostEqual(slices[0][1], 1.0, places=2)
            self.assertAlmostEqual(slices[1][1], 1.1, places=2)

    @pytest.mark.ffmpeg
    def test_short_take_is_shared_proportionally_instead_of_claiming_a_600ms_floor(self):
        # 1.2s for three lines cannot give every slice 600ms. The documented
        # behaviour is a proportional split, not padding or a dropped scene.
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            audio = root / "short.wav"
            with AudioSegment.silent(duration=1200, frame_rate=48000).set_channels(2).export(audio, format="wav"):
                pass
            with patch("pydub.silence.detect_silence", return_value=[]):
                slices = _split_narration(audio, ["one", "two", "three"], root / "slices")

            self.assertEqual(len(slices), 3)
            self.assertTrue(all(seconds > 0 for _, seconds in slices), slices)
            self.assertAlmostEqual(sum(seconds for _, seconds in slices), 1.2, places=1)
            self.assertTrue(all(path.is_file() for path, _ in slices))
            # The floor was relaxed, so no slice is falsely reported as >=600ms.
            self.assertTrue(any(seconds < 0.6 for _, seconds in slices), slices)


if __name__ == "__main__":
    unittest.main()

"""Tests for the EBU R128 mixdown module (no network, no real TTS)."""

from __future__ import annotations

import pytest

import json
import math
import subprocess
import unittest
import wave
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np

from pipeline.audio.mixdown import (
    DEFAULT_TARGET_LUFS,
    MixResult,
    _ffprobe_binary,
    build_music_bed,
    measure_loudness,
    mix_master,
    normalize_loudness,
)

RATE = 48000


def _write_wav(path: Path, samples: np.ndarray, rate: int = RATE) -> Path:
    """Write mono float samples in [-1, 1] as 16-bit PCM using stdlib wave."""
    clipped = np.clip(samples, -1.0, 1.0)
    pcm = (clipped * 32767.0).astype("<i2")
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(pcm.tobytes())
    return path


def _tone(duration: float, frequency: float = 1000.0, amplitude: float = 0.08,
          rate: int = RATE) -> np.ndarray:
    """Constant-amplitude sine, ~-22 dBFS at the default amplitude."""
    t = np.arange(int(duration * rate), dtype=np.float64) / rate
    return (amplitude * np.sin(2.0 * np.pi * frequency * t)).astype(np.float64)


def _probe(path: Path) -> tuple[int, int, float]:
    """(channels, sample_rate, duration_seconds) via ffprobe.

    ffmpeg writes 24-bit masters as WAVE_FORMAT_EXTENSIBLE, which the stdlib
    ``wave`` module refuses to open, so probe the real header instead.
    """
    result = subprocess.run(
        [
            _ffprobe_binary(),
            "-v",
            "error",
            "-select_streams",
            "a:0",
            "-show_entries",
            "stream=channels,sample_rate:format=duration",
            "-of",
            "json",
            str(path),
        ],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    payload = json.loads(result.stdout)
    stream = payload["streams"][0]
    duration = float(payload.get("format", {}).get("duration") or 0.0)
    return int(stream["channels"]), int(stream["sample_rate"]), duration


class TestMeasureLoudness(unittest.TestCase):
    @pytest.mark.ffmpeg
    def test_silent_file_measures_about_minus_70_without_raising(self):
        with TemporaryDirectory() as directory:
            silent = _write_wav(Path(directory) / "silent.wav", np.zeros(RATE))
            measurement = measure_loudness(silent)

        self.assertLessEqual(measurement.integrated_lufs, -60.0)
        self.assertLessEqual(measurement.integrated_lufs, -69.0)
        self.assertTrue(math.isfinite(measurement.true_peak_db))

    @pytest.mark.ffmpeg
    def test_tone_returns_finite_integrated_loudness(self):
        with TemporaryDirectory() as directory:
            tone = _write_wav(Path(directory) / "tone.wav", _tone(1.5))
            measurement = measure_loudness(tone)

        self.assertTrue(math.isfinite(measurement.integrated_lufs))
        self.assertGreater(measurement.integrated_lufs, -40.0)
        self.assertLess(measurement.integrated_lufs, 0.0)


class TestNormalizeLoudness(unittest.TestCase):
    @pytest.mark.ffmpeg
    def test_two_pass_hits_target_and_peak(self):
        with TemporaryDirectory() as directory:
            tone = _write_wav(Path(directory) / "tone.wav", _tone(3.0))
            out = Path(directory) / "normalized.wav"
            reported = normalize_loudness(tone, out)

            self.assertTrue(out.is_file())
            measured = measure_loudness(out)

        self.assertAlmostEqual(
            measured.integrated_lufs, DEFAULT_TARGET_LUFS, delta=0.5
        )
        self.assertLessEqual(measured.true_peak_db, -1.0 + 0.2)
        self.assertAlmostEqual(reported.integrated_lufs,
                               measured.integrated_lufs, delta=0.5)
        self.assertNotEqual(reported.normalization_type, "skipped-silent")

    @pytest.mark.ffmpeg
    def test_output_is_48k_stereo(self):
        with TemporaryDirectory() as directory:
            tone = _write_wav(Path(directory) / "tone.wav", _tone(1.0))
            out = Path(directory) / "normalized.wav"
            normalize_loudness(tone, out)
            channels, rate, _duration = _probe(out)

        self.assertEqual(rate, 48000)
        self.assertEqual(channels, 2)

    @pytest.mark.ffmpeg
    def test_no_separate_preflight_measure_on_source(self):
        with TemporaryDirectory() as directory:
            tone = _write_wav(Path(directory) / "tone.wav", _tone(1.0))
            out = Path(directory) / "normalized.wav"
            with patch(
                "pipeline.audio.mixdown.measure_loudness", wraps=measure_loudness
            ) as measure_mock:
                normalize_loudness(tone, out, apply_voice_chain=False)
                self.assertTrue(out.is_file())
                self.assertEqual(measure_mock.call_count, 1)
                measured_path = Path(measure_mock.call_args.args[0]).resolve()
                self.assertNotEqual(measured_path, tone.resolve())

    @pytest.mark.ffmpeg
    def test_near_silent_source_is_skipped_not_amplified(self):
        with TemporaryDirectory() as directory:
            silent = _write_wav(Path(directory) / "silent.wav",
                                np.zeros(int(RATE * 0.5)))
            out = Path(directory) / "normalized.wav"
            reported = normalize_loudness(silent, out)

            self.assertTrue(out.is_file())

        self.assertEqual(reported.normalization_type, "skipped-silent")
        self.assertLessEqual(reported.integrated_lufs, -60.0)


class TestBuildMusicBed(unittest.TestCase):
    @pytest.mark.ffmpeg
    def test_bed_is_looped_to_requested_duration(self):
        with TemporaryDirectory() as directory:
            source = _write_wav(Path(directory) / "loop.wav",
                                _tone(0.75, frequency=220.0, amplitude=0.2))
            bed = Path(directory) / "bed.wav"
            returned = build_music_bed(source, bed, duration_seconds=2.5,
                                       fade_in=0.2, fade_out=0.4)

            self.assertEqual(Path(returned), bed)
            channels, rate, duration = _probe(bed)

        self.assertEqual(rate, 48000)
        self.assertEqual(channels, 2)
        self.assertGreaterEqual(duration, 2.5 - 0.01)


class TestMixMaster(unittest.TestCase):
    def _sources(self, directory: Path, voice_duration: float = 3.0):
        voice = _write_wav(directory / "voice.wav",
                           _tone(voice_duration, 180.0, 0.08, rate=44100))
        music_source = _write_wav(directory / "music_src.wav",
                                  _tone(1.0, 150.0, 0.2))
        music = Path(directory) / "music_bed.wav"
        build_music_bed(music_source, music, voice_duration, gain_db=-8.0)
        sfx = _write_wav(directory / "sfx.wav", _tone(0.6, 900.0, 0.3))
        return voice, music, sfx

    @pytest.mark.ffmpeg
    def test_voice_only_returns_finite_result(self):
        with TemporaryDirectory() as directory:
            voice, _music, _sfx = self._sources(Path(directory))
            out = Path(directory) / "master.wav"
            result = mix_master(voice, out)

            self.assertIsInstance(result, MixResult)
            self.assertTrue(Path(result.path).is_file())
            self.assertTrue(math.isfinite(result.loudness.integrated_lufs))
            self.assertGreater(result.duration_seconds, 2.5)
            self.assertAlmostEqual(result.loudness.integrated_lufs,
                                   DEFAULT_TARGET_LUFS, delta=0.5)
            self.assertGreater(result.voice_lufs, -60.0)

    @pytest.mark.ffmpeg
    def test_voice_music_sfx_mix_is_complete(self):
        with TemporaryDirectory() as directory:
            voice, music, sfx = self._sources(Path(directory))
            out = Path(directory) / "master.wav"
            result = mix_master(voice, out, music=music, sfx=sfx)
            channels, rate, duration = _probe(out)
            voice_duration = _probe(voice)[2]

        self.assertGreaterEqual(result.duration_seconds, voice_duration - 0.1)
        self.assertGreaterEqual(duration, voice_duration - 0.1)
        self.assertGreater(result.music_lufs, -70.0)
        self.assertGreater(result.sfx_lufs, -70.0)
        self.assertEqual(rate, 48000)
        self.assertEqual(channels, 2)

    @pytest.mark.ffmpeg
    def test_mix_is_not_nine_db_quiet(self):
        """amix normalize=1 would make the music mix ~9.5 dB quieter."""
        with TemporaryDirectory() as directory:
            voice, music, _sfx = self._sources(Path(directory))
            voice_only = mix_master(voice, Path(directory) / "voice_only.wav")
            with_music = mix_master(
                voice, Path(directory) / "with_music.wav", music=music
            )

        delta = abs(
            with_music.loudness.integrated_lufs
            - voice_only.loudness.integrated_lufs
        )
        self.assertLessEqual(delta, 1.5)
        self.assertAlmostEqual(with_music.loudness.integrated_lufs,
                               DEFAULT_TARGET_LUFS, delta=0.5)

    @pytest.mark.ffmpeg
    def test_final_master_is_48k_stereo(self):
        with TemporaryDirectory() as directory:
            voice, _music, _sfx = self._sources(Path(directory), 1.5)
            out = Path(directory) / "master.wav"
            mix_master(voice, out)
            channels, rate, _duration = _probe(out)

        self.assertEqual(rate, 48000)
        self.assertEqual(channels, 2)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()

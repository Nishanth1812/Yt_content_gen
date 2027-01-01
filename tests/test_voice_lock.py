"""Tests for the voice-consistency (voice lock) module."""

from __future__ import annotations

import importlib.util
import pytest

import json
import os
import subprocess
import sys
import tempfile
import unittest
import unittest.mock
import wave
from pathlib import Path

import numpy as np

from pipeline.audio.voice_lock import (
    DEFAULT_DRIFT_THRESHOLD,
    METHOD_MFCC,
    METHOD_SPEAKER,
    METHOD_UNAVAILABLE,
    DriftReport,
    VoiceAnchor,
    _active_method,
    enforce_consistent_voice,
    measure_drift,
    measure_segment_drift,
    resolve_voice_anchor,
    speaker_similarity,
    timbre_distance,
)


def _speaker_encoder_stack_present() -> bool:
    """True when the optional media extra that provides resemblyzer/torch is installed."""
    return (
        importlib.util.find_spec("resemblyzer") is not None
        and importlib.util.find_spec("torch") is not None
    )


_SAMPLE_RATE = 22050
_DURATION = 2.0
#: Similarity threshold high enough that a re-rolled voice cannot clear it.
_TIGHT_THRESHOLD = 0.95


def _samples_tone(frequency: float, duration: float = _DURATION) -> np.ndarray:
    """Deterministic pure tone samples in -1..1."""
    time = np.linspace(0.0, duration, int(_SAMPLE_RATE * duration), endpoint=False)
    envelope = np.minimum(1.0, np.minimum(time, duration - time) / 0.05)
    return (0.25 * envelope * np.sin(2.0 * np.pi * frequency * time)).astype(np.float64)


def _samples_noise(duration: float = _DURATION) -> np.ndarray:
    """Deterministic noise burst samples in -1..1."""
    generator = np.random.default_rng(20260217)
    return (0.1 * generator.uniform(-1.0, 1.0, int(_SAMPLE_RATE * duration))).astype(np.float64)


def _write_wav(path: Path, samples: np.ndarray) -> None:
    """Write float samples as a 16-bit mono wav file via the stdlib wave module."""
    clipped = np.clip(samples, -1.0, 1.0)
    pcm = (clipped * 32767.0).astype("<i2").tobytes()
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(_SAMPLE_RATE)
        handle.writeframes(pcm)


class VoiceLockTestBase(unittest.TestCase):
    """Shared fixture: synth tones, noise and mixed narration in a temp dir."""

    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory(prefix="voice_lock_tests_")
        self.addCleanup(self._temp.cleanup)
        base = Path(self._temp.name)
        self.tone220 = base / "tone220.wav"
        self.tone440 = base / "tone440.wav"
        self.noise = base / "noise.wav"
        self.mixed = base / "mixed.wav"
        _write_wav(self.tone220, _samples_tone(220.0))
        _write_wav(self.tone440, _samples_tone(440.0))
        _write_wav(self.noise, _samples_noise())
        _write_wav(self.mixed, np.concatenate([_samples_tone(220.0), _samples_tone(440.0)]))


class ThresholdTests(unittest.TestCase):
    def test_default_threshold_is_on_the_similarity_scale(self) -> None:
        self.assertEqual(DEFAULT_DRIFT_THRESHOLD, 0.80)

    def test_locked_voice_passes_and_rerolled_voice_fails(self) -> None:
        locked = DriftReport(
            score=0.95,
            max_distance=0.95,
            mean_distance=0.96,
            window_count=3,
            threshold=DEFAULT_DRIFT_THRESHOLD,
        )
        rerolled = DriftReport(
            score=0.60,
            max_distance=0.60,
            mean_distance=0.71,
            window_count=3,
            threshold=DEFAULT_DRIFT_THRESHOLD,
        )
        self.assertTrue(locked.passed)
        self.assertFalse(rerolled.passed)

    def test_report_exposes_similarity_aliases(self) -> None:
        report = DriftReport(
            score=0.91,
            max_distance=0.91,
            mean_distance=0.94,
            window_count=2,
            threshold=DEFAULT_DRIFT_THRESHOLD,
        )
        self.assertAlmostEqual(report.min_similarity, 0.91)
        self.assertAlmostEqual(report.mean_similarity, 0.94)
        self.assertAlmostEqual(report.distance, 0.09)
        payload = report.to_dict()
        self.assertAlmostEqual(payload["min_similarity"], 0.91)
        self.assertAlmostEqual(payload["mean_similarity"], 0.94)
        # Legacy keys stay readable and carry the new similarities.
        self.assertAlmostEqual(payload["max_distance"], 0.91)
        self.assertAlmostEqual(payload["mean_distance"], 0.94)


class SpeakerSimilarityTests(VoiceLockTestBase):
    @pytest.mark.media
    @pytest.mark.skipif(importlib.util.find_spec("librosa") is None, reason="optional librosa audio analysis dependency is unavailable")
    def test_same_file_is_a_near_perfect_match(self) -> None:
        self.assertGreaterEqual(speaker_similarity(self.tone220, self.tone220), 0.85)
        self.assertGreaterEqual(speaker_similarity(self.noise, self.noise), 0.85)

    @pytest.mark.media
    @pytest.mark.skipif(importlib.util.find_spec("librosa") is None, reason="optional librosa audio analysis dependency is unavailable")
    def test_different_voices_score_clearly_lower(self) -> None:
        same = speaker_similarity(self.tone220, self.tone220)
        different = speaker_similarity(self.tone220, self.tone440)
        self.assertLess(different, same)
        self.assertLess(different, DEFAULT_DRIFT_THRESHOLD)


class TimbreDistanceTests(VoiceLockTestBase):
    @pytest.mark.media
    @pytest.mark.skipif(importlib.util.find_spec("librosa") is None, reason="optional librosa audio analysis dependency is unavailable")
    def test_file_against_itself_is_near_zero(self) -> None:
        self.assertLess(timbre_distance(self.tone220, self.tone220), 0.02)

    @pytest.mark.media
    @pytest.mark.skipif(importlib.util.find_spec("librosa") is None, reason="optional librosa audio analysis dependency is unavailable")
    def test_different_tones_are_clearly_apart(self) -> None:
        self_distance = timbre_distance(self.tone220, self.tone220)
        tone_distance = timbre_distance(self.tone220, self.tone440)
        self.assertGreater(tone_distance, 0.05)
        self.assertGreater(tone_distance, self_distance)

    def test_mixed_narration_differs_from_tone_anchor(self) -> None:
        self.assertGreater(timbre_distance(self.mixed, self.tone220), 0.05)

    def test_distance_is_the_complement_of_similarity(self) -> None:
        similarity = speaker_similarity(self.tone220, self.tone440)
        self.assertAlmostEqual(timbre_distance(self.tone220, self.tone440), 1.0 - similarity)


class MeasureDriftTests(VoiceLockTestBase):
    @pytest.mark.media
    @pytest.mark.skipif(importlib.util.find_spec("librosa") is None, reason="optional librosa audio analysis dependency is unavailable")
    def test_matching_anchor_passes(self) -> None:
        report = measure_drift(
            self.tone220, self.tone220, window_seconds=1.0, hop_seconds=1.0
        )
        self.assertIsInstance(report, DriftReport)
        # Test-only installs measure with the librosa MFCC fallback. The
        # speaker-embedding path is optional and belongs to the media extra.
        self.assertEqual(report.method, _active_method())
        self.assertIn(report.method, (METHOD_SPEAKER, METHOD_MFCC))
        if _speaker_encoder_stack_present():
            self.assertEqual(report.method, METHOD_SPEAKER)
        else:
            self.assertEqual(report.method, METHOD_MFCC)
        self.assertGreater(report.score, 0.85)
        self.assertTrue(report.passed)

    @pytest.mark.media
    @pytest.mark.skipif(importlib.util.find_spec("librosa") is None, reason="optional librosa audio analysis dependency is unavailable")
    def test_mixed_narration_drifts_from_tone_anchor(self) -> None:
        matching = measure_drift(
            self.tone220, self.tone220, window_seconds=0.5, hop_seconds=0.25
        )
        mixed = measure_drift(
            self.mixed, self.tone220, window_seconds=0.5, hop_seconds=0.25
        )
        # Similarity: a drifted narration scores LOWER than a matching one.
        self.assertLess(mixed.score, matching.score)
        self.assertLess(mixed.min_similarity, DEFAULT_DRIFT_THRESHOLD)
        self.assertFalse(mixed.passed)

    @pytest.mark.media
    @pytest.mark.skipif(importlib.util.find_spec("librosa") is None, reason="optional librosa audio analysis dependency is unavailable")
    def test_score_is_the_worst_window(self) -> None:
        report = measure_drift(
            self.mixed, self.tone220, window_seconds=0.5, hop_seconds=0.5
        )
        self.assertGreater(report.window_count, 0)
        self.assertLessEqual(report.score, report.mean_similarity + 1e-9)
        self.assertAlmostEqual(report.score, report.min_similarity)
        self.assertAlmostEqual(report.score, report.max_distance)

    @pytest.mark.media
    @pytest.mark.skipif(importlib.util.find_spec("librosa") is None, reason="optional librosa audio analysis dependency is unavailable")
    def test_short_narration_compares_whole_file(self) -> None:
        report = measure_drift(self.tone220, self.tone440, window_seconds=5.0)
        self.assertLess(report.score, 0.90)
        self.assertTrue(
            any("narration-shorter-than-window" in detail for detail in report.details)
        )


class MeasureSegmentDriftTests(VoiceLockTestBase):
    @pytest.mark.media
    @pytest.mark.skipif(importlib.util.find_spec("librosa") is None, reason="optional librosa audio analysis dependency is unavailable")
    def test_consistent_segments_score_higher_than_rotating_voices(self) -> None:
        consistent = measure_segment_drift(
            [self.tone220, self.tone220, self.tone220], threshold=DEFAULT_DRIFT_THRESHOLD
        )
        rotating = measure_segment_drift(
            [self.tone220, self.tone440, self.noise], threshold=DEFAULT_DRIFT_THRESHOLD
        )
        self.assertGreater(consistent.score, rotating.score)
        self.assertLess(rotating.score, DEFAULT_DRIFT_THRESHOLD)
        self.assertTrue(consistent.passed)
        self.assertFalse(rotating.passed)

    def test_fewer_than_two_segments_scores_perfect(self) -> None:
        report = measure_segment_drift([self.tone220])
        self.assertEqual(report.score, 1.0)
        self.assertTrue(report.passed)


class EnforceConsistentVoiceTests(VoiceLockTestBase):
    @pytest.mark.media
    @pytest.mark.skipif(importlib.util.find_spec("librosa") is None, reason="optional librosa audio analysis dependency is unavailable")
    def test_mixed_voices_fail_tight_threshold(self) -> None:
        report = enforce_consistent_voice(
            [self.tone220, self.tone440, self.noise], threshold=_TIGHT_THRESHOLD
        )
        self.assertFalse(report.passed)
        self.assertEqual(report.threshold, _TIGHT_THRESHOLD)

    def test_consistent_voices_pass_with_anchor(self) -> None:
        report = enforce_consistent_voice(
            [self.tone220, self.tone220],
            anchor_path=self.tone220,
            threshold=DEFAULT_DRIFT_THRESHOLD,
        )
        self.assertTrue(report.passed)
        self.assertEqual(report.anchor_path, str(self.tone220))

    def test_never_raises_on_missing_files(self) -> None:
        report = enforce_consistent_voice([Path("nope1.wav"), Path("nope2.wav")])
        self.assertIsInstance(report, DriftReport)
        # Worst possible similarity, never an exception.
        if report.method == METHOD_UNAVAILABLE:
            # No librosa and no speaker encoder: a missing optional stack
            # must not block the caller.
            self.assertTrue(report.passed)
            self.assertEqual(report.score, 1.0)
            return
        self.assertFalse(report.passed)
        self.assertEqual(report.method, _active_method())
        self.assertIn(report.method, (METHOD_SPEAKER, METHOD_MFCC))
        if _speaker_encoder_stack_present():
            self.assertEqual(report.method, METHOD_SPEAKER)
        else:
            self.assertEqual(report.method, METHOD_MFCC)
        self.assertEqual(report.score, 0.0)


class FallbackTests(VoiceLockTestBase):
    def test_mfcc_fallback_is_reported_and_converted_to_similarity(self) -> None:
        with unittest.mock.patch(
            "pipeline.audio.voice_lock._voice_encoder", return_value=None
        ):
            report = measure_drift(
                self.tone220, self.tone220, window_seconds=0.5, hop_seconds=0.5
            )
            self.assertEqual(report.method, "mfcc-fallback")
            self.assertGreater(report.score, 0.90)
            self.assertTrue(report.passed)
            self.assertLess(timbre_distance(self.tone220, self.tone220), 0.02)

    def test_unavailable_stack_passes_without_blocking(self) -> None:
        with unittest.mock.patch(
            "pipeline.audio.voice_lock._voice_encoder", return_value=None
        ), unittest.mock.patch(
            "pipeline.audio.voice_lock._features_available", return_value=False
        ):
            report = measure_drift(self.tone220, self.tone440)
        self.assertEqual(report.method, "unavailable")
        self.assertEqual(report.score, 1.0)
        self.assertTrue(report.passed)
        self.assertIn("drift-check-unavailable", report.details)


class LazyImportTests(unittest.TestCase):
    def test_import_does_not_load_the_speaker_encoder(self) -> None:
        """A fresh interpreter must import the module without loading torch."""
        repo_root = Path(__file__).resolve().parents[1]
        code = (
            "import json;"
            "import pipeline.audio.voice_lock as voice_lock;"
            "print(json.dumps({"
            "'encoder': voice_lock._ENCODER is None,"
            "'torch': 'torch' in __import__('sys').modules,"
            "'resemblyzer': 'resemblyzer' in __import__('sys').modules,"
            "}))"
        )
        completed = subprocess.run(
            [sys.executable, "-c", code],
            cwd=str(repo_root),
            capture_output=True,
            text=True,
            timeout=180,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        payload = json.loads(completed.stdout.strip().splitlines()[-1])
        self.assertTrue(payload["encoder"])
        self.assertFalse(payload["torch"])
        self.assertFalse(payload["resemblyzer"])


class ResolveVoiceAnchorTests(VoiceLockTestBase):
    def test_returns_none_when_nothing_exists(self) -> None:
        # Point the repo-level search at an empty tree: the checked-in
        # assets/audio/voice_anchor.wav must not leak into this assertion.
        with unittest.mock.patch.dict(os.environ, {}, clear=False), unittest.mock.patch(
            "pipeline.audio.voice_lock._REPO_ROOT", Path(self._temp.name) / "no_repo"
        ):
            os.environ.pop("PLOTFLICKS_VOICE_ANCHOR", None)
            self.assertIsNone(resolve_voice_anchor(config_path=None))
            self.assertIsNone(
                resolve_voice_anchor(config_path=Path(self._temp.name) / "gone.wav")
            )

    def test_env_var_anchor_is_resolved(self) -> None:
        with unittest.mock.patch.dict(
            os.environ, {"PLOTFLICKS_VOICE_ANCHOR": str(self.tone440)}
        ):
            anchor = resolve_voice_anchor(provider="elevenlabs", model="tts")
        self.assertIsNotNone(anchor)
        self.assertIsInstance(anchor, VoiceAnchor)
        self.assertEqual(anchor.audio_path, str(self.tone440))
        self.assertEqual(anchor.provider, "elevenlabs")
        self.assertEqual(anchor.model, "tts")

    def test_explicit_config_path_wins(self) -> None:
        with unittest.mock.patch.dict(
            os.environ, {"PLOTFLICKS_VOICE_ANCHOR": str(self.tone440)}
        ):
            anchor = resolve_voice_anchor(config_path=self.tone220)
        self.assertEqual(anchor.audio_path, str(self.tone220))

    def test_sibling_transcript_is_returned_as_reference_text(self) -> None:
        transcript = self.tone220.with_suffix(".txt")
        transcript.write_text(
            "Every door was locked before eight. Nobody asked who took the keys.\n",
            encoding="utf-8",
        )
        anchor = resolve_voice_anchor(config_path=self.tone220, reference_text="ignored")
        self.assertIsNotNone(anchor)
        self.assertEqual(
            anchor.reference_text,
            "Every door was locked before eight. Nobody asked who took the keys.",
        )
        self.assertTrue(anchor.to_dict()["reference_text"])


class CorruptAudioTests(VoiceLockTestBase):
    def test_corrupt_file_does_not_raise(self) -> None:
        corrupt = Path(self._temp.name) / "corrupt.wav"
        corrupt.write_bytes(b"RIFFnot-actually-a-wav-file\x00\x01\x02")
        self.assertEqual(timbre_distance(corrupt, self.tone220), 1.0)
        report = measure_drift(corrupt, self.tone220)
        self.assertEqual(report.score, 0.0)
        self.assertIsInstance(report, DriftReport)

    def test_missing_file_does_not_raise(self) -> None:
        missing = Path(self._temp.name) / "missing.wav"
        self.assertEqual(timbre_distance(missing, self.tone220), 1.0)
        report = measure_segment_drift([missing, self.tone220])
        self.assertEqual(report.score, 0.0)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()

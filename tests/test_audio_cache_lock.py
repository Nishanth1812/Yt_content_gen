"""Concurrency and validation tests for the shared audio cache."""

from __future__ import annotations

import threading
import unittest
import wave
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from pipeline.audio.processor import (
    commit_audio_cache_entry,
    is_audio_cache_entry_valid,
)


def _write_wav(path: Path, seconds: float = 0.2, sample_rate: int = 48000) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    frames = int(max(0.05, seconds) * sample_rate)
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(sample_rate)
        handle.writeframes(b"\x00\x00" * frames)
    return path


class TestAudioCacheValidation(unittest.TestCase):
    def test_partial_wav_without_sidecar_is_invalid(self):
        with TemporaryDirectory() as directory:
            cache_wav = Path(directory) / "entry.wav"
            _write_wav(cache_wav)
            self.assertFalse(is_audio_cache_entry_valid(cache_wav))

    def test_poisoned_zero_byte_wav_is_invalid(self):
        with TemporaryDirectory() as directory:
            cache_wav = Path(directory) / "entry.wav"
            cache_wav.touch()
            self.assertFalse(is_audio_cache_entry_valid(cache_wav))


class TestAudioCacheConcurrency(unittest.TestCase):
    def test_two_threads_commit_same_key_once(self):
        with TemporaryDirectory() as directory:
            cache_root = Path(directory)
            cache_wav = cache_root / "shared_key.wav"
            source_a = _write_wav(cache_root / "source_a.wav", seconds=0.25)
            source_b = _write_wav(cache_root / "source_b.wav", seconds=0.35)

            barrier = threading.Barrier(2)
            results: list[bool] = []
            errors: list[BaseException] = []

            def worker(source: Path, duration: float) -> None:
                try:
                    barrier.wait(timeout=5)
                    results.append(
                        commit_audio_cache_entry(
                            cache_wav,
                            source,
                            duration,
                            meta={"worker": str(source.name)},
                        )
                    )
                except BaseException as error:  # pragma: no cover - surfaced below
                    errors.append(error)

            threads = (
                threading.Thread(target=worker, args=(source_a, 0.25)),
                threading.Thread(target=worker, args=(source_b, 0.35)),
            )
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=30)

            self.assertEqual(errors, [])
            self.assertEqual(len(results), 2)
            self.assertEqual(sum(1 for wrote in results if wrote), 1)
            self.assertTrue(is_audio_cache_entry_valid(cache_wav))
            self.assertTrue(cache_wav.with_suffix(".json").is_file())
            self.assertTrue(cache_wav.with_suffix(".meta.json").is_file())

    def test_failed_sidecar_write_does_not_leave_poisoned_wav(self):
        with TemporaryDirectory() as directory:
            cache_root = Path(directory)
            cache_wav = cache_root / "shared_key.wav"
            source = _write_wav(cache_root / "source.wav", seconds=0.2)

            with patch(
                "pipeline.audio.processor.atomic_write_json",
                side_effect=RuntimeError("disk full"),
            ):
                with self.assertRaises(RuntimeError):
                    commit_audio_cache_entry(cache_wav, source, 0.2)

            self.assertFalse(cache_wav.exists())
            self.assertFalse(is_audio_cache_entry_valid(cache_wav))
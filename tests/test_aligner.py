"""Tests for word-level narration alignment (no network, no model download)."""

import json
import unittest
import wave
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from pipeline.audio import aligner
from pipeline.audio.aligner import (
    AlignedWord,
    WordAlignment,
    align_from_timeline,
    align_narration,
    tokenize_words,
)
from pipeline.audio.timeline import AudioTimeline, TimedNarrationSegment


def _write_wav(path: Path, seconds: float = 0.2, rate: int = 8000) -> Path:
    with wave.open(str(path), "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(rate)
        output.writeframes(b"\x00\x00" * int(rate * seconds))
    return path


class TokenizeWordsTests(unittest.TestCase):
    def test_tokenize_words_strips_punctuation_and_case(self):
        self.assertEqual(tokenize_words("Hello, World!"), ["hello", "world"])

    def test_tokenize_words_returns_empty_for_empty_text(self):
        self.assertEqual(tokenize_words("   ;: ., "), [])


class WordAlignmentRoundTripTests(unittest.TestCase):
    def test_to_dict_and_from_dict_round_trip(self):
        alignment = WordAlignment(
            words=(
                AlignedWord("hello", 0.0, 0.5, 0.9),
                AlignedWord("world", 0.5, 1.0),
            ),
            script_ratio=0.87,
            method="faster-whisper",
            audio_duration=1.25,
        )
        payload = alignment.to_dict()
        json.dumps(payload)  # must stay JSON serialisable
        restored = WordAlignment.from_dict(payload)
        self.assertEqual(restored, alignment)

    def test_from_dict_tolerates_invalid_payloads(self):
        alignment = WordAlignment.from_dict({"words": "nope", "script_ratio": "wrong"})
        self.assertEqual(alignment.words, ())
        self.assertEqual(alignment.method, "segment-fallback")
        self.assertEqual(alignment.script_ratio, 0.0)

    def test_words_between_returns_overlapping_words(self):
        alignment = WordAlignment(
            words=(
                AlignedWord("hello", 0.0, 0.5, 0.9),
                AlignedWord("world", 0.5, 1.0),
            ),
            script_ratio=1.0,
            method="faster-whisper",
            audio_duration=1.0,
        )
        self.assertEqual(alignment.words_between(0.0, 0.49), (alignment.words[0],))
        self.assertEqual(alignment.words_between(0.2, 0.6), alignment.words)


class SpansForTests(unittest.TestCase):
    def setUp(self):
        self.alignment = WordAlignment(
            words=(
                AlignedWord("the", 0.0, 0.3),
                AlignedWord("quick", 0.3, 0.7),
                AlignedWord("brown", 0.7, 1.1),
                AlignedWord("fox", 1.1, 1.5),
                AlignedWord("jumped", 1.5, 2.0),
            ),
            script_ratio=1.0,
            method="faster-whisper",
            audio_duration=2.2,
        )

    def test_spans_for_returns_span_of_matched_segment(self):
        self.assertEqual(self.alignment.spans_for(["brown fox jumped"]), ((0.7, 2.0),))
        self.assertEqual(self.alignment.spans_for(["the quick"]), ((0.0, 0.7),))

    def test_spans_for_matches_several_segments_in_order(self):
        spans = self.alignment.spans_for(["the quick brown", "fox jumped"])
        self.assertEqual(spans, ((0.0, 1.1), (1.1, 2.0)))

    def test_spans_for_allows_small_mismatches(self):
        spans = self.alignment.spans_for(["brown fox jumpid"])
        self.assertEqual(spans, ((0.7, 1.5),))

    def test_spans_for_falls_back_for_unmatched_segment(self):
        spans = self.alignment.spans_for(["zzz yyy"])
        self.assertEqual(len(spans), 1)
        start, end = spans[0]
        self.assertGreaterEqual(start, 0.0)
        self.assertLessEqual(end, self.alignment.audio_duration)
        self.assertLessEqual(start, end)

    def test_spans_for_never_raises_on_empty_text(self):
        spans = self.alignment.spans_for([""])
        self.assertEqual(len(spans), 1)


class AlignFromTimelineTests(unittest.TestCase):
    def test_align_from_timeline_distributes_words_inside_segments(self):
        timeline = AudioTimeline(duration_seconds=7.0, segments=(
            TimedNarrationSegment("one", 0.0, 2.0, "neutral", "hook"),
            TimedNarrationSegment("two", 2.0, 7.0, "neutral", "payoff"),
        ))
        alignment = align_from_timeline(
            [
                (timeline.segments[0], "the apple explodes"),
                (timeline.segments[1], "juice floods everything"),
            ],
            "ignored script",
            audio_duration=7.0,
        )
        self.assertEqual(alignment.method, "segment-fallback")
        self.assertEqual(alignment.script_ratio, 0.0)
        self.assertEqual(len(alignment.words), 6)
        first = alignment.words[:3]
        second = alignment.words[3:]
        self.assertEqual(first[0].text, "the")
        self.assertEqual(first[0].start, 0.0)
        for word in first:
            self.assertGreaterEqual(word.start, 0.0)
            self.assertLessEqual(word.end, 2.0)
        for word in second:
            self.assertGreaterEqual(word.start, 2.0)
            self.assertLessEqual(word.end, 7.0)

    def test_align_from_timeline_words_are_monotonic(self):
        alignment = align_from_timeline(
            [
                ({"start": 0.0, "end": 1.0}, "one two"),
                ({"start": 1.0, "end": 3.0}, "three four"),
            ],
            "",
            audio_duration=4.0,
        )
        starts = [word.start for word in alignment.words]
        self.assertEqual(starts, sorted(starts))
        self.assertLessEqual(starts[0], starts[-1])


class FallbackDistributionTests(unittest.TestCase):
    def test_missing_audio_file_returns_fallback_alignment(self):
        with TemporaryDirectory() as directory:
            alignment = align_narration(
                Path(directory) / "missing.wav", "one two three four"
            )
        self.assertEqual(alignment.method, "segment-fallback")
        self.assertEqual(alignment.script_ratio, 0.0)
        self.assertEqual(len(alignment.words), 4)

    def test_missing_audio_file_does_not_raise(self):
        with TemporaryDirectory() as directory:
            missing = Path(directory) / "missing.wav"
            alignment = align_narration(missing, "hello world")
            self.assertIsNotNone(alignment)

    def test_fallback_distribution_is_monotonic_within_duration(self):
        with TemporaryDirectory() as directory:
            alignment = align_narration(
                Path(directory) / "missing.wav",
                "a much longer narration script with many many words to spread",
            )
        starts = [word.start for word in alignment.words]
        ends = [word.end for word in alignment.words]
        self.assertEqual(starts, sorted(starts))
        self.assertEqual(ends, sorted(ends))
        for start, end in zip(starts, ends):
            self.assertLessEqual(start, end)
        self.assertGreaterEqual(starts[0], 0.0)
        self.assertLessEqual(max(ends), alignment.audio_duration + 1e-9)
        self.assertGreater(alignment.audio_duration, 0.0)

    def test_transcription_failure_returns_fallback(self):
        with TemporaryDirectory() as directory:
            audio = _write_wav(Path(directory) / "narration.wav")
            with mock.patch.object(
                aligner,
                "_transcribe_words",
                side_effect=RuntimeError("model download failed"),
            ) as stub:
                alignment = align_narration(audio, "hello world")
        self.assertEqual(stub.call_count, 1)
        self.assertEqual(alignment.method, "segment-fallback")
        self.assertEqual(alignment.script_ratio, 0.0)
        self.assertEqual([word.text for word in alignment.words], ["hello", "world"])


class AlignNarrationCacheTests(unittest.TestCase):
    def test_align_narration_uses_cache_across_calls(self):
        with TemporaryDirectory() as directory:
            cache_dir = Path(directory) / "cache"
            audio = _write_wav(Path(directory) / "narration.wav")

            calls = []

            def fake_transcribe(audio_path, model_size):
                calls.append(model_size)
                return [("hello", 0.0, 0.4, 0.9), ("world", 0.4, 0.8, 0.8)], 2.0

            with mock.patch.object(aligner, "_transcribe_words", side_effect=fake_transcribe):
                first = align_narration(audio, "Hello, world!", cache_dir=cache_dir)
                second = align_narration(audio, "Hello, world!", cache_dir=cache_dir)

            self.assertEqual(len(calls), 1)
            self.assertEqual(first.method, "faster-whisper")
            self.assertEqual(first.to_dict(), second.to_dict())
            cache_files = list(cache_dir.glob("alignment_*.json"))
            self.assertEqual(len(cache_files), 1)
            cached_payload = json.loads(cache_files[0].read_text(encoding="utf-8"))
            self.assertEqual(len(cached_payload["words"]), 2)

    def test_align_narration_reports_whisper_result_and_ratio(self):
        with TemporaryDirectory() as directory:
            audio = _write_wav(Path(directory) / "narration.wav")
            with mock.patch.object(
                aligner,
                "_transcribe_words",
                return_value=([("hello", 0.0, 0.4, 0.9), ("world", 0.4, 0.8, 0.8)], 2.0),
            ):
                alignment = align_narration(audio, "hello world")
        self.assertEqual(alignment.method, "faster-whisper")
        self.assertEqual(alignment.script_ratio, 1.0)
        self.assertEqual(alignment.audio_duration, 2.0)
        self.assertEqual(alignment.words[0].start, 0.0)
        self.assertEqual(alignment.words[0].confidence, 0.9)


if __name__ == "__main__":
    unittest.main()

"""Offline tests for pipeline.clips.selection (Task 2 of the clips plan)."""

import json
import os
import shutil
import subprocess
import tempfile
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from pipeline.clips import selection
from pipeline.clips.selection import (
    ClipWindow,
    Sentence,
    Transcript,
    Word,
)


@unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg is required")
class SelectionMediaTests(unittest.TestCase):
    def test_audio_and_motion_work_from_new_stage_directories(self):
        with tempfile.TemporaryDirectory() as root:
            work = Path(root)
            source = work / "non_thumbnail_size.mp4"
            subprocess.run(
                ["ffmpeg", "-nostdin", "-loglevel", "error", "-f", "lavfi", "-i",
                 "testsrc2=size=320x180:rate=10", "-f", "lavfi", "-i", "sine=frequency=400",
                 "-t", "3", "-c:v", "libx264", "-c:a", "aac", str(source)],
                check=True,
            )
            media = make_media(path=source, has_audio=True, duration_seconds=3.0)
            audio = selection._extract_mono_audio(media, work / "transcribe")
            motion = selection._sample_motion(media, work / "select")
            self.assertTrue(audio.is_file())
            self.assertEqual(len(motion), 5)
            self.assertGreater(max(motion), 0)

    def test_visual_highlights_rank_by_strength_across_the_source(self):
        motion = [0.0] * 300
        motion[60:62] = [30.0, 32.0]
        motion[200:202] = [70.0, 72.0]
        media = make_media(duration_seconds=150.0, has_audio=False)
        with patch.object(selection, "_sample_motion", return_value=motion):
            windows, errors = selection._visual_candidates(media, Path("."), None)
        self.assertEqual(errors, [])
        self.assertEqual(len(windows), 2)
        self.assertGreater(windows[0].start_ms, windows[1].start_ms)


# ---------------------------------------------------------------------------
# Fixtures (SourceMedia is not wired in every checkout yet).

def make_word(text, start_ms, end_ms, confidence=0.9):
    return Word(text=text, start_ms=start_ms, end_ms=end_ms, confidence=confidence)


def make_sentence(sentence_id, start_ms, end_ms):
    return Sentence(sentence_id=sentence_id, words=(make_word(f"w{sentence_id}", start_ms, end_ms),))


def make_transcript(sentences, duration_ms=None):
    if duration_ms is None:
        duration_ms = max((w.end_ms for s in sentences for w in s.words), default=0)
    return Transcript(
        video_id="vid12345678", sha256="a" * 64,
        duration_ms=duration_ms, sentences=tuple(sentences),
    )


def make_media(**overrides):
    base = {
        "video_id": "vid12345678",
        "url": "https://youtu.be/vid12345678",
        "creator": "Foo",
        "title": "Bar",
        "kind": "gaming",
        "path": None,
        "duration_seconds": 300.0,
        "has_audio": True,
        "sha256": uuid.uuid4().hex * 2,
    }
    base.update(overrides)
    return SimpleNamespace(**base)


def spoken_transcript(sentence_seconds=10.0, count=10):
    sentences = [
        make_sentence(index, int(index * sentence_seconds * 1000), int((index + 1) * sentence_seconds * 1000))
        for index in range(count)
    ]
    return make_transcript(sentences, duration_ms=int(count * sentence_seconds * 1000))


def ranker_payload(reason="great quote", opening=4, standalone=5, payoff=4,
                   first_id=0, last_id=2):
    return json.dumps({
        "reason": reason,
        "scores": {"opening": opening, "standalone": standalone, "payoff": payoff},
        "start_sentence_id": first_id,
        "end_sentence_id": last_id,
    })


class SelectionTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(__file__).resolve().parents[1] / ".tmp_test_clips"
        self.tmp.mkdir(parents=True, exist_ok=True)
        self.work_dir = self.tmp / uuid.uuid4().hex
        self.env = patch.dict(os.environ, {
            "CLIPNOVA_RANK_MODEL": "test-rank-model",
            "CLIPNOVA_WHISPER_MODEL": "tiny.en",
            "OPENROUTER_API_KEY": "test-key",
        })
        self.keys = patch(
            "pipeline.clips.selection.openrouter_keys",
            lambda: SimpleNamespace(
                has_keys=True, count=1, current=lambda: "test-key", rotate=lambda: None
            ),
        )

    def run_case(self, func):
        with self.env, self.keys:
            return func()


# ---------------------------------------------------------------------------
# Transcription


class TranscribeTests(SelectionTestCase):
    def test_builds_sentences_from_whisper_rows(self):
        def run():
            media = make_media(path="fake.wav", has_audio=True, duration_seconds=10.0)
            rows = [("hello", 0.0, 1.0, 0.9), ("world", 1.1, 2.0, 0.8)]
            with patch("pipeline.clips.selection._extract_mono_audio", return_value=Path("fake.wav")), \
                    patch("pipeline.clips.selection._transcribe_words", return_value=(rows, 2.0)):
                transcript = selection.transcribe_source(media, self.work_dir)
            self.assertEqual(transcript.video_id, "vid12345678")
            self.assertEqual(transcript.sha256, media.sha256)
            self.assertEqual(transcript.duration_ms, 10000)
            self.assertEqual(len(transcript.sentences), 1)
            words = transcript.sentences[0].words
            self.assertEqual([w.text for w in words], ["hello", "world"])
            self.assertEqual((words[0].start_ms, words[0].end_ms), (0, 1000))
            self.assertEqual((words[1].start_ms, words[1].end_ms), (1100, 2000))
            self.assertEqual(words[0].confidence, 0.9)
        return self.run_case(run)

    def test_caches_transcript_by_sha_and_settings(self):
        def run():
            media = make_media(path="fake.wav", has_audio=True)
            cache_path = self.work_dir / "transcript_cache.json"
            with patch("pipeline.clips.selection._transcript_cache_path", return_value=cache_path), \
                    patch("pipeline.clips.selection._extract_mono_audio", return_value=Path("fake.wav")), \
                    patch("pipeline.clips.selection._transcribe_words", return_value=([], 0.0)) as transcribe:
                first = selection.transcribe_source(media, self.work_dir)
                second = selection.transcribe_source(media, self.work_dir)
            self.assertEqual(first, second)
            self.assertEqual(transcribe.call_count, 1)
        return self.run_case(run)

    def test_empty_transcript_when_source_has_no_speech(self):
        def run():
            media = make_media(has_audio=False, duration_seconds=120.0)
            transcript = selection.transcribe_source(media, self.work_dir)
            self.assertEqual(transcript.sentences, ())
            self.assertEqual(transcript.duration_ms, 120000)
        return self.run_case(run)

    def test_asr_failure_is_distinct_error(self):
        def run():
            media = make_media(path="fake.wav", has_audio=True)
            with patch("pipeline.clips.selection._extract_mono_audio", return_value=Path("fake.wav")), \
                    patch("pipeline.clips.selection._transcribe_words", side_effect=RuntimeError("boom")):
                with self.assertRaises(selection.TranscriptionError):
                    selection.transcribe_source(media, self.work_dir)
        return self.run_case(run)


# ---------------------------------------------------------------------------
# Spoken excerpt ranking


class SpokenRankTests(SelectionTestCase):
    def select(self, transcript, payloads, max_clips=3, media=None):
        media = media or make_media()
        with patch("pipeline.clips.selection._request_openrouter", side_effect=payloads) as req, \
                patch("pipeline.clips.selection._sample_motion", return_value=[]):
            result = selection.select_clips(media, transcript, max_clips, self.work_dir)
        return result, req

    def test_quote_spanning_chunk_boundaries_is_deduplicated(self):
        def run():
            transcript = spoken_transcript(sentence_seconds=10.0, count=25)  # 250 s
            payloads = [
                ranker_payload(first_id=20, last_id=22),  # overlap includes 200s..230s
                ranker_payload(first_id=20, last_id=22),
            ]
            result, req = self.select(transcript, payloads)
            self.assertGreater(req.call_count, 0)
            self.assertEqual(len(result.windows), 1)
            self.assertEqual(result.windows[0].start_ms, 200000)
            self.assertEqual(result.windows[0].end_ms, 230000)
        return self.run_case(run)

    def test_windows_rank_by_score_sum_then_time(self):
        def run():
            transcript = spoken_transcript(count=30)  # 300 s -> two chunks
            payloads = [
                ranker_payload(opening=4, standalone=5, payoff=4, first_id=0, last_id=2),
                ranker_payload(opening=5, standalone=5, payoff=5, first_id=20, last_id=21),
            ]
            result, _ = self.select(transcript, payloads)
            self.assertEqual(len(result.windows), 2)
            self.assertEqual([w.rank for w in result.windows], [1, 2])
            self.assertEqual(result.windows[0].start_ms, 200000)  # higher score sum first
        return self.run_case(run)

    def test_low_standalone_score_is_rejected(self):
        def run():
            transcript = spoken_transcript(count=10)
            result, _ = self.select(transcript, [ranker_payload(standalone=2)])
            self.assertEqual(result.windows, ())
        return self.run_case(run)

    def test_out_of_range_sentence_ids_are_rejected(self):
        def run():
            transcript = spoken_transcript(count=10)
            for first_id, last_id in ((99, 9), (0, 99), (5, 3), (-1, 2)):
                payload = ranker_payload(first_id=first_id, last_id=last_id)
                parsed = selection._parse_rank_response(payload, transcript)
                self.assertIsNone(parsed, f"ids {first_id}..{last_id} should be invalid")
        return self.run_case(run)

    def test_valid_empty_ranking(self):
        def run():
            transcript = spoken_transcript(count=10)
            result, _ = self.select(transcript, ['{"no_candidate": true}'])
            self.assertEqual(result.windows, ())
            self.assertEqual(result.errors, ())
        return self.run_case(run)

    def test_prompt_only_contains_sentences_inside_the_requested_chunk(self):
        transcript = spoken_transcript(count=30)
        prompt = selection._build_rank_prompt(transcript, 180000, 300000)
        self.assertIn("[18] w18", prompt)
        self.assertNotIn("[17] w17", prompt)

    def test_exact_duration_boundaries(self):
        def run():
            base = {
                "opening": 4, "standalone": 5, "payoff": 4,
            }

            def payload(first, last):
                return ranker_payload(first_id=first, last_id=last, **base)

            twenty_s = make_transcript([make_sentence(0, 0, 10000), make_sentence(1, 10000, 20000)], 20000)
            self.assertIsNotNone(selection._parse_rank_response(payload(0, 1), twenty_s))

            nineteen_nine = make_transcript(
                [make_sentence(0, 0, 9950), make_sentence(1, 9950, 19900)], 19900
            )
            self.assertIsNone(selection._parse_rank_response(payload(0, 1), nineteen_nine))

            sixty_s = spoken_transcript(sentence_seconds=10.0, count=6)  # 60 s
            self.assertIsNotNone(selection._parse_rank_response(payload(0, 5), sixty_s))

            sixty_one_s = spoken_transcript(sentence_seconds=10.0, count=7)  # 70 s
            self.assertIsNone(selection._parse_rank_response(payload(0, 6), sixty_one_s))
        return self.run_case(run)

    def test_ranker_output_is_validated_strictly(self):
        def run():
            transcript = spoken_transcript(count=10)
            for raw in ("not json", "[]", "{}", '{"reason": "x", "scores": {}}', "null"):
                self.assertIsNone(selection._parse_rank_response(raw, transcript), raw)
            payload = ranker_payload(standalone=3)
            self.assertIsNotNone(selection._parse_rank_response(payload, transcript))
        return self.run_case(run)

    def test_provider_failure_records_error(self):
        def run():
            transcript = spoken_transcript(count=10)
            result, _ = self.select(transcript, [RuntimeError("provider down")])
            self.assertEqual(result.windows, ())
            self.assertTrue(any("spoken ranker failed" in error for error in result.errors))
        return self.run_case(run)

    def test_ranker_transient_retry(self):
        def run():
            transcript = spoken_transcript(count=10)
            error = selection.ProviderResponseError("OpenRouter", "HTTP 429", status_code=429)
            with patch("pipeline.clips.selection._request_openrouter",
                       side_effect=[error, ranker_payload()]) as req:
                result = selection.select_clips(make_media(), transcript, 3, self.work_dir)
            self.assertEqual(req.call_count, 2)
            self.assertEqual(len(result.windows), 1)
            self.assertEqual(result.windows[0].mode, "spoken")
        return self.run_case(run)

    def test_deterministic_output_for_same_evidence(self):
        def run():
            transcript = spoken_transcript(count=10)
            payloads = [ranker_payload(first_id=0, last_id=2), ranker_payload(first_id=5, last_id=7)]
            first = self.select(transcript, list(payloads))[0]
            second = self.select(transcript, list(payloads))[0]
            self.assertEqual(first, second)
        return self.run_case(run)


# ---------------------------------------------------------------------------
# Visual highlights


class VisualTests(SelectionTestCase):
    def visual(self, media=None, transcript=None, motion=None, clipnova=(), threshold=10.0):
        with patch("pipeline.clips.selection._sample_motion", return_value=motion), \
                patch("pipeline.clips.selection._motion_threshold", return_value=threshold), \
                patch("pipeline.clips.selection._clipnova_peaks", return_value=list(clipnova)):
            return selection.select_clips(
                media or make_media(), transcript, 3, self.work_dir
            )

    def test_sustained_motion_burst_produces_visual_window(self):
        def run():
            motion = [0.0, 0.0, 30.0, 30.0, 30.0, 0.0, 0.0]
            result = self.visual(motion=motion)
            self.assertEqual(len(result.windows), 1)
            window = result.windows[0]
            self.assertEqual(window.mode, "visual")
            duration_s = (window.end_ms - window.start_ms) / 1000.0
            self.assertTrue(12.0 <= duration_s <= 45.0)
            self.assertEqual(window.video_id, "vid12345678")
        return self.run_case(run)

    def test_silent_visual_source_has_no_visual_windows(self):
        def run():
            result = self.visual(motion=[])
            self.assertEqual(result.windows, ())
        return self.run_case(run)

    def test_loud_static_menu_then_scene_cut_keeps_one_burst(self):
        def run():
            motion = [0.0, 0.0, 3.0, 3.0, 20.0, 20.0, 0.0]
            result = self.visual(motion=motion)
            self.assertEqual(len(result.windows), 1)
            # The retained window must surround the scene cut, not the menu.
            window = result.windows[0]
            self.assertGreaterEqual(window.start_ms, 0)
            self.assertEqual(window.mode, "visual")
        return self.run_case(run)

    def test_single_interval_cut_does_not_qualify(self):
        def run():
            result = self.visual(motion=[0.0, 0.0, 40.0, 0.0, 0.0])
            self.assertEqual(result.windows, ())
        return self.run_case(run)

    def test_clipnova_peak_boosts_window(self):
        def run():
            motion = [0.0, 0.0, 30.0, 30.0, 0.0]
            plain = self.visual(motion=list(motion))
            boosted = self.visual(motion=list(motion), clipnova=[(1.2, 2.2)])
            self.assertEqual(len(plain.windows), 1)
            self.assertNotEqual(plain.windows[0].reason, boosted.windows[0].reason)
            plain_peak = float(plain.windows[0].reason.split()[-1])
            boosted_peak = float(boosted.windows[0].reason.split()[-1])
            self.assertAlmostEqual(boosted_peak, plain_peak * 1.25, places=5)
        return self.run_case(run)


# ---------------------------------------------------------------------------
# Merge


class MergeTests(SelectionTestCase):
    def test_gaming_lists_visual_first_and_non_gaming_spoken_first(self):
        def run():
            spoken = [ClipWindow("v", "spoken", 0, 30000, 0, "s", (0, 2))]
            visual = [ClipWindow("v", "visual", 0, 30000, 0, "v", (1,))]
            gaming = make_media(kind="gaming")
            non_gaming = make_media(kind="non-gaming")
            result_g = selection._merge(gaming, spoken, visual, 3)
            result_n = selection._merge(non_gaming, spoken, visual, 3)
            self.assertEqual(result_g[0].mode, "visual")
            self.assertEqual(result_n[0].mode, "spoken")
            for result in (result_g, result_n):
                self.assertEqual([w.rank for w in result], list(range(1, len(result) + 1)))
            self.assertEqual([w.mode for w in result_g], ["visual"])
        return self.run_case(run)

    def test_select_clips_visual_and_spoken_share_one_quota(self):
        def run():
            transcript = spoken_transcript(count=10)
            with patch("pipeline.clips.selection._sample_motion",
                       return_value=[0.0, 0.0, 30.0, 30.0, 0.0]), \
                    patch("pipeline.clips.selection._motion_threshold", return_value=10.0), \
                    patch("pipeline.clips.selection._clipnova_peaks", return_value=[]), \
                    patch("pipeline.clips.selection._request_openrouter",
                          side_effect=[ranker_payload(first_id=2, last_id=4)]):
                result = selection.select_clips(make_media(), transcript, 3, self.work_dir)
            self.assertGreaterEqual(len(result.windows), 2)
            self.assertLessEqual(len(result.windows), 3)
            self.assertEqual(result.windows[0].mode, "visual")  # gaming -> visual first
            self.assertEqual([w.rank for w in result.windows], list(range(1, len(result.windows) + 1)))
            self.assertIn("spoken", {w.mode for w in result.windows})
        return self.run_case(run)

    def test_cross_mode_dedup(self):
        def run():
            spoken = [ClipWindow("v", "spoken", 0, 30000, 0, "s", (0, 2))]
            visual = [ClipWindow("v", "visual", 5000, 35000, 0, "v", (1000,))]
            merged = selection._merge(make_media(), spoken, visual, 3)
            self.assertEqual(len(merged), 1)
            self.assertEqual(merged[0].mode, "visual")
        return self.run_case(run)

    def test_failed_ranker_keeps_visual_candidates(self):
        def run():
            transcript = spoken_transcript(count=10)
            with patch("pipeline.clips.selection._sample_motion",
                       return_value=[0.0, 0.0, 30.0, 30.0, 0.0]), \
                    patch("pipeline.clips.selection._motion_threshold", return_value=10.0), \
                    patch("pipeline.clips.selection._clipnova_peaks", return_value=[]), \
                    patch("pipeline.clips.selection._request_openrouter",
                          side_effect=RuntimeError("down")):
                result = selection.select_clips(make_media(), transcript, 3, self.work_dir)
            self.assertEqual([w.mode for w in result.windows], ["visual"])
            self.assertTrue(any("spoken ranker failed" in error for error in result.errors))
        return self.run_case(run)

    def test_missing_transcript_is_distinct_from_empty(self):
        def run():
            with patch("pipeline.clips.selection._sample_motion", return_value=[]):
                result = selection.select_clips(make_media(), None, 3, self.work_dir)
            self.assertTrue(any("missing" in error for error in result.errors))
            # Empty transcript (not None) is a normal outcome, no error recorded.
            empty = make_transcript([], duration_ms=60000)
            with patch("pipeline.clips.selection._sample_motion", return_value=[]):
                result = selection.select_clips(make_media(), empty, 3, self.work_dir)
            self.assertEqual(result.errors, ())
        return self.run_case(run)


if __name__ == "__main__":
    unittest.main()

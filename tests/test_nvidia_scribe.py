import pytest
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from pydub import generators

from pipeline.audio import scribe
from pipeline.sideplot_runner import _caption_events


class _Response:
    def __init__(self, payload, status_code=200):
        self._payload = payload
        self.status_code = status_code
        self.text = json.dumps(payload)

    def json(self):
        return self._payload


PARAKEET_PAYLOAD = {
    "text": "The strangest part was never the toy.",
    "usage": {"type": "duration", "seconds": 2.37},
    "words": [
        {"word": "The", "start": 80, "end": 160},
        {"word": "strangest", "start": 320, "end": 800},
        {"word": "part", "start": 960, "end": 1040},
    ],
}


class NvidiaParakeetScribeTests(unittest.TestCase):
    def _audio(self, root: Path) -> Path:
        """A real WAV: preparation decodes the narration before the request."""
        audio = root / "narration.wav"
        tone = generators.Sine(220).to_audio_segment(duration=500).apply_gain(-20)
        with tone.export(audio, format="wav"):
            pass
        return audio

    @pytest.mark.ffmpeg
    def test_posts_multipart_offsets_and_normalizes_words(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            audio = self._audio(root)
            with patch.dict(os.environ, {"NVIDIA_API_KEY": "test-key"}), patch.object(
                scribe.requests, "post", return_value=_Response(PARAKEET_PAYLOAD)
            ) as post:
                transcript = scribe.transcribe_audio(audio, root / "transcripts")

            self.assertEqual(
                transcript["words"],
                [
                    {"type": "word", "text": "The", "start": 0.08, "end": 0.16},
                    {"type": "word", "text": "strangest", "start": 0.32, "end": 0.8},
                    {"type": "word", "text": "part", "start": 0.96, "end": 1.04},
                ],
            )
            self.assertEqual(transcript["text"], PARAKEET_PAYLOAD["text"])

            kwargs = post.call_args.kwargs
            self.assertTrue(post.call_args.args[0].endswith("/v1/audio/transcriptions"))
            self.assertEqual(kwargs["headers"]["Authorization"], "Bearer test-key")
            self.assertEqual(
                kwargs["data"], {"language": "en-US", "word_time_offsets": "true"}
            )
            self.assertIn("file", kwargs["files"])

            captions, similarity = scribe.captions_from_transcript(
                transcript, "The strangest part"
            )
            self.assertEqual(captions, [("The strangest part", 0.08, 1.04)])
            self.assertEqual(similarity, 1.0)

    @pytest.mark.ffmpeg
    def test_reuses_cache_for_identical_audio(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            audio = self._audio(root)
            with patch.dict(os.environ, {"NVIDIA_API_KEY": "test-key"}), patch.object(
                scribe.requests, "post", return_value=_Response(PARAKEET_PAYLOAD)
            ) as post:
                first = scribe.transcribe_audio(audio, root / "transcripts")
                second = scribe.transcribe_audio(audio, root / "transcripts")

            self.assertEqual(post.call_count, 1)
            self.assertEqual(first, second)
            self.assertEqual(len(list((root / "transcripts").glob("*.json"))), 1)

    def test_requires_nvidia_key(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            audio = self._audio(root)
            with patch.dict(os.environ, {"NVIDIA_API_KEY": ""}):
                with self.assertRaisesRegex(RuntimeError, "NVIDIA_API_KEY"):
                    scribe.transcribe_audio(audio, root / "transcripts")


class DefaultScribePathTests(unittest.TestCase):
    def test_default_timing_transcribes_the_mixed_narration_not_an_estimate(self):
        # _mix_audio writes narration.wav into the scratch directory that is
        # later passed to _caption_events. The default scribe path must read
        # that exact file and report "scribe": no estimated "narration" source
        # may be silently substituted for measured word timing.
        transcript = {
            "text": "A strange signal continues.",
            "words": [
                {"type": "word", "text": "A", "start": 0.0, "end": 0.2},
                {"type": "word", "text": "strange", "start": 0.25, "end": 0.6},
                {"type": "word", "text": "signal", "start": 0.65, "end": 1.0},
                {"type": "word", "text": "continues.", "start": 1.05, "end": 1.8},
            ],
        }
        narration = "A strange signal continues."
        package = {"captions": {"enabled": True, "max_words": 5}, "scenes": [{"narration": narration}]}
        scenes = [{"id": "s1", "start": 0.0, "end": 1.8, "narration": narration}]
        with tempfile.TemporaryDirectory() as raw:
            work = Path(raw)
            with patch.object(scribe, "transcribe_audio", return_value=transcript) as transcribe:
                captions, source = _caption_events(package, scenes, 1.8, work)
            self.assertEqual(source, "scribe")
            self.assertEqual(transcribe.call_args.args[0], work / "narration.wav")
            self.assertEqual(captions, [(narration, 0.0, 1.8)])


if __name__ == "__main__":
    unittest.main()

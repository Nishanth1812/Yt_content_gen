"""Offline tests for ClipNova voiceover synthesis and mixing."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from pipeline.clipnova.voiceover import (
    build_mixed_audio,
    mix_audio_files,
    synthesize_voiceover,
)


def _scratch(testcase: unittest.TestCase, name: str) -> Path:
    """A path inside a per-test temp folder, so no test writes into the working directory."""
    temp = tempfile.TemporaryDirectory()
    testcase.addCleanup(temp.cleanup)
    return Path(temp.name) / name


class TestSynthesizeVoiceover(unittest.TestCase):
    def test_synthesizes_with_edge_tts(self):
        class FakeCommunicate:
            def __init__(self, text, voice, rate=None):
                self.text = text
                self.voice = voice

            async def save(self, path):
                Path(path).write_bytes(b"audio")

        with (
            patch("edge_tts.Communicate", FakeCommunicate),
            patch(
                "moviepy.audio.io.AudioFileClip.AudioFileClip",
                side_effect=ImportError("no moviepy in test"),
            ),
        ):
            duration = synthesize_voiceover(
                "Nice play!",
                _scratch(self, "out.mp3"),
                voice="en-US-ChristopherNeural",
            )

        self.assertGreater(duration, 0.0)

    def test_times_out_and_returns_zero(self):
        import asyncio

        class StallingCommunicate:
            async def save(self, path):
                await asyncio.sleep(60)

        with (
            patch("edge_tts.Communicate", lambda text, voice, rate=None: StallingCommunicate()),
            patch(
                "moviepy.audio.io.AudioFileClip.AudioFileClip",
                side_effect=ImportError("no moviepy in test"),
            ),
        ):
            duration = synthesize_voiceover(
                "Nice play!",
                _scratch(self, "out.mp3"),
                timeout_seconds=0.1,
            )

        self.assertEqual(duration, 0.0)


class TestMixAudioFiles(unittest.TestCase):
    def test_returns_false_without_voiceover(self):
        self.assertFalse(
            mix_audio_files(_scratch(self, "game.mp4"), None, _scratch(self, "out.mp3"))
        )

    def test_returns_false_when_voiceover_missing(self):
        self.assertFalse(
            mix_audio_files(_scratch(self, "game.mp4"), Path("/missing.mp3"), _scratch(self, "out.mp3"))
        )

    def test_mixes_and_writes_output(self):
        import tempfile

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            game = root / "game.mp4"
            game.write_bytes(b"game")
            voice = root / "voice.mp3"
            voice.write_bytes(b"voice")
            out = root / "mixed.mp3"

            def fake_run(cmd, **kwargs):
                if kwargs["label"] == "audio mix":
                    out.write_bytes(b"mix")
                return type("R", (), {"returncode": 0, "stderr": b"", "stdout": "0\n"})()

            with (
                patch("shutil.which", return_value="ffmpeg"),
                patch("pipeline.clipnova.voiceover.run_checked", side_effect=fake_run),
            ):
                ok = mix_audio_files(game, voice, out, game_volume=0.25, voice_volume=1.0)
                exists = out.exists()

            self.assertTrue(ok)
            self.assertTrue(exists)


class TestBuildMixedAudio(unittest.TestCase):
    def test_returns_none_when_voiceover_missing(self):
        self.assertIsNone(build_mixed_audio(Path("/missing/voice.mp3"), None))

    def test_mixes_voiceover_over_game_audio(self):
        import tempfile

        class FakeGameAudio:
            duration = 10.0

            def volumex(self, factor):
                return self

        class FakeVoiceoverAudio:
            duration = 5.0

            def volumex(self, factor):
                return self

            def set_duration(self, duration):
                return self

        with tempfile.TemporaryDirectory() as temp_dir:
            voice = Path(temp_dir) / "voice.mp3"
            voice.write_bytes(b"audio")

            with (
                patch(
                    "moviepy.audio.io.AudioFileClip.AudioFileClip",
                    lambda path: FakeVoiceoverAudio(),
                ),
                patch(
                    "moviepy.audio.AudioClip.CompositeAudioClip",
                    lambda clips: "mixed",
                ),
            ):
                result = build_mixed_audio(
                    voice,
                    FakeGameAudio(),
                    game_volume=0.25,
                    voice_volume=1.0,
                )

            self.assertEqual(result, "mixed")


if __name__ == "__main__":
    unittest.main()

import json
import os
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image, ImageDraw
from pydub import AudioSegment, generators

from pipeline.audio.openrouter_tts import TTSResult
from pipeline.sideplot_runner import probe_media, run_sideplot


class SideplotIntegrationTests(unittest.TestCase):
    def test_eight_scene_local_render_reaches_review_package(self):
        lines = [
            "This sound has been broadcasting from Russia for decades.",
            "Radio listeners call it The Buzzer.",
            "Twenty four hours a day, four six two five kilohertz carries this strange signal.",
            "But sometimes it stops.",
            "A voice suddenly reads letters, numbers and strange code words.",
            "The station is connected to Russia's military communications network, but the message meanings are not public.",
            "The name UVB seventy six was probably a mistranscription.",
            "The signal is still active today. You can tune in and hear it.",
        ]
        scene_lengths = [3, 3, 4, 2, 5, 6, 4, 6]
        voice_durations = dict(zip(lines, scene_lengths))
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            media = root / "media"
            media.mkdir()
            for index in range(8):
                image = Image.new("RGB", (360, 640), (20 + index * 20, 35, 55 + index * 15))
                ImageDraw.Draw(image).text((30, 300), f"RADIO {index + 1}", fill="white")
                image.save(media / f"scene_{index + 1}.jpg")
            logo = Image.new("RGBA", (360, 100), (0, 0, 0, 0))
            ImageDraw.Draw(logo).text((12, 24), "SIDEPLOT", fill="white")
            logo.save(media / "logo.png")
            buzz = generators.Sine(462).to_audio_segment(duration=3500).apply_gain(-18)
            with buzz.export(media / "simulated_signal.wav", format="wav"):
                pass

            words = []
            cursor = 0.0
            for line in lines:
                line_words = re.findall(r"\S+", line)
                per_word = voice_durations[line] / len(line_words)
                for i, word in enumerate(line_words):
                    start = cursor + per_word * i
                    words.append({"type": "word", "text": word, "start": start, "end": start + min(.22, per_word)})
                cursor += voice_durations[line]
            (root / "word_timing.json").write_text(json.dumps({"words": words}), encoding="utf-8")

            assets = [{"id": f"visual_{i+1}", "type": "image", "acquisition": "supplied", "role": "illustrative", "path": f"media/scene_{i+1}.jpg", "license": "test_generated", "author": "Sideplot test"} for i in range(8)]
            assets.append({"id": "simulated_buzz", "type": "audio", "acquisition": "supplied", "role": "illustrative", "path": "media/simulated_signal.wav", "license": "test_generated", "author": "Sideplot test"})
            package = {
                "schema_version": 1, "content_id": "uvb76_fixture", "series": "internet_sideplot", "topic": "UVB-76 / The Buzzer", "test_only": True,
                "platforms": ["instagram_reels", "youtube_shorts"], "target_duration": 33,
                "format": {"resolution": "1080x1920", "fps": 30},
                "hook": {"narration": lines[0], "overlay_text": "THE SIGNAL THAT NEVER STOPS"},
                "scenes": [{"id": f"scene_{i+1:02}", "narration": line, "duration_hint": [3, 3, 4, 2, 5, 6, 4, 6][i], "visual_asset_id": f"visual_{i+1}", "transition": "cut"} for i, line in enumerate(lines)],
                "assets": assets,
                "captions": {"enabled": True, "style": "sideplot_default", "max_words": 5, "word_timing_file": "word_timing.json"},
                "sound_design": {"source_events": [{"asset_id": "simulated_buzz", "start": 0, "end": 3, "gain_db": -8}], "silence_events": [{"start": 10, "end": 12}]},
                "branding": {"name": "Sideplot", "logo": "media/logo.png", "logo_position": "top_left"},
                "cover": {"frame_time": 1.0, "text": "THE SIGNAL THAT NEVER STOPS"},
                "sources": [{"title": "Test reference", "url": "https://example.com/reference"}],
                "metadata": {"youtube_title": "The Buzzer", "youtube_description": "A test package about a signal.", "instagram_caption": "4625 kHz. Still broadcasting.", "instagram_alt_text": "A radio signal test image."},
            }
            package_path = root / "sideplot.json"
            package_path.write_text(json.dumps(package), encoding="utf-8")

            calls = []

            def local_voice(provider, text, out):
                narration_text = text.split("] ", 1)[-1]
                calls.append(narration_text)
                out.parent.mkdir(parents=True, exist_ok=True)
                duration = voice_durations[narration_text]
                with generators.Sine(220).to_audio_segment(duration=duration * 1000).apply_gain(-24).export(out, format="wav"):
                    pass
                return TTSResult(out, float(duration), "fixture", "fixture")

            output_root = root / "rendered"
            with patch.dict(os.environ, {"OPENROUTER_API_KEY": "fixture"}):
                with patch("pipeline.audio.openrouter_tts.OpenRouterTTSProvider.synthesize", autospec=True, side_effect=local_voice), patch("pipeline.sideplot_runner._render_visuals", side_effect=RuntimeError("fixture interrupted before render")):
                    with self.assertRaisesRegex(RuntimeError, "fixture interrupted"):
                        run_sideplot(package_path, output_root=output_root)
                run_dir = next((output_root / "uvb76-fixture").iterdir())
                run_id = run_dir.name
                output = run_sideplot(package_path, output_root=output_root, resume_run_id=run_id)
            self.assertEqual(len(calls), 8, "resuming should reuse completed narration cache entries")

            self.assertEqual(sorted(path.name for path in output.glob("*.mp4")), ["instagram_reel.mp4", "master.mp4", "youtube_short.mp4"])
            self.assertTrue(all((output / name).is_file() for name in ("cover.jpg", "metadata.json", "asset_manifest.json", "build_report.json", "qa_report.json", "edl.json", "captions.srt")))
            metadata = json.loads((output / "metadata.json").read_text(encoding="utf-8"))
            self.assertEqual(metadata["research_sources"][0]["url"], "https://example.com/reference")
            subtitles = (output / "captions.srt").read_text(encoding="utf-8")
            phrase_at = subtitles.index("But sometimes")
            timecode = subtitles.rfind(" --> ", 0, phrase_at)
            self.assertGreaterEqual(subtitles.rfind("00:00:10,", 0, timecode), 0)
            self.assertNotIn("THE SIGNAL THAT NEVER STOPS", subtitles)
            probe = probe_media(output / "master.mp4")
            self.assertEqual((probe["width"], probe["height"]), (1080, 1920))
            self.assertAlmostEqual(probe["fps"], 30, places=2)
            self.assertGreaterEqual(probe["duration_seconds"], 30)
            self.assertLessEqual(probe["duration_seconds"], 35)
            self.assertEqual(probe["video_codec"], "h264")
            self.assertTrue(probe["audio_present"])
            report = json.loads((output / "build_report.json").read_text(encoding="utf-8"))
            self.assertEqual(report["status"], "TEST_ONLY_RENDER")


if __name__ == "__main__":
    unittest.main()

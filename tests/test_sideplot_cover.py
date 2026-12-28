import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image, ImageDraw, ImageStat

from pipeline.sideplot_runner import _cover_frame, _cover_text


def _plate(path: Path, *, caption: bool) -> None:
    """A stand-in for one decoded video frame."""
    image = Image.new("RGB", (1080, 1920), (18, 22, 28))
    if caption:
        ImageDraw.Draw(image).text((60, 1600), "A BURNED IN CAPTION", fill=(255, 255, 255))
    image.save(path, "JPEG")


class CoverTextTests(unittest.TestCase):
    def test_the_storys_own_hook_line_wins(self):
        package = {
            "cover": {},
            "hook": {"overlay_text": "THE SIGNAL THAT NEVER STOPS"},
            "metadata": {"youtube_title": "The Buzzer"},
            "topic": "UVB-76 / The Buzzer",
        }
        self.assertEqual(_cover_text(package), "THE SIGNAL THAT NEVER STOPS")

    def test_an_explicit_cover_line_wins_over_the_hook(self):
        package = {"cover": {"text": "THE BUZZER"}, "hook": {"overlay_text": "THE SIGNAL"}, "topic": "UVB-76"}
        self.assertEqual(_cover_text(package), "THE BUZZER")

    def test_a_plain_package_falls_back_to_its_title_then_topic(self):
        self.assertEqual(_cover_text({"metadata": {"youtube_title": "The Buzzer"}, "topic": "UVB-76"}), "The Buzzer")
        self.assertEqual(_cover_text({"topic": "UVB-76"}), "UVB-76")


class CoverFrameTests(unittest.TestCase):
    def _extract(self, package: dict, duration: float, *, caption: bool):
        work = Path(tempfile.mkdtemp(prefix="sideplot_cover_"))
        self.addCleanup(shutil.rmtree, work, ignore_errors=True)
        commands: list[list[str]] = []

        def fake_run(command, **kwargs):
            commands.append(list(command))
            _plate(Path(command[-1]), caption=caption)
            return SimpleNamespace(returncode=0, stdout="", stderr="")

        with patch("pipeline.sideplot_runner._run", side_effect=fake_run):
            record = _cover_frame(package, work / "visual.mp4", duration, work)
        return record, commands, work

    def test_the_default_cover_comes_from_the_pre_caption_picture(self):
        package = {
            "cover": {"frame_time": 4.0},
            "hook": {"overlay_text": "THE SIGNAL THAT NEVER STOPS"},
            "metadata": {"youtube_title": "The Buzzer"},
            "topic": "UVB-76",
        }
        # The pre-caption picture carries no burned-in caption: the cover must
        # not gain one, and the frame must be lifted from it at the timeline
        # timestamp the master was cut to.
        record, commands, work = self._extract(package, 12.0, caption=False)

        command = commands[0]
        self.assertEqual(command[command.index("-ss") + 1], "4.000")
        self.assertEqual(Path(command[command.index("-i") + 1]), work / "visual.mp4")
        self.assertEqual({k: record[k] for k in ("source", "frame_time", "text")},
                         {"source": "visual.mp4", "frame_time": 4.0, "text": "THE SIGNAL THAT NEVER STOPS"})
        self.assertEqual(Path(record["path"]), work / "cover.jpg")  # publish code finds the cover here
        self.assertGreaterEqual(len(record["candidates"]), 2)
        self.assertTrue(all(c["y"] + 100 <= 1250 for c in record["candidates"]), "text stays above the Shorts UI line")
        self.assertTrue((work / "cover.jpg").is_file())
        self.assertFalse((work / ".cover_frame.jpg").exists(), "the extracted frame is an intermediate")

        with Image.open(work / "cover.jpg") as cover:
            caption_band = cover.convert("L").crop((0, 1560, 1080, 1700))
        self.assertLess(ImageStat.Stat(caption_band).extrema[0][1], 100, "the cover must not carry caption text")

    def test_a_frame_time_past_the_timeline_is_clamped_to_the_last_frame(self):
        package = {"cover": {"frame_time": 99.0, "text": "THE BUZZER"}, "topic": "UVB-76"}
        record, commands, _ = self._extract(package, 12.0, caption=False)

        self.assertEqual(record["frame_time"], 11.9)
        self.assertEqual(commands[0][commands[0].index("-ss") + 1], "11.900")
        self.assertEqual(record["text"], "THE BUZZER")

    def test_a_negative_frame_time_is_clamped_to_the_first_frame(self):
        record, commands, _ = self._extract({"cover": {"frame_time": -3.0}, "topic": "UVB-76"}, 12.0, caption=False)

        self.assertEqual(record["frame_time"], 0.0)
        self.assertEqual(commands[0][commands[0].index("-ss") + 1], "0.000")

    def test_a_package_without_any_cover_line_still_gets_a_cover(self):
        record, _, work = self._extract({"topic": ""}, 12.0, caption=False)

        self.assertEqual(record["text"], "")
        with Image.open(work / "cover.jpg") as cover:
            self.assertEqual(cover.size, (1080, 1920))
        # The plain frame is delivered untouched, so it stays the plate's own value.
        self.assertTrue(18.0 < ImageStat.Stat(Image.open(work / "cover.jpg").convert("L")).mean[0] < 26.0)


if __name__ == "__main__":
    unittest.main()
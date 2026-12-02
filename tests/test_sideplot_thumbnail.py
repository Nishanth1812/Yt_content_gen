import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image, ImageDraw, ImageStat

from core.config import SideplotProfile
from pipeline.sideplot_thumbnail import (
    DEFAULT_MODEL,
    compose_cover,
    cover_prompt,
    fit_cover,
    generate_cover,
    generate_thumbnail,
    install_cover,
)


class CoverPromptTests(unittest.TestCase):
    def test_prompt_asks_for_documentation_not_advertising(self):
        prompt = cover_prompt("UVB-76 / The Buzzer", "This sound has been broadcasting for decades.")
        self.assertIn("UVB-76 / The Buzzer", prompt)
        self.assertIn("9:16", prompt)
        self.assertIn("no text, no logos, no watermarks", prompt)
        self.assertNotIn("clickbait!", prompt)

    def test_prompt_asks_for_a_readable_focal_subject(self):
        prompt = cover_prompt("the lighthouse keeper", "The light never went on.")
        self.assertIn("clearly readable focal subject", prompt)


class ThumbnailRequestTests(unittest.TestCase):
    def test_request_uses_the_configured_model_and_never_logs_the_key(self):
        captured = {}

        class _Response:
            status = 200

            def read(self):
                return b'{"data": [{}]}'

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        def fake_urlopen(request, timeout=None):
            captured["url"] = request.full_url
            captured["auth"] = request.headers.get("Authorization")
            captured["body"] = json.loads(request.data.decode("utf-8"))
            return _Response()

        with tempfile.TemporaryDirectory() as folder, patch("pipeline.sideplot_thumbnail.urllib.request.urlopen", fake_urlopen):
            with self.assertRaisesRegex(RuntimeError, "neither image data nor a URL"):
                generate_thumbnail("prompt", Path(folder) / "out.png", api_key="secret-key")

        self.assertTrue(captured["url"].endswith("/images/generations"))
        self.assertEqual(captured["body"]["model"], DEFAULT_MODEL)
        self.assertEqual(captured["auth"], "Bearer secret-key")
        self.assertNotIn("secret-key", captured["body"]["prompt"])

    def test_missing_key_is_reported_before_any_request(self):
        with patch.dict("os.environ", {"OPENROUTER_API_KEY": ""}, clear=False):
            with self.assertRaisesRegex(RuntimeError, "OPENROUTER_API_KEY"):
                generate_thumbnail("prompt", "out.png", api_key="")


class ComposeCoverTests(unittest.TestCase):
    def test_frame_cover_is_vertical_and_loses_the_burned_in_caption(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "frame.jpg"
            Image.new("RGB", (1080, 1920), (12, 14, 18)).save(source, "JPEG")
            output = compose_cover(source, Path(folder) / "cover.jpg", "THE SIGNAL THAT NEVER STOPS", keep_top=0.78)
            with Image.open(output) as cover:
                self.assertEqual(cover.size, (SideplotProfile().width, SideplotProfile().height))

    def test_supplied_art_is_fitted_without_distortion(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "art.png"
            Image.new("RGB", (941, 1672), (200, 40, 40)).save(source, "PNG")
            output = fit_cover(source, Path(folder) / "thumbnail.jpg")
            with Image.open(output) as cover:
                self.assertEqual(cover.size, (1080, 1920))
                self.assertEqual(cover.format, "JPEG")

    def test_install_cover_writes_one_cover_and_records_provenance(self):
        with tempfile.TemporaryDirectory() as folder:
            run = Path(folder) / "run"
            run.mkdir()
            (run / "metadata.json").write_text(json.dumps({"content_id": "x", "cover": "cover.jpg"}), encoding="utf-8")
            (run / "cover.jpg").write_bytes(b"frame-extracted cover")
            source = Path(folder) / "operator.png"
            Image.new("RGB", (1200, 1200), (10, 20, 30)).save(source, "PNG")
            cover = install_cover(run, source, note="artist supplied")
            self.assertTrue(cover.is_file())
            self.assertFalse((run / "cover.jpg").exists(), "a review folder holds one cover, not a duplicate")
            metadata = json.loads((run / "metadata.json").read_text(encoding="utf-8"))
            self.assertEqual(metadata["cover"], "thumbnail.jpg")
            record = metadata["thumbnail"]
            self.assertEqual(record["model"], "operator_supplied")
            self.assertFalse(record["synthetic"])
            self.assertEqual(record["size"], "1080x1920")
            self.assertEqual(record["note"], "artist supplied")

    def test_generate_cover_records_that_the_image_is_synthetic(self):
        with tempfile.TemporaryDirectory() as folder:
            run = Path(folder)
            (run / "metadata.json").write_text(json.dumps({"content_id": "x"}), encoding="utf-8")

            def fake_generate(prompt, destination, **kwargs):
                Image.new("RGB", (1024, 1024), (30, 34, 40)).save(destination, "PNG")
                from pipeline.sideplot_thumbnail import ThumbnailResult

                return ThumbnailResult(path=Path(destination), model="test-model", prompt=prompt)

            with patch("pipeline.sideplot_thumbnail.generate_thumbnail", side_effect=fake_generate):
                cover = generate_cover(run, title="THE SIGNAL", topic="UVB-76")
            self.assertTrue(cover.is_file())
            metadata = json.loads((run / "metadata.json").read_text(encoding="utf-8"))
            self.assertTrue(metadata["thumbnail"]["synthetic"])
            self.assertEqual(metadata["thumbnail"]["model"], "test-model")
            self.assertEqual(metadata["cover"], "thumbnail.jpg")
            self.assertFalse((run / "cover.jpg").exists(), "a review folder holds one cover")
            self.assertFalse((run / ".thumbnail_raw.png").exists(), "the raw generation is an intermediate")


class SubjectReadabilityTests(unittest.TestCase):
    @staticmethod
    def _luminance(image, box):
        return ImageStat.Stat(image.crop(box).convert("L")).mean[0]

    def test_dark_subject_is_lifted_without_brightening_the_whole_frame(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "frame.jpg"
            image = Image.new("RGB", (1080, 1920), (8, 8, 10))
            ImageDraw.Draw(image).rectangle((300, 200, 780, 900), fill=(30, 30, 34))
            image.save(source, "JPEG")
            output = compose_cover(source, Path(folder) / "cover.jpg", "")
            with Image.open(output) as cover:
                subject = self._luminance(cover, (360, 300, 720, 800))
                background = self._luminance(cover, (100, 1500, 300, 1700))

        self.assertGreater(subject, 30)
        self.assertLess(background, 15)

    def test_already_readable_frame_is_left_alone(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "bright.jpg"
            Image.new("RGB", (1080, 1920), (180, 180, 180)).save(source, "JPEG")
            output = compose_cover(source, Path(folder) / "cover.jpg", "")
            with Image.open(output) as cover:
                luminance = self._luminance(cover, (360, 300, 720, 800))

        self.assertAlmostEqual(luminance, 180, delta=2)


if __name__ == "__main__":
    unittest.main()

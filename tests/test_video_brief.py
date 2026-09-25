import json
import tempfile
import unittest
from pathlib import Path

from pipeline.video_brief import load_video_brief


class VideoBriefTests(unittest.TestCase):
    def test_loads_required_fields_and_resolves_relative_media(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "shot.mp4").write_bytes(b"video")
            brief_path = root / "brief.json"
            brief_path.write_text(
                json.dumps(
                    {
                        "topic": "A topic",
                        "script": "The supplied script.",
                        "brand": {"name": "Example", "handle": "@example"},
                        "visuals": ["shot.mp4"],
                    }
                ),
                encoding="utf-8",
            )

            brief = load_video_brief(brief_path)

        self.assertEqual(brief.topic, "A topic")
        self.assertEqual(brief.script, "The supplied script.")
        self.assertEqual(brief.brand.handle, "@example")
        self.assertEqual(brief.visuals, (root / "shot.mp4",))
        self.assertEqual(brief.input_hash, brief.to_dict()["input_hash"])

    def test_rejects_missing_required_fields_and_missing_media(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            brief_path = root / "brief.json"
            brief_path.write_text("{}", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "topic"):
                load_video_brief(brief_path)

            brief_path.write_text(
                json.dumps(
                    {
                        "topic": "Topic",
                        "script": "Script",
                        "brand": {"name": "Brand", "handle": "@brand"},
                        "visuals": ["missing.mp4"],
                    }
                ),
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "missing.mp4"):
                load_video_brief(brief_path)

    def test_rejects_bad_colors_and_malformed_json(self):
        with tempfile.TemporaryDirectory() as directory:
            brief_path = Path(directory) / "brief.json"
            brief_path.write_text(
                json.dumps(
                    {
                        "topic": "Topic",
                        "script": "Script",
                        "brand": {
                            "name": "Brand",
                            "handle": "@brand",
                            "primary_color": "yellow",
                        },
                    }
                ),
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "primary_color"):
                load_video_brief(brief_path)

            brief_path.write_text("{", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "valid JSON"):
                load_video_brief(brief_path)


if __name__ == "__main__":
    unittest.main()

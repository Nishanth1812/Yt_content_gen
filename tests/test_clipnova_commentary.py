"""Offline tests for ClipNova AI commentary script generation."""

import unittest
from pathlib import Path
from unittest.mock import patch

from pipeline.clipnova.commentary import (
    CommentaryScript,
    _choose_tone,
    generate_commentary_script,
    save_commentary,
)
from pipeline.clipnova.highlights import HighlightWindow
from pipeline.clipnova.models import ClipSource


def _source(clip_id: str = "clip-001") -> ClipSource:
    return ClipSource(
        clip_id=clip_id,
        title="Clutch finish",
        game="Example Game",
    )


def _highlight(clip_id: str = "clip-001", energy: float = 3.0) -> HighlightWindow:
    return HighlightWindow(clip_id=clip_id, start=0.0, end=10.0, energy_score=energy)


class TestChooseTone(unittest.TestCase):
    def test_high_energy_is_reaction(self):
        self.assertEqual(_choose_tone(_highlight(energy=5.0), 1.5), "reaction")

    def test_low_energy_is_informative(self):
        self.assertEqual(_choose_tone(_highlight(energy=0.5), 1.5), "informative")


class TestFallbackScript(unittest.TestCase):
    @patch.dict(
        "os.environ",
        {"OPENROUTER_API_KEY": "", "GEMINI_API_KEY": "", "GROQ_API_KEY": ""},
        clear=False,
    )
    def test_no_api_key_returns_template_script(self):
        script = generate_commentary_script(
            _source(), _highlight(energy=0.5), energy_threshold=1.5
        )

        self.assertIsInstance(script, CommentaryScript)
        self.assertEqual(script.provider, "template")
        self.assertEqual(script.tone, "informative")
        self.assertGreater(script.estimated_duration, 0.0)
        self.assertIn("Example Game", script.text)

    @patch.dict(
        "os.environ",
        {"OPENROUTER_API_KEY": "", "GEMINI_API_KEY": "", "GROQ_API_KEY": ""},
        clear=False,
    )
    def test_deterministic_without_env(self):
        script_a = generate_commentary_script(_source(), _highlight())
        script_b = generate_commentary_script(_source(), _highlight())

        self.assertEqual(script_a.text, script_b.text)


class TestAICommentary(unittest.TestCase):
    @patch.dict(
        "os.environ",
        {"OPENROUTER_API_KEY": "test", "GEMINI_API_KEY": "", "GROQ_API_KEY": ""},
        clear=False,
    )
    def test_ai_result_is_used_when_available(self):
        with patch(
            "core.gemini_client.generate_gemini_text",
            return_value='"THIS IS THE BEST CLUTCH EVER"',
        ):
            script = generate_commentary_script(_source(), _highlight())

        self.assertEqual(script.provider, "ai")
        self.assertEqual(script.text, "THIS IS THE BEST CLUTCH EVER")

    @patch.dict(
        "os.environ",
        {"OPENROUTER_API_KEY": "test", "GEMINI_API_KEY": "", "GROQ_API_KEY": ""},
        clear=False,
    )
    def test_ai_failure_falls_back_to_template(self):
        with patch(
            "core.gemini_client.generate_gemini_text",
            side_effect=RuntimeError("boom"),
        ):
            script = generate_commentary_script(_source(), _highlight())

        self.assertEqual(script.provider, "template")


class TestSaveCommentary(unittest.TestCase):
    def test_saves_json(self):
        import tempfile

        with tempfile.TemporaryDirectory() as temp_dir:
            output = Path(temp_dir) / "sub" / "clip.json"
            save_commentary(
                CommentaryScript("clip-001", "Nice play!", "reaction", "template"),
                output,
            )

            self.assertTrue(output.exists())
            data = output.read_text(encoding="utf-8")
            self.assertIn("Nice play!", data)
            self.assertIn("reaction", data)


if __name__ == "__main__":
    unittest.main()

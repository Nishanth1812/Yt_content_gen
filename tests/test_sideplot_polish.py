"""Delivery cues, the shared look, and the series runner's pure helpers."""

import tempfile
import unittest
from pathlib import Path

from pipeline.sideplot_runner import _LOOKS, _delivery_script, _motion_filter, _tts_input
from pipeline.sideplot_series import _providers_for, _publish


class DeliveryTests(unittest.TestCase):
    def test_cue_only_where_emotion_changes(self):
        package = {"scenes": [{"narration": "A.", "emotion": "serious"}, {"narration": "B.", "emotion": "serious"}, {"narration": "C.", "emotion": "scared"}]}
        self.assertEqual(_delivery_script(package, "A. B. C.", "calm"), "[serious] A. B. [scared] C.")

    def test_mismatched_text_falls_back_to_one_style(self):
        self.assertEqual(_delivery_script({"scenes": [{"narration": "A."}]}, "other", "calm"), "[calm] other")

    def test_non_fish_tts_models_receive_plain_narration(self):
        package = {"scenes": [{"narration": "A.", "emotion": "serious"}, {"narration": "B.", "emotion": "calm"}]}
        # Full-script path (no per-scene emotion).
        self.assertEqual(_tts_input("deepgram/flux-tts:free", package, "A. B.", "calm", None), "A. B.")
        self.assertEqual(_tts_input("fish-audio/s2.1-pro-free:free", package, "A. B.", "calm", None), "[serious] A. [calm] B.")
        # Per-scene path: the free model still gets plain prose even when a
        # scene emotion is supplied; only Fish may read bracketed cues/prosody.
        self.assertEqual(_tts_input("deepgram/flux-tts:free", package, "A. B.", "calm", "serious"), "A. B.")
        self.assertEqual(_tts_input("fish-audio/s2.1-pro-free:free", package, "A. B.", "calm", "serious"), "[serious] A — b.")

    def test_looks_available(self):
        self.assertTrue({"cinematic", "noir", "none"} <= set(_LOOKS))


class SeriesTests(unittest.TestCase):
    def test_fiction_uses_pexels_only(self):
        self.assertEqual(_providers_for("A ghost knocked inside the wall in the dark, a haunted whisper."), "pexels")
        self.assertEqual(_providers_for("The broadcast repeats on 4625 kilohertz every day."), "")

    def test_publish_keeps_final_and_drops_older_runs(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            old, new = root / "videos" / "x" / "run1", root / "videos" / "x" / "run2"
            for run in (old, new):
                run.mkdir(parents=True)
                (run / "master.mp4").write_bytes(run.name.encode())
                (run / "metadata.json").write_text("{}")
            _publish(new, root / "out" / "part_01")
            self.assertEqual((root / "out" / "part_01" / "part_01.mp4").read_bytes(), b"run2")
            self.assertFalse(old.exists())


if __name__ == "__main__":
    unittest.main()


class MotionFilterTests(unittest.TestCase):
    def test_zoompan_d_equals_frames_and_not_hardcoded_to_1(self):
        out = _motion_filter("slow_zoom", "setup", 2, 5)
        self.assertIn(":d=5:", out)
        self.assertNotIn("d=1:", out)

    def test_turn_returns_crop_shake_no_zoompan(self):
        out = _motion_filter("slow_zoom", "turn", 0, 10)
        self.assertNotIn("zoompan", out)
        self.assertIn("sin", out)
        self.assertIn("crop=1080:1920:", out)

    def test_slow_pan_direction_alternates_with_index_parity(self):
        even = _motion_filter("slow_pan", "setup", 0, 30)
        odd = _motion_filter("slow_pan", "setup", 1, 30)
        self.assertIn("(in_w-out_w)*n/30", even)
        self.assertIn("(in_w-out_w)*(1-n/30)", odd)


class SeriesOverridesTests(unittest.TestCase):
    def test_fiction_series_pins_look_and_voice_without_losing_part_overrides(self):
        import json

        from pipeline.sideplot_series import _overrides_for

        with tempfile.TemporaryDirectory() as folder:
            script = Path(folder) / "part_01.txt"
            script.write_text("x", encoding="utf-8")
            script.with_suffix(".overrides.json").write_text(json.dumps({"metadata": {"youtube_title": "T"}}), encoding="utf-8")
            merged = json.loads(_overrides_for(script, True, Path(folder)).read_text(encoding="utf-8"))
            self.assertEqual(merged["look"], "noir")
            self.assertEqual(merged["voice"]["emotion_profile"], "story")
            self.assertEqual(merged["metadata"]["youtube_title"], "T")
            self.assertIsNone(_overrides_for(script, False, Path(folder)))

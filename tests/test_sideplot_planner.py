import re
import unittest

from core.config import SideplotProfile
from pipeline.sideplot_planner import (
    ScenePlan,
    _retention_report,
    parse_script,
    plan_from_file,
    plan_script,
)


SCRIPT = """This sound has been broadcasting from Russia for decades.

Twenty-four hours a day, the same strange signal repeats on 4625 kilohertz.

But every once in a while...

...someone starts talking.

Some listeners believe it is linked to a nuclear early warning system, though that has never been confirmed.

The signal is still active today. You can literally tune in and hear it.
"""

ANNOTATED = """[0:00-0:03]
VOICE: This sound has been broadcasting from Russia for decades.
VISUAL: shortwave radio receiver / radio equipment close up
SFX: radio_static
TEXT: 4625 kHz

[0:03-0:06]
VOICE: But every once in a while someone starts talking.
MOVE: slow_zoom
TRANSITION: fade
"""


class ScriptParsingTests(unittest.TestCase):
    def test_plain_script_splits_into_narration_beats(self):
        beats = parse_script(SCRIPT)
        self.assertEqual(len(beats), 7)
        self.assertTrue(beats[0].narration.startswith("This sound"))
        self.assertEqual(beats[0].annotations, {})

    def test_annotations_are_optional_and_read_when_present(self):
        beats = parse_script(ANNOTATED)
        self.assertEqual(len(beats), 2)
        self.assertEqual(beats[0].get("visual"), "shortwave radio receiver, radio equipment close up")
        self.assertEqual(beats[0].get("sfx"), "radio_static")
        self.assertEqual(beats[0].get("text"), "4625 kHz")
        self.assertEqual(beats[1].get("motion"), "slow_zoom")
        self.assertEqual(beats[1].get("transition"), "fade")

    def test_annotation_only_beat_merges_into_the_previous_narration(self):
        beats = parse_script("VOICE: A line of narration.\nTEXT: 4625 kHz\n")
        self.assertEqual(len(beats), 1)
        self.assertEqual(beats[0].get("text"), "4625 kHz")


class PlanningTests(unittest.TestCase):
    def test_narration_is_never_rewritten(self):
        plan = plan_script(SCRIPT, topic="UVB-76")
        spoken = re.sub(r"\s+", " ", " ".join(scene.narration for scene in plan.scenes)).strip()
        self.assertEqual(spoken, re.sub(r"\s+", " ", SCRIPT).strip())

    def test_hook_is_the_first_line_and_every_shot_is_measurable(self):
        plan = plan_script(SCRIPT, topic="UVB-76")
        self.assertEqual(plan.scenes[0].purpose, "hook")
        self.assertTrue(plan.scenes[0].visual_queries)
        for scene in plan.scenes:
            self.assertGreater(scene.estimated_duration, 0.5)
            self.assertLessEqual(scene.estimated_duration, SideplotProfile().max_shot_seconds * 1.5)
        self.assertTrue(15 <= plan.target_duration <= 60)

    def test_specific_queries_beat_mood_queries(self):
        plan = plan_script("The same strange signal repeats on 4625 kilohertz.", topic="UVB-76")
        queries = [query.lower() for query in plan.scenes[0].visual_queries]
        self.assertIn("spectrum analyzer display", queries)
        self.assertNotIn("atmospheric close up detail", queries)

    def test_speculation_is_labelled_unconfirmed(self):
        plan = plan_script(SCRIPT, topic="UVB-76")
        caveats = [scene.scene_id for scene in plan.scenes if scene.caveat]
        self.assertTrue(caveats)
        for scene in plan.scenes:
            if "nuclear" in scene.narration.lower():
                self.assertEqual(scene.caveat, "UNCONFIRMED")

    def test_written_pause_becomes_a_hold_or_a_silence_event(self):
        plan = plan_script(SCRIPT, topic="UVB-76")
        paused = [scene for scene in plan.scenes if scene.narration.rstrip().endswith("...")]
        self.assertTrue(paused)
        self.assertTrue(any(scene.silence_after > 0 or scene.hold_after > 0 for scene in paused))

    def test_short_fact_becomes_a_text_overlay_not_a_title_card(self):
        plan = plan_script(SCRIPT, topic="UVB-76")
        overlays = [scene.text_overlay for scene in plan.scenes if scene.text_overlay]
        self.assertIn("4625 kHz", overlays)
        self.assertEqual(plan.scenes[0].text_overlay, "", "the opening shot carries no overlay by default")

    def test_call_to_action_is_reported_not_removed(self):
        plan = plan_script("A strange signal repeats.\nSubscribe for more mystery.", topic="Signal")
        self.assertIn("Subscribe for more mystery.", [scene.narration for scene in plan.scenes])
        self.assertTrue(any("call to action" in message for message in plan.warnings))

    def test_overlong_line_is_split_at_a_clause_boundary(self):
        long_line = (
            "In nineteen sixty two a technician in Moscow noticed a faint repeating tone on a shortwave band "
            "and he wrote the time down in a logbook, which is still the only written record anybody has of it."
        )
        plan = plan_script(long_line, topic="Moscow 1962")
        self.assertGreater(len(plan.scenes), 1)
        spoken = re.sub(r"\s+", " ", " ".join(scene.narration for scene in plan.scenes)).strip()
        self.assertEqual(spoken, long_line)
        for scene in plan.scenes:
            self.assertNotIn("  ", scene.narration)
            self.assertLessEqual(scene.estimated_duration, SideplotProfile().max_shot_seconds * 1.3)

    def test_plan_from_file_uses_the_file_name_as_a_topic_fallback(self):
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "the-buzzer.txt"
            path.write_text("A signal repeats every night.", encoding="utf-8")
            plan = plan_from_file(path)
        self.assertEqual(plan.topic, "the buzzer")
        self.assertTrue(plan.content_id.startswith("the-buzzer_"))


class PlanQualityTests(unittest.TestCase):
    """The plan's own text checks: weak hooks, duplicated captions, stock risk."""

    def test_a_flat_opening_line_is_measured_and_reported(self):
        plan = plan_script("A strange signal repeats.", topic="Signal")
        self.assertEqual(plan.retention["hook"]["words"], 4)
        self.assertTrue(plan.retention["hook"]["flat"])
        self.assertTrue(any("hook word" in message for message in plan.warnings))

    def test_an_opening_line_with_a_number_is_not_flat(self):
        plan = plan_script("4625 kilohertz has been transmitting since 1970.", topic="Signal")
        self.assertFalse(plan.retention["hook"]["flat"])
        self.assertFalse(any("hook word" in message for message in plan.warnings))

    def test_a_repeated_line_is_reported_as_a_repeated_caption(self):
        plan = plan_script("The signal repeats.\n\nThe signal repeats.", topic="Signal")
        repeated = plan.retention["repeated_narration"]
        self.assertEqual(len(repeated), 1)
        self.assertEqual(repeated[0]["scene_ids"], ["scene_01", "scene_02"])
        self.assertTrue(any("repeat itself" in message for message in plan.warnings))

    def test_a_mood_only_shot_is_flagged_as_stock_footage_risk(self):
        mood_only = ScenePlan(
            scene_id="scene_01",
            narration="It was already dark.",
            purpose="hook",
            estimated_duration=1.4,
            visual_queries=("Dark Atmospheric Motion",),
        )
        concrete = ScenePlan(
            scene_id="scene_02",
            narration="The transmitter room was cold.",
            purpose="setup",
            estimated_duration=1.4,
            visual_queries=("radio transmitter equipment", "dark atmospheric motion"),
        )

        report = _retention_report([mood_only, concrete], SideplotProfile())

        self.assertEqual(report["mood_only_shots"], ["scene_01"])
        self.assertTrue(any("mood query" in message for message in report["messages"]))
        self.assertEqual(report["hook"]["words"], 4)
        self.assertTrue(report["hook"]["seconds"] > 0)


class ScenePlanShapeTests(unittest.TestCase):
    def test_scene_plan_serialises_for_artifacts(self):
        scene = ScenePlan(scene_id="scene_01", narration="A line.", purpose="hook", estimated_duration=1.5)
        payload = scene.to_dict()
        self.assertEqual(payload["scene_id"], "scene_01")
        self.assertEqual(payload["visual_queries"], [])


if __name__ == "__main__":
    unittest.main()

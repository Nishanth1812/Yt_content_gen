"""Guards for the Sideplot planner's platform metadata (``_metadata``).

``pipeline.sideplot_planner._metadata`` produces the copy YouTube and
Instagram actually post, so these tests pin the shapes that keep it
postable: tag hygiene, the 60-char title, the description structure,
series/part handling and the exact returned keys.
"""

import re
import tempfile
import unittest
from pathlib import Path

from pipeline.sideplot_planner import ScenePlan, _metadata, _series_parts, plan_from_file

REGRESSION_SCRIPT = (
    "My phone sent me a photo from tomorrow. It showed my bedroom at 2:13 AM. "
    "I was alone, so I checked the room. Nobody there. Then another photo arrived: "
    "me, holding my phone, shot from behind. The timestamp said tomorrow. "
    "My camera app was still open. Would you turn around?\n"
)

METADATA_KEYS = (
    "youtube_title",
    "youtube_description",
    "youtube_tags",
    "instagram_caption",
    "instagram_hashtags",
    "instagram_alt_text",
)

LONG_HOOK = (
    "The photograph arrived long after midnight and it showed the hallway "
    "I had not walked down since the night everything went wrong for us all."
)


def _scene(text: str, index: int = 1) -> ScenePlan:
    return ScenePlan(
        scene_id=f"scene_{index:02d}",
        narration=text,
        purpose="hook" if index == 1 else "escalation",
        estimated_duration=1.0,
    )


REGRESSION_SCENES = [
    _scene(sentence, index)
    for index, sentence in enumerate(
        [
            "My phone sent me a photo from tomorrow.",
            "It showed my bedroom at 2:13 AM.",
            "I was alone, so I checked the room.",
            "Then another photo arrived: me, holding my phone.",
            "The timestamp said tomorrow.",
            "The camera app was still open. Would you turn around?",
        ],
        start=1,
    )
]


class TagHygieneTests(unittest.TestCase):
    def setUp(self):
        self.metadata = _metadata("my phone sent me a photo from tomorrow", REGRESSION_SCENES, ())

    def test_am_pm_never_become_tags(self):
        for tag in self.metadata["youtube_tags"]:
            self.assertNotIn(re.sub(r"[^a-z]", "", tag), {"am", "pm"})
            self.assertNotIn("2:13", tag)
        for tag in self.metadata["instagram_hashtags"]:
            self.assertNotIn("#am", tag.lower())
            self.assertNotIn("#pm", tag.lower())

    def test_youtube_tags_are_six_to_ten_and_unique(self):
        tags = self.metadata["youtube_tags"]
        self.assertGreaterEqual(len(tags), 6)
        self.assertLessEqual(len(tags), 10)
        self.assertEqual(len({tag.casefold() for tag in tags}), len(tags))
        for tag in tags:
            self.assertGreater(len(tag), 2)
            self.assertFalse(tag.isdigit())

    def test_instagram_hashtags_are_five_to_eight_with_genre_and_reels(self):
        tags = self.metadata["instagram_hashtags"]
        self.assertGreaterEqual(len(tags), 5)
        self.assertLessEqual(len(tags), 8)
        self.assertIn("#reels", tags)
        lowered = [tag.lower() for tag in tags]
        for genre_tag in ("#creepystory", "#scarystories", "#horrorstorytime", "#storytime"):
            self.assertIn(genre_tag, lowered)
        self.assertNotEqual(tags, ["#Sideplot"])
        if "#Sideplot" in tags:
            self.assertEqual(tags[-1], "#Sideplot")


class TitleTests(unittest.TestCase):
    def _title(self, hook: str, **kwargs) -> str:
        scenes = [_scene(hook)]
        return _metadata("topic", scenes, (), **kwargs)["youtube_title"]

    def test_title_is_capped_at_sixty_with_part_suffix_on_a_word_boundary(self):
        title = self._title(LONG_HOOK, series="Photo From Tomorrow", part=2, total_parts=10)
        self.assertLessEqual(len(title), 60)
        self.assertTrue(title.endswith(" (Part 2)"))
        base = title[: -len(" (Part 2)")]
        self.assertTrue(base)
        self.assertNotIn("…", title)
        self.assertTrue(re.search(r"[A-Za-z0-9]$", base), "base title must not be cut its own way")
        # No dangling function or broken word at either cut.
        self.assertFalse(base.endswith(tuple(("-", ","))))

    def test_strong_hook_first_line_is_kept(self):
        title = self._title("Nobody knows what was in the 4625 kHz recording.")
        self.assertEqual(title, "Nobody knows what was in the 4625 kHz recording")

    def test_default_title_stays_short_even_without_series_info(self):
        title = self._title(REGRESSION_SCENES[0].narration)
        self.assertLessEqual(len(title), 60)
        self.assertNotIn("Part", title)


class DescriptionTests(unittest.TestCase):
    def _description(self, **kwargs) -> str:
        return _metadata("topic", REGRESSION_SCENES, (), **kwargs)["youtube_description"]

    def test_exactly_three_hashtags_including_shorts_on_the_last_line(self):
        lines = self._description().splitlines()
        last = lines[-1].split()
        self.assertEqual(len(last), 3)
        self.assertTrue(all(tag.startswith("#") for tag in last))
        self.assertEqual(last[0], "#shorts")
        self.assertEqual(sum(line.count("#") for line in lines), 3)

    def test_series_part_line_present_with_info_and_absent_without(self):
        with_info = self._description(series="Photo From Tomorrow", part=2, total_parts=10)
        self.assertIn(
            "Part 2 of 10 in the Photo From Tomorrow series \u2014 follow so you don't miss the next one.",
            with_info,
        )
        without = self._description()
        self.assertNotIn("Part 2 of 10", without)
        self.assertNotIn("follow so you don't miss", without)

    def test_part_without_total_still_names_the_series(self):
        description = self._description(series="Photo From Tomorrow", part=4)
        self.assertIn("Part 4 in the Photo From Tomorrow series", description)

    def test_fiction_line_for_horror_and_hook_leads(self):
        description = self._description()
        first, second = description.splitlines()[:2]
        self.assertEqual(first, REGRESSION_SCENES[0].narration)
        self.assertIn("A work of fiction.", description)
        self.assertIn("horror short story", second)
        self.assertTrue(any(line.endswith("?") for line in description.splitlines()))


class RegressionTests(unittest.TestCase):
    def test_returned_keys_are_unchanged(self):
        metadata = _metadata("topic", REGRESSION_SCENES, ())
        self.assertEqual(tuple(sorted(metadata)), tuple(sorted(METADATA_KEYS)))

    def test_instagram_caption_shape(self):
        metadata = _metadata("topic", REGRESSION_SCENES, ())
        caption = metadata["instagram_caption"]
        self.assertLessEqual(len(caption), 220)
        self.assertTrue(caption.startswith(REGRESSION_SCENES[0].narration))
        self.assertNotIn("#", caption)
        self.assertTrue(caption.rstrip().endswith("?"))

    def test_series_fractions_parse_from_the_series_string(self):
        self.assertEqual(_series_parts("Photo From Tomorrow 3/10", "", ""), ("Photo From Tomorrow", 3, 10))
        self.assertEqual(_series_parts("internet_sideplot", "", ""), ("internet_sideplot", None, None))

    def test_part_suffixes_parse_from_content_id_and_topic(self):
        self.assertEqual(_series_parts("", "photo_story_part-03", ""), ("", 3, None))
        self.assertEqual(_series_parts("", "clip-p07", ""), ("", 7, None))
        self.assertEqual(_series_parts("", "", "My Summer (Part 2)"), ("", 2, None))

    def test_full_regression_script_through_plan_from_file(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "photo-from-tomorrow.txt"
            path.write_text(REGRESSION_SCRIPT, encoding="utf-8")
            plan = plan_from_file(path, series="Photo From Tomorrow 3/10")
        metadata = dict(plan.metadata)
        self.assertEqual(tuple(sorted(metadata)), tuple(sorted(METADATA_KEYS)))

        tags = metadata["youtube_tags"]
        self.assertTrue(6 <= len(tags) <= 10)
        self.assertNotIn("am", tags)

        description = metadata["youtube_description"]
        self.assertIn(
            "Part 3 of 10 in the Photo From Tomorrow series \u2014 follow so you don't miss the next one.",
            description,
        )
        self.assertIn("A work of fiction.", description)
        last_line = description.splitlines()[-1].split()
        self.assertEqual(len(last_line), 3)
        self.assertEqual(last_line[0], "#shorts")

        title = metadata["youtube_title"]
        self.assertLessEqual(len(title), 60)
        self.assertTrue(title.endswith("(Part 3)"))
        self.assertIn("photo from tomorrow", title.lower())

        caption = metadata["instagram_caption"]
        self.assertLessEqual(len(caption), 220)
        self.assertEqual(caption.splitlines()[0], REGRESSION_SCENES[0].narration)

    def test_part_derived_from_content_id_without_series_string(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "story.txt"
            path.write_text(REGRESSION_SCRIPT, encoding="utf-8")
            plan = plan_from_file(path, content_id="photo_from_tomorrow_part-02")
        self.assertIn("Part 2 in the", plan.metadata["youtube_description"])


class AdditionalVerificationTests(unittest.TestCase):
    def test_youtube_description_differs_from_instagram_caption(self):
        metadata = _metadata("topic", REGRESSION_SCENES, ())
        self.assertNotEqual(metadata["youtube_description"], metadata["instagram_caption"])

    def test_instagram_caption_length(self):
        metadata = _metadata("topic", REGRESSION_SCENES, ())
        self.assertLessEqual(len(metadata["instagram_caption"]), 220)

    def test_youtube_description_has_hashtags(self):
        metadata = _metadata("topic", REGRESSION_SCENES, ())
        self.assertIn("#shorts", metadata["youtube_description"].splitlines()[-1])


if __name__ == "__main__":
    unittest.main()


class AnnotatedBlockTests(unittest.TestCase):
    def test_each_voice_block_keeps_its_own_visual(self):
        script = (
            "VOICE: The elevator opened on its own.\nVISUAL: elevator doors opening\n\n"
            "VOICE: Then the radio said my name.\nVISUAL: old radio dial close up\n"
        )
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "story.txt"
            path.write_text(script, encoding="utf-8")
            plan = plan_from_file(path, content_id="blocks")
        first = next(s for s in plan.scenes if "elevator" in s.narration)
        second = next(s for s in plan.scenes if "radio" in s.narration)
        self.assertIn("elevator doors opening", first.visual_queries)
        self.assertIn("old radio dial close up", second.visual_queries)
        self.assertNotIn("old radio dial close up", first.visual_queries)

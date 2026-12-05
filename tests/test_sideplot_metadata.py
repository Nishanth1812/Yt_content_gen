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

    def test_three_hashtags_lead_with_shorts_then_story_genre(self):
        tags = self._description().splitlines()[-1].split()
        self.assertEqual(tags[0], "#shorts")
        lowered = {tag.lower() for tag in tags}
        self.assertTrue(
            lowered & {"#creepystory", "#scarystories", "#horrorstorytime", "#storytime"}
        )
        for bait in ("#reels", "#viral", "#foryou"):
            self.assertNotIn(bait, lowered)

    def test_no_part_or_series_wording_in_youtube_description(self):
        with_info = self._description(series="Photo From Tomorrow", part=2, total_parts=10)
        self.assertIsNone(re.search(r"\bpart\b", with_info, re.IGNORECASE))
        self.assertNotIn("series", with_info.lower())
        self.assertNotIn("follow", with_info.lower())
        # Series info still belongs in the title metadata.
        title = _metadata(
            "topic", REGRESSION_SCENES, (), series="Photo From Tomorrow", part=2, total_parts=10
        )["youtube_title"]
        self.assertTrue(title.endswith(" (Part 2)"))

    def test_part_without_total_stays_in_title_not_description(self):
        metadata = _metadata("topic", REGRESSION_SCENES, (), series="Photo From Tomorrow", part=4)
        self.assertIsNone(re.search(r"\bpart\b", metadata["youtube_description"], re.IGNORECASE))
        self.assertTrue(metadata["youtube_title"].endswith(" (Part 4)"))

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

    def test_fiction_disclosure_is_consistent_across_platforms(self):
        metadata = _metadata("topic", REGRESSION_SCENES, ())
        self.assertIn("A work of fiction.", metadata["youtube_description"])
        self.assertIn("A work of fiction.", metadata["instagram_caption"])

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
        self.assertNotIn("Part 3 of 10", description)
        self.assertNotIn("series", description.lower())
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
        self.assertIsNone(
            re.search(r"\bpart\b", plan.metadata["youtube_description"], re.IGNORECASE)
        )
        self.assertTrue(plan.metadata["youtube_title"].endswith(" (Part 2)"))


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


class PlatformCopySafetyTests(unittest.TestCase):
    def test_series_label_has_no_false_follow_up_promise(self):
        metadata = _metadata(
            "topic", REGRESSION_SCENES, (), series="Photo From Tomorrow", part=2, total_parts=10
        )
        copy = (metadata["youtube_description"] + metadata["instagram_caption"]).lower()
        self.assertNotIn("part 2 of 10", copy)
        self.assertNotIn("series", copy)
        # A general follow/subscribe invitation is allowed; a promised next
        # part, a DM or a deadline is not.
        for bait in ("dm", "direct message", "don't miss", "next one", "next episode", "tonight"):
            self.assertNotIn(bait, copy)

    def test_engagement_prompt_is_light_and_does_not_guess_a_subject(self):
        metadata = _metadata("topic", REGRESSION_SCENES, ())
        for key in ("youtube_description", "instagram_caption"):
            questions = [line for line in metadata[key].splitlines() if line.endswith("?")]
            self.assertEqual(len(questions), 1, key)
            self.assertNotIn("What do you make of the ", questions[0])
            low = questions[0].lower()
            for bait in ("tell me in the comments", "dm me", "follow", "like and"):
                self.assertNotIn(bait, low)

    def test_hashtags_describe_the_story_not_growth_guesses(self):
        metadata = _metadata("topic", REGRESSION_SCENES, ())
        tags = [tag.lower() for tag in metadata["instagram_hashtags"]]
        for bait in ("#viral", "#foryou", "#truestory"):
            self.assertNotIn(bait, tags)
        self.assertIn("#shorts", tags)
        self.assertIn("#reels", tags)


class PlatformCtaTests(unittest.TestCase):
    def test_platform_specific_follow_invitations_appear_once(self):
        metadata = _metadata("topic", REGRESSION_SCENES, ())
        description = metadata["youtube_description"]
        caption = metadata["instagram_caption"]
        self.assertEqual(description.count("Subscribe for more Sideplot stories."), 1)
        self.assertEqual(caption.count("Follow for more Sideplot stories."), 1)
        self.assertNotIn("Follow for more", description)
        self.assertNotIn("Subscribe for more", caption)
        self.assertNotIn("@", description + caption)

    def test_invitation_is_platform_copy_not_spoken_or_in_the_title(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "story.txt"
            path.write_text(REGRESSION_SCRIPT, encoding="utf-8")
            plan = plan_from_file(path)
        for scene in plan.scenes:
            spoken = scene.narration.lower()
            self.assertNotIn("subscribe", spoken)
            self.assertNotIn("follow", spoken)
        self.assertNotIn("subscribe", plan.metadata["youtube_title"].lower())
        self.assertNotIn("follow", plan.metadata["youtube_title"].lower())
        self.assertIn("Subscribe for more Sideplot stories.", plan.metadata["youtube_description"])
        self.assertIn("Follow for more Sideplot stories.", plan.metadata["instagram_caption"])

    def test_long_hook_cannot_push_cta_or_disclosure_out_of_caption(self):
        long_hook = (
            "The photograph arrived long after midnight and it showed the hallway "
            "I had not walked down since the night everything went wrong for us all."
        )
        caption = _metadata("topic", [_scene(long_hook)], ())["instagram_caption"]
        self.assertLessEqual(len(caption), 220)
        self.assertIn("Follow for more Sideplot stories.", caption)
        self.assertIn("A work of fiction.", caption)
        self.assertTrue(caption.rstrip().endswith("?"))

    def test_no_false_promises_or_growth_bait(self):
        metadata = _metadata("topic", REGRESSION_SCENES, ())
        copy = (metadata["youtube_description"] + "\n" + metadata["instagram_caption"]).lower()
        for bait in (
            "dm", "direct message", "follower", "like and", "smash", "viral",
            "foryou", "next episode", "tonight", "@",
        ):
            self.assertNotIn(bait, copy)

    def test_single_natural_question_per_platform(self):
        metadata = _metadata("topic", REGRESSION_SCENES, ())
        for key in ("youtube_description", "instagram_caption"):
            questions = [line for line in metadata[key].splitlines() if line.rstrip().endswith("?")]
            self.assertEqual(len(questions), 1, key)
            self.assertLessEqual(len(questions[0].split()), 12, key)
            for bait in ("comment below", "tell me", "dm me", "follow", "like and"):
                self.assertNotIn(bait, questions[0].lower())

    def test_series_future_reference_is_only_the_total(self):
        metadata = _metadata(
            "topic", REGRESSION_SCENES, (), series="Photo From Tomorrow", part=1, total_parts=3
        )
        description = metadata["youtube_description"]
        self.assertNotIn("Part 1 of 3", description)
        self.assertTrue(metadata["youtube_title"].endswith(" (Part 1)"))
        self.assertNotIn("next", description.lower())
        self.assertIn("Subscribe for more Sideplot stories.", description)


class FictionIntentTests(unittest.TestCase):
    """Disclosure follows declared intent, not a genre keyword vote."""

    CRIME_SCENES = [
        _scene(line, index)
        for index, line in enumerate(
            [
                "The detective found the victim in the car.",
                "A murder, a homicide, a crime scene, a criminal.",
                "The forensic team, the autopsy, the alibi, the suspect.",
                "The interrogation pointed to the killer next door.",
            ],
            start=1,
        )
    ]
    SPOOKY_FACT_SCENES = [
        _scene(line, index)
        for index, line in enumerate(
            [
                "The haunted house was sold last year.",
                "Locals still report a ghost and eerie footsteps.",
                "The nightmare began with a shadow at midnight.",
            ],
            start=1,
        )
    ]

    def test_inference_alone_can_drop_a_fiction_story_disclosure(self):
        # This is the failure mode being fixed: crime vocabulary outvotes the
        # fictional premise, so keyword inference alone loses the disclosure.
        metadata = _metadata("topic", self.CRIME_SCENES, ())
        self.assertNotIn("A work of fiction.", metadata["youtube_description"])

    def test_declared_fiction_keeps_disclosure_despite_factual_genre_score(self):
        metadata = _metadata("topic", self.CRIME_SCENES, (), fiction=True)
        self.assertIn("A work of fiction.", metadata["youtube_description"])
        self.assertIn("A work of fiction.", metadata["instagram_caption"])

    def test_declared_factual_is_never_labelled_fiction(self):
        metadata = _metadata("topic", self.SPOOKY_FACT_SCENES, (), fiction=False)
        self.assertNotIn("A work of fiction.", metadata["youtube_description"])
        self.assertNotIn("A work of fiction.", metadata["instagram_caption"])

    def test_fiction_intent_flows_through_plan_from_file(self):
        script = "\n".join(scene.narration for scene in self.CRIME_SCENES)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "story.txt"
            path.write_text(script, encoding="utf-8")
            fiction_plan = plan_from_file(path, fiction=True)
            fact_plan = plan_from_file(path, fiction=False)
        self.assertIn("A work of fiction.", fiction_plan.metadata["youtube_description"])
        self.assertNotIn("A work of fiction.", fact_plan.metadata["youtube_description"])

    def test_true_story_is_not_a_latent_youtube_tag(self):
        for scenes in (REGRESSION_SCENES, self.CRIME_SCENES):
            tags = [tag.casefold() for tag in _metadata("topic", scenes, ())["youtube_tags"]]
            self.assertNotIn("true story", tags)

    def test_fiction_drops_true_crime_tags_and_factual_question(self):
        metadata = _metadata("topic", self.CRIME_SCENES, (), fiction=True)
        tags = [tag.casefold() for tag in metadata["youtube_tags"] + metadata["instagram_hashtags"]]
        for bait in ("true crime", "cold case", "#truecrime", "really happened"):
            self.assertFalse(any(bait in tag for tag in tags), bait)
        self.assertIn("fictional crime", tags)
        self.assertIn("#fiction", tags)
        copy = metadata["youtube_description"] + "\n" + metadata["instagram_caption"]
        self.assertNotIn("What do you think really happened?", copy)
        self.assertIn("A work of fiction.", metadata["youtube_description"])
        self.assertIn("A work of fiction.", metadata["instagram_caption"])

    def test_fiction_drops_unsolved_tags_and_really_happened_question(self):
        scenes = [
            _scene("A mystery arrived with the caller.", 1),
            _scene("The vanished truck was never explained; the case stayed unsolved.", 2),
        ]
        fiction = _metadata("topic", scenes, (), fiction=True)
        factual = _metadata("topic", scenes, (), fiction=False)
        fiction_tags = [tag.casefold() for tag in fiction["youtube_tags"] + fiction["instagram_hashtags"]]
        factual_tags = [tag.casefold() for tag in factual["youtube_tags"] + factual["instagram_hashtags"]]
        self.assertFalse(any("unsolved" in tag for tag in fiction_tags))
        self.assertIn("#unsolvedmystery", factual_tags)  # factual copy is unchanged
        for key in ("youtube_description", "instagram_caption"):
            self.assertNotIn("really happened", fiction[key])
        self.assertIn("A work of fiction.", fiction["instagram_caption"])
        self.assertNotIn("A work of fiction.", factual["instagram_caption"])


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

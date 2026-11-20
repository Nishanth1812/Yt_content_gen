"""Tests for the brief pipeline's social metadata copy.

Guards the posting copy that ``pipeline.brief_runner._package_metadata`` writes
to ``youtube.json`` / ``instagram.json``: a Shorts-length title, sane hashtags,
a structured description and an unchanged payload shape.
"""

import re
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from pipeline.social_metadata import build_social_metadata

class BriefMetadataTxtTests(unittest.TestCase):
    """The brief path and the upload path must share one metadata heading style."""

    def test_brief_package_uses_house_headings_and_keeps_source_credits(self):
        from pipeline.brief_runner import _package_metadata

        brief = _brief(topic="the lighthouse keeper",
                       script="The light went out at 3am and never came back.")
        sources = [{"title": "Public research", "url": "https://example.org/source"}]
        with TemporaryDirectory() as folder:
            final = Path(folder)
            _package_metadata(brief, sources, final)
            text = (final / "metadata.txt").read_text(encoding="utf-8")

        for heading in ("YOUTUBE SHORTS", "TITLE", "DESCRIPTION", "TAGS",
                        "INSTAGRAM REELS", "CAPTION", "HASHTAGS", "ALT TEXT",
                        "SOURCE / RIGHTS CREDIT"):
            self.assertIn(heading, text)
        self.assertIn("Public research", text)


STOPWORDS = {
    "and", "with", "that", "what", "your", "about", "this", "from", "they",
    "just", "more", "when", "have", "would", "because", "there", "into",
    "their", "which", "these", "every", "first", "before", "after", "could",
}

PEXELS_SOURCE = {
    "provider": "pexels",
    "creator": "Ada Lens",
    "video_url": "https://www.pexels.com/video/1234/",
}
OTHER_SOURCE = {"provider": "local", "creator": "Nobody", "video_url": ""}


def _brief(
    topic="personal finance",
    script=(
        "Most people get personal finance completely backwards, and it quietly "
        "costs them thousands of dollars every single year. Here is the fix."
    ),
    cta="Follow for the money rules nobody taught you.",
    handle="@money.minute",
):
    return SimpleNamespace(
        topic=topic,
        script=script,
        cta=cta,
        brand=SimpleNamespace(handle=handle),
    )


class TitleTests(unittest.TestCase):
    def test_title_is_short_and_never_cut_mid_word(self):
        topic = "why compound interest quietly destroys your retirement savings"
        script = (
            "Compounding runs on a schedule that almost nobody plans for and the "
            "consequences arrive decades later. Watch the last line."
        )
        metadata = build_social_metadata(_brief(topic=topic, script=script), [])
        title = metadata["youtube"]["title"]

        self.assertLessEqual(len(title), 60)
        self.assertTrue(title)
        source_words = {
            word.casefold()
            for word in re.findall(r"[A-Za-z0-9']+", f"{topic} {script}")
        }
        last_word = re.findall(r"[A-Za-z0-9']+", title)[-1].casefold()
        self.assertIn(last_word, source_words, f"title ends mid-word: {title!r}")

    def test_title_drops_trailing_punctuation_and_shouting(self):
        brief = _brief(
            topic="the coffee ban",
            script="COFFEE WAS BANNED IN THREE EMPIRES AND THE REASON IS WILDER THAN YOU THINK!!!",
        )
        title = build_social_metadata(brief, [])["youtube"]["title"]

        self.assertFalse(title.endswith((".", ",", ";", ":", "!", "-", " ", "\u2014")))
        self.assertNotEqual(title, title.upper())
        self.assertLessEqual(len(title), 60)

    def test_title_length_cap_holds_across_topics(self):
        cases = [
            "personal finance",
            "how ai is quietly rewriting every job interview",
            "the history of coffee",
            "a" * 30,
            "street food in bangkok",
        ]
        for topic in cases:
            with self.subTest(topic=topic):
                title = build_social_metadata(_brief(topic=topic), [])["youtube"]["title"]
                self.assertLessEqual(len(title), 60)
                self.assertTrue(title.strip())

    def test_title_falls_back_when_title_ctr_is_unavailable(self):
        brief = _brief()
        with patch(
            "pipeline.title_ctr.select_best_title", side_effect=RuntimeError("boom")
        ):
            metadata = build_social_metadata(brief, [])

        self.assertTrue(metadata["youtube"]["title"])
        self.assertLessEqual(len(metadata["youtube"]["title"]), 60)


class HashtagTests(unittest.TestCase):
    def test_shorts_leads_and_youtube_tags_have_no_hash(self):
        metadata = build_social_metadata(_brief(), [])

        self.assertEqual(metadata["instagram"]["hashtags"][0], "#shorts")
        self.assertEqual(metadata["youtube"]["tags"][0], "shorts")
        for tag in metadata["youtube"]["tags"]:
            self.assertNotIn("#", tag)

    def test_tag_limits_dedupe_and_lowercase(self):
        metadata = build_social_metadata(_brief(), [])
        youtube = metadata["youtube"]["tags"]
        instagram = metadata["instagram"]["hashtags"]

        self.assertLessEqual(len(youtube), 8)
        self.assertLessEqual(len(instagram), 8)
        self.assertEqual(len(instagram), len(set(instagram)))
        self.assertEqual([f"#{tag}" for tag in youtube], instagram)
        for tag in instagram:
            self.assertEqual(tag, tag.lower())
            self.assertTrue(re.fullmatch(r"#[a-z0-9]+", tag), tag)

    def test_no_stopword_tags(self):
        brief = _brief(
            topic="how to build a habit that actually survives",
            script=(
                "Your habits fail because of what happens right after the first "
                "missed day, and this is where everyone gives up."
            ),
        )
        metadata = build_social_metadata(brief, [])

        for tag in metadata["instagram"]["hashtags"]:
            self.assertNotIn(tag.lstrip("#"), STOPWORDS, f"stop-word tag: {tag}")

    def test_niche_tag_joins_the_topic_phrase(self):
        metadata = build_social_metadata(_brief(topic="personal finance"), [])

        self.assertIn("#personalfinance", metadata["instagram"]["hashtags"])

    def test_broad_tags_follow_the_topic(self):
        expectations = {
            "personal finance": "#money",
            "why sleep debt wrecks your fitness": "#fitness",
            "how ai changes hiring": "#tech",
            "the history of coffee": "#history",
        }
        for topic, expected in expectations.items():
            with self.subTest(topic=topic):
                tags = build_social_metadata(_brief(topic=topic), [])["instagram"][
                    "hashtags"
                ]
                self.assertIn(expected, tags)


class DescriptionTests(unittest.TestCase):
    def test_description_has_summary_cta_three_tags_handle_and_credits(self):
        brief = _brief()
        metadata = build_social_metadata(brief, [PEXELS_SOURCE])
        description = metadata["youtube"]["description"]
        blocks = [block for block in description.split("\n\n") if block]

        self.assertIn("personal finance", blocks[0].lower())
        self.assertEqual(blocks[1], brief.cta)
        self.assertEqual(len(re.findall(r"#\w+", blocks[2])), 3)
        self.assertIn("#shorts", blocks[2])
        self.assertIn("@money.minute", description)
        self.assertIn("Ada Lens", description)

    def test_description_has_exactly_three_hashtags(self):
        metadata = build_social_metadata(_brief(), [])
        description = metadata["youtube"]["description"]

        self.assertEqual(len(re.findall(r"#\w+", description)), 3)

    def test_pinned_comment_is_topic_specific_question(self):
        metadata = build_social_metadata(_brief(topic="personal finance"), [])
        pinned = metadata["youtube"]["pinned_comment"]

        self.assertTrue(pinned.endswith("?"))
        self.assertIn("personal finance", pinned.lower())


class ShapeTests(unittest.TestCase):
    def test_payload_shape_is_unchanged(self):
        metadata = build_social_metadata(_brief(), [PEXELS_SOURCE])

        self.assertEqual(set(metadata), {"youtube", "instagram", "stock_credits"})
        self.assertEqual(
            set(metadata["youtube"]),
            {
                "title",
                "description",
                "tags",
                "pinned_comment",
                "video_file",
                "thumbnail_file",
            },
        )
        self.assertEqual(
            set(metadata["instagram"]),
            {
                "caption",
                "hashtags",
                "cover_note",
                "alt_text",
                "video_file",
                "thumbnail_file",
            },
        )
        self.assertEqual(metadata["youtube"]["video_file"], "final.mp4")
        self.assertEqual(metadata["instagram"]["video_file"], "final.mp4")

    def test_credits_keep_pexels_sources_only(self):
        metadata = build_social_metadata(_brief(), [PEXELS_SOURCE, OTHER_SOURCE])

        self.assertEqual(len(metadata["stock_credits"]), 1)
        self.assertIn("Ada Lens", metadata["stock_credits"][0])
        self.assertIn("Ada Lens", metadata["instagram"]["caption"])

    def test_instagram_caption_ends_with_hashtags(self):
        metadata = build_social_metadata(_brief(), [PEXELS_SOURCE])
        caption = metadata["instagram"]["caption"]
        blocks = [block for block in caption.split("\n\n") if block]

        self.assertGreaterEqual(len(blocks), 3)
        self.assertEqual(blocks[0], metadata["youtube"]["title"])
        self.assertEqual(blocks[-1], " ".join(metadata["instagram"]["hashtags"]))

    def test_cover_note_is_short(self):
        for topic in ("personal finance", "how ai is quietly rewriting every job interview"):
            with self.subTest(topic=topic):
                metadata = build_social_metadata(_brief(topic=topic), [])
                self.assertLessEqual(len(metadata["instagram"]["cover_note"]), 40)


if __name__ == "__main__":
    unittest.main()

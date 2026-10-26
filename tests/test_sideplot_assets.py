import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from core.config import SideplotProfile
from pipeline.sideplot_assets import (
    AssetCandidate,
    _IRRELEVANT_SCORE,
    _page_title,
    _pick_archive_file,
    acquire,
    generated_card,
    rank_candidates,
    score_candidate,
    search_scene,
)
from pipeline.sideplot_planner import ScenePlan
from pipeline.sideplot_runner import acquire_assets


def scene(**overrides) -> ScenePlan:
    base = {
        "scene_id": "scene_01",
        "narration": "The signal repeats on 4625 kilohertz.",
        "purpose": "setup",
        "estimated_duration": 3.0,
        "keywords": ("signal",),
        "visual_queries": ("spectrum analyzer display", "oscilloscope waveform"),
        "preferred_asset": "video",
        "allow_image": True,
        "allow_graphic": True,
        "prefer_real_footage": True,
    }
    base.update(overrides)
    return ScenePlan(**base)


def candidate(**overrides) -> AssetCandidate:
    base = {
        "provider": "pexels",
        "media_type": "video",
        "url": "https://cdn.example.com/clip.mp4",
        "title": "spectrum analyzer display on a bench",
        "query": "spectrum analyzer display",
        "height": 1080,
        "width": 608,
        "duration_seconds": 12.0,
        "license": "Pexels License",
    }
    base.update(overrides)
    return AssetCandidate(**base)


class PackageAssetTests(unittest.TestCase):
    """The package path resolves supplied and direct assets under its own rules."""

    def test_remote_asset_cache_retains_rights_and_strips_signed_query(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            package = {
                "assets": [{"id": "visual", "type": "image", "acquisition": "direct_url", "role": "illustrative", "source_url": "https://example.org/visual.png?token=secret", "license": "CC BY", "author": "Artist"}],
                "scenes": [{"visual_asset_id": "visual"}], "sound_design": {},
            }
            calls = []

            def download(url, destination):
                calls.append(url)
                destination.parent.mkdir(parents=True, exist_ok=True)
                Image.new("RGB", (16, 16), "white").save(destination, format="PNG")

            with patch("pipeline.sideplot_runner._download", side_effect=download):
                _, first = acquire_assets(package, root / "run1", cache_dir=root / "cache")
                _, second = acquire_assets(package, root / "run2", cache_dir=root / "cache")
                acquire_assets(package, root / "run3", force=True, cache_dir=root / "cache")
            self.assertEqual(len(calls), 2)
            self.assertEqual(second[0]["license"], "CC BY")
            self.assertEqual(second[0]["author"], "Artist")
            self.assertEqual(second[0]["source_url"], "https://example.org/visual.png")
            self.assertNotIn("secret", str(first + second))

    def test_download_failure_names_asset_instead_of_substituting(self):
        with tempfile.TemporaryDirectory() as temp, patch("pipeline.sideplot_runner._download", side_effect=OSError("HTTP 403")):
            root = Path(temp)
            package = {"assets": [{"id": "required_map", "type": "image", "acquisition": "direct_url", "role": "illustrative", "source_url": "https://example.org/map.jpg", "license": "unknown"}], "scenes": [{"visual_asset_id": "required_map"}], "sound_design": {}}
            with self.assertRaisesRegex(RuntimeError, "required_map.*HTTP 403"):
                acquire_assets(package, root / "run", cache_dir=root / "cache")


class ScoringTests(unittest.TestCase):
    def test_a_matching_clip_beats_an_unrelated_one(self):
        target = scene()
        good = score_candidate(target, candidate())
        bad = score_candidate(target, candidate(title="a woman on a beach", url="https://cdn.example.com/other.mp4"))
        self.assertGreater(good.score, bad.score)
        self.assertEqual(bad.score, _IRRELEVANT_SCORE)

    def test_low_resolution_and_short_clips_are_penalised(self):
        target = scene()
        small = score_candidate(target, candidate(height=360))
        short = score_candidate(target, candidate(duration_seconds=0.4))
        reference = score_candidate(target, candidate())
        self.assertLess(small.score, reference.score)
        self.assertLess(short.score, reference.score)
        self.assertTrue(any("resolution floor" in reason for reason in small.reasons))

    def test_repeat_of_an_earlier_shot_is_penalised(self):
        target = scene()
        first = score_candidate(target, candidate())
        repeat = score_candidate(target, candidate(), seen_titles=["analyzer bench display spectrum"])
        self.assertLess(repeat.score, first.score)

    def test_archival_source_wins_only_when_it_is_on_topic(self):
        target = scene()
        on_topic = score_candidate(
            target, candidate(provider="wikimedia", media_type="image", height=None, width=1600, title="Spectrum analyzer display, noise floor")
        )
        off_topic = score_candidate(
            target, candidate(provider="wikimedia", media_type="image", height=None, width=1600, title="Lake Baikal at sunset")
        )
        self.assertGreater(on_topic.score, off_topic.score)
        self.assertEqual(off_topic.score, _IRRELEVANT_SCORE)

    def test_mood_only_match_cannot_beat_a_subject_match(self):
        mood = score_candidate(
            scene(visual_queries=("spectrum analyzer display", "wide establishing shot")),
            candidate(title="wide establishing shot of a house", query="wide establishing shot"),
        )
        subject = score_candidate(scene(), candidate())
        self.assertGreater(subject.score, mood.score)

    def test_a_still_does_not_win_a_shot_that_needs_motion(self):
        motion_scene = scene(preferred_asset="video")
        still = score_candidate(motion_scene, candidate(media_type="image", url="https://cdn.example.com/still.jpg", height=None, width=1600))
        footage = score_candidate(motion_scene, candidate())
        self.assertGreater(footage.score, still.score)

    def test_oversized_sources_are_penalised(self):
        target = scene()
        big = score_candidate(target, candidate(size_bytes=SideplotProfile().max_asset_bytes + 1))
        self.assertTrue(any("download budget" in reason for reason in big.reasons))

    def test_ranking_keeps_only_the_best_candidates(self):
        ranked = rank_candidates(scene(), [candidate(), candidate(title="nothing relevant here at all")])
        self.assertEqual(len(ranked), 1)
        self.assertGreater(ranked[0].score, 0)


class HelperTests(unittest.TestCase):
    def test_page_title_recovers_a_readable_slug(self):
        self.assertEqual(_page_title("https://www.pexels.com/video/radio-dial-close-up-20064340/"), "radio dial close up")
        self.assertEqual(_page_title(""), "")

    def test_archive_file_choice_prefers_small_usable_derivatives(self):
        files = [
            {"name": "__ia_thumb.jpg", "format": "JPEG Thumb", "size": "1000"},
            {"name": "item.mp4", "format": "h.264", "size": "900000000"},
            {"name": "item.ogv", "format": "Ogg Video", "size": "40000000"},
        ]
        chosen = _pick_archive_file(files, "video")
        self.assertEqual(chosen["name"], "item.ogv")

    def test_generated_card_is_labelled_and_visible(self):
        with tempfile.TemporaryDirectory() as folder:
            path = generated_card(scene(text_overlay="4625 kHz"), Path(folder) / "card.jpg")
        self.assertTrue(path.generated)
        self.assertEqual(path.role, "graphic")
        self.assertEqual(path.license, "created_by_sideplot")
        self.assertIn("generated", path.provenance_note)


class _RecordingProvider:
    """A provider that returns a fixed candidate and counts its calls."""

    name = "pexels"

    def __init__(self, candidates):
        self.candidates = candidates
        self.calls = 0

    def search(self, query, *, media_type="video", limit=6):
        self.calls += 1
        return [item for item in self.candidates if item.media_type == media_type]


class AcquireTests(unittest.TestCase):
    def test_unusable_clips_are_skipped_for_the_next_ranked_one(self):
        good = candidate(title="spectrum analyzer display bench", url="https://cdn.example.com/good.mp4")
        black = candidate(title="spectrum analyzer display dark", url="https://cdn.example.com/black.mp4")
        provider = _RecordingProvider([black, good])
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            with patch("pipeline.sideplot_assets._materialise", side_effect=lambda item, **kwargs: _write(root / f"{item.url.rsplit('/', 1)[-1]}", item.url.endswith("good.mp4"))), patch(
                "pipeline.sideplot_assets._opens_black", side_effect=lambda path, media_type: not path.name.startswith("good")
            ), patch("pipeline.sideplot_assets._probe", return_value={"width": 1080, "height": 1920, "duration_seconds": 9.0}):
                asset = acquire(scene(), [provider], destination=root / "media", cache_dir=root / "cache", asset_id="visual_01")
        self.assertTrue(asset.path.name.startswith("good"), "the black-opening clip must be passed over")
        # One call for the subject query, then a second once that query was
        # exhausted, so the fallback query is allowed to answer.
        self.assertEqual(provider.calls, 2)

    def test_a_scene_with_no_usable_source_raises_with_its_queries(self):
        provider = _RecordingProvider([candidate(title="a woman on a beach")])
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            with self.assertRaises(LookupError) as raised:
                acquire(scene(), [provider], destination=root / "media", cache_dir=root / "cache", asset_id="visual_01")
        self.assertIn("scene_01", str(raised.exception))

    def test_search_budget_bounds_provider_calls(self):
        provider = _RecordingProvider([candidate()])
        with patch("pipeline.sideplot_assets._SEARCH_BUDGET", 2):
            search_scene(scene(visual_queries=("a b", "c d", "e f", "g h")), [provider])
        self.assertLessEqual(provider.calls, 2)


def _write(path: Path, ok: bool) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"video" if ok else b"dark")
    return path


if __name__ == "__main__":
    unittest.main()

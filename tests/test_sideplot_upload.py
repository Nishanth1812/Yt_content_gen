"""Tests for the Sideplot upload packager (Video_N + metadata.txt).

These guard the user-facing contract: an upload folder holds exactly
``master.mp4``, ``cover.jpg`` and ``metadata.txt``; ``metadata.txt`` is
copy-ready (YouTube + Instagram, no handle, fiction disclosure and source
credit preserved); the next ``Video_N`` is reserved without a race; an existing
folder is never overwritten or deleted; and a failed publish cleans up only the
folder it reserved.
"""

from __future__ import annotations

import json
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from pipeline.sideplot_upload import (
    UPLOAD_FILES,
    build_metadata_txt,
    next_video_number,
    publish_upload,
    reserve_upload_dir,
)


def _asset_manifest_payload() -> dict:
    """The shape the runner writes: ``{"assets": [record, ...]}``."""
    return {
        "assets": [
            {
                "id": "visual_01",
                "type": "video",
                "role": "visual",
                "provider": "pexels",
                "source_url": "https://www.pexels.com/video/waves-123/?token=secret",
                "author": "Jane Doe",
                "author_url": "https://www.pexels.com/@jane-doe",
                "license": "Pexels License",
                "path": "media/waves.mp4",
                "sha256": "abc123",
                "width": 1080,
                "height": 1920,
            },
            {
                "id": "archival_audio",
                "type": "audio",
                "role": "authentic_source",
                "provider": "archive",
                "source_url": "https://archive.org/details/recording",
                "author": "Archive Creator",
                "license": "unknown",
                "provenance_note": "Internet Archive recording.",
            },
            {
                "id": "music_bed",
                "type": "audio",
                "role": "music",
                "provider": "generated",
                "source_url": "",
                "author": "",
                "license": "generated_bed",
            },
        ]
    }


def _block(text: str, title: str, next_title: str) -> str:
    """Return one labelled section's body from rendered metadata text."""
    start = text.index(f"{title}\n")
    end = text.index(f"{next_title}\n", start)
    return text[start:end]


def _metadata_payload() -> dict:
    flat = {
        "youtube_title": "The Buzzer",
        "youtube_description": "A signal that never stops.\nA work of fiction.\n#shorts",
        "youtube_tags": ["radio", "signal", "shortwave"],
        "instagram_caption": "4625 kHz. Still broadcasting.",
        "instagram_hashtags": ["#shorts", "#storytime", "#creepystory"],
        "instagram_alt_text": "A shortwave receiver glowing in the dark.",
    }
    return {
        "content_id": "buzzer",
        "topic": "UVB-76",
        "platforms": {"youtube_shorts": flat, "instagram_reels": dict(flat)},
        "research_sources": [
            {"title": "Buzzer reference", "url": "https://example.com/buzzer", "note": "archive"},
        ],
        "cover": "cover.jpg",
    }


def _make_run_dir(
    root: Path, metadata: dict | None = None, *, manifest: dict | None = None
) -> Path:
    run = root / "run"
    run.mkdir(parents=True)
    (run / "master.mp4").write_bytes(b"fake-mp4-bytes")
    (run / "cover.jpg").write_bytes(b"fake-jpg-bytes")
    payload = _metadata_payload() if metadata is None else metadata
    (run / "metadata.json").write_text(json.dumps(payload), encoding="utf-8")
    if manifest is not None:
        (run / "asset_manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    _write_passing_qa_report(run)
    return run


def _write_passing_qa_report(run: Path) -> None:
    """Admission fixture: a finished READY build with a passing QA report bound to master.mp4 and every shipped file."""
    import hashlib

    from pipeline.qa.admission import file_record
    from pipeline.qa.gates import GateResult, QaReport, Status

    master = run / "master.mp4"
    digest = hashlib.sha256(master.read_bytes()).hexdigest()
    evidence = {"video_path": str(master), "sha256": digest}
    deliverables = {
        name: file_record(run / name)
        for name in ("master.mp4", "cover.jpg", "metadata.json", "asset_manifest.json")
        if (run / name).is_file()
    }
    QaReport(
        "fixture-run", "sideplot",
        [GateResult("deliverables", Status.PASS, "fixture deliverables", {"deliverables": deliverables}, False),
         GateResult("production", Status.PASS, "fixture QA passed", evidence, False),
         GateResult("content", Status.PASS, "fixture content passed", evidence, False),
         GateResult("claims", Status.PASS, "fixture claims passed", {}, False),
         GateResult("story_timing", Status.PASS, "fixture opening timing passed", {}, False)],
        "2026-12-02T00:00:00+00:00",
    ).write(run / "qa_report.json")
    (run / "build_report.json").write_text(json.dumps({"status": "READY_FOR_REVIEW"}), encoding="utf-8")


class MetadataTextTests(unittest.TestCase):
    def test_contains_copy_ready_youtube_and_instagram_fields(self):
        text = build_metadata_txt(_metadata_payload())
        self.assertIn("YOUTUBE SHORTS", text)
        self.assertIn("TITLE\n", text)
        self.assertIn("The Buzzer", text)
        self.assertIn("radio, signal, shortwave", text)
        self.assertIn("INSTAGRAM REELS", text)
        self.assertIn("4625 kHz. Still broadcasting.", text)
        self.assertIn("#shorts #storytime #creepystory", text)
        self.assertIn("A shortwave receiver glowing in the dark.", text)

    def test_no_channel_handle_is_written(self):
        text = build_metadata_txt(_metadata_payload())
        self.assertNotIn("@sideplot", text.lower())
        self.assertNotIn("@", text)

    def test_fiction_disclosure_is_preserved(self):
        text = build_metadata_txt(_metadata_payload())
        self.assertIn("A work of fiction.", text)

    def test_generated_platform_ctas_reach_metadata_txt_without_a_handle(self):
        from pipeline.sideplot_planner import ScenePlan, _metadata

        scenes = [
            ScenePlan(
                scene_id="scene_01",
                narration="A strange signal kept broadcasting at midnight.",
                purpose="hook",
                estimated_duration=2.0,
            ),
            ScenePlan(
                scene_id="scene_02",
                narration="Would you have listened?",
                purpose="payoff",
                estimated_duration=2.0,
            ),
        ]
        text = build_metadata_txt(_metadata("the strange signal", scenes, ()))
        description = _block(text, "DESCRIPTION", "TAGS")
        caption = _block(text, "CAPTION", "HASHTAGS")
        self.assertIn("Subscribe for more Sideplot stories.", description)
        self.assertIn("Follow for more Sideplot stories.", caption)
        self.assertIn("A work of fiction.", description)
        self.assertIn("A work of fiction.", caption)
        self.assertNotIn("@", text)

    def test_source_rights_credit_is_preserved(self):
        text = build_metadata_txt(_metadata_payload())
        self.assertIn("SOURCE / RIGHTS CREDIT", text)
        self.assertIn("Buzzer reference", text)
        self.assertIn("https://example.com/buzzer", text)
        self.assertIn("archive", text)

    def test_omits_credit_section_when_no_sources(self):
        payload = _metadata_payload()
        payload["research_sources"] = []
        text = build_metadata_txt(payload)
        self.assertNotIn("SOURCE / RIGHTS CREDIT", text)

    def test_accepts_flat_mapping_without_platforms(self):
        flat = _metadata_payload()["platforms"]["youtube_shorts"]
        text = build_metadata_txt(flat)
        self.assertIn("The Buzzer", text)
        self.assertIn("INSTAGRAM REELS", text)

    def test_asset_manifest_credits_reach_each_platform_copy(self):
        assets = _asset_manifest_payload()["assets"]
        text = build_metadata_txt(_metadata_payload(), assets=assets)
        description = _block(text, "DESCRIPTION", "TAGS")
        caption = _block(text, "CAPTION", "HASHTAGS")

        for block in (description, caption):
            self.assertIn("Credits:", block)
            self.assertIn("visual_01 (video, visual)", block)
            self.assertIn("Jane Doe", block)
            self.assertIn("Pexels License", block)
            self.assertIn("https://www.pexels.com/video/waves-123/", block)
            self.assertIn("archival_audio (audio, authentic_source)", block)
            self.assertIn("Archive Creator", block)
            self.assertIn("Internet Archive recording.", block)
            self.assertIn("https://archive.org/details/recording", block)

    def test_asset_manifest_credits_deduplicate(self):
        assets = _asset_manifest_payload()["assets"]
        reused = dict(assets[0])
        reused["id"] = "visual_01_reuse"
        text = build_metadata_txt(_metadata_payload(), assets=assets + [reused])
        description = _block(text, "DESCRIPTION", "TAGS")
        self.assertEqual(description.count("Jane Doe"), 1)

    def test_unknown_or_missing_license_is_not_invented_or_leaked(self):
        assets = [
            {"id": "a", "type": "video", "role": "visual", "license": "unknown", "source_url": "https://example.com/a.mp4"},
            {"id": "b", "type": "audio", "role": "music", "license": "   ", "source_url": "https://example.com/b.mp3"},
        ]
        text = build_metadata_txt(_metadata_payload(), assets=assets)
        description = _block(text, "DESCRIPTION", "TAGS")
        caption = _block(text, "CAPTION", "HASHTAGS")
        for block in (description, caption):
            self.assertNotIn("verify rights", block)
            self.assertNotIn("license unknown", block.lower())
            self.assertIn("https://example.com/a.mp4", block)
        self.assertNotIn("Pexels License", description)

    def test_internal_verification_wording_never_reaches_metadata_txt(self):
        payload = _metadata_payload()
        payload["platforms"]["youtube_shorts"]["youtube_description"] += "\nLicense unknown - verify rights before publishing"
        assets = [{"id": "x", "license": "unknown"}, {"id": "y", "license": "", "author": "Ann"}]
        text = build_metadata_txt(payload, assets=assets)
        for needle in ("verify rights", "license unknown", "unverified"):
            self.assertNotIn(needle, text.lower())

    def test_generated_and_operator_assets_are_not_credited(self):
        assets = [
            {"id": "bed", "type": "audio", "role": "music", "license": "generated_bed"},
            {"id": "sfx", "type": "audio", "role": "sfx", "license": "generated_sfx"},
            {"id": "local", "type": "video", "role": "visual", "license": "local_library"},
            {"id": "operator", "type": "image", "role": "illustrative", "license": "supplied_by_operator"},
            {"id": "card", "type": "image", "role": "graphic", "license": "created_by_sideplot", "author": "Sideplot"},
        ]
        text = build_metadata_txt(_metadata_payload(), assets=assets)
        self.assertNotIn("Credits:", text)
        self.assertNotIn("bed (audio, music)", text)

    def test_unsafe_asset_urls_are_not_printed(self):
        assets = [
            {
                "id": "visual",
                "type": "video",
                "role": "visual",
                "license": "CC BY",
                "author": "Artist",
                "source_url": "https://user:secret@example.com/clip.mp4?token=abc",
            },
            {
                "id": "other",
                "type": "video",
                "role": "visual",
                "license": "CC BY",
                "source_url": "javascript:alert(1)",
            },
        ]
        text = build_metadata_txt(_metadata_payload(), assets=assets)
        self.assertNotIn("secret", text)
        self.assertNotIn("token=abc", text)
        self.assertNotIn("javascript:", text)

    def test_platform_copy_stays_separate_with_credits(self):
        payload = _metadata_payload()
        payload["platforms"] = {
            "youtube_shorts": {
                "youtube_title": "YouTube title",
                "youtube_description": "YouTube-only copy.",
                "youtube_tags": ["radio"],
            },
            "instagram_reels": {
                "instagram_caption": "Instagram-only copy.",
                "instagram_hashtags": ["#storytime"],
                "instagram_alt_text": "A radio receiver.",
            },
        }
        text = build_metadata_txt(payload, assets=_asset_manifest_payload()["assets"])
        description = _block(text, "DESCRIPTION", "TAGS")
        caption = _block(text, "CAPTION", "HASHTAGS")
        self.assertIn("YouTube-only copy.", description)
        self.assertNotIn("Instagram-only copy.", description)
        self.assertIn("Instagram-only copy.", caption)
        self.assertNotIn("YouTube-only copy.", caption)
        self.assertIn("Jane Doe", description)
        self.assertIn("Jane Doe", caption)

    def test_flat_mapping_without_platform_copy_keeps_asset_credits(self):
        text = build_metadata_txt(
            {"content_id": "buzzer"},
            assets=_asset_manifest_payload()["assets"],
        )
        self.assertIn("SOURCE / RIGHTS CREDIT", text)
        self.assertIn("Jane Doe", text)
        self.assertNotIn("verify rights", text)


    def test_instagram_220_applies_to_authored_copy_not_to_rights_credits(self):
        from pipeline.sideplot_planner import ScenePlan, _metadata

        scenes = [
            ScenePlan(
                scene_id="scene_01",
                narration="A strange signal kept broadcasting at midnight, then a voice answered from inside the receiver.",
                purpose="hook",
                estimated_duration=2.0,
            )
        ]
        authored = _metadata("the strange signal", scenes, (), fiction=True)
        caption = authored["instagram_caption"]
        self.assertLessEqual(len(caption), 220)
        self.assertIn("A work of fiction.", caption)

        # Rights credits are deliberately exempt from the 220-character copy
        # guidance: a long, verifiable URL must survive into the caption rather
        # than being clipped at the limit.
        long_url = "https://example.com/" + ("a" * 240) + ".jpg"
        assets = [
            {
                "id": "visual_01",
                "type": "image",
                "role": "illustrative",
                "license": "CC BY 4.0",
                "author": "Jane Doe",
                "source_url": long_url,
            }
        ]
        payload = {"platforms": {"instagram_reels": authored, "youtube_shorts": authored}}
        text = build_metadata_txt(payload, assets=assets)
        caption_block = _block(text, "CAPTION", "HASHTAGS")
        self.assertIn(long_url, caption_block)
        self.assertIn("Jane Doe", caption_block)
        self.assertIn("CC BY 4.0", caption_block)
        self.assertIn("Visuals are illustrative.", caption_block)
        self.assertEqual(caption_block.count("A work of fiction."), 1)


class NextNumberTests(unittest.TestCase):
    def test_empty_root_starts_at_one(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(next_video_number(Path(tmp)), 1)

    def test_next_is_above_every_existing_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "Video_1").mkdir()
            (root / "Video_3").mkdir()
            self.assertEqual(next_video_number(root), 4)

    def test_ignores_unrelated_names_and_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "Video_2").mkdir()
            (root / "Old_Video_9").mkdir()
            (root / "Video_notanumber").mkdir()
            (root / "Video_7").write_text("a file, not a folder")
            self.assertEqual(next_video_number(root), 3)


class ReserveTests(unittest.TestCase):
    def test_reserve_skips_existing_numbers(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "Video_1").mkdir()
            reserved = reserve_upload_dir(root)
            self.assertEqual(reserved.name, "Video_2")
            self.assertTrue(reserved.is_dir())


class PublishTests(unittest.TestCase):
    def test_publish_copies_exactly_three_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            run = _make_run_dir(root)
            upload = publish_upload(run, root / "Videos")
            self.assertEqual(upload.name, "Video_1")
            self.assertEqual(sorted(p.name for p in upload.iterdir()), sorted(UPLOAD_FILES))
            self.assertEqual((upload / "master.mp4").read_bytes(), b"fake-mp4-bytes")
            self.assertEqual((upload / "cover.jpg").read_bytes(), b"fake-jpg-bytes")
            self.assertIn("The Buzzer", (upload / "metadata.txt").read_text(encoding="utf-8"))

    def test_existing_video_is_never_overwritten_or_deleted(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            videos = root / "Videos"
            existing = videos / "Video_1"
            existing.mkdir(parents=True)
            (existing / "master.mp4").write_bytes(b"user-master")
            (existing / "keep.txt").write_text("user data", encoding="utf-8")
            run = _make_run_dir(root)
            upload = publish_upload(run, videos)
            self.assertEqual(upload.name, "Video_2")
            # The existing folder is untouched.
            self.assertEqual((existing / "master.mp4").read_bytes(), b"user-master")
            self.assertEqual((existing / "keep.txt").read_text(encoding="utf-8"), "user data")

    def test_failure_during_copy_removes_only_the_reserved_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            videos = root / "Videos"
            existing = videos / "Video_1"
            existing.mkdir(parents=True)
            (existing / "master.mp4").write_bytes(b"user-master")
            run = _make_run_dir(root)

            real_copy = __import__("shutil").copy2
            calls = {"n": 0}

            def flaky_copy(src, dst):
                calls["n"] += 1
                if calls["n"] == 2:  # fail on the cover copy, after the folder is reserved
                    raise OSError("disk full")
                return real_copy(src, dst)

            with patch("pipeline.sideplot_upload.shutil.copy2", side_effect=flaky_copy):
                with self.assertRaises(OSError):
                    publish_upload(run, videos)

            # No partial Video_2 was left behind, and the user's Video_1 is intact.
            self.assertEqual(sorted(p.name for p in videos.iterdir()), ["Video_1"])
            self.assertEqual((existing / "master.mp4").read_bytes(), b"user-master")

    def test_missing_master_raises_before_reserving(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            videos = root / "Videos"
            run = root / "run"
            run.mkdir()
            (run / "cover.jpg").write_bytes(b"jpg")
            (run / "metadata.json").write_text(json.dumps(_metadata_payload()), encoding="utf-8")
            with self.assertRaises(FileNotFoundError):
                publish_upload(run, videos)
            self.assertFalse(videos.exists())

    def test_invalid_metadata_raises_before_reserving(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            videos = root / "Videos"
            run = _make_run_dir(root)
            (run / "metadata.json").write_text("{not json", encoding="utf-8")
            _write_passing_qa_report(run)  # the bad file is what QA saw, so the parse error is what fires
            with self.assertRaises(json.JSONDecodeError):
                publish_upload(run, videos)
            self.assertFalse(videos.exists())

    def test_publish_reads_asset_manifest_credits(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            run = _make_run_dir(root, manifest=_asset_manifest_payload())
            upload = publish_upload(run, root / "Videos")
            text = (upload / "metadata.txt").read_text(encoding="utf-8")
            description = _block(text, "DESCRIPTION", "TAGS")
            caption = _block(text, "CAPTION", "HASHTAGS")
            self.assertIn("Jane Doe", description)
            self.assertIn("Pexels License", description)
            self.assertNotIn("verify rights", caption)
            self.assertIn("Buzzer reference", text)

    def test_publish_without_asset_manifest_is_backward_compatible(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            run = _make_run_dir(root)  # no asset_manifest.json
            upload = publish_upload(run, root / "Videos")
            text = (upload / "metadata.txt").read_text(encoding="utf-8")
            self.assertIn("Buzzer reference", text)
            self.assertIn("SOURCE / RIGHTS CREDIT", text)
            self.assertNotIn("Credits:", text)
            self.assertNotIn("Jane Doe", text)

    def test_malformed_asset_manifest_raises_before_reserving(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            videos = root / "Videos"
            run = _make_run_dir(root)
            (run / "asset_manifest.json").write_text("{not json", encoding="utf-8")
            _write_passing_qa_report(run)  # the bad file is what QA saw, so the parse error is what fires
            with self.assertRaises(ValueError):
                publish_upload(run, videos)
            self.assertFalse(videos.exists())

    def test_two_concurrent_publishes_get_distinct_folders(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            videos = root / "Videos"
            run = _make_run_dir(root)
            results: list[Path] = []
            errors: list[BaseException] = []

            def worker():
                try:
                    results.append(publish_upload(run, videos))
                except BaseException as error:  # pragma: no cover - surfaced below
                    errors.append(error)

            threads = [threading.Thread(target=worker) for _ in range(2)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()

            self.assertEqual(errors, [])
            self.assertEqual(len(results), 2)
            self.assertEqual(len({path.name for path in results}), 2, "folders must be distinct")
            for path in results:
                self.assertEqual(sorted(p.name for p in path.iterdir()), sorted(UPLOAD_FILES))


class CliPublishTests(unittest.TestCase):
    """The ``--publish`` flag wires the packager into a real CLI run."""

    def test_publish_flag_writes_an_upload_folder(self):
        from pipeline import sideplot as cli

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            run = _make_run_dir(root)
            videos = root / "Videos"
            result = SimpleNamespace(
                output_dir=run,
                package_path=root / "package.json",
                workspace=run,
                research={"warnings": []},
                plan=SimpleNamespace(metadata={}, topic="UVB-76"),
            )
            argv = [
                "--lane",
                "noir",
                "--script",
                str(root / "script.txt"),
                "--publish",
                "--videos-root",
                str(videos),
            ]
            with patch.object(cli, "refresh_planning_report", return_value={"withCurves": 6, "requested": 8}), patch.object(
                cli, "build_from_script", return_value=result), patch.object(
                cli, "planning_cues", return_value=SimpleNamespace(guidance="")
            ):
                code = cli.main(argv)

            self.assertEqual(code, 0)
            upload = videos / "Video_1"
            self.assertTrue(upload.is_dir())
            self.assertEqual(sorted(p.name for p in upload.iterdir()), sorted(UPLOAD_FILES))


class MetadataEligibilityTests(unittest.TestCase):
    """Packaging filters reach tags and discloses only evidenced material."""

    def _payload_with_copy(self, description: str, caption: str) -> dict:
        payload = _metadata_payload()
        flat = payload["platforms"]["youtube_shorts"]
        flat["youtube_description"] = description
        flat["instagram_caption"] = caption
        payload["platforms"]["instagram_reels"] = dict(flat)
        return payload

    def test_reach_tags_are_filtered_from_both_platforms(self):
        payload = _metadata_payload()
        flat = payload["platforms"]["youtube_shorts"]
        flat["youtube_tags"] = ["radio", "true story", "viral", "for you", "shortwave"]
        flat["instagram_hashtags"] = [
            "#shorts", "#Viral", "#FYP", "#TrueStory", "#ForYouPage", "#storytime"
        ]
        payload["platforms"]["instagram_reels"] = dict(flat)

        text = build_metadata_txt(payload)
        youtube_tags = _block(text, "TAGS", "INSTAGRAM REELS").lower()
        self.assertIn("radio", youtube_tags)
        self.assertIn("shortwave", youtube_tags)
        for bait in ("true story", "viral", "for you"):
            self.assertNotIn(bait, youtube_tags)

        ig_tags = _block(text, "HASHTAGS", "ALT TEXT").lower()
        self.assertIn("#shorts", ig_tags)
        self.assertIn("#storytime", ig_tags)
        for bait in ("#viral", "#fyp", "#truestory", "#foryoupage"):
            self.assertNotIn(bait, ig_tags)

    def test_declared_fiction_adds_disclosure_to_both_platforms_without_a_handle(self):
        payload = self._payload_with_copy("A signal that never stops.", "4625 kHz. Still broadcasting.")
        payload["fiction"] = True
        text = build_metadata_txt(payload)
        for block in (_block(text, "DESCRIPTION", "TAGS"), _block(text, "CAPTION", "HASHTAGS")):
            self.assertIn("A work of fiction.", block)
        self.assertNotIn("@", text)

    def test_declared_factual_never_gains_a_fiction_label(self):
        payload = self._payload_with_copy("A signal that never stops.", "4625 kHz. Still broadcasting.")
        payload["fiction"] = False
        text = build_metadata_txt(payload)
        self.assertNotIn("A work of fiction.", text)

    def test_existing_disclosure_is_preserved_verbatim_and_not_duplicated(self):
        payload = _metadata_payload()  # its description already has the disclosure
        payload["fiction"] = True
        text = build_metadata_txt(payload)
        description = _block(text, "DESCRIPTION", "TAGS")
        self.assertEqual(description.count("A work of fiction."), 1)

    def test_illustrative_disclosure_requires_manifest_evidence(self):
        payload = _metadata_payload()
        # A spooky topic alone is not evidence that the footage is illustrative.
        text = build_metadata_txt(payload)
        self.assertNotIn("Visuals are illustrative.", text)
        # Nor is a manifest of authentic, generated and music assets.
        text = build_metadata_txt(payload, assets=_asset_manifest_payload()["assets"])
        self.assertNotIn("Visuals are illustrative.", text)

    def test_illustrative_asset_adds_disclosure_to_both_platforms_once(self):
        payload = _metadata_payload()
        assets = [
            {
                "id": "stock",
                "type": "video",
                "role": "illustrative",
                "license": "Pexels License",
                "author": "Jane Doe",
                "source_url": "https://example.com/clip",
            }
        ]
        text = build_metadata_txt(payload, assets=assets)
        for block in (_block(text, "DESCRIPTION", "TAGS"), _block(text, "CAPTION", "HASHTAGS")):
            self.assertEqual(block.count("Visuals are illustrative."), 1)
            self.assertIn("Jane Doe", block)  # credits still travel with the copy

    def test_illustrative_provenance_note_also_establishes_disclosure(self):
        payload = _metadata_payload()
        assets = [
            {
                "id": "archive_reel",
                "type": "video",
                "role": "visual",
                "license": "unknown",
                "provenance_note": "Reconstructed archival footage.",
                "source_url": "https://example.com/reel",
            }
        ]
        text = build_metadata_txt(payload, assets=assets)
        self.assertIn("Visuals are illustrative.", _block(text, "DESCRIPTION", "TAGS"))

    def test_existing_illustrative_disclosure_is_not_duplicated(self):
        payload = _metadata_payload()
        flat = payload["platforms"]["youtube_shorts"]
        flat["youtube_description"] = "A scene.\n\nVisuals are illustrative."
        payload["platforms"]["instagram_reels"] = dict(flat)
        assets = [{"id": "stock", "type": "image", "role": "illustrative", "license": "Pexels License"}]
        text = build_metadata_txt(payload, assets=assets)
        self.assertEqual(_block(text, "DESCRIPTION", "TAGS").count("Visuals are illustrative."), 1)


if __name__ == "__main__":
    unittest.main()

def test_default_export_root(tmp_path, monkeypatch):
    monkeypatch.setenv('YT_OUTPUT_ROOT', str(tmp_path / 'exports'))
    run = _make_run_dir(tmp_path)
    assert publish_upload(run) == tmp_path / 'exports' / 'Sideplot' / 'Video_1'


class DeliverableBindingTests(unittest.TestCase):
    """Every file the upload copies or builds from is bound to QA evidence and re-checked at publish."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def _run(self, name: str) -> Path:
        return _make_run_dir(self.root / name, manifest=_asset_manifest_payload())

    def test_tampered_cover_is_refused_and_no_folder_is_left(self):
        from pipeline.qa.gates import PublishBlocked
        run = self._run("cover")
        (run / "cover.jpg").write_bytes(b"swapped cover")
        videos = self.root / "cover-videos"
        with self.assertRaises(PublishBlocked):
            publish_upload(run, videos)
        self.assertFalse(videos.exists() and any(videos.iterdir()))

    def test_tampered_metadata_source_is_refused(self):
        from pipeline.qa.gates import PublishBlocked
        run = self._run("metadata")
        (run / "metadata.json").write_text(json.dumps(_metadata_payload()).replace("UVB-76", "edited"), encoding="utf-8")
        with self.assertRaises(PublishBlocked):
            publish_upload(run, self.root / "metadata-videos")

    def test_tampered_asset_manifest_is_refused(self):
        from pipeline.qa.gates import PublishBlocked
        run = self._run("assets")
        (run / "asset_manifest.json").write_text(json.dumps({"assets": []}), encoding="utf-8")
        with self.assertRaises(PublishBlocked):
            publish_upload(run, self.root / "asset-videos")

    def test_deleted_asset_manifest_with_recorded_evidence_is_refused(self):
        from pipeline.qa.gates import PublishBlocked
        run = self._run("deleted-assets")
        (run / "asset_manifest.json").unlink()
        with self.assertRaises(PublishBlocked):
            publish_upload(run, self.root / "deleted-videos")

    def test_cover_swapped_during_copy_is_refused_and_no_folder_is_left(self):
        import shutil as real_shutil
        from pipeline.qa.gates import PublishBlocked
        run = self._run("copy-race")
        videos = self.root / "copy-race-videos"
        real_copy2 = real_shutil.copy2

        def copy_then_swap(src, dst, *args, **kwargs):
            result = real_copy2(src, dst, *args, **kwargs)
            if Path(dst).name == "cover.jpg":
                Path(dst).write_bytes(b"swapped after QA check")
            return result

        with patch("pipeline.sideplot_upload.shutil.copy2", side_effect=copy_then_swap):
            with self.assertRaisesRegex(PublishBlocked, "cover.jpg changed while it was copied"):
                publish_upload(run, videos)
        self.assertFalse(videos.exists() and any(videos.iterdir()))

    def test_unchanged_run_publishes_with_all_deliverables_bound(self):
        run = self._run("clean")
        upload = publish_upload(run, self.root / "clean-videos")
        self.assertEqual(sorted(p.name for p in upload.iterdir()), ["cover.jpg", "master.mp4", "metadata.txt"])

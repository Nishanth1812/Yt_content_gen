"""Tests for the Sideplot YouTube schedule tool.

Every test is offline: the YouTube service is faked/mocked, the token file is a
temp path, and no network, upload, schedule or payment call is ever made.
These guard the safety contract: dry run by default, QA evidence required,
correct brand channel verified before upload, fail-closed state handling, no
blind retry, no duplicate upload.
"""

from __future__ import annotations

import gc
import json
import os
import unittest
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from backend import sideplot_youtube_schedule as sched
from backend.sideplot_youtube_schedule import (
    ScheduleError,
    UploadUncertainError,
    check_qa_evidence,
    format_publish_at,
    parse_metadata_txt,
    parse_publish_at,
    parse_tags,
    schedule_video,
    validate_youtube_metadata,
)

NOW = datetime(2026, 11, 14, 12, 0, 0, tzinfo=timezone.utc)
FUTURE = "2027-06-01T18:30:00+05:30"  # 2027-06-01T13:00:00Z
FUTURE_Z = "2027-06-01T13:00:00Z"
PAST = "2020-06-01T13:00:00Z"

METADATA_A = """YOUTUBE SHORTS

TITLE
My Security Camera Recorded Me 3 Minutes in the Future

DESCRIPTION
My bedroom camera recorded someone entering the room. Then I checked the timestamp.

Visuals are illustrative. Pexels License: https://www.pexels.com/license/
Pexels: "Moody corridor" - Jane Doe - CC0: https://www.pexels.com/video/12345/

A work of fiction.

#Shorts #HorrorStories

TAGS
shorts, Sideplot, horror stories, security camera horror

INSTAGRAM REELS

CAPTION
Alt caption

ALT TEXT
alt text here
"""

METADATA_UNDERLINED = """YOUTUBE SHORTS
==============

TITLE
=====
Underlined Title

DESCRIPTION
===========
Underlined description body.

A work of fiction.

TAGS
====
shorts, fiction

INSTAGRAM REELS
===============

CAPTION
=======
caption
"""

METADATA_B = """YOUTUBE TITLE
Does Antimatter Fall Up? CERN Found Out #Shorts

YOUTUBE DESCRIPTION
Could antimatter fall up? CERN's ALPHA experiment found it falls down.

Sources: https://home.cern/alpha

#CERN #Shorts

YOUTUBE TAGS
CERN, antimatter, sideplot

INSTAGRAM CAPTION
caption here
"""


def _write_work_report(path: Path, **overrides) -> Path:
    report = {
        "status": "READY_FOR_REVIEW",
        "qa": "passed",
        "warnings": [],
        "stage_seconds": {},
    }
    report.update(overrides)
    path.write_text(json.dumps(report), encoding="utf-8")
    return path


def _make_video_folder(root: Path, name: str = "Video_99", *, metadata: str | None = None,
                       master_bytes: bytes = b"\x00" * 2048, cover: bool = True) -> Path:
    folder = root / name
    folder.mkdir()
    (folder / "master.mp4").write_bytes(master_bytes)
    if cover:
        (folder / "cover.jpg").write_bytes(b"\xff\xd8\xff\xe0" + b"\x00" * 256)
    (folder / "metadata.txt").write_text(metadata if metadata is not None else METADATA_A, encoding="utf-8")
    return folder


class FakeMediaFileUpload:
    """Stand-in that never opens the file (real one pins master.mp4 open)."""

    def __init__(self, filename, chunksize=-1, resumable=False, mimetype=None):
        self.filename = filename
        self.mimetype = mimetype


class _FakeRequest:
    def __init__(self, result=None, exc: Exception | None = None):
        self._result = result
        self._exc = exc

    def execute(self):
        if self._exc is not None:
            raise self._exc
        return self._result


class _FakeInsertRequest:
    def __init__(self, response, exc: Exception | None = None):
        self._response = response
        self._exc = exc

    def next_chunk(self):
        if self._exc is not None:
            raise self._exc
        return None, self._response


class FakeVideos:
    def __init__(self, service: "FakeYouTube"):
        self.service = service
        self.insert_calls = 0
        self.last_body = None

    def insert(self, part, body, media_body, notifySubscribers):
        self.insert_calls += 1
        self.last_body = body
        service = self.service
        if service.insert_exc is not None:
            return _FakeInsertRequest(None, service.insert_exc)
        return _FakeInsertRequest(service.insert_response)


class FakeChannels:
    def __init__(self, service: "FakeYouTube"):
        self.service = service

    def list(self, part, mine):
        assert mine is True
        if self.service.channel_exc is not None:
            return _FakeRequest(exc=self.service.channel_exc)
        return _FakeRequest(
            {
                "items": [
                    {
                        "id": self.service.channel_id,
                        "snippet": {"title": self.service.channel_title},
                    }
                ]
            }
        )


class FakeThumbnails:
    def __init__(self, service: "FakeYouTube"):
        self.service = service
        self.set_calls = 0

    def set(self, videoId, media_body):
        self.set_calls += 1
        if self.service.thumbnail_exc is not None:
            return _FakeRequest(exc=self.service.thumbnail_exc)
        return _FakeRequest({"default": {"url": "https://example/thumb.jpg"}})


class FakeYouTube:
    """Offline stand-in for the YouTube Data API service."""

    def __init__(self, *, channel_title="Sideplot", channel_id="UC-sideplot",
                 channel_exc=None, insert_response=None, insert_exc=None,
                 thumbnail_exc=None):
        self.channel_title = channel_title
        self.channel_id = channel_id
        self.channel_exc = channel_exc
        self.insert_response = (
            insert_response
            if insert_response is not None
            else {
                "id": "VID123abc",
                "status": {"privacyStatus": "private", "publishAt": "2027-06-01T13:00:00Z"},
            }
        )
        self.insert_exc = insert_exc
        self.thumbnail_exc = thumbnail_exc
        self._videos = FakeVideos(self)
        self._channels = FakeChannels(self)
        self._thumbnails = FakeThumbnails(self)

    def channels(self):
        return self._channels

    def videos(self):
        return self._videos

    def thumbnails(self):
        return self._thumbnails


def _state_record(state_file: Path, folder: Path) -> dict | None:
    if not state_file.exists():
        return None
    state = json.loads(state_file.read_text(encoding="utf-8"))
    return state["videos"].get(str(folder.resolve()))


class PublishAtParsingTests(unittest.TestCase):
    def test_requires_explicit_offset(self):
        with self.assertRaises(ScheduleError):
            parse_publish_at("2027-06-01T18:30:00", now=NOW)

    def test_rejects_past(self):
        with self.assertRaises(ScheduleError):
            parse_publish_at(PAST, now=NOW)

    def test_accepts_offset_and_z_as_same_instant(self):
        offset = parse_publish_at(FUTURE, now=NOW)
        zulu = parse_publish_at(FUTURE_Z, now=NOW)
        self.assertEqual(offset, zulu)
        self.assertEqual(offset.tzinfo, timezone.utc)

    def test_rejects_garbage(self):
        with self.assertRaises(ScheduleError):
            parse_publish_at("next Friday", now=NOW)

    def test_rfc3339_format_is_utc_z(self):
        self.assertEqual(format_publish_at(parse_publish_at(FUTURE, now=NOW)), FUTURE_Z)


class MetadataParsingTests(unittest.TestCase):
    def test_format_a_bare_keys(self):
        fields = parse_metadata_txt(METADATA_A)
        self.assertEqual(
            fields["title"], "My Security Camera Recorded Me 3 Minutes in the Future"
        )
        self.assertIn("A work of fiction.", fields["description"])
        self.assertIn("Pexels", fields["description"])  # rights disclosure preserved
        self.assertNotIn("INSTAGRAM", fields["description"])

    def test_format_with_underline_rows(self):
        fields = parse_metadata_txt(METADATA_UNDERLINED)
        self.assertEqual(fields["title"], "Underlined Title")
        self.assertIn("Underlined description body.", fields["description"])

    def test_format_b_flat_youtube_keys(self):
        fields = parse_metadata_txt(METADATA_B)
        self.assertEqual(fields["title"], "Does Antimatter Fall Up? CERN Found Out #Shorts")
        self.assertIn("ALPHA", fields["description"])
        self.assertIn("CERN, antimatter, sideplot", fields["tags"])

    def test_allcaps_lines_inside_description_are_not_sections(self):
        text = METADATA_A.replace(
            "A work of fiction.",
            "SOURCES AND RIGHTS\nPexels License: https://www.pexels.com/license/\n\nA work of fiction.",
        )
        fields = parse_metadata_txt(text)
        self.assertIn("SOURCES AND RIGHTS", fields["description"])

    def test_missing_youtube_fields_raise(self):
        with self.assertRaises(ScheduleError):
            parse_metadata_txt("INSTAGRAM REELS\n\nCAPTION\nhello\n")

    def test_tags_deduped_case_insensitively(self):
        self.assertEqual(parse_tags("Shorts, shorts, Beta, ALPHA, alpha "), ["Shorts", "Beta", "ALPHA"])


class MetadataConstraintTests(unittest.TestCase):
    def _fields(self, title, description, tags):
        return {"title": title, "description": description, "tags": tags}

    def test_valid_metadata_passes(self):
        result = validate_youtube_metadata(self._fields("Title", "Desc", "a, b"))
        self.assertEqual(result["tags"], ["a", "b"])

    def test_title_over_100_chars_rejected(self):
        with self.assertRaises(ScheduleError):
            validate_youtube_metadata(self._fields("x" * 101, "Desc", ""))

    def test_description_over_5000_chars_rejected_not_truncated(self):
        with self.assertRaises(ScheduleError) as ctx:
            validate_youtube_metadata(self._fields("Title", "x" * 5001, ""))
        self.assertIn("verbatim", str(ctx.exception))

    def test_tags_over_500_chars_rejected(self):
        tags = ", ".join(f"tag{i:03d}" for i in range(100))  # well over 500 chars
        with self.assertRaises(ScheduleError):
            validate_youtube_metadata(self._fields("Title", "Desc", tags))

    def test_description_verbatim(self):
        description = "Body.\n\nA work of fiction.\n\nhttps://example.com/credit"
        result = validate_youtube_metadata(self._fields("Title", description, ""))
        self.assertEqual(result["description"], description)


class QaEvidenceTests(unittest.TestCase):
    def test_build_report_shape_passes(self):
        self.assertTrue(check_qa_evidence({"status": "READY_FOR_REVIEW", "qa": "passed"}))

    def test_qa_report_shape_passes(self):
        self.assertTrue(
            check_qa_evidence(
                {
                    "status": "READY_FOR_REVIEW",
                    "errors": [],
                    "summary": {"status": "PASS"},
                }
            )
        )

    def test_brief_runner_shape_passes(self):
        self.assertTrue(check_qa_evidence({"passed": True}))

    def test_failed_qa_status_rejected(self):
        with self.assertRaises(ScheduleError):
            check_qa_evidence({"status": "FAILED_QA", "summary": {"status": "FAIL"}, "errors": ["clipping"]})

    def test_recorded_errors_rejected_even_with_pass_flag(self):
        with self.assertRaises(ScheduleError):
            check_qa_evidence({"passed": True, "errors": ["black frames detected"]})

    def test_no_positive_signal_rejected(self):
        with self.assertRaises(ScheduleError):
            check_qa_evidence({"status": "READY_FOR_REVIEW"})

    def test_failed_stage_rejected(self):
        with self.assertRaises(ScheduleError):
            check_qa_evidence({"qa": "passed", "failed_stage": "render"})


class ScheduleFlowTests(unittest.TestCase):
    def setUp(self):
        patcher = patch("googleapiclient.http.MediaFileUpload", FakeMediaFileUpload)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.tmp = TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.folder = _make_video_folder(self.root)
        self.qa = _write_work_report(self.root / "build_report.json")
        (self.root / "master.mp4").write_bytes((self.folder / "master.mp4").read_bytes())
        # One merged file, as the production writer (_SideplotQaReport) produces:
        # gate-schema fields for require_publishable plus the legacy keys.
        # Its evidence names the work-dir master, as the production writers do.
        (self.root / "qa_report.json").write_text(json.dumps({
            "run_id": "fixture", "lane": "Sideplot", "generated_at": "2030-01-01T00:00:00+00:00",
            "results": [{"gate_id": "render", "status": "PASS", "message": "passed",
                         "evidence": {"video_path": str((self.root / "master.mp4").resolve()),
                                      "video_sha256": sched.sha256_file(self.folder / "master.mp4")},
                         "blocks_publish": False}],
            "status": "READY_FOR_REVIEW", "summary": {"status": "PASS"}, "errors": [],
            "master_sha256": sched.sha256_file(self.folder / "master.mp4"),
            "production_qa": {"passed": True, "failures": []},
        }), encoding="utf-8")
        self.state = self.root / "state.json"
        self.token = self.root / "token.json"

    def tearDown(self):
        # The publish queue's sqlite connections are released by the cyclic GC;
        # on Windows the queue DB file stays locked until then, which breaks the
        # temporary-directory cleanup. Collect first, then clean up.
        gc.collect()
        self.tmp.cleanup()

    def _run(self, *, youtube=None, execute=True, publish_at=FUTURE, cover=False,
             folder=None, now=NOW):
        return schedule_video(
            str(folder or self.folder),
            publish_at,
            self.qa,
            execute=execute,
            cover=cover,
            state_file=self.state,
            token_file=self.token,
            now=now,
            youtube=youtube,
        )

    def _write_state(self, records):
        self.state.write_text(
            json.dumps({"version": 1, "videos": records}), encoding="utf-8"
        )

    def _record(self, folder, publish_at_z, status="completed"):
        return {
            "folder": str(folder),
            "folder_name": folder.name,
            "master_sha256": sched.sha256_file(folder / "master.mp4"),
            "publish_at": publish_at_z,
            "status": status,
            "video_id": "VID-other",
        }

    def _fake(self, publish_at_z):
        return FakeYouTube(insert_response={
            "id": "VID123abc",
            "status": {"privacyStatus": "private", "publishAt": publish_at_z},
        })

    def test_dry_run_makes_no_network_and_writes_no_state(self):
        with patch.object(sched, "build_youtube_service", side_effect=AssertionError("network touched")):
            result = self._run(execute=False, youtube=None)
        self.assertEqual(result["status"], "dry_run")
        self.assertFalse(self.state.exists())

    def test_execute_uploads_private_with_publish_at_and_persists_id(self):
        fake = FakeYouTube()
        result = self._run(youtube=fake, cover=True)
        self.assertEqual(result["status"], "scheduled")
        self.assertEqual(result["video_id"], "VID123abc")

        body = fake._videos.last_body
        self.assertEqual(body["status"]["privacyStatus"], "private")
        self.assertEqual(body["status"]["publishAt"], FUTURE_Z)
        self.assertFalse(body["status"]["selfDeclaredMadeForKids"])
        self.assertEqual(body["snippet"]["categoryId"], "24")
        self.assertIn("A work of fiction.", body["snippet"]["description"])
        self.assertIn("CC0", body["snippet"]["description"])  # rights disclosure verbatim
        self.assertTrue(fake._thumbnails.set_calls == 1)

        record = _state_record(self.state, self.folder)
        self.assertEqual(record["status"], "completed")
        self.assertEqual(record["video_id"], "VID123abc")
        self.assertEqual(record["publish_at"], FUTURE_Z)
        self.assertEqual(record["thumbnail"]["ok"], True)

    def test_re_run_completed_is_noop_without_duplicate_upload(self):
        fake = FakeYouTube()
        self._run(youtube=fake)
        result = self._run(youtube=fake)
        self.assertEqual(result["status"], "already_completed")
        self.assertEqual(fake._videos.insert_calls, 1)

    def test_auto_scheduled_video_is_noop_when_re_run_without_a_slot(self):
        fake = FakeYouTube()
        now = datetime(2027, 6, 1, 12, 0, tzinfo=timezone.utc)
        first = self._run(youtube=fake, publish_at=None, now=now)
        result = self._run(youtube=fake, publish_at=None, now=now)
        self.assertEqual(first["status"], "scheduled")
        self.assertEqual(result["status"], "already_completed")
        self.assertEqual(fake._videos.insert_calls, 1)

    def test_completed_with_different_publish_at_refuses_duplicate(self):
        fake = FakeYouTube()
        self._run(youtube=fake)
        with self.assertRaises(ScheduleError):
            self._run(youtube=fake, publish_at="2027-07-01T13:00:00Z")
        self.assertEqual(fake._videos.insert_calls, 1)

    def test_uncertain_state_fails_closed_without_upload(self):
        self.state.write_text(
            json.dumps(
                {
                    "version": 1,
                    "videos": {
                        str(self.folder.resolve()): {
                            "status": "upload_uncertain",
                            "publish_at": FUTURE_Z,
                            "master_sha256": "deadbeef",
                        }
                    },
                }
            ),
            encoding="utf-8",
        )
        fake = FakeYouTube()
        with self.assertRaises(ScheduleError):
            self._run(youtube=fake)
        self.assertEqual(fake._videos.insert_calls, 0)

    def test_active_record_without_publish_date_blocks_all_daily_slots(self):
        for publish_at in (None, FUTURE):
            self.state.write_text(
                json.dumps({
                    "version": 1,
                    "videos": {"another-folder": {"status": "upload_uncertain"}},
                }),
                encoding="utf-8",
            )
            with self.subTest(publish_at=publish_at), self.assertRaises(ScheduleError):
                self._run(youtube=FakeYouTube(), publish_at=publish_at, execute=False)

    def test_upload_error_marks_uncertain_and_second_run_does_not_retry(self):
        fake = FakeYouTube(insert_exc=RuntimeError("connection reset"))
        with self.assertRaises(UploadUncertainError):
            self._run(youtube=fake)
        record = _state_record(self.state, self.folder)
        self.assertEqual(record["status"], "upload_uncertain")
        self.assertIn("connection reset", record["last_error"])

        fake2 = FakeYouTube()
        with self.assertRaises(ScheduleError):
            self._run(youtube=fake2)
        self.assertEqual(fake2._videos.insert_calls, 0)

    def test_wrong_brand_channel_refused_before_upload(self):
        fake = FakeYouTube(channel_title="Some Other Channel")
        with self.assertRaises(ScheduleError):
            self._run(youtube=fake)
        self.assertEqual(fake._videos.insert_calls, 0)
        self.assertIsNone(_state_record(self.state, self.folder))

    def test_expected_channel_id_verifies_instead_of_title(self):
        fake = FakeYouTube(channel_title="Whatever", channel_id="UC-right")
        result = schedule_video(
            str(self.folder), FUTURE, self.qa,
            execute=True, state_file=self.state, token_file=self.token,
            now=NOW, youtube=fake, expect_channel_id="UC-right",
        )
        self.assertEqual(result["status"], "scheduled")

    def test_response_privacy_mismatch_fails_closed(self):
        fake = FakeYouTube(
            insert_response={"id": "VID9", "status": {"privacyStatus": "public"}}
        )
        with self.assertRaises(UploadUncertainError):
            self._run(youtube=fake)
        self.assertEqual(_state_record(self.state, self.folder)["status"], "upload_uncertain")

    def test_response_missing_id_fails_closed(self):
        fake = FakeYouTube(insert_response={"status": {"privacyStatus": "private"}})
        with self.assertRaises(UploadUncertainError):
            self._run(youtube=fake)

    def test_response_publish_at_mismatch_fails_closed(self):
        fake = FakeYouTube(
            insert_response={
                "id": "VID42",
                "status": {"privacyStatus": "private", "publishAt": "2027-06-02T13:00:00Z"},
            }
        )
        with self.assertRaises(UploadUncertainError):
            self._run(youtube=fake)

    def test_failed_qa_report_blocks_upload(self):
        _write_work_report(
            self.qa, status="FAILED_QA", qa=None, summary={"status": "FAIL"}, errors=["clipping"]
        )
        fake = FakeYouTube()
        with self.assertRaises(ScheduleError):
            self._run(youtube=fake)
        self.assertEqual(fake._videos.insert_calls, 0)

    def test_missing_qa_report_blocks_upload(self):
        fake = FakeYouTube()
        with self.assertRaises(ScheduleError):
            schedule_video(
                str(self.folder),
                FUTURE,
                self.root / "nope.json",
                execute=True,
                state_file=self.state,
                token_file=self.token,
                now=NOW,
                youtube=fake,
            )
        self.assertEqual(fake._videos.insert_calls, 0)

    def test_cover_missing_blocks_when_requested(self):
        folder = _make_video_folder(self.root, "Video_98", cover=False)
        fake = FakeYouTube()
        with self.assertRaises(ScheduleError):
            self._run(youtube=fake, cover=True, folder=folder)
        self.assertEqual(fake._videos.insert_calls, 0)

    def test_thumbnail_failure_is_reported_not_fatal(self):
        fake = FakeYouTube(thumbnail_exc=RuntimeError("channel not verified"))
        result = self._run(youtube=fake, cover=True)
        self.assertEqual(result["status"], "scheduled")
        self.assertFalse(result["thumbnail"]["ok"])
        record = _state_record(self.state, self.folder)
        self.assertEqual(record["status"], "completed")
        self.assertFalse(record["thumbnail"]["ok"])

    def test_clear_uncertain_marks_abandoned(self):
        self.state.write_text(
            json.dumps(
                {
                    "version": 1,
                    "videos": {
                        str(self.folder.resolve()): {
                            "status": "upload_uncertain",
                        }
                    },
                }
            ),
            encoding="utf-8",
        )
        self.assertTrue(sched.clear_uncertain(self.state, self.folder))
        self.assertEqual(_state_record(self.state, self.folder)["status"], "abandoned")
        self.assertFalse(sched.clear_uncertain(self.state, self.folder))  # nothing left to clear

    def test_corrupt_state_file_fails_closed(self):
        self.state.write_text("{not json", encoding="utf-8")
        fake = FakeYouTube()
        with self.assertRaises(ScheduleError):
            self._run(youtube=fake)
        self.assertEqual(fake._videos.insert_calls, 0)

    def test_cli_dry_run_returns_zero(self):
        with patch.object(sched, "build_youtube_service", side_effect=AssertionError("network touched")):
            rc = sched.main([
                str(self.folder),
                "--publish-at", FUTURE,
                "--work-report", str(self.qa),
                "--state-file", str(self.state),
                "--token-file", str(self.token),
                "--queue-db", str(self.root / "publish.db"),
            ])
        self.assertEqual(rc, 0)
        self.assertFalse(self.state.exists())

    def test_cli_execute_uncertain_returns_two(self):
        fake = FakeYouTube(insert_exc=RuntimeError("boom"))
        with patch.object(sched, "build_youtube_service", return_value=fake):
            rc = sched.main([
                str(self.folder),
                "--publish-at", FUTURE,
                "--work-report", str(self.qa),
                "--state-file", str(self.state),
                "--token-file", str(self.token),
                "--execute",
                "--queue-db", str(self.root / "publish.db"),
            ])
        self.assertEqual(rc, 2)

    def test_past_publish_at_rejected(self):
        with self.assertRaises(ScheduleError):
            self._run(youtube=FakeYouTube(), publish_at=PAST)


class DailySchedulingTests(unittest.TestCase):
    """One active Sideplot upload per IST calendar day (18:30 +05:30)."""

    # Reuse the offline video folder / QA-report fixture without inheriting the
    # whole ScheduleFlowTests test set a second time.
    setUp = ScheduleFlowTests.setUp
    tearDown = ScheduleFlowTests.tearDown
    _run = ScheduleFlowTests._run
    _write_state = ScheduleFlowTests._write_state
    _record = ScheduleFlowTests._record
    _fake = ScheduleFlowTests._fake

    TODAY_SLOT = "2026-11-14T13:00:00Z"       # 18:30 IST on NOW's IST date
    TOMORROW_SLOT = "2026-11-15T13:00:00Z"
    EXPLICIT = "2026-11-14T19:00:00+05:30"    # 13:30Z, same IST date as TODAY_SLOT
    EXPLICIT_Z = "2026-11-14T13:30:00Z"

    def test_auto_slot_uses_today_1830_ist_when_future_and_unused(self):
        result = self._run(publish_at=None, execute=False)
        self.assertEqual(result["status"], "dry_run")
        self.assertTrue(result["auto_slot"])
        self.assertEqual(result["publish_at"], self.TODAY_SLOT)
        self.assertFalse(self.state.exists())

    def test_auto_slot_skips_today_when_a_completed_record_owns_it(self):
        other = _make_video_folder(self.root, "Video_98")
        self._write_state({str(other.resolve()): self._record(other, self.TODAY_SLOT)})
        result = self._run(publish_at=None, execute=False)
        self.assertEqual(result["publish_at"], self.TOMORROW_SLOT)

    def test_auto_slot_skips_an_uncertain_record_too(self):
        other = _make_video_folder(self.root, "Video_98")
        self._write_state({
            str(other.resolve()): self._record(other, self.TODAY_SLOT, status="upload_uncertain")
        })
        result = self._run(publish_at=None, execute=False)
        self.assertEqual(result["publish_at"], self.TOMORROW_SLOT)

    def test_auto_slot_advances_past_the_latest_active_day(self):
        first = _make_video_folder(self.root, "Video_98")
        latest = _make_video_folder(self.root, "Video_97")
        self._write_state({
            str(first.resolve()): self._record(first, self.TODAY_SLOT),
            str(latest.resolve()): self._record(latest, "2026-11-16T13:00:00Z"),
        })
        result = self._run(publish_at=None, execute=False)
        self.assertEqual(result["publish_at"], "2026-11-17T13:00:00Z")

    def test_auto_slot_ignores_abandoned_records(self):
        other = _make_video_folder(self.root, "Video_98")
        self._write_state({
            str(other.resolve()): self._record(other, self.TODAY_SLOT, status="abandoned")
        })
        result = self._run(publish_at=None, execute=False)
        self.assertEqual(result["publish_at"], self.TODAY_SLOT)

    def test_auto_slot_moves_to_tomorrow_when_todays_slot_has_passed(self):
        # 14:00Z is 19:30 IST, past the 18:30 IST slot on the same IST date.
        later_now = datetime(2026, 11, 14, 14, 0, 0, tzinfo=timezone.utc)
        result = self._run(publish_at=None, execute=False, now=later_now)
        self.assertEqual(result["publish_at"], self.TOMORROW_SLOT)

    def test_explicit_slot_collides_with_another_active_record_same_ist_day(self):
        other = _make_video_folder(self.root, "Video_98")
        self._write_state({str(other.resolve()): self._record(other, self.TODAY_SLOT)})
        fake = self._fake(self.EXPLICIT_Z)
        with self.assertRaises(ScheduleError) as ctx:
            self._run(youtube=fake, publish_at=self.EXPLICIT)
        self.assertIn("already occupies", str(ctx.exception))
        self.assertEqual(fake._videos.insert_calls, 0)

    def test_uncertain_record_collides_on_same_ist_day(self):
        other = _make_video_folder(self.root, "Video_98")
        self._write_state({
            str(other.resolve()): self._record(other, self.TODAY_SLOT, status="upload_uncertain")
        })
        fake = self._fake(self.EXPLICIT_Z)
        with self.assertRaises(ScheduleError):
            self._run(youtube=fake, publish_at=self.EXPLICIT)
        self.assertEqual(fake._videos.insert_calls, 0)

    def test_abandoned_record_does_not_block_explicit_slot(self):
        other = _make_video_folder(self.root, "Video_98")
        self._write_state({
            str(other.resolve()): self._record(other, self.TODAY_SLOT, status="abandoned")
        })
        result = self._run(youtube=self._fake(self.EXPLICIT_Z), publish_at=self.EXPLICIT)
        self.assertEqual(result["status"], "scheduled")
        self.assertEqual(result["publish_at"], self.EXPLICIT_Z)

    def test_same_folder_same_file_same_time_is_noop_even_when_day_is_occupied(self):
        fake = self._fake(self.EXPLICIT_Z)
        self._run(youtube=fake, publish_at=self.EXPLICIT)
        other = _make_video_folder(self.root, "Video_98")
        state = json.loads(self.state.read_text(encoding="utf-8"))
        state["videos"][str(other.resolve())] = self._record(other, self.EXPLICIT_Z)
        self.state.write_text(json.dumps(state), encoding="utf-8")

        result = self._run(youtube=fake, publish_at=self.EXPLICIT)
        self.assertEqual(result["status"], "already_completed")
        self.assertEqual(fake._videos.insert_calls, 1)

    def test_cli_without_publish_at_returns_zero(self):
        with patch.object(sched, "build_youtube_service", side_effect=AssertionError("network touched")):
            rc = sched.main([
                str(self.folder),
                "--work-report", str(self.qa),
                "--state-file", str(self.state),
                "--token-file", str(self.token),
                "--queue-db", str(self.root / "publish.db"),
            ])
        self.assertEqual(rc, 0)
        self.assertFalse(self.state.exists())


class _FakeCredentials:
    """Minimal Credentials stand-in; deliberately has no ``to_json_file``.

    If the code under test ever calls the removed ``to_json_file`` API, these
    tests fail with AttributeError, which is exactly the regression we guard.
    """

    def __init__(self, *, expired=False, refresh_token=None, valid=True,
                 serialized='{"access_token": "secret"}', to_json_exc=None,
                 refresh_exc=None):
        self.expired = expired
        self.refresh_token = refresh_token
        self.valid = valid
        self._serialized = serialized
        self._to_json_exc = to_json_exc
        self._refresh_exc = refresh_exc
        self.refresh_calls = 0
        self.to_json_calls = 0

    def refresh(self, request):
        self.refresh_calls += 1
        if self._refresh_exc is not None:
            raise self._refresh_exc
        self.expired = False
        self.valid = True
        self._serialized = '{"access_token": "refreshed-secret"}'

    def to_json(self):
        self.to_json_calls += 1
        if self._to_json_exc is not None:
            raise self._to_json_exc
        return self._serialized


class TestBuildYouTubeService(unittest.TestCase):
    """Offline regression tests for the OAuth refresh/persist path.

    Every Google import used by ``build_youtube_service`` is mocked, so no real
    credential file, network call, upload or schedule ever happens.
    """

    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.token = Path(self.tmp.name) / "token.json"
        self.token.write_text('{"old": "token"}', encoding="utf-8")
        self.service = object()

    def tearDown(self):
        self.tmp.cleanup()

    def _patch_google(self, creds):
        return (
            patch("google.oauth2.credentials.Credentials.from_authorized_user_file",
                  return_value=creds),
            patch("googleapiclient.discovery.build", return_value=self.service),
            patch("google.auth.transport.requests.Request"),
        )

    def _build(self, creds, token=None):
        p1, p2, p3 = self._patch_google(creds)
        with p1, p2, p3:
            return sched.build_youtube_service(token or self.token)

    def test_expired_token_refresh_persists_via_to_json(self):
        creds = _FakeCredentials(expired=True, refresh_token="refresh", valid=False)
        result = self._build(creds)
        self.assertIs(result, self.service)
        self.assertEqual(creds.refresh_calls, 1)
        self.assertEqual(creds.to_json_calls, 1)
        self.assertEqual(
            self.token.read_text(encoding="utf-8"),
            '{"access_token": "refreshed-secret"}',
        )
        self.assertFalse(list(Path(self.tmp.name).glob("*.tmp")))  # no partial temp file
        if os.name == "posix":
            self.assertEqual(os.stat(self.token).st_mode & 0o777, 0o600)

    def test_serialization_error_during_persist_is_non_fatal(self):
        creds = _FakeCredentials(
            expired=True, refresh_token="refresh", valid=False,
            to_json_exc=ValueError("serialize failed"),
        )
        result = self._build(creds)
        self.assertIs(result, self.service)
        self.assertEqual(creds.refresh_calls, 1)
        self.assertEqual(creds.to_json_calls, 1)
        self.assertEqual(self.token.read_text(encoding="utf-8"), '{"old": "token"}')

    def test_write_error_during_persist_is_non_fatal_and_cleans_temp(self):
        creds = _FakeCredentials(expired=True, refresh_token="refresh", valid=False)
        p1, p2, p3 = self._patch_google(creds)
        with p1, p2, p3, patch.object(sched.os, "replace", side_effect=OSError("disk full")):
            result = sched.build_youtube_service(self.token)
        self.assertIs(result, self.service)
        self.assertEqual(creds.to_json_calls, 1)
        self.assertEqual(self.token.read_text(encoding="utf-8"), '{"old": "token"}')
        self.assertFalse(list(Path(self.tmp.name).glob("*.tmp")))

    def test_valid_token_is_not_refreshed_or_rewritten(self):
        creds = _FakeCredentials(expired=False, refresh_token="refresh", valid=True)
        result = self._build(creds)
        self.assertIs(result, self.service)
        self.assertEqual(creds.refresh_calls, 0)
        self.assertEqual(creds.to_json_calls, 0)
        self.assertEqual(self.token.read_text(encoding="utf-8"), '{"old": "token"}')

    def test_refresh_failure_raises_schedule_error(self):
        creds = _FakeCredentials(
            expired=True, refresh_token="refresh", valid=False,
            refresh_exc=RuntimeError("refresh failed"),
        )
        with self.assertRaises(ScheduleError):
            self._build(creds)
        self.assertEqual(creds.to_json_calls, 0)

    def test_authorize_uses_to_json_atomic_write(self):
        creds = _FakeCredentials()
        with patch("google_auth_oauthlib.flow.InstalledAppFlow") as flow_cls, \
                patch.object(Path, "is_file", return_value=True):
            flow_cls.from_client_secrets_file.return_value.run_local_server.return_value = creds
            sched.authorize(self.token)
        self.assertEqual(creds.to_json_calls, 1)
        self.assertEqual(
            self.token.read_text(encoding="utf-8"),
            '{"access_token": "secret"}',
        )

    def test_authorize_write_oserror_becomes_schedule_error(self):
        creds = _FakeCredentials()
        with patch("google_auth_oauthlib.flow.InstalledAppFlow") as flow_cls, \
                patch.object(Path, "is_file", return_value=True), \
                patch.object(sched, "_write_credentials_file", side_effect=OSError("access denied")):
            flow_cls.from_client_secrets_file.return_value.run_local_server.return_value = creds
            with self.assertRaises(ScheduleError) as ctx:
                sched.authorize(self.token)
        self.assertIn("could not write the schedule token", str(ctx.exception))
        self.assertEqual(self.token.read_text(encoding="utf-8"), '{"old": "token"}')

    def test_authorize_oauth_oserror_becomes_schedule_error(self):
        with patch("google_auth_oauthlib.flow.InstalledAppFlow") as flow_cls, \
                patch.object(Path, "is_file", return_value=True):
            flow_cls.from_client_secrets_file.side_effect = OSError("port 8080 in use")
            with self.assertRaises(ScheduleError) as ctx:
                sched.authorize(self.token)
        self.assertIn("OAuth authorization could not complete", str(ctx.exception))

    def test_authorize_serialization_error_becomes_schedule_error(self):
        creds = _FakeCredentials(to_json_exc=TypeError("not serializable"))
        with patch("google_auth_oauthlib.flow.InstalledAppFlow") as flow_cls, \
                patch.object(Path, "is_file", return_value=True):
            flow_cls.from_client_secrets_file.return_value.run_local_server.return_value = creds
            with self.assertRaises(ScheduleError) as ctx:
                sched.authorize(self.token)
        self.assertIn("could not be serialized", str(ctx.exception))
        self.assertEqual(self.token.read_text(encoding="utf-8"), '{"old": "token"}')

    def test_missing_token_raises_schedule_error(self):
        missing = Path(self.tmp.name) / "no-such-token.json"
        with self.assertRaises(ScheduleError) as ctx:
            sched.build_youtube_service(missing)
        self.assertIn("schedule token not found", str(ctx.exception))

    def test_windows_atomic_replace_skips_chmod_and_cleans_temp(self):
        """On Windows chmod cannot set a DACL; os.replace inherits the parent ACL.

        The helper must not pretend chmod protects the token there. It skips the
        call, still writes atomically, and leaves no partial temp file.
        """
        class _WindowsOs:
            name = "nt"

            def __init__(self, real):
                self._real = real

            def chmod(self, *args, **kwargs):
                raise AssertionError("chmod must not be called on Windows")

            def __getattr__(self, item):
                return getattr(self._real, item)

        creds = _FakeCredentials()
        with patch.object(sched, "os", _WindowsOs(os)):
            sched._write_credentials_file(self.token, creds)
        self.assertEqual(
            self.token.read_text(encoding="utf-8"),
            '{"access_token": "secret"}',
        )
        self.assertFalse(list(Path(self.tmp.name).glob("*.tmp")))

    def test_chmod_failure_is_best_effort_on_posix(self):
        class _PosixOs:
            name = "posix"

            def __init__(self, real):
                self._real = real

            def chmod(self, *args, **kwargs):
                raise OSError("no mode bits")

            def __getattr__(self, item):
                return getattr(self._real, item)

        creds = _FakeCredentials()
        with patch.object(sched, "os", _PosixOs(os)):
            sched._write_credentials_file(self.token, creds)
        self.assertEqual(
            self.token.read_text(encoding="utf-8"),
            '{"access_token": "secret"}',
        )
        self.assertFalse(list(Path(self.tmp.name).glob("*.tmp")))


if __name__ == "__main__":
    unittest.main()

"""Offline tests for the ClipNova YouTube schedule entry point.

No client JSON is opened, no OAuth flow completes, and no YouTube API call,
upload or schedule happens: every Google import and the service are mocked.
The tests prove the ClipNova token/state/channel are isolated from Sideplot.
"""

from __future__ import annotations

import json
import unittest
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from backend import sideplot_youtube_schedule as sched
from backend import clipnova_youtube_schedule as clip
from backend.clipnova_youtube_schedule import (
    ScheduleError,
    UploadUncertainError,
)
from tests.test_sideplot_youtube_schedule import (
    FakeMediaFileUpload,
    FakeYouTube,
    _FakeCredentials,
)

NOW = datetime(2026, 11, 14, 12, 0, 0, tzinfo=timezone.utc)
FUTURE = "2027-06-01T18:30:00+05:30"
FUTURE_Z = "2027-06-01T13:00:00Z"

# Mirrors the real ClipNova export metadata (YOUTUBE SHORTS/TITLE/DESCRIPTION/
# TAGS + INSTAGRAM REELS), including the verbatim source credit.
CLIPNOVA_METADATA = """YOUTUBE SHORTS
==============
TITLE
You Can't Use the Crane

DESCRIPTION
Yellow crane structure and cargo container, person on the crane.

You Can't Use the Crane

Source: Typical Gamer | https://www.youtube.com/watch?v=B40H6s39-1o&t=1360s

TAGS
GTA, GTA 6, Typical Gamer, gameplay

INSTAGRAM REELS
===============
CAPTION
Yellow crane structure and cargo container, person on the crane.

HASHTAGS
#GTA #GTA6 #Gameplay #Shorts
"""


def _make_folder(root: Path, *, metadata: str = CLIPNOVA_METADATA) -> Path:
    folder = root / "Video_15"
    folder.mkdir()
    (folder / "master.mp4").write_bytes(b"\x00" * 2048)
    (folder / "cover.jpg").write_bytes(b"\xff\xd8\xff\xe0" + b"\x00" * 128)
    (folder / "metadata.txt").write_text(metadata, encoding="utf-8")
    return folder


def _state_for(state_file: Path, folder: Path) -> dict | None:
    if not state_file.exists():
        return None
    return json.loads(state_file.read_text(encoding="utf-8"))["videos"].get(
        str(folder.resolve())
    )


class IsolationTests(unittest.TestCase):
    """The ClipNova entry point must not share Sideplot's token/state/client."""

    def test_dedicated_paths_and_channel(self):
        self.assertTrue(clip.DEFAULT_TOKEN_PATH.name.startswith(".clipnova_"))
        self.assertTrue(clip.DEFAULT_STATE_PATH.name.startswith(".clipnova_"))
        self.assertNotEqual(clip.DEFAULT_TOKEN_PATH, sched.DEFAULT_TOKEN_PATH)
        self.assertNotEqual(clip.DEFAULT_STATE_PATH, sched.DEFAULT_STATE_PATH)
        self.assertEqual(clip.EXPECT_CHANNEL, "Clip Nova")
        self.assertEqual(clip.DEFAULT_CLIENT_SECRET.name, clip.CLIENT_SECRET_FILENAME)
        # ClipNova owns a wider grant (force-ssl is needed for videos.update), so
        # its scopes must be a strict superset of the narrower Sideplot scopes.
        self.assertEqual(
            set(clip.SCOPES),
            {
                "https://www.googleapis.com/auth/youtube.upload",
                "https://www.googleapis.com/auth/youtube.readonly",
                "https://www.googleapis.com/auth/youtube.force-ssl",
            },
        )
        self.assertTrue(set(sched.SCOPES) < set(clip.SCOPES))

    def test_sideplot_defaults_are_unchanged(self):
        self.assertEqual(sched.DEFAULT_TOKEN_PATH.name, ".sideplot_youtube_schedule_token.json")
        self.assertEqual(sched.DEFAULT_STATE_PATH.name, ".sideplot_youtube_schedule_state.json")

    def test_default_videos_root_is_clipnova_export_dir(self):
        self.assertEqual(clip._default_videos_root().name, "ClipNova")


class AuthorizeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.token = self.root / "token.json"
        self.client = self.root / "client_secret_example.apps.googleusercontent.com.json"
        self.client.touch()  # path exists; contents are never opened by the tool

    def tearDown(self):
        self.tmp.cleanup()

    def test_auth_uses_supplied_client_path_and_never_reads_or_prints_it(self):
        creds = _FakeCredentials()
        secret_marker = "super-secret-client-value"
        with patch("google_auth_oauthlib.flow.InstalledAppFlow") as flow_cls, \
                patch.object(Path, "is_file", return_value=True), \
                patch.object(Path, "read_text", side_effect=AssertionError("client JSON read")), \
                patch("builtins.print") as printed:
            flow_cls.from_client_secrets_file.return_value.run_local_server.return_value = creds
            clip.authorize(self.token, client_secret=self.client)
        flow_cls.from_client_secrets_file.assert_called_once_with(
            str(self.client), list(clip.SCOPES)
        )
        output = " ".join(str(call) for call in printed.call_args_list)
        self.assertNotIn(secret_marker, output)
        self.assertNotIn("client_secret", output)
        self.assertEqual(creds.to_json_calls, 1)
        self.assertEqual(self.token.read_text(encoding="utf-8"), '{"access_token": "secret"}')

    def test_missing_client_json_is_a_clean_error(self):
        with patch("google_auth_oauthlib.flow.InstalledAppFlow") as flow_cls, \
                patch.object(Path, "is_file", return_value=False):
            with self.assertRaises(ScheduleError) as ctx:
                clip.authorize(self.token, client_secret=self.client)
        self.assertIn("client JSON not found", str(ctx.exception))
        flow_cls.from_client_secrets_file.assert_not_called()
        self.assertFalse(self.token.exists())

    def test_oauth_error_is_wrapped(self):
        with patch("google_auth_oauthlib.flow.InstalledAppFlow") as flow_cls, \
                patch.object(Path, "is_file", return_value=True):
            flow_cls.from_client_secrets_file.side_effect = OSError("port busy")
            with self.assertRaises(ScheduleError) as ctx:
                clip.authorize(self.token, client_secret=self.client)
        self.assertIn("OAuth authorization could not complete", str(ctx.exception))


class ServiceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.token = self.root / "token.json"

    def tearDown(self):
        self.tmp.cleanup()

    def test_missing_token_points_at_clipnova_auth(self):
        missing = self.root / "missing.json"
        with self.assertRaises(ScheduleError) as ctx:
            clip.build_youtube_service(missing)
        message = str(ctx.exception)
        self.assertIn("ClipNova schedule token not found", message)
        self.assertIn("clipnova_youtube_schedule.py --auth", message)
        self.assertNotIn("sideplot_youtube_schedule.py --auth", message)

    def test_valid_token_builds_service_without_refresh(self):
        self.token.write_text('{"old": "token"}', encoding="utf-8")
        creds = _FakeCredentials(expired=False, refresh_token="r", valid=True)
        service = object()
        with patch("google.oauth2.credentials.Credentials.from_authorized_user_file",
                   return_value=creds), \
                patch("googleapiclient.discovery.build", return_value=service), \
                patch("google.auth.transport.requests.Request"):
            result = clip.build_youtube_service(self.token)
        self.assertIs(result, service)
        self.assertEqual(creds.refresh_calls, 0)

    def test_expired_token_refreshes_and_persists(self):
        self.token.write_text('{"old": "token"}', encoding="utf-8")
        creds = _FakeCredentials(expired=True, refresh_token="r", valid=True)
        service = object()
        with patch("google.oauth2.credentials.Credentials.from_authorized_user_file",
                   return_value=creds), \
                patch("googleapiclient.discovery.build", return_value=service), \
                patch("google.auth.transport.requests.Request"):
            result = clip.build_youtube_service(self.token)
        self.assertIs(result, service)
        self.assertEqual(creds.refresh_calls, 1)
        self.assertEqual(
            self.token.read_text(encoding="utf-8"), '{"access_token": "refreshed-secret"}'
        )


class ChannelGuardTests(unittest.TestCase):
    def test_authorized_channel_id_is_the_default_guard(self):
        channel = clip.verify_clipnova_channel(
            FakeYouTube(
                channel_title="Renamed Clip Nova",
                channel_id=clip.EXPECT_CHANNEL_ID,
            )
        )
        self.assertEqual(channel["id"], clip.EXPECT_CHANNEL_ID)

        with self.assertRaises(ScheduleError) as ctx:
            clip.verify_clipnova_channel(
                FakeYouTube(
                    channel_title="Clip Nova",
                    channel_id="UC-unexpected-channel",
                )
            )
        message = str(ctx.exception)
        self.assertIn("ClipNova", message)
        self.assertNotIn("official Sideplot Brand channel", message)

    def test_exact_channel_id_override(self):
        clip.verify_clipnova_channel(
            FakeYouTube(channel_title="Clip Nova", channel_id="UC-clipnova"),
            expect_id="UC-clipnova",
        )
        with self.assertRaises(ScheduleError):
            clip.verify_clipnova_channel(
                FakeYouTube(channel_title="Clip Nova", channel_id="UC-clipnova"),
                expect_id="UC-other",
            )


class ClipQaTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_no_report_is_allowed_with_export_gate_note(self):
        lines = clip.check_clipnova_qa(None, "abc")
        self.assertTrue(any("ClipNova export gate" in line for line in lines))

    def test_failed_report_is_refused(self):
        report = self.root / "qa_report.json"
        report.write_text(json.dumps({"passed": False}), encoding="utf-8")
        with self.assertRaises(ScheduleError):
            clip.check_clipnova_qa(report, "abc")

    def test_report_hash_must_match_upload_master(self):
        report = self.root / "qa_report.json"
        report.write_text(json.dumps({"passed": True, "master_sha256": "deadbeef"}), encoding="utf-8")
        with self.assertRaises(ScheduleError) as ctx:
            clip.check_clipnova_qa(report, "abcdef")
        self.assertIn("master_sha256", str(ctx.exception))


class ScheduleFlowTests(unittest.TestCase):
    def setUp(self):
        patcher = patch("googleapiclient.http.MediaFileUpload", FakeMediaFileUpload)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.tmp = TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.folder = _make_folder(self.root)
        self.state = self.root / "state.json"
        self.token = self.root / "token.json"
        self.qa = self.root / "qa_report.json"
        self.qa.write_text(json.dumps({"passed": True}), encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def _run(self, *, youtube=None, execute=True, publish_at=FUTURE, work_report=None,
             cover=False, expect_channel_id=None, now=NOW):
        return clip.schedule_video(
            str(self.folder),
            publish_at,
            work_report,
            execute=execute,
            cover=cover,
            expect_channel_id=expect_channel_id,
            state_file=self.state,
            token_file=self.token,
            now=now,
            youtube=youtube,
        )

    def _fake(self, **kwargs):
        kwargs.setdefault("channel_title", "Clip Nova")
        kwargs.setdefault("channel_id", "UC-clipnova")
        return FakeYouTube(**kwargs)

    def test_dry_run_touches_no_network_and_writes_no_state(self):
        with patch.object(clip, "build_youtube_service",
                          side_effect=AssertionError("token/network touched")):
            result = self._run(execute=False)
        self.assertEqual(result["status"], "dry_run")
        self.assertFalse(self.state.exists())

    def test_execute_uploads_private_with_verbatim_clipnova_metadata(self):
        fake = self._fake()
        result = self._run(youtube=fake, cover=True, work_report=self.qa)
        self.assertEqual(result["status"], "scheduled")
        self.assertEqual(result["video_id"], "VID123abc")
        self.assertEqual(result["channel"]["title"], "Clip Nova")

        body = fake._videos.last_body
        self.assertEqual(body["status"]["privacyStatus"], "private")
        self.assertEqual(body["status"]["publishAt"], FUTURE_Z)
        self.assertEqual(body["snippet"]["categoryId"], "24")
        self.assertIn(
            "Source: Typical Gamer | https://www.youtube.com/watch?v=B40H6s39-1o&t=1360s",
            body["snippet"]["description"],
        )
        self.assertEqual(body["snippet"]["tags"], ["GTA", "GTA 6", "Typical Gamer", "gameplay"])
        self.assertEqual(fake._thumbnails.set_calls, 1)

        record = _state_for(self.state, self.folder)
        self.assertEqual(record["status"], "completed")
        self.assertEqual(record["video_id"], "VID123abc")
        self.assertEqual(record["channel"]["title"], "Clip Nova")

    def test_sideplot_channel_is_refused_before_upload(self):
        fake = FakeYouTube(channel_title="Sideplot", channel_id="UC-sideplot")
        with self.assertRaises(ScheduleError):
            self._run(youtube=fake)
        self.assertEqual(fake._videos.insert_calls, 0)
        self.assertIsNone(_state_for(self.state, self.folder))

    def test_wrong_channel_id_is_refused_before_upload(self):
        fake = self._fake()
        with self.assertRaises(ScheduleError):
            self._run(youtube=fake, expect_channel_id="UC-wrong")
        self.assertEqual(fake._videos.insert_calls, 0)

    def test_failed_qa_report_refuses_upload(self):
        bad = self.root / "bad_qa.json"
        bad.write_text(json.dumps({"passed": False}), encoding="utf-8")
        fake = self._fake()
        with self.assertRaises(ScheduleError):
            self._run(youtube=fake, work_report=bad)
        self.assertEqual(fake._videos.insert_calls, 0)

    def test_completed_folder_is_noop_without_duplicate_upload(self):
        fake = self._fake()
        self._run(youtube=fake)
        result = self._run(youtube=fake)
        self.assertEqual(result["status"], "already_completed")
        self.assertEqual(fake._videos.insert_calls, 1)

    def test_uncertain_state_fails_closed(self):
        self.state.write_text(json.dumps({
            "version": 1,
            "videos": {
                str(self.folder.resolve()): {
                    "status": "upload_uncertain",
                    "publish_at": FUTURE_Z,
                    "master_sha256": "deadbeef",
                }
            },
        }), encoding="utf-8")
        fake = self._fake()
        with self.assertRaises(ScheduleError):
            self._run(youtube=fake)
        self.assertEqual(fake._videos.insert_calls, 0)

    def test_upload_error_marks_uncertain_and_second_run_does_not_retry(self):
        fake = self._fake(insert_exc=RuntimeError("upload failed"))
        with self.assertRaises(UploadUncertainError):
            self._run(youtube=fake)
        self.assertEqual(_state_for(self.state, self.folder)["status"], "upload_uncertain")
        fake2 = self._fake()
        with self.assertRaises(ScheduleError):
            self._run(youtube=fake2)
        self.assertEqual(fake2._videos.insert_calls, 0)


class CliTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.token = self.root / "token.json"
        self.client = self.root / "client.json"
        self.client.touch()
        (self.root / "Video_15").mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def test_auth_does_not_require_folder(self):
        with patch.object(clip, "authorize") as authorize:
            rc = clip.main([
                "--auth", "--token-file", str(self.token),
                "--client-secret", str(self.client),
            ])
        self.assertEqual(rc, 0)
        authorize.assert_called_once()
        self.assertEqual(authorize.call_args.kwargs["client_secret"], self.client)

    def test_default_expect_channel_is_clipnova(self):
        with patch.object(clip, "schedule_video") as schedule:
            rc = clip.main(["Video_15", "--videos-root", str(self.root)])
        self.assertEqual(rc, 0)
        self.assertEqual(schedule.call_args.kwargs["expect_channel"], "Clip Nova")
        self.assertEqual(
            schedule.call_args.kwargs["expect_channel_id"], clip.EXPECT_CHANNEL_ID
        )
        self.assertEqual(schedule.call_args.kwargs["state_file"], clip.DEFAULT_STATE_PATH)


if __name__ == "__main__":
    unittest.main()

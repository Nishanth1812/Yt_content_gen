"""Focused, fully offline tests for youtube_uploader credential persistence.

The removed ``Credentials.to_json_file`` API is the regression under test: every
fake credential here deliberately exposes only ``to_json()``. No Google client,
OAuth server, network call or real token file is used.
"""

from __future__ import annotations

import io
import json
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from backend import youtube_uploader as up


class _FakeCreds:
    """Credentials stand-in with only the supported ``to_json()`` serializer."""

    def __init__(self, *, serialized='{"access_token": "secret"}', to_json_exc=None):
        self.serialized = serialized
        self.to_json_exc = to_json_exc
        self.to_json_calls = 0

    def to_json(self):
        self.to_json_calls += 1
        if self.to_json_exc is not None:
            raise self.to_json_exc
        return self.serialized


class _ValidCreds(_FakeCreds):
    expired = False
    valid = True
    refresh_token = None


class _ExpiredCreds(_FakeCreds):
    expired = True
    valid = False
    refresh_token = "refresh"


def _patch_client_secrets(exists: bool = True):
    """Make only the src/backend/client_secrets.json probe return ``exists``."""
    real_exists = Path.exists

    def fake_exists(self):
        if self.name == "client_secrets.json" and self.parent.name == "backend":
            return exists
        return real_exists(self)

    return patch.object(Path, "exists", fake_exists)


def _patch_flow():
    """Patch the module's OAuth flow so no browser/local server is started."""
    return patch("backend.youtube_uploader.InstalledAppFlow")


def _cp1252_stdout():
    """A genuine strict-cp1252 text stream, like the default Windows console.

    Writing any character outside cp1252 raises UnicodeEncodeError here, so a
    non-ASCII status message inside get_youtube_credentials' try block really
    is caught by its broad ``except`` -- no encoding faking or monkeypatching.
    """
    return io.TextIOWrapper(io.BytesIO(), encoding="cp1252", errors="strict")


def _captured_text(stdout):
    """Flush the wrapper and decode exactly what a cp1252 console received."""
    stdout.flush()
    return stdout.buffer.getvalue().decode("cp1252")


class _OsProxy:
    """Delegate to real os but override ``name``/``chmod`` for platform tests."""

    def __init__(self, real, *, name, chmod=None):
        self._real = real
        self.name = name
        self._chmod = chmod

    def chmod(self, *args, **kwargs):
        if self._chmod is not None:
            return self._chmod(*args, **kwargs)
        return self._real.chmod(*args, **kwargs)

    def __getattr__(self, item):
        return getattr(self._real, item)


class GetYouTubeCredentialsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.token = Path(self.tmp.name) / "token.json"

    def tearDown(self):
        self.tmp.cleanup()

    def _load(self, creds, *, secrets_exists=True, token_exists=False):
        """Run get_youtube_credentials with a missing/local token and a fake flow."""
        if token_exists:
            self.token.write_text('{"old": "token"}', encoding="utf-8")
        cm = _patch_flow()
        with patch.object(up, "_GOOGLE_AVAILABLE", True), \
                patch.object(up, "Credentials") as cred_cls, \
                _patch_client_secrets(secrets_exists), cm as flow_cls:
            cred_cls.from_authorized_user_file.side_effect = FileNotFoundError("no token yet")
            flow_cls.from_client_secrets_file.return_value.run_local_server.return_value = creds
            return up.get_youtube_credentials(str(self.token))

    def test_oauth_writes_token_via_to_json_not_to_json_file(self):
        creds = _FakeCreds()
        result = self._load(creds)
        self.assertIs(result, creds)
        self.assertEqual(creds.to_json_calls, 1)
        self.assertEqual(
            json.loads(self.token.read_text(encoding="utf-8")),
            {"access_token": "secret"},
        )
        self.assertFalse(list(Path(self.tmp.name).glob("*.tmp")))
        if os.name == "posix":
            self.assertEqual(os.stat(self.token).st_mode & 0o777, 0o600)

    def test_existing_valid_token_returns_creds_without_oauth_or_rewrite(self):
        creds = _ValidCreds()
        with patch.object(up, "_GOOGLE_AVAILABLE", True), \
                patch.object(up, "Credentials") as cred_cls, \
                patch("backend.youtube_uploader.InstalledAppFlow") as flow_cls:
            self.token.write_text('{"old": "token"}', encoding="utf-8")
            cred_cls.from_authorized_user_file.return_value = creds
            result = up.get_youtube_credentials(str(self.token))
        self.assertIs(result, creds)
        flow_cls.from_client_secrets_file.assert_not_called()
        self.assertEqual(creds.to_json_calls, 0)
        self.assertEqual(self.token.read_text(encoding="utf-8"), '{"old": "token"}')

    def test_expired_token_with_refresh_returns_creds_without_rewrite(self):
        creds = _ExpiredCreds()
        with patch.object(up, "_GOOGLE_AVAILABLE", True), \
                patch.object(up, "Credentials") as cred_cls, \
                patch("backend.youtube_uploader.InstalledAppFlow") as flow_cls:
            self.token.write_text('{"old": "token"}', encoding="utf-8")
            cred_cls.from_authorized_user_file.return_value = creds
            result = up.get_youtube_credentials(str(self.token))
        self.assertIs(result, creds)
        flow_cls.from_client_secrets_file.assert_not_called()
        self.assertEqual(creds.to_json_calls, 0)
        self.assertEqual(self.token.read_text(encoding="utf-8"), '{"old": "token"}')

    def test_oauth_failure_returns_none(self):
        creds = _FakeCreds()
        cm = _patch_flow()
        with patch.object(up, "_GOOGLE_AVAILABLE", True), \
                patch.object(up, "Credentials") as cred_cls, \
                _patch_client_secrets(True), cm as flow_cls:
            cred_cls.from_authorized_user_file.side_effect = FileNotFoundError()
            flow_cls.from_client_secrets_file.return_value.run_local_server.side_effect = RuntimeError("denied")
            result = up.get_youtube_credentials(str(self.token))
        self.assertIsNone(result)
        self.assertFalse(self.token.exists())
        self.assertFalse(list(Path(self.tmp.name).glob("*.tmp")))

    def test_serialization_error_returns_none_and_keeps_old_token(self):
        creds = _FakeCreds(to_json_exc=ValueError("serialize failed"))
        result = self._load(creds, token_exists=True)
        self.assertIsNone(result)
        self.assertEqual(creds.to_json_calls, 1)
        self.assertEqual(self.token.read_text(encoding="utf-8"), '{"old": "token"}')
        self.assertFalse(list(Path(self.tmp.name).glob("*.tmp")))

    def test_write_oserror_returns_none_and_cleans_temp(self):
        creds = _FakeCreds()
        cm = _patch_flow()
        with patch.object(up, "_GOOGLE_AVAILABLE", True), \
                patch.object(up, "Credentials") as cred_cls, \
                _patch_client_secrets(True), cm as flow_cls, \
                patch.object(up.os, "replace", side_effect=OSError("disk full")):
            cred_cls.from_authorized_user_file.side_effect = FileNotFoundError()
            flow_cls.from_client_secrets_file.return_value.run_local_server.return_value = creds
            result = up.get_youtube_credentials(str(self.token))
        self.assertIsNone(result)
        self.assertFalse(self.token.exists())
        self.assertFalse(list(Path(self.tmp.name).glob("*.tmp")))

    def test_missing_client_secrets_returns_none(self):
        with patch.object(up, "_GOOGLE_AVAILABLE", True), \
                patch.object(up, "Credentials") as cred_cls, \
                _patch_client_secrets(False):
            cred_cls.from_authorized_user_file.side_effect = FileNotFoundError()
            result = up.get_youtube_credentials(str(self.token))
        self.assertIsNone(result)
        self.assertFalse(self.token.exists())

    def test_google_unavailable_returns_none(self):
        with patch.object(up, "_GOOGLE_AVAILABLE", False):
            self.assertIsNone(up.get_youtube_credentials(str(self.token)))

    def test_windows_atomic_replace_skips_chmod_and_cleans_temp(self):
        """Windows chmod cannot set a DACL; os.replace inherits the parent ACL.

        The helper must not claim chmod protects the token there. It skips the
        call, still writes atomically, and leaves no partial temp file.
        """
        creds = _FakeCreds()
        cm = _patch_flow()
        with patch.object(up, "_GOOGLE_AVAILABLE", True), \
                patch.object(up, "Credentials") as cred_cls, \
                _patch_client_secrets(True), cm as flow_cls, \
                patch.object(up, "os", _OsProxy(os, name="nt", chmod=lambda *a, **k: self.fail("chmod must not be called on Windows"))):
            cred_cls.from_authorized_user_file.side_effect = FileNotFoundError()
            flow_cls.from_client_secrets_file.return_value.run_local_server.return_value = creds
            result = up.get_youtube_credentials(str(self.token))
        self.assertIs(result, creds)
        self.assertEqual(
            json.loads(self.token.read_text(encoding="utf-8")),
            {"access_token": "secret"},
        )
        self.assertFalse(list(Path(self.tmp.name).glob("*.tmp")))

    def test_chmod_failure_is_best_effort_on_posix(self):
        def fail_chmod(*args, **kwargs):
            raise OSError("no mode bits")

        creds = _FakeCreds()
        cm = _patch_flow()
        with patch.object(up, "_GOOGLE_AVAILABLE", True), \
                patch.object(up, "Credentials") as cred_cls, \
                _patch_client_secrets(True), cm as flow_cls, \
                patch.object(up, "os", _OsProxy(os, name="posix", chmod=fail_chmod)):
            cred_cls.from_authorized_user_file.side_effect = FileNotFoundError()
            flow_cls.from_client_secrets_file.return_value.run_local_server.return_value = creds
            result = up.get_youtube_credentials(str(self.token))
        self.assertIs(result, creds)
        self.assertEqual(
            json.loads(self.token.read_text(encoding="utf-8")),
            {"access_token": "secret"},
        )
        self.assertFalse(list(Path(self.tmp.name).glob("*.tmp")))

    def test_success_path_reached_under_genuine_cp1252_stdout(self):
        """A cp1252 console must not turn an auth success into a failure.

        Before the fix, the emoji header raised UnicodeEncodeError on stdout,
        the broad ``except`` swallowed it, and get_youtube_credentials returned
        None before OAuth ever completed. The success path must be reached.
        """
        creds = _FakeCreds()
        cm = _patch_flow()
        stdout = _cp1252_stdout()
        with patch.object(up, "_GOOGLE_AVAILABLE", True), \
                patch.object(up, "Credentials") as cred_cls, \
                _patch_client_secrets(True), cm as flow_cls, \
                patch("sys.stdout", stdout):
            cred_cls.from_authorized_user_file.side_effect = FileNotFoundError("no token yet")
            flow_cls.from_client_secrets_file.return_value.run_local_server.return_value = creds
            result = up.get_youtube_credentials(str(self.token))

        flow = flow_cls.from_client_secrets_file.return_value
        flow.run_local_server.assert_called_once()
        self.assertIs(result, creds)
        self.assertEqual(creds.to_json_calls, 1)
        self.assertEqual(
            json.loads(self.token.read_text(encoding="utf-8")),
            {"access_token": "secret"},
        )
        self.assertFalse(list(Path(self.tmp.name).glob("*.tmp")))
        output = _captured_text(stdout)
        self.assertIn("Authentication Required", output)
        self.assertIn("Credentials saved", output)
        self.assertNotIn("codec can't encode", output)

    def test_injected_oauth_failure_reached_under_cp1252_stdout(self):
        """The injected OAuth error must reach the except branch under cp1252.

        With a non-ASCII status message this branch reported a codec error
        before run_local_server was even called, so the injected failure was
        never exercised. Asserting on its message proves it was reached.
        """
        cm = _patch_flow()
        stdout = _cp1252_stdout()
        with patch.object(up, "_GOOGLE_AVAILABLE", True), \
                patch.object(up, "Credentials") as cred_cls, \
                _patch_client_secrets(True), cm as flow_cls, \
                patch("sys.stdout", stdout):
            cred_cls.from_authorized_user_file.side_effect = FileNotFoundError("no token yet")
            flow_cls.from_client_secrets_file.return_value.run_local_server.side_effect = RuntimeError("denied")
            result = up.get_youtube_credentials(str(self.token))

        flow_cls.from_client_secrets_file.return_value.run_local_server.assert_called_once()
        self.assertIsNone(result)
        self.assertFalse(self.token.exists())
        output = _captured_text(stdout)
        self.assertIn("Error during YouTube authentication: denied", output)
        self.assertNotIn("codec can't encode", output)

    def test_injected_serialization_failure_reached_under_cp1252_stdout(self):
        """A to_json() failure must be reported by the branch that caused it.

        The failing serializer must actually be invoked, and the cp1252 console
        must receive the injected error -- not an encoding traceback.
        """
        creds = _FakeCreds(to_json_exc=ValueError("serialize failed"))
        cm = _patch_flow()
        stdout = _cp1252_stdout()
        with patch.object(up, "_GOOGLE_AVAILABLE", True), \
                patch.object(up, "Credentials") as cred_cls, \
                _patch_client_secrets(True), cm as flow_cls, \
                patch("sys.stdout", stdout):
            cred_cls.from_authorized_user_file.side_effect = FileNotFoundError("no token yet")
            flow_cls.from_client_secrets_file.return_value.run_local_server.return_value = creds
            result = up.get_youtube_credentials(str(self.token))

        self.assertIsNone(result)
        self.assertEqual(creds.to_json_calls, 1)
        self.assertFalse(self.token.exists())
        self.assertFalse(list(Path(self.tmp.name).glob("*.tmp")))
        output = _captured_text(stdout)
        self.assertIn("Error during YouTube authentication: serialize failed", output)
        self.assertNotIn("codec can't encode", output)


if __name__ == "__main__":
    unittest.main()

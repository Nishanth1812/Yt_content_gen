import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from backend.youtube_analytics import _credentials


class CredentialsRefreshRecoveryTests(unittest.TestCase):
    def test_expired_token_refresh_failure_starts_explicit_oauth(self):
        with tempfile.TemporaryDirectory() as folder:
            token_path = Path(folder) / "analytics-token.json"
            client_secrets = Path(folder) / "client-secrets.json"
            token_path.write_text("old token", encoding="utf-8")
            client_secrets.write_text("{}", encoding="utf-8")

            expired = Mock(expired=True, refresh_token="expired-refresh", valid=False)
            expired.refresh.side_effect = RuntimeError("invalid_grant")
            authorized = Mock(valid=True)
            authorized.to_json.return_value = '{"access_token":"new-token"}'
            flow = Mock()
            flow.run_local_server.return_value = authorized

            with patch(
                "google.oauth2.credentials.Credentials.from_authorized_user_file",
                return_value=expired,
            ), patch(
                "google_auth_oauthlib.flow.InstalledAppFlow.from_client_secrets_file",
                return_value=flow,
            ):
                result = _credentials(token_path, client_secrets, authorize=True)
            token_contents = token_path.read_text(encoding="utf-8")

        self.assertIs(result, authorized)
        self.assertEqual(token_contents, '{"access_token":"new-token"}')
        flow.run_local_server.assert_called_once()


if __name__ == "__main__":
    unittest.main()

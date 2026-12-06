from pathlib import Path
from types import SimpleNamespace

from tg_request_bot.config import Settings
from tg_request_bot.integrations import google_auth
from tg_request_bot.integrations.errors import GoogleIntegrationError


def _settings(tmp_path: Path) -> Settings:
    return Settings.from_mapping(
        {
            "BOT_TOKEN": "123456:example-token",
            "OWNER_TELEGRAM_ID": "123456789",
            "GOOGLE_SHEET_ID": "sheet-id",
            "GOOGLE_SERVICE_ACCOUNT_FILE": str(
                tmp_path / "service-account.json"
            ),
            "GOOGLE_DRIVE_OAUTH_CLIENT_FILE": str(
                tmp_path / "oauth-client.json"
            ),
            "GOOGLE_DRIVE_OAUTH_TOKEN_FILE": str(
                tmp_path / "oauth-token.json"
            ),
        }
    )


def test_authorize_drive_saves_refresh_credentials(
    tmp_path: Path,
    monkeypatch,
) -> None:
    settings = _settings(tmp_path)
    observed: dict[str, object] = {}
    credentials = SimpleNamespace(to_json=lambda: '{"refresh_token":"test"}')

    class FakeFlow:
        @classmethod
        def from_client_secrets_file(cls, client_file, *, scopes):
            observed["client_file"] = client_file
            observed["scopes"] = scopes
            return cls()

        def run_local_server(self, **kwargs):
            observed["authorization_options"] = kwargs
            return credentials

    monkeypatch.setattr(google_auth.Settings, "load", lambda: settings)
    monkeypatch.setattr(google_auth, "InstalledAppFlow", FakeFlow)

    google_auth.authorize_drive()

    assert observed["client_file"] == str(settings.google_drive_oauth_client_file)
    assert observed["scopes"] == ("https://www.googleapis.com/auth/drive.file",)
    assert observed["authorization_options"] == {
        "port": 0,
        "access_type": "offline",
        "prompt": "consent",
    }
    assert settings.google_drive_oauth_token_file.read_text(encoding="utf-8") == (
        '{"refresh_token":"test"}'
    )


def test_drive_service_refreshes_and_persists_expired_token(
    tmp_path: Path,
    monkeypatch,
) -> None:
    settings = _settings(tmp_path)
    settings.google_drive_oauth_token_file.parent.mkdir(
        parents=True,
        exist_ok=True,
    )
    settings.google_drive_oauth_token_file.write_text("{}", encoding="utf-8")
    credentials = SimpleNamespace(
        valid=False,
        expired=True,
        refresh_token="refresh-token",
        to_json=lambda: '{"refresh_token":"refreshed"}',
    )

    def refresh(request):
        assert request == "request"
        credentials.valid = True

    credentials.refresh = refresh
    observed: dict[str, object] = {}

    def from_authorized_user_file(token_file, *, scopes):
        observed["token_file"] = token_file
        observed["scopes"] = scopes
        return credentials

    monkeypatch.setattr(
        google_auth.Credentials,
        "from_authorized_user_file",
        staticmethod(from_authorized_user_file),
    )
    monkeypatch.setattr(google_auth, "Request", lambda: "request")
    monkeypatch.setattr(
        google_auth,
        "build",
        lambda api, version, **kwargs: (api, version, kwargs),
    )

    service = google_auth.build_google_drive_service(settings)

    assert service[0:2] == ("drive", "v3")
    assert observed["token_file"] == str(settings.google_drive_oauth_token_file)
    assert observed["scopes"] == ("https://www.googleapis.com/auth/drive.file",)
    assert settings.google_drive_oauth_token_file.read_text(encoding="utf-8") == (
        '{"refresh_token":"refreshed"}'
    )


def test_drive_service_reports_missing_oauth_token(
    tmp_path: Path,
) -> None:
    settings = _settings(tmp_path)

    try:
        google_auth.build_google_drive_service(settings)
    except GoogleIntegrationError as error:
        assert "authorize-drive" in str(error)
    else:
        raise AssertionError("Missing OAuth token should block Drive startup.")

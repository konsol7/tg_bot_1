import logging
import os
import tempfile
from pathlib import Path

import httplib2
from google.auth.exceptions import GoogleAuthError
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google.oauth2 import service_account
from google_auth_httplib2 import AuthorizedHttp
from googleapiclient.discovery import Resource, build
from google_auth_oauthlib.flow import InstalledAppFlow

from tg_request_bot.config import Settings

from .errors import GoogleIntegrationError

logger = logging.getLogger(__name__)

_DRIVE_SCOPES = ("https://www.googleapis.com/auth/drive.file",)
_SHEETS_SCOPES = ("https://www.googleapis.com/auth/spreadsheets",)


def build_google_sheets_service(settings: Settings) -> Resource:
    try:
        credentials = service_account.Credentials.from_service_account_file(
            str(settings.google_service_account_file),
            scopes=_SHEETS_SCOPES,
        )
        return build(
            "sheets",
            "v4",
            http=_authorized_http(credentials),
            cache_discovery=False,
        )
    except Exception as error:
        raise GoogleIntegrationError(
            "Could not initialize the Google Sheets API client."
        ) from error


def build_google_drive_service(settings: Settings) -> Resource:
    try:
        credentials = Credentials.from_authorized_user_file(
            str(settings.google_drive_oauth_token_file),
            scopes=_DRIVE_SCOPES,
        )
    except (OSError, ValueError) as error:
        raise GoogleIntegrationError(
            "Google Drive OAuth is not configured. Run "
            "'uv run tg-request-bot-authorize-drive' first."
        ) from error

    if not credentials.valid:
        if not credentials.expired or not credentials.refresh_token:
            raise GoogleIntegrationError(
                "Google Drive OAuth token is invalid. Run "
                "'uv run tg-request-bot-authorize-drive' again."
            )
        try:
            credentials.refresh(Request())
        except (GoogleAuthError, OSError, ValueError) as error:
            raise GoogleIntegrationError(
                "Could not refresh the Google Drive OAuth token."
            ) from error
        try:
            _save_credentials(settings.google_drive_oauth_token_file, credentials)
        except (OSError, ValueError) as error:
            logger.warning(
                "Could not persist the refreshed Google Drive OAuth token (%s). "
                "The in-memory token will be used for this run.",
                type(error).__name__,
            )

    return build(
        "drive",
        "v3",
        credentials=credentials,
        cache_discovery=False,
    )


def authorize_drive() -> None:
    settings = Settings.load()
    flow = InstalledAppFlow.from_client_secrets_file(
        str(settings.google_drive_oauth_client_file),
        scopes=_DRIVE_SCOPES,
    )
    credentials = flow.run_local_server(
        port=0,
        access_type="offline",
        prompt="consent",
    )
    _save_credentials(settings.google_drive_oauth_token_file, credentials)
    print("Google Drive OAuth authorization completed.")


def _save_credentials(path: Path, credentials: Credentials) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        dir=path.parent,
        prefix=f".{path.name}.",
        suffix=".tmp",
    )
    temporary_path = Path(temporary_name)
    try:
        with os.fdopen(descriptor, mode="w", encoding="utf-8") as temporary_file:
            temporary_file.write(credentials.to_json())
        temporary_path.chmod(0o600)
        os.replace(temporary_path, path)
    finally:
        temporary_path.unlink(missing_ok=True)


def _authorized_http(credentials: service_account.Credentials) -> AuthorizedHttp:
    return AuthorizedHttp(credentials, http=httplib2.Http(timeout=30))

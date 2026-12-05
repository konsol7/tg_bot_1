import httplib2
from google.oauth2 import service_account
from google_auth_httplib2 import AuthorizedHttp
from googleapiclient.discovery import Resource, build

from tg_request_bot.config import Settings

from .errors import GoogleIntegrationError

_SCOPES = (
    "https://www.googleapis.com/auth/drive",
    "https://www.googleapis.com/auth/spreadsheets",
)


def build_google_services(settings: Settings) -> tuple[Resource, Resource]:
    try:
        credentials = service_account.Credentials.from_service_account_file(
            str(settings.google_service_account_file),
            scopes=_SCOPES,
        )
        drive = build(
            "drive",
            "v3",
            http=_authorized_http(credentials),
            cache_discovery=False,
        )
        sheets = build(
            "sheets",
            "v4",
            http=_authorized_http(credentials),
            cache_discovery=False,
        )
    except Exception as error:
        raise GoogleIntegrationError(
            "Could not initialize Google API clients."
        ) from error
    return drive, sheets


def _authorized_http(credentials: service_account.Credentials) -> AuthorizedHttp:
    return AuthorizedHttp(credentials, http=httplib2.Http(timeout=30))

import httplib2
from google.oauth2 import service_account
from google_auth_httplib2 import AuthorizedHttp
from googleapiclient.discovery import Resource, build

from tg_request_bot.config import Settings

from .errors import GoogleIntegrationError

_SCOPES = (
    "https://www.googleapis.com/auth/spreadsheets",
)


def build_google_sheets_service(settings: Settings) -> Resource:
    try:
        credentials = service_account.Credentials.from_service_account_file(
            str(settings.google_service_account_file),
            scopes=_SCOPES,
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


def _authorized_http(credentials: service_account.Credentials) -> AuthorizedHttp:
    return AuthorizedHttp(credentials, http=httplib2.Http(timeout=30))

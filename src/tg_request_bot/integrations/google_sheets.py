from collections.abc import Mapping, Sequence

from googleapiclient.discovery import Resource

from .errors import GoogleIntegrationError

HEADERS = (
    "ID заявки",
    "Создана (UTC)",
    "Имя",
    "Описание задачи",
    "Бюджет",
    "Желаемый срок",
    "Способ связи",
    "Телефон",
    "Email",
    "Telegram ID",
    "Telegram username",
    "Ссылки на файлы",
)


class GoogleSheetsClient:
    def __init__(self, service: Resource, spreadsheet_id: str) -> None:
        self._service = service
        self._spreadsheet_id = spreadsheet_id

    def append_request(
        self,
        request_id: str,
        payload: Mapping[str, object],
        attachment_links: Sequence[str],
    ) -> bool:
        sheet_title = self._first_sheet_title()
        self._ensure_headers(sheet_title)
        quoted_range = _quoted_range(sheet_title, "A2:A")

        try:
            result = (
                self._service.spreadsheets()
                .values()
                .get(
                    spreadsheetId=self._spreadsheet_id,
                    range=quoted_range,
                )
                .execute()
            )
        except Exception as error:
            raise GoogleIntegrationError(
                "Could not check existing request IDs in Google Sheets."
            ) from error
        if not isinstance(result, dict):
            raise GoogleIntegrationError(
                "Google Sheets returned an invalid request ID response."
            )
        existing_ids = result.get("values", [])
        if not isinstance(existing_ids, list):
            raise GoogleIntegrationError(
                "Google Sheets returned invalid request ID data."
            )
        for row in existing_ids:
            if not isinstance(row, list):
                raise GoogleIntegrationError(
                    "Google Sheets returned an invalid request ID row."
                )
            if row and row[0] == request_id:
                return False

        values = _row_values(request_id, payload, attachment_links)
        try:
            (
                self._service.spreadsheets()
                .values()
                .append(
                    spreadsheetId=self._spreadsheet_id,
                    range=_quoted_range(sheet_title, "A:L"),
                    valueInputOption="RAW",
                    insertDataOption="INSERT_ROWS",
                    body={"values": [values]},
                )
                .execute()
            )
        except Exception as error:
            raise GoogleIntegrationError(
                "Could not append the request to Google Sheets."
            ) from error
        return True

    def _first_sheet_title(self) -> str:
        try:
            result = (
                self._service.spreadsheets()
                .get(
                    spreadsheetId=self._spreadsheet_id,
                    fields="sheets(properties(title,index))",
                )
                .execute()
            )
        except Exception as error:
            raise GoogleIntegrationError(
                "Could not read the Google spreadsheet metadata."
            ) from error

        if not isinstance(result, dict):
            raise GoogleIntegrationError(
                "Google Sheets returned invalid spreadsheet metadata."
            )
        sheets = result.get("sheets", [])
        if not isinstance(sheets, list):
            raise GoogleIntegrationError(
                "Google Sheets returned invalid spreadsheet metadata."
            )
        candidates = [
            item.get("properties")
            for item in sheets
            if isinstance(item, dict) and isinstance(item.get("properties"), dict)
        ]
        candidates = sorted(
            (item for item in candidates if item.get("title")),
            key=lambda item: item.get("index", 0),
        )
        if not candidates or not isinstance(candidates[0].get("title"), str):
            raise GoogleIntegrationError(
                "The Google spreadsheet does not contain a usable sheet tab."
            )
        return candidates[0]["title"]

    def _ensure_headers(self, sheet_title: str) -> None:
        header_range = _quoted_range(sheet_title, "A1:L1")
        try:
            result = (
                self._service.spreadsheets()
                .values()
                .get(
                    spreadsheetId=self._spreadsheet_id,
                    range=header_range,
                )
                .execute()
            )
        except Exception as error:
            raise GoogleIntegrationError(
                "Could not read the Google Sheets header row."
            ) from error

        if not isinstance(result, dict):
            raise GoogleIntegrationError(
                "Google Sheets returned an invalid header response."
            )
        rows = result.get("values", [])
        if not isinstance(rows, list):
            raise GoogleIntegrationError(
                "Google Sheets returned an invalid header row."
            )
        if rows and not isinstance(rows[0], list):
            raise GoogleIntegrationError(
                "Google Sheets returned an invalid header row."
            )
        first_row = rows[0] if rows else []
        if not first_row:
            try:
                (
                    self._service.spreadsheets()
                    .values()
                    .update(
                        spreadsheetId=self._spreadsheet_id,
                        range=header_range,
                        valueInputOption="RAW",
                        body={"values": [list(HEADERS)]},
                    )
                    .execute()
                )
            except Exception as error:
                raise GoogleIntegrationError(
                    "Could not initialize the Google Sheets header row."
                ) from error
            return

        if not isinstance(first_row, list) or tuple(first_row) != HEADERS:
            raise GoogleIntegrationError(
                "The first row of the Google sheet must match the request headers."
            )


def _quoted_range(sheet_title: str, cell_range: str) -> str:
    escaped_title = sheet_title.replace("'", "''")
    return f"'{escaped_title}'!{cell_range}"


def _row_values(
    request_id: str,
    payload: Mapping[str, object],
    attachment_links: Sequence[str],
) -> list[str]:
    telegram_id = payload.get("telegram_id")
    return [
        request_id,
        _string(payload.get("created_at")),
        _string(payload.get("name")),
        _string(payload.get("task_description")),
        _string(payload.get("budget")),
        _string(payload.get("deadline")),
        _string(payload.get("contact_method")),
        _string(payload.get("phone")),
        _string(payload.get("email")),
        "" if telegram_id is None else str(telegram_id),
        _string(payload.get("telegram_username")),
        "\n".join(attachment_links),
    ]


def _string(value: object) -> str:
    return "" if value is None else str(value)

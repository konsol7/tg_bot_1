from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from googleapiclient.discovery import Resource

from .errors import GoogleIntegrationError
from tg_request_bot.services.request_admin import (
    RequestEditExpiredError,
    RequestEditNotAllowedError,
    RequestSummary,
)
from tg_request_bot.services.request_status import (
    RequestStatus,
    STATUS_COLORS,
    STATUS_LABELS,
)

LEGACY_HEADERS = (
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
MOSCOW_TIME_HEADER = "Дата и время поступления (Europe/Moscow)"
STATUS_HEADER = "Статус заявки"
HEADERS = (
    LEGACY_HEADERS[0],
    MOSCOW_TIME_HEADER,
    *LEGACY_HEADERS[2:],
    STATUS_HEADER,
)
_MOSCOW = ZoneInfo("Europe/Moscow")
_SHEETS_EPOCH = datetime(1899, 12, 30)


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
        sheet_title, sheet_id, conditional_formats = (
            self._first_sheet_properties()
        )
        self._ensure_headers(sheet_title)
        self._ensure_formatting(sheet_id, conditional_formats)

        try:
            result = (
                self._service.spreadsheets()
                .values()
                .get(
                    spreadsheetId=self._spreadsheet_id,
                    range=_quoted_range(sheet_title, "A2:M"),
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
        existing_rows = result.get("values", [])
        if not isinstance(existing_rows, list):
            raise GoogleIntegrationError(
                "Google Sheets returned invalid request ID data."
            )
        for index, row in enumerate(existing_rows, start=2):
            if not isinstance(row, list):
                raise GoogleIntegrationError(
                    "Google Sheets returned an invalid request ID row."
                )
            if row and row[0] == request_id:
                status = row[12] if len(row) > 12 else ""
                if not status:
                    self._write_status(
                        sheet_title,
                        index,
                        RequestStatus.REGISTERED,
                    )
                return False

        values = _row_values(request_id, payload, attachment_links)
        try:
            (
                self._service.spreadsheets()
                .values()
                .append(
                    spreadsheetId=self._spreadsheet_id,
                    range=_quoted_range(sheet_title, "A:M"),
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

    def update_status(
        self,
        request_id: str,
        status: RequestStatus,
    ) -> tuple[int, bool]:
        sheet_title, sheet_id, conditional_formats = (
            self._first_sheet_properties()
        )
        self._ensure_headers(sheet_title)
        self._ensure_formatting(sheet_id, conditional_formats)
        try:
            result = (
                self._service.spreadsheets()
                .values()
                .get(
                    spreadsheetId=self._spreadsheet_id,
                    range=_quoted_range(sheet_title, "A2:M"),
                    valueRenderOption="UNFORMATTED_VALUE",
                )
                .execute()
            )
        except Exception as error:
            raise GoogleIntegrationError(
                "Could not find the request in Google Sheets."
            ) from error
        if not isinstance(result, dict):
            raise GoogleIntegrationError(
                "Google Sheets returned invalid request status data."
            )
        rows = result.get("values", [])
        if not isinstance(rows, list):
            raise GoogleIntegrationError(
                "Google Sheets returned invalid request status data."
            )

        for index, row in enumerate(rows, start=2):
            if not isinstance(row, list):
                raise GoogleIntegrationError(
                    "Google Sheets returned an invalid request row."
                )
            if not row or row[0] != request_id:
                continue
            client_telegram_id = _telegram_id_from_row(row)
            current_status = row[12] if len(row) > 12 else ""
            if current_status != STATUS_LABELS[status]:
                self._write_status(sheet_title, index, status)
                return client_telegram_id, True
            return client_telegram_id, False

        raise GoogleIntegrationError(
            "The request was not found in Google Sheets."
        )

    def list_recent_requests(self, limit: int = 10) -> list[RequestSummary]:
        if not 1 <= limit <= 50:
            raise ValueError("Request list limit must be between 1 and 50.")
        sheet_title, _, _ = self._first_sheet_properties()
        self._ensure_headers(sheet_title)
        try:
            id_result = (
                self._service.spreadsheets()
                .values()
                .get(
                    spreadsheetId=self._spreadsheet_id,
                    range=_quoted_range(sheet_title, "A2:A"),
                )
                .execute()
            )
        except Exception as error:
            raise GoogleIntegrationError(
                "Could not read recent request IDs from Google Sheets."
            ) from error
        if not isinstance(id_result, dict) or not isinstance(
            id_result.get("values", []),
            list,
        ):
            raise GoogleIntegrationError(
                "Google Sheets returned invalid recent request IDs."
            )

        id_rows = id_result.get("values", [])
        last_row = max(
            (
                index + 2
                for index, row in enumerate(id_rows)
                if isinstance(row, list) and row and row[0]
            ),
            default=1,
        )
        if last_row < 2:
            return []

        first_row = max(2, last_row - limit + 1)
        try:
            result = (
                self._service.spreadsheets()
                .values()
                .get(
                    spreadsheetId=self._spreadsheet_id,
                    range=_quoted_range(
                        sheet_title,
                        f"A{first_row}:M{last_row}",
                    ),
                    valueRenderOption="FORMATTED_VALUE",
                )
                .execute()
            )
        except Exception as error:
            raise GoogleIntegrationError(
                "Could not read recent requests from Google Sheets."
            ) from error
        if not isinstance(result, dict) or not isinstance(
            result.get("values", []),
            list,
        ):
            raise GoogleIntegrationError(
                "Google Sheets returned invalid recent request data."
            )

        requests: list[RequestSummary] = []
        rows = result.get("values", [])
        for row in reversed(rows):
            if not isinstance(row, list):
                raise GoogleIntegrationError(
                    "Google Sheets returned an invalid request row."
                )
            if not row or not isinstance(row[0], str) or not row[0]:
                continue
            requests.append(
                RequestSummary(
                    request_id=row[0],
                    created_at=_cell_text(row, 1),
                    name=_cell_text(row, 2),
                    task_description=_cell_text(row, 3),
                    budget=_cell_text(row, 4),
                    deadline=_cell_text(row, 5),
                    contact_method=_cell_text(row, 6),
                    phone=_cell_text(row, 7),
                    email=_cell_text(row, 8),
                    telegram_id=_cell_text(row, 9),
                    telegram_username=_cell_text(row, 10),
                    attachment_links=_cell_text(row, 11),
                    status=(
                        _cell_text(row, 12)
                        or STATUS_LABELS[RequestStatus.REGISTERED]
                    ),
                )
            )
        return requests

    def list_user_requests(self, telegram_id: int) -> list[RequestSummary]:
        sheet_title, _, _ = self._first_sheet_properties()
        self._ensure_headers(sheet_title)
        try:
            result = (
                self._service.spreadsheets()
                .values()
                .get(
                    spreadsheetId=self._spreadsheet_id,
                    range=_quoted_range(sheet_title, "A2:M"),
                    valueRenderOption="UNFORMATTED_VALUE",
                )
                .execute()
            )
        except Exception as error:
            raise GoogleIntegrationError(
                "Could not read the user's requests from Google Sheets."
            ) from error
        if not isinstance(result, dict) or not isinstance(
            result.get("values", []),
            list,
        ):
            raise GoogleIntegrationError(
                "Google Sheets returned invalid user request data."
            )

        requests: list[RequestSummary] = []
        rows = result.get("values", [])
        for row in rows:
            if not isinstance(row, list):
                raise GoogleIntegrationError(
                    "Google Sheets returned an invalid request row."
                )
            if not row or not isinstance(row[0], str) or not row[0]:
                continue
            try:
                row_telegram_id = _telegram_id_from_row(row)
            except GoogleIntegrationError:
                continue
            if row_telegram_id == telegram_id:
                requests.append(_request_summary(row))
        return list(reversed(requests[-10:]))

    def update_user_request(
        self,
        request_id: str,
        telegram_id: int,
        values: Mapping[str, str],
        attachment_links: Sequence[str],
        *,
        now: datetime | None = None,
    ) -> tuple[RequestSummary, RequestSummary]:
        editable_columns = {
            "name": 2,
            "task_description": 3,
            "budget": 4,
            "deadline": 5,
            "contact_method": 6,
            "phone": 7,
            "email": 8,
            "telegram_username": 10,
        }
        if set(values) - editable_columns.keys():
            raise ValueError("The request update contains an unsupported field.")
        if any(not isinstance(value, str) for value in values.values()):
            raise ValueError("Request update values must be strings.")
        if any(not isinstance(link, str) or not link for link in attachment_links):
            raise ValueError("Request attachment links must be non-empty strings.")

        sheet_title, _, _ = self._first_sheet_properties()
        self._ensure_headers(sheet_title)
        try:
            result = (
                self._service.spreadsheets()
                .values()
                .get(
                    spreadsheetId=self._spreadsheet_id,
                    range=_quoted_range(sheet_title, "A2:M"),
                    valueRenderOption="UNFORMATTED_VALUE",
                )
                .execute()
            )
        except Exception as error:
            raise GoogleIntegrationError(
                "Could not read the request before editing it."
            ) from error
        if not isinstance(result, dict) or not isinstance(
            result.get("values", []),
            list,
        ):
            raise GoogleIntegrationError(
                "Google Sheets returned invalid request edit data."
            )

        rows = result.get("values", [])
        for index, row in enumerate(rows, start=2):
            if not isinstance(row, list):
                raise GoogleIntegrationError(
                    "Google Sheets returned an invalid request row."
                )
            if not row or row[0] != request_id:
                continue
            try:
                owner_id = _telegram_id_from_row(row)
            except GoogleIntegrationError as error:
                raise RequestEditNotAllowedError(
                    "The request is not available for editing."
                ) from error
            if owner_id != telegram_id:
                raise RequestEditNotAllowedError(
                    "The request is not available for editing."
                )

            before = _request_summary(row)
            created_at = before.created_at_utc
            current_time = now or datetime.now(timezone.utc)
            if current_time.tzinfo is None:
                raise ValueError("The current time must include a timezone.")
            if (
                created_at is None
                or current_time.astimezone(timezone.utc) < created_at
                or current_time.astimezone(timezone.utc) - created_at
                > timedelta(hours=48)
            ):
                raise RequestEditExpiredError(
                    "The request can no longer be edited."
                )

            updated_values = {
                field: getattr(before, field)
                for field in editable_columns
            }
            updated_values.update(values)
            required_fields = (
                "name",
                "task_description",
                "budget",
                "deadline",
                "contact_method",
            )
            if any(not updated_values[field].strip() for field in required_fields):
                raise ValueError("Required request fields cannot be empty.")
            if updated_values["contact_method"] not in {
                "telegram",
                "phone",
                "email",
            }:
                raise ValueError("The request contact method is invalid.")

            links = "\n".join(attachment_links)
            after = RequestSummary(
                request_id=before.request_id,
                created_at=before.created_at,
                name=updated_values["name"],
                task_description=updated_values["task_description"],
                budget=updated_values["budget"],
                deadline=updated_values["deadline"],
                contact_method=updated_values["contact_method"],
                phone=updated_values["phone"],
                email=updated_values["email"],
                telegram_id=before.telegram_id,
                telegram_username=updated_values["telegram_username"],
                attachment_links=links,
                status=before.status,
                created_at_utc=created_at,
            )
            updates: list[dict[str, object]] = []
            if any(
                getattr(before, field) != getattr(after, field)
                for field in editable_columns
            ):
                updates.append(
                    {
                        "range": _quoted_range(sheet_title, f"C{index}:I{index}"),
                        "values": [[
                            after.name,
                            after.task_description,
                            after.budget,
                            after.deadline,
                            after.contact_method,
                            after.phone,
                            after.email,
                        ]],
                    }
                )
            if before.telegram_username != after.telegram_username:
                updates.append(
                    {
                        "range": _quoted_range(sheet_title, f"K{index}"),
                        "values": [[after.telegram_username]],
                    }
                )
            if before.attachment_links != after.attachment_links:
                updates.append(
                    {
                        "range": _quoted_range(sheet_title, f"L{index}"),
                        "values": [[after.attachment_links]],
                    }
                )
            if updates:
                try:
                    (
                        self._service.spreadsheets()
                        .values()
                        .batchUpdate(
                            spreadsheetId=self._spreadsheet_id,
                            body={
                                "valueInputOption": "RAW",
                                "data": updates,
                            },
                        )
                        .execute()
                    )
                except Exception as error:
                    raise GoogleIntegrationError(
                        "Could not save the request changes to Google Sheets."
                    ) from error
            return before, after

        raise RequestEditNotAllowedError(
            "The request is not available for editing."
        )

    def _first_sheet_properties(self) -> tuple[str, int, list[dict[str, object]]]:
        try:
            result = (
                self._service.spreadsheets()
                .get(
                    spreadsheetId=self._spreadsheet_id,
                    fields=(
                        "sheets(properties(title,index,sheetId),"
                        "conditionalFormats)"
                    ),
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
            item
            for item in sheets
            if isinstance(item, dict)
            and isinstance(item.get("properties"), dict)
        ]
        candidates = sorted(
            (
                item
                for item in candidates
                if item["properties"].get("title")
            ),
            key=lambda item: item["properties"].get("index", 0),
        )
        if not candidates:
            raise GoogleIntegrationError(
                "The Google spreadsheet does not contain a usable sheet tab."
            )
        sheet = candidates[0]
        properties = sheet["properties"]
        title = properties.get("title")
        sheet_id = properties.get("sheetId")
        conditional_formats = sheet.get("conditionalFormats", [])
        if (
            not isinstance(title, str)
            or not isinstance(sheet_id, int)
            or isinstance(sheet_id, bool)
            or not isinstance(conditional_formats, list)
        ):
            raise GoogleIntegrationError(
                "Google Sheets returned invalid sheet properties."
            )
        return title, sheet_id, conditional_formats

    def _ensure_headers(self, sheet_title: str) -> None:
        header_range = _quoted_range(sheet_title, "A1:M1")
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
            self._update_headers(header_range, list(HEADERS))
            return

        if not isinstance(first_row, list):
            raise GoogleIntegrationError(
                "The first row of the Google sheet must match the request headers."
            )
        if tuple(first_row) == HEADERS:
            return
        if tuple(first_row) != LEGACY_HEADERS:
            raise GoogleIntegrationError(
                "The first row of the Google sheet must match the request headers."
            )

        self._migrate_legacy_timestamps(sheet_title)
        self._update_headers(
            _quoted_range(sheet_title, "B1:M1"),
            list(HEADERS[1:]),
        )

    def _update_headers(self, cell_range: str, values: list[str]) -> None:
        try:
            (
                self._service.spreadsheets()
                .values()
                .update(
                    spreadsheetId=self._spreadsheet_id,
                    range=cell_range,
                    valueInputOption="RAW",
                    body={"values": [values]},
                )
                .execute()
            )
        except Exception as error:
            raise GoogleIntegrationError(
                "Could not initialize the Google Sheets headers."
            ) from error

    def _migrate_legacy_timestamps(self, sheet_title: str) -> None:
        try:
            result = (
                self._service.spreadsheets()
                .values()
                .get(
                    spreadsheetId=self._spreadsheet_id,
                    range=_quoted_range(sheet_title, "B2:B"),
                    valueRenderOption="UNFORMATTED_VALUE",
                )
                .execute()
            )
        except Exception as error:
            raise GoogleIntegrationError(
                "Could not read existing request timestamps."
            ) from error
        if not isinstance(result, dict):
            raise GoogleIntegrationError(
                "Google Sheets returned invalid timestamp data."
            )
        rows = result.get("values", [])
        if not isinstance(rows, list):
            raise GoogleIntegrationError(
                "Google Sheets returned invalid timestamp data."
            )
        converted: list[list[object]] = []
        for row in rows:
            if not isinstance(row, list):
                raise GoogleIntegrationError(
                    "Google Sheets returned an invalid timestamp row."
                )
            value = row[0] if row else ""
            if value == "":
                converted.append([""])
            elif isinstance(value, (int, float)) and not isinstance(value, bool):
                converted.append([float(value)])
            elif isinstance(value, str):
                converted.append([_timestamp_to_sheets_serial(value)])
            else:
                raise GoogleIntegrationError(
                    "An existing request timestamp cannot be migrated safely."
                )
        if not converted:
            return
        try:
            (
                self._service.spreadsheets()
                .values()
                .update(
                    spreadsheetId=self._spreadsheet_id,
                    range=_quoted_range(
                        sheet_title,
                        f"B2:B{len(converted) + 1}",
                    ),
                    valueInputOption="RAW",
                    body={"values": converted},
                )
                .execute()
            )
        except Exception as error:
            raise GoogleIntegrationError(
                "Could not migrate existing request timestamps."
            ) from error

    def _ensure_formatting(
        self,
        sheet_id: int,
        conditional_formats: list[dict[str, object]],
    ) -> None:
        existing_labels: set[str] = set()
        for rule in conditional_formats:
            if not isinstance(rule, dict):
                continue
            boolean_rule = rule.get("booleanRule")
            if not isinstance(boolean_rule, dict):
                continue
            condition = boolean_rule.get("condition")
            if not isinstance(condition, dict) or condition.get("type") != "TEXT_EQ":
                continue
            values = condition.get("values", [])
            if not isinstance(values, list):
                continue
            existing_labels.update(
                value["userEnteredValue"]
                for value in values
                if isinstance(value, dict)
                and isinstance(value.get("userEnteredValue"), str)
            )

        missing_statuses = [
            status
            for status, label in STATUS_LABELS.items()
            if label not in existing_labels
        ]
        if not missing_statuses:
            return

        requests: list[dict[str, object]] = [
            {
                "repeatCell": {
                    "range": {
                        "sheetId": sheet_id,
                        "startColumnIndex": 1,
                        "endColumnIndex": 2,
                    },
                    "cell": {
                        "userEnteredFormat": {
                            "numberFormat": {
                                "type": "DATE_TIME",
                                "pattern": "dd.mm.yyyy hh:mm",
                            }
                        }
                    },
                    "fields": "userEnteredFormat.numberFormat",
                }
            }
        ]
        for status in missing_statuses:
            label = STATUS_LABELS[status]
            red, green, blue = STATUS_COLORS[status]
            requests.append(
                {
                    "addConditionalFormatRule": {
                        "rule": {
                            "ranges": [
                                {
                                    "sheetId": sheet_id,
                                    "startRowIndex": 1,
                                    "startColumnIndex": 12,
                                    "endColumnIndex": 13,
                                }
                            ],
                            "booleanRule": {
                                "condition": {
                                    "type": "TEXT_EQ",
                                    "values": [{"userEnteredValue": label}],
                                },
                                "format": {
                                    "backgroundColor": {
                                        "red": red,
                                        "green": green,
                                        "blue": blue,
                                    },
                                    "textFormat": {
                                        "foregroundColor": {
                                            "red": 0.1,
                                            "green": 0.1,
                                            "blue": 0.1,
                                        },
                                        "bold": True,
                                    },
                                },
                            },
                        },
                        "index": 0,
                    }
                }
            )
        try:
            (
                self._service.spreadsheets()
                .batchUpdate(
                    spreadsheetId=self._spreadsheet_id,
                    body={"requests": requests},
                )
                .execute()
            )
        except Exception as error:
            raise GoogleIntegrationError(
                "Could not format request timestamps and statuses in Sheets."
            ) from error

    def _write_status(
        self,
        sheet_title: str,
        row_number: int,
        status: RequestStatus,
    ) -> None:
        try:
            (
                self._service.spreadsheets()
                .values()
                .update(
                    spreadsheetId=self._spreadsheet_id,
                    range=_quoted_range(sheet_title, f"M{row_number}"),
                    valueInputOption="RAW",
                    body={"values": [[STATUS_LABELS[status]]]},
                )
                .execute()
            )
        except Exception as error:
            raise GoogleIntegrationError(
                "Could not update the request status in Google Sheets."
            ) from error


def _quoted_range(sheet_title: str, cell_range: str) -> str:
    escaped_title = sheet_title.replace("'", "''")
    return f"'{escaped_title}'!{cell_range}"


def _row_values(
    request_id: str,
    payload: Mapping[str, object],
    attachment_links: Sequence[str],
) -> list[object]:
    telegram_id = payload.get("telegram_id")
    return [
        request_id,
        _timestamp_to_sheets_serial(_string(payload.get("created_at"))),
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
        STATUS_LABELS[RequestStatus.REGISTERED],
    ]


def _string(value: object) -> str:
    return "" if value is None else str(value)


def _cell_text(row: list[object], index: int) -> str:
    if index >= len(row) or row[index] is None:
        return ""
    return str(row[index])


def _request_summary(row: list[object]) -> RequestSummary:
    created_at_utc = _sheet_timestamp_to_utc(row[1] if len(row) > 1 else None)
    return RequestSummary(
        request_id=_cell_text(row, 0),
        created_at=created_at_utc.astimezone(_MOSCOW).strftime("%d.%m.%Y %H:%M"),
        name=_cell_text(row, 2),
        task_description=_cell_text(row, 3),
        budget=_cell_text(row, 4),
        deadline=_cell_text(row, 5),
        contact_method=_cell_text(row, 6),
        phone=_cell_text(row, 7),
        email=_cell_text(row, 8),
        telegram_id=_cell_text(row, 9),
        telegram_username=_cell_text(row, 10),
        attachment_links=_cell_text(row, 11),
        status=(
            _cell_text(row, 12)
            or STATUS_LABELS[RequestStatus.REGISTERED]
        ),
        created_at_utc=created_at_utc,
    )


def _sheet_timestamp_to_utc(value: object) -> datetime:
    if isinstance(value, bool):
        raise GoogleIntegrationError(
            "A request timestamp has an invalid value."
        )
    if isinstance(value, (int, float)):
        timestamp = _SHEETS_EPOCH + timedelta(days=float(value))
        return (
            timestamp.replace(tzinfo=_MOSCOW)
            .astimezone(timezone.utc)
            .replace(microsecond=0)
        )
    if isinstance(value, str) and value:
        try:
            timestamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            try:
                timestamp = datetime.strptime(value, "%d.%m.%Y %H:%M")
            except ValueError as error:
                raise GoogleIntegrationError(
                    "A request timestamp is not in a supported format."
                ) from error
        if timestamp.tzinfo is None:
            timestamp = timestamp.replace(tzinfo=_MOSCOW)
        return timestamp.astimezone(timezone.utc)
    raise GoogleIntegrationError("A request timestamp is missing.")


def _timestamp_to_sheets_serial(value: str) -> float:
    try:
        timestamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as error:
        raise GoogleIntegrationError(
            "A request timestamp is not a valid ISO-8601 value."
        ) from error
    if timestamp.tzinfo is None:
        raise GoogleIntegrationError(
            "A request timestamp must include its timezone."
        )
    local_timestamp = timestamp.astimezone(_MOSCOW).replace(tzinfo=None)
    return (local_timestamp - _SHEETS_EPOCH).total_seconds() / 86400


def _telegram_id_from_row(row: list[object]) -> int:
    if len(row) <= 9 or isinstance(row[9], bool):
        raise GoogleIntegrationError(
            "The request has no valid Telegram chat ID for client updates."
        )
    try:
        chat_id = int(row[9])
    except (TypeError, ValueError, OverflowError) as error:
        raise GoogleIntegrationError(
            "The request has no valid Telegram chat ID for client updates."
        ) from error
    if isinstance(row[9], float) and not row[9].is_integer():
        raise GoogleIntegrationError(
            "The request has no valid Telegram chat ID for client updates."
        )
    if chat_id <= 0:
        raise GoogleIntegrationError(
            "The request has no valid Telegram chat ID for client updates."
        )
    return chat_id

from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest

from tg_request_bot.integrations.errors import GoogleIntegrationError
from tg_request_bot.integrations.google_sheets import (
    HEADERS,
    LEGACY_HEADERS,
    GoogleSheetsClient,
)
from tg_request_bot.services.request_status import (
    RequestStatus,
    STATUS_LABELS,
)


class FakeRequest:
    def __init__(self, callback: Callable[[], dict[str, Any]]) -> None:
        self._callback = callback

    def execute(self) -> dict[str, Any]:
        return self._callback()


class FakeValues:
    def __init__(self, parent: "FakeSpreadsheet") -> None:
        self._parent = parent

    def get(
        self,
        *,
        range: str,
        spreadsheetId: str,
        valueRenderOption: str | None = None,
    ) -> FakeRequest:
        _ = valueRenderOption
        assert spreadsheetId == "sheet-id"
        self._parent.ranges.append(range)
        if range.endswith("!A1:M1"):
            values = [self._parent.headers] if self._parent.headers else []
            return FakeRequest(lambda: {"values": values})
        if range.endswith("!A2:A"):
            return FakeRequest(
                lambda: {
                    "values": [[row[0]] if row else [] for row in self._parent.rows]
                }
            )
        if "!A" in range and ":M" in range:
            cell_range = range.rsplit("!", maxsplit=1)[1]
            row_range = cell_range.removeprefix("A").split(":M", maxsplit=1)
            start_row = int(row_range[0])
            end_row = (
                int(row_range[1])
                if row_range[1]
                else len(self._parent.rows) + 1
            )
            return FakeRequest(
                lambda: {
                    "values": self._parent.rows[start_row - 2 : end_row - 1]
                }
            )
        if range.endswith("!B2:B"):
            return FakeRequest(
                lambda: {
                    "values": [
                        [row[1]] if len(row) > 1 else []
                        for row in self._parent.rows
                    ]
                }
            )
        if range.endswith("!A2:M"):
            return FakeRequest(lambda: {"values": self._parent.rows})
        raise AssertionError(f"Unexpected range: {range}")

    def update(
        self,
        *,
        body: dict[str, object],
        range: str,
        spreadsheetId: str,
        valueInputOption: str,
    ) -> FakeRequest:
        assert spreadsheetId == "sheet-id"
        assert valueInputOption == "RAW"
        self._parent.ranges.append(range)

        def update() -> dict[str, Any]:
            matrix = body["values"]
            values = matrix[0]
            if range.endswith("!A1:M1"):
                self._parent.headers = values
            elif range.endswith("!B1:M1"):
                self._parent.headers = [self._parent.headers[0], *values]
            elif "!B2:B" in range:
                for index, row_values in enumerate(matrix):
                    row_index = index
                    while len(self._parent.rows[row_index]) < 2:
                        self._parent.rows[row_index].append("")
                    self._parent.rows[row_index][1] = row_values[0]
            elif "!M" in range:
                row_number = int(range.rsplit("!M", maxsplit=1)[1])
                row_index = row_number - 2
                while len(self._parent.rows[row_index]) < 13:
                    self._parent.rows[row_index].append("")
                self._parent.rows[row_index][12] = values[0]
            else:
                raise AssertionError(f"Unexpected update range: {range}")
            return {}

        return FakeRequest(update)

    def append(
        self,
        *,
        body: dict[str, object],
        spreadsheetId: str,
        range: str,
        valueInputOption: str,
        insertDataOption: str,
    ) -> FakeRequest:
        assert spreadsheetId == "sheet-id"
        assert range.endswith("!A:M")
        assert valueInputOption == "RAW"
        assert insertDataOption == "INSERT_ROWS"
        values = body["values"][0]

        def append() -> dict[str, Any]:
            self._parent.rows.append(values)
            return {}

        return FakeRequest(append)

    def batchUpdate(
        self,
        *,
        body: dict[str, object],
        spreadsheetId: str,
    ) -> FakeRequest:
        assert spreadsheetId == "sheet-id"
        assert body["valueInputOption"] == "RAW"
        updates = body["data"]
        assert isinstance(updates, list)

        def update() -> dict[str, Any]:
            for item in updates:
                assert isinstance(item, dict)
                range_value = item["range"].rsplit("!", maxsplit=1)[1]
                start, end = range_value.split(":") if ":" in range_value else (
                    range_value,
                    range_value,
                )
                start_column = "".join(
                    character for character in start if character.isalpha()
                )
                start_row = int(
                    "".join(character for character in start if character.isdigit())
                )
                end_column = "".join(
                    character for character in end if character.isalpha()
                )
                start_index = _column_index(start_column)
                end_index = _column_index(end_column)
                row_index = start_row - 2
                values = item["values"][0]
                while len(self._parent.rows[row_index]) <= end_index:
                    self._parent.rows[row_index].append("")
                self._parent.rows[row_index][start_index : end_index + 1] = values
            return {}

        return FakeRequest(update)


class FakeSpreadsheet:
    def __init__(
        self,
        title: str,
        headers: list[str] | None = None,
        rows: list[list[object]] | None = None,
    ) -> None:
        self.title = title
        self.headers = headers or []
        self.rows = rows or []
        self.ranges: list[str] = []
        self.batch_requests: list[dict[str, object]] = []
        self.conditional_formats: list[dict[str, object]] = []
        self._values = FakeValues(self)

    def spreadsheets(self) -> "FakeSpreadsheet":
        return self

    def get(self, *, spreadsheetId: str, fields: str) -> FakeRequest:
        assert spreadsheetId == "sheet-id"
        assert fields == (
            "sheets(properties(title,index,sheetId),conditionalFormats)"
        )
        return FakeRequest(
            lambda: {
                "sheets": [
                    {
                        "properties": {
                            "title": self.title,
                            "index": 0,
                            "sheetId": 123,
                        },
                        "conditionalFormats": self.conditional_formats,
                    }
                ]
            }
        )

    def values(self) -> FakeValues:
        return self._values

    def batchUpdate(
        self,
        *,
        body: dict[str, object],
        spreadsheetId: str,
    ) -> FakeRequest:
        assert spreadsheetId == "sheet-id"
        requests = body["requests"]
        assert isinstance(requests, list)
        self.batch_requests.extend(requests)

        def update() -> dict[str, Any]:
            for request in requests:
                if not isinstance(request, dict):
                    continue
                add_rule = request.get("addConditionalFormatRule")
                if isinstance(add_rule, dict):
                    rule = add_rule.get("rule")
                    if isinstance(rule, dict):
                        self.conditional_formats.append(rule)
            return {}

        return FakeRequest(update)


def _column_index(column: str) -> int:
    value = 0
    for character in column:
        value = value * 26 + ord(character.upper()) - ord("A") + 1
    return value - 1


def test_sheets_writes_header_then_only_one_row_per_request_id() -> None:
    service = FakeSpreadsheet("Client's requests")
    client = GoogleSheetsClient(service, "sheet-id")
    payload = {
        "created_at": "2026-12-05T10:00:00+00:00",
        "name": "Анна",
        "task_description": "Нужен сайт",
        "budget": "До 10 000 рублей",
        "deadline": "До недели",
        "contact_method": "email",
        "email": "client@example.com",
        "telegram_id": 42,
    }

    assert client.append_request("request-1", payload, ["https://drive/file"])
    assert not client.append_request("request-1", payload, ["https://drive/file"])

    assert service.headers == list(HEADERS)
    assert len(service.rows) == 1
    assert service.rows[0][0] == "request-1"
    expected_datetime = datetime(2026, 12, 5, 13, 0)
    expected_serial = (
        expected_datetime - datetime(1899, 12, 30)
    ).total_seconds() / 86400
    assert service.rows[0][1] == pytest.approx(expected_serial)
    assert service.rows[0][9] == "42"
    assert service.rows[0][11] == "https://drive/file"
    assert service.rows[0][12] == STATUS_LABELS[RequestStatus.REGISTERED]
    assert "'Client''s requests'!A1:M1" in service.ranges
    conditional_rules = [
        request
        for request in service.batch_requests
        if "addConditionalFormatRule" in request
    ]
    assert len(conditional_rules) == 4
    assert len(service.conditional_formats) == 4


def test_sheets_refuses_to_append_when_header_does_not_match() -> None:
    service = FakeSpreadsheet("Sheet1", ["Name", "Email"])
    client = GoogleSheetsClient(service, "sheet-id")

    with pytest.raises(GoogleIntegrationError, match="first row"):
        client.append_request("request-1", {}, [])

    assert service.rows == []


def test_sheets_migrates_legacy_headers_and_utc_timestamps() -> None:
    service = FakeSpreadsheet(
        "Sheet1",
        headers=list(LEGACY_HEADERS),
        rows=[
            [
                "old-request",
                "2026-12-05T10:00:00+00:00",
                "Анна",
                "Нужен сайт",
                "До 10 000 рублей",
                "До недели",
                "email",
                "",
                "client@example.com",
                "42",
                "",
                "",
            ]
        ],
    )
    client = GoogleSheetsClient(service, "sheet-id")

    client.append_request(
        "request-new",
        {
            "created_at": "2026-12-06T12:00:00+00:00",
            "name": "Клиент",
            "telegram_id": 99,
        },
        [],
    )

    old_local = datetime(2026, 12, 5, 13, 0)
    expected_old_serial = (
        old_local - datetime(1899, 12, 30)
    ).total_seconds() / 86400
    assert service.headers == list(HEADERS)
    assert service.rows[0][1] == pytest.approx(expected_old_serial)
    assert len(service.rows[0]) == 12
    assert service.rows[1][12] == STATUS_LABELS[RequestStatus.REGISTERED]


def test_sheets_status_update_returns_client_id_and_is_idempotent() -> None:
    service = FakeSpreadsheet("Sheet1")
    client = GoogleSheetsClient(service, "sheet-id")
    client.append_request(
        "request-1",
        {
            "created_at": "2026-12-06T12:00:00+00:00",
            "name": "Клиент",
            "telegram_id": 42,
        },
        [],
    )

    assert client.update_status(
        "request-1",
        RequestStatus.IN_PROGRESS,
    ) == (42, True)
    assert service.rows[0][12] == STATUS_LABELS[RequestStatus.IN_PROGRESS]
    assert client.update_status(
        "request-1",
        RequestStatus.IN_PROGRESS,
    ) == (42, False)


def test_sheets_status_update_rejects_missing_request() -> None:
    service = FakeSpreadsheet("Sheet1")
    client = GoogleSheetsClient(service, "sheet-id")

    with pytest.raises(GoogleIntegrationError, match="not found"):
        client.update_status("missing", RequestStatus.COMPLETED)


def test_sheets_lists_recent_requests_newest_first_and_respects_limit() -> None:
    service = FakeSpreadsheet("Sheet1")
    client = GoogleSheetsClient(service, "sheet-id")
    for request_id, name in (
        ("request-1", "Анна"),
        ("request-2", "Борис"),
        ("request-3", "Вера"),
    ):
        client.append_request(
            request_id,
            {
                "created_at": "2026-12-06T12:00:00+00:00",
                "name": name,
                "task_description": f"Задача {name}",
                "contact_method": "email",
                "email": f"{name.lower()}@example.com",
                "telegram_id": 42,
            },
            [],
        )

    requests = client.list_recent_requests(limit=2)

    assert [request.request_id for request in requests] == [
        "request-3",
        "request-2",
    ]
    assert requests[0].name == "Вера"
    assert requests[0].status == STATUS_LABELS[RequestStatus.REGISTERED]
    assert service.ranges[-2:] == [
        "'Sheet1'!A2:A",
        "'Sheet1'!A3:M4",
    ]


def test_sheets_rejects_invalid_recent_request_limit() -> None:
    client = GoogleSheetsClient(FakeSpreadsheet("Sheet1"), "sheet-id")

    with pytest.raises(ValueError, match="between 1 and 50"):
        client.list_recent_requests(limit=0)


def test_sheets_lists_only_requests_for_the_telegram_user() -> None:
    service = FakeSpreadsheet("Sheet1")
    client = GoogleSheetsClient(service, "sheet-id")
    for request_id, telegram_id in (("mine", 42), ("other", 99)):
        client.append_request(
            request_id,
            {
                "created_at": "2026-12-06T12:00:00+00:00",
                "name": request_id,
                "telegram_id": telegram_id,
            },
            [],
        )

    requests = client.list_user_requests(42)

    assert [request.request_id for request in requests] == ["mine"]
    assert requests[0].created_at_utc == datetime(
        2026,
        12,
        6,
        12,
        tzinfo=timezone.utc,
    )


def test_sheets_allows_edits_at_48_hours_and_rejects_other_users() -> None:
    service = FakeSpreadsheet("Sheet1")
    client = GoogleSheetsClient(service, "sheet-id")
    now = datetime(2026, 12, 8, 12, tzinfo=timezone.utc)
    client.append_request(
        "request-1",
        {
            "created_at": (now - timedelta(hours=48)).isoformat(),
            "name": "Анна",
            "task_description": "Сайт",
            "budget": "До 10 000",
            "deadline": "До недели",
            "contact_method": "email",
            "email": "anna@example.com",
            "telegram_id": 42,
        },
        [],
    )

    with pytest.raises(ValueError, match="not available"):
        client.update_user_request(
            "request-1",
            99,
            {"name": "Мария"},
            [],
            now=now,
        )

    before, after = client.update_user_request(
        "request-1",
        42,
        {"name": "Мария"},
        [],
        now=now,
    )

    assert before.name == "Анна"
    assert after.name == "Мария"
    assert service.rows[0][2] == "Мария"
    assert service.rows[0][9] == "42"


def test_sheets_rejects_edits_after_48_hours() -> None:
    service = FakeSpreadsheet("Sheet1")
    client = GoogleSheetsClient(service, "sheet-id")
    now = datetime(2026, 12, 8, 12, tzinfo=timezone.utc)
    client.append_request(
        "request-1",
        {
            "created_at": (now - timedelta(hours=49)).isoformat(),
            "name": "Анна",
            "telegram_id": 42,
        },
        [],
    )

    with pytest.raises(ValueError, match="no longer be edited"):
        client.update_user_request(
            "request-1",
            42,
            {"name": "Мария"},
            [],
            now=now,
        )

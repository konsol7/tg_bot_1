from collections.abc import Callable
from typing import Any

import pytest

from tg_request_bot.integrations.errors import GoogleIntegrationError
from tg_request_bot.integrations.google_sheets import (
    HEADERS,
    GoogleSheetsClient,
)


class FakeRequest:
    def __init__(self, callback: Callable[[], dict[str, Any]]) -> None:
        self._callback = callback

    def execute(self) -> dict[str, Any]:
        return self._callback()


class FakeValues:
    def __init__(self, parent: "FakeSpreadsheet") -> None:
        self._parent = parent

    def get(self, *, range: str, spreadsheetId: str) -> FakeRequest:
        assert spreadsheetId == "sheet-id"
        self._parent.ranges.append(range)
        if range.endswith("!A1:L1"):
            values = [self._parent.headers] if self._parent.headers else []
            return FakeRequest(lambda: {"values": values})
        if range.endswith("!A2:A"):
            return FakeRequest(
                lambda: {"values": [[row[0]] for row in self._parent.rows]}
            )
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
            self._parent.headers = body["values"][0]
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
        assert range.endswith("!A:L")
        assert valueInputOption == "RAW"
        assert insertDataOption == "INSERT_ROWS"
        values = body["values"][0]

        def append() -> dict[str, Any]:
            self._parent.rows.append(values)
            return {}

        return FakeRequest(append)


class FakeSpreadsheet:
    def __init__(self, title: str, headers: list[str] | None = None) -> None:
        self.title = title
        self.headers = headers or []
        self.rows: list[list[str]] = []
        self.ranges: list[str] = []
        self._values = FakeValues(self)

    def spreadsheets(self) -> "FakeSpreadsheet":
        return self

    def get(self, *, spreadsheetId: str, fields: str) -> FakeRequest:
        assert spreadsheetId == "sheet-id"
        assert fields == "sheets(properties(title,index))"
        return FakeRequest(
            lambda: {
                "sheets": [
                    {"properties": {"title": self.title, "index": 0}}
                ]
            }
        )

    def values(self) -> FakeValues:
        return self._values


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
    assert service.rows[0][9] == "42"
    assert service.rows[0][11] == "https://drive/file"
    assert "'Client''s requests'!A1:L1" in service.ranges


def test_sheets_refuses_to_append_when_header_does_not_match() -> None:
    service = FakeSpreadsheet("Sheet1", ["Name", "Email"])
    client = GoogleSheetsClient(service, "sheet-id")

    with pytest.raises(GoogleIntegrationError, match="first row"):
        client.append_request("request-1", {}, [])

    assert service.rows == []

import sqlite3
from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path
from typing import BinaryIO

import pytest
from aiogram.types import InlineKeyboardMarkup

from tg_request_bot.integrations.errors import GoogleIntegrationError
from tg_request_bot.services.attachments import AttachmentMetadata
from tg_request_bot.services.request_admin import (
    RequestEditExpiredError,
    RequestSummary,
)
from tg_request_bot.services.request_submission import (
    RequestSubmissionService,
    build_request_payload,
)
from tg_request_bot.services.request_status import (
    RequestStatus,
    STATUS_LABELS,
)
from tg_request_bot.storage.requests import RequestRepository


class FakeDrive:
    def __init__(self, *, fail_upload: bool = False) -> None:
        self.fail_upload = fail_upload
        self.folder_calls = 0
        self.uploaded: dict[tuple[str, str], str] = {}
        self.uploaded_contents: dict[tuple[str, str], bytes] = {}
        self.trashed: list[tuple[str, str]] = []

    def ensure_request_folder(self, request_id: str) -> str:
        self.folder_calls += 1
        return f"folder-{request_id}"

    def upload_attachment(
        self,
        request_id: str,
        folder_id: str,
        attachment: AttachmentMetadata,
        content: bytes,
    ) -> str:
        if self.fail_upload:
            raise GoogleIntegrationError("Test Drive failure.")
        key = (request_id, attachment["file_unique_id"])
        if key not in self.uploaded:
            self.uploaded[key] = (
                f"https://drive.google.com/{request_id}/{folder_id}/"
                f"{attachment['file_unique_id']}"
            )
            self.uploaded_contents[key] = content
        return self.uploaded[key]

    def trash_request_attachment(self, request_id: str, link: str) -> str:
        self.trashed.append((request_id, link))
        return "old.pdf"


class FakeSheets:
    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.saved: list[str] = []
        self.payloads: list[Mapping[str, object]] = []
        self.attachment_links: list[Sequence[str]] = []
        self.statuses: dict[str, RequestStatus] = {}
        self.client_telegram_id = 10
        self.status_updates: list[tuple[str, RequestStatus]] = []
        self.user_requests: list[RequestSummary] = []

    def append_request(
        self,
        request_id: str,
        payload: Mapping[str, object],
        attachment_links: Sequence[str],
    ) -> bool:
        if self.fail:
            raise GoogleIntegrationError("Test failure.")
        self.saved.append(request_id)
        self.payloads.append(payload)
        self.attachment_links.append(attachment_links)
        self.statuses[request_id] = RequestStatus.REGISTERED
        return True

    def update_status(
        self,
        request_id: str,
        status: RequestStatus,
    ) -> tuple[int, bool]:
        if self.fail:
            raise GoogleIntegrationError("Test failure.")
        changed = self.statuses.get(request_id) != status
        if changed:
            self.statuses[request_id] = status
            self.status_updates.append((request_id, status))
        return self.client_telegram_id, changed

    def list_user_requests(self, telegram_id: int) -> list[RequestSummary]:
        return [
            request
            for request in self.user_requests
            if request.telegram_id == str(telegram_id)
        ]

    def update_user_request(
        self,
        request_id: str,
        telegram_id: int,
        values: Mapping[str, str],
        attachment_links: Sequence[str],
        *,
        now: datetime | None = None,
    ) -> tuple[RequestSummary, RequestSummary]:
        _ = now
        if self.fail:
            raise GoogleIntegrationError("Test failure.")
        before = next(
            request
            for request in self.user_requests
            if request.request_id == request_id
            and request.telegram_id == str(telegram_id)
        )
        after = replace(
            before,
            name=values.get("name", before.name),
            task_description=values.get(
                "task_description",
                before.task_description,
            ),
            budget=values.get("budget", before.budget),
            deadline=values.get("deadline", before.deadline),
            contact_method=values.get(
                "contact_method",
                before.contact_method,
            ),
            phone=values.get("phone", before.phone),
            email=values.get("email", before.email),
            telegram_username=values.get(
                "telegram_username",
                before.telegram_username,
            ),
            attachment_links="\n".join(attachment_links),
        )
        self.user_requests = [
            after if request.request_id == request_id else request
            for request in self.user_requests
        ]
        return before, after


class FakeTelegramFile:
    file_path = "telegram/path"


class FakeBot:
    def __init__(self, content: bytes) -> None:
        self.content = content
        self.requested_file_ids: list[str] = []
        self.notifications: list[
            tuple[int, str, InlineKeyboardMarkup | None]
        ] = []
        self.fail_notifications = False

    async def get_file(
        self,
        file_id: str,
        request_timeout: int | None = None,
    ) -> FakeTelegramFile:
        assert request_timeout is None
        self.requested_file_ids.append(file_id)
        return FakeTelegramFile()

    async def download_file(
        self,
        file_path: str | Path,
        destination: BinaryIO | Path | str | None = None,
        timeout: int = 30,
        chunk_size: int = 65536,
        seek: bool = True,
    ) -> BinaryIO | None:
        assert file_path == "telegram/path"
        assert isinstance(destination, BytesIO)
        assert timeout == 60
        assert chunk_size == 65536
        assert seek is True
        destination.write(self.content)
        return destination

    async def send_message(
        self,
        chat_id: int,
        text: str,
        reply_markup: InlineKeyboardMarkup | None = None,
    ) -> object:
        if self.fail_notifications:
            raise RuntimeError("Simulated Telegram notification failure.")
        self.notifications.append((chat_id, text, reply_markup))
        return object()


def _payload(file_content: bytes | None = None) -> dict[str, object]:
    attachments = []
    if file_content is not None:
        attachments.append(
            {
                "file_id": "telegram-id",
                "file_unique_id": "unique-id",
                "file_name": "brief.pdf",
                "file_size": len(file_content),
                "mime_type": "application/pdf",
                "kind": "document",
            }
        )
    return build_request_payload(
        {
            "name": "Анна",
            "task_description": "Нужен сайт компании",
            "budget": "До 10 000 рублей",
            "deadline": "До недели",
            "contact_method": "email",
            "email": "client@example.com",
            "telegram_id": 10,
            "attachments": attachments,
        },
        "request-1",
        "2026-12-05T10:00:00+00:00",
    )


def _service(
    tmp_path: Path,
    *,
    fail_sheets: bool = False,
) -> tuple[
    RequestSubmissionService,
    RequestRepository,
    FakeDrive,
    FakeSheets,
]:
    repository = RequestRepository(tmp_path / "requests.sqlite3")
    repository.initialize()
    drive = FakeDrive()
    sheets = FakeSheets(fail=fail_sheets)
    service = RequestSubmissionService(
        repository,
        drive,
        sheets,
        owner_telegram_id=123456,
        max_file_size_mb=20,
    )
    return service, repository, drive, sheets


@pytest.mark.asyncio
async def test_submission_downloads_and_checks_files_before_saving(
    tmp_path: Path,
) -> None:
    content = b"%PDF-1.7\n"
    service, repository, drive, sheets = _service(tmp_path)
    bot = FakeBot(content)
    payload = _payload(content)

    result = await service.submit("request-1", payload, bot)
    repeated = await service.submit("request-1", payload, bot)

    assert result.status == "saved"
    assert repeated.status == "saved"
    queued = repository.get("request-1")
    assert queued is not None
    assert queued.status == "completed"
    assert queued.payload == {}
    assert drive.uploaded == {
        ("request-1", "unique-id"): (
            "https://drive.google.com/request-1/folder-request-1/unique-id"
        )
    }
    assert drive.uploaded_contents == {("request-1", "unique-id"): content}
    assert sheets.saved == ["request-1"]
    assert bot.requested_file_ids == ["telegram-id"]
    assert len(bot.notifications) == 1
    assert bot.notifications[0][0] == 123456
    assert "Новая заявка request-1" in bot.notifications[0][1]
    assert "Зарегистрирована" in bot.notifications[0][1]
    assert bot.notifications[0][2] is not None
    keyboard = bot.notifications[0][2]
    assert len(keyboard.inline_keyboard) == 2
    assert keyboard.inline_keyboard[0][0].callback_data == "s:request-1:registered"
    assert sheets.attachment_links == [
        [
            "https://drive.google.com/request-1/folder-request-1/unique-id"
        ]
    ]


@pytest.mark.asyncio
async def test_user_edit_saves_changes_trashes_removed_files_and_notifies_owner(
    tmp_path: Path,
) -> None:
    service, _, drive, sheets = _service(tmp_path)
    old_link = "https://drive.google.com/file/d/old-file/view"
    created_at_utc = datetime.now(timezone.utc) - timedelta(hours=1)
    sheets.user_requests = [
        RequestSummary(
            request_id="request-1",
            created_at=created_at_utc.astimezone().strftime("%d.%m.%Y %H:%M"),
            name="Анна",
            task_description="Сайт",
            budget="До 10 000",
            deadline="До недели",
            contact_method="email",
            phone="",
            email="anna@example.com",
            telegram_id="10",
            telegram_username="anna",
            attachment_links=old_link,
            status=STATUS_LABELS[RequestStatus.REGISTERED],
            created_at_utc=created_at_utc,
        )
    ]
    bot = FakeBot(b"%PDF-1.7\n")
    attachment: AttachmentMetadata = {
        "file_id": "telegram-new-file",
        "file_unique_id": "new-unique-id",
        "file_name": "new-brief.pdf",
        "file_size": len(bot.content),
        "mime_type": "application/pdf",
        "kind": "document",
    }

    result = await service.update_user_request(
        "request-1",
        10,
        {"name": "Мария"},
        [attachment],
        [old_link],
        bot,
    )

    assert result.changed is True
    assert result.owner_notified is True
    assert drive.trashed == [("request-1", old_link)]
    assert sheets.user_requests[0].name == "Мария"
    assert "new-unique-id" in sheets.user_requests[0].attachment_links
    assert "new-brief.pdf" in bot.notifications[0][1]
    assert "old.pdf" in bot.notifications[0][1]
    assert "Анна" in bot.notifications[0][1]
    assert "Мария" in bot.notifications[0][1]


@pytest.mark.asyncio
async def test_expired_request_is_rejected_before_uploading_new_attachments(
    tmp_path: Path,
) -> None:
    service, _, drive, sheets = _service(tmp_path)
    sheets.user_requests = [
        RequestSummary(
            request_id="request-1",
            created_at="old",
            name="Анна",
            task_description="Сайт",
            budget="До 10 000",
            deadline="До недели",
            contact_method="email",
            phone="",
            email="anna@example.com",
            telegram_id="10",
            telegram_username="anna",
            attachment_links="",
            status=STATUS_LABELS[RequestStatus.REGISTERED],
            created_at_utc=datetime.now(timezone.utc) - timedelta(hours=49),
        )
    ]
    bot = FakeBot(b"%PDF-1.7\n")
    attachment: AttachmentMetadata = {
        "file_id": "telegram-new-file",
        "file_unique_id": "new-unique-id",
        "file_name": "new-brief.pdf",
        "file_size": len(bot.content),
        "mime_type": "application/pdf",
        "kind": "document",
    }

    with pytest.raises(RequestEditExpiredError):
        await service.update_user_request(
            "request-1",
            10,
            {"name": "Мария"},
            [attachment],
            [],
            bot,
        )

    assert drive.folder_calls == 0
    assert bot.requested_file_ids == []


@pytest.mark.asyncio
async def test_google_failure_keeps_request_in_retry_queue(
    tmp_path: Path,
) -> None:
    service, repository, _, sheets = _service(tmp_path, fail_sheets=True)
    result = await service.submit(
        "request-1",
        _payload(),
        FakeBot(b""),
    )

    queued = repository.get("request-1")
    assert result.status == "queued"
    assert queued is not None
    assert queued.status == "pending"
    assert queued.attempts == 1

    sheets.fail = False
    with sqlite3.connect(tmp_path / "requests.sqlite3") as connection:
        connection.execute(
            "UPDATE requests SET next_attempt_at = ? WHERE request_id = ?",
            ("2000-01-01T00:00:00+00:00", "request-1"),
        )

    bot = FakeBot(b"")
    await service.sync_pending(bot)

    completed = repository.get("request-1")
    assert completed is not None
    assert completed.status == "completed"
    assert completed.owner_notified_at is not None
    assert sheets.saved == ["request-1"]
    assert len(bot.notifications) == 1


@pytest.mark.asyncio
async def test_status_change_notifies_client_only_when_status_changes(
    tmp_path: Path,
) -> None:
    service, _, _, sheets = _service(tmp_path)
    bot = FakeBot(b"")
    result = await service.submit("request-1", _payload(), bot)
    assert result.status == "saved"
    initial_notifications = len(bot.notifications)

    changed = await service.update_request_status(
        "request-1",
        RequestStatus.IN_PROGRESS,
        bot,
    )
    repeated = await service.update_request_status(
        "request-1",
        RequestStatus.IN_PROGRESS,
        bot,
    )

    assert changed.changed is True
    assert changed.client_notified is True
    assert repeated.changed is False
    assert repeated.client_notified is False
    assert len(bot.notifications) == initial_notifications + 1
    client_chat_id, message, reply_markup = bot.notifications[-1]
    assert client_chat_id == sheets.client_telegram_id
    assert "🟠" in message
    assert STATUS_LABELS[RequestStatus.IN_PROGRESS] in message
    assert reply_markup is None
    assert sheets.status_updates == [
        ("request-1", RequestStatus.IN_PROGRESS)
    ]


@pytest.mark.asyncio
async def test_status_is_saved_when_client_notification_fails(
    tmp_path: Path,
) -> None:
    service, _, _, sheets = _service(tmp_path)
    bot = FakeBot(b"")
    await service.submit("request-1", _payload(), bot)
    bot.fail_notifications = True

    result = await service.update_request_status(
        "request-1",
        RequestStatus.COMPLETED,
        bot,
    )

    assert result.changed is True
    assert result.client_notified is False
    assert sheets.statuses["request-1"] == RequestStatus.COMPLETED


@pytest.mark.asyncio
async def test_invalid_file_content_is_rejected_without_drive_upload(
    tmp_path: Path,
) -> None:
    content = b"not a pdf"
    service, repository, drive, sheets = _service(tmp_path)
    result = await service.submit(
        "request-1",
        _payload(content),
        FakeBot(content),
    )

    queued = repository.get("request-1")
    assert result.status == "rejected"
    assert queued is not None
    assert queued.status == "failed"
    assert queued.payload == {}
    assert drive.folder_calls == 0
    assert not drive.uploaded
    assert sheets.saved == []


@pytest.mark.asyncio
async def test_repeated_submission_of_rejected_request_stays_rejected(
    tmp_path: Path,
) -> None:
    content = b"not a pdf"
    service, repository, drive, sheets = _service(tmp_path)
    bot = FakeBot(content)
    payload = _payload(content)

    first = await service.submit("request-1", payload, bot)
    repeated = await service.submit("request-1", payload, bot)

    queued = repository.get("request-1")
    assert first.status == "rejected"
    assert repeated.status == "rejected"
    assert queued is not None
    assert queued.status == "failed"
    assert queued.payload == {}
    assert drive.folder_calls == 0
    assert not drive.uploaded
    assert sheets.saved == []


@pytest.mark.asyncio
async def test_drive_failure_queues_request_then_retries(
    tmp_path: Path,
) -> None:
    content = b"%PDF-1.7\n"
    service, repository, drive, sheets = _service(tmp_path)
    drive.fail_upload = True
    bot = FakeBot(content)

    result = await service.submit("request-1", _payload(content), bot)

    pending = repository.get("request-1")
    assert result.status == "queued"
    assert pending is not None
    assert pending.status == "pending"
    assert pending.attempts == 1
    assert sheets.saved == []

    drive.fail_upload = False
    with sqlite3.connect(tmp_path / "requests.sqlite3") as connection:
        connection.execute(
            "UPDATE requests SET next_attempt_at = ? WHERE request_id = ?",
            ("2000-01-01T00:00:00+00:00", "request-1"),
        )

    await service.sync_pending(bot)

    completed = repository.get("request-1")
    assert completed is not None
    assert completed.status == "completed"
    assert sheets.saved == ["request-1"]
    assert len(drive.uploaded) == 1


@pytest.mark.asyncio
async def test_sheet_retry_reuses_existing_drive_upload(
    tmp_path: Path,
) -> None:
    content = b"%PDF-1.7\n"
    service, repository, drive, sheets = _service(
        tmp_path,
        fail_sheets=True,
    )
    payload = _payload(content)
    bot = FakeBot(content)

    first = await service.submit("request-1", payload, bot)
    assert first.status == "queued"
    assert len(drive.uploaded) == 1
    assert sheets.saved == []

    sheets.fail = False
    with sqlite3.connect(tmp_path / "requests.sqlite3") as connection:
        connection.execute(
            "UPDATE requests SET next_attempt_at = ? WHERE request_id = ?",
            ("2000-01-01T00:00:00+00:00", "request-1"),
        )

    await service.sync_pending(bot)

    completed = repository.get("request-1")
    assert completed is not None
    assert completed.status == "completed"
    assert len(drive.uploaded) == 1
    assert len(sheets.saved) == 1


@pytest.mark.asyncio
async def test_notification_failure_retries_without_adding_a_second_sheet_row(
    tmp_path: Path,
) -> None:
    service, repository, _, sheets = _service(tmp_path)
    bot = FakeBot(b"")
    bot.fail_notifications = True

    result = await service.submit("request-1", _payload(), bot)

    pending = repository.get("request-1")
    assert result.status == "saved"
    assert pending is not None
    assert pending.status == "completed"
    assert pending.owner_notified_at is None
    assert pending.notification_attempts == 1
    assert sheets.saved == ["request-1"]

    bot.fail_notifications = False
    with sqlite3.connect(tmp_path / "requests.sqlite3") as connection:
        connection.execute(
            "UPDATE requests SET next_notification_at = ? WHERE request_id = ?",
            ("2000-01-01T00:00:00+00:00", "request-1"),
        )

    await service.sync_owner_notifications(bot)

    notified = repository.get("request-1")
    assert notified is not None
    assert notified.owner_notified_at is not None
    assert notified.payload == {}
    assert len(bot.notifications) == 1
    assert sheets.saved == ["request-1"]

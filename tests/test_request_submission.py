import sqlite3
from collections.abc import Mapping, Sequence
from io import BytesIO
from pathlib import Path
from typing import BinaryIO

import pytest
from aiogram.types import FSInputFile

from tg_request_bot.integrations.errors import GoogleIntegrationError
from tg_request_bot.services.attachments import AttachmentMetadata
from tg_request_bot.services.request_submission import (
    RequestSubmissionService,
    build_request_payload,
)
from tg_request_bot.storage.attachments import LocalAttachmentStore
from tg_request_bot.storage.requests import RequestRepository


class FakeSheets:
    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.saved: list[str] = []
        self.payloads: list[Mapping[str, object]] = []
        self.attachment_links: list[Sequence[str]] = []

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
        return True


class FakeTelegramFile:
    file_path = "telegram/path"


class FakeBot:
    def __init__(self, content: bytes) -> None:
        self.content = content
        self.requested_file_ids: list[str] = []
        self.notifications: list[tuple[int, str]] = []
        self.documents: list[tuple[int, str, bytes]] = []
        self.fail_notifications = False
        self.fail_documents = False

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

    async def send_message(self, chat_id: int, text: str) -> object:
        if self.fail_notifications:
            raise RuntimeError("Simulated Telegram notification failure.")
        self.notifications.append((chat_id, text))
        return object()

    async def send_document(
        self,
        chat_id: int,
        document: FSInputFile,
        caption: str,
    ) -> object:
        if self.fail_documents:
            raise RuntimeError("Simulated Telegram document failure.")
        path = Path(document.path)
        self.documents.append((chat_id, caption, path.read_bytes()))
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
    max_storage_bytes: int = 1024**3,
) -> tuple[
    RequestSubmissionService,
    RequestRepository,
    LocalAttachmentStore,
    FakeSheets,
]:
    repository = RequestRepository(tmp_path / "requests.sqlite3")
    repository.initialize()
    attachment_store = LocalAttachmentStore(
        tmp_path / "attachments",
        max_storage_bytes=max_storage_bytes,
        retention_days=30,
    )
    sheets = FakeSheets(fail=fail_sheets)
    service = RequestSubmissionService(
        repository,
        sheets,
        attachment_store,
        owner_telegram_id=123456,
        max_file_size_mb=20,
    )
    return service, repository, attachment_store, sheets


@pytest.mark.asyncio
async def test_submission_downloads_and_checks_files_before_saving(
    tmp_path: Path,
) -> None:
    content = b"%PDF-1.7\n"
    service, repository, attachment_store, sheets = _service(tmp_path)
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
    attachment = payload["attachments"][0]
    stored_path = attachment_store.path_for("request-1", attachment)
    assert stored_path.read_bytes() == content
    assert bot.documents == [
        (123456, "Заявка request-1; файл 1/1: brief.pdf", content)
    ]
    assert sheets.saved == ["request-1"]
    assert bot.requested_file_ids == ["telegram-id"]
    assert len(bot.notifications) == 1
    assert bot.notifications[0][0] == 123456
    assert "Новая заявка request-1" in bot.notifications[0][1]
    assert sheets.attachment_links == [[]]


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
async def test_invalid_file_content_is_rejected_without_drive_upload(
    tmp_path: Path,
) -> None:
    content = b"not a pdf"
    service, repository, attachment_store, sheets = _service(tmp_path)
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
    assert attachment_store._used_bytes() == 0
    assert sheets.saved == []


@pytest.mark.asyncio
async def test_repeated_submission_of_rejected_request_stays_rejected(
    tmp_path: Path,
) -> None:
    content = b"not a pdf"
    service, repository, attachment_store, sheets = _service(tmp_path)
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
    assert attachment_store._used_bytes() == 0
    assert sheets.saved == []


@pytest.mark.asyncio
async def test_storage_limit_queues_request_then_retries_after_space_is_freed(
    tmp_path: Path,
) -> None:
    content = b"%PDF-1.7\n"
    service, repository, attachment_store, sheets = _service(
        tmp_path,
        max_storage_bytes=10,
    )
    existing_attachment: AttachmentMetadata = {
        "file_id": "old-file",
        "file_unique_id": "old-unique",
        "file_name": "old.txt",
        "file_size": 6,
        "mime_type": "text/plain",
        "kind": "document",
    }
    attachment_store.save("old-request", existing_attachment, b"123456")
    bot = FakeBot(content)

    result = await service.submit("request-1", _payload(content), bot)

    pending = repository.get("request-1")
    assert result.status == "queued"
    assert pending is not None
    assert pending.status == "pending"
    assert pending.attempts == 1
    assert sheets.saved == []

    attachment_store.discard_request("old-request")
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
    assert len(bot.documents) == 1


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


@pytest.mark.asyncio
async def test_document_delivery_failure_retries_and_marks_retention_after_success(
    tmp_path: Path,
) -> None:
    content = b"%PDF-1.7\n"
    service, repository, attachment_store, sheets = _service(tmp_path)
    bot = FakeBot(content)
    bot.fail_documents = True

    result = await service.submit("request-1", _payload(content), bot)

    pending = repository.get("request-1")
    assert result.status == "saved"
    assert pending is not None
    assert pending.owner_notified_at is None
    assert pending.notification_attempts == 1
    stored_path = attachment_store.path_for(
        "request-1",
        _payload(content)["attachments"][0],
    )
    assert stored_path.exists()
    assert not (stored_path.parent / ".delivered").exists()
    assert sheets.saved == ["request-1"]

    bot.fail_documents = False
    with sqlite3.connect(tmp_path / "requests.sqlite3") as connection:
        connection.execute(
            "UPDATE requests SET next_notification_at = ? WHERE request_id = ?",
            ("2000-01-01T00:00:00+00:00", "request-1"),
        )

    await service.sync_owner_notifications(bot)

    notified = repository.get("request-1")
    assert notified is not None
    assert notified.owner_notified_at is not None
    assert (stored_path.parent / ".delivered").is_file()
    assert bot.documents == [
        (123456, "Заявка request-1; файл 1/1: brief.pdf", content)
    ]
    assert sheets.saved == ["request-1"]

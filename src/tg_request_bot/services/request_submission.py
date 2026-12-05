import asyncio
import logging
import sqlite3
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from typing import BinaryIO, Literal, Protocol

from aiogram.types import FSInputFile

from tg_request_bot.integrations.errors import GoogleIntegrationError
from tg_request_bot.services.attachments import (
    AttachmentMetadata,
    AttachmentValidationError,
    validate_file_content,
)
from tg_request_bot.services.notifications import format_owner_notification
from tg_request_bot.storage.attachments import (
    AttachmentStorageError,
    LocalAttachmentStore,
)
from tg_request_bot.storage.requests import (
    QueuedRequest,
    RequestRepository,
    RequestStoreError,
)

logger = logging.getLogger(__name__)

SubmissionStatus = Literal["saved", "queued", "rejected"]


class TelegramFile(Protocol):
    file_path: str | None


class TelegramFileClient(Protocol):
    async def get_file(
        self,
        file_id: str,
        request_timeout: int | None = None,
    ) -> TelegramFile: ...

    async def download_file(
        self,
        file_path: str | Path,
        destination: BinaryIO | Path | str | None = None,
        timeout: int = 30,
        chunk_size: int = 65536,
        seek: bool = True,
    ) -> BinaryIO | None: ...

    async def send_message(self, chat_id: int, text: str) -> object: ...

    async def send_document(
        self,
        chat_id: int,
        document: FSInputFile,
        caption: str,
    ) -> object: ...


class SheetsClient(Protocol):
    def append_request(
        self,
        request_id: str,
        payload: Mapping[str, object],
        attachment_links: Sequence[str],
    ) -> bool: ...


@dataclass(frozen=True, slots=True)
class SubmissionResult:
    status: SubmissionStatus
    message: str | None = None


class SubmissionSyncError(RuntimeError):
    """Raised when Telegram file retrieval cannot be completed."""


class RequestSubmissionService:
    def __init__(
        self,
        repository: RequestRepository,
        sheets: SheetsClient,
        attachment_store: LocalAttachmentStore,
        *,
        owner_telegram_id: int,
        max_file_size_mb: int,
        retry_interval_seconds: int = 30,
    ) -> None:
        self._repository = repository
        self._sheets = sheets
        self._attachment_store = attachment_store
        self._owner_telegram_id = owner_telegram_id
        self._max_file_size = max_file_size_mb * 1024 * 1024
        self._retry_interval_seconds = retry_interval_seconds
        self._sync_lock = asyncio.Lock()

    async def submit(
        self,
        request_id: str,
        payload: dict[str, object],
        bot: TelegramFileClient,
    ) -> SubmissionResult:
        await asyncio.to_thread(self._repository.enqueue, request_id, payload)
        async with self._sync_lock:
            try:
                await self._synchronize_locked(request_id, bot)
            except AttachmentValidationError as error:
                try:
                    await asyncio.to_thread(
                        self._attachment_store.discard_request,
                        request_id,
                    )
                except AttachmentStorageError as cleanup_error:
                    logger.error(
                        "Could not remove rejected request %s attachments (%s).",
                        request_id,
                        type(cleanup_error).__name__,
                    )
                await asyncio.to_thread(
                    self._repository.mark_failed,
                    request_id,
                    type(error).__name__,
                )
                return SubmissionResult("rejected", str(error))
            except (
                AttachmentStorageError,
                GoogleIntegrationError,
                SubmissionSyncError,
            ) as error:
                await asyncio.to_thread(
                    self._repository.schedule_retry,
                    request_id,
                    type(error).__name__,
                )
                logger.warning(
                    "Request %s queued after synchronization failure (%s): %s",
                    request_id,
                    type(error).__name__,
                    error,
                )
                return SubmissionResult("queued")
            await self._notify_owner_locked(request_id, bot)
        return SubmissionResult("saved")

    async def sync_pending(self, bot: TelegramFileClient) -> None:
        try:
            removed = await asyncio.to_thread(
                self._attachment_store.cleanup_expired
            )
            if removed:
                logger.info("Removed %s expired attachment sets.", removed)
        except AttachmentStorageError as error:
            logger.error(
                "Attachment cleanup failed (%s).",
                type(error).__name__,
            )
        requests = await asyncio.to_thread(self._repository.list_pending)
        for request in requests:
            async with self._sync_lock:
                await self._sync_queued_request(request, bot)
        await self.sync_owner_notifications(bot)

    async def sync_owner_notifications(self, bot: TelegramFileClient) -> None:
        requests = await asyncio.to_thread(
            self._repository.list_notifications_pending
        )
        for request in requests:
            async with self._sync_lock:
                await self._notify_owner_locked(
                    request.request_id,
                    bot,
                    allow_retry=True,
                )

    async def retry_pending_forever(self, bot: TelegramFileClient) -> None:
        while True:
            try:
                await self.sync_pending(bot)
            except (RequestStoreError, sqlite3.Error) as error:
                logger.error(
                    "Request queue polling failed (%s).",
                    type(error).__name__,
                )
            await asyncio.sleep(self._retry_interval_seconds)

    async def _sync_queued_request(
        self,
        request: QueuedRequest,
        bot: TelegramFileClient,
    ) -> None:
        try:
            await self._synchronize_locked(request.request_id, bot)
        except AttachmentValidationError as error:
            try:
                await asyncio.to_thread(
                    self._attachment_store.discard_request,
                    request.request_id,
                )
            except AttachmentStorageError as cleanup_error:
                logger.error(
                    "Could not remove rejected request %s attachments (%s).",
                    request.request_id,
                    type(cleanup_error).__name__,
                )
            await asyncio.to_thread(
                self._repository.mark_failed,
                request.request_id,
                type(error).__name__,
            )
            logger.warning(
                "Request %s failed attachment validation (%s).",
                request.request_id,
                type(error).__name__,
            )
        except (
            AttachmentStorageError,
            GoogleIntegrationError,
            SubmissionSyncError,
        ) as error:
            await asyncio.to_thread(
                self._repository.schedule_retry,
                request.request_id,
                type(error).__name__,
            )
            logger.warning(
                "Request %s synchronization will retry (%s): %s",
                request.request_id,
                type(error).__name__,
                error,
            )

    async def _synchronize_locked(
        self,
        request_id: str,
        bot: TelegramFileClient,
    ) -> None:
        request = await asyncio.to_thread(self._repository.get, request_id)
        if request is None:
            raise RuntimeError("The queued request does not exist.")
        if request.status == "completed":
            return
        if request.status == "failed":
            raise AttachmentValidationError(
                "Эта заявка уже отклонена из-за некорректного вложения."
            )

        payload = request.payload
        raw_attachments = payload.get("attachments", [])
        if not isinstance(raw_attachments, list):
            raise AttachmentValidationError(
                "Список вложений заявки имеет неверный формат."
            )

        for raw_attachment in raw_attachments:
            attachment = _attachment_metadata(raw_attachment)
            existing_path = await asyncio.to_thread(
                self._attachment_store.existing_path,
                request_id,
                attachment,
            )
            if existing_path is not None:
                continue
            content = await self._download_attachment(bot, attachment)
            if len(content) > self._max_file_size:
                raise AttachmentValidationError(
                    "Файл после скачивания превысил допустимый размер."
                )
            if len(content) != attachment["file_size"]:
                raise AttachmentValidationError(
                    "Размер скачанного файла не совпал с размером при отправке."
                )
            validate_file_content(attachment["file_name"], content)
            await asyncio.to_thread(
                self._attachment_store.save,
                request_id,
                attachment,
                content,
            )

        await asyncio.to_thread(
            self._sheets.append_request,
            request_id,
            payload,
            [],
        )
        await asyncio.to_thread(
            self._repository.mark_completed,
            request_id,
            [],
        )

    async def _notify_owner_locked(
        self,
        request_id: str,
        bot: TelegramFileClient,
        *,
        allow_retry: bool = False,
    ) -> None:
        request = await asyncio.to_thread(self._repository.get, request_id)
        if (
            request is None
            or request.status != "completed"
            or request.owner_notified_at is not None
            or (request.notification_attempts > 0 and not allow_retry)
        ):
            return

        notification = format_owner_notification(request.payload)
        try:
            await asyncio.wait_for(
                bot.send_message(self._owner_telegram_id, notification),
                timeout=15,
            )
            raw_attachments = request.payload.get("attachments", [])
            if not isinstance(raw_attachments, list):
                raise AttachmentStorageError(
                    "The stored attachment list is invalid."
                )
            attachment_links = request.payload.get("attachment_links", [])
            if not isinstance(attachment_links, list):
                raise AttachmentStorageError(
                    "The stored attachment links are invalid."
                )
            local_attachments = [] if attachment_links else raw_attachments
            for index, raw_attachment in enumerate(local_attachments, start=1):
                attachment = _attachment_metadata(raw_attachment)
                path = await asyncio.to_thread(
                    self._attachment_store.path_for,
                    request_id,
                    attachment,
                )
                await asyncio.wait_for(
                    bot.send_document(
                        self._owner_telegram_id,
                        FSInputFile(path, filename=attachment["file_name"]),
                        caption=(
                            f"Заявка {request_id}; файл "
                            f"{index}/{len(local_attachments)}: "
                            f"{attachment['file_name']}"
                        ),
                    ),
                    timeout=60,
                )
            if local_attachments:
                await asyncio.to_thread(
                    self._attachment_store.mark_delivered,
                    request_id,
                )
        except Exception as error:
            await self._schedule_notification_retry(
                request_id,
                type(error).__name__,
            )
            logger.warning(
                "Owner notification for request %s will retry (%s).",
                request_id,
                type(error).__name__,
            )
            return

        try:
            await asyncio.to_thread(
                self._repository.mark_owner_notified,
                request_id,
            )
        except (RequestStoreError, sqlite3.Error) as error:
            logger.error(
                "Owner notification for request %s was sent but not marked (%s).",
                request_id,
                type(error).__name__,
            )
            await self._schedule_notification_retry(
                request_id,
                type(error).__name__,
            )

    async def _schedule_notification_retry(
        self,
        request_id: str,
        error_code: str,
    ) -> None:
        try:
            await asyncio.to_thread(
                self._repository.schedule_notification_retry,
                request_id,
                error_code,
            )
        except (RequestStoreError, sqlite3.Error) as error:
            logger.error(
                "Could not schedule owner notification retry for request %s (%s).",
                request_id,
                type(error).__name__,
            )

    async def _download_attachment(
        self,
        bot: TelegramFileClient,
        attachment: AttachmentMetadata,
    ) -> bytes:
        try:
            telegram_file = await bot.get_file(attachment["file_id"])
            if not telegram_file.file_path:
                raise SubmissionSyncError(
                    "Telegram did not return a file path for an attachment."
                )
            buffer = BytesIO()
            await bot.download_file(
                telegram_file.file_path,
                destination=buffer,
                timeout=60,
            )
        except SubmissionSyncError:
            raise
        except Exception as error:
            raise SubmissionSyncError(
                "Could not download an attachment from Telegram."
            ) from error
        return buffer.getvalue()


def build_request_payload(
    data: Mapping[str, object],
    request_id: str,
    created_at: str,
) -> dict[str, object]:
    required_text_fields = (
        "name",
        "task_description",
        "budget",
        "deadline",
        "contact_method",
    )
    payload: dict[str, object] = {
        "request_id": request_id,
        "created_at": created_at,
    }
    for field in required_text_fields:
        value = data.get(field)
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"Request field {field} is missing or invalid.")
        payload[field] = value.strip()

    for field in ("phone", "email", "telegram_username"):
        value = data.get(field)
        if value is not None and not isinstance(value, str):
            raise ValueError(f"Request field {field} is invalid.")
        payload[field] = value

    telegram_id = data.get("telegram_id")
    if telegram_id is not None and (
        not isinstance(telegram_id, int) or isinstance(telegram_id, bool)
    ):
        raise ValueError("Request field telegram_id is invalid.")
    payload["telegram_id"] = telegram_id

    attachments = data.get("attachments", [])
    if not isinstance(attachments, list):
        raise ValueError("Request attachments must be a list.")
    payload["attachments"] = [
        _attachment_metadata(attachment) for attachment in attachments
    ]
    return payload


def new_submission_timestamp() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _attachment_metadata(value: object) -> AttachmentMetadata:
    if not isinstance(value, Mapping):
        raise AttachmentValidationError("Метаданные вложения имеют неверный формат.")
    file_id = value.get("file_id")
    file_unique_id = value.get("file_unique_id")
    file_name = value.get("file_name")
    file_size = value.get("file_size")
    mime_type = value.get("mime_type")
    kind = value.get("kind")
    if (
        not isinstance(file_id, str)
        or not file_id
        or not isinstance(file_unique_id, str)
        or not file_unique_id
        or not isinstance(file_name, str)
        or not file_name
        or "/" in file_name
        or "\\" in file_name
        or not isinstance(file_size, int)
        or isinstance(file_size, bool)
        or file_size <= 0
        or not isinstance(mime_type, str)
        or not mime_type
        or kind not in {"photo", "document"}
    ):
        raise AttachmentValidationError("Метаданные вложения имеют неверный формат.")
    return {
        "file_id": file_id,
        "file_unique_id": file_unique_id,
        "file_name": file_name,
        "file_size": file_size,
        "mime_type": mime_type,
        "kind": kind,
    }

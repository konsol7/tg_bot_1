import asyncio
import logging
import sqlite3
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path
from typing import BinaryIO, Literal, Protocol

from aiogram.types import InlineKeyboardMarkup

from tg_request_bot.integrations.errors import GoogleIntegrationError
from tg_request_bot.services.attachments import (
    AttachmentMetadata,
    AttachmentValidationError,
    validate_file_content,
)
from tg_request_bot.services.notifications import format_owner_notification
from tg_request_bot.services.request_admin import (
    RequestEditExpiredError,
    RequestEditNotAllowedError,
    RequestSummary,
    format_owner_edit_notification,
)
from tg_request_bot.services.request_status import (
    RequestStatus,
    build_owner_status_keyboard,
    format_client_status_notification,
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

    async def send_message(
        self,
        chat_id: int,
        text: str,
        reply_markup: InlineKeyboardMarkup | None = None,
    ) -> object: ...


class SheetsClient(Protocol):
    def append_request(
        self,
        request_id: str,
        payload: Mapping[str, object],
        attachment_links: Sequence[str],
    ) -> bool: ...

    def update_status(
        self,
        request_id: str,
        status: RequestStatus,
    ) -> tuple[int, bool]: ...

    def list_recent_requests(self, limit: int = 10) -> list[RequestSummary]: ...

    def list_user_requests(self, telegram_id: int) -> list[RequestSummary]: ...

    def update_user_request(
        self,
        request_id: str,
        telegram_id: int,
        values: Mapping[str, str],
        attachment_links: Sequence[str],
        *,
        now: datetime | None = None,
    ) -> tuple[RequestSummary, RequestSummary]: ...


class DriveClient(Protocol):
    def ensure_request_folder(self, request_id: str) -> str: ...

    def upload_attachment(
        self,
        request_id: str,
        folder_id: str,
        attachment: AttachmentMetadata,
        content: bytes,
    ) -> str: ...

    def trash_request_attachment(self, request_id: str, link: str) -> str: ...


@dataclass(frozen=True, slots=True)
class SubmissionResult:
    status: SubmissionStatus
    message: str | None = None


@dataclass(frozen=True, slots=True)
class StatusUpdateResult:
    changed: bool
    client_notified: bool


@dataclass(frozen=True, slots=True)
class RequestEditResult:
    changed: bool
    owner_notified: bool
    removed_attachment_names: tuple[str, ...]
    attachment_cleanup_failures: tuple[str, ...]


class SubmissionSyncError(RuntimeError):
    """Raised when Telegram file retrieval cannot be completed."""


class RequestSubmissionService:
    def __init__(
        self,
        repository: RequestRepository,
        drive: DriveClient,
        sheets: SheetsClient,
        *,
        owner_telegram_id: int,
        max_file_size_mb: int,
        max_files: int = 5,
        retry_interval_seconds: int = 30,
    ) -> None:
        self._repository = repository
        self._drive = drive
        self._sheets = sheets
        self._owner_telegram_id = owner_telegram_id
        self._max_file_size = max_file_size_mb * 1024 * 1024
        self._max_files = max_files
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
                await asyncio.to_thread(
                    self._repository.mark_failed,
                    request_id,
                    type(error).__name__,
                )
                return SubmissionResult("rejected", str(error))
            except (GoogleIntegrationError, SubmissionSyncError) as error:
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
        requests = await asyncio.to_thread(self._repository.list_pending)
        for request in requests:
            async with self._sync_lock:
                await self._sync_queued_request(request, bot)
        await self.sync_owner_notifications(bot)

    async def update_request_status(
        self,
        request_id: str,
        status: RequestStatus,
        bot: TelegramFileClient,
    ) -> StatusUpdateResult:
        client_telegram_id, changed = await asyncio.to_thread(
            self._sheets.update_status,
            request_id,
            status,
        )
        if not changed:
            return StatusUpdateResult(changed=False, client_notified=False)

        notification = format_client_status_notification(request_id, status)
        try:
            await asyncio.wait_for(
                bot.send_message(client_telegram_id, notification),
                timeout=15,
            )
        except Exception as error:
            logger.warning(
                "Client status notification for request %s failed (%s).",
                request_id,
                type(error).__name__,
            )
            return StatusUpdateResult(changed=True, client_notified=False)
        return StatusUpdateResult(changed=True, client_notified=True)

    async def list_recent_requests(
        self,
        limit: int = 10,
    ) -> list[RequestSummary]:
        return await asyncio.to_thread(
            self._sheets.list_recent_requests,
            limit,
        )

    async def list_user_requests(
        self,
        telegram_id: int,
    ) -> list[RequestSummary]:
        return await asyncio.to_thread(
            self._sheets.list_user_requests,
            telegram_id,
        )

    async def has_pending_request(self, telegram_id: int) -> bool:
        return await asyncio.to_thread(
            self._repository.has_pending_for_user,
            telegram_id,
        )

    async def update_user_request(
        self,
        request_id: str,
        telegram_id: int,
        values: Mapping[str, str],
        new_attachments: Sequence[AttachmentMetadata],
        removed_attachment_links: Sequence[str],
        bot: TelegramFileClient,
    ) -> RequestEditResult:
        user_requests = await self.list_user_requests(telegram_id)
        before = next(
            (item for item in user_requests if item.request_id == request_id),
            None,
        )
        if before is None:
            raise RequestEditNotAllowedError(
                "The request is not available for editing."
            )
        current_time = datetime.now(timezone.utc)
        if (
            before.created_at_utc is None
            or current_time < before.created_at_utc
            or current_time - before.created_at_utc > timedelta(hours=48)
        ):
            raise RequestEditExpiredError(
                "The request can no longer be edited."
            )
        existing_links = before.attachment_links.splitlines()
        removed_links = list(dict.fromkeys(removed_attachment_links))
        if any(link not in existing_links for link in removed_links):
            raise RequestEditNotAllowedError(
                "The attachment is not available for removal."
            )
        remaining_links = [
            link for link in existing_links if link not in removed_links
        ]
        if len(remaining_links) + len(new_attachments) > self._max_files:
            raise ValueError("The request exceeds the attachment limit.")

        downloaded: list[tuple[AttachmentMetadata, bytes]] = []
        for attachment in new_attachments:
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
            downloaded.append((attachment, content))

        added_links: list[str] = []
        if downloaded:
            folder_id = await asyncio.to_thread(
                self._drive.ensure_request_folder,
                request_id,
            )
            for attachment, content in downloaded:
                added_links.append(
                    await asyncio.to_thread(
                        self._drive.upload_attachment,
                        request_id,
                        folder_id,
                        attachment,
                        content,
                    )
                )

        final_links = list(remaining_links)
        added_attachment_names: list[str] = []
        for (attachment, _), link in zip(downloaded, added_links):
            if link in final_links:
                continue
            final_links.append(link)
            if link not in existing_links:
                added_attachment_names.append(attachment["file_name"])
        links_to_trash = [
            link for link in removed_links if link not in final_links
        ]

        try:
            before, after = await asyncio.to_thread(
                self._sheets.update_user_request,
                request_id,
                telegram_id,
                values,
                final_links,
            )
        except GoogleIntegrationError:
            if added_links:
                logger.error(
                    "Attachments for request %s were uploaded, but the "
                    "Google Sheets update did not complete.",
                    request_id,
                )
            raise

        changed = (
            before.name != after.name
            or before.task_description != after.task_description
            or before.budget != after.budget
            or before.deadline != after.deadline
            or before.contact_method != after.contact_method
            or before.phone != after.phone
            or before.email != after.email
            or before.telegram_username != after.telegram_username
            or before.attachment_links != after.attachment_links
        )
        if not changed:
            return RequestEditResult(
                changed=False,
                owner_notified=False,
                removed_attachment_names=(),
                attachment_cleanup_failures=(),
            )

        removed_names: list[str] = []
        cleanup_failures: list[str] = []
        for index, link in enumerate(links_to_trash, start=1):
            try:
                name = await asyncio.to_thread(
                    self._drive.trash_request_attachment,
                    request_id,
                    link,
                )
            except GoogleIntegrationError as error:
                logger.error(
                    "Could not move removed attachment %s for request %s "
                    "to Drive trash (%s).",
                    index,
                    request_id,
                    type(error).__name__,
                )
                cleanup_failures.append(f"вложение {index}")
            else:
                removed_names.append(name)

        notification = format_owner_edit_notification(
            before,
            after,
            added_attachments=added_attachment_names,
            removed_attachments=removed_names,
            attachment_cleanup_failures=cleanup_failures,
        )
        try:
            await asyncio.wait_for(
                bot.send_message(self._owner_telegram_id, notification),
                timeout=15,
            )
        except Exception as error:
            logger.warning(
                "Owner edit notification for request %s failed (%s).",
                request_id,
                type(error).__name__,
            )
            owner_notified = False
        else:
            owner_notified = True
        return RequestEditResult(
            changed=True,
            owner_notified=owner_notified,
            removed_attachment_names=tuple(removed_names),
            attachment_cleanup_failures=tuple(cleanup_failures),
        )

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
            except Exception as error:
                logger.error(
                    "Request queue polling failed (%s): %s",
                    type(error).__name__,
                    error,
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
        except (GoogleIntegrationError, SubmissionSyncError) as error:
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

        downloaded: list[tuple[AttachmentMetadata, bytes]] = []
        for raw_attachment in raw_attachments:
            attachment = _attachment_metadata(raw_attachment)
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
            downloaded.append((attachment, content))

        attachment_links: list[str] = []
        if downloaded:
            folder_id = await asyncio.to_thread(
                self._drive.ensure_request_folder,
                request_id,
            )
            for attachment, content in downloaded:
                link = await asyncio.to_thread(
                    self._drive.upload_attachment,
                    request_id,
                    folder_id,
                    attachment,
                    content,
                )
                attachment_links.append(link)

        await asyncio.to_thread(
            self._sheets.append_request,
            request_id,
            payload,
            attachment_links,
        )
        await asyncio.to_thread(
            self._repository.mark_completed,
            request_id,
            attachment_links,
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

        try:
            notification = format_owner_notification(request.payload)
            await asyncio.wait_for(
                bot.send_message(
                    self._owner_telegram_id,
                    notification,
                    reply_markup=build_owner_status_keyboard(request_id),
                ),
                timeout=15,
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

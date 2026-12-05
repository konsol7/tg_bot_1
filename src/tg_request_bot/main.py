import asyncio
import logging
from contextlib import suppress

from aiogram import Bot

from tg_request_bot.bot.dispatcher import create_dispatcher
from tg_request_bot.config import Settings
from tg_request_bot.integrations.google_auth import build_google_sheets_service
from tg_request_bot.integrations.google_sheets import GoogleSheetsClient
from tg_request_bot.services.request_submission import RequestSubmissionService
from tg_request_bot.storage.attachments import LocalAttachmentStore
from tg_request_bot.storage.requests import RequestRepository


def run() -> None:
    asyncio.run(_run())


async def _run() -> None:
    settings = Settings.load()
    logging.basicConfig(
        level=settings.log_level,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    sheets_service = build_google_sheets_service(settings)
    repository = RequestRepository(settings.database_path)
    await asyncio.to_thread(repository.initialize)

    submission_service = RequestSubmissionService(
        repository,
        GoogleSheetsClient(sheets_service, settings.google_sheet_id),
        LocalAttachmentStore(
            settings.attachment_storage_path,
            max_storage_bytes=settings.max_attachment_storage_gb * 1024**3,
            retention_days=settings.attachment_retention_days,
        ),
        owner_telegram_id=settings.owner_telegram_id,
        max_file_size_mb=settings.max_file_size_mb,
    )
    bot = Bot(token=settings.bot_token)
    dispatcher = create_dispatcher(settings, submission_service)
    retry_task = asyncio.create_task(
        submission_service.retry_pending_forever(bot),
        name="request-sync-retries",
    )
    try:
        await dispatcher.start_polling(bot)
    finally:
        retry_task.cancel()
        with suppress(asyncio.CancelledError):
            await retry_task
        await bot.session.close()

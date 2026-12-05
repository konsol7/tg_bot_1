from aiogram import Dispatcher
from aiogram.fsm.storage.memory import MemoryStorage, SimpleEventIsolation

from tg_request_bot.bot.handlers.request import get_request_router
from tg_request_bot.config import Settings
from tg_request_bot.services.request_submission import RequestSubmissionService


def create_dispatcher(
    settings: Settings,
    submission_service: RequestSubmissionService | None = None,
) -> Dispatcher:
    dispatcher = Dispatcher(
        storage=MemoryStorage(),
        events_isolation=SimpleEventIsolation(),
        settings=settings,
        submission_service=submission_service,
    )
    dispatcher.include_router(get_request_router())
    return dispatcher

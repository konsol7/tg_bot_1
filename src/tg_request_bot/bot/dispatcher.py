from aiogram import Dispatcher
from aiogram.fsm.storage.memory import MemoryStorage, SimpleEventIsolation

from tg_request_bot.bot.handlers.request import get_request_router
from tg_request_bot.config import Settings


def create_dispatcher(settings: Settings) -> Dispatcher:
    dispatcher = Dispatcher(
        storage=MemoryStorage(),
        events_isolation=SimpleEventIsolation(),
        settings=settings,
    )
    dispatcher.include_router(get_request_router())
    return dispatcher

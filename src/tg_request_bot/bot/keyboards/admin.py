from collections.abc import Sequence

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, KeyboardButton, ReplyKeyboardMarkup

from tg_request_bot.bot.keyboards.main_menu import (
    ADMIN_MENU_LABEL,
    ALL_REQUESTS_LABEL,
    COLLAPSE_LABEL,
    COMPLETED_REQUESTS_LABEL,
    IN_PROGRESS_REQUESTS_LABEL,
    NEW_REQUESTS_LABEL,
    STATISTICS_LABEL,
    USERS_LABEL,
    SETTINGS_LABEL,
)
from tg_request_bot.services.request_admin import RequestSummary
from tg_request_bot.services.request_status import build_owner_status_keyboard


def admin_panel_keyboard() -> InlineKeyboardMarkup:
    """Вспомогательная inline-клавиатура панели владельца.

    Используется как точка входа в список последних заявок.
    Основная навигация администратора теперь реализована через
    ``admin_menu_keyboard()`` (ReplyKeyboardMarkup).
    """
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="Последние заявки",
                    callback_data="admin:list",
                )
            ]
        ]
    )


def admin_menu_keyboard() -> ReplyKeyboardMarkup:
    """Административное меню (ReplyKeyboardMarkup).

    Открывается после нажатия «☰ Меню администратора». Содержит
    административные разделы и кнопку сворачивания внизу.
    """
    rows = [
        [KeyboardButton(text=ALL_REQUESTS_LABEL)],
        [KeyboardButton(text=NEW_REQUESTS_LABEL)],
        [KeyboardButton(text=IN_PROGRESS_REQUESTS_LABEL)],
        [KeyboardButton(text=COMPLETED_REQUESTS_LABEL)],
        [KeyboardButton(text=STATISTICS_LABEL)],
        [KeyboardButton(text=USERS_LABEL)],
        [KeyboardButton(text=SETTINGS_LABEL)],
        [KeyboardButton(text=COLLAPSE_LABEL)],
    ]
    return ReplyKeyboardMarkup(
        keyboard=rows,
        resize_keyboard=True,
        is_persistent=True,
        input_field_placeholder="Панель администратора",
    )


def admin_requests_keyboard(
    requests: Sequence[RequestSummary],
) -> InlineKeyboardMarkup:
    rows = [
        [
            InlineKeyboardButton(
                text=(
                    f"{request.request_id[:8]} · "
                    f"{request.name[:24] or 'Без имени'} · "
                    f"{request.status[:18]}"
                ),
                callback_data=f"admin:request:{request.request_id}",
            )
        ]
        for request in requests
    ]
    rows.append(
        [
            InlineKeyboardButton(
                text="В панель",
                callback_data="admin:menu",
            )
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def admin_request_keyboard(request_id: str) -> InlineKeyboardMarkup:
    statuses = build_owner_status_keyboard(request_id)
    rows = [list(row) for row in statuses.inline_keyboard]
    rows.append(
        [
            InlineKeyboardButton(
                text="К последним заявкам",
                callback_data="admin:list",
            )
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)

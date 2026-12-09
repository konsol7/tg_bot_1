from collections.abc import Sequence

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from tg_request_bot.services.request_admin import RequestSummary
from tg_request_bot.services.request_status import build_owner_status_keyboard


def admin_panel_keyboard() -> InlineKeyboardMarkup:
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

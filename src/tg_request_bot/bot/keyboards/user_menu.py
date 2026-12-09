from collections.abc import Sequence

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from tg_request_bot.services.request_admin import RequestSummary


def user_menu_keyboard(
    *,
    is_owner: bool,
    has_draft: bool,
) -> InlineKeyboardMarkup:
    rows = [
        [
            InlineKeyboardButton(
                text="Оставить новую заявку",
                callback_data="user:new",
            )
        ],
        [
            InlineKeyboardButton(
                text="Мои заявки",
                callback_data="user:requests",
            )
        ],
        [
            InlineKeyboardButton(
                text="Редактировать заявку",
                callback_data="user:edit",
            )
        ],
    ]
    if has_draft:
        rows.append(
            [
                InlineKeyboardButton(
                    text="Черновик заявки",
                    callback_data="user:draft",
                )
            ]
        )
    if is_owner:
        rows.append(
            [
                InlineKeyboardButton(
                    text="Панель администратора",
                    callback_data="admin:menu",
                )
            ]
        )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def user_requests_keyboard(
    requests: Sequence[RequestSummary],
    *,
    for_edit: bool,
) -> InlineKeyboardMarkup:
    action = "edit" if for_edit else "request"
    rows = [
        [
            InlineKeyboardButton(
                text=(
                    f"{request.request_id[:8]} · "
                    f"{request.name[:20] or 'Без имени'} · "
                    f"{request.status[:18]}"
                ),
                callback_data=f"user:{action}:{request.request_id}",
            )
        ]
        for request in requests
    ]
    rows.append(
        [
            InlineKeyboardButton(
                text="В меню",
                callback_data="user:menu",
            )
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def user_request_keyboard(
    request_id: str,
    *,
    can_edit: bool,
) -> InlineKeyboardMarkup:
    rows = []
    if can_edit:
        rows.append(
            [
                InlineKeyboardButton(
                    text="Редактировать заявку",
                    callback_data=f"user:edit:{request_id}",
                )
            ]
        )
    rows.append(
        [
            InlineKeyboardButton(
                text="К моим заявкам",
                callback_data="user:requests",
            )
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)

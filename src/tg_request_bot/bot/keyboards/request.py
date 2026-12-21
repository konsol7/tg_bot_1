from aiogram.types import KeyboardButton, ReplyKeyboardMarkup

from tg_request_bot.bot.keyboards.main_menu import MENU_LABEL
from tg_request_bot.services.request_options import (
    BUDGET_OPTIONS,
    DEADLINE_OPTIONS,
)

CONTACT_OPTIONS = ("Telegram", "Телефон", "Email")
TELEGRAM_FALLBACK_OPTIONS = (
    "Поделиться телефоном",
    "Использовать телефон",
    "Использовать email",
)
REVIEW_OPTIONS = ("Отправить заявку", "Изменить данные", "Отменить заявку")
SUBMITTED_EDIT_OPTIONS = (
    "Сохранить изменения",
    "Изменить данные",
    "Отменить редактирование",
)
EDIT_OPTIONS = (
    "Имя",
    "Описание задачи",
    "Бюджет",
    "Желаемый срок",
    "Способ связи",
    "Вложения",
)
ATTACHMENT_OPTIONS = (
    "Удалить последний файл",
    "Пропустить вложения",
    "Готово",
)


def _reply_keyboard(labels: tuple[str, ...]) -> ReplyKeyboardMarkup:
    buttons = [[KeyboardButton(text=label)] for label in labels]
    buttons.append([KeyboardButton(text=MENU_LABEL)])
    return ReplyKeyboardMarkup(
        keyboard=buttons,
        resize_keyboard=True,
        is_persistent=True,
        one_time_keyboard=False,
        input_field_placeholder="Выберите вариант",
    )


def budget_keyboard() -> ReplyKeyboardMarkup:
    return _reply_keyboard(BUDGET_OPTIONS)


def deadline_keyboard() -> ReplyKeyboardMarkup:
    return _reply_keyboard(DEADLINE_OPTIONS)


def contact_keyboard() -> ReplyKeyboardMarkup:
    return _reply_keyboard(CONTACT_OPTIONS)


def telegram_fallback_keyboard() -> ReplyKeyboardMarkup:
    buttons = [
        [
            KeyboardButton(text="Поделиться телефоном", request_contact=True),
            KeyboardButton(text="Использовать телефон"),
        ],
        [KeyboardButton(text="Использовать email")],
        [KeyboardButton(text=MENU_LABEL)],
    ]
    return ReplyKeyboardMarkup(
        keyboard=buttons,
        resize_keyboard=True,
        is_persistent=True,
        one_time_keyboard=False,
        input_field_placeholder="Выберите способ связи",
    )


def phone_keyboard() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="Поделиться телефоном", request_contact=True)],
            [KeyboardButton(text=MENU_LABEL)],
        ],
        resize_keyboard=True,
        is_persistent=True,
        one_time_keyboard=False,
        input_field_placeholder="Введите номер или поделитесь контактом",
    )


def review_keyboard() -> ReplyKeyboardMarkup:
    return _reply_keyboard(REVIEW_OPTIONS)


def submitted_edit_keyboard() -> ReplyKeyboardMarkup:
    return _reply_keyboard(SUBMITTED_EDIT_OPTIONS)


def edit_keyboard() -> ReplyKeyboardMarkup:
    return _reply_keyboard(EDIT_OPTIONS)


def attachment_keyboard(*, has_attachments: bool) -> ReplyKeyboardMarkup:
    labels = (
        ATTACHMENT_OPTIONS
        if has_attachments
        else ATTACHMENT_OPTIONS[1:]
    )
    return _reply_keyboard(labels)


def submitted_attachment_keyboard(
    *,
    existing_count: int,
    new_count: int,
) -> ReplyKeyboardMarkup:
    labels = [
        f"Удалить существующее вложение {index}"
        for index in range(1, existing_count + 1)
    ]
    if new_count:
        labels.append("Удалить последний добавленный файл")
    labels.append("Готово")
    return _reply_keyboard(tuple(labels))

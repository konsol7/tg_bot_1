import re
from collections.abc import Mapping

from .request_options import BUDGET_OPTIONS, DEADLINE_OPTIONS

MIN_DESCRIPTION_LENGTH = 10
MAX_DESCRIPTION_LENGTH = 4000
MAX_NAME_LENGTH = 100
_EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_PHONE_PATTERN = re.compile(r"^\+?[0-9()\-\s.]+$")


def validate_name(value: str) -> str | None:
    name = value.strip()
    if not name:
        return "Напишите, пожалуйста, ваше имя."
    if len(name) > MAX_NAME_LENGTH:
        return f"Имя должно быть не длиннее {MAX_NAME_LENGTH} символов."
    if not any(character.isalpha() for character in name):
        return "Имя должно содержать хотя бы одну букву."
    return None


def validate_task_description(value: str) -> str | None:
    description = value.strip()
    if len(description) < MIN_DESCRIPTION_LENGTH:
        return (
            "Опишите задачу подробнее — минимум "
            f"{MIN_DESCRIPTION_LENGTH} символов."
        )
    if len(description) > MAX_DESCRIPTION_LENGTH:
        return (
            "Описание слишком длинное. Максимум "
            f"{MAX_DESCRIPTION_LENGTH} символов."
        )
    return None


def validate_budget(value: str) -> str | None:
    if value not in BUDGET_OPTIONS:
        return "Выберите бюджет одной из кнопок."
    return None


def validate_deadline(value: str) -> str | None:
    if value not in DEADLINE_OPTIONS:
        return "Выберите срок одной из кнопок."
    return None


def normalize_phone(value: str) -> str | None:
    phone = value.strip()
    if not phone or not _PHONE_PATTERN.fullmatch(phone):
        return None
    digits = "".join(character for character in phone if character.isdigit())
    if not 7 <= len(digits) <= 15:
        return None
    return f"+{digits}" if phone.startswith("+") else digits


def validate_email(value: str) -> str | None:
    email = value.strip()
    if len(email) > 254 or not _EMAIL_PATTERN.fullmatch(email):
        return "Введите корректный адрес email."
    return None


def format_request_summary(data: Mapping[str, object]) -> str:
    username = data.get("telegram_username")
    telegram_id = data.get("telegram_id")
    contact_method = data.get("contact_method")
    if not isinstance(contact_method, str) or not contact_method.strip():
        contact_method = "не указан"

    def display(field: str, fallback: str) -> str:
        value = data.get(field)
        return value.strip() if isinstance(value, str) and value.strip() else fallback

    contact_lines: list[str] = []

    if contact_method == "telegram":
        telegram = f"Telegram ID: {telegram_id or 'не указан'}"
        if isinstance(username, str) and username:
            telegram += f"\nTelegram username: @{username.lstrip('@')}"
        contact_lines.append(telegram)
    elif contact_method == "phone":
        contact_lines.append(f"Телефон: {display('phone', 'не указан')}")
    elif contact_method == "email":
        contact_lines.append(f"Email: {display('email', 'не указан')}")

    if contact_method == "telegram" and display("phone", ""):
        contact_lines.append(
            f"Дополнительный телефон: {display('phone', 'не указан')}"
        )

    contact = "\n".join(contact_lines) or str(contact_method)
    attachment_items = data.get("attachments", [])
    attachment_names = (
        [
            str(item.get("file_name", "Файл"))
            for item in attachment_items
            if isinstance(item, Mapping)
        ]
        if isinstance(attachment_items, list)
        else []
    )
    attachments = (
        "\n".join(f"- {name}" for name in attachment_names)
        if attachment_names
        else "нет"
    )
    return (
        "Проверьте заявку:\n\n"
        f"Имя: {display('name', 'не указано')}\n"
        f"Задача: {display('task_description', 'не указана')}\n"
        f"Бюджет: {display('budget', 'не указан')}\n"
        f"Желаемый срок: {display('deadline', 'не указан')}\n"
        f"Связь:\n{contact}\n"
        f"Вложения:\n{attachments}"
    )

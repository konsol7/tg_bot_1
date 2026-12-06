from collections.abc import Mapping

from tg_request_bot.services.request_status import (
    RequestStatus,
    STATUS_EMOJIS,
    STATUS_LABELS,
)

TELEGRAM_MESSAGE_LIMIT = 4096
_DESCRIPTION_LIMIT = 1800


def format_owner_notification(payload: Mapping[str, object]) -> str:
    request_id = _text(payload.get("request_id"), "неизвестен")
    name = _text(payload.get("name"), "не указано")
    description = _text(payload.get("task_description"), "не указано")
    if len(description) > _DESCRIPTION_LIMIT:
        description = (
            description[:_DESCRIPTION_LIMIT]
            + "…\n(Полное описание сохранено в Google Sheets.)"
        )

    contact_method = _text(payload.get("contact_method"), "не указан")
    if contact_method == "email":
        contact = f"Email: {_text(payload.get('email'), 'не указан')}"
    elif contact_method == "phone":
        contact = f"Телефон: {_text(payload.get('phone'), 'не указан')}"
    elif contact_method == "telegram":
        username = payload.get("telegram_username")
        telegram_id = payload.get("telegram_id")
        contact = (
            f"Telegram ID: {_text(telegram_id, 'не указан')}"
            + (
                f"\nTelegram username: @{str(username).lstrip('@')}"
                if isinstance(username, str) and username
                else ""
            )
        )
        phone = payload.get("phone")
        if isinstance(phone, str) and phone:
            contact += f"\nТелефон: {phone}"
    else:
        contact = contact_method

    raw_links = payload.get("attachment_links", [])
    if not isinstance(raw_links, list) or any(
        not isinstance(link, str) for link in raw_links
    ):
        raise ValueError("Request attachment links are invalid.")
    raw_attachments = payload.get("attachments", [])
    if not isinstance(raw_attachments, list):
        raise ValueError("Request attachment metadata is invalid.")
    names = [
        _text(item.get("file_name"), "файл")
        for item in raw_attachments
        if isinstance(item, Mapping)
    ]
    if raw_links:
        attachments = "\n".join(f"- {link}" for link in raw_links)
    elif names:
        attachments = "Ссылки на вложения не сформированы."
    else:
        attachments = "нет"
    text = _compose(
        request_id,
        name,
        description,
        payload,
        contact,
        attachments,
        f"{STATUS_EMOJIS[RequestStatus.REGISTERED]} "
        f"{STATUS_LABELS[RequestStatus.REGISTERED]}",
    )
    if _telegram_length(text) > TELEGRAM_MESSAGE_LIMIT:
        text = _compose(
            request_id,
            name,
            description[:800] + "…",
            payload,
            contact,
            "Ссылки на вложения находятся в Google Sheets.",
            f"{STATUS_EMOJIS[RequestStatus.REGISTERED]} "
            f"{STATUS_LABELS[RequestStatus.REGISTERED]}",
        )
    if _telegram_length(text) > TELEGRAM_MESSAGE_LIMIT:
        return (
            f"Новая заявка {request_id}\n"
            "Подробности и вложения находятся в Google Sheets."
        )
    return text


def _telegram_length(text: str) -> int:
    return sum(2 if ord(character) > 0xFFFF else 1 for character in text)


def _compose(
    request_id: str,
    name: str,
    description: str,
    payload: Mapping[str, object],
    contact: str,
    attachments: str,
    status: str,
) -> str:
    return (
        f"Новая заявка {request_id}\n\n"
        f"Статус: {status}\n"
        f"Имя: {name}\n"
        f"Задача: {description}\n"
        f"Бюджет: {_text(payload.get('budget'), 'не указан')}\n"
        f"Желаемый срок: {_text(payload.get('deadline'), 'не указан')}\n"
        f"Связь:\n{contact}\n"
        f"Вложения:\n{attachments}"
    )


def _text(value: object, fallback: str) -> str:
    return str(value) if value is not None else fallback

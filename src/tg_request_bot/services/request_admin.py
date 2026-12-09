from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True, slots=True)
class RequestSummary:
    request_id: str
    created_at: str
    name: str
    task_description: str
    budget: str
    deadline: str
    contact_method: str
    phone: str
    email: str
    telegram_id: str
    telegram_username: str
    attachment_links: str
    status: str
    created_at_utc: datetime | None = None


class RequestEditExpiredError(ValueError):
    """Raised when a submitted request is outside its editable window."""


class RequestEditNotAllowedError(ValueError):
    """Raised when a request cannot be edited by the current user."""


def format_request_details(request: RequestSummary) -> str:
    description = _truncate(request.task_description, 1200)
    if request.contact_method == "email":
        contact = f"Email: {_display(request.email)}"
    elif request.contact_method == "phone":
        contact = f"Телефон: {_display(request.phone)}"
    elif request.contact_method == "telegram":
        contact = f"Telegram ID: {_display(request.telegram_id)}"
        if request.telegram_username:
            username = request.telegram_username.lstrip("@")
            contact += f"\nTelegram username: @{username}"
        if request.phone:
            contact += f"\nТелефон: {request.phone}"
    else:
        contact = _display(request.contact_method)
    links = [
        _truncate(link, 256)
        for link in request.attachment_links.splitlines()[:5]
        if link
    ]
    attachments = "\n".join(links) if links else "нет"

    return (
        f"Заявка {request.request_id}\n"
        f"Дата: {_display(request.created_at)}\n"
        f"Статус: {_display(request.status)}\n"
        f"Имя: {_display(request.name)}\n"
        f"Задача: {description}\n"
        f"Бюджет: {_display(request.budget)}\n"
        f"Желаемый срок: {_display(request.deadline)}\n"
        f"Связь:\n{contact}\n"
        f"Вложения:\n{attachments}"
    )


def _display(value: str) -> str:
    return value.strip() or "не указано"


def _truncate(value: str, limit: int) -> str:
    cleaned = _display(value)
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[: limit - 1] + "…"


def format_owner_edit_notification(
    before: RequestSummary,
    after: RequestSummary,
    *,
    added_attachments: list[str],
    removed_attachments: list[str],
    attachment_cleanup_failures: list[str],
) -> str:
    labels = {
        "name": "Имя",
        "task_description": "Описание задачи",
        "budget": "Бюджет",
        "deadline": "Желаемый срок",
        "contact_method": "Способ связи",
        "phone": "Телефон",
        "email": "Email",
        "telegram_username": "Telegram username",
    }
    changes: list[str] = []
    for field, label in labels.items():
        old_value = getattr(before, field)
        new_value = getattr(after, field)
        if old_value == new_value:
            continue
        if new_value:
            changes.append(
                f"• {label}: {_truncate(old_value, 300)} → "
                f"{_truncate(new_value, 300)}"
            )
        else:
            changes.append(
                f"• {label}: удалено (было: {_truncate(old_value, 300)})"
            )
    changes.extend(
        f"• Добавлено вложение: {_truncate(name, 200)}"
        for name in added_attachments
    )
    changes.extend(
        f"• Удалено вложение из заявки: {_truncate(name, 200)}"
        for name in removed_attachments
    )
    changes.extend(
        f"• Не удалось переместить файл в корзину Drive: {_truncate(name, 200)}"
        for name in attachment_cleanup_failures
    )

    details = "\n".join(changes) or "• Изменения не обнаружены."
    message = (
        f"Пользователь отредактировал заявку {after.request_id}.\n"
        f"Telegram ID: {after.telegram_id or 'не указан'}"
        + (
            f", @{after.telegram_username.lstrip('@')}"
            if after.telegram_username
            else ""
        )
        + f"\nИзменения:\n{details}"
    )
    return _truncate(message, 4000)

from dataclasses import dataclass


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

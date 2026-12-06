from enum import StrEnum

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup


class RequestStatus(StrEnum):
    REGISTERED = "registered"
    ACCEPTED = "accepted"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"


STATUS_ORDER = (
    RequestStatus.REGISTERED,
    RequestStatus.ACCEPTED,
    RequestStatus.IN_PROGRESS,
    RequestStatus.COMPLETED,
)

STATUS_LABELS = {
    RequestStatus.REGISTERED: "Зарегистрирована",
    RequestStatus.ACCEPTED: "Заявка принята",
    RequestStatus.IN_PROGRESS: "В работе",
    RequestStatus.COMPLETED: "Выполнена",
}

STATUS_EMOJIS = {
    RequestStatus.REGISTERED: "⚪",
    RequestStatus.ACCEPTED: "🔵",
    RequestStatus.IN_PROGRESS: "🟠",
    RequestStatus.COMPLETED: "🟢",
}

STATUS_COLORS = {
    RequestStatus.REGISTERED: (0.90, 0.90, 0.90),
    RequestStatus.ACCEPTED: (0.26, 0.52, 0.96),
    RequestStatus.IN_PROGRESS: (0.98, 0.60, 0.20),
    RequestStatus.COMPLETED: (0.20, 0.66, 0.33),
}


def parse_request_status(value: str) -> RequestStatus | None:
    try:
        return RequestStatus(value)
    except ValueError:
        return None


def build_owner_status_keyboard(request_id: str) -> InlineKeyboardMarkup:
    buttons = [
        InlineKeyboardButton(
            text=f"{STATUS_EMOJIS[status]} {STATUS_LABELS[status]}",
            callback_data=f"s:{request_id}:{status.value}",
        )
        for status in STATUS_ORDER
    ]
    return InlineKeyboardMarkup(
        inline_keyboard=[buttons[:2], buttons[2:]],
    )


def format_client_status_notification(
    request_id: str,
    status: RequestStatus,
) -> str:
    return (
        f"{STATUS_EMOJIS[status]} Статус вашей заявки {request_id}: "
        f"«{STATUS_LABELS[status]}»."
    )

from tg_request_bot.services.notifications import (
    TELEGRAM_MESSAGE_LIMIT,
    format_owner_notification,
)
from tg_request_bot.services.request_status import (
    RequestStatus,
    format_client_status_notification,
)


def test_owner_notification_includes_contact_and_file_link() -> None:
    notification = format_owner_notification(
        {
            "request_id": "request-1",
            "name": "Анна",
            "task_description": "Нужен сайт",
            "budget": "До 10 000 рублей",
            "deadline": "До недели",
            "contact_method": "email",
            "email": "client@example.com",
            "attachment_links": ["https://drive.google.com/file"],
        }
    )

    assert "Новая заявка request-1" in notification
    assert "Статус: ⚪ Зарегистрирована" in notification
    assert "Email: client@example.com" in notification
    assert "https://drive.google.com/file" in notification


def test_client_status_notification_uses_status_label_and_emoji() -> None:
    notification = format_client_status_notification(
        "request-1",
        RequestStatus.COMPLETED,
    )

    assert notification == (
        "🟢 Статус вашей заявки request-1: «Выполнена»."
    )


def test_owner_notification_stays_within_telegram_message_limit() -> None:
    notification = format_owner_notification(
        {
            "request_id": "request-2",
            "name": "Клиент",
            "task_description": "Описание " * 4000,
            "budget": "Не указан",
            "deadline": "Не указан",
            "contact_method": "phone",
            "phone": "+123456789",
            "attachment_links": ["https://drive.google.com/file"] * 5,
        }
    )

    assert len(notification) <= TELEGRAM_MESSAGE_LIMIT
    assert "Полное описание сохранено в Google Sheets" in notification


def test_owner_notification_respects_telegram_limit_for_emoji_and_links() -> None:
    notification = format_owner_notification(
        {
            "request_id": "request-3",
            "name": "Клиент",
            "task_description": "😀" * 1800,
            "budget": "Не указан",
            "deadline": "Не указан",
            "contact_method": "phone",
            "phone": "+123456789",
            "attachment_links": [
                f"https://drive.google.com/{index}/" + "x" * 500
                for index in range(3)
            ],
        }
    )

    telegram_length = len(notification.encode("utf-16-le")) // 2
    assert telegram_length <= TELEGRAM_MESSAGE_LIMIT

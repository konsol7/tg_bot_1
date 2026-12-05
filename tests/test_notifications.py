from tg_request_bot.services.notifications import (
    TELEGRAM_MESSAGE_LIMIT,
    format_owner_notification,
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
    assert "Email: client@example.com" in notification
    assert "https://drive.google.com/file" in notification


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

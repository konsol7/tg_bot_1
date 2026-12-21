from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from aiogram.types import Chat, Message, User

from tg_request_bot.bot.handlers.request import (
    handle_admin_panel_callback,
    open_admin_menu,
)
from tg_request_bot.services.request_admin import RequestSummary


def _message(user_id: int = 123) -> Message:
    message = Message(
        message_id=1,
        date=datetime.now(timezone.utc),
        chat=Chat(id=user_id, type="private"),
        from_user=User(id=user_id, is_bot=False, first_name="Owner"),
    )
    object.__setattr__(message, "answer", AsyncMock())
    return message


def _request() -> RequestSummary:
    return RequestSummary(
        request_id="request-12345678",
        created_at="09.12.2026 12:00",
        name="Анна",
        task_description="Создать сайт",
        budget="До 100 000 рублей",
        deadline="Месяц",
        contact_method="email",
        phone="",
        email="anna@example.com",
        telegram_id="42",
        telegram_username="",
        attachment_links="https://drive.example/file",
        status="Зарегистрирована",
    )


@pytest.mark.asyncio
async def test_admin_command_is_owner_only() -> None:
    message = SimpleNamespace(
        from_user=SimpleNamespace(id=456),
        answer=AsyncMock(),
    )

    await open_admin_menu(message, SimpleNamespace(owner_telegram_id=123))

    message.answer.assert_awaited_once()
    assert (
        "доступно только владельцу бота."
        in message.answer.await_args.args[0]
    )


@pytest.mark.asyncio
async def test_owner_admin_command_opens_panel() -> None:
    message = SimpleNamespace(
        from_user=SimpleNamespace(id=123),
        answer=AsyncMock(),
    )

    await open_admin_menu(message, SimpleNamespace(owner_telegram_id=123))

    response = message.answer.await_args
    assert "Панель администратора" in response.args[0]
    keyboard = response.kwargs["reply_markup"]
    button_texts = [
        button.text
        for row in keyboard.keyboard
        for button in row
    ]
    assert "📥 Все заявки" in button_texts
    assert "admin:list" not in [
        getattr(button, "callback_data", None)
        for row in getattr(keyboard, "inline_keyboard", [])
        for button in row
    ]


@pytest.mark.asyncio
async def test_non_owner_cannot_load_admin_request_list() -> None:
    callback = SimpleNamespace(
        data="admin:list",
        from_user=SimpleNamespace(id=456),
        message=_message(456),
        answer=AsyncMock(),
    )
    service = SimpleNamespace(list_recent_requests=AsyncMock())

    await handle_admin_panel_callback(
        callback,
        SimpleNamespace(owner_telegram_id=123),
        service,
    )

    service.list_recent_requests.assert_not_awaited()
    callback.answer.assert_awaited_once_with(
        "Панель доступна только владельцу бота.",
        show_alert=True,
    )


@pytest.mark.asyncio
async def test_owner_can_open_request_and_see_status_actions() -> None:
    callback = SimpleNamespace(
        data="admin:request:request-12345678",
        from_user=SimpleNamespace(id=123),
        message=_message(),
        answer=AsyncMock(),
    )
    service = SimpleNamespace(
        list_recent_requests=AsyncMock(return_value=[_request()])
    )

    await handle_admin_panel_callback(
        callback,
        SimpleNamespace(owner_telegram_id=123),
        service,
    )

    service.list_recent_requests.assert_awaited_once_with(limit=10)
    sent = callback.message.answer.await_args
    assert "anna@example.com" in sent.args[0]
    assert "Создать сайт" in sent.args[0]
    callback_data = [
        button.callback_data
        for row in sent.kwargs["reply_markup"].inline_keyboard
        for button in row
    ]
    assert "s:request-12345678:completed" in callback_data
    assert "admin:list" in callback_data
    callback.answer.assert_awaited_once_with()


@pytest.mark.asyncio
async def test_owner_can_open_recent_request_list() -> None:
    callback = SimpleNamespace(
        data="admin:list",
        from_user=SimpleNamespace(id=123),
        message=_message(),
        answer=AsyncMock(),
    )
    service = SimpleNamespace(
        list_recent_requests=AsyncMock(return_value=[_request()])
    )

    await handle_admin_panel_callback(
        callback,
        SimpleNamespace(owner_telegram_id=123),
        service,
    )

    sent = callback.message.answer.await_args
    assert "Последние заявки" in sent.args[0]
    button = sent.kwargs["reply_markup"].inline_keyboard[0][0]
    assert button.callback_data == "admin:request:request-12345678"

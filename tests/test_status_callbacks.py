from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from tg_request_bot.bot.handlers.request import (
    handle_request_status_callback,
)
from tg_request_bot.services.request_status import RequestStatus
from tg_request_bot.services.request_submission import StatusUpdateResult


@pytest.mark.asyncio
async def test_only_owner_can_change_request_status() -> None:
    callback = SimpleNamespace(
        data="s:request-1:completed",
        from_user=SimpleNamespace(id=456),
        bot=object(),
        answer=AsyncMock(),
    )
    service = SimpleNamespace(update_request_status=AsyncMock())

    await handle_request_status_callback(
        callback,
        SimpleNamespace(owner_telegram_id=123),
        service,
    )

    service.update_request_status.assert_not_awaited()
    callback.answer.assert_awaited_once_with(
        "Менять статус может только владелец бота.",
        show_alert=True,
    )


@pytest.mark.asyncio
async def test_owner_status_callback_updates_status_and_acknowledges_client() -> None:
    callback = SimpleNamespace(
        data="s:request-1:completed",
        from_user=SimpleNamespace(id=123),
        bot=object(),
        answer=AsyncMock(),
    )
    service = SimpleNamespace(
        update_request_status=AsyncMock(
            return_value=StatusUpdateResult(
                changed=True,
                client_notified=True,
            )
        )
    )

    await handle_request_status_callback(
        callback,
        SimpleNamespace(owner_telegram_id=123),
        service,
    )

    service.update_request_status.assert_awaited_once_with(
        "request-1",
        RequestStatus.COMPLETED,
        callback.bot,
    )
    callback.answer.assert_awaited_once_with(
        "Статус «Выполнена» сохранён, клиент уведомлён."
    )

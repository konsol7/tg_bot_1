from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.base import StorageKey
from aiogram.fsm.storage.memory import MemoryStorage

from tg_request_bot.bot.handlers.request import (
    cancel_request,
    handle_budget,
    handle_contact_method,
    handle_deadline,
    handle_edit_field,
    handle_email,
    handle_name,
    handle_phone,
    handle_review,
    handle_task_description,
    handle_telegram_fallback,
    start_request,
)
from tg_request_bot.bot.states.request import RequestStates
from tg_request_bot.services.request_flow import (
    format_request_summary,
    normalize_phone,
    validate_email,
    validate_name,
    validate_task_description,
)


@pytest.fixture
async def state():
    storage = MemoryStorage()
    context = FSMContext(
        storage=storage,
        key=StorageKey(bot_id=1, chat_id=10, user_id=10),
    )
    yield context
    await storage.close()


def message(
    text: str | None = None,
    *,
    username: str | None = "client",
    user_id: int = 10,
    contact=None,
):
    return SimpleNamespace(
        text=text,
        contact=contact,
        from_user=SimpleNamespace(
            id=user_id,
            username=username,
            first_name="Client",
        ),
        answer=AsyncMock(),
    )


async def fill_to_review(state: FSMContext, *, username: str | None = "client"):
    await start_request(message("/start", username=username), state)
    await handle_name(message("Анна", username=username), state)
    await handle_task_description(
        message("Нужен сайт для небольшой компании", username=username), state
    )
    await handle_budget(message("10 000–50 000 рублей", username=username), state)
    await handle_deadline(message("До недели", username=username), state)


@pytest.mark.asyncio
async def test_happy_path_collects_request_and_shows_review(state: FSMContext) -> None:
    await fill_to_review(state)
    contact_message = message("Telegram")
    await handle_contact_method(contact_message, state)

    data = await state.get_data()
    assert await state.get_state() == RequestStates.review.state
    assert data["name"] == "Анна"
    assert data["budget"] == "10 000–50 000 рублей"
    assert data["telegram_id"] == 10
    assert data["telegram_username"] == "client"
    assert "Проверьте заявку" in contact_message.answer.await_args.args[0]


@pytest.mark.asyncio
async def test_invalid_name_does_not_advance_the_dialog(state: FSMContext) -> None:
    await start_request(message("/start"), state)
    invalid = message("  ")

    await handle_name(invalid, state)

    assert await state.get_state() == RequestStates.name.state
    assert "имя" in invalid.answer.await_args.args[0].lower()


@pytest.mark.asyncio
async def test_email_choice_validates_email_before_review(state: FSMContext) -> None:
    await fill_to_review(state)
    await handle_contact_method(message("Email"), state)
    invalid = message("not-an-email")

    await handle_email(invalid, state)

    assert await state.get_state() == RequestStates.email.state
    assert "корректный адрес" in invalid.answer.await_args.args[0]

    valid = message("client@example.com")
    await handle_email(valid, state)
    data = await state.get_data()
    assert await state.get_state() == RequestStates.review.state
    assert data["email"] == "client@example.com"


@pytest.mark.asyncio
async def test_missing_telegram_username_offers_contact_and_checks_owner(
    state: FSMContext,
) -> None:
    await fill_to_review(state, username=None)
    await handle_contact_method(message("Telegram", username=None), state)
    assert await state.get_state() == RequestStates.telegram_fallback.state

    other_contact = SimpleNamespace(phone_number="+1 202 555 0100", user_id=99)
    rejected = message(contact=other_contact, username=None)
    await handle_telegram_fallback(rejected, state)
    assert await state.get_state() == RequestStates.telegram_fallback.state
    assert "собственным номером" in rejected.answer.await_args.args[0]

    own_contact = SimpleNamespace(phone_number="+1 202 555 0100", user_id=10)
    accepted = message(contact=own_contact, username=None)
    await handle_telegram_fallback(accepted, state)
    data = await state.get_data()
    assert await state.get_state() == RequestStates.review.state
    assert data["contact_method"] == "telegram"
    assert data["phone"] == "+12025550100"


@pytest.mark.asyncio
async def test_editing_budget_returns_to_review(state: FSMContext) -> None:
    await fill_to_review(state)
    await handle_contact_method(message("Telegram"), state)
    await handle_review(message("Изменить данные"), state)
    await handle_edit_field(message("Бюджет"), state)

    await handle_budget(message("Более 50 000 рублей"), state)

    data = await state.get_data()
    assert await state.get_state() == RequestStates.review.state
    assert data["budget"] == "Более 50 000 рублей"
    assert data["editing"] is False


@pytest.mark.asyncio
async def test_editing_contact_without_username_keeps_telegram_and_contact(
    state: FSMContext,
) -> None:
    await fill_to_review(state)
    await handle_contact_method(message("Telegram"), state)
    await handle_review(message("Изменить данные"), state)
    await handle_edit_field(message("Способ связи"), state)
    await handle_contact_method(message("Telegram", username=None), state)

    own_contact = SimpleNamespace(phone_number="+1 202 555 0100", user_id=10)
    await handle_telegram_fallback(
        message(contact=own_contact, username=None),
        state,
    )

    data = await state.get_data()
    assert await state.get_state() == RequestStates.review.state
    assert data["contact_method"] == "telegram"
    assert data["phone"] == "+12025550100"
    assert data["editing"] is False


@pytest.mark.asyncio
async def test_phone_contact_requires_the_clients_own_contact(
    state: FSMContext,
) -> None:
    await fill_to_review(state)
    await handle_contact_method(message("Телефон"), state)
    invalid_contact = message(
        contact=SimpleNamespace(phone_number="+12025550100", user_id=99)
    )

    await handle_phone(invalid_contact, state)

    assert await state.get_state() == RequestStates.phone.state
    assert "собственный контакт" in invalid_contact.answer.await_args.args[0]

    valid_contact = message(
        contact=SimpleNamespace(phone_number="+12025550100", user_id=10)
    )
    await handle_phone(valid_contact, state)
    data = await state.get_data()
    assert await state.get_state() == RequestStates.review.state
    assert data["phone"] == "+12025550100"


@pytest.mark.asyncio
async def test_typed_contact_share_option_gets_clear_instructions(
    state: FSMContext,
) -> None:
    await fill_to_review(state, username=None)
    await handle_contact_method(message("Telegram", username=None), state)
    response = message("Поделиться телефоном", username=None)

    await handle_telegram_fallback(response, state)

    assert await state.get_state() == RequestStates.telegram_fallback.state
    assert "нажмите кнопку" in response.answer.await_args.args[0].lower()


@pytest.mark.asyncio
async def test_confirm_does_not_claim_request_was_saved(state: FSMContext) -> None:
    await fill_to_review(state)
    await handle_contact_method(message("Telegram"), state)
    response = message("Отправить заявку")

    await handle_review(response, state)

    assert await state.get_state() == RequestStates.review.state
    assert "заявка ещё не отправлена" in response.answer.await_args.args[0]
    assert "не сохранены в таблицу" in response.answer.await_args.args[0]


@pytest.mark.asyncio
async def test_cancel_clears_the_request(state: FSMContext) -> None:
    await fill_to_review(state)
    response = message("/cancel")

    await cancel_request(response, state)

    assert await state.get_state() is None
    assert await state.get_data() == {}


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("+1 (202) 555-0100", "+12025550100"),
        ("12345", None),
        ("++12345678", None),
        ("1234567890123456", None),
    ],
)
def test_phone_normalization(value: str, expected: str | None) -> None:
    assert normalize_phone(value) == expected


@pytest.mark.parametrize(
    ("validator", "value", "expected"),
    [
        (validate_name, "  ", "имя"),
        (validate_name, "Анна", None),
        (validate_task_description, "Коротко", "минимум"),
        (validate_task_description, "Нужен сайт компании", None),
        (validate_email, "bad-address", "email"),
        (validate_email, "client@example.com", None),
    ],
)
def test_request_field_validation(validator, value: str, expected: str | None) -> None:
    error = validator(value)
    if expected is None:
        assert error is None
    else:
        assert error is not None
        assert expected in error.lower()


def test_summary_includes_available_telegram_username_and_phone() -> None:
    summary = format_request_summary(
        {
            "name": "Анна",
            "task_description": "Нужен сайт",
            "budget": "Пока не знаю",
            "deadline": "В течение месяца",
            "contact_method": "telegram",
            "telegram_id": 10,
            "telegram_username": None,
            "phone": "+12025550100",
        }
    )

    assert "Telegram ID: 10" in summary
    assert "Дополнительный телефон: +12025550100" in summary

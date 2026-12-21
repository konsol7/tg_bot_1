from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.base import StorageKey
from aiogram.fsm.storage.memory import MemoryStorage, SimpleEventIsolation

from tg_request_bot.config import Settings
from tg_request_bot.bot.dispatcher import create_dispatcher
from tg_request_bot.bot.handlers.request import (
    cancel_request,
    handle_attachment,
    handle_attachment_action,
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
    begin_request,
    open_admin_menu,
    open_user_menu,
    start_request,
)
from tg_request_bot.bot.keyboards.main_menu import (
    ADMIN_MENU_LABEL,
    COLLAPSE_LABEL,
    CREATE_REQUEST_LABEL,
    HELP_LABEL,
    MENU_LABEL,
    MY_REQUESTS_LABEL,
    REQUEST_STATUS_LABEL,
)
from tg_request_bot.bot.states.request import RequestStates
from tg_request_bot.services.request_flow import (
    format_request_summary,
    normalize_phone,
    validate_email,
    validate_name,
    validate_task_description,
)
from tg_request_bot.services.request_submission import SubmissionResult
from tg_request_bot.services.attachments import (
    AttachmentValidationError,
    append_attachment,
    validate_attachment,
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


@pytest.fixture
def settings() -> Settings:
    return Settings(
        bot_token="123456:example-token",
        owner_telegram_id=123456,
        google_sheet_id="sheet-id",
        google_service_account_file=Path("credentials/service-account.json"),
        database_path=Path("data/requests.sqlite3"),
        max_files=5,
        max_file_size_mb=20,
        log_level="INFO",
    )


def message(
    text: str | None = None,
    *,
    username: str | None = "client",
    user_id: int = 10,
    contact=None,
    bot=None,
):
    return SimpleNamespace(
        text=text,
        contact=contact,
        from_user=SimpleNamespace(
            id=user_id,
            username=username,
            first_name="Client",
        ),
        photo=None,
        document=None,
        bot=bot,
        answer=AsyncMock(),
    )


async def fill_to_contact(state: FSMContext, *, username: str | None = "client"):
    test_settings = Settings(
        bot_token="123456:example-token",
        owner_telegram_id=123456,
        google_sheet_id="sheet-id",
        google_service_account_file=Path("credentials/service-account.json"),
        database_path=Path("data/requests.sqlite3"),
        max_files=5,
        max_file_size_mb=20,
        log_level="INFO",
    )
    await start_request(
        message("/start", username=username),
        state,
        test_settings,
    )
    await begin_request(message(CREATE_REQUEST_LABEL, username=username), state)
    await handle_name(message("Анна", username=username), state)
    await handle_task_description(
        message("Нужен сайт для небольшой компании", username=username), state
    )
    await handle_budget(message("10 000–50 000 рублей", username=username), state)
    await handle_deadline(message("До недели", username=username), state)


@pytest.mark.asyncio
async def test_first_start_begins_request_form(
    state: FSMContext,
    settings: Settings,
) -> None:
    response = message("/start")
    submission_service = SimpleNamespace(
        list_user_requests=AsyncMock(return_value=[]),
        has_pending_request=AsyncMock(return_value=False),
    )

    await start_request(response, state, settings, submission_service)

    assert await state.get_state() == RequestStates.name.state
    keyboard = response.answer.await_args.kwargs["reply_markup"]
    assert [
        button.text
        for row in keyboard.keyboard
        for button in row
    ] == [MENU_LABEL]


@pytest.mark.asyncio
async def test_returning_user_gets_menu_without_losing_state(
    state: FSMContext,
    settings: Settings,
) -> None:
    response = message("/start")
    submission_service = SimpleNamespace(
        list_user_requests=AsyncMock(return_value=[object()])
    )

    await start_request(response, state, settings, submission_service)

    assert await state.get_state() is None
    assert "С возвращением" in response.answer.await_args.args[0]
    assert [
        button.text
        for row in response.answer.await_args.kwargs["reply_markup"].keyboard
        for button in row
    ] == [MENU_LABEL]


@pytest.mark.asyncio
async def test_start_does_not_duplicate_a_request_waiting_for_sync(
    state: FSMContext,
    settings: Settings,
) -> None:
    response = message("/start")
    submission_service = SimpleNamespace(
        list_user_requests=AsyncMock(return_value=[]),
        has_pending_request=AsyncMock(return_value=True),
    )

    await start_request(response, state, settings, submission_service)

    assert await state.get_state() is None
    assert "синхронизируется" in response.answer.await_args.args[0]


@pytest.mark.asyncio
async def test_owner_start_menu_includes_admin_button(
    state: FSMContext,
    settings: Settings,
) -> None:
    response = message("/start", user_id=settings.owner_telegram_id)

    await start_request(response, state, settings)

    keyboard = response.answer.await_args.kwargs["reply_markup"]
    assert [
        button.text
        for row in keyboard.keyboard
        for button in row
    ] == [ADMIN_MENU_LABEL]


@pytest.mark.asyncio
async def test_user_menu_shows_user_buttons_and_hides_admin_for_clients(
    state: FSMContext,
    settings: Settings,
) -> None:
    await state.set_state(RequestStates.name)
    await state.update_data(name="Анна")
    response = message(MENU_LABEL, user_id=10)

    await open_user_menu(response, state, settings)

    assert await state.get_state() == RequestStates.name.state
    keyboard = response.answer.await_args.kwargs["reply_markup"]
    button_texts = [
        button.text
        for row in keyboard.keyboard
        for button in row
    ]
    assert CREATE_REQUEST_LABEL in button_texts
    assert MY_REQUESTS_LABEL in button_texts
    assert REQUEST_STATUS_LABEL in button_texts
    assert HELP_LABEL in button_texts
    assert COLLAPSE_LABEL in button_texts
    assert ADMIN_MENU_LABEL not in button_texts


@pytest.mark.asyncio
async def test_owner_user_menu_shows_user_buttons_without_admin(
    state: FSMContext,
    settings: Settings,
) -> None:
    response = message(MENU_LABEL, user_id=settings.owner_telegram_id)

    await open_user_menu(response, state, settings)

    keyboard = response.answer.await_args.kwargs["reply_markup"]
    button_texts = [
        button.text
        for row in keyboard.keyboard
        for button in row
    ]
    assert ADMIN_MENU_LABEL not in button_texts
    assert CREATE_REQUEST_LABEL in button_texts


@pytest.mark.asyncio
async def test_owner_admin_menu_shows_admin_buttons(
    state: FSMContext,
    settings: Settings,
) -> None:
    response = message(ADMIN_MENU_LABEL, user_id=settings.owner_telegram_id)

    await open_admin_menu(response, settings)

    keyboard = response.answer.await_args.kwargs["reply_markup"]
    button_texts = [
        button.text
        for row in keyboard.keyboard
        for button in row
    ]
    assert "📥 Все заявки" in button_texts
    assert "👥 Пользователи" in button_texts
    assert COLLAPSE_LABEL in button_texts


@pytest.mark.asyncio
async def test_request_menu_button_starts_form(state: FSMContext) -> None:
    response = message(CREATE_REQUEST_LABEL)

    await begin_request(response, state)

    assert await state.get_state() == RequestStates.name.state
    assert "Как вас зовут?" in response.answer.await_args.args[0]


@pytest.mark.asyncio
async def test_happy_path_collects_request_and_shows_review(state: FSMContext) -> None:
    await fill_to_contact(state)
    contact_message = message("Telegram")
    await handle_contact_method(contact_message, state)
    assert await state.get_state() == RequestStates.attachments.state

    review_message = message("Пропустить вложения")
    await handle_attachment_action(review_message, state)

    data = await state.get_data()
    assert await state.get_state() == RequestStates.review.state
    assert data["name"] == "Анна"
    assert data["budget"] == "10 000–50 000 рублей"
    assert data["telegram_id"] == 10
    assert data["telegram_username"] == "client"
    assert "Прикрепите фотографии" in contact_message.answer.await_args.args[0]
    assert "Проверьте заявку" in review_message.answer.await_args.args[0]


@pytest.mark.asyncio
async def test_invalid_name_does_not_advance_the_dialog(state: FSMContext) -> None:
    await begin_request(message(CREATE_REQUEST_LABEL), state)
    invalid = message("  ")

    await handle_name(invalid, state)

    assert await state.get_state() == RequestStates.name.state
    assert "имя" in invalid.answer.await_args.args[0].lower()


@pytest.mark.asyncio
async def test_email_choice_validates_email_before_review(state: FSMContext) -> None:
    await fill_to_contact(state)
    await handle_contact_method(message("Email"), state)
    invalid = message("not-an-email")

    await handle_email(invalid, state)

    assert await state.get_state() == RequestStates.email.state
    assert "корректный адрес" in invalid.answer.await_args.args[0]

    valid = message("client@example.com")
    await handle_email(valid, state)
    assert await state.get_state() == RequestStates.attachments.state
    await handle_attachment_action(message("Пропустить вложения"), state)
    data = await state.get_data()
    assert await state.get_state() == RequestStates.review.state
    assert data["email"] == "client@example.com"


@pytest.mark.asyncio
async def test_missing_telegram_username_offers_contact_and_checks_owner(
    state: FSMContext,
) -> None:
    await fill_to_contact(state, username=None)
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
    assert await state.get_state() == RequestStates.attachments.state
    await handle_attachment_action(message("Пропустить вложения"), state)
    data = await state.get_data()
    assert await state.get_state() == RequestStates.review.state
    assert data["contact_method"] == "telegram"
    assert data["phone"] == "+12025550100"


@pytest.mark.asyncio
async def test_editing_budget_returns_to_review(
    state: FSMContext,
    settings: Settings,
) -> None:
    await fill_to_contact(state)
    await handle_contact_method(message("Telegram"), state)
    await handle_attachment_action(message("Пропустить вложения"), state)
    await handle_review(message("Изменить данные"), state, settings)
    await handle_edit_field(message("Бюджет"), state)

    await handle_budget(message("Более 50 000 рублей"), state)

    data = await state.get_data()
    assert await state.get_state() == RequestStates.review.state
    assert data["budget"] == "Более 50 000 рублей"
    assert data["editing"] is False


@pytest.mark.asyncio
async def test_editing_contact_without_username_keeps_telegram_and_contact(
    state: FSMContext,
    settings: Settings,
) -> None:
    await fill_to_contact(state)
    await handle_contact_method(message("Telegram"), state)
    await handle_attachment_action(message("Пропустить вложения"), state)
    await handle_review(message("Изменить данные"), state, settings)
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
    await fill_to_contact(state)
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
    assert await state.get_state() == RequestStates.attachments.state
    await handle_attachment_action(message("Пропустить вложения"), state)
    data = await state.get_data()
    assert await state.get_state() == RequestStates.review.state
    assert data["phone"] == "+12025550100"


@pytest.mark.asyncio
async def test_typed_contact_share_option_gets_clear_instructions(
    state: FSMContext,
) -> None:
    await fill_to_contact(state, username=None)
    await handle_contact_method(message("Telegram", username=None), state)
    response = message("Поделиться телефоном", username=None)

    await handle_telegram_fallback(response, state)

    assert await state.get_state() == RequestStates.telegram_fallback.state
    assert "нажмите кнопку" in response.answer.await_args.args[0].lower()


def document_message(
    *,
    file_id: str = "file-id",
    unique_id: str = "unique-id",
    file_name: str = "brief.pdf",
    file_size: int | None = 1024,
    mime_type: str | None = "application/pdf",
):
    incoming = message()
    incoming.document = SimpleNamespace(
        file_id=file_id,
        file_unique_id=unique_id,
        file_name=file_name,
        file_size=file_size,
        mime_type=mime_type,
    )
    return incoming


@pytest.mark.asyncio
async def test_attachment_step_accepts_file_and_enforces_configured_count(
    state: FSMContext,
    settings: Settings,
) -> None:
    await fill_to_contact(state)
    await handle_contact_method(message("Telegram"), state)
    limited_settings = Settings(
        bot_token=settings.bot_token,
        owner_telegram_id=settings.owner_telegram_id,
        google_sheet_id=settings.google_sheet_id,
        google_service_account_file=settings.google_service_account_file,
        database_path=settings.database_path,
        max_files=1,
        max_file_size_mb=settings.max_file_size_mb,
        log_level=settings.log_level,
    )

    await handle_attachment(
        document_message(file_name="../../client brief.pdf"),
        state,
        limited_settings,
    )
    data = await state.get_data()
    assert len(data["attachments"]) == 1
    assert data["attachments"][0]["file_name"] == "client brief.pdf"

    second = document_message(file_id="other-file", unique_id="other-unique")
    await handle_attachment(second, state, limited_settings)
    assert "Достигнут лимит: 1 файл." in second.answer.await_args.args[0]
    assert len((await state.get_data())["attachments"]) == 1
    review = message("Готово")
    await handle_attachment_action(review, state)
    assert "client brief.pdf" in review.answer.await_args.args[0]


def test_dispatcher_injects_settings_and_serializes_user_updates(
    settings: Settings,
) -> None:
    dispatcher = create_dispatcher(settings)

    assert dispatcher["settings"] is settings
    assert dispatcher["submission_service"] is None
    assert isinstance(dispatcher.fsm.events_isolation, SimpleEventIsolation)
    assert len(dispatcher.sub_routers) == 1
    assert dispatcher.sub_routers[0].message.handlers


def test_duplicate_attachments_are_rejected() -> None:
    existing = validate_attachment(document_message())
    duplicate = validate_attachment(document_message(file_id="new-file"))

    with pytest.raises(AttachmentValidationError, match="уже прикреплён"):
        append_attachment([existing], duplicate)


@pytest.mark.asyncio
async def test_attachment_can_be_removed_before_review(state: FSMContext) -> None:
    await fill_to_contact(state)
    await handle_contact_method(message("Telegram"), state)
    settings = Settings(
        bot_token="123456:example-token",
        owner_telegram_id=123456,
        google_sheet_id="sheet-id",
        google_service_account_file=Path("credentials/service-account.json"),
        database_path=Path("data/requests.sqlite3"),
        max_files=5,
        max_file_size_mb=20,
        log_level="INFO",
    )
    await handle_attachment(document_message(), state, settings)

    await handle_attachment_action(message("Удалить последний файл"), state)
    review = message("Готово")
    await handle_attachment_action(review, state)

    assert await state.get_state() == RequestStates.review.state
    assert (await state.get_data())["attachments"] == []
    assert "Вложения:\nнет" in review.answer.await_args.args[0]


@pytest.mark.asyncio
async def test_attachments_can_be_edited_from_the_review(
    state: FSMContext,
    settings: Settings,
) -> None:
    await fill_to_contact(state)
    await handle_contact_method(message("Telegram"), state)
    await handle_attachment(document_message(), state, settings)
    await handle_attachment_action(message("Готово"), state)
    await handle_review(message("Изменить данные"), state, settings)
    await handle_edit_field(message("Вложения"), state)

    await handle_attachment_action(message("Удалить последний файл"), state)
    review = message("Готово")
    await handle_attachment_action(review, state)

    data = await state.get_data()
    assert await state.get_state() == RequestStates.review.state
    assert data["attachments"] == []
    assert data["editing"] is False
    assert "Вложения:\nнет" in review.answer.await_args.args[0]


@pytest.mark.parametrize(
    ("file_name", "file_size", "mime_type", "expected_error"),
    [
        ("payload.exe", 1024, "application/octet-stream", "не поддерживается"),
        ("photo.pdf", 1024, "image/jpeg", "не соответствует"),
        ("large.pdf", 21 * 1024 * 1024, "application/pdf", "превышает лимит"),
        ("unknown.pdf", None, "application/pdf", "определить размер"),
    ],
)
def test_attachment_validation_rejects_unsupported_or_unverifiable_files(
    file_name: str,
    file_size: int | None,
    mime_type: str,
    expected_error: str,
) -> None:
    with pytest.raises(AttachmentValidationError, match=expected_error):
        validate_attachment(
            document_message(
                file_name=file_name,
                file_size=file_size,
                mime_type=mime_type,
            )
        )


def test_photo_uses_largest_telegram_size() -> None:
    incoming = message()
    incoming.photo = [
        SimpleNamespace(
            file_id="small-file",
            file_unique_id="small-unique",
            file_size=512,
        ),
        SimpleNamespace(
            file_id="large-file",
            file_unique_id="large-unique",
            file_size=2048,
        ),
    ]

    attachment = validate_attachment(incoming)

    assert attachment["file_id"] == "large-file"
    assert attachment["file_size"] == 2048
    assert attachment["mime_type"] == "image/jpeg"
    assert attachment["kind"] == "photo"


@pytest.mark.asyncio
async def test_confirm_does_not_claim_request_was_saved(
    state: FSMContext,
    settings: Settings,
) -> None:
    await fill_to_contact(state)
    await handle_contact_method(message("Telegram"), state)
    await handle_attachment_action(message("Пропустить вложения"), state)
    response = message("Отправить заявку")

    await handle_review(response, state, settings)

    assert await state.get_state() == RequestStates.review.state
    answer = response.answer.await_args.args[0].lower()
    assert "сохранение заявки не настроено" in answer
    assert "данные не переданы" in answer


@pytest.mark.asyncio
async def test_confirm_submits_request_and_clears_state(
    state: FSMContext,
    settings: Settings,
) -> None:
    await fill_to_contact(state)
    await handle_contact_method(message("Telegram"), state)
    await handle_attachment_action(message("Пропустить вложения"), state)
    submission_service = SimpleNamespace(
        submit=AsyncMock(return_value=SubmissionResult("saved"))
    )
    response = message("Отправить заявку", bot=object())

    await handle_review(
        response,
        state,
        settings,
        submission_service,
    )

    submitted_id, payload, _ = submission_service.submit.await_args.args
    assert submitted_id == payload["request_id"]
    assert payload["name"] == "Анна"
    assert payload["attachments"] == []
    assert await state.get_state() is None
    assert "сохранена" in response.answer.await_args.args[0]
    keyboard = response.answer.await_args.kwargs["reply_markup"]
    assert [
        button.text
        for row in keyboard.keyboard
        for button in row
    ] == [MENU_LABEL]


@pytest.mark.asyncio
async def test_confirm_queued_request_tells_client_not_to_resubmit(
    state: FSMContext,
    settings: Settings,
) -> None:
    await fill_to_contact(state)
    await handle_contact_method(message("Telegram"), state)
    await handle_attachment_action(message("Пропустить вложения"), state)
    submission_service = SimpleNamespace(
        submit=AsyncMock(return_value=SubmissionResult("queued"))
    )
    response = message("Отправить заявку", bot=object())

    await handle_review(
        response,
        state,
        settings,
        submission_service,
    )

    answer = response.answer.await_args.args[0].lower()
    assert "принята в очередь" in answer
    assert "повторно отправлять заявку не нужно" in answer
    assert await state.get_state() is None


@pytest.mark.asyncio
async def test_cancel_clears_the_request(
    state: FSMContext,
    settings: Settings,
) -> None:
    await fill_to_contact(state)
    response = message("/cancel")

    await cancel_request(response, state, settings)

    assert await state.get_state() is None
    assert await state.get_data() == {}
    keyboard = response.answer.await_args.kwargs["reply_markup"]
    assert [
        button.text
        for row in keyboard.keyboard
        for button in row
    ] == [MENU_LABEL]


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

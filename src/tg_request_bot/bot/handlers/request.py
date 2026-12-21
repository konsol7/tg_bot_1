import logging
import sqlite3
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from aiogram import F, Router
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State
from aiogram.types import CallbackQuery, Message

from tg_request_bot.integrations.errors import GoogleIntegrationError
from tg_request_bot.bot.keyboards.admin import (
    admin_menu_keyboard,
    admin_panel_keyboard,
    admin_request_keyboard,
    admin_requests_keyboard,
)
from tg_request_bot.bot.keyboards.main_menu import (
    ADMIN_MENU_LABEL,
    ALL_REQUESTS_LABEL,
    COLLAPSE_LABEL,
    COMPLETED_REQUESTS_LABEL,
    CREATE_REQUEST_LABEL,
    HELP_LABEL,
    IN_PROGRESS_REQUESTS_LABEL,
    MENU_LABEL,
    MY_REQUESTS_LABEL,
    NEW_REQUESTS_LABEL,
    REQUEST_STATUS_LABEL,
    SETTINGS_LABEL,
    STATISTICS_LABEL,
    USERS_LABEL,
    main_menu_keyboard,
    user_menu_keyboard,
)
from tg_request_bot.bot.keyboards.user_menu import (
    user_request_keyboard,
    user_requests_keyboard,
)
from tg_request_bot.bot.keyboards.request import (
    ATTACHMENT_OPTIONS,
    CONTACT_OPTIONS,
    REVIEW_OPTIONS,
    TELEGRAM_FALLBACK_OPTIONS,
    budget_keyboard,
    attachment_keyboard,
    contact_keyboard,
    deadline_keyboard,
    edit_keyboard,
    phone_keyboard,
    review_keyboard,
    submitted_attachment_keyboard,
    submitted_edit_keyboard,
    telegram_fallback_keyboard,
)
from tg_request_bot.bot.states.request import RequestStates
from tg_request_bot.config import Settings
from tg_request_bot.services.attachments import (
    AttachmentValidationError,
    append_attachment,
    validate_attachment,
)
from tg_request_bot.services.request_flow import (
    format_request_summary,
    normalize_phone,
    validate_budget,
    validate_deadline,
    validate_email,
    validate_name,
    validate_task_description,
)
from tg_request_bot.services.request_admin import (
    RequestEditExpiredError,
    RequestEditNotAllowedError,
    RequestSummary,
    format_request_details,
)
from tg_request_bot.services.request_submission import (
    RequestSubmissionService,
    build_request_payload,
    new_submission_timestamp,
)
from tg_request_bot.services.request_status import (
    RequestStatus,
    STATUS_LABELS,
    parse_request_status,
)
from tg_request_bot.storage.requests import RequestStoreError

router = Router(name="request")
logger = logging.getLogger(__name__)

_EDIT_TARGETS = {
    "Имя": RequestStates.name,
    "Описание задачи": RequestStates.task_description,
    "Бюджет": RequestStates.budget,
    "Желаемый срок": RequestStates.deadline,
    "Способ связи": RequestStates.contact_method,
    "Вложения": RequestStates.attachments,
}


def _is_request_editable(
    request: RequestSummary,
    *,
    now: datetime | None = None,
) -> bool:
    if request.created_at_utc is None:
        return False
    current_time = now or datetime.now(timezone.utc)
    if current_time.tzinfo is None:
        raise ValueError("The current time must include a timezone.")
    elapsed = current_time.astimezone(timezone.utc) - request.created_at_utc
    return timedelta(0) <= elapsed <= timedelta(hours=48)


def _submitted_edit_preview(data: dict[str, object]) -> str:
    original = data.get("original_request")
    if not isinstance(original, dict):
        raise RuntimeError("Submitted request edit data is incomplete.")
    existing_links = data.get("existing_attachment_links", [])
    removed_links = data.get("removed_attachment_links", [])
    new_attachments = data.get("attachments", [])
    if not isinstance(existing_links, list) or not isinstance(removed_links, list):
        raise RuntimeError("Submitted request attachment data is invalid.")
    links = [link for link in existing_links if link not in removed_links]
    if isinstance(new_attachments, list):
        links.extend(
            f"Новый файл: {item['file_name']}"
            for item in new_attachments
            if isinstance(item, dict) and isinstance(item.get("file_name"), str)
        )
    preview = RequestSummary(
        request_id=str(original["request_id"]),
        created_at=str(original["created_at"]),
        name=str(data.get("name") or ""),
        task_description=str(data.get("task_description") or ""),
        budget=str(data.get("budget") or ""),
        deadline=str(data.get("deadline") or ""),
        contact_method=str(data.get("contact_method") or ""),
        phone=str(data.get("phone") or ""),
        email=str(data.get("email") or ""),
        telegram_id=str(original.get("telegram_id") or ""),
        telegram_username=str(original.get("telegram_username") or ""),
        attachment_links="\n".join(str(link) for link in links),
        status=str(original["status"]),
    )
    return format_request_details(preview)


def _attachment_keyboard(data: dict[str, object]):
    if data.get("submitted_edit"):
        existing_links = data.get("existing_attachment_links", [])
        removed_links = data.get("removed_attachment_links", [])
        attachments = data.get("attachments", [])
        existing_count = (
            len(existing_links) - len(removed_links)
            if isinstance(existing_links, list)
            and isinstance(removed_links, list)
            else 0
        )
        new_count = len(attachments) if isinstance(attachments, list) else 0
        return submitted_attachment_keyboard(
            existing_count=existing_count,
            new_count=new_count,
        )
    attachments = data.get("attachments", [])
    return attachment_keyboard(
        has_attachments=isinstance(attachments, list) and bool(attachments)
    )


async def _show_review(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    if data.get("editing"):
        await state.update_data(editing=False)
    await state.set_state(RequestStates.review)
    if data.get("submitted_edit"):
        await message.answer(
            _submitted_edit_preview(data),
            reply_markup=submitted_edit_keyboard(),
        )
        return
    await message.answer(
        format_request_summary(data),
        reply_markup=review_keyboard(),
    )


async def _continue_to_attachments_or_review(
    message: Message, state: FSMContext
) -> None:
    data = await state.get_data()
    if data.get("editing"):
        await _show_review(message, state)
        return
    await state.set_state(RequestStates.attachments)
    await message.answer(
        "Прикрепите фотографии или документы либо пропустите этот шаг. "
        "Файлы будут загружены только после подтверждения заявки.",
        reply_markup=attachment_keyboard(
            has_attachments=bool(data.get("attachments"))
        ),
    )


async def _continue_after_edit(
    message: Message,
    state: FSMContext,
    next_state: State,
    prompt: str,
    *,
    reply_markup=None,
) -> None:
    data = await state.get_data()
    if data.get("editing"):
        await state.update_data(editing=False)
        await _show_review(message, state)
        return
    await state.set_state(next_state)
    await message.answer(prompt, reply_markup=reply_markup)


async def _begin_request_flow(message: Message, state: FSMContext) -> None:
    await state.clear()
    await state.set_state(RequestStates.name)
    await message.answer(
        "Здравствуйте! Я помогу оформить вашу заявку.\n"
        "Ваши ответы, контактные данные и отправленные файлы будут "
        "использованы для её обработки и связи с вами. Вы можете остановить "
        "заполнение командой /cancel.\n\n"
        "Как вас зовут?",
        reply_markup=main_menu_keyboard(),
    )


@router.message(CommandStart())
async def start_request(
    message: Message,
    state: FSMContext,
    settings: Settings,
    submission_service: RequestSubmissionService | None = None,
) -> None:
    is_owner = _is_owner(message, settings)
    if is_owner:
        await message.answer(
            "Здравствуйте! Откройте меню администратора, чтобы посмотреть "
            "свои заявки или перейти в панель администратора.",
            reply_markup=main_menu_keyboard(is_owner=True),
        )
        return

    if await state.get_state() is not None:
        await message.answer(
            "Вы уже начали работу с заявкой. Ваш текущий шаг сохранён.",
            reply_markup=main_menu_keyboard(is_owner=False),
        )
        return
    if submission_service is None or message.from_user is None:
        await message.answer(
            "Не удалось проверить ваши заявки. Попробуйте ещё раз позже.",
            reply_markup=main_menu_keyboard(is_owner=False),
        )
        return
    try:
        requests = await submission_service.list_user_requests(
            message.from_user.id
        )
    except GoogleIntegrationError as error:
        logger.warning(
            "Could not check requests on /start (%s).",
            type(error).__name__,
        )
        await message.answer(
            "Не удалось проверить ваши заявки. Попробуйте ещё раз позже.",
            reply_markup=main_menu_keyboard(is_owner=False),
        )
        return
    if requests:
        await message.answer(
            "С возвращением! Нажмите «☰ Меню», чтобы посмотреть или "
            "отредактировать свои заявки.",
            reply_markup=main_menu_keyboard(is_owner=False),
        )
        return
    try:
        has_pending = await submission_service.has_pending_request(
            message.from_user.id
        )
    except (RequestStoreError, sqlite3.Error) as error:
        logger.warning(
            "Could not check pending requests on /start (%s).",
            type(error).__name__,
        )
        await message.answer(
            "Не удалось проверить состояние предыдущей заявки. "
            "Попробуйте ещё раз позже.",
            reply_markup=main_menu_keyboard(is_owner=False),
        )
        return
    if has_pending:
        await message.answer(
            "Ваша заявка ещё синхронизируется с Google. Не отправляйте её "
            "повторно; откройте «☰ Меню» и проверьте позже.",
            reply_markup=main_menu_keyboard(is_owner=False),
        )
        return
    await _begin_request_flow(message, state)


@router.message(F.text == CREATE_REQUEST_LABEL)
async def begin_request(
    message: Message,
    state: FSMContext,
    submission_service: RequestSubmissionService | None = None,
) -> None:
    if await state.get_state() is not None:
        await message.answer(
            "Сначала завершите или отмените текущий черновик."
        )
        return
    if submission_service is not None and message.from_user is not None:
        try:
            has_pending = await submission_service.has_pending_request(
                message.from_user.id
            )
        except (RequestStoreError, sqlite3.Error) as error:
            logger.warning(
                "Could not check pending requests before new request (%s).",
                type(error).__name__,
            )
            await message.answer(
                "Не удалось проверить предыдущую заявку. Попробуйте позже."
            )
            return
        if has_pending:
            await message.answer(
                "Ваша заявка ещё синхронизируется. Не создавайте дубликат."
            )
            return
    await _begin_request_flow(message, state)


@router.message(F.text == MENU_LABEL)
async def open_user_menu(
    message: Message,
    state: FSMContext,
    settings: Settings,
) -> None:
    data = await state.get_data()
    active_draft = (
        await state.get_state() is not None
        and not data.get("submitted_edit")
    )
    draft_note = ""
    if active_draft:
        draft_note = "\n\nУ вас есть незавершённая заявка. Вы можете продолжить её заполнение."
    await message.answer(
        "Выберите действие:" + draft_note,
        reply_markup=user_menu_keyboard(),
    )


@router.message(F.text == ADMIN_MENU_LABEL)
@router.message(Command("admin"))
async def open_admin_menu(
    message: Message,
    settings: Settings,
) -> None:
    if (
        message.from_user is None
        or message.from_user.id != settings.owner_telegram_id
    ):
        await message.answer(
            "Административное меню доступно только владельцу бота.",
            reply_markup=main_menu_keyboard(is_owner=False),
        )
        return
    await message.answer(
        "Панель администратора. Здесь можно посмотреть заявки и "
        "изменить их статусы.",
        reply_markup=admin_menu_keyboard(),
    )


@router.message(F.text == COLLAPSE_LABEL)
async def collapse_menu(
    message: Message,
    settings: Settings,
) -> None:
    is_owner = _is_owner(message, settings)
    await message.answer(
        "Меню свёрнуто.",
        reply_markup=main_menu_keyboard(is_owner=is_owner),
    )


@router.message(F.text == MY_REQUESTS_LABEL)
async def show_my_requests(
    message: Message,
    state: FSMContext,
    settings: Settings,
    submission_service: RequestSubmissionService | None = None,
) -> None:
    if submission_service is None or message.from_user is None:
        await message.answer(
            "Управление заявками не настроено.",
            reply_markup=user_menu_keyboard(),
        )
        return
    try:
        requests = await submission_service.list_user_requests(
            message.from_user.id
        )
    except GoogleIntegrationError as error:
        logger.warning(
            "Could not load user requests (%s).",
            type(error).__name__,
        )
        await message.answer(
            "Не удалось загрузить ваши заявки из Google Sheets.",
            reply_markup=user_menu_keyboard(),
        )
        return
    if not requests:
        try:
            has_pending = await submission_service.has_pending_request(
                message.from_user.id
            )
        except (RequestStoreError, sqlite3.Error) as error:
            logger.warning(
                "Could not check pending requests (%s).",
                type(error).__name__,
            )
            await message.answer(
                "Не удалось проверить предыдущую заявку.",
                reply_markup=user_menu_keyboard(),
            )
            return
        if has_pending:
            await message.answer(
                "Заявка ещё синхронизируется с Google и появится в списке "
                "после завершения. Отправлять её повторно не нужно.",
                reply_markup=user_menu_keyboard(),
            )
        else:
            await message.answer(
                "У вас пока нет отправленных заявок.",
                reply_markup=user_menu_keyboard(),
            )
        return
    await message.answer(
        "Ваши последние заявки. Нажмите на заявку, чтобы посмотреть "
        "статус и подробности.",
        reply_markup=user_requests_keyboard(requests, for_edit=False),
    )


@router.message(F.text == REQUEST_STATUS_LABEL)
async def show_request_status(
    message: Message,
    state: FSMContext,
    settings: Settings,
    submission_service: RequestSubmissionService | None = None,
) -> None:
    """Показывает заявки пользователя со статусами (то же, что «Мои заявки»)."""
    await show_my_requests(message, state, settings, submission_service)


@router.message(F.text == HELP_LABEL)
async def show_help(message: Message, settings: Settings) -> None:
    is_owner = _is_owner(message, settings)
    help_text = (
        "Это бот для подачи заявок.\n\n"
        "• «📝 Создать заявку» — оформить новую заявку.\n"
        "• «📋 Мои заявки» — посмотреть свои заявки и их статусы.\n"
        "• «🔎 Статус заявки» — проверить статус своих заявок.\n"
        "• «ℹ️ Помощь» — эта справка.\n"
        "• «⬅️ Свернуть меню» — скрыть клавиатуру, оставив только кнопку «☰ Меню».\n\n"
        "При возникновении вопросов обратитесь к владельцу бота."
    )
    if is_owner:
        help_text += (
            "\n\nАдминистративные функции:\n"
            "• «📥 Все заявки» — последние заявки всех пользователей.\n"
            "• «🆕 Новые заявки» — заявки со статусом «Зарегистрирована».\n"
            "• «⚙️ Заявки в работе» — заявки со статусом «В работе».\n"
            "• «✅ Завершённые заявки» — заявки со статусом «Выполнена».\n"
            "• «📊 Статистика», «👥 Пользователи», «⚙️ Настройки» — "
            "административные разделы.\n"
        )
    await message.answer(
        help_text,
        reply_markup=(
            admin_menu_keyboard() if is_owner else user_menu_keyboard()
        ),
    )


def _require_owner(
    message: Message, settings: Settings
) -> bool:
    return (
        message.from_user is not None
        and message.from_user.id == settings.owner_telegram_id
    )


@router.message(F.text == ALL_REQUESTS_LABEL)
async def admin_all_requests(
    message: Message,
    settings: Settings,
    submission_service: RequestSubmissionService | None = None,
) -> None:
    if not _require_owner(message, settings):
        await message.answer(
            "Административные функции доступны только владельцу бота.",
            reply_markup=user_menu_keyboard(),
        )
        return
    await _send_admin_request_list(
        message,
        submission_service,
        limit=10,
        title="Все заявки (последние 10):",
    )


@router.message(F.text == NEW_REQUESTS_LABEL)
async def admin_new_requests(
    message: Message,
    settings: Settings,
    submission_service: RequestSubmissionService | None = None,
) -> None:
    if not _require_owner(message, settings):
        await message.answer(
            "Административные функции доступны только владельцу бота.",
            reply_markup=user_menu_keyboard(),
        )
        return
    await _send_admin_request_list(
        message,
        submission_service,
        limit=10,
        status=RequestStatus.REGISTERED,
        title="Новые заявки («Зарегистрирована»):",
    )


@router.message(F.text == IN_PROGRESS_REQUESTS_LABEL)
async def admin_in_progress_requests(
    message: Message,
    settings: Settings,
    submission_service: RequestSubmissionService | None = None,
) -> None:
    if not _require_owner(message, settings):
        await message.answer(
            "Административные функции доступны только владельцу бота.",
            reply_markup=user_menu_keyboard(),
        )
        return
    await _send_admin_request_list(
        message,
        submission_service,
        limit=10,
        status=RequestStatus.IN_PROGRESS,
        title="Заявки в работе («В работе»):",
    )


@router.message(F.text == COMPLETED_REQUESTS_LABEL)
async def admin_completed_requests(
    message: Message,
    settings: Settings,
    submission_service: RequestSubmissionService | None = None,
) -> None:
    if not _require_owner(message, settings):
        await message.answer(
            "Административные функции доступны только владельцу бота.",
            reply_markup=user_menu_keyboard(),
        )
        return
    await _send_admin_request_list(
        message,
        submission_service,
        limit=10,
        status=RequestStatus.COMPLETED,
        title="Завершённые заявки («Выполнена»):",
    )


@router.message(F.text == STATISTICS_LABEL)
async def admin_statistics(
    message: Message,
    settings: Settings,
    submission_service: RequestSubmissionService | None = None,
) -> None:
    if not _require_owner(message, settings):
        await message.answer(
            "Административные функции доступны только владельцу бота.",
            reply_markup=user_menu_keyboard(),
        )
        return
    if submission_service is None:
        await message.answer(
            "Статистика не настроена.",
            reply_markup=admin_menu_keyboard(),
        )
        return
    try:
        requests = await submission_service.list_recent_requests(limit=10)
    except GoogleIntegrationError as error:
        logger.warning(
            "Could not load admin statistics (%s).",
            type(error).__name__,
        )
        await message.answer(
            "Не удалось загрузить статистику из Google Sheets.",
            reply_markup=admin_menu_keyboard(),
        )
        return
    from collections import Counter

    statuses = Counter(request.status for request in requests)
    lines = ["Статистика по последним заявкам:"]
    for status in RequestStatus:
        label = STATUS_LABELS[status]
        lines.append(f"• {label}: {statuses.get(status.value, 0)}")
    lines.append(f"\nВсего: {len(requests)}")
    await message.answer(
        "\n".join(lines),
        reply_markup=admin_menu_keyboard(),
    )


@router.message(F.text == USERS_LABEL)
async def admin_users(
    message: Message,
    settings: Settings,
    submission_service: RequestSubmissionService | None = None,
) -> None:
    if not _require_owner(message, settings):
        await message.answer(
            "Административные функции доступны только владельцу бота.",
            reply_markup=user_menu_keyboard(),
        )
        return
    if submission_service is None:
        await message.answer(
            "Список пользователей не настроен.",
            reply_markup=admin_menu_keyboard(),
        )
        return
    try:
        requests = await submission_service.list_recent_requests(limit=10)
    except GoogleIntegrationError as error:
        logger.warning(
            "Could not load users (%s).",
            type(error).__name__,
        )
        await message.answer(
            "Не удалось загрузить список пользователей из Google Sheets.",
            reply_markup=admin_menu_keyboard(),
        )
        return
    user_ids = {
        request.telegram_id
        for request in requests
        if request.telegram_id
    }
    lines = ["Пользователи с заявками:"]
    if user_ids:
        lines.extend(f"• Telegram ID: {uid}" for uid in sorted(user_ids))
    else:
        lines.append("Нет пользователей с заявками.")
    await message.answer(
        "\n".join(lines),
        reply_markup=admin_menu_keyboard(),
    )


@router.message(F.text == SETTINGS_LABEL)
async def admin_settings(message: Message, settings: Settings) -> None:
    if not _require_owner(message, settings):
        await message.answer(
            "Административные функции доступны только владельцу бота.",
            reply_markup=user_menu_keyboard(),
        )
        return
    await message.answer(
        "Раздел настроек.\n"
        "Токен бота и ID владельца задаются в переменных окружения "
        "(BOT_TOKEN, OWNER_TELEGRAM_ID).\n"
        "Изменения вступают в силу после перезапуска бота.",
        reply_markup=admin_menu_keyboard(),
    )


async def _send_admin_request_list(
    message: Message,
    submission_service: RequestSubmissionService | None,
    *,
    limit: int,
    status: RequestStatus | None = None,
    title: str,
) -> None:
    if submission_service is None:
        await message.answer(
            "Управление заявками не настроено.",
            reply_markup=admin_menu_keyboard(),
        )
        return
    try:
        requests = await submission_service.list_recent_requests(limit=limit)
    except GoogleIntegrationError as error:
        logger.warning(
            "Could not load admin request list (%s).",
            type(error).__name__,
        )
        await message.answer(
            "Не удалось загрузить заявки из Google Sheets.",
            reply_markup=admin_menu_keyboard(),
        )
        return
    if status is not None:
        requests = [
            request
            for request in requests
            if request.status == status.value
        ]
    if not requests:
        await message.answer(
            title + " Заявок не найдено.",
            reply_markup=admin_menu_keyboard(),
        )
        return
    await message.answer(
        title + " Нажмите на заявку, чтобы посмотреть подробности и "
        "изменить статус.",
        reply_markup=admin_requests_keyboard(requests),
    )


@router.message(Command("cancel"))
async def cancel_request(
    message: Message,
    state: FSMContext,
    settings: Settings,
) -> None:
    await state.clear()
    is_owner = _is_owner(message, settings)
    await message.answer(
        (
            "Действие отменено. Нажмите «☰ Меню», чтобы открыть панель."
            if is_owner
            else "Заполнение заявки отменено. Нажмите «☰ Меню» для продолжения."
        ),
        reply_markup=main_menu_keyboard(is_owner=is_owner),
    )


@router.message(RequestStates.name)
async def handle_name(message: Message, state: FSMContext) -> None:
    value = message.text or ""
    error = validate_name(value)
    if error:
        await message.answer(error)
        return

    await state.update_data(name=value.strip())
    await _continue_after_edit(
        message,
        state,
        RequestStates.task_description,
        "Опишите, пожалуйста, что вам нужно сделать.",
    )


@router.message(RequestStates.task_description)
async def handle_task_description(message: Message, state: FSMContext) -> None:
    value = message.text or ""
    error = validate_task_description(value)
    if error:
        await message.answer(error)
        return

    await state.update_data(task_description=value.strip())
    await _continue_after_edit(
        message,
        state,
        RequestStates.budget,
        "Какой бюджет вы планируете?",
        reply_markup=budget_keyboard(),
    )


@router.message(RequestStates.budget)
async def handle_budget(message: Message, state: FSMContext) -> None:
    value = message.text or ""
    error = validate_budget(value)
    if error:
        await message.answer(error, reply_markup=budget_keyboard())
        return

    await state.update_data(budget=value)
    await _continue_after_edit(
        message,
        state,
        RequestStates.deadline,
        "Когда нужно выполнить задачу?",
        reply_markup=deadline_keyboard(),
    )


@router.message(RequestStates.deadline)
async def handle_deadline(message: Message, state: FSMContext) -> None:
    value = message.text or ""
    error = validate_deadline(value)
    if error:
        await message.answer(error, reply_markup=deadline_keyboard())
        return

    await state.update_data(deadline=value)
    await _continue_after_edit(
        message,
        state,
        RequestStates.contact_method,
        "Как с вами удобнее связаться?",
        reply_markup=contact_keyboard(),
    )


@router.message(RequestStates.contact_method)
async def handle_contact_method(message: Message, state: FSMContext) -> None:
    value = message.text or ""
    if value not in CONTACT_OPTIONS:
        await message.answer(
            "Выберите Telegram, телефон или email.",
            reply_markup=contact_keyboard(),
        )
        return

    if value == "Телефон":
        data = await state.get_data()
        identity = (
            {}
            if data.get("submitted_edit")
            else {
                "telegram_username": None,
                "telegram_id": (
                    message.from_user.id if message.from_user else None
                ),
            }
        )
        await state.update_data(
            contact_method="phone",
            phone=None,
            email=None,
            **identity,
        )
        await state.set_state(RequestStates.phone)
        await message.answer(
            "Отправьте номер телефона текстом или нажмите «Поделиться телефоном».",
            reply_markup=phone_keyboard(),
        )
        return

    if value == "Email":
        data = await state.get_data()
        identity = (
            {}
            if data.get("submitted_edit")
            else {
                "telegram_username": None,
                "telegram_id": (
                    message.from_user.id if message.from_user else None
                ),
            }
        )
        await state.update_data(
            contact_method="email",
            phone=None,
            email=None,
            **identity,
        )
        await state.set_state(RequestStates.email)
        await message.answer("Укажите ваш email.")
        return

    user = message.from_user
    await state.update_data(
        contact_method="telegram",
        telegram_id=user.id if user else None,
        telegram_username=user.username if user else None,
        phone=None,
        email=None,
    )
    if user and user.username:
        await _continue_to_attachments_or_review(message, state)
        return

    await state.set_state(RequestStates.telegram_fallback)
    await message.answer(
        "У вашего аккаунта нет username. Поделитесь телефоном "
        "или выберите другой способ связи.",
        reply_markup=telegram_fallback_keyboard(),
    )


@router.message(RequestStates.telegram_fallback)
async def handle_telegram_fallback(message: Message, state: FSMContext) -> None:
    if message.contact:
        user = message.from_user
        if user is None or message.contact.user_id != user.id:
            await message.answer(
                "Пожалуйста, поделитесь собственным номером либо выберите "
                "телефон или email.",
                reply_markup=telegram_fallback_keyboard(),
            )
            return
        phone = normalize_phone(message.contact.phone_number)
        if phone is None:
            await message.answer(
                "Не удалось проверить этот номер. Выберите телефон или email.",
                reply_markup=telegram_fallback_keyboard(),
            )
            return
        await state.update_data(phone=phone)
        await _continue_to_attachments_or_review(message, state)
        return

    value = message.text or ""
    if value == "Использовать телефон":
        data = await state.get_data()
        updates = {
            "contact_method": "phone",
            "phone": None,
            "email": None,
        }
        if not data.get("submitted_edit"):
            updates["telegram_username"] = None
        await state.update_data(**updates)
        await state.set_state(RequestStates.phone)
        await message.answer(
            "Укажите номер телефона текстом или поделитесь контактом.",
            reply_markup=phone_keyboard(),
        )
        return
    if value == "Использовать email":
        data = await state.get_data()
        updates = {
            "contact_method": "email",
            "phone": None,
            "email": None,
        }
        if not data.get("submitted_edit"):
            updates["telegram_username"] = None
        await state.update_data(**updates)
        await state.set_state(RequestStates.email)
        await message.answer("Укажите ваш email.")
        return

    prompt = (
        "Нажмите кнопку «Поделиться телефоном», чтобы отправить свой контакт, "
        "или выберите другой способ связи."
        if value == TELEGRAM_FALLBACK_OPTIONS[0]
        else "Поделитесь телефоном или выберите другой способ связи."
    )
    await message.answer(prompt, reply_markup=telegram_fallback_keyboard())


@router.message(RequestStates.phone)
async def handle_phone(message: Message, state: FSMContext) -> None:
    if message.contact:
        user = message.from_user
        if user is None or message.contact.user_id != user.id:
            await message.answer(
                "Пожалуйста, отправьте собственный контакт или введите номер текстом.",
                reply_markup=phone_keyboard(),
            )
            return
        value = message.contact.phone_number
    else:
        value = message.text or ""

    phone = normalize_phone(value)
    if phone is None:
        await message.answer(
            "Введите корректный номер: от 7 до 15 цифр, можно использовать +, "
            "пробелы, скобки и дефисы.",
            reply_markup=phone_keyboard(),
        )
        return

    await state.update_data(phone=phone)
    await _continue_to_attachments_or_review(message, state)


@router.message(RequestStates.email)
async def handle_email(message: Message, state: FSMContext) -> None:
    value = message.text or ""
    error = validate_email(value)
    if error:
        await message.answer(error)
        return

    await state.update_data(email=value.strip())
    await _continue_to_attachments_or_review(message, state)


@router.message(RequestStates.edit_field)
async def handle_edit_field(message: Message, state: FSMContext) -> None:
    value = message.text or ""
    target = _EDIT_TARGETS.get(value)
    if target is None:
        await message.answer(
            "Выберите поле, которое хотите изменить.",
            reply_markup=edit_keyboard(),
        )
        return

    await state.update_data(editing=True)
    if target == RequestStates.contact_method:
        data = await state.get_data()
        if data.get("submitted_edit"):
            await state.update_data(
                contact_method=None,
                phone=None,
                email=None,
            )
        else:
            await state.update_data(
                contact_method=None,
                phone=None,
                email=None,
                telegram_username=None,
                telegram_id=message.from_user.id if message.from_user else None,
            )
        await state.set_state(target)
        await message.answer(
            "Выберите новый способ связи.",
            reply_markup=contact_keyboard(),
        )
        return

    await state.set_state(target)
    if target == RequestStates.attachments:
        data = await state.get_data()
        if data.get("submitted_edit"):
            existing_links = data.get("existing_attachment_links", [])
            removed_links = data.get("removed_attachment_links", [])
            new_attachments = data.get("attachments", [])
            active_count = (
                len(existing_links) - len(removed_links)
                if isinstance(existing_links, list)
                and isinstance(removed_links, list)
                else 0
            )
            new_count = (
                len(new_attachments) if isinstance(new_attachments, list) else 0
            )
            await message.answer(
                "Добавляйте файлы или удалите вложение из списка. "
                "Изменения вступят в силу после сохранения.",
                reply_markup=submitted_attachment_keyboard(
                    existing_count=active_count,
                    new_count=new_count,
                ),
            )
            return
        await message.answer(
            "Пришлите дополнительные фотографии или документы, удалите "
            "последний файл либо нажмите «Готово».",
            reply_markup=attachment_keyboard(
                has_attachments=bool(data.get("attachments"))
            ),
        )
        return

    prompts = {
        RequestStates.name: "Введите новое имя.",
        RequestStates.task_description: "Введите новое описание задачи.",
        RequestStates.budget: "Выберите новый бюджет.",
        RequestStates.deadline: "Выберите новый желаемый срок.",
    }
    keyboards = {
        RequestStates.budget: budget_keyboard(),
        RequestStates.deadline: deadline_keyboard(),
    }
    await message.answer(
        prompts[target],
        reply_markup=keyboards.get(target),
    )


@router.message(RequestStates.attachments, F.photo | F.document)
async def handle_attachment(
    message: Message,
    state: FSMContext,
    settings: Settings,
) -> None:
    data = await state.get_data()
    try:
        attachment = validate_attachment(
            message,
            max_file_size_mb=settings.max_file_size_mb,
        )
        attachments = data.get("attachments", [])
        if not isinstance(attachments, list):
            raise RuntimeError("Attachment state contains invalid data.")
        active_existing_count = 0
        if data.get("submitted_edit"):
            existing_links = data.get("existing_attachment_links", [])
            removed_links = data.get("removed_attachment_links", [])
            if not isinstance(existing_links, list) or not isinstance(
                removed_links,
                list,
            ):
                raise RuntimeError("Submitted attachment state is invalid.")
            active_existing_count = len(
                [link for link in existing_links if link not in removed_links]
            )
        updated_attachments = append_attachment(
            attachments,
            attachment,
            max_files=settings.max_files - active_existing_count,
        )
    except AttachmentValidationError as error:
        await message.answer(
            str(error),
            reply_markup=_attachment_keyboard(data),
        )
        return

    await state.update_data(attachments=updated_attachments)
    total_count = active_existing_count + len(updated_attachments)
    await message.answer(
        f"Файл принят ({total_count}/{settings.max_files}). "
        "Можно отправить ещё один файл или нажать «Готово».",
        reply_markup=_attachment_keyboard(
            {**data, "attachments": updated_attachments}
        ),
    )


@router.message(RequestStates.attachments)
async def handle_attachment_action(message: Message, state: FSMContext) -> None:
    value = message.text or ""
    data = await state.get_data()
    attachments = data.get("attachments", [])

    if data.get("submitted_edit"):
        existing_links = data.get("existing_attachment_links", [])
        removed_links = data.get("removed_attachment_links", [])
        if not isinstance(attachments, list) or not isinstance(
            existing_links,
            list,
        ) or not isinstance(removed_links, list):
            raise RuntimeError("Submitted attachment state is invalid.")
        active_links = [
            link for link in existing_links if link not in removed_links
        ]
        if value == "Готово":
            await _show_review(message, state)
            return
        if value.startswith("Удалить существующее вложение "):
            number = value.removeprefix("Удалить существующее вложение ")
            if not number.isdigit() or not 1 <= int(number) <= len(active_links):
                await message.answer(
                    "Это вложение уже недоступно для удаления.",
                    reply_markup=_attachment_keyboard(data),
                )
                return
            link = active_links[int(number) - 1]
            await state.update_data(
                removed_attachment_links=[*removed_links, link]
            )
            updated_data = await state.get_data()
            await message.answer(
                "Вложение будет удалено из заявки и перемещено в корзину "
                "Google Drive после сохранения.",
                reply_markup=_attachment_keyboard(updated_data),
            )
            return
        if value == "Удалить последний добавленный файл":
            if not attachments:
                await message.answer(
                    "Нет новых файлов, которые можно удалить.",
                    reply_markup=_attachment_keyboard(data),
                )
                return
            updated_attachments = attachments[:-1]
            await state.update_data(attachments=updated_attachments)
            await message.answer(
                "Последний добавленный файл удалён из изменений.",
                reply_markup=_attachment_keyboard(
                    {**data, "attachments": updated_attachments}
                ),
            )
            return
        await message.answer(
            "Прикрепите файл, выберите вложение для удаления или нажмите "
            "«Готово».",
            reply_markup=_attachment_keyboard(data),
        )
        return

    if value == ATTACHMENT_OPTIONS[0]:
        if not attachments:
            await message.answer(
                "Пока нет файлов, которые можно удалить.",
                reply_markup=attachment_keyboard(has_attachments=False),
            )
            return
        await state.update_data(attachments=attachments[:-1])
        remaining = attachments[:-1]
        await message.answer(
            "Последний прикреплённый файл удалён.",
            reply_markup=attachment_keyboard(has_attachments=bool(remaining)),
        )
        return
    if value in ATTACHMENT_OPTIONS[1:]:
        await _show_review(message, state)
        return

    await message.answer(
        "Отправьте фотографию или документ, либо нажмите «Готово» "
        "или «Пропустить вложения».",
        reply_markup=attachment_keyboard(has_attachments=bool(attachments)),
    )


@router.message(RequestStates.review)
async def handle_review(
    message: Message,
    state: FSMContext,
    settings: Settings,
    submission_service: RequestSubmissionService | None = None,
) -> None:
    value = message.text or ""
    data = await state.get_data()
    if data.get("submitted_edit"):
        if value == "Изменить данные":
            await state.set_state(RequestStates.edit_field)
            await message.answer(
                "Какое поле заявки хотите изменить?",
                reply_markup=edit_keyboard(),
            )
            return
        if value == "Отменить редактирование":
            await state.clear()
            await message.answer(
                "Редактирование отменено. Заявка не изменена.",
                reply_markup=main_menu_keyboard(
                    is_owner=_is_owner(message, settings)
                ),
            )
            return
        if value == "Сохранить изменения":
            if submission_service is None or message.from_user is None:
                await message.answer(
                    "Сохранение изменений не настроено. Заявка не изменена.",
                    reply_markup=submitted_edit_keyboard(),
                )
                return
            request_id = data.get("request_id")
            attachments = data.get("attachments", [])
            removed_links = data.get("removed_attachment_links", [])
            if (
                not isinstance(request_id, str)
                or not request_id
                or not isinstance(attachments, list)
                or not isinstance(removed_links, list)
            ):
                raise RuntimeError("Submitted request edit data is incomplete.")
            values = {
                field: str(data.get(field) or "")
                for field in (
                    "name",
                    "task_description",
                    "budget",
                    "deadline",
                    "contact_method",
                    "phone",
                    "email",
                    "telegram_username",
                )
            }
            try:
                result = await submission_service.update_user_request(
                    request_id,
                    message.from_user.id,
                    values,
                    attachments,
                    removed_links,
                    message.bot,
                )
            except RequestEditExpiredError:
                await state.clear()
                await message.answer(
                    "Срок редактирования истёк: заявку можно менять только "
                    "в течение 48 часов после отправки.",
                    reply_markup=main_menu_keyboard(
                        is_owner=_is_owner(message, settings)
                    ),
                )
                return
            except RequestEditNotAllowedError:
                await state.clear()
                await message.answer(
                    "Эта заявка недоступна для редактирования.",
                    reply_markup=main_menu_keyboard(
                        is_owner=_is_owner(message, settings)
                    ),
                )
                return
            except AttachmentValidationError as error:
                await message.answer(
                    f"Изменения не сохранены: {error}",
                    reply_markup=submitted_edit_keyboard(),
                )
                return
            except GoogleIntegrationError as error:
                logger.warning(
                    "Could not save edited request %s (%s).",
                    request_id,
                    type(error).__name__,
                )
                await message.answer(
                    "Не удалось подтвердить сохранение изменений. "
                    "Если добавлялись вложения, они могли загрузиться в Drive, "
                    "но не попасть в заявку. Проверьте заявку или попробуйте "
                    "снова.",
                    reply_markup=submitted_edit_keyboard(),
                )
                return
            except ValueError as error:
                await message.answer(
                    f"Изменения не сохранены: {error}",
                    reply_markup=submitted_edit_keyboard(),
                )
                return

            await state.clear()
            if not result.changed:
                response = "Изменений нет. Заявка не обновлялась."
            elif not result.owner_notified:
                response = (
                    "Изменения сохранены, но уведомление владельцу не "
                    "доставлено. Свяжитесь с владельцем бота."
                )
            else:
                response = "Изменения сохранены. Владелец уведомлён."
            if result.attachment_cleanup_failures:
                response += (
                    "\nНекоторые удалённые вложения убраны из заявки, но не "
                    "удалось переместить их в корзину Google Drive."
                )
            await message.answer(
                response,
                reply_markup=main_menu_keyboard(
                    is_owner=_is_owner(message, settings)
                ),
            )
            return
        await message.answer(
            "Выберите, сохранить изменения, продолжить редактирование "
            "или отменить его.",
            reply_markup=submitted_edit_keyboard(),
        )
        return

    if value == "Изменить данные":
        await state.set_state(RequestStates.edit_field)
        await message.answer(
            "Какое поле хотите изменить?",
            reply_markup=edit_keyboard(),
        )
        return
    if value == "Отменить заявку":
        await cancel_request(message, state, settings)
        return
    if value == "Отправить заявку":
        if submission_service is None:
            await message.answer(
                "Сохранение заявки не настроено. Заявка не отправлена, "
                "данные не переданы.",
                reply_markup=review_keyboard(),
            )
            return

        data = await state.get_data()
        request_id = data.get("submission_id")
        if not isinstance(request_id, str) or not request_id:
            request_id = str(uuid4())
        created_at = data.get("submission_created_at")
        if not isinstance(created_at, str) or not created_at:
            created_at = new_submission_timestamp()
        await state.update_data(
            submission_id=request_id,
            submission_created_at=created_at,
        )
        data = await state.get_data()
        try:
            payload = build_request_payload(data, request_id, created_at)
        except ValueError:
            await message.answer(
                "Не удалось проверить данные заявки. Проверьте поля и вложения.",
                reply_markup=review_keyboard(),
            )
            return

        try:
            result = await submission_service.submit(
                request_id,
                payload,
                message.bot,
            )
        except (RequestStoreError, sqlite3.Error) as error:
            logger.warning(
                "Could not persist request %s (%s).",
                request_id,
                type(error).__name__,
            )
            await message.answer(
                "Не удалось подтвердить сохранение заявки. Данные остались "
                "в анкете; попробуйте ещё раз позже.",
                reply_markup=review_keyboard(),
            )
            return

        if result.status == "rejected":
            await state.update_data(
                submission_id=None,
                submission_created_at=None,
            )
            await message.answer(
                f"Заявка не отправлена: {result.message or 'вложение не прошло проверку.'} "
                "Исправьте вложения и отправьте заявку ещё раз.",
                reply_markup=review_keyboard(),
            )
            return

        if result.status == "queued":
            response = (
                f"Заявка {request_id} принята в очередь и сохранена локально. "
                "Не удалось завершить синхронизацию с Google; система повторит "
                "попытку автоматически. "
                "Повторно отправлять заявку не нужно."
            )
        else:
            response = f"Заявка {request_id} сохранена. Спасибо!"
        await message.answer(
            response,
            reply_markup=main_menu_keyboard(
                is_owner=_is_owner(message, settings)
            ),
        )
        await state.clear()
        return
    if value not in REVIEW_OPTIONS:
        await message.answer(
            "Проверьте заявку и выберите действие кнопкой ниже.",
            reply_markup=review_keyboard(),
        )


def _is_owner(message: Message, settings: Settings) -> bool:
    return (
        message.from_user is not None
        and message.from_user.id == settings.owner_telegram_id
    )


@router.callback_query(F.data.startswith("s:"))
async def handle_request_status_callback(
    callback: CallbackQuery,
    settings: Settings,
    submission_service: RequestSubmissionService | None = None,
) -> None:
    if callback.from_user.id != settings.owner_telegram_id:
        await callback.answer(
            "Менять статус может только владелец бота.",
            show_alert=True,
        )
        return
    if submission_service is None:
        await callback.answer(
            "Обновление статуса не настроено.",
            show_alert=True,
        )
        return

    parts = (callback.data or "").split(":", maxsplit=2)
    if len(parts) != 3 or not parts[1]:
        await callback.answer("Некорректная команда статуса.", show_alert=True)
        return
    status = parse_request_status(parts[2])
    if status is None:
        await callback.answer("Неизвестный статус заявки.", show_alert=True)
        return

    try:
        result = await submission_service.update_request_status(
            parts[1],
            status,
            callback.bot,
        )
    except GoogleIntegrationError as error:
        logger.warning(
            "Could not update request status (%s).",
            type(error).__name__,
        )
        await callback.answer(
            "Не удалось обновить статус в Google Sheets.",
            show_alert=True,
        )
        return

    status_label = STATUS_LABELS[status]
    if not result.changed:
        await callback.answer(
            f"Статус уже «{status_label}». Клиенту повторно не отправляли."
        )
    elif result.client_notified:
        await callback.answer(
            f"Статус «{status_label}» сохранён, клиент уведомлён."
        )
    else:
        await callback.answer(
            f"Статус «{status_label}» сохранён, но уведомление клиенту "
            "не отправлено.",
            show_alert=True,
        )


@router.callback_query(F.data.startswith("user:"))
async def handle_user_menu_callback(
    callback: CallbackQuery,
    state: FSMContext,
    settings: Settings,
    submission_service: RequestSubmissionService | None = None,
) -> None:
    message = callback.message
    if not isinstance(message, Message):
        await callback.answer(
            "Не удалось открыть это меню.",
            show_alert=True,
        )
        return
    parts = (callback.data or "").split(":", maxsplit=2)
    if parts == ["user", "menu"]:
        await message.answer(
            "Выберите действие:",
            reply_markup=user_menu_keyboard(),
        )
        await callback.answer()
        return
    if parts == ["user", "draft"]:
        data = await state.get_data()
        if await state.get_state() is None or data.get("submitted_edit"):
            await callback.answer("Незавершённой заявки нет.", show_alert=True)
            return
        await _show_review(message, state)
        await callback.answer()
        return
    if parts == ["user", "new"]:
        if submission_service is None:
            await callback.answer(
                "Создание заявки не настроено.",
                show_alert=True,
            )
            return
        if await state.get_state() is not None:
            await callback.answer(
                "Сначала завершите или отмените текущее редактирование/черновик.",
                show_alert=True,
            )
            return
        try:
            has_pending = await submission_service.has_pending_request(
                callback.from_user.id
            )
        except (RequestStoreError, sqlite3.Error) as error:
            logger.warning(
                "Could not check pending requests (%s).",
                type(error).__name__,
            )
            await callback.answer(
                "Не удалось проверить предыдущую заявку.",
                show_alert=True,
            )
            return
        if has_pending:
            await callback.answer(
                "Заявка ещё синхронизируется. Не создавайте дубликат.",
                show_alert=True,
            )
            return
        await _begin_request_flow(message, state)
        await callback.answer()
        return
    if submission_service is None:
        await callback.answer(
            "Управление заявками не настроено.",
            show_alert=True,
        )
        return
    try:
        requests = await submission_service.list_user_requests(
            callback.from_user.id
        )
    except GoogleIntegrationError as error:
        logger.warning(
            "Could not load user requests (%s).",
            type(error).__name__,
        )
        await callback.answer(
            "Не удалось загрузить ваши заявки из Google Sheets.",
            show_alert=True,
        )
        return

    if parts == ["user", "requests"]:
        if not requests:
            try:
                has_pending = await submission_service.has_pending_request(
                    callback.from_user.id
                )
            except (RequestStoreError, sqlite3.Error) as error:
                logger.warning(
                    "Could not check pending requests (%s).",
                    type(error).__name__,
                )
                await callback.answer(
                    "Не удалось проверить предыдущую заявку.",
                    show_alert=True,
                )
                return
            if has_pending:
                await message.answer(
                    "Заявка ещё синхронизируется с Google и появится в списке "
                    "после завершения. Отправлять её повторно не нужно."
                )
            else:
                await message.answer("У вас пока нет отправленных заявок.")
        else:
            await message.answer(
                "Ваши последние заявки. Нажмите на заявку, чтобы посмотреть "
                "статус и подробности.",
                reply_markup=user_requests_keyboard(requests, for_edit=False),
            )
        await callback.answer()
        return
    if parts == ["user", "edit"]:
        editable = [request for request in requests if _is_request_editable(request)]
        if not editable:
            await message.answer(
                "Нет заявок, доступных для редактирования. Изменения можно "
                "вносить в течение 48 часов после отправки."
            )
        else:
            await message.answer(
                "Выберите заявку для редактирования:",
                reply_markup=user_requests_keyboard(editable, for_edit=True),
            )
        await callback.answer()
        return

    if len(parts) != 3 or parts[1] not in {"request", "edit"} or not parts[2]:
        await callback.answer("Неизвестный пункт меню.", show_alert=True)
        return
    request = next(
        (item for item in requests if item.request_id == parts[2]),
        None,
    )
    if request is None:
        await callback.answer(
            "Заявка не найдена или недоступна.",
            show_alert=True,
        )
        return
    can_edit = _is_request_editable(request)
    if parts[1] == "request":
        await message.answer(
            format_request_details(request),
            reply_markup=user_request_keyboard(
                request.request_id,
                can_edit=can_edit,
            ),
        )
        await callback.answer()
        return

    current_data = await state.get_data()
    if await state.get_state() is not None and not current_data.get(
        "submitted_edit"
    ):
        await callback.answer(
            "Сначала завершите или отмените текущий черновик.",
            show_alert=True,
        )
        return
    if not can_edit:
        await callback.answer(
            "Срок редактирования истёк: доступны только первые 48 часов.",
            show_alert=True,
        )
        return
    original = {
        "request_id": request.request_id,
        "created_at": request.created_at,
        "status": request.status,
        "telegram_id": request.telegram_id,
        "telegram_username": request.telegram_username,
    }
    await state.clear()
    await state.update_data(
        submitted_edit=True,
        editing=False,
        request_id=request.request_id,
        original_request=original,
        name=request.name,
        task_description=request.task_description,
        budget=request.budget,
        deadline=request.deadline,
        contact_method=request.contact_method,
        phone=request.phone,
        email=request.email,
        telegram_id=callback.from_user.id,
        telegram_username=request.telegram_username,
        existing_attachment_links=request.attachment_links.splitlines(),
        removed_attachment_links=[],
        attachments=[],
    )
    await state.set_state(RequestStates.review)
    edit_data = await state.get_data()
    await message.answer(
        _submitted_edit_preview(edit_data),
        reply_markup=submitted_edit_keyboard(),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("admin:"))
async def handle_admin_panel_callback(
    callback: CallbackQuery,
    settings: Settings,
    submission_service: RequestSubmissionService | None = None,
) -> None:
    if callback.from_user.id != settings.owner_telegram_id:
        await callback.answer(
            "Панель доступна только владельцу бота.",
            show_alert=True,
        )
        return
    if submission_service is None:
        await callback.answer(
            "Панель заявок не настроена.",
            show_alert=True,
        )
        return

    message = callback.message
    if not isinstance(message, Message):
        await callback.answer(
            "Не удалось открыть панель из этого сообщения.",
            show_alert=True,
        )
        return

    parts = (callback.data or "").split(":", maxsplit=2)
    if parts == ["admin", "menu"]:
        await message.answer(
            "Панель владельца.",
            reply_markup=admin_panel_keyboard(),
        )
        await callback.answer()
        return

    if parts == ["admin", "list"]:
        try:
            requests = await submission_service.list_recent_requests(limit=10)
        except GoogleIntegrationError as error:
            logger.warning(
                "Could not load admin request list (%s).",
                type(error).__name__,
            )
            await callback.answer(
                "Не удалось загрузить заявки из Google Sheets.",
                show_alert=True,
            )
            return
        if not requests:
            await message.answer(
                "В таблице пока нет заявок.",
                reply_markup=admin_panel_keyboard(),
            )
        else:
            await message.answer(
                "Последние заявки (сначала новые). Нажмите на заявку, "
                "чтобы посмотреть подробности и изменить статус.",
                reply_markup=admin_requests_keyboard(requests),
            )
        await callback.answer()
        return

    if len(parts) == 3 and parts[:2] == ["admin", "request"] and parts[2]:
        request_id = parts[2]
        try:
            requests = await submission_service.list_recent_requests(limit=10)
        except GoogleIntegrationError as error:
            logger.warning(
                "Could not load admin request details (%s).",
                type(error).__name__,
            )
            await callback.answer(
                "Не удалось загрузить заявку из Google Sheets.",
                show_alert=True,
            )
            return
        request = next(
            (item for item in requests if item.request_id == request_id),
            None,
        )
        if request is None:
            await callback.answer(
                "Заявка не найдена в списке последних 10.",
                show_alert=True,
            )
            return
        await message.answer(
            format_request_details(request),
            reply_markup=admin_request_keyboard(request_id),
        )
        await callback.answer()
        return

    await callback.answer("Неизвестная команда панели.", show_alert=True)


def get_request_router() -> Router:
    return router

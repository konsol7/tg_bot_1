import logging
import sqlite3
from uuid import uuid4

from aiogram import F, Router
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State
from aiogram.types import CallbackQuery, Message, ReplyKeyboardRemove

from tg_request_bot.integrations.errors import GoogleIntegrationError
from tg_request_bot.bot.keyboards.admin import (
    admin_panel_keyboard,
    admin_request_keyboard,
    admin_requests_keyboard,
)
from tg_request_bot.bot.keyboards.main_menu import (
    ADMIN_MENU_LABEL,
    REQUEST_MENU_LABEL,
    main_menu_keyboard,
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
from tg_request_bot.services.request_admin import format_request_details
from tg_request_bot.services.request_submission import (
    RequestSubmissionService,
    build_request_payload,
    new_submission_timestamp,
)
from tg_request_bot.services.request_status import (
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


async def _show_review(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    if data.get("editing"):
        await state.update_data(editing=False)
    await state.set_state(RequestStates.review)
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


@router.message(CommandStart())
async def start_request(
    message: Message,
    state: FSMContext,
    settings: Settings,
) -> None:
    await state.clear()
    await message.answer(
        "Здравствуйте! Выберите действие в меню ниже.\n"
        "Чтобы оформить заявку, нажмите «Оставить заявку».",
        reply_markup=main_menu_keyboard(
            is_owner=_is_owner(message, settings)
        ),
    )


@router.message(F.text == REQUEST_MENU_LABEL)
async def begin_request(message: Message, state: FSMContext) -> None:
    await state.clear()
    await state.set_state(RequestStates.name)
    await message.answer(
        "Здравствуйте! Я помогу оформить вашу заявку.\n"
        "Ваши ответы, контактные данные и отправленные файлы будут "
        "использованы для её "
        "обработки и связи с вами. Вы можете остановить заполнение "
        "командой /cancel.\n\n"
        "Как вас зовут?",
        reply_markup=ReplyKeyboardRemove(),
    )


@router.message(F.text == ADMIN_MENU_LABEL)
@router.message(Command("admin"))
async def open_admin_panel(
    message: Message,
    settings: Settings,
) -> None:
    if (
        message.from_user is None
        or message.from_user.id != settings.owner_telegram_id
    ):
        await message.answer("Панель доступна только владельцу бота.")
        return
    await message.answer(
        "Панель владельца. Здесь можно посмотреть последние заявки "
        "и изменить их статусы.",
        reply_markup=admin_panel_keyboard(),
    )


@router.message(Command("cancel"))
async def cancel_request(
    message: Message,
    state: FSMContext,
    settings: Settings,
) -> None:
    await state.clear()
    await message.answer(
        "Заполнение заявки отменено. Выберите действие в меню ниже.",
        reply_markup=main_menu_keyboard(
            is_owner=_is_owner(message, settings)
        ),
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
        await state.update_data(
            contact_method="phone",
            phone=None,
            email=None,
            telegram_username=None,
            telegram_id=message.from_user.id if message.from_user else None,
        )
        await state.set_state(RequestStates.phone)
        await message.answer(
            "Отправьте номер телефона текстом или нажмите «Поделиться телефоном».",
            reply_markup=phone_keyboard(),
        )
        return

    if value == "Email":
        await state.update_data(
            contact_method="email",
            phone=None,
            email=None,
            telegram_username=None,
            telegram_id=message.from_user.id if message.from_user else None,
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
        await state.update_data(
            contact_method="phone",
            phone=None,
            email=None,
            telegram_username=None,
        )
        await state.set_state(RequestStates.phone)
        await message.answer(
            "Укажите номер телефона текстом или поделитесь контактом.",
            reply_markup=phone_keyboard(),
        )
        return
    if value == "Использовать email":
        await state.update_data(
            contact_method="email",
            phone=None,
            email=None,
            telegram_username=None,
        )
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
    try:
        attachment = validate_attachment(
            message,
            max_file_size_mb=settings.max_file_size_mb,
        )
        data = await state.get_data()
        attachments = data.get("attachments", [])
        if not isinstance(attachments, list):
            raise RuntimeError("Attachment state contains invalid data.")
        updated_attachments = append_attachment(
            attachments,
            attachment,
            max_files=settings.max_files,
        )
    except AttachmentValidationError as error:
        await message.answer(
            str(error),
            reply_markup=attachment_keyboard(
                has_attachments=bool((await state.get_data()).get("attachments"))
            ),
        )
        return

    await state.update_data(attachments=updated_attachments)
    await message.answer(
        f"Файл принят ({len(updated_attachments)}/{settings.max_files}). "
        "Можно отправить ещё один файл или нажать «Готово».",
        reply_markup=attachment_keyboard(has_attachments=True),
    )


@router.message(RequestStates.attachments)
async def handle_attachment_action(message: Message, state: FSMContext) -> None:
    value = message.text or ""
    data = await state.get_data()
    attachments = data.get("attachments", [])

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

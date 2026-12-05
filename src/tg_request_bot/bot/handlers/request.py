from aiogram import Router
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State
from aiogram.types import Message, ReplyKeyboardRemove

from tg_request_bot.bot.keyboards.request import (
    CONTACT_OPTIONS,
    REVIEW_OPTIONS,
    TELEGRAM_FALLBACK_OPTIONS,
    budget_keyboard,
    contact_keyboard,
    deadline_keyboard,
    edit_keyboard,
    phone_keyboard,
    review_keyboard,
    telegram_fallback_keyboard,
)
from tg_request_bot.bot.states.request import RequestStates
from tg_request_bot.services.request_flow import (
    format_request_summary,
    normalize_phone,
    validate_budget,
    validate_deadline,
    validate_email,
    validate_name,
    validate_task_description,
)

router = Router(name="request")

_EDIT_TARGETS = {
    "Имя": RequestStates.name,
    "Описание задачи": RequestStates.task_description,
    "Бюджет": RequestStates.budget,
    "Желаемый срок": RequestStates.deadline,
    "Способ связи": RequestStates.contact_method,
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
async def start_request(message: Message, state: FSMContext) -> None:
    await state.clear()
    await state.set_state(RequestStates.name)
    await message.answer(
        "Здравствуйте! Я помогу оформить вашу заявку.\n"
        "Ваши ответы и контактные данные будут использованы для её "
        "обработки и связи с вами. Вы можете остановить заполнение "
        "командой /cancel.\n\n"
        "Как вас зовут?",
        reply_markup=ReplyKeyboardRemove(),
    )


@router.message(Command("cancel"))
async def cancel_request(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer(
        "Заполнение заявки отменено. Чтобы начать заново, отправьте /start.",
        reply_markup=ReplyKeyboardRemove(),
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
        await _show_review(message, state)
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
        await _show_review(message, state)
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
    await _show_review(message, state)


@router.message(RequestStates.email)
async def handle_email(message: Message, state: FSMContext) -> None:
    value = message.text or ""
    error = validate_email(value)
    if error:
        await message.answer(error)
        return

    await state.update_data(email=value.strip())
    await _show_review(message, state)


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


@router.message(RequestStates.review)
async def handle_review(message: Message, state: FSMContext) -> None:
    value = message.text or ""
    if value == "Изменить данные":
        await state.set_state(RequestStates.edit_field)
        await message.answer(
            "Какое поле хотите изменить?",
            reply_markup=edit_keyboard(),
        )
        return
    if value == "Отменить заявку":
        await cancel_request(message, state)
        return
    if value == "Отправить заявку":
        await message.answer(
            "На этом этапе заявка ещё не отправлена: сохранение будет "
            "подключено на следующих этапах. Ваши данные не сохранены в таблицу.",
            reply_markup=review_keyboard(),
        )
        return
    if value not in REVIEW_OPTIONS:
        await message.answer(
            "Проверьте заявку и выберите действие кнопкой ниже.",
            reply_markup=review_keyboard(),
        )


def get_request_router() -> Router:
    return router

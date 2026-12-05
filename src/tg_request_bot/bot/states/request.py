from aiogram.fsm.state import State, StatesGroup


class RequestStates(StatesGroup):
    name = State()
    task_description = State()
    budget = State()
    deadline = State()
    contact_method = State()
    telegram_fallback = State()
    phone = State()
    email = State()
    attachments = State()
    edit_field = State()
    review = State()

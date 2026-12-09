from aiogram.types import KeyboardButton, ReplyKeyboardMarkup

REQUEST_MENU_LABEL = "Оставить заявку"
ADMIN_MENU_LABEL = "Панель администратора"


def main_menu_keyboard(*, is_owner: bool) -> ReplyKeyboardMarkup:
    labels = [REQUEST_MENU_LABEL]
    if is_owner:
        labels.append(ADMIN_MENU_LABEL)

    return ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text=label)] for label in labels],
        resize_keyboard=True,
        one_time_keyboard=False,
        input_field_placeholder="Выберите действие",
    )

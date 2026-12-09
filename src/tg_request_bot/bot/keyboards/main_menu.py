from aiogram.types import KeyboardButton, ReplyKeyboardMarkup

MENU_LABEL = "Меню"
REQUEST_MENU_LABEL = "Оставить заявку"
ADMIN_MENU_LABEL = "Панель администратора"


def main_menu_keyboard() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text=MENU_LABEL)]],
        resize_keyboard=True,
        one_time_keyboard=False,
        input_field_placeholder="Откройте меню",
    )

from aiogram.types import KeyboardButton, ReplyKeyboardMarkup

MENU_LABEL = "☰ Меню"
ADMIN_MENU_LABEL = "☰ Меню администратора"
COLLAPSE_LABEL = "⬅️ Свернуть меню"

# --- Кнопки пользовательского меню ---
CREATE_REQUEST_LABEL = "📝 Создать заявку"
MY_REQUESTS_LABEL = "📋 Мои заявки"
REQUEST_STATUS_LABEL = "🔎 Статус заявки"
HELP_LABEL = "ℹ️ Помощь"

# --- Кнопки административного меню ---
ALL_REQUESTS_LABEL = "📥 Все заявки"
NEW_REQUESTS_LABEL = "🆕 Новые заявки"
IN_PROGRESS_REQUESTS_LABEL = "⚙️ Заявки в работе"
COMPLETED_REQUESTS_LABEL = "✅ Завершённые заявки"
STATISTICS_LABEL = "📊 Статистика"
USERS_LABEL = "👥 Пользователи"
SETTINGS_LABEL = "⚙️ Настройки"


def main_menu_keyboard(*, is_owner: bool = False) -> ReplyKeyboardMarkup:
    """Первичная постоянная клавиатура с одной кнопкой «Меню».

    Для обычного пользователя — «☰ Меню», для администратора —
    «☰ Меню администратора». Клавиатура постоянная (is_persistent=True),
    остаётся у поля ввода после перезапуска и повторного входа.
    """
    label = ADMIN_MENU_LABEL if is_owner else MENU_LABEL
    return ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text=label)]],
        resize_keyboard=True,
        is_persistent=True,
        input_field_placeholder="Откройте меню",
    )


def user_menu_keyboard() -> ReplyKeyboardMarkup:
    """Двухуровневое пользовательское меню (ReplyKeyboardMarkup).

    Открывается после нажатия «☰ Меню». Содержит основные действия и
    кнопку сворачивания внизу.
    """
    rows = [
        [KeyboardButton(text=CREATE_REQUEST_LABEL)],
        [KeyboardButton(text=MY_REQUESTS_LABEL)],
        [KeyboardButton(text=REQUEST_STATUS_LABEL)],
        [KeyboardButton(text=HELP_LABEL)],
        [KeyboardButton(text=COLLAPSE_LABEL)],
    ]
    return ReplyKeyboardMarkup(
        keyboard=rows,
        resize_keyboard=True,
        is_persistent=True,
        input_field_placeholder="Выберите действие",
    )

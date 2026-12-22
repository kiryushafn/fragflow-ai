from __future__ import annotations

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo

from .constants import DURATION_OPTIONS, FORMAT_OPTIONS, GAME_LABELS, STYLE_LABELS


def _markup(rows: list[list[InlineKeyboardButton | tuple[str, str]]]) -> InlineKeyboardMarkup:
    keyboard: list[list[InlineKeyboardButton]] = []
    for row in rows:
        buttons: list[InlineKeyboardButton] = []
        for item in row:
            if isinstance(item, InlineKeyboardButton):
                buttons.append(item)
            else:
                text, data = item
                buttons.append(InlineKeyboardButton(text=text, callback_data=data))
        keyboard.append(buttons)
    return InlineKeyboardMarkup(inline_keyboard=keyboard)


def miniapp_button(webapp_url: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(text="🎛 Открыть мини-приложение", web_app=WebAppInfo(url=webapp_url))


def main_menu_keyboard(webapp_url: str | None = None) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton | tuple[str, str]]] = []
    if webapp_url:
        rows.append([miniapp_button(webapp_url)])
    rows.append([("🎬 Создать ролик", "menu:create")])
    rows.append([("❓ Помощь", "menu:help")])
    return _markup(rows)


def miniapp_keyboard(webapp_url: str) -> InlineKeyboardMarkup:
    return _markup([[miniapp_button(webapp_url)]])


def game_keyboard() -> InlineKeyboardMarkup:
    items = [(f"🎮 {label}", f"flow:game:{code}") for code, label in GAME_LABELS.items()]
    rows = [items[i : i + 2] for i in range(0, len(items), 2)]
    rows.append([("❌ Отмена", "flow:cancel")])
    return _markup(rows)


def style_keyboard() -> InlineKeyboardMarkup:
    items = [(f"✨ {label}", f"flow:style:{code}") for code, label in STYLE_LABELS.items()]
    rows = [items[i : i + 3] for i in range(0, len(items), 3)]
    rows.append([("❌ Отмена", "flow:cancel")])
    return _markup(rows)


def duration_keyboard() -> InlineKeyboardMarkup:
    items = [(f"⏱ {d} сек", f"flow:duration:{d}") for d in DURATION_OPTIONS]
    rows = [items[i : i + 3] for i in range(0, len(items), 3)]
    rows.append([("❌ Отмена", "flow:cancel")])
    return _markup(rows)


def format_keyboard() -> InlineKeyboardMarkup:
    items = [(label, f"flow:format:{code}") for code, (label, _, _) in FORMAT_OPTIONS.items()]
    rows = [items[i : i + 2] for i in range(0, len(items), 2)]
    rows.append([("❌ Отмена", "flow:cancel")])
    return _markup(rows)


def clips_keyboard() -> InlineKeyboardMarkup:
    return _markup(
        [
            [("✅ Готово", "clips:done"), ("🗑 Очистить", "clips:clear")],
            [("❌ Отмена", "flow:cancel")],
        ]
    )


def music_keyboard() -> InlineKeyboardMarkup:
    return _markup(
        [
            [("⏭ Без музыки", "music:skip")],
            [("❌ Отмена", "flow:cancel")],
        ]
    )


def confirm_keyboard() -> InlineKeyboardMarkup:
    return _markup(
        [
            [("🚀 Запустить монтаж", "job:start")],
            [("🔄 Настроить заново", "menu:create"), ("❌ Отмена", "flow:cancel")],
        ]
    )


def cancel_job_keyboard(job_id: str) -> InlineKeyboardMarkup:
    return _markup([[("❌ Отменить монтаж", f"job:cancel:{job_id}")]])


def after_result_keyboard() -> InlineKeyboardMarkup:
    return _markup(
        [
            [("🔁 Создать ещё", "menu:create")],
            [("🏠 В меню", "menu:home")],
        ]
    )


def back_to_menu_keyboard(webapp_url: str | None = None) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton | tuple[str, str]]] = []
    if webapp_url:
        rows.append([miniapp_button(webapp_url)])
    rows.append([("🏠 В меню", "menu:home")])
    return _markup(rows)

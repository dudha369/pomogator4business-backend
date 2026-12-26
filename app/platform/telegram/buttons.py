"""Кнопки с иконкой из реестра эмодзи: id в коде не пишутся, только смысловые имена."""

from aiogram.types import InlineKeyboardButton, KeyboardButton

from app.platform.emoji import REGISTRY

BOTFATHER_URL = "https://t.me/BotFather"


def button(
    text: str, icon: str | None, style: str | None = None, **action
) -> InlineKeyboardButton:
    """`action` — ровно одно действие: callback_data, url, web_app, copy_text…"""
    if style:
        action["style"] = style
    if icon:
        action["icon_custom_emoji_id"] = REGISTRY[icon].id
    return InlineKeyboardButton(text=text, **action)


def reply_button(text: str, icon: str, **action) -> KeyboardButton:
    return KeyboardButton(text=text, icon_custom_emoji_id=REGISTRY[icon].id, **action)


def pager(page: int, pages: int, data: str) -> list[InlineKeyboardButton]:
    """Ряд `‹ 2/5 ›` под списком кнопок; `data` — префикс, к нему добавится номер
    страницы (с нуля). Одна страница — пустой ряд."""
    if pages <= 1:
        return []
    prev, nxt = (page - 1) % pages, (page + 1) % pages
    return [
        button("‹", "back", callback_data=f"{data}:{prev}"),
        button(f"{page + 1}/{pages}", "journal", callback_data=f"{data}:{page}"),
        button("›", "resume", callback_data=f"{data}:{nxt}"),
    ]


def page_of(items: list, page: int, size: int) -> tuple[list, int, int]:
    """(элементы страницы, номер в допустимых пределах, всего страниц)."""
    pages = max((len(items) + size - 1) // size, 1)
    page = min(max(page, 0), pages - 1)
    return items[page * size : (page + 1) * size], page, pages

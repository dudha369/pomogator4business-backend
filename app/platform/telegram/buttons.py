"""Кнопки с иконкой из реестра эмодзи: id в коде не пишутся, только смысловые имена."""

from aiogram.types import InlineKeyboardButton, KeyboardButton

from app.platform.emoji import icon as emoji_id


def button(
    text: str, icon: str, style: str | None = None, **action
) -> InlineKeyboardButton:
    """`action` — ровно одно действие: callback_data, url, web_app, copy_text…"""
    if style:
        action["style"] = style
    return InlineKeyboardButton(
        text=text, icon_custom_emoji_id=emoji_id(icon), **action
    )


def reply_button(text: str, icon: str) -> KeyboardButton:
    return KeyboardButton(text=text, icon_custom_emoji_id=emoji_id(icon))

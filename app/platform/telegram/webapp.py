"""Общая кнопка на мини-приложение — используется и в уведомлении о
подключении (app/features/connection/bot.py), и в /start (app/features/settings/bot.py).
"""

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo

from app.platform.emoji import icon
from config import settings


def webapp_keyboard(button_text: str) -> InlineKeyboardMarkup | None:
    if not settings.WEBAPP_URL:
        return None
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=button_text,
                    icon_custom_emoji_id=icon("app"),
                    web_app=WebAppInfo(url=settings.WEBAPP_URL),
                )
            ]
        ]
    )

"""Кнопки, открывающие разделы настроек Telegram (`tg://settings/…`).

Если Bot API не примет такую ссылку, сообщение уходит без этих кнопок: путь в настройки
всегда есть и в тексте."""

import logging

from aiogram.client.session.middlewares.base import BaseRequestMiddleware
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from app.platform.i18n import t
from app.platform.telegram.buttons import button

logger = logging.getLogger("bot.settings_links")

PREFIX = "tg://settings"
EDIT_PROFILE = f"{PREFIX}/edit"  # там пункт «Автоматизация чатов»
DEVICES = f"{PREFIX}/devices"
TWO_STEP = f"{PREFIX}/privacy/2sv"


def settings_button(
    locale: str, key: str, url: str, icon: str, style: str | None = None
) -> InlineKeyboardButton:
    return button(t(key, locale), icon, style, url=url)


def without_settings_links(method):
    """Копия запроса без кнопок настроек или None, если их нет."""
    markup = getattr(method, "reply_markup", None)
    if not isinstance(markup, InlineKeyboardMarkup):
        return None
    rows = [
        [b for b in row if not (b.url or "").startswith(PREFIX)]
        for row in markup.inline_keyboard
    ]
    rows = [row for row in rows if row]
    if rows == markup.inline_keyboard:
        return None
    cleaned = InlineKeyboardMarkup(inline_keyboard=rows)
    return method.model_copy(update={"reply_markup": cleaned})


class SettingsLinkMiddleware(BaseRequestMiddleware):
    async def __call__(self, make_request, bot, method):
        try:
            return await make_request(bot, method)
        except TelegramBadRequest as error:
            plain = without_settings_links(method)
            if plain is None or "url" not in error.message.lower():
                raise
            logger.warning("Ссылка в настройки не принята: %s", error.message)
            return await make_request(bot, plain)


def install_settings_link_middleware(bot) -> None:
    bot.session.middleware(SettingsLinkMiddleware())

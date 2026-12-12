"""Запасной вариант, если Telegram не принял премиум-эмодзи (например, зеркальный бот
владельца без Premium): повторить тот же запрос с обычными символами и без иконок."""

import logging
import re

from aiogram.client.session.middlewares.base import BaseRequestMiddleware
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import InlineKeyboardMarkup, ReplyKeyboardMarkup

from app.platform.emoji import strip_tags

logger = logging.getLogger("bot.emoji")

# Только ошибки про эмодзи: повтор на «message is not modified» испортил бы сообщение
_EMOJI_ERROR = re.compile(r"emoji|icon|DOCUMENT_INVALID", re.IGNORECASE)


def _plain_markup(markup):
    """Клавиатура без иконок или None, если иконок не было."""
    for kind, field in (
        (InlineKeyboardMarkup, "inline_keyboard"),
        (ReplyKeyboardMarkup, "keyboard"),
    ):
        if not isinstance(markup, kind):
            continue
        rows = getattr(markup, field)
        if not any(b.icon_custom_emoji_id for row in rows for b in row):
            return None
        plain = [
            [b.model_copy(update={"icon_custom_emoji_id": None}) for b in row]
            for row in rows
        ]
        return markup.model_copy(update={field: plain})
    return None


def plain_method(method):
    """Копия запроса без премиум-эмодзи или None, если убирать нечего."""
    changes = {}
    for field in ("text", "caption"):
        value = getattr(method, field, None)
        if isinstance(value, str) and strip_tags(value) != value:
            changes[field] = strip_tags(value)
    if markup := _plain_markup(getattr(method, "reply_markup", None)):
        changes["reply_markup"] = markup
    return method.model_copy(update=changes) if changes else None


class EmojiFallback(BaseRequestMiddleware):
    async def __call__(self, make_request, bot, method):
        try:
            return await make_request(bot, method)
        except TelegramBadRequest as error:
            plain = plain_method(method) if _EMOJI_ERROR.search(error.message) else None
            if plain is None:
                raise
            logger.warning(
                "Премиум-эмодзи не принят (%s): %s",
                type(method).__name__,
                error.message,
            )
            return await make_request(bot, plain)


def install_emoji_fallback(bot) -> None:
    bot.session.middleware(EmojiFallback())

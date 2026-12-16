"""Эмодзи исходящих запросов в одной точке.

1. Обычный эмодзи в начале подписи любой кнопки уходит из текста и становится иконкой.
2. Ряды кнопок с длинными подписями разбиваются по одной (`fit_rows`).
3. Если Telegram не принял премиум-эмодзи (например, зеркальный бот владельца без
   Premium), повторяется исходный запрос: символы в подписях, без иконок и тегов."""

import logging
import re

from aiogram.client.session.middlewares.base import BaseRequestMiddleware
from aiogram.exceptions import TelegramBadRequest
from aiogram.methods import AnswerCallbackQuery
from aiogram.types import InlineKeyboardMarkup, ReplyKeyboardMarkup

from app.platform.emoji import REGISTRY, split_label, strip_tags

logger = logging.getLogger("bot.emoji")

# Только ошибки про эмодзи: повтор на «message is not modified» испортил бы сообщение
_TAGS = re.compile(r"<tg-emoji[^>]*>.*?</tg-emoji>", re.S)
# «emoji stickers» — отказ в самом стикере (подарки), повтор без премиума не поможет
_EMOJI_ERROR = re.compile(r"emoji(?! stickers)|icon|DOCUMENT_INVALID", re.IGNORECASE)


def _map_buttons(markup, change):
    """Клавиатура с `change(кнопка)` или None, если ни одна кнопка не изменилась."""
    for kind, field in (
        (InlineKeyboardMarkup, "inline_keyboard"),
        (ReplyKeyboardMarkup, "keyboard"),
    ):
        if not isinstance(markup, kind):
            continue
        rows = getattr(markup, field)
        updated = [[change(b) for b in row] for row in rows]
        if updated == rows:
            return None
        return markup.model_copy(update={field: updated})
    return None


def _with_icon(button):
    label = strip_tags(button.text)  # в подписи кнопки тег показался бы как есть
    text, name = split_label(label)
    if name is None:
        return (
            button.model_copy(update={"text": label})
            if label != button.text
            else button
        )
    return button.model_copy(
        update={
            # пустую подпись Telegram не примет: кнопка из одной иконки
            "text": text or "\u200b",
            "icon_custom_emoji_id": button.icon_custom_emoji_id or REGISTRY[name].id,
        }
    )


def _without_icon(button):
    if not (icon := button.icon_custom_emoji_id):
        return button
    update = {"icon_custom_emoji_id": None}
    if not button.text.strip("\u200b"):  # без символа кнопка стала бы пустой
        char = next((e.char for e in REGISTRY.values() if e.id == icon), None)
        if char is None:
            return button
        update["text"] = char
    return button.model_copy(update=update)


# Сколько символов подписи помещается на телефоне в ряду из двух и из трёх+ кнопок
_PAIR_LIMIT, _ROW_LIMIT = 15, 10


def _split(row: list) -> list[list]:
    """Длинный ряд из трёх+ кнопок делится на пары, что не помещается — по одной."""
    limit = _PAIR_LIMIT if len(row) == 2 else _ROW_LIMIT
    if len(row) == 1 or all(len(b.text) <= limit for b in row):
        return [row]
    if len(row) == 2:
        return [[b] for b in row]
    return [part for i in range(0, len(row), 2) for part in _split(row[i : i + 2])]


def fit_rows(markup):
    """Ряд с длинной подписью перестраивается, чтобы текст не обрезался."""
    if not isinstance(markup, InlineKeyboardMarkup):
        return markup
    rows = [part for row in markup.inline_keyboard for part in _split(row)]
    if rows == markup.inline_keyboard:
        return markup
    return markup.model_copy(update={"inline_keyboard": rows})


def _is_html(target) -> bool:
    return str(getattr(target, "parse_mode", None)).lower() == "html"


def _markup_fields(method) -> dict:
    """Теги реестра только там, где они отрисуются: в остальных местах — символ.

    Если разметка не задана, а кроме наших тегов в тексте нет ничего, что можно
    принять за HTML, сообщение отправляется как HTML."""
    changes = {}
    is_toast = isinstance(method, AnswerCallbackQuery)
    for field in ("text", "caption", "title", "description"):
        value = getattr(method, field, None)
        if not isinstance(value, str) or (plain := strip_tags(value)) == value:
            continue
        rich_capable = field in ("text", "caption") and not is_toast
        if rich_capable and _is_html(method):
            continue
        entities = getattr(method, "entities", None) or getattr(
            method, "caption_entities", None
        )
        if rich_capable and not entities and not set("<&") & set(_TAGS.sub("", value)):
            changes["parse_mode"] = "html"
        else:
            changes[field] = plain
    media = getattr(method, "media", None)
    caption = getattr(media, "caption", None)
    plain = strip_tags(caption) if isinstance(caption, str) else caption
    if plain != caption and not _is_html(media):
        changes["media"] = media.model_copy(update={"caption": plain})
    return changes


def icon_method(method):
    """Копия запроса с эмодзи подписей в виде иконок и рядами по ширине подписей."""
    original = getattr(method, "reply_markup", None)
    markup = fit_rows(_map_buttons(original, _with_icon) or original)
    changes = _markup_fields(method)
    if markup is not original:
        changes["reply_markup"] = markup
    return method.model_copy(update=changes) if changes else method


def plain_method(method):
    """Копия запроса без премиум-эмодзи или None, если убирать нечего."""
    changes = {}
    for field in ("text", "caption"):
        value = getattr(method, field, None)
        if isinstance(value, str) and strip_tags(value) != value:
            changes[field] = strip_tags(value)
    if markup := _map_buttons(getattr(method, "reply_markup", None), _without_icon):
        changes["reply_markup"] = markup
    return method.model_copy(update=changes) if changes else None


class EmojiMiddleware(BaseRequestMiddleware):
    async def __call__(self, make_request, bot, method):
        prepared = icon_method(method)
        try:
            return await make_request(bot, prepared)
        except TelegramBadRequest as error:
            if not _EMOJI_ERROR.search(error.message):
                raise
            # у исходного запроса символы ещё в подписях: при отказе смысл не теряется
            plain = plain_method(method) or (method if prepared is not method else None)
            if plain is None:
                raise
            logger.warning(
                "Премиум-эмодзи не принят (%s): %s",
                type(method).__name__,
                error.message,
            )
            return await make_request(bot, plain)


def install_emoji_middleware(bot) -> None:
    bot.session.middleware(EmojiMiddleware())

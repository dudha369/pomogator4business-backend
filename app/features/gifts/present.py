"""Как выглядит подарок в сообщении бота: карточка (MP4), иначе стикер, иначе текст.

Общее для уведомлений архива и наблюдения; переделывать вид подарка — здесь и в `card`."""

import logging

from aiogram.types import (
    BufferedInputFile,
    InputMediaAnimation,
    InputRichBlockAnimation,
    InputRichBlockBlockQuotation,
    InputRichMessage,
)

from app.features.archive.render.rich import paragraphs, spacer_block
from app.features.gifts import card, service
from config import settings

logger = logging.getLogger("bot.gifts")


async def send_ready(bot, chat_id, spec, ready, caption, markup) -> None:
    """Готовая карточка; новый `file_id` запоминается для повторной отправки."""
    media = ready.file_id or BufferedInputFile(ready.data, filename="gift.mp4")
    sent = await bot.send_animation(
        chat_id=chat_id,
        animation=media,
        caption=caption,
        parse_mode="html",
        width=card.size(spec)[0],
        height=card.size(spec)[1],
        duration=max(round(ready.duration), 1) if ready.duration else None,
        reply_markup=markup,
    )
    if ready.data is not None and getattr(sent, "animation", None):
        try:
            await service.remember(bot, spec, sent.animation.file_id)
        except Exception:
            logger.exception("Не удалось запомнить file_id карточки подарка")


async def send(bot, chat_id, payload: dict | None, caption: str, markup) -> None:
    """Подарок с подписью одним сообщением. Без карточки — текст и следом стикер."""
    spec = card.spec_from_payload(payload)
    if spec:
        try:
            ready = await service.ready(bot, spec)
            if ready is not None:
                await send_ready(bot, chat_id, spec, ready, caption, markup)
                return
        except Exception:  # уведомление важнее красивой карточки
            logger.exception("Не удалось отправить карточку подарка")
    await bot.send_message(
        chat_id=chat_id, text=caption, parse_mode="html", reply_markup=markup
    )
    gift = (payload or {}).get("gift") or {}
    sticker = gift.get("sticker") or (gift.get("model") or {}).get("sticker") or {}
    if file_id := sticker.get("file_id"):
        try:
            await bot.send_sticker(chat_id=chat_id, sticker=file_id)
        except Exception as exc:  # стикеры типа custom_emoji отправить нельзя
            logger.warning("Стикер подарка не отправлен (%s)", type(exc).__name__)


def _animation_file_id(sent) -> str | None:
    """`file_id` карточки из отправленного Rich-сообщения (чтобы не грузить повторно)."""
    for block in getattr(getattr(sent, "rich_message", None), "blocks", None) or []:
        if animation := getattr(block, "animation", None):
            return getattr(animation, "file_id", None)
    return None


def _blocks(head, above, middle, quote, below) -> list:
    blocks = [*paragraphs(head), spacer_block()]
    if above:
        blocks += paragraphs(above)
    blocks.append(middle)
    if quote:
        blocks.append(InputRichBlockBlockQuotation(blocks=paragraphs(quote)))
    if below:
        blocks += paragraphs(below)
    return blocks


async def _send_blocks(bot, chat_id, blocks: list, markup):
    return await bot.send_rich_message(
        chat_id=chat_id,
        rich_message=InputRichMessage(blocks=blocks, skip_entity_detection=True),
        reply_markup=markup,
    )


async def _drop(bot, chat_id, message) -> None:
    if message is None:
        return
    try:
        await bot.delete_message(chat_id=chat_id, message_id=message.message_id)
    except Exception:
        logger.warning("Заглушка подарка не удалена", exc_info=True)


async def send_rich(
    bot,
    chat_id,
    payload: dict | None,
    head: str,
    quote: str | None,
    markup,
    placeholder: str | None = None,
    above: str | None = None,
    below: str | None = None,
) -> None:
    """Одним Rich-сообщением: строки заголовка, отступ, карточка, цитата, кнопки.

    Пока карточка рисуется, на её месте `placeholder`; готовое уходит новым
    сообщением, заглушка удаляется (правка Rich теряет премиум-эмодзи).
    Не вышло (нет карточки, отказ Telegram) — обычный вид из `send`."""
    spec = card.spec_from_payload(payload)
    if spec:
        waiting = None
        try:
            ready = await service.cached(bot, spec)
            if ready is None and placeholder and settings.GIFT_VIDEO:
                middle = paragraphs(placeholder)[0]
                waiting = await _send_blocks(
                    bot, chat_id, _blocks(head, above, middle, quote, below), markup
                )
            ready = ready or await service.ready(bot, spec)
            if ready is not None:
                media = ready.file_id or BufferedInputFile(ready.data, "gift.mp4")
                animation = InputRichBlockAnimation(
                    animation=InputMediaAnimation(
                        media=media,
                        width=card.size(spec)[0],
                        height=card.size(spec)[1],
                    )
                )
                sent = await _send_blocks(
                    bot, chat_id, _blocks(head, above, animation, quote, below), markup
                )
                await _drop(bot, chat_id, waiting)
                file_id = ready.data is not None and _animation_file_id(sent)
                if file_id:
                    await service.remember(bot, spec, file_id)
                return
        except Exception:
            logger.warning("Rich с подарком не отправлен", exc_info=True)
        await _drop(bot, chat_id, waiting)
    quoted = f"<blockquote>{quote}</blockquote>" if quote else None
    caption = "\n".join(filter(None, (head, above, quoted, below)))
    await send(bot, chat_id, payload, caption, markup)

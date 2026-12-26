"""Как выглядит подарок в сообщении бота: карточка (MP4), иначе стикер, иначе текст.

Общее для уведомлений архива и наблюдения; переделывать вид подарка — здесь и в `card`."""

import logging

from aiogram.types import BufferedInputFile

from app.features.gifts import card, service

logger = logging.getLogger("bot.gifts")


async def send_ready(bot, chat_id, spec, ready, caption, markup) -> None:
    """Готовая карточка; новый `file_id` запоминается для повторной отправки."""
    media = ready.file_id or BufferedInputFile(ready.data, filename="gift.mp4")
    sent = await bot.send_animation(
        chat_id=chat_id,
        animation=media,
        caption=caption,
        parse_mode="html",
        width=card.WIDTH,
        height=card.HEIGHT,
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

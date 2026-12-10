"""Разведка: пишет форму апдейтов про подарки (задача 27, этап A).

Фиксируем, какие апдейты на самом деле приходят при подарках, улучшении, обмене на
звёзды и правке. Сбой записи на обработку апдейта не влияет."""

import logging

from aiogram import BaseMiddleware

from app.features.gifts import queries
from app.features.gifts.shapes import GIFT_FIELDS, message_shape, shape_hash
from app.platform.tasks import spawn

logger = logging.getLogger("bot.gifts")
_UPDATE_FIELDS = ("message", "business_message", "edited_business_message")


async def observe(update_type: str, message, *, old_kind: str | None = None) -> None:
    """Записать форму сообщения (если в нём подарок или это правка известного подарка)."""
    try:
        shape = message_shape(
            update_type, message.model_dump(exclude_none=True), old_kind=old_kind
        )
        if shape is None:
            return
        digest = shape_hash(shape)
        if await queries.record_shape(update_type, digest, shape):
            logger.info("Новая форма апдейта про подарок: %s", shape)
    except Exception:
        logger.exception("Не удалось записать форму апдейта про подарок")


class GiftProbeMiddleware(BaseMiddleware):
    """Внешний middleware диспетчера: апдейты с подарком уходят в фон, обработку не задерживают."""

    async def __call__(self, handler, event, data):
        for name in _UPDATE_FIELDS:
            message = getattr(event, name, None)
            if message is not None and any(
                getattr(message, f, None) for f in GIFT_FIELDS
            ):
                spawn(observe(name, message))
                break
        return await handler(event, data)

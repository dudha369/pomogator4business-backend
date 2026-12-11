"""Запись истории и спасение исчезающего медиа: middleware бизнес-сообщений.

Порядок важен: `rescue_replied_media` идёт ДО `save_history` (как в прежнем конвейере).
"""

import logging
import time

from app.features.history import rescue
from app.features.history.adapter import build_snapshot
from app.features.history.ingest import ingest
from app.features.history.service import get_history_entry, save_history
from app.platform.media import (
    describe_media,
    extract_history_media,
    extract_media_from_reply,
)
from app.platform.telegram.incoming import Incoming
from config import settings

logger = logging.getLogger("bot.history")

# выключатель в настройках пользователя называется по-старому: «archive»
MEDIA_MODULE = "archive"


def media_fields(media):
    if media is None:
        return {}
    return {
        "media_type": media.kind,
        "media_data": media.data,
        "media_mime": media.mime,
        "media_name": media.name,
        "media_status": media.status,
    }


async def rescue_replied_media(handler, message, data):
    """Владелец ответил на сообщение собеседника, в истории которого нет медиа (так
    выглядит исчезающее медиа: отдельным апдейтом оно не приходит). Достаём файл из
    reply_to_message сейчас, пока Telegram его туда вкладывает, и сохраняем БАЙТАМИ:
    file_id такого медиа может перестать работать. Сбой спасения цепочку не рвёт."""
    inc: Incoming = data["inc"]
    replied = message.reply_to_message
    if inc.is_owner and replied is not None:
        try:
            await _rescue(inc, replied)
        except Exception:
            logger.exception("Спасение исчезающего медиа не удалось")
    return await handler(message, data)


def _unique_id(replied) -> str | None:
    described = describe_media(replied)
    return getattr(described[1], "file_unique_id", None) if described else None


async def _rescue(inc: Incoming, replied) -> None:
    owner_id = inc.connection["owner_id"]
    author = getattr(replied, "from_user", None)
    entry = await get_history_entry(inc.connection_id, inc.chat_id, replied.message_id)
    unique_id = _unique_id(replied)
    shape = rescue.reply_shape(replied)
    decision = rescue.decide(
        enabled=inc.enabled(MEDIA_MODULE),
        author_is_owner=author is not None and author.id == owner_id,
        has_media=bool(shape["media"]),
        entry=entry,
        unique_id=unique_id,
    )
    # диагностика без содержимого: какие поля пришли, что нашлось в истории, что решили
    logger.info(
        "rescue: decision=%s reply_fields=%s media=%s protected=%s history=%s history_kind=%s",
        decision,
        shape["fields"],
        shape["media"],
        shape["protected"],
        entry is not None,
        entry.get("kind") if entry else None,
    )
    if not rescue.should_save(decision):
        return

    rescued = await extract_media_from_reply(inc.bot, inc.message)
    if rescued is None:
        return
    await save_history(
        inc.connection_id,
        inc.chat_id,
        replied.message_id,
        False,
        getattr(replied, "text", None) or getattr(replied, "caption", None),
        int(replied.date.timestamp()),
        snapshot=build_snapshot(replied, bot_id=getattr(inc.bot, "id", None)),
        **media_fields(rescued),
    )
    if rescued.data is None:  # файл не скачался или слишком большой: присылать нечего
        logger.warning("rescue: файл не сохранён, статус=%s", rescued.status)
        return
    entry = await get_history_entry(inc.connection_id, inc.chat_id, replied.message_id)
    if entry is not None:
        person = replied.from_user or replied.chat
        sender = {
            "id": person.id,
            "username": getattr(person, "username", None),
            "name": getattr(person, "full_name", None),
        }
        await rescue.notify(inc.bot, inc.connection, entry, sender)


async def record_history(handler, message, data):
    inc: Incoming = data["inc"]
    snapshot = build_snapshot(message, bot_id=getattr(inc.bot, "id", None))
    media = None

    if inc.enabled(MEDIA_MODULE) and settings.KEEP_MEDIA_BYTES:
        try:
            media = await extract_history_media(inc.bot, message)
        except Exception:
            logger.warning(
                "Ошибка извлечения медиа сообщения %s",
                message.message_id,
                exc_info=True,
            )

    if inc.text is not None or snapshot is not None:
        await ingest(
            source="bot",
            connection_id=inc.connection_id,
            chat_id=inc.chat_id,
            message_id=message.message_id,
            is_owner=inc.is_owner,
            text=inc.text,
            ts=int(message.date.timestamp()) if message.date else int(time.time()),
            snapshot=snapshot,
            media=media_fields(media),
        )
    return await handler(message, data)

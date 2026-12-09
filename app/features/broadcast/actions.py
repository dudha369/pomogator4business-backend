"""Действия рассылок с обращением к Telegram (aiogram): тест себе и загрузка медиа.

Общие для бота и REST. Права и журнал — как у остальных действий (`admin.service`)."""

import contextlib
import logging

from aiogram.exceptions import TelegramAPIError
from aiogram.types import BufferedInputFile
from tortoise.transactions import in_transaction

from app.features.admin import service as admin
from app.features.broadcast import sender, service
from app.features.broadcast.models import Broadcast

logger = logging.getLogger("bot.broadcast")

MAX_UPLOAD = 20 * 1024 * 1024  # байты тела; на бесплатном Render память ограничена


def _bot():
    from bot_instance import bot  # лениво: bot_instance импортирует роутеры фич

    return bot


async def send_test(actor: int, broadcast_id: int, bot=None) -> str:
    """То же сообщение, что получат остальные, — одному администратору. Получателей не
    создаёт. Возвращает исход (`sent` | `rich_fallback`); отказ Telegram — BroadcastError.
    """
    await admin.authorize(actor, "broadcast")
    row = await Broadcast.get_or_none(id=broadcast_id)
    if row is None:
        raise service.BroadcastError("not_found")
    try:
        outcome = await sender.deliver(bot or _bot(), actor, row)
    except (sender.SetupError, TelegramAPIError) as exc:
        raise service.BroadcastError(
            "bad_request", f"telegram: {str(exc)[:80]}"
        ) from exc
    async with in_transaction():
        await admin.audit(actor, "broadcast_test", id=broadcast_id, outcome=outcome)
    return outcome


def _kind(content_type: str) -> tuple[str, str]:
    """Тип файла по Content-Type -> (тип медиа рассылки, метод Bot API)."""
    if content_type == "image/gif":
        return "animation", "send_animation"
    if content_type.startswith("image/"):
        return "photo", "send_photo"
    if content_type.startswith("video/"):
        return "video", "send_video"
    if content_type.startswith("audio/"):
        return "audio", "send_audio"
    return "document", "send_document"


async def upload_media(
    actor: int, data: bytes, content_type: str, name: str, bot=None
) -> dict:
    """Файл из мини-приложения -> `file_id` основного бота. Файл отправляется самому админу
    и тут же удаляется; сообщение рассылки потом ссылается на `file_id`."""
    await admin.authorize(actor, "broadcast")
    if not data or len(data) > MAX_UPLOAD:
        raise service.BroadcastError("bad_request", "bad_size")
    kind, method = _kind(content_type.split(";")[0].strip().lower())
    bot = bot or _bot()
    param = {
        "photo": "photo",
        "video": "video",
        "animation": "animation",
        "audio": "audio",
    }.get(kind, "document")
    try:
        sent = await getattr(bot, method)(
            chat_id=actor, **{param: BufferedInputFile(data, filename=name or "file")}
        )
    except TelegramAPIError as exc:
        raise service.BroadcastError(
            "bad_request", f"telegram: {str(exc)[:80]}"
        ) from exc
    media = getattr(sent, param)
    file_id = media[-1].file_id if kind == "photo" else media.file_id
    with contextlib.suppress(TelegramAPIError):
        await bot.delete_message(chat_id=actor, message_id=sent.message_id)
    async with in_transaction():
        await admin.audit(actor, "broadcast_media", kind=kind, size=len(data))
    return {
        "type": kind,
        "file_id": file_id,
        "name": (name or "")[:120],
        "size": len(data),
    }

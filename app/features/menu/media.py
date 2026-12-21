"""Показ экрана меню: текст или медиа с подписью, правкой одного сообщения.

Переходы между экранами с медиа и без него: `editMessageMedia` заменяет медиа на месте,
а превратить медиа-сообщение в текстовое (и наоборот) нельзя — тогда новое сообщение
отправляется ДО удаления старого, чтобы сбой не оставил чат пустым. Любой сбой медиа
(нет сети, отказ Telegram, битый файл) показывает экран без медиа и пишется в журнал
ошибок не чаще раза в сутки на экран."""

import logging
import time

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.types import FSInputFile, InputMediaAnimation, InputMediaPhoto

from app.features.menu import assets
from app.platform.emoji import strip_tags
from app.platform.utils import log_suppressed

logger = logging.getLogger("bot.menu")

_REPORT_SECONDS = 24 * 3600
_reported: dict[str, float] = {}


def has_media(message) -> bool:
    return any(
        getattr(message, name, None)
        for name in ("photo", "animation", "video", "document")
    )


def _not_modified(exc: Exception) -> bool:
    return "not modified" in str(exc)


def _report(key: str, exc: Exception) -> None:
    now = time.monotonic()
    if now - _reported.get(key, -_REPORT_SECONDS) < _REPORT_SECONDS:
        return
    _reported[key] = now
    logger.error("Медиа экрана «%s» не показалось", key, exc_info=exc)


async def _delete(message) -> None:
    try:
        await message.delete()
    except Exception:
        log_suppressed("app/features/menu/media.py:delete_old", benign=True)


async def _text(message, text: str, markup, *, edit: bool):
    """Возвращает сообщение, в котором показан экран."""
    if edit and not has_media(message):
        try:
            await message.edit_text(text, reply_markup=markup, parse_mode="html")
        except TelegramBadRequest as exc:
            if not _not_modified(exc):
                raise
        return message
    sent = await message.answer(text, reply_markup=markup, parse_mode="html")
    if edit:  # заменяем медиа-сообщение текстовым
        await _delete(message)
    return sent


def _file_id(result) -> str | None:
    """file_id загруженного файла из ответа Telegram."""
    animation = getattr(result, "animation", None)
    if animation:
        return animation.file_id
    photo = getattr(result, "photo", None)
    return photo[-1].file_id if photo else None


async def _send_media(
    bot: Bot, message, asset: assets.Asset, text: str, markup, *, edit: bool
):
    cached = await assets.cached_file_id(bot.id, asset)
    for ref in ([cached] if cached else []) + [None]:
        source = ref or FSInputFile(asset.path)
        try:
            result = await _deliver(message, asset, source, text, markup, edit=edit)
        except TelegramBadRequest as exc:
            if _not_modified(exc):
                return message
            if ref:  # file_id устарел: забываем и грузим файл заново
                await assets.forget(bot.id, asset)
                continue
            raise
        if ref is None and (file_id := _file_id(result)):
            await assets.remember(bot.id, asset, file_id)
        # правка медиа остаётся в том же сообщении
        return message if edit and has_media(message) else result


async def _deliver(message, asset, source, text: str, markup, *, edit: bool):
    animation = asset.kind == "animation"
    if edit and has_media(message):
        cls = InputMediaAnimation if animation else InputMediaPhoto
        media = cls(media=source, caption=text, parse_mode="html")
        return await message.edit_media(media, reply_markup=markup)
    send = message.answer_animation if animation else message.answer_photo
    result = await send(source, caption=text, parse_mode="html", reply_markup=markup)
    if edit:  # текстовое сообщение → медиа: старое убираем после отправки нового
        await _delete(message)
    return result


async def present(bot: Bot, message, screen: str, text: str, markup, *, edit: bool):
    """Показывает экран `screen`: с медиа, если файл есть и подпись влезает."""
    asset = None
    if len(strip_tags(text)) <= assets.CAPTION_LIMIT:
        asset = assets.find(assets.asset_key(screen))
    if asset is not None:
        try:
            return await _send_media(bot, message, asset, text, markup, edit=edit)
        except (TelegramAPIError, OSError) as exc:
            _report(asset.key, exc)
    return await _text(message, text, markup, edit=edit)

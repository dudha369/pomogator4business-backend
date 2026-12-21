"""Уведомления о подарках: удалённый подарок карточкой, изменённый — текстом."""

import logging

from aiogram.types import BufferedInputFile, InlineKeyboardMarkup

from app.features.admin import flags
from app.features.archive.bot.keyboards import (
    delete_keyboard,
    link_keyboard,
    send_with_sender_keyboard,
    sender_keyboard,
)
from app.features.archive.bot.media_io import send_media
from app.features.archive.render.classic import build_notice, kind_detail
from app.features.archive.service import gift_sticker_id
from app.features.gifts import card, changes, service
from app.platform.emoji import E
from app.platform.i18n import t

logger = logging.getLogger("bot.gifts")
CAPTION_LIMIT = 1024
MESSAGE_LIMIT = 4096
_EMOJI_STICKER = "can't send emoji stickers"


def _caption_snap(snap) -> dict:
    """Подпись подарка (payload.text) как текст снимка: дальше её рисует build_notice."""
    payload = snap.get("payload") or {}
    return {
        "text": payload.get("text"),
        "entities": payload.get("entities"),
        "forward": snap.get("forward"),
    }


async def _send_card(bot, chat_id, spec, ready, caption, markup) -> None:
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


async def _try_card(bot, chat_id, locale, mention, sender, snap, spec, header, own):
    caption = build_notice(
        locale, mention, _caption_snap(snap), limit=CAPTION_LIMIT, header_key=header
    )
    try:
        ready = await service.ready(bot, spec)
        if ready is None:
            return False
        await send_with_sender_keyboard(
            lambda markup: _send_card(bot, chat_id, spec, ready, caption, markup),
            locale,
            sender,
            snap,
            own=own,
            banner=False,
        )
    except Exception:  # уведомление об удалении важнее красивой карточки
        logger.exception("Не удалось отправить карточку подарка")
        return False
    return True


async def _try_sticker(bot, chat_id, locale, sender, snap, own) -> bool:
    if not gift_sticker_id(snap):
        return False
    try:
        await send_with_sender_keyboard(
            lambda markup: send_media(bot, chat_id, snap, None, markup=markup),
            locale,
            sender,
            snap,
            own=own,
        )
    except Exception as exc:
        if _EMOJI_STICKER in str(exc):  # известный отказ: есть запасной вид
            logger.warning("Стикер подарка типа custom_emoji отправить нельзя")
        else:
            logger.exception("Не удалось отправить стикер подарка")
        return False
    return True


async def _send_text(bot, chat_id, locale, mention, snap, header, markup) -> None:
    text = build_notice(
        locale,
        mention,
        snap,
        limit=MESSAGE_LIMIT - 100,
        header_key=header,
        detail=True,
    )
    try:
        await bot.send_message(
            chat_id=chat_id, text=text, parse_mode="html", reply_markup=markup
        )
    except Exception:
        logger.exception("Не удалось отправить текст о подарке")


async def deleted(bot, chat_id, locale, mention, sender, snap, header_key, own) -> None:
    """Удалённый подарок. Уникальный и обычный с подписью идут карточкой; обычный без
    подписи — стикером, а если Telegram его не принял, той же карточкой. Не вышло
    ничего — текст с кнопками."""
    payload = snap.get("payload") or {}
    if not await flags.globally_on("gift_notices"):
        # выключатель: ни карточки, ни стикера — только текст, чтобы удаление не пропало
        await _send_text(
            bot,
            chat_id,
            locale,
            mention,
            snap,
            header_key,
            sender_keyboard(locale, sender, snap, own=own, banner=False),
        )
        return
    spec = card.spec_from_payload(payload)
    card_args = (bot, chat_id, locale, mention, sender, snap, spec, header_key, own)
    text_args = (bot, chat_id, locale, mention, snap, header_key)
    if spec and (spec.kind == "unique" or payload.get("text")):
        if await _try_card(*card_args):
            return
        await _send_text(*text_args, delete_keyboard(locale))
        await _try_sticker(bot, chat_id, locale, sender, snap, own)
        return
    if await _try_sticker(bot, chat_id, locale, sender, snap, own):
        return
    if spec and await _try_card(*card_args):
        return
    await _send_text(
        *text_args, sender_keyboard(locale, sender, snap, own=own, banner=False)
    )


def edit_text(locale, mention, change, old) -> str:
    """Текст уведомления об изменении подарка (HTML)."""
    key = (
        "gifts.converted_header"
        if change == changes.CONVERTED
        else "gifts.changed_header"
    )
    text = t(key, locale, mention=mention)
    payload = old.get("payload") or {}
    if change == changes.CONVERTED and payload.get("convert_star_count"):
        text += f"\n\n<blockquote>{E.star.html} {payload['convert_star_count']}</blockquote>"
    else:
        text += f"\n\n<blockquote>{kind_detail(locale, old)}</blockquote>"
    return text


async def edited(bot, connection, message, locale, mention, change, old):
    """Уведомление об изменении подарка. Возвращает id сообщения-уведомления."""
    markup: InlineKeyboardMarkup = link_keyboard(
        locale, getattr(message.chat, "username", None), message.message_id
    )
    sent = await bot.send_message(
        chat_id=connection["owner_chat_id"],
        text=edit_text(locale, mention, change, old),
        parse_mode="html",
        reply_markup=markup,
    )
    return getattr(sent, "message_id", None)

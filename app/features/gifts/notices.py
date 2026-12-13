"""Уведомления о подарках: удалённый подарок карточкой, изменённый — текстом."""

import logging

from aiogram.types import BufferedInputFile, InlineKeyboardMarkup

from app.features.archive.bot.keyboards import link_keyboard, sender_keyboard
from app.features.archive.render.classic import build_notice, kind_detail
from app.features.gifts import card, changes, service
from app.platform.emoji import E
from app.platform.i18n import t

logger = logging.getLogger("bot.gifts")
CAPTION_LIMIT = 1024
MESSAGE_LIMIT = 4096


def _caption_snap(snap) -> dict:
    """Подпись подарка (payload.text) как текст снимка: дальше её рисует build_notice."""
    payload = snap.get("payload") or {}
    return {
        "text": payload.get("text"),
        "entities": payload.get("entities"),
        "forward": snap.get("forward"),
    }


async def _send_card(bot, chat_id, spec, ready, caption, markup) -> bool:
    media = ready.file_id or BufferedInputFile(ready.data, filename="gift.mp4")
    try:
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
    except Exception:
        logger.exception("Не удалось отправить карточку подарка")
        return False
    if ready.data is not None and getattr(sent, "animation", None):
        try:
            await service.remember(bot, spec, sent.animation.file_id)
        except Exception:
            logger.exception("Не удалось запомнить file_id карточки подарка")
    return True


async def deleted(bot, chat_id, locale, mention, sender, snap, header_key, own) -> bool:
    """Удалённый подарок: анимированная карточка с заголовком и цитатой подписи.

    True — уведомление отправлено. False — карточка не нужна или не вышла, дальше
    работает прежний путь (стикер с кнопками). Уникальный подарок идёт карточкой
    всегда, обычный — только с подписью: без подписи стикер с кнопками уже хорош."""
    payload = snap.get("payload") or {}
    spec = card.spec_from_payload(payload)
    if spec is None or not (spec.kind == "unique" or payload.get("text")):
        return False
    caption = build_notice(
        locale,
        mention,
        _caption_snap(snap),
        limit=CAPTION_LIMIT,
        header_key=header_key,
    )
    try:
        ready = await service.ready(bot, spec)
    except Exception:  # уведомление об удалении важнее красивой карточки
        logger.exception("Не удалось подготовить карточку подарка")
        ready = None
    if ready is not None:
        for profile in (True, False):  # профиль может быть закрыт приватностью
            markup = sender_keyboard(
                locale, sender, snap, profile=profile, own=own, banner=False
            )
            if await _send_card(bot, chat_id, spec, ready, caption, markup):
                return True
    # запасной вариант: текст с заголовком и подписью, ниже уйдёт стикер с кнопками
    text = build_notice(
        locale,
        mention,
        snap,
        limit=MESSAGE_LIMIT - 100,
        header_key=header_key,
        detail=True,
    )
    try:
        await bot.send_message(chat_id=chat_id, text=text, parse_mode="html")
    except Exception:
        logger.exception("Не удалось отправить текст о подарке")
    return False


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

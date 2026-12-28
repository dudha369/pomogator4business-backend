"""Шаг «новый собеседник»: проверка идёт фоном, цепочка конвейера не ждёт сети."""

import asyncio
import logging
from contextlib import suppress

from aiogram import F, Router
from aiogram.types import CallbackQuery, Message

from app.features.chats.queries import is_known_chat, mark_known_chat
from app.features.history.service import has_other_messages
from app.features.scamcheck import age, render, service
from app.platform.i18n import t
from app.platform.tasks import spawn
from db.models.connection import get_connection_by_owner
from db.models.module_settings import disable_module
from db.models.user_locale import get_locale

logger = logging.getLogger("bot.scamcheck")
router = Router(name="scamcheck")

MODULE = "scam"


async def _is_new_contact(connection, message: Message) -> bool:
    owner_id, chat_id = connection["owner_id"], message.chat.id
    if await is_known_chat(owner_id, chat_id):
        return False
    # known_chats — отдельный кэш: если он пуст не из-за нового контакта (таблицу пересоздавали),
    # это не должно становиться ложной тревогой для давних собеседников. Сверяем по истории.
    if await has_other_messages(
        connection["connection_id"], chat_id, message.message_id
    ):
        await mark_known_chat(owner_id, chat_id)
        return False
    await mark_known_chat(owner_id, chat_id)
    return True


async def _usernames(bot, user) -> list[str]:
    """Все активные юзернеймы (их несколько у владельцев коллекционных); если Telegram
    не отдал профиль — тот, что пришёл в сообщении."""
    try:
        chat = await bot.get_chat(user.id)
        active = getattr(chat, "active_usernames", None)
        if active:
            return list(active)
    except Exception as error:
        logger.debug("get_chat не удался: %s", type(error).__name__)
    return [user.username] if user.username else []


async def _send(bot, chat_id: int, locale: str, facts: tuple) -> None:
    markup = render.keyboard(locale)
    try:
        await bot.send_rich_message(
            chat_id=chat_id,
            rich_message=render.build_rich(locale, *facts),
            reply_markup=markup,
        )
        return
    except Exception as error:
        logger.warning("Rich о собеседнике не ушёл: %s", type(error).__name__)
    try:
        await bot.send_message(
            chat_id=chat_id,
            text=render.build_text(locale, *facts),
            parse_mode="html",
            reply_markup=markup,
        )
    except Exception as error:
        logger.warning("Уведомление о собеседнике не ушло: %s", type(error).__name__)


async def notify(bot, connection, user) -> None:
    result, usernames = await asyncio.gather(
        service.check(user.id), _usernames(bot, user)
    )
    locale = await get_locale(connection["owner_id"])
    facts = (user, result, age.approx_year(user.id), usernames)
    await _send(bot, connection["owner_chat_id"], locale, facts)


async def handle_new_contact(bot, connection, message: Message) -> None:
    user = message.from_user
    if user is None or not await _is_new_contact(connection, message):
        return
    spawn(notify(bot, connection, user), name="scamcheck")


@router.callback_query(F.data == "sc:off")
async def turn_off(callback: CallbackQuery) -> None:
    owner_id = callback.from_user.id
    connection = await get_connection_by_owner(owner_id)
    if connection:
        await disable_module(connection["connection_id"], MODULE)
    await callback.answer(t("sc.toast.off", await get_locale(owner_id)))
    with suppress(Exception):  # сообщение могло устареть: не критично
        rows = callback.message.reply_markup.inline_keyboard
        kept = [[b for b in row if b.callback_data != "sc:off"] for row in rows]
        await callback.message.edit_reply_markup(
            reply_markup=type(callback.message.reply_markup)(
                inline_keyboard=[r for r in kept if r]
            )
        )

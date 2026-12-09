"""Нажатия на кнопки рассылок (`bc:<id>:<n>`) и блокировка бота (`my_chat_member`).

Действия callback-кнопок — только из фиксированного списка `content.ACTIONS`, произвольного
кода нет. Нажатие учитывается один раз на человека и кнопку (`broadcast_clicks`)."""

import contextlib
import logging
from datetime import UTC, datetime

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, ChatMemberUpdated
from tortoise.exceptions import IntegrityError

from app.features.broadcast import content
from app.features.broadcast.models import Broadcast, BroadcastClick
from app.features.menu.models import BotUser
from app.platform.i18n import t
from db.models.user_locale import get_locale

logger = logging.getLogger("bot.broadcast")
router = Router(name="broadcast_callbacks")

_SCREENS = {"menu": "main", "plan": "plan", "settings": "set"}


async def record_click(broadcast_id: int, btn: int, user_id: int) -> bool:
    """True — первое нажатие этого человека на эту кнопку."""
    try:
        await BroadcastClick.create(broadcast_id=broadcast_id, btn=btn, user_id=user_id)
        return True
    except IntegrityError:
        return False


@router.callback_query(F.data.startswith("bc:"))
async def on_click(cq: CallbackQuery, state: FSMContext, bot: Bot) -> None:
    locale = await get_locale(cq.from_user.id)
    try:
        _, raw_id, raw_n = cq.data.split(":")
        row = await Broadcast.get_or_none(id=int(raw_id))
        buttons = content.flat_buttons(row.buttons) if row else []
        button = buttons[int(raw_n)] if row and 0 <= int(raw_n) < len(buttons) else None
    except (ValueError, IndexError):
        button = None
    if button is None or button["kind"] != "cb":
        await cq.answer(t("bc.click.stale", locale), show_alert=True)
        return
    await record_click(row.id, int(raw_n), cq.from_user.id)
    action = button["action"]
    reply = button.get("reply")
    if action == "dismiss" and cq.message:
        with contextlib.suppress(TelegramAPIError):
            await cq.message.delete()
    elif action in _SCREENS and cq.message:
        from app.features.menu.bot import _show  # лениво: menu.bot тяжёлый

        await _show(cq.message, cq.from_user, state, bot, _SCREENS[action], edit=False)
    await cq.answer(reply)


@router.my_chat_member(F.chat.type == "private")
async def on_member(update: ChatMemberUpdated) -> None:
    """Пользователь заблокировал бота (`kicked`) или вернул (`member`): метка для рассылок."""
    status = update.new_chat_member.status
    if status == "kicked":
        await BotUser.filter(
            user_id=update.from_user.id, bot_blocked_at__isnull=True
        ).update(bot_blocked_at=datetime.now(UTC))
    elif status == "member":
        await BotUser.filter(user_id=update.from_user.id).update(bot_blocked_at=None)

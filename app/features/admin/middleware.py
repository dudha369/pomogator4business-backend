"""Шлюз доступа на уровне апдейта: бан, перерыв, закрытый доступ.

Один outer-middleware на Dispatcher (`dp.update`) видит ВСЕ виды апдейтов:
- личные сообщения и callback — владелец = автор;
- `business_*` и `deleted_business_messages` — владелец определяется по подключению;
- забаненный: бизнес-апдейты отбрасываются (архив не пишется, ответов нет), в личке — короткий
  ответ не чаще раза в 6 часов; данные не удаляются;
- полный перерыв: апдейты не-персонала отбрасываются; мягкий: `data["maintenance"]="soft"` —
  конвейер доходит только до записи архива (`maintenance_gate`), уведомления архива работают.
Сбой самой проверки не должен ронять бота: логируем и пропускаем."""

import html
import logging
import time
from datetime import UTC, datetime

from aiogram import BaseMiddleware
from aiogram.types import Message, Update

from app.features.admin import flags
from app.features.admin.gate import Block, ban_of, registration_closed, user_block
from app.features.admin.roles import is_staff
from app.platform.i18n import t
from db.models.user_locale import get_locale

logger = logging.getLogger("bot.admin")

NOTICE_EVERY = 6 * 3600
_noticed: dict[int, float] = {}


def fmt_until(until: int | None) -> str:
    return (
        datetime.fromtimestamp(until, UTC).strftime("%d.%m.%Y %H:%M") if until else ""
    )


async def block_text(block: Block, locale: str) -> str:
    """HTML-текст блокировки (причина экранируется)."""
    details = ""
    if block.message and block.message != "registration":
        details += t("admin.blocked.reason", locale, reason=html.escape(block.message))
    if block.until:
        details += t("admin.blocked.until", locale, until=fmt_until(block.until))
    if block.message == "registration":
        return t("admin.blocked.registration", locale)
    if block.code == "banned":
        return t("admin.blocked.banned", locale, details=details)
    if block.code == "maintenance":
        return t("admin.blocked.maintenance", locale, details=details)
    return t("admin.blocked.closed", locale)


async def _subject(update: Update) -> tuple[int | None, str]:
    from app.features.vault.service import owner_of

    if message := update.message:
        return (message.from_user.id if message.from_user else None), "dm"
    if callback := update.callback_query:
        return callback.from_user.id, "dm"
    for kind in ("business_message", "edited_business_message"):
        if message := getattr(update, kind):
            return await owner_of(message.business_connection_id), "biz"
    if deleted := update.deleted_business_messages:
        return await owner_of(deleted.business_connection_id), "biz"
    if connection := update.business_connection:
        return connection.user.id, "conn"
    return None, "other"


async def _notify(update: Update, bot, block: Block) -> None:
    """Короткий ответ заблокированному в личке (callback — всплывающее окно)."""
    user_id = (update.message or update.callback_query).from_user.id
    locale = await get_locale(user_id)
    if callback := update.callback_query:
        key = f"admin.blocked.toast.{block.code}"
        await bot.answer_callback_query(
            callback.id, text=t(key, locale), show_alert=True
        )
        return
    now = time.monotonic()
    if now - _noticed.get(user_id, -NOTICE_EVERY) < NOTICE_EVERY:
        return
    _noticed[user_id] = now
    await bot.send_message(user_id, await block_text(block, locale), parse_mode="html")


class AccessMiddleware(BaseMiddleware):
    async def __call__(self, handler, event: Update, data):
        try:
            user_id, kind = await _subject(event)
            if user_id is None or await is_staff(user_id):
                return await handler(event, data)
            if kind == "dm":
                block = await user_block(user_id)
                if block is None and event.message and await _new_and_closed(user_id):
                    block = Block("not_allowed", "registration")
                if block:
                    await _notify(event, data["bot"], block)
                    return None
            elif banned := await ban_of(user_id):
                logger.debug("апдейт забаненного владельца отброшен: %s", banned.code)
                return None
            elif kind == "biz":
                maintenance = await flags.maintenance()
                if maintenance and maintenance.active:
                    if maintenance.mode == "full":
                        return None
                    data["maintenance"] = "soft"
        except Exception:
            logger.exception("Проверка доступа не удалась: апдейт пропущен дальше")
        return await handler(event, data)


async def _new_and_closed(user_id: int) -> bool:
    """Новый человек (нет в `bot_users`) при исчерпанном суточном лимите регистраций."""
    from app.features.menu.models import BotUser

    return (
        await registration_closed()
        and not await BotUser.filter(user_id=user_id).exists()
    )


async def maintenance_gate(handler, message: Message, data):
    """Шаг конвейера после записи в историю: при мягком перерыве дальше (команды, автоответчик,
    эхо, Linkscan…) цепочка не идёт. Архивные уведомления живут в отдельных роутерах."""
    if data.get("maintenance"):
        return None
    return await handler(message, data)

"""Точки входа из меню и подключения: `/start ref_…|promo_…` и первое подключение бота."""

import logging
import time
from datetime import UTC, datetime

from app.features.billing import promo, referrals
from app.platform.i18n import t
from config import settings
from db.models.user_locale import get_locale

logger = logging.getLogger("bot.billing")


def _date(ts: int) -> str:
    return datetime.fromtimestamp(ts, UTC).strftime("%d.%m.%Y")


async def promo_text(user_id: int, raw: str) -> str:
    """Текст ответа на ввод промокода."""
    locale = await get_locale(user_id)
    result = await promo.redeem(user_id, raw)
    if isinstance(result, str):
        return t(f"billing.promo.{result}", locale)
    plan, expires = result
    until = _date(expires) if expires else "∞"
    return t("billing.promo.ok", locale, plan=plan, until=until)


async def on_start_arg(message, raw: str | None, created: bool) -> None:
    """Вызывает `/start`: реферал фиксируется, промокод применяется. Сбой не мешает меню."""
    if not raw:
        return
    try:
        if raw.startswith("ref_"):
            await referrals.register_start(message.from_user.id, raw, created)
        elif raw.startswith("promo_"):
            await message.answer(await promo_text(message.from_user.id, raw[6:]))
    except Exception:
        logger.exception("billing: аргумент /start не обработан")


async def on_business_connected(bot, user_id: int, chat_id: int) -> None:
    """Первое включённое подключение: пробная неделя и активация реферала."""
    try:
        trial, _ = await referrals.on_connected(user_id)
        if trial:
            locale = await get_locale(user_id)
            until = _date(int(time.time()) + settings.TRIAL_DAYS * 86400)
            await bot.send_message(chat_id, t("billing.trial", locale, until=until))
    except Exception:
        logger.exception("billing: подключение не обработано")

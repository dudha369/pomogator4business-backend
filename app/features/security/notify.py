"""Сообщения безопасности: жалоба администраторам и уведомления пользователю.

Не бросают: сбой отправки (бот заблокирован, нет сети) — только в лог."""

import logging

from app.features.admin.screens import utc
from app.features.ops import notify as ops_notify
from app.features.security import screens
from app.platform.i18n import t
from app.platform.telegram.buttons import button
from config import settings
from db.models.user_locale import get_locale

logger = logging.getLogger("bot.security")


async def complaint(complaint_id: int) -> None:
    """Жалоба всем администраторам (root и admin) на их языке, с кнопками решения."""
    from app.features.admin.roles import admin_ids

    for admin_id in sorted(await admin_ids()):
        try:
            locale = await get_locale(admin_id)
            view = await screens.complaint_view(complaint_id, locale)
            if view is None:
                return
            text, markup = view
            await ops_notify._bot().send_message(
                admin_id, text, parse_mode="html", reply_markup=markup
            )
        except Exception as exc:
            logger.warning(
                "Жалоба администратору %s не доставлена: %s",
                admin_id,
                type(exc).__name__,
            )


# после автозаморозки админы получают то же сообщение уже с новым статусом
complaint_update = complaint


async def frozen_user(user_id: int, until: int, reason: str | None) -> None:
    """Одно сообщение пользователю: что случилось, до когда и как обратиться."""
    from aiogram.types import InlineKeyboardMarkup

    try:
        locale = await get_locale(user_id)
        text = t("admin.frozen", locale, until=utc(until))
        if reason:
            import html

            text += t("admin.blocked.reason", locale, reason=html.escape(reason))
        markup = None
        if settings.SUPPORT_URL:
            markup = InlineKeyboardMarkup(
                inline_keyboard=[
                    [
                        button(
                            t("admin.blocked.contact", locale),
                            "support",
                            url=settings.SUPPORT_URL,
                        )
                    ]
                ]
            )
        await ops_notify._bot().send_message(
            user_id, text, parse_mode="html", reply_markup=markup
        )
    except Exception as exc:
        logger.warning("Уведомление о заморозке не доставлено: %s", type(exc).__name__)


async def unfrozen_user(user_id: int) -> None:
    try:
        locale = await get_locale(user_id)
        await ops_notify._bot().send_message(user_id, t("admin.unfrozen", locale))
    except Exception as exc:
        logger.warning("Уведомление о снятии не доставлено: %s", type(exc).__name__)

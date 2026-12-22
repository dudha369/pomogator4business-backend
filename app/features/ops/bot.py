"""Кнопки под оповещением (`ops:`) и команда /status. Админ проверяется на КАЖДОМ нажатии."""

import contextlib

from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command
from aiogram.types import CallbackQuery, Message

from app.features.admin.filters import IsAdmin
from app.features.admin.roles import is_admin
from app.features.ops import notify, service
from app.features.ops.models import ErrorEvent
from app.platform.i18n import t
from config import settings
from db.models.user_locale import get_locale

router = Router(name="ops")


@router.callback_query(F.data.startswith("ops:"))
async def on_button(cq: CallbackQuery) -> None:
    locale = await get_locale(cq.from_user.id)
    if not await is_admin(cq.from_user.id):
        await cq.answer(t("ops.cb.denied", locale), show_alert=True)
        return
    try:
        _, action, raw_id, *rest = cq.data.split(":")
        event_id = int(raw_id)
        since = int(rest[0]) if rest else 0
    except ValueError:
        await cq.answer()
        return
    now = notify.now_ts()
    row = await ErrorEvent.get_or_none(id=event_id)
    if row is None:
        await cq.answer(t("ops.cb.gone", locale), show_alert=True)
        return
    critical = row.severity == 1
    if action == "ok":
        await service.acknowledge(event_id, now)
        seconds = (
            service.CRITICAL_REPEAT if critical else settings.OPS_REPEAT_MINUTES * 60
        )
        await cq.answer(t("ops.cb.ok", locale, minutes=seconds // 60))
    elif action == "mute":
        if critical:
            await cq.answer(t("ops.cb.critical", locale), show_alert=True)
            return
        await service.mute(event_id, now)
        await cq.answer(t("ops.cb.mute", locale))
    elif action in ("info", "less"):
        await cq.answer()
    else:
        await cq.answer()
        return
    if cq.message:
        await _show_event(cq, event_id, since=since, details=action == "info")


async def _show_event(
    cq: CallbackQuery, event_id: int, *, since: int, details: bool
) -> None:
    """Перерисовывает оповещение: в нём видно, что уже сделано с ошибкой."""
    row = await ErrorEvent.get(id=event_id)
    view = await notify.view_of(cq.from_user.id)
    markup = notify.keyboard(
        event_id,
        view.locale,
        since=since,
        details=details,
        critical=row.severity == 1,
        done=notify.handled(row) is not None,
    )
    text = notify.render_event(row, view, since=since, details=details)
    with contextlib.suppress(TelegramBadRequest):  # «message is not modified»
        await notify.edit(cq.message, text, markup)


@router.message(Command("status"), F.chat.type == "private", IsAdmin())
async def on_status(message: Message) -> None:
    from app.features.ops import health

    await notify.send_health(
        await health.collect(),
        ids=frozenset({message.from_user.id}),
    )

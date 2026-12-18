"""Кнопки жалобы и заморозки в боте: callbacks `sec:`.

`sec:fr:<user>[:<жалоба>]` заморозить · `sec:un:<user>[:<жалоба>]` снять ·
`sec:wl:<user>[:<жалоба>]` белый список · `sec:ig:<жалоба>` игнорировать.
Бан — существующий диалог панели (`adm:ban:<user>`, подтверждение вторым нажатием).
Роль проверяется заново на КАЖДОМ нажатии (`role_of(fresh=True)`)."""

import contextlib
import logging

from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import CallbackQuery

from app.features.admin import screens as admin_screens
from app.features.admin import service as admin
from app.features.admin.roles import role_of
from app.features.ops import notify as ops_notify
from app.features.security import actions, screens
from app.platform.i18n import t
from db.models.user_locale import get_locale

logger = logging.getLogger("bot.security")
router = Router(name="security")


def _ids(parts: list[str]) -> tuple[int, int | None]:
    return int(parts[0]), (int(parts[1]) if len(parts) > 1 else None)


async def _rerender(
    cq: CallbackQuery, user_id: int, complaint_id: int | None, role, locale
):
    if complaint_id:
        to = await ops_notify.view_of(cq.from_user.id)
        view = await screens.complaint_view(complaint_id, locale, to.offset)
    else:
        view = await admin_screens.card(user_id, role, locale)
    if view is None or cq.message is None:
        return
    text, markup = view
    with contextlib.suppress(TelegramBadRequest):  # «message is not modified»
        await ops_notify.edit(cq.message, text, markup)


@router.callback_query(F.data.startswith("sec:"))
async def on_button(cq: CallbackQuery) -> None:
    locale = await get_locale(cq.from_user.id)
    role = await role_of(cq.from_user.id, fresh=True)
    if role is None:
        await cq.answer(t("adm.denied", locale), show_alert=True)
        return
    _, action, *rest = (cq.data or "").split(":")
    actor = cq.from_user.id
    try:
        if action == "ig":
            complaint_id = int(rest[0])
            await actions.ignore(actor, complaint_id)
            user_id, done = 0, t("sec.done.ignore", locale)
            from app.features.security.models import SecurityComplaint

            row = await SecurityComplaint.get_or_none(id=complaint_id)
            user_id = row.user_id if row else 0
            complaint_id_for_view = complaint_id
        else:
            user_id, complaint_id_for_view = _ids(rest)
            if action == "fr":
                until = await actions.freeze(
                    actor, user_id, complaint_id=complaint_id_for_view
                )
                done = t("sec.done.freeze", locale, until=admin_screens.utc(until))
            elif action == "un":
                await actions.unfreeze(
                    actor, user_id, complaint_id=complaint_id_for_view
                )
                done = t("sec.done.unfreeze", locale)
            elif action == "wl":
                await admin.set_label(actor, user_id, "trusted", True)
                done = t("sec.done.trust", locale)
            else:
                await cq.answer()
                return
    except admin.AdminError as exc:
        await cq.answer(t(f"adm.error.{exc.code}", locale), show_alert=True)
        return
    await cq.answer(done)
    await _rerender(cq, user_id, complaint_id_for_view, role, locale)

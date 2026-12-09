"""Действия администраторов с заморозкой и жалобами. Без aiogram.

Бот (`sec:`) и REST зовут одни и те же функции; роль проверяется свежо на каждом действии,
действие и строка журнала `admin_audit` пишутся в одной транзакции. Белый список — метка
`trusted` (`admin.service.set_label`, право `trust`), здесь только заморозка и жалобы.
"""

import time
from datetime import UTC, datetime

from tortoise.transactions import in_transaction

from app.features.admin import service as admin
from app.features.admin.models import UserFreeze
from app.features.security.models import SecurityComplaint
from app.features.security.service import is_trusted
from app.platform.ttl_cache import clear_all
from config import settings

MAX_HOURS = 24 * 30


def _now() -> datetime:
    return datetime.now(UTC)


async def _resolve(complaint_id: int | None, status: str, actor: int) -> None:
    if complaint_id:
        await SecurityComplaint.filter(id=complaint_id).update(
            status=status, resolved_by=actor, resolved_at=_now()
        )


async def freeze(
    actor: int,
    target: int,
    *,
    hours: int | None = None,
    reason: str | None = None,
    complaint_id: int | None = None,
) -> int:
    """Заморозка на `hours` (по умолчанию `SECURITY_FREEZE_HOURS`); повторная ПРОДЛЕВАЕТ
    (новый срок заменяет прежний). Возвращает `until`."""
    await admin.authorize(actor, "freeze")
    await admin.check_target(actor, target)  # не себя и не персонал
    if await is_trusted(target):
        raise admin.AdminError("trusted")
    hours = settings.SECURITY_FREEZE_HOURS if hours is None else hours
    if not 1 <= hours <= MAX_HOURS:
        raise admin.AdminError("bad_request")
    reason = admin.clean(reason)
    until = int(time.time()) + hours * 3600
    async with in_transaction():
        await UserFreeze.filter(user_id=target, lifted_at=None).update(
            lifted_at=_now(), lifted_by=actor
        )
        await UserFreeze.create(
            user_id=target, reason=reason, until=until, auto=False, by=actor
        )
        await _resolve(complaint_id, "frozen", actor)
        await admin.audit(
            actor, "freeze", target, until=until, reason=reason, hours=hours
        )
    clear_all()
    from app.features.security import notify

    await notify.frozen_user(target, until, reason)
    return until


async def unfreeze(actor: int, target: int, *, complaint_id: int | None = None) -> int:
    """Снимает действующие заморозки (одно сообщение «ограничение снято»)."""
    await admin.authorize(actor, "unfreeze")
    async with in_transaction():
        count = await UserFreeze.filter(user_id=target, lifted_at=None).update(
            lifted_at=_now(), lifted_by=actor
        )
        if not count:
            raise admin.AdminError("not_found")
        await _resolve(complaint_id, "ignored", actor)
        await admin.audit(actor, "unfreeze", target)
    clear_all()
    from app.features.security import notify

    await notify.unfrozen_user(target)
    return count


async def ignore(actor: int, complaint_id: int) -> None:
    """«Игнорировать»: ложное срабатывание. Жалобы и автозаморозка по этому человеку
    молчат до конца `SECURITY_COMPLAINT_COOLDOWN_HOURS`."""
    await admin.authorize(actor, "freeze")
    async with in_transaction():
        complaint = await SecurityComplaint.get_or_none(id=complaint_id)
        if complaint is None:
            raise admin.AdminError("not_found")
        await _resolve(complaint_id, "ignored", actor)
        await admin.audit(
            actor, "complaint_ignore", complaint.user_id, complaint=complaint_id
        )

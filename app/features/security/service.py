"""Оценка риска и лестница действий. Без aiogram (сообщения шлёт `notify`).

Лестница: тихая запись → мягкое ограничение (общий ограничитель, `limiter`) → жалоба
администраторам → автозаморозка. Правила, которые защищают от ложных срабатываний:
- администраторы и метка `trusted` (белый список) не оцениваются и не замораживаются;
- первое превышение порога — только жалоба; автозаморозка возможна, лишь если жалоба
  висит без ответа не меньше `SECURITY_FREEZE_AFTER_MINUTES` и оценка выросла до второго
  порога; «Игнорировать» глушит и жалобы, и автозаморозку на срок `COOLDOWN`;
- автоматика не идёт дальше временной заморозки: бан ставит только человек."""

import logging
import time
from datetime import UTC, datetime

from tortoise.transactions import in_transaction

from app.features.admin import gate
from app.features.admin.models import AdminAudit, UserFreeze, UserLabel
from app.features.admin.roles import is_staff
from app.features.security import scoring
from app.features.security.models import SecurityComplaint, SecurityEvent
from app.platform.ttl_cache import clear_all
from config import settings

logger = logging.getLogger("bot.security")

TRUSTED = "trusted"
SYSTEM = 0  # актор журнала для действий системы


def _dt(ts: float) -> datetime:
    return datetime.fromtimestamp(ts, UTC)


async def is_trusted(user_id: int) -> bool:
    """Без кэша: белый список читается редко (при срабатывании порога)."""
    return await UserLabel.filter(user_id=user_id, label=TRUSTED).exists()


async def events_view(
    user_id: int, now: float | None = None
) -> tuple[float, list[dict]]:
    """(оценка сейчас, объяснение по видам) за окно `SECURITY_WINDOW_HOURS`."""
    now = now or time.time()
    since = _dt(now - settings.SECURITY_WINDOW_HOURS * 3600)
    rows = await SecurityEvent.filter(user_id=user_id, created_at__gte=since).values(
        "kind", "weight", "details", "created_at"
    )
    total = scoring.score(
        ((r["weight"], r["created_at"].timestamp()) for r in rows), now
    )
    parts = scoring.summary(
        (r["kind"], r["weight"], int((r["details"] or {}).get("count", 1)))
        for r in rows
    )
    return round(total, 2), parts


async def evaluate(user_id: int, now: float | None = None) -> str | None:
    """Пересчитывает оценку. Возвращает `complaint` | `freeze` | None (что сделано)."""
    now = now or time.time()
    if await is_staff(user_id) or await is_trusted(user_id):
        return None
    total, parts = await events_view(user_id, now)
    if total < settings.SECURITY_COMPLAINT_SCORE:
        return None
    if await gate.ban_of(user_id):
        return None  # уже забанен: жалоба ничего не добавит
    cooldown = _dt(now - settings.SECURITY_COMPLAINT_COOLDOWN_HOURS * 3600)
    last = await SecurityComplaint.filter(user_id=user_id).order_by("-id").first()
    if last is not None and last.created_at >= cooldown:
        if await _should_autofreeze(last, total, now):
            await auto_freeze(user_id, last, total)
            return "freeze"
        return None
    complaint = await SecurityComplaint.create(
        user_id=user_id, score=total, events=parts
    )
    from app.features.security import notify

    await notify.complaint(complaint.id)
    return "complaint"


async def _should_autofreeze(last: SecurityComplaint, total: float, now: float) -> bool:
    if not settings.SECURITY_AUTOFREEZE or last.status != "open":
        return False
    if total < settings.SECURITY_FREEZE_SCORE:
        return False
    waited = now - last.created_at.timestamp()
    if waited < settings.SECURITY_FREEZE_AFTER_MINUTES * 60:
        return False  # дать администратору время ответить на жалобу
    return await gate.freeze_of(last.user_id) is None


async def auto_freeze(user_id: int, complaint: SecurityComplaint, total: float) -> None:
    """Заморозка системой на срок по умолчанию. Журнал: актор 0, `freeze_auto`."""
    until = int(time.time()) + settings.SECURITY_FREEZE_HOURS * 3600
    async with in_transaction():
        await UserFreeze.filter(user_id=user_id, lifted_at=None).update(
            lifted_at=_dt(time.time()), lifted_by=SYSTEM
        )
        await UserFreeze.create(user_id=user_id, until=until, auto=True, by=SYSTEM)
        await SecurityComplaint.filter(id=complaint.id).update(
            status="frozen", resolved_by=SYSTEM, resolved_at=_dt(time.time())
        )
        await AdminAudit.create(
            actor_id=SYSTEM,
            action="freeze_auto",
            target_id=user_id,
            details={"until": until, "score": total, "complaint": complaint.id},
        )
    clear_all()
    from app.features.security import notify

    await notify.frozen_user(user_id, until, None)
    await notify.complaint_update(complaint.id)

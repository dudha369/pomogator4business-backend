"""Предупреждения об окончании тарифа и награды рефералам. Без aiogram: отбор того,
кому что отправить; сама отправка — `billing/retention.py`.

Этапы: 1 — за 3 дня, 2 — за 1 день, 3 — тариф закончился (в течение льготного срока).
Подписчикам с автопродлением этапы 1–2 не шлём: продление придёт само. Повтор для того же
`expires_at` не отправляется (`billing_state.notice_for/notice_stage`)."""

import time

from app.features.billing.models import BillingState, Payment
from app.features.limits.models import OwnerPlan
from config import settings

DAY = 86400


def stage_for(expires_at: int, now: int) -> int:
    left = expires_at - now
    if left <= 0:
        return 3 if -left <= settings.BILLING_GRACE_DAYS * DAY else 0
    if left <= DAY:
        return 2
    return 1 if left <= 3 * DAY else 0


async def _renews(owner_id: int) -> bool:
    """Есть подписка, которая продлится сама (последний платёж — подписочный)."""
    state = await BillingState.get_or_none(owner_id=owner_id)
    if state is None or not state.sub_charge_id:
        return False
    last = (
        await Payment.filter(owner_id=owner_id, status="paid")
        .order_by("-created_at")
        .first()
    )
    return bool(last and last.kind.startswith("sub_"))


async def due(now: int | None = None) -> list[tuple[int, int, str, int]]:
    """[(владелец, этап, тариф, срок)] — кому надо написать сейчас."""
    now = int(time.time()) if now is None else now
    horizon = now + 3 * DAY
    low = now - settings.BILLING_GRACE_DAYS * DAY
    rows = await OwnerPlan.filter(
        expires_at__gt=low, expires_at__lte=horizon, plan__not="free"
    ).values("owner_id", "plan", "expires_at")
    result = []
    for row in rows:
        stage = stage_for(row["expires_at"], now)
        if not stage:
            continue
        state = await BillingState.get_or_none(owner_id=row["owner_id"])
        if (
            state
            and state.notice_for == row["expires_at"]
            and state.notice_stage >= stage
        ):
            continue
        if stage < 3 and await _renews(row["owner_id"]):
            continue
        result.append((row["owner_id"], stage, row["plan"], row["expires_at"]))
    return result


async def mark(owner_id: int, stage: int, expires_at: int) -> None:
    await BillingState.update_or_create(
        owner_id=owner_id, defaults={"notice_for": expires_at, "notice_stage": stage}
    )

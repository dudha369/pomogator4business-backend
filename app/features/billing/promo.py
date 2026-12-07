"""Промокоды. Без aiogram. Создаёт администратор (`scripts/create_promo.py`)."""

import time

from tortoise.exceptions import IntegrityError
from tortoise.expressions import F
from tortoise.transactions import in_transaction

from app.features.billing import service
from app.features.billing.models import PromoCode, PromoRedemption
from app.features.security import signals


async def redeem(owner_id: int, raw: str) -> tuple[str, int | None] | str:
    """(тариф, срок) при успехе, иначе причина: `invalid`, `expired`, `used`, `exhausted`.
    Неверный код — сигнал `promo_fail` (защита от перебора)."""
    code = raw.strip().upper()
    now = int(time.time())
    promo = await PromoCode.get_or_none(code=code)
    if promo is None:
        signals.record(owner_id, "promo_fail")
        return "invalid"
    if promo.expires_at is not None and promo.expires_at <= now:
        return "expired"
    try:
        async with in_transaction():
            await PromoRedemption.create(code=code, owner_id=owner_id, created_at=now)
            # атомарно: код с последним использованием не уйдёт двоим
            if not await PromoCode.filter(code=code, uses_left__gt=0).update(
                uses_left=F("uses_left") - 1
            ):
                raise LookupError
            return await service.grant(owner_id, promo.plan, promo.days, "promo", now)
    except IntegrityError:
        return "used"
    except LookupError:
        return "exhausted"


# --- управление (админ-панель, задача 30) ----------------------------------------------------


async def create(
    code: str, plan: str, days: int, uses: int, expires_at: int | None
) -> bool:
    """Создаёт код (верхний регистр). False — такой код уже есть."""
    code = code.strip().upper()
    if await PromoCode.filter(code=code).exists():
        return False
    await PromoCode.create(
        code=code, plan=plan, days=days, uses_left=uses, expires_at=expires_at
    )
    return True


async def disable(code: str) -> bool:
    """Гасит код: использований не остаётся (история применений сохраняется)."""
    return bool(await PromoCode.filter(code=code.strip().upper()).update(uses_left=0))


async def listing(limit: int = 100) -> list[dict]:
    """Коды с числом применений (одним запросом на агрегат)."""
    rows = (
        await PromoCode.all()
        .order_by("-expires_at")
        .limit(limit)
        .values("code", "plan", "days", "uses_left", "expires_at")
    )
    used: dict[str, int] = {}
    for code in await PromoRedemption.filter(
        code__in=[r["code"] for r in rows]
    ).values_list("code", flat=True):
        used[code] = used.get(code, 0) + 1
    return [{**r, "used": used.get(r["code"], 0)} for r in rows]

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

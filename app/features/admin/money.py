"""Платежи, промокоды и рефералы в админ-панели (задача 30). Без aiogram.

Запись только через `billing.*`: возврат — `billing.refund`, промокоды — `billing.promo`,
награды — `billing.referrals`. Здесь права, проверки ввода и журнал."""

import re
import time

from tortoise.transactions import in_transaction

from app.features.admin.service import AdminError, audit, authorize
from app.features.billing import promo, referrals, reports
from app.features.billing import refund as billing_refund

CODE = re.compile(r"^[A-Z0-9_-]{3,32}$")


async def refund_payment(bot, actor: int, payment_id: int) -> str:
    """`ok | not_found | already | failed`. Журнал пишет сам `billing.refund`."""
    await authorize(actor, "refund")
    return await billing_refund.refund(bot, actor, payment_id)


async def create_promo(
    actor: int, code: str, plan: str, days: int, uses: int, valid_days: int | None
) -> None:
    await authorize(actor, "promo")
    code = code.strip().upper()
    if (
        not CODE.match(code)
        or plan not in ("pro", "max")
        or not 1 <= days <= 3650
        or not 1 <= uses <= 100000
        or (valid_days is not None and not 1 <= valid_days <= 3650)
    ):
        raise AdminError("bad_request")
    expires = int(time.time()) + valid_days * 86400 if valid_days else None
    async with in_transaction():
        if not await promo.create(code, plan, days, uses, expires):
            raise AdminError("conflict")
        await audit(
            actor, "promo_create", None, code=code, plan=plan, days=days, uses=uses
        )


async def disable_promo(actor: int, code: str) -> None:
    await authorize(actor, "promo")
    async with in_transaction():
        if not await promo.disable(code):
            raise AdminError("not_found")
        await audit(actor, "promo_disable", None, code=code.strip().upper())


async def cancel_referral_rewards(actor: int, referrer: int) -> int:
    """Накрутка: невыданные награды пригласившего закрываются без выдачи."""
    await authorize(actor, "promo")
    async with in_transaction():
        count = await referrals.cancel_pending(referrer)
        await audit(actor, "referral_cancel", referrer, count=count)
    return count


async def promo_list() -> list[dict]:
    return await promo.listing()


async def payments(**filters) -> list[dict]:
    return await reports.payments(**filters)


async def payments_summary(days: int) -> dict:
    return await reports.summary(int(time.time()) - days * 86400)


async def top_referrers() -> list[dict]:
    return await referrals.top_referrers()

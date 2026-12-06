"""Возврат Stars (администратор). Telegram возвращает платёж одним HTTP-вызовом без
повторов, поэтому повторяем сами; тариф откатывается на дни этого платежа."""

import asyncio
import logging
import time

from aiogram.exceptions import TelegramAPIError, TelegramRetryAfter
from tortoise.transactions import in_transaction

from app.features.admin import service as admin_service
from app.features.billing.models import BillingState, Payment
from app.features.limits import queries

logger = logging.getLogger("bot.billing")
DAY = 86400


async def refund(bot, actor: int, payment_id: int) -> str:
    """`ok`, `not_found`, `already` или `failed` (Telegram отказал после повторов)."""
    payment = await Payment.get_or_none(id=payment_id)
    if payment is None:
        return "not_found"
    if payment.status == "refunded":
        return "already"
    for attempt in range(3):
        try:
            await bot.refund_star_payment(
                user_id=payment.owner_id, telegram_payment_charge_id=payment.charge_id
            )
            break
        except TelegramRetryAfter as exc:
            await asyncio.sleep(min(exc.retry_after, 10))
        except TelegramAPIError:
            logger.exception("refundStarPayment не удался (попытка %s)", attempt + 1)
            if attempt == 2:
                return "failed"
            await asyncio.sleep(1)
    else:
        return "failed"
    now = int(time.time())
    async with in_transaction():
        await Payment.filter(id=payment.id).update(status="refunded")
        row = await queries.get_plan(payment.owner_id)
        if row and row["expires_at"]:
            cut = max(now, row["expires_at"] - payment.days * DAY)
            await queries.set_plan(payment.owner_id, row["plan"], "payment", cut)
        await admin_service.audit(
            actor,
            "payment_refund",
            payment.owner_id,
            payment_id=payment.id,
            plan=payment.plan,
            amount=payment.amount,
        )
    if payment.kind.startswith("sub_"):  # без этого подписка могла бы списать снова
        await cancel_subscription(bot, payment.owner_id)
    return "ok"


async def cancel_subscription(bot, owner_id: int) -> bool:
    """Отключает автопродление; оплаченный срок остаётся. False — подписки нет или отказ."""
    state = await BillingState.get_or_none(owner_id=owner_id)
    if state is None or not state.sub_charge_id:
        return False
    try:
        await bot.edit_user_star_subscription(
            user_id=owner_id,
            telegram_payment_charge_id=state.sub_charge_id,
            is_canceled=True,
        )
    except TelegramAPIError:
        logger.exception("editUserStarSubscription не удался")
        return False
    await BillingState.filter(owner_id=owner_id).update(sub_charge_id=None)
    return True

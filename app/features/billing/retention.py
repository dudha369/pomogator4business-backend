"""Периодические задачи оплаты (цикл очистки раз в 6 часов): награды рефералам и
предупреждения об окончании тарифа."""

import logging
from datetime import UTC, datetime

from app.features.billing import notices, referrals
from app.platform.i18n import t
from app.platform.retention import retention_task
from config import settings
from db.models.user_locale import get_locale

logger = logging.getLogger("bot.billing")


def _bot():
    from bot_instance import bot  # лениво: bot_instance импортирует роутеры фич

    return bot


async def _say(user_id: int, key: str, **kw) -> None:
    try:
        await _bot().send_message(user_id, t(key, await get_locale(user_id), **kw))
    except Exception:
        logger.warning("billing: сообщение %s не доставлено", key, exc_info=True)


@retention_task("billing_referral_rewards")
async def pay_rewards(now):
    paid = 0
    for referral in await referrals.due_rewards(now):
        if referrer := await referrals.reward(referral, now):
            paid += 1
            await _say(referrer, "billing.reward", days=settings.REFERRAL_REWARD_DAYS)
    return paid


@retention_task("billing_expiry_notices")
async def send_notices(now):
    sent = 0
    for owner, stage, plan, expires in await notices.due(now):
        until = datetime.fromtimestamp(expires, UTC).strftime("%d.%m.%Y")
        await _say(
            owner,
            f"billing.notice.{stage}",
            plan=plan,
            until=until,
            grace=settings.BILLING_GRACE_DAYS,
        )
        await notices.mark(owner, stage, expires)
        sent += 1
    return sent

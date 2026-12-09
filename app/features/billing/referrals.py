"""Рефералы и пробная неделя. Без aiogram.

Ссылка `/start ref_<id>_<подпись>`: подпись — HMAC от токена бота, подделать чужой код
нельзя. Приглашённый считается только если он НОВЫЙ (строки в `bot_users` раньше не было).
Активация — первое включённое бизнес-подключение; награда платится спустя
`REFERRAL_HOLD_HOURS`, если подключение всё ещё включено (отсекает одноразовые аккаунты).
"""

import hashlib
import hmac
import time

from app.features.admin.gate import active_bans
from app.features.billing import service
from app.features.billing.models import BillingState, Referral
from app.features.menu.models import BotUser
from app.features.security import signals
from config import settings
from db.models.connection import Connection

HOUR = 3600
DAY = 86400


def _tag(user_id: int) -> str:
    digest = hmac.new(
        settings.BOT_TOKEN.encode(), str(user_id).encode(), hashlib.sha256
    )
    return digest.hexdigest()[:8]


def code_for(user_id: int) -> str:
    return f"ref_{user_id}_{_tag(user_id)}"


def parse_code(arg: str | None) -> int | None:
    """Владелец ссылки или None (чужой формат, неверная подпись)."""
    parts = (arg or "").split("_")
    if len(parts) != 3 or parts[0] != "ref" or not parts[1].isdigit():
        return None
    user_id = int(parts[1])
    return user_id if hmac.compare_digest(parts[2], _tag(user_id)) else None


async def register_start(user_id: int, arg: str | None, created: bool) -> bool:
    """Фиксирует приглашение при `/start ref_…`. True — приглашение записано."""
    referrer = parse_code(arg)
    if referrer is None or not created or not settings.REFERRAL_REWARD_DAYS:
        return False
    if referrer == user_id:
        signals.record(user_id, "referral_self")
        return False
    if not await BotUser.filter(user_id=referrer).exists():
        return False
    if await Referral.filter(referred_id=user_id).exists():
        return False
    now = int(time.time())
    await Referral.create(referred_id=user_id, referrer_id=referrer, created_at=now)
    recent = await Referral.filter(
        referrer_id=referrer, created_at__gte=now - HOUR
    ).count()
    if recent >= settings.REFERRAL_BURST_PER_HOUR:
        signals.record(referrer, "referral_burst")
    return True


async def on_connected(user_id: int) -> tuple[bool, bool]:
    """Первое включённое бизнес-подключение: (выдана ли пробная неделя, активирован ли
    реферал). Оба действия одноразовые."""
    now = int(time.time())
    window = now - settings.REFERRAL_ACTIVATION_DAYS * DAY
    activated = bool(
        await Referral.filter(
            referred_id=user_id, activated_at=None, created_at__gte=window
        ).update(activated_at=now)
    )
    return await grant_trial(user_id, now), activated


async def grant_trial(user_id: int, now: int | None = None) -> bool:
    """Пробная неделя Pro: один раз на человека (метка в `billing_state`)."""
    if settings.TRIAL_DAYS <= 0:
        return False
    now = int(time.time()) if now is None else now
    state, _ = await BillingState.get_or_create(owner_id=user_id)
    if state.trial_at is not None:
        return False
    # условное обновление: две параллельные проверки не выдадут неделю дважды
    if not await BillingState.filter(owner_id=user_id, trial_at=None).update(
        trial_at=now
    ):
        return False
    await service.grant(user_id, "pro", settings.TRIAL_DAYS, "trial", now)
    return True


async def due_rewards(now: int | None = None) -> list[Referral]:
    now = int(time.time()) if now is None else now
    return await Referral.filter(
        activated_at__lte=now - settings.REFERRAL_HOLD_HOURS * HOUR,
        rewarded_at=None,
    ).limit(200)


async def reward(referral: Referral, now: int | None = None) -> int | None:
    """Награда пригласившему. Возвращает id пригласившего при выдаче, иначе None.
    `rewarded_at=0` — закрыто без награды (потолок или приглашённый отключился)."""
    now = int(time.time()) if now is None else now
    referrer = referral.referrer_id
    if referrer in await active_bans():
        return None  # заберёт после снятия бана
    connected = await Connection.filter(
        owner_id=referral.referred_id, is_enabled=True
    ).exists()
    paid = await Referral.filter(referrer_id=referrer, rewarded_at__gt=0).count()
    skip = not connected or paid >= settings.REFERRAL_MAX_REWARDS
    claimed = await Referral.filter(
        referred_id=referral.referred_id, rewarded_at=None
    ).update(rewarded_at=0 if skip else now)
    if not claimed or skip:
        return None
    await service.grant(referrer, "pro", settings.REFERRAL_REWARD_DAYS, "referral", now)
    return referrer


async def stats(owner_id: int) -> dict:
    rows = await Referral.filter(referrer_id=owner_id).values(
        "activated_at", "rewarded_at"
    )
    return {
        "invited": len(rows),
        "activated": sum(1 for r in rows if r["activated_at"]),
        "rewarded": sum(1 for r in rows if (r["rewarded_at"] or 0) > 0),
        "code": code_for(owner_id),
    }


# --- админ-панель (задача 30) ---------------------------------------------------------------


async def top_referrers(limit: int = 20) -> list[dict]:
    """Топ приглашающих: приглашено, активировано, награждено."""
    rows = await Referral.all().values("referrer_id", "activated_at", "rewarded_at")
    agg: dict[int, dict] = {}
    for r in rows:
        a = agg.setdefault(
            r["referrer_id"],
            {
                "referrer_id": r["referrer_id"],
                "invited": 0,
                "activated": 0,
                "rewarded": 0,
            },
        )
        a["invited"] += 1
        a["activated"] += 1 if r["activated_at"] else 0
        a["rewarded"] += 1 if (r["rewarded_at"] or 0) > 0 else 0
    return sorted(agg.values(), key=lambda a: (-a["invited"], a["referrer_id"]))[:limit]


async def cancel_pending(referrer_id: int) -> int:
    """Закрывает без награды все ещё не выданные награды пригласившего (накрутка)."""
    return await Referral.filter(referrer_id=referrer_id, rewarded_at=None).update(
        rewarded_at=0
    )

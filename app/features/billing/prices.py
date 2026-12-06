"""Цены в Stars и разбор payload счёта. Живут в коде: меняются деплоем."""

from app.features.limits.plans import PLAN_ORDER

PERIOD_DAYS = {"day": 1, "week": 7, "month": 30}
SUBSCRIPTION_SECONDS = 2592000  # Telegram допускает для подписки только 30 дней
PAID_PLANS = ("pro", "max")

# (тариф, период) → Stars. Месяц — подписка с автопродлением, день и неделя — разово.
PRICES: dict[tuple[str, str], int] = {
    ("pro", "day"): 3,
    ("pro", "week"): 15,
    ("pro", "month"): 49,
    ("max", "day"): 5,
    ("max", "week"): 29,
    ("max", "month"): 99,
}

_VERSION = "p1"


def payload(plan: str, period: str, owner_id: int) -> str:
    return f"{_VERSION}:{plan}:{period}:{owner_id}"


def parse(raw: str) -> tuple[str, str, int] | None:
    """(тариф, период, владелец) или None для чужого, старого или испорченного payload."""
    parts = raw.split(":")
    if len(parts) != 4 or parts[0] != _VERSION or not parts[3].isdigit():
        return None
    plan, period = parts[1], parts[2]
    if (plan, period) not in PRICES:
        return None
    return plan, period, int(parts[3])


def rank(plan: str) -> int:
    return PLAN_ORDER.index(plan) if plan in PLAN_ORDER else 0

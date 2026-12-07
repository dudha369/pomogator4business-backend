"""Тариф владельца вместе с лимитами и использованием: одни данные для `GET /api/plan`
и экрана «Тариф» в боте (без aiogram)."""

import time

from app.features.archive import capacity
from app.features.history import rule_queries
from app.features.limits import queries, service
from app.features.limits.plans import METRICS, period_start
from app.features.mirror.queries import get_mirror

_PERIOD = {"window": "day", "state": "current", "value": "plan"}


async def used(owner_id: int, metric: str, now: int) -> int | None:
    period = period_start(metric, now)
    if period is not None:
        return await queries.get_used(owner_id, metric, period)
    if metric == "mirrors":  # зеркало одно на владельца
        return 1 if await get_mirror(owner_id) else 0
    if metric == "archive_groups":
        return await rule_queries.count_enabled_groups(owner_id)
    if metric in ("archive_entries", "archive_media_bytes"):
        entries, size = await capacity.usage(owner_id)
        return entries if metric == "archive_entries" else size
    return None  # срок хранения — значение плана, не счётчик


async def overview(owner_id: int) -> dict:
    plan = await service.effective_plan_of(owner_id)
    now = int(time.time())
    limits = [
        {
            "metric": name,
            "limit": await service.limit_of(owner_id, plan["plan"], name),
            "used": await used(owner_id, name, now),
            "period": _PERIOD[metric.kind],
        }
        for name, metric in METRICS.items()
    ]
    return {
        **plan,
        "is_admin": plan["source"] == "admin",
        "test": plan["source"] == "test",  # администратор смотрит «как на тарифе X»
        "limits": limits,
    }

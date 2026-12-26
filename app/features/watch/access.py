"""Кому и что сейчас разрешено в фоне."""

from app.features.admin import gate
from app.features.limits.plans import limit_for
from app.features.limits.service import limit_of, plan_of
from app.features.menu.consent import has_consent
from app.features.watch import queries


async def allowed(owner_id: int, feature: str = "watch") -> bool:
    return (
        await has_consent(owner_id)
        and not await gate.paused(owner_id)
        and await gate.feature_on(feature, owner_id)
    )


async def people_limit(owner_id: int) -> int | None:
    plan = (await plan_of(owner_id))["plan"]
    limit_for(plan, "watched_people")  # опечатка в имени метрики должна падать здесь
    return await limit_of(owner_id, plan, "watched_people")


async def interval(owner_id: int) -> int:
    """Секунды между проверками по тарифу; у владельца проекта — раз в минуту."""
    plan = (await plan_of(owner_id))["plan"]
    limit_for(plan, "watch_interval_minutes")
    minutes = await limit_of(owner_id, plan, "watch_interval_minutes")
    return max(minutes or 1, 1) * 60


async def within_limit(owner_id: int, user_id: int) -> bool:
    """После понижения тарифа проверяются только первые N добавленных."""
    limit = await people_limit(owner_id)
    if limit is None:
        return True
    return user_id in [p["user_id"] for p in (await queries.people(owner_id))[:limit]]

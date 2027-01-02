from collections import Counter

from tortoise.expressions import F, Q

from app.features.limits.models import (
    CommandOverride,
    OwnerLimitOverride,
    OwnerPlan,
    PlanFeature,
    PlanLimit,
    UsageCounter,
)
from app.platform.ttl_cache import cached, clear_all


@cached("owner_plans")
async def get_plan(owner_id: int) -> dict | None:
    rows = await OwnerPlan.filter(owner_id=owner_id).values(
        "plan", "source", "expires_at"
    )
    return rows[0] if rows else None


async def set_plan(
    owner_id: int, plan: str, source: str, expires_at: int | None = None
) -> None:
    await OwnerPlan.update_or_create(
        owner_id=owner_id,
        defaults={"plan": plan, "source": source, "expires_at": expires_at},
    )
    clear_all()


async def active_plan_counts(now: int) -> dict[str, int]:
    """Сколько действующих тарифов каждого вида (для админ-сводки)."""
    rows = await OwnerPlan.filter(
        Q(expires_at=None) | Q(expires_at__gt=now)
    ).values_list("plan", flat=True)
    return dict(Counter(rows))


async def get_used(owner_id: int, metric: str, period: int) -> int:
    value = await UsageCounter.filter(
        owner_id=owner_id, metric=metric, period_start=period
    ).values_list("value", flat=True)
    return value[0] if value else 0


async def consume(owner_id: int, metric: str, period: int, need: int, limit: int):
    """Атомарно прибавляет `need`, если лимит не превысится. Проверка и учёт — один
    UPDATE с условием, поэтому две параллельные проверки не проскочат лимит."""
    if need > limit:
        return False
    counter = UsageCounter.filter(owner_id=owner_id, metric=metric, period_start=period)
    fits = counter.filter(value__lte=limit - need)
    if await fits.update(value=F("value") + need):
        return True
    # строки может не быть (первое использование за период): создаём её без ошибки при
    # гонке (ON CONFLICT DO NOTHING) и повторяем тот же атомарный UPDATE. Раньше после
    # неудачного UPDATE проверялось «строка есть» → при параллельном создании строки
    # соседней проверкой ошибочно возвращался отказ при свободном месте.
    await UsageCounter.bulk_create(
        [UsageCounter(owner_id=owner_id, metric=metric, period_start=period, value=0)],
        ignore_conflicts=True,
    )
    return bool(await fits.update(value=F("value") + need))


async def purge_before(period: int) -> int:
    return await UsageCounter.filter(period_start__lt=period).delete()


async def feature_rules() -> dict[tuple[str, str], dict]:
    """Все правила доступа: (тариф, функция) → {enabled, quota, period}."""
    rows = await PlanFeature.all().values(
        "plan", "feature", "enabled", "quota", "period"
    )
    return {
        (r["plan"], r["feature"]): {k: r[k] for k in ("enabled", "quota", "period")}
        for r in rows
    }


async def set_feature(
    plan: str,
    feature: str,
    enabled: bool = True,
    quota: int | None = None,
    period: str = "day",
) -> None:
    await PlanFeature.update_or_create(
        plan=plan,
        feature=feature,
        defaults={"enabled": enabled, "quota": quota, "period": period},
    )
    clear_all()


async def delete_feature(plan: str, feature: str) -> bool:
    deleted = bool(await PlanFeature.filter(plan=plan, feature=feature).delete())
    clear_all()
    return deleted


async def count_usage(owner_id: int) -> int:
    return await UsageCounter.filter(owner_id=owner_id).count()


async def reset_usage(owner_id: int) -> int:
    """Обнуляет счётчики использования владельца (режим тестирования администратора)."""
    count = await UsageCounter.filter(owner_id=owner_id).delete()
    clear_all()
    return count


async def plan_limit_rows() -> dict[tuple[str, str], int | None]:
    rows = await PlanLimit.all().values("plan", "metric", "value")
    return {(r["plan"], r["metric"]): r["value"] for r in rows}


async def owner_override_rows(
    owner_id: int,
) -> dict[str, tuple[int | None, int | None]]:
    """Персональные лимиты владельца: метрика → (значение, until). Срок не фильтруем:
    это делает вызывающий (чтобы результат можно было кэшировать)."""
    rows = await OwnerLimitOverride.filter(owner_id=owner_id).values(
        "metric", "value", "until"
    )
    return {r["metric"]: (r["value"], r["until"]) for r in rows}


async def command_override_rows() -> dict[str, dict]:
    rows = await CommandOverride.all().values(
        "module", "hidden", "disabled", "reason", "badge", "description"
    )
    return {r["module"]: r for r in rows}

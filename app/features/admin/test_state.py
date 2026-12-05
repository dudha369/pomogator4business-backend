"""Состояние режима тестирования: подмена тарифа и имитация статусов. Без aiogram.

Модуль маленький и ничего не импортирует из `limits`/`menu`: его читают они (`limits.service`,
`menu.service`), а не наоборот. Срок проверяется по времени, ручное снятие не нужно."""

import time

from tortoise.expressions import Q

from app.features.admin.models import AdminTestState
from app.platform.ttl_cache import clear_all, ttl_cache

# что можно имитировать: служба → допустимые состояния (только отображение в меню)
SIM_STATES: dict[str, tuple[str, ...]] = {
    "business": ("off", "rights", "disabled"),
    "userbot": ("off", "problem"),
    "mirror": ("off", "problem"),
}
TEST_PLANS = ("free", "pro", "max")
DURATIONS_HOURS = (1, 6, 24)


@ttl_cache
async def _row(owner_id: int) -> dict | None:
    rows = await AdminTestState.filter(owner_id=owner_id).values(
        "plan", "plan_until", "sim", "sim_until"
    )
    return rows[0] if rows else None


async def plan_override(owner_id: int) -> tuple[str, int] | None:
    """(тариф, до когда) или None, если подмены нет или срок вышел."""
    row = await _row(owner_id)
    if row and row["plan"] and (row["plan_until"] or 0) > time.time():
        return row["plan"], row["plan_until"]
    return None


async def sim_of(owner_id: int) -> dict[str, str]:
    """Действующая имитация: {служба: состояние}."""
    row = await _row(owner_id)
    if row and row["sim"] and (row["sim_until"] or 0) > time.time():
        return row["sim"]
    return {}


async def snapshot(owner_id: int) -> dict:
    """Для экранов: что сейчас включено."""
    plan = await plan_override(owner_id)
    return {
        "plan": plan[0] if plan else None,
        "plan_until": plan[1] if plan else None,
        "sim": await sim_of(owner_id),
    }


async def save(owner_id: int, **fields) -> None:
    await AdminTestState.update_or_create(owner_id=owner_id, defaults=fields)
    clear_all()


async def clear(owner_id: int, *names: str) -> None:
    """Снимает подмену тарифа и/или имитацию (`plan`, `sim`)."""
    cleared = {}
    if "plan" in names:
        cleared |= {"plan": None, "plan_until": None}
    if "sim" in names:
        cleared |= {"sim": {}, "sim_until": None}
    if cleared:
        await AdminTestState.filter(owner_id=owner_id).update(**cleared)
        clear_all()


async def purge_expired(now: int) -> int:
    """Удаляет строки, где нет ни действующей подмены тарифа, ни действующей имитации."""
    no_plan = Q(plan=None) | Q(plan_until__lt=now)
    no_sim = Q(sim_until=None) | Q(sim_until__lt=now)
    count = await AdminTestState.filter(no_plan, no_sim).delete()
    if count:
        clear_all()
    return count

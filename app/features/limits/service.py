"""Единая точка проверки лимитов тарифа. Без aiogram: предупреждение — в `bot.py`."""

import logging
import time
from dataclasses import dataclass

from app.features.admin import test_state
from app.features.admin.roles import is_admin
from app.features.limits import queries
from app.features.limits.plans import (
    ADMIN,
    METRICS,
    limit_for,
    period_start,
    set_db_limits,
)
from app.platform.ttl_cache import cached, ttl_cache

logger = logging.getLogger("limits")


@dataclass(frozen=True)
class Allowed:
    pass


@dataclass(frozen=True)
class Denied:
    metric: str
    limit: int
    used: int
    plan: str
    period: int | None  # начало окна для оконных метрик


_DB_TTL = 5.0
_db_loaded = 0.0


async def refresh_db_limits(force: bool = False) -> None:
    """Подтягивает `plan_limits` в снимок `plans`. Не чаще раза в 5 с на процесс; сбой БД
    оставляет прежний снимок (лимиты не должны пропасть из-за мелкого сбоя)."""
    global _db_loaded
    now = time.monotonic()
    if not force and now - _db_loaded < _DB_TTL:
        return
    _db_loaded = now
    try:
        set_db_limits(await queries.plan_limit_rows())
    except Exception:
        logger.exception("plan_limits не прочитаны: остался прежний снимок")


@cached("owner_limit_overrides")
async def _own_overrides(owner_id: int) -> dict:
    return await queries.owner_override_rows(owner_id)


async def limit_of(owner_id: int, plan: str, metric: str) -> int | None:
    """Лимит владельца: персональное переопределение > лимит тарифа (`limit_for`)."""
    if plan != ADMIN:
        row = (await _own_overrides(owner_id)).get(metric)
        if row and (not row[1] or row[1] > time.time()):
            return row[0]
    return limit_for(plan, metric)


@ttl_cache
async def plan_of(owner_id: int) -> dict:
    """{plan, source, expires_at}. Владелец проекта — виртуальный план `admin`;
    нет строки или срок истёк — free (мягко: данные при этом не трогаем)."""
    await refresh_db_limits()
    if await is_admin(owner_id):
        return {"plan": ADMIN, "source": "admin", "expires_at": None}
    row = await queries.get_plan(owner_id)
    if row and (row["expires_at"] is None or row["expires_at"] > time.time()):
        return row
    return {"plan": "free", "source": "free", "expires_at": None}


async def retention_plan_of(owner_id: int) -> str:
    """Тариф для СРОКА ХРАНЕНИЯ: после окончания платного тарифа ещё `BILLING_GRACE_DAYS`
    считается по нему, чтобы архив не пропал на следующий день после окончания."""
    from config import settings

    plan = await plan_of(owner_id)
    if plan["plan"] != "free":
        return plan["plan"]
    row = await queries.get_plan(owner_id)
    grace = settings.BILLING_GRACE_DAYS * 86400
    if (
        row
        and row["expires_at"]
        and row["plan"] != "free"
        and (row["expires_at"] + grace > time.time())
    ):
        return row["plan"]
    return "free"


async def effective_plan_of(owner_id: int) -> dict:
    """Тариф для ИНТЕРАКТИВНЫХ мест (команды, меню, экран тарифа, включение чатов): у
    администратора с подменой (режим тестирования, задача 37) — подменённый, `source="test"`.

    Фоновые пути (очистка по сроку, `archive.capacity`) обязаны звать `plan_of`: подмена на
    free не должна удалять настоящий архив администратора или останавливать запись. Поэтому
    это белый список вызовов, а не подмена внутри `plan_of`: забытое место безопасно."""
    plan = await plan_of(owner_id)
    if plan["source"] == "admin":
        test = await test_state.plan_override(owner_id)
        if test:
            return {"plan": test[0], "source": "test", "expires_at": test[1]}
    return plan


async def check(
    owner_id: int,
    metric: str,
    need: int = 1,
    current: int | None = None,
    now: int | None = None,
    *,
    simulate: bool = False,
) -> Allowed | Denied:
    """Можно ли владельцу `need` единиц метрики.

    - `state` (зеркала, чаты): сравнивает `current + need` с лимитом; `current`
      передаёт вызывающий (он знает свои таблицы). Ничего не пишет.
    - `window` (проверки Linkscan в сутки): проверка и учёт — один атомарный запрос.
      ВНИМАНИЕ: разрешённая проверка сразу засчитывается; вызывать один раз на действие.
    `simulate=True` — тариф с учётом подмены администратора (`effective_plan_of`); только для
    интерактивных вызовов (`enforce`). Пассивные (`archive.capacity`) считают по настоящему.
    KeyError — метрика вне `plans.METRICS`."""
    kind = METRICS[metric].kind
    if kind == "value":
        raise ValueError(f"{metric}: это значение плана, а не счётчик (limit_for)")
    plan = (await (effective_plan_of if simulate else plan_of)(owner_id))["plan"]
    limit = await limit_of(owner_id, plan, metric)
    if limit is None:
        return Allowed()
    if kind == "state":
        if current is None:
            raise ValueError(f"{metric}: для state-метрики нужен current")
        used = current
        if used + need <= limit:
            return Allowed()
        return Denied(metric, limit, used, plan, None)
    now = int(time.time()) if now is None else now  # window
    period = period_start(metric, now)
    if await queries.consume(owner_id, metric, period, need, limit):
        return Allowed()
    used = await queries.get_used(owner_id, metric, period)
    return Denied(metric, limit, used, plan, period)

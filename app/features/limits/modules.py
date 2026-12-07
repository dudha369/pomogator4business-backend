"""Доступ к модулям команд по тарифу: надстройка над любым модулем, без правок самих команд.

Правила лежат в БД (`PlanFeature`: тариф × модуль → включён, квота за период). Нет строки —
доступно без ограничений, поэтому до настройки поведение прежнее. Решение принимает одна
функция: диспетчер вызывает `use` (засчитывает использование), меню — `peek` (только
смотрит). Без aiogram. Пассивные модули без команд (архив, проверка ссылок) не закрываются
никогда: тариф не должен случайно отключить архив.

`overrides()` читает таблицу `command_overrides` (задача 30): скрыть модуль, выключить для
всех, подменить описание."""

import time
from dataclasses import dataclass, field
from enum import StrEnum

from app.features.limits import queries
from app.features.limits.plans import ADMIN, PLAN_ORDER, window_start
from app.features.limits.service import effective_plan_of, plan_of
from app.platform.telegram.registry import registry
from app.platform.ttl_cache import ttl_cache


class State(StrEnum):
    ok = "ok"
    locked = "locked"  # на тарифе модуль выключен
    quota = "quota"  # квота за период исчерпана
    off = "off"  # выключен для всех администратором


@dataclass(frozen=True)
class Access:
    state: State
    min_plan: str | None = None  # с какого тарифа доступно (для locked)
    quota: int | None = None
    period: str | None = None
    used: int = 0

    @property
    def allowed(self) -> bool:
        return self.state is State.ok


@dataclass(frozen=True)
class ModuleOverride:
    """Переопределение от администратора (задача 30): для всех пользователей."""

    hidden: bool = False  # не показывать в списках
    disabled: bool = False  # выключен для всех
    description: dict[str, str] = field(default_factory=dict)  # язык → текст
    reason: str | None = None
    badge: str | None = None  # new | beta


@ttl_cache
async def overrides() -> dict[str, ModuleOverride]:
    """Переопределения админ-панели (`command_overrides`); кэш сбрасывает запись."""
    rows = await queries.command_override_rows()
    return {
        name: ModuleOverride(
            hidden=r["hidden"],
            disabled=r["disabled"],
            description={k: v for k, v in (r["description"] or {}).items() if v},
            reason=r["reason"],
            badge=r["badge"],
        )
        for name, r in rows.items()
    }


@ttl_cache
async def _rules() -> dict[tuple[str, str], dict]:
    return await queries.feature_rules()


def metric(module: str) -> str:
    """Имя счётчика использований в `usage_counters`."""
    return f"mod:{module}"


# функции без команд, которые тариф тоже может закрыть или ограничить квотой
FEATURES = frozenset({"userbot", "ai", "archive_notices"})


def gateable(module: str) -> bool:
    """Закрыть тарифом можно модуль с командами и функции из `FEATURES`; пассивные
    модули (архив, проверка собеседников) не закрываются никогда."""
    return module in FEATURES or bool(registry.modules().get(module))


def min_plan(module: str, rules: dict) -> str | None:
    for plan in PLAN_ORDER:
        rule = rules.get((plan, module))
        if rule is None or rule["enabled"]:
            return plan
    return None  # не доступен ни на одном тарифе


async def _decide(
    owner_id: int,
    module: str,
    consume: bool,
    now: int | None = None,
    *,
    real: bool = False,
) -> Access:
    if not gateable(module):
        return Access(State.ok)
    # `real`: фоновые пути смотрят настоящий тариф, без подмены администратора (задача 37)
    plan = (await (plan_of if real else effective_plan_of)(owner_id))["plan"]
    if plan == ADMIN:
        return Access(State.ok)
    override = (await overrides()).get(module)
    if override and override.disabled:
        return Access(State.off)
    rules = await _rules()
    rule = rules.get((plan, module))
    if rule is None:
        return Access(State.ok)
    if not rule["enabled"]:
        return Access(State.locked, min_plan=min_plan(module, rules))
    quota, period = rule["quota"], rule["period"]
    if quota is None:
        return Access(State.ok)
    start = window_start(period, int(time.time()) if now is None else now)
    name = metric(module)
    if consume:
        if await queries.consume(owner_id, name, start, 1, quota):
            return Access(State.ok, quota=quota, period=period)
        used = quota
    else:
        used = await queries.get_used(owner_id, name, start)
        if used < quota:
            return Access(State.ok, quota=quota, period=period, used=used)
    return Access(State.quota, quota=quota, period=period, used=used)


async def peek(owner_id: int, module: str, now: int | None = None) -> Access:
    """Состояние доступа без учёта использования (меню, запасные обработчики)."""
    return await _decide(owner_id, module, False, now)


async def use(owner_id: int, module: str, now: int | None = None) -> Access:
    """Доступ на одно использование. ВНИМАНИЕ: разрешённое использование сразу
    засчитывается в квоту; вызывать один раз на выполнение команды."""
    return await _decide(owner_id, module, True, now)


async def background_allowed(owner_id: int, feature: str) -> bool:
    """Открыта ли функция на настоящем тарифе (фоновые циклы). Квоту не засчитывает:
    квота ограничивает использования, а не работу уже запущенного."""
    access = await _decide(owner_id, feature, False, real=True)
    return access.state in (State.ok, State.quota)

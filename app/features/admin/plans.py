"""Управление тарифами и командами из админ-панели (задача 30). Без aiogram.

Матрица «функции × тарифы» правит `plan_features` (доступ и квоты) и `plan_limits` (числа);
переопределения модулей — `command_overrides`; план пользователя — через `billing.service`.
Все действия: роль проверяется свежо (`authorize`), запись и журнал в одной транзакции.
Содержимое переписок не читается: влияние изменения считается по счётчикам использования.
"""

import time

from tortoise.transactions import in_transaction

from app.features.admin.service import AdminError, audit, authorize, check_target, clean
from app.features.billing import service as billing
from app.features.limits import modules, queries
from app.features.limits.models import (
    CommandOverride,
    OwnerLimitOverride,
    PlanFeature,
    PlanLimit,
    UsageCounter,
)
from app.features.limits.plans import (
    METRICS,
    PERIODS,
    PLAN_ORDER,
    base_limit,
    limit_for,
)
from app.features.limits.service import refresh_db_limits
from app.features.menu import catalog
from app.platform.telegram.registry import registry
from app.platform.ttl_cache import clear_all

# метрики, уменьшение которых удалит или остановит запись старого: нужен confirm
DESTRUCTIVE = frozenset(
    {"retention_days", "retention_media_days", "archive_entries", "archive_media_bytes"}
)
BADGES = ("new", "beta")
LOCALES = ("ru", "en", "uk")
# рекомендованный набор Free (HANDOFF_subs.md, раздел 4); в матрице заполняет черновик
FREE_PRESET = {
    "limits": {
        "archive_entries": 100,
        "archive_media_bytes": 31457280,
        "retention_days": 7,
        "retention_media_days": 3,
        "archive_groups": 0,
        "linkscan_checks_day": 10,
    },
    "features": [
        ("free", "userbot", False, None, "day"),
        ("pro", "userbot", False, None, "day"),
        ("free", "ai", False, None, "day"),
        ("pro", "ai", True, 100, "month"),
        ("free", "story", True, 3, "month"),
        ("pro", "story", True, 30, "month"),
        ("free", "voice", True, 3, "month"),
        ("pro", "voice", True, 30, "month"),
        ("free", "stt", True, 5, "month"),
        ("pro", "stt", True, 100, "month"),
        ("free", "archive_notices", True, 30, "month"),
    ],
}


def _module_names() -> list[str]:
    names = {*registry.modules(), *modules.FEATURES}
    return sorted(names)


async def get_matrix() -> dict:
    """Строки (модули и функции с группой), правила, числовые лимиты с источником."""
    rules = await queries.feature_rules()
    db_limits = await queries.plan_limit_rows()
    group_of = {m: g for g, mods in catalog.groups().items() for m in mods}
    features = [
        {
            "name": name,
            "group": group_of.get(
                name, "features" if name in modules.FEATURES else "other"
            ),
            "function": name in modules.FEATURES,
        }
        for name in _module_names()
        if modules.gateable(name)
    ]
    return {
        "plans": list(PLAN_ORDER),
        "features": features,
        "rules": [
            {"plan": p, "feature": f, **rule} for (p, f), rule in sorted(rules.items())
        ],
        "limits": [
            {
                "plan": plan,
                "metric": metric,
                "kind": spec.kind,
                "value": limit_for(plan, metric),
                "base": base_limit(plan, metric),
                "custom": (plan, metric) in db_limits,
            }
            for plan in PLAN_ORDER
            for metric, spec in METRICS.items()
        ],
        "preset": {
            "limits": [
                {"plan": "free", "metric": k, "value": v}
                for k, v in FREE_PRESET["limits"].items()
            ],
            "features": [
                {"plan": p, "feature": f, "enabled": e, "quota": q, "period": per}
                for p, f, e, q, per in FREE_PRESET["features"]
                if f in _module_names()
            ],
        },
    }


def _check_feature(row: dict) -> None:
    if row["plan"] not in PLAN_ORDER or not modules.gateable(row["feature"]):
        raise AdminError("bad_request")
    if row.get("clear"):
        return
    quota = row.get("quota")
    if row.get("period", "day") not in PERIODS or (quota is not None and quota < 1):
        raise AdminError("bad_request")


def _check_limit(row: dict) -> None:
    value = row.get("value")
    if row["plan"] not in PLAN_ORDER or row["metric"] not in METRICS:
        raise AdminError("bad_request")
    if not row.get("clear") and value is not None and value < 0:
        raise AdminError("bad_request")


async def _recent_users(feature: str) -> int:
    since = int(time.time()) - 30 * 86400
    rows = await UsageCounter.filter(
        metric=modules.metric(feature), period_start__gte=since
    ).values_list("owner_id", flat=True)
    return len(set(rows))


async def impact(features: list[dict], limits: list[dict]) -> list[dict]:
    """Предупреждения до сохранения: что закроется и что удалит старое при очистке."""
    rules = await queries.feature_rules()
    warnings: list[dict] = []
    for row in features:
        old = rules.get((row["plan"], row["feature"]))
        was_open = old is None or old["enabled"]
        now_open = row.get("clear") or row.get("enabled", True)
        if was_open and not now_open:
            warnings.append(
                {
                    "kind": "closed",
                    "plan": row["plan"],
                    "name": row["feature"],
                    "recent_users": await _recent_users(row["feature"]),
                }
            )
    for row in limits:
        if row["metric"] not in DESTRUCTIVE:
            continue
        old = limit_for(row["plan"], row["metric"])
        new = (
            base_limit(row["plan"], row["metric"]) if row.get("clear") else row["value"]
        )
        if new is not None and (old is None or new < old):
            warnings.append(
                {"kind": "destructive", "plan": row["plan"], "name": row["metric"]}
            )
    return warnings


async def save_matrix(
    actor: int, features: list[dict], limits: list[dict], confirm: bool
) -> dict:
    """Применяет черновик одной транзакцией. Разрушающие изменения без `confirm` не
    сохраняются: возвращаются предупреждения (`saved=False`)."""
    await authorize(actor, "plans_edit")
    for row in features:
        _check_feature(row)
    for row in limits:
        _check_limit(row)
    warnings = await impact(features, limits)
    if not confirm and any(w["kind"] == "destructive" for w in warnings):
        return {"saved": False, "warnings": warnings}
    async with in_transaction():
        for row in features:
            flt = {"plan": row["plan"], "feature": row["feature"]}
            if row.get("clear"):
                await PlanFeature.filter(**flt).delete()
            else:
                await PlanFeature.update_or_create(
                    **flt,
                    defaults={
                        "enabled": row.get("enabled", True),
                        "quota": row.get("quota"),
                        "period": row.get("period", "day"),
                    },
                )
        for row in limits:
            flt = {"plan": row["plan"], "metric": row["metric"]}
            if row.get("clear"):
                await PlanLimit.filter(**flt).delete()
            else:
                await PlanLimit.update_or_create(
                    **flt, defaults={"value": row.get("value")}
                )
        await audit(
            actor,
            "plans_matrix",
            None,
            features=[
                {
                    k: r.get(k)
                    for k in ("plan", "feature", "enabled", "quota", "period", "clear")
                }
                for r in features
            ],
            limits=[
                {k: r.get(k) for k in ("plan", "metric", "value", "clear")}
                for r in limits
            ],
        )
    clear_all()
    await refresh_db_limits(force=True)
    return {"saved": True, "warnings": warnings}


# --- план и лимиты конкретного пользователя ---------------------------------------------------


async def grant_plan(
    actor: int, target: int, plan: str, days: int
) -> tuple[str, int | None]:
    """Выдать или продлить план (аддитивно, как любое начисление)."""
    await authorize(actor, "refund")
    if plan not in ("pro", "max") or not 1 <= days <= 3650:
        raise AdminError("bad_request")
    async with in_transaction():
        result = await billing.grant(target, plan, days, "admin")
        await audit(actor, "plan_grant", target, plan=plan, days=days)
    return result


async def revoke_plan(actor: int, target: int) -> None:
    await authorize(actor, "plans_edit")
    async with in_transaction():
        await queries.set_plan(target, "free", "admin", None)
        await audit(actor, "plan_revoke", target)


async def set_owner_limit(
    actor: int, target: int, metric: str, value: int | None, until: int | None
) -> None:
    await authorize(actor, "plans_edit")
    await check_target(actor, target)
    if metric not in METRICS or (value is not None and value < 0):
        raise AdminError("bad_request")
    if until is not None and until <= time.time():
        raise AdminError("bad_request")
    async with in_transaction():
        await OwnerLimitOverride.update_or_create(
            owner_id=target,
            metric=metric,
            defaults={"value": value, "until": until, "by": actor},
        )
        await audit(
            actor, "owner_limit_set", target, metric=metric, value=value, until=until
        )
    clear_all()


async def clear_owner_limit(actor: int, target: int, metric: str) -> bool:
    await authorize(actor, "plans_edit")
    async with in_transaction():
        done = bool(
            await OwnerLimitOverride.filter(owner_id=target, metric=metric).delete()
        )
        if done:
            await audit(actor, "owner_limit_clear", target, metric=metric)
    clear_all()
    return done


async def owner_limits(target: int) -> list[dict]:
    now = int(time.time())
    rows = await OwnerLimitOverride.filter(owner_id=target).values(
        "metric", "value", "until"
    )
    return [r for r in rows if not r["until"] or r["until"] > now]


# --- команды и тексты ------------------------------------------------------------------------


async def list_commands() -> list[dict]:
    over = await modules.overrides()
    group_of = {m: g for g, mods in catalog.groups().items() for m in mods}
    out = []
    for name in sorted(registry.modules()):
        if not modules.gateable(name):
            continue  # пассивные модули (архив, проверка собеседников) не трогаем
        o = over.get(name)
        out.append(
            {
                "module": name,
                "group": group_of.get(name, "other"),
                "hidden": bool(o and o.hidden),
                "disabled": bool(o and o.disabled),
                "reason": o.reason if o else None,
                "badge": o.badge if o else None,
                "description": dict(o.description) if o else {},
            }
        )
    return out


async def set_command(
    actor: int,
    module: str,
    *,
    hidden: bool,
    disabled: bool,
    reason: str | None,
    badge: str | None,
    description: dict[str, str],
) -> None:
    """Скрыть, выключить для всех (с причиной), пометка, описание RU/EN/UK. Все поля по
    умолчанию — строка удаляется (модуль как в коде)."""
    await authorize(actor, "commands_edit")
    reason = clean(reason)
    if not modules.gateable(module) or (badge and badge not in BADGES):
        raise AdminError("bad_request")
    if disabled and not reason:
        raise AdminError("bad_request")  # выключение без причины не принимаем
    desc = {k: clean(v) for k, v in description.items() if k in LOCALES and clean(v)}
    async with in_transaction():
        if not (hidden or disabled or badge or desc):
            await CommandOverride.filter(module=module).delete()
        else:
            await CommandOverride.update_or_create(
                module=module,
                defaults={
                    "hidden": hidden,
                    "disabled": disabled,
                    "reason": reason if disabled else None,
                    "badge": badge,
                    "description": desc,
                },
            )
        await audit(
            actor,
            "command_override",
            None,
            module=module,
            hidden=hidden,
            disabled=disabled,
            reason=reason,
            badge=badge,
            description_langs=sorted(desc),  # сами тексты в журнал не пишем
        )
    clear_all()

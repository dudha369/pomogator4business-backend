"""Проверка лимита с предупреждением владельцу (`limit_reached:<metric>`)."""

import logging
import time

from app.features.admin import flags as admin_flags
from app.features.admin import gate as admin_gate
from app.features.alerts.bot import report
from app.features.limits import modules, service
from app.features.limits.plans import MB, METRICS
from app.features.menu.catalog import GROUPS
from app.platform.i18n import t
from db.models.user_locale import get_locale

# модуль команд → функция с выключателем (игры — группа меню, остальные — из реестра)
MODULE_FEATURE = {
    **dict.fromkeys(GROUPS["games"], "games"),
    **admin_flags.MODULE_FEATURE,
}

logger = logging.getLogger("limits")

# окно уже объявлено владельцу в этом процессе: не дёргаем БД на каждую ссылку
_reported: set[tuple[int, str, int]] = set()


def _amount(metric: str, value: int, locale: str) -> str:
    """Объём — в мегабайтах, остальное числом."""
    if metric.endswith("_bytes"):
        return f"{value / MB:g} {t('limits.unit.mb', locale)}"
    return str(value)


def alert_details(denied: service.Denied, locale: str) -> dict[str, str]:
    metric = denied.metric
    return {
        "label": t(f"limits.metric.{metric}", locale),
        "effect": t(f"limits.effect.{METRICS[metric].effect}", locale),
        "limit": _amount(metric, denied.limit, locale),
        "plan": denied.plan,
    }


async def report_denied(owner_id: int, denied: service.Denied) -> None:
    """Предупреждение об отказе (пауза и «не показывать» — в alerts). Оконные метрики
    объявляются не чаще раза за окно на процесс."""
    key = (owner_id, denied.metric, denied.period or 0)
    if denied.period is not None:
        if key in _reported:
            return
        _reported.add(key)
    details = alert_details(denied, await get_locale(owner_id))
    await report(owner_id, f"limit_reached:{denied.metric}", **details)


async def enforce(
    owner_id: int, metric: str, need: int = 1, current: int | None = None
) -> bool:
    """True — можно. Отказ: один alert, старые данные не трогаем: вызывающий просто
    не делает новое."""
    result = await service.check(owner_id, metric, need, current, simulate=True)
    if isinstance(result, service.Allowed):
        return True
    await report_denied(owner_id, result)
    return False


# модуль уже объявлен владельцу недавно: не дёргаем БД на каждую заблокированную команду
_module_reported: dict[tuple[int, str], float] = {}
_MODULE_REPORT_SECONDS = 3600


def forget_reports(owner_id: int) -> None:
    """Забывает «уже объявлено» в памяти процесса (после сброса тестовых данных предупреждения
    о лимитах и закрытых модулях снова приходят сразу)."""
    for key in [k for k in _module_reported if k[0] == owner_id]:
        del _module_reported[key]
    _reported.difference_update({k for k in _reported if k[0] == owner_id})


async def report_module(owner_id: int, module: str, access: modules.Access) -> None:
    """Alert `module_locked:<модуль>`: модуль закрыт тарифом или квота исчерпана.
    Администратор отключил модуль для всех (`off`) — без сообщения."""
    if access.state not in (modules.State.locked, modules.State.quota):
        return
    key = (owner_id, module)
    now = time.monotonic()
    if (
        now - _module_reported.get(key, -_MODULE_REPORT_SECONDS)
        < _MODULE_REPORT_SECONDS
    ):
        return
    _module_reported[key] = now
    locale = await get_locale(owner_id)
    quota = access.state is modules.State.quota
    limit = (
        f"{access.quota} / {t(f'limits.period.{access.period}', locale)}"
        if quota
        else "0"
    )
    await report(
        owner_id,
        f"module_locked:{module}",
        label=t("limits.module.label", locale, module=module),
        effect=t(
            "limits.effect.module_quota" if quota else "limits.effect.module_locked",
            locale,
            plan=access.min_plan or "—",
            limit=limit,
        ),
        plan=(await service.effective_plan_of(owner_id))["plan"],
    )


async def _feature_open(module: str, owner_id: int) -> bool:
    feature = MODULE_FEATURE.get(module)
    return feature is None or await admin_gate.feature_on(feature, owner_id)


async def gate(owner_id: int, module: str) -> bool:
    """Можно ли выполнить команду модуля (и засчитать использование). Отказ — alert
    владельцу. Сбой проверки не должен ломать команды: пропускаем и пишем в журнал."""
    if not await _feature_open(module, owner_id):
        return False  # kill-switch функции: молча, как закрытый тарифом модуль
    try:
        access = await modules.use(owner_id, module)
        if not access.allowed:
            await report_module(owner_id, module, access)
        return access.allowed
    except Exception:
        logger.exception("Проверка доступа к модулю %s", module)
        return True


async def can_use(owner_id: int, module: str) -> bool:
    """То же без учёта использования (запасные обработчики вроде wordle)."""
    if not await _feature_open(module, owner_id):
        return False
    try:
        return (await modules.peek(owner_id, module)).allowed
    except Exception:
        logger.exception("Проверка доступа к модулю %s", module)
        return True

"""Статус каждой переключаемой функции для сообщения о запуске, `/status` и `/health/deep`.

Единый словарь состояний (тексты `ops.state.<состояние>` на трёх языках):
работает, выключен, только персонал, не настроен, нет сессий, ошибка, нет данных."""

import time

from app.features.admin import flags
from app.features.ops.models import ErrorEvent

WORKING = "working"
OFF = "off"
STAFF = "staff"  # режим «только персонал и beta»
NOT_CONFIGURED = "not_configured"
NO_SESSIONS = "no_sessions"
ERROR = "error"
NO_DATA = "no_data"
STATES = (WORKING, OFF, STAFF, NOT_CONFIGURED, NO_SESSIONS, ERROR, NO_DATA)

# состояние → статус проверки (цвет значка строки): «ошибка» — единственное предупреждение
LEVEL = {ERROR: "warn"}
ERROR_WINDOW_SECONDS = 3600
CHECK_PREFIX = "feature:"


def level(state: str) -> str:
    return LEVEL.get(state, "ok" if state == WORKING else "info")


async def _has_errors(section: str | None, since: int) -> bool:
    """Были небезобидные ошибки раздела за окно (безобидные Telegram — только в журнале)."""
    if section is None:
        return False
    return (
        await ErrorEvent.filter(component=section, last_at__gte=since)
        .exclude(kind__endswith="|benign")
        .exists()
    )


async def _userbot_sessions() -> int:
    from app.features.userbot.models import UserbotSession

    return await UserbotSession.filter(status="active").count()


async def state_of(spec: flags.FeatureSpec, *, now: int | None = None) -> str:
    """Порядок важен: выключено админом сильнее «не настроено», «ошибка» — последняя."""
    mode = (await flags.feature(spec.name))["mode"]
    if mode == "off":
        return OFF
    if mode == "list":
        return STAFF
    if spec.configured is not None and not spec.configured():
        return NOT_CONFIGURED
    if spec.name == "userbot" and not await _userbot_sessions():
        return NO_SESSIONS
    since = int(time.time() if now is None else now) - ERROR_WINDOW_SECONDS
    return ERROR if await _has_errors(spec.section, since) else WORKING


async def states(*, db_ok: bool = True) -> dict[str, str]:
    """Без БД читать флаги и журнал нельзя: «нет данных» вместо выдуманного «работает»."""
    if not db_ok:
        return {spec.name: NO_DATA for spec in flags.REGISTRY}
    result: dict[str, str] = {}
    for spec in flags.REGISTRY:
        try:
            result[spec.name] = await state_of(spec)
        except Exception:
            result[spec.name] = NO_DATA
    return result

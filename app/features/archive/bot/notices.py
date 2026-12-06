"""Квота уведомлений архива по тарифу (функция `archive_notices` в `plan_features`).

Нет строки — без ограничений (поведение прежнее). Квота за месяц на Free включается
строкой в таблице. Исчерпана — уведомление не шлётся, СОБЫТИЕ при этом записывается в
архив как обычно, владелец получает один alert `module_locked:archive_notices`."""

from app.features.limits import modules
from app.features.limits.bot import report_module


async def notice_allowed(owner_id: int) -> bool:
    access = await modules.use(owner_id, "archive_notices")
    if not access.allowed:
        await report_module(owner_id, "archive_notices", access)
    return access.allowed

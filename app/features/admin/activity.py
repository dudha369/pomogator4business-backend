"""Активность без записи в БД на каждый запрос.

`last_seen` пишется не чаще раза в N минут на человека (троттлинг в памяти), `user_daily` —
не больше одной вставки на человека в сутки. После перезапуска процесса возможна одна
лишняя запись: вставка идемпотентна (ON CONFLICT DO NOTHING)."""

import time
from datetime import UTC, datetime

from app.features.admin.models import UserDaily
from config import settings

_last_touch: dict[int, float] = {}
_days: dict[int, str] = {}  # user_id → последний записанный день (YYYY-MM-DD)


def remember_touch(user_id: int) -> None:
    _last_touch[user_id] = time.monotonic()


def due(user_id: int) -> bool:
    last = _last_touch.get(user_id)
    return (
        last is None or time.monotonic() - last >= settings.BOT_USERS_TOUCH_MINUTES * 60
    )


async def seen(
    user_id: int,
    username: str | None = None,
    name: str | None = None,
    *,
    profile: bool = False,
) -> None:
    """Отметка активности из бота и мини-приложения. Строки `bot_users` не создаёт.
    `profile=True` — источник знает username/name (initData, сообщение), их и обновляем.
    """
    from app.features.menu import queries

    if not due(user_id):
        return
    now = datetime.now(UTC)
    known = await queries.touch(
        user_id, now, username=username, name=name, profile=profile
    )
    day = now.date()
    # без строки в `bot_users` это не пользователь бота (соперник в игре): в DAU не идёт
    if known and _days.get(user_id) != day.isoformat():
        await UserDaily.bulk_create(
            [UserDaily(user_id=user_id, day=day)], ignore_conflicts=True
        )
        _days[user_id] = day.isoformat()
    _last_touch[user_id] = time.monotonic()  # после успешной записи: сбой повторится

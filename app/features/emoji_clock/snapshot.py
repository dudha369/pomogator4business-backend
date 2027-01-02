"""Снимок для минутного тика эмодзи-часов: тик ходит только в Telegram, а не в БД.

В снимке: кому обновлять статус (часы включены, доступ выдан, не `gate.paused`, функция
«emoji_clock» не выключена админом) и их часовые пояса. Смещение считается на каждом тике
в памяти, поэтому переход на летнее время перечитывания не требует. Снимок живёт до
первого из событий:
- запись в таблицу, от которой зависит состав или пояс (`WATCHED_TABLES`), или `clear_all()`;
- ближайшее само наступающее изменение паузы (`gate.next_change_at`).
Таймера нет: в простое часы не делают ни одного запроса. Запись из другого процесса при
деплое подхватывает разовый `clear_all()` после старта (`app.main`)."""

import math
import time
from dataclasses import dataclass
from datetime import datetime

from app.features.admin import gate
from app.features.emoji_clock.queries import get_active_emoji_status_settings
from app.platform.ttl_cache import on_clear, on_write
from db.models.user_locale import effective_offset, get_timezones_for

WATCHED_TABLES = (
    "emoji_status_settings",
    "user_locale",
    "bans",
    "user_freezes",
    "app_flags",
    "admin_users",
    "user_labels",
)
_DEFAULT_ZONE = (None, 180)


@dataclass
class Snapshot:
    owners: list[tuple[int, str]]
    zones: dict[int, tuple[str | None, int]]
    valid_until: float

    def offset(self, owner_id: int, now: datetime) -> int:
        return effective_offset(*self.zones.get(owner_id, _DEFAULT_ZONE), now=now)


_current: Snapshot | None = None
_generation = 0


def invalidate() -> None:
    global _current, _generation
    _current = None
    _generation += 1


on_clear(invalidate)
on_write(WATCHED_TABLES, invalidate)


async def current(now: float | None = None) -> Snapshot:
    global _current
    now = time.time() if now is None else now
    if _current is not None and _current.valid_until > now:
        return _current
    generation = _generation
    settings = await get_active_emoji_status_settings()
    owners = [
        s
        for s in settings
        if not await gate.paused(s[0]) and await gate.feature_on("emoji_clock", s[0])
    ]
    zones = await get_timezones_for([owner_id for owner_id, _ in owners])
    change = await gate.next_change_at(now)
    snap = Snapshot(owners, zones, math.inf if change is None else change)
    if generation == _generation:  # пока читали, ничего не поменялось
        _current = snap
    return snap

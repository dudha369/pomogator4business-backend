"""Снимок для минутного тика эмодзи-часов: тик ходит только в Telegram, а не в БД.

В снимке: кому обновлять статус (часы включены, доступ выдан, не `gate.paused`, функция
«emoji_clock» не выключена админом), их
часовые пояса и найденные `custom_emoji_id`. Снимок живёт до первого из событий:
- любой `clear_all()` (правка настроек часов, пояса, бан, заморозка, перерыв, согласие);
- ближайшее само наступающее изменение паузы (`gate.next_change_at`: конец бана,
  заморозки, начало и конец перерыва);
- страховочный таймер `REFRESH_SECONDS` (запись из другого процесса, смена летнего времени).
Пока владельцев с включёнными часами нет, тик не делает ни одного запроса."""

import time
from dataclasses import dataclass, field

from app.features.admin import gate
from app.features.emoji_clock.queries import get_active_emoji_status_settings
from app.platform.ttl_cache import on_clear
from db.models.user_locale import get_timezone_offsets_for

REFRESH_SECONDS = 300


@dataclass
class Snapshot:
    owners: list[tuple[int, str]]
    offsets: dict[int, int]
    valid_until: float
    emoji: dict = field(default_factory=dict)  # (стиль, минута) -> custom_emoji_id


_current: Snapshot | None = None


def invalidate() -> None:
    global _current
    _current = None


on_clear(invalidate)


async def current(now: float | None = None) -> Snapshot:
    global _current
    now = time.time() if now is None else now
    if _current is not None and _current.valid_until > now:
        return _current
    settings = await get_active_emoji_status_settings()
    owners = [
        s
        for s in settings
        if not await gate.paused(s[0]) and await gate.feature_on("emoji_clock", s[0])
    ]
    offsets = await get_timezone_offsets_for([owner_id for owner_id, _ in owners])
    valid_until = now + REFRESH_SECONDS
    if (change := await gate.next_change_at(now)) is not None:
        valid_until = min(valid_until, change)
    _current = Snapshot(owners, offsets, valid_until)
    return _current

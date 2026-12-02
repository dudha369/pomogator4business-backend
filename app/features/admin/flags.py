"""Глобальные переключатели (`app_flags`): перерыв, режим доступа, функции.
Читаются на каждый апдейт, поэтому кэш 5 с (`ttl_cache`); запись сбрасывает его."""

import time
from dataclasses import dataclass

from app.features.admin.models import AppFlag
from app.platform.ttl_cache import clear_all, ttl_cache
from config import settings

MAINTENANCE = "maintenance"
ACCESS = "access"
FEATURE_PREFIX = "feature."

# функции, которые можно выключить; где проверяются — раздел 7 DESIGN_product.md
FEATURES = ("linkscan", "userbot", "mirrors", "ai", "games")
FEATURE_MODES = ("on", "off", "list")
MAINTENANCE_MODES = ("soft", "full")
ACCESS_MODES = ("open", "admins", "beta")


@ttl_cache
async def get(key: str) -> dict:
    if settings.ADMIN_FLAGS_OFF:
        return {}
    row = await AppFlag.filter(key=key).values_list("value", flat=True)
    return dict(row[0]) if row and row[0] else {}


async def put(key: str, value: dict, actor_id: int) -> None:
    await AppFlag.update_or_create(
        key=key, defaults={"value": value, "updated_by": actor_id}
    )
    clear_all()


async def drop(key: str) -> None:
    await AppFlag.filter(key=key).delete()
    clear_all()


@dataclass(frozen=True)
class Maintenance:
    mode: str  # soft | full
    text: str | None
    starts_at: int | None
    until: int | None
    active: bool  # false — плановый, ещё не начался


def _parse_maintenance(raw: dict, now: float) -> Maintenance | None:
    mode = raw.get("mode")
    if mode not in MAINTENANCE_MODES:
        return None
    starts, until = raw.get("starts_at"), raw.get("until")
    if until is not None and now >= until:
        return None  # время вышло: перерыв закончился сам
    return Maintenance(
        mode=mode,
        text=raw.get("text") or None,
        starts_at=starts,
        until=until,
        active=starts is None or now >= starts,
    )


async def maintenance(now: float | None = None) -> Maintenance | None:
    """Перерыв (активный или плановый). Переменная `MAINTENANCE_MODE` — запасной полный."""
    now = time.time() if now is None else now
    found = _parse_maintenance(await get(MAINTENANCE), now)
    if found is None and settings.MAINTENANCE_MODE:
        return Maintenance("full", None, None, None, True)
    return found


async def access() -> dict:
    raw = await get(ACCESS)
    mode = raw.get("mode") if raw.get("mode") in ACCESS_MODES else "open"
    return {"mode": mode, "new_per_day": raw.get("new_per_day")}


async def feature(name: str) -> dict:
    raw = await get(FEATURE_PREFIX + name)
    mode = raw.get("mode") if raw.get("mode") in FEATURE_MODES else "on"
    return {"mode": mode, "reason": raw.get("reason") or None}

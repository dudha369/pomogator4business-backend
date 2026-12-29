"""Глобальные переключатели (`app_flags`): перерыв, режим доступа, функции.
Читаются на каждый апдейт, поэтому кэш 5 с (`ttl_cache`); запись сбрасывает его."""

import time
from collections.abc import Callable
from dataclasses import dataclass

from app.features.admin.models import AppFlag
from app.platform.ttl_cache import clear_all, on_clear, ttl_cache
from config import settings

MAINTENANCE = "maintenance"
ACCESS = "access"
FEATURE_PREFIX = "feature."


@dataclass(frozen=True)
class FeatureSpec:
    """Переключаемая функция: единственное место, где она описана."""

    name: str
    icon: str  # имя в реестре эмодзи (`E`) для строки в сообщении о запуске
    section: str | None = None  # раздел журнала ошибок (`ErrorEvent.component`)
    modules: tuple[str, ...] = ()  # модули команд, которые она закрывает
    configured: Callable[[], bool] | None = None  # нет ключей/env → «не настроен»


# Что выключить нельзя: запись архива, согласие, оплата, /admin, бан и заморозка, vault.
REGISTRY: tuple[FeatureSpec, ...] = (
    FeatureSpec("linkscan", "link", "linkscan"),
    FeatureSpec(
        "userbot", "userbot", "userbot", configured=lambda: settings.USERBOT_CONFIGURED
    ),
    FeatureSpec("watch", "userbot", "watch"),
    FeatureSpec(
        "userbot_stories",
        "film",
        None,
        configured=lambda: settings.USERBOT_CONFIGURED,
    ),
    FeatureSpec("mirrors", "mirror", "mirror"),
    FeatureSpec("ai", "idea", "ai", configured=lambda: bool(settings.AI_API_KEY)),
    FeatureSpec("games", "game", "games"),  # модули — группа `games` меню
    FeatureSpec("emoji_clock", "clock", "emoji_clock"),
    FeatureSpec("broadcast", "ads", "broadcast"),
    FeatureSpec("web_login", "lock", None),
    FeatureSpec("scamcheck", "shield", "scamcheck"),
    FeatureSpec("autoresponder", "chats", "autoresponder"),
    FeatureSpec("reminders", "note", "reminders", modules=("reminders",)),
    FeatureSpec("scheduled", "timer", "scheduled", modules=("timer", "bomb")),
    FeatureSpec("stt", "mic", None, modules=("stt",)),
    FeatureSpec("story", "film", "story", modules=("story",)),
    FeatureSpec("gift_notices", "gift", "gifts"),
)
FEATURES = tuple(spec.name for spec in REGISTRY)
SPECS = {spec.name: spec for spec in REGISTRY}
MODULE_FEATURE = {m: spec.name for spec in REGISTRY for m in spec.modules}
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


# Снимок ВСЕХ `feature.*` одним запросом. Живёт до `clear_all()` (любая запись флага) или
# `SNAPSHOT_SECONDS` (запись из соседнего процесса при деплое): циклы читают выключатель
# без обращения к БД на каждый тик.
SNAPSHOT_SECONDS = 300
_snapshot: tuple[float, dict[str, dict]] | None = None


def invalidate() -> None:
    global _snapshot
    _snapshot = None


on_clear(invalidate)


async def _features() -> dict[str, dict]:
    global _snapshot
    now = time.monotonic()
    if _snapshot is not None and _snapshot[0] > now:
        return _snapshot[1]
    rows: dict[str, dict] = {}
    if not settings.ADMIN_FLAGS_OFF:
        found = await AppFlag.filter(key__startswith=FEATURE_PREFIX).values_list(
            "key", "value"
        )
        rows = {key[len(FEATURE_PREFIX) :]: dict(value or {}) for key, value in found}
    _snapshot = (now + SNAPSHOT_SECONDS, rows)
    return rows


async def feature(name: str) -> dict:
    raw = (await _features()).get(name, {})
    mode = raw.get("mode") if raw.get("mode") in FEATURE_MODES else "on"
    return {"mode": mode, "reason": raw.get("reason") or None}


async def globally_on(name: str) -> bool:
    """Для циклов без владельца (рассылки): работает только в режиме «включена»."""
    return (await feature(name))["mode"] == "on"

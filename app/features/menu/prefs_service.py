"""Настройки бота в меню: часовой пояс, префикс, режимы уведомлений архива. Без aiogram.

Пишет в те же хранилища, что и мини-приложение (`user_locale`, `connections`,
`archive_prefs`), поэтому синхронизировать нечего."""

import re
from functools import lru_cache
from zoneinfo import available_timezones

from app.features.archive.prefs import ALBUM_STYLES, load_prefs, update_prefs
from app.platform.utils import is_valid_prefix
from db.models.connection import get_connection_by_owner, set_prefix
from db.models.user_locale import (
    effective_offset,
    get_timezone_name,
    get_timezone_offset,
    set_timezone_name,
    set_timezone_offset,
)

# кнопки быстрого выбора; остальное — вводом вручную
TZ_PRESETS = (
    "Europe/Kyiv",
    "Europe/Moscow",
    "Europe/Minsk",
    "Asia/Almaty",
    "Asia/Tashkent",
    "Asia/Tbilisi",
    "Europe/Warsaw",
    "Europe/Berlin",
    "Europe/London",
    "America/New_York",
)
TZ_FLAGS = dict(
    zip(
        TZ_PRESETS,
        ["uk", "ru", "by", "kz", "uz", "ge", "pl", "de", "en", "us"],
        strict=True,
    )
)
ARCHIVE_FLAGS = (
    "rich",
    "edit_history",
    "own_edits",
    "voice_transcript",
    "rescue_media",
)
_OFFSET = re.compile(r"^(?:UTC|GMT)?\s*([+-])(\d{1,2})(?::?(\d{2}))?$", re.IGNORECASE)


def format_offset(minutes: int) -> str:
    sign = "+" if minutes >= 0 else "-"
    hours, rest = divmod(abs(minutes), 60)
    return f"UTC{sign}{hours:02d}:{rest:02d}"


def _short_zone(name: str | None, minutes: int) -> str:
    """Подпись кнопки: «Kyiv UTC+2» вместо «Europe/Kyiv (UTC+02:00)»."""
    hours, rest = divmod(abs(minutes), 60)
    offset = f"UTC{'+' if minutes >= 0 else '-'}{hours}" + (
        f":{rest:02d}" if rest else ""
    )
    return f"{name.split('/')[-1].replace('_', ' ')} {offset}" if name else offset


def preset_label(name: str) -> str:
    return _short_zone(name, effective_offset(name, 0))


@lru_cache(maxsize=1)
def _zones() -> dict[str, str]:
    return {z.lower(): z for z in available_timezones()}


def parse_timezone(text: str) -> tuple[str, str | int] | None:
    """`("name", "Europe/Paris")` или `("offset", минуты)`; None — не распознано."""
    text = text.strip()
    zone = _zones().get(text.lower())
    if zone:
        return "name", zone
    match = _OFFSET.match(text)
    if not match:
        return None
    sign, hours, minutes = match.group(1), int(match.group(2)), int(match.group(3) or 0)
    total = (hours * 60 + minutes) * (1 if sign == "+" else -1)
    if minutes > 59 or not -12 * 60 <= total <= 14 * 60:
        return None
    return "offset", total


# русские и украинские названия частых городов; латиница берётся из имён зон
_CITY_ALIASES = {
    "Europe/Kyiv": (
        "киев",
        "київ",
        "харьков",
        "харків",
        "одесса",
        "одеса",
        "днепр",
        "дніпро",
        "львов",
        "львів",
    ),
    "Europe/Moscow": ("москва", "петербург", "санкт-петербург", "казань"),
    "Europe/Minsk": ("минск", "мінськ"),
    "Europe/Samara": ("самара",),
    "Asia/Yekaterinburg": ("екатеринбург", "єкатеринбург"),
    "Asia/Omsk": ("омск",),
    "Asia/Novosibirsk": ("новосибирск", "новосибірськ"),
    "Asia/Krasnoyarsk": ("красноярск",),
    "Asia/Irkutsk": ("иркутск",),
    "Asia/Vladivostok": ("владивосток",),
    "Asia/Almaty": ("алматы", "алмати", "астана"),
    "Asia/Tashkent": ("ташкент",),
    "Asia/Tbilisi": ("тбилиси", "тбілісі"),
    "Asia/Yerevan": ("ереван", "єреван"),
    "Asia/Baku": ("баку",),
    "Asia/Dubai": ("дубай",),
    "Europe/Istanbul": ("стамбул",),
    "Europe/Warsaw": ("варшава",),
    "Europe/Berlin": ("берлин", "берлін"),
    "Europe/Prague": ("прага",),
    "Europe/Paris": ("париж",),
    "Europe/London": ("лондон",),
    "Europe/Madrid": ("мадрид",),
    "Europe/Rome": ("рим",),
    "America/New_York": ("нью-йорк",),
    "America/Los_Angeles": ("лос-анджелес",),
}
_REGIONS = (
    "Africa/",
    "America/",
    "Asia/",
    "Atlantic/",
    "Australia/",
    "Europe/",
    "Indian/",
    "Pacific/",
)
MAX_MATCHES = 8


def search_zones(query: str) -> list[str]:
    """Зоны по названию города: точное совпадение, иначе по началу названия."""
    query = " ".join(query.lower().replace("_", " ").split())
    if len(query) < 3:
        return []
    cities = [
        (name, zone)
        for zone in sorted(_zones().values())
        if zone.startswith(_REGIONS)
        for name in (
            zone.rsplit("/", 1)[-1].lower().replace("_", " "),
            *_CITY_ALIASES.get(zone, ()),
        )
    ]
    found = [z for name, z in cities if name == query] or [
        z for name, z in cities if name.startswith(query)
    ]
    return list(dict.fromkeys(found))[:MAX_MATCHES]


async def save_zone(owner_id: int, zone: str) -> bool:
    if _zones().get(zone.lower()) != zone:
        return False
    await set_timezone_name(owner_id, zone)
    return True


async def save_timezone(owner_id: int, text: str) -> bool:
    parsed = parse_timezone(text)
    if not parsed:
        return False
    kind, value = parsed
    if kind == "name":
        await set_timezone_name(owner_id, value)
    else:
        await set_timezone_offset(owner_id, value)
    return True


async def save_preset(owner_id: int, index: int) -> bool:
    if not 0 <= index < len(TZ_PRESETS):
        return False
    await set_timezone_name(owner_id, TZ_PRESETS[index])
    return True


async def timezone_label(owner_id: int) -> str:
    name = await get_timezone_name(owner_id)
    offset = format_offset(await get_timezone_offset(owner_id))
    return f"{name} ({offset})" if name else offset


async def save_prefix(owner_id: int, prefix: str) -> bool:
    """False — префикс не подошёл или нет подключения."""
    connection = await get_connection_by_owner(owner_id)
    if not connection or not is_valid_prefix(prefix):
        return False
    await set_prefix(connection["connection_id"], prefix)
    return True


async def archive_state(owner_id: int):
    """Настройки архива бизнес-подключения или None, если подключения нет."""
    connection = await get_connection_by_owner(owner_id)
    if not connection:
        return None
    return await load_prefs(connection["connection_id"])


async def toggle_archive(owner_id: int, key: str) -> bool:
    """Переключает флаг архива (или листает стиль альбома). False — нечего менять."""
    connection = await get_connection_by_owner(owner_id)
    if not connection or (key not in ARCHIVE_FLAGS and key != "album_style"):
        return False
    prefs = await load_prefs(connection["connection_id"])
    if key == "album_style":
        nxt = ALBUM_STYLES[
            (ALBUM_STYLES.index(prefs.album_style) + 1) % len(ALBUM_STYLES)
        ]
        patch = {key: nxt}
    else:
        patch = {key: not getattr(prefs, key)}
    await update_prefs(connection["connection_id"], patch)
    return True


async def timezone_button_label(owner_id: int) -> str:
    name = await get_timezone_name(owner_id)
    return _short_zone(name, await get_timezone_offset(owner_id))


async def timezone_name(owner_id: int) -> str | None:
    return await get_timezone_name(owner_id)

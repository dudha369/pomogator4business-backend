"""«Раздел» и «Описание» ошибки по логгеру и месту. Без БД и aiogram."""

import re

from app.features import FEATURES
from app.features.ops import scrub

SECTIONS = frozenset(FEATURES) | {
    "commands",
    "platform",
    "api",
    "bot",
    "task",
    "userbot_stories",
}

# вторая часть имени `bot.<x>`, не совпадающая с названием фичи
_ALIASES = {
    "ai_drafts": "ai",
    "archive_export": "archive",
    "archive_media": "archive",
    "chats_api": "chats",
    "connection_migration": "connection",
    "media_rescue": "archive",
    "retention": "task",
    "scheduler": "scheduled",
}
# общие логгеры ничего не говорят о разделе: берём его из пути
_GENERIC = {"updates", "webhook", "dispatch", "suppressed", "api"}

_OUR_LOGGERS = ("bot.", "app.", "admin.", "archive.", "limits")
_CYRILLIC = re.compile("[а-яё]", re.IGNORECASE)
_PLACEHOLDER = r"%[-#0 +]*\d*(?:\.\d+)?[sdrfi]"
_CLEANUP = (
    (re.compile(rf"\s*\([^()]*{_PLACEHOLDER}[^()]*\)"), ""),  # «(владелец %s)»
    (re.compile(rf"\s*\w+={_PLACEHOLDER}"), ""),  # «owner_id=%s»
    (re.compile(_PLACEHOLDER), ""),
    (re.compile(r"\s+"), " "),
)


def _by_logger(name: str) -> str | None:
    parts = name.split(".")
    key = parts[1] if parts[0] == "bot" and len(parts) > 1 else parts[0]
    if key in _GENERIC:
        return None
    key = _ALIASES.get(key, key)
    return key if key in SECTIONS - {"bot", "api"} else None


def _by_path(place: str) -> str | None:
    parts = place.split(":", 1)[0].split("/")
    if parts[0] == "commands":
        return "commands"
    if parts[:2] == ["app", "features"] and len(parts) > 2:
        return parts[2] if parts[2] in SECTIONS else None
    if parts[:2] == ["app", "platform"]:
        return "platform"
    return None


def section_for(logger_name: str, place: str) -> str:
    fallback = "api" if logger_name.startswith(("uvicorn", "bot.api")) else "bot"
    return _by_logger(logger_name) or _by_path(place) or fallback


def description_for(logger_name: str, template: object) -> str:
    """Шаблон нашего сообщения без аргументов: значения в описание не попадают."""
    if not logger_name.startswith(_OUR_LOGGERS) or not isinstance(template, str):
        return ""
    if not _CYRILLIC.search(template):
        return ""
    for pattern, repl in _CLEANUP:
        template = pattern.sub(repl, template)
    return scrub.scrub_text(template.strip(" :—-"))[:200]

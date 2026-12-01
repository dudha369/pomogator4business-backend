"""Реестр аргументов `/start <аргумент>` (deep-link). Telegram даёт один аргумент до 64
символов `A–Z a–z 0–9 _ -`, поэтому аргументы не комбинируются.

`ref_<код>` и `promo_<код>` — заглушки: логика наград и промокодов — задача 26; сырой
аргумент уже сохраняется в `bot_users.start_arg`, чтобы реферал не потерялся."""

import re
from dataclasses import dataclass

ARG_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
SOURCE_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")

TOPICS = ("business", "userbot", "mirror", "archive")

# аргумент целиком -> экран
_EXACT = {"connect": "biz", "userbot": "userbot", "mirror": "mirror"}


@dataclass(frozen=True)
class StartArg:
    raw: str
    screen: str  # куда вести после языка и согласия
    source: str | None = None  # метка `src_<метка>`


def parse(raw: str | None) -> StartArg | None:
    """None — аргумента нет или он невалиден (ведёт себя как обычный /start)."""
    if not raw or not ARG_RE.match(raw):
        return None
    if raw in _EXACT:
        return StartArg(raw, _EXACT[raw])
    if raw.startswith("tut_"):
        topic = raw[4:]
        return StartArg(raw, f"tut:{topic}" if topic in TOPICS else "tut")
    if raw.startswith("src_") and SOURCE_RE.match(raw[4:] or "!"):
        return StartArg(raw, "main", source=raw[4:])
    return StartArg(raw, "main")  # ref_, promo_ и неизвестные

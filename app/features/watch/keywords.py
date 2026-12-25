"""Ключевые слова в группах и каналах (события приносит юзербот). Без aiogram.

Сообщения никуда не пишутся: только сравнение и уведомление."""

import re
import time

COOLDOWN = 600  # одно слово в одном чате — не чаще
HOURLY_MAX = 30  # уведомлений владельцу в час
MAX_WORDS, MAX_WORD_LEN = 30, 64

_last: dict[tuple[int, int, str], float] = {}
_hour: dict[int, list[float]] = {}
titles: dict[int, str] = {}  # названия чатов из уведомлений: для списка исключений


def normalize(words: list[str]) -> list[str]:
    cleaned = (" ".join(w.split()).casefold()[:MAX_WORD_LEN] for w in words)
    return list(dict.fromkeys(w for w in cleaned if w))[:MAX_WORDS]


def match(text: str, words: list[str]) -> str | None:
    """Первое слово, найденное целиком (не внутри другого слова)."""
    haystack = text.casefold()
    for word in words:
        if re.search(rf"(?<!\w){re.escape(word)}(?!\w)", haystack):
            return word
    return None


def covers(config: dict, chat_id: int) -> bool:
    listed = config["include"] if config["mode"] == "selected" else config["exclude"]
    found = any(c["id"] == chat_id for c in listed)
    return found if config["mode"] == "selected" else not found


def without_chat(config: dict, chat_id: int, title: str) -> dict:
    """Кнопка «Не из этого чата»."""
    out = {**config}
    if config["mode"] == "selected":
        out["include"] = [c for c in config["include"] if c["id"] != chat_id]
    elif covers(config, chat_id):
        out["exclude"] = [*config["exclude"], {"id": chat_id, "title": title}]
    return out


def throttle(owner_id: int, chat_id: int, word: str, now: float | None = None) -> bool:
    """True — можно уведомить (и это засчитано)."""
    now = time.monotonic() if now is None else now
    key = (owner_id, chat_id, word)
    if now - _last.get(key, -COOLDOWN) < COOLDOWN:
        return False
    recent = [t for t in _hour.get(owner_id, []) if now - t < 3600]
    if len(recent) >= HOURLY_MAX:
        _hour[owner_id] = recent
        return False
    _hour[owner_id] = [*recent, now]
    _last[key] = now
    if len(_last) > 5000:
        for old in [k for k, t in _last.items() if now - t >= COOLDOWN]:
            del _last[old]
    return True


def reset() -> None:
    _last.clear()
    _hour.clear()

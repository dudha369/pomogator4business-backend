"""Объявление-баннер (задача 31): альтернатива рассылке — ничего не отправляется, текст
виден в главном меню бота и на Главной мини-приложения до даты «до».

Хранится в `app_flags` (ключ `announcement`), отдельной таблицы нет. Без aiogram."""

import time

from tortoise.transactions import in_transaction

from app.features.admin import flags
from app.features.admin import service as admin
from app.features.broadcast.service import BroadcastError

KEY = "announcement"
LOCALES = ("ru", "en", "uk")
MAX_LEN = 300  # в главное меню бота влезает строка; подпись экрана ≤ 1024


async def get() -> dict | None:
    raw = await flags.get(KEY)
    return raw or None


def _active(raw: dict | None, now: float) -> bool:
    if not raw or not raw.get("texts"):
        return False
    if raw.get("starts_at") and raw["starts_at"] > now:
        return False
    return not (raw.get("until") and raw["until"] <= now)


def pick(raw: dict, locale: str) -> str:
    texts = raw["texts"]
    return texts.get(locale) or texts.get("ru") or next(iter(texts.values()))


async def current(locale: str, *, now: float | None = None) -> dict | None:
    """Действующее объявление на языке пользователя: {id, text} или None."""
    raw = await get()
    if not _active(raw, time.time() if now is None else now):
        return None
    return {"id": raw["id"], "text": pick(raw, locale)}


async def set_announcement(
    actor: int,
    texts: dict[str, str],
    *,
    until: int | None,
    starts_at: int | None = None,
) -> None:
    await admin.authorize(actor, "broadcast")
    clean = {k: v.strip() for k, v in texts.items() if k in LOCALES and v and v.strip()}
    if "ru" not in clean:
        raise BroadcastError("bad_request", "ru_required")
    if any(len(v) > MAX_LEN for v in clean.values()):
        raise BroadcastError("bad_request", "too_long")
    now = int(time.time())
    if until is not None and until <= now:
        raise BroadcastError("bad_request", "past")
    async with in_transaction():
        await flags.put(
            KEY,
            {"id": now, "texts": clean, "until": until, "starts_at": starts_at},
            actor,
        )
        await admin.audit(actor, "announcement_set", until=until, starts_at=starts_at)


async def clear(actor: int) -> None:
    await admin.authorize(actor, "broadcast")
    async with in_transaction():
        await flags.drop(KEY)
        await admin.audit(actor, "announcement_clear")

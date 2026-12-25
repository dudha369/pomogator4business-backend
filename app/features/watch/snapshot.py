"""Сравнение снимков профиля. Чистые функции, без БД и библиотек Telegram.

Ключа нет в снимке — значение неизвестно (источник не ответил): старое сохраняется и не
считается удалённым. `None` — поле пустое."""

# поля, значения которых у Bot API и MTProto несравнимы
SOURCE_SPECIFIC = (
    "photo",
    "name_color",
    "name_emoji",
    "profile_color",
    "profile_emoji",
)
SIMPLE = (
    "name",
    "username",
    "bio",
    "birthday",
    "channel",
    "collections",
    *SOURCE_SPECIFIC,
)


def diff(old: dict | None, new: dict) -> list[dict]:
    """Изменения `old` → `new`. Без старого снимка (первая проверка) — пусто."""
    if not old:
        return []
    same_source = old.get("source") == new.get("source")
    changes = [
        {"field": key, "old": old[key], "new": new[key]}
        for key in SIMPLE
        if key in old
        and key in new
        and old[key] != new[key]
        and (same_source or key not in SOURCE_SPECIFIC)
    ]
    changes += _items(old, new, "gifts", "gift_total", "gift")
    changes += _items(old, new, "music", "music_total", "music")
    return changes


def _items(old: dict, new: dict, key: str, total_key: str, name: str) -> list[dict]:
    """Подарки и музыка: {ключ: название}. «Убрано» считаем только по полному списку:
    на первой странице старое просто вытесняется новым."""
    if key not in old or key not in new:
        return []
    before, after = old[key], new[key]
    added = [title for k, title in after.items() if k not in before]
    complete = new.get(total_key, len(after)) <= len(after)
    removed = [t for k, t in before.items() if k not in after] if complete else []
    out = []
    if added:
        out.append({"field": f"{name}_added", "old": None, "new": added})
    if removed:
        out.append({"field": f"{name}_removed", "old": removed, "new": None})
    return out


def merge(old: dict | None, new: dict) -> dict:
    old = dict(old or {})
    if old.get("source") != new.get("source"):
        for key in SOURCE_SPECIFIC:
            old.pop(key, None)
    return {**old, **new}

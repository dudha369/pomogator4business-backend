"""Сравнение снимков профиля. Чистые функции, без БД и библиотек Telegram.

Ключа нет в снимке — значение неизвестно (источник не ответил): старое сохраняется и не
считается удалённым. `None` — поле пустое."""

from difflib import SequenceMatcher

# поля, значения которых у Bot API и MTProto несравнимы
SOURCE_SPECIFIC = (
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


def put(items: dict, key: str, value) -> None:
    """Два одинаковых подарка в одну секунду не должны склеиться в один."""
    unique, n = key, 1
    while unique in items:
        n += 1
        unique = f"{key}#{n}"
    items[unique] = value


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
    changes += _music_order(old, new)
    changes += _photos(old, new)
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


MAX_SEEN = 2000
FRESH_MARGIN = 120  # запас на расхождение часов и длительность проверки


def mark_gifts(old: dict | None, new: dict, since: int | None) -> None:
    """Откуда взялся «добавленный» подарок: new — только что получен, old — получен
    раньше и лишь сейчас открыт в профиле, returned — уже видели, снова показан.
    Заодно ведёт список виденных ключей в `new["seen"]`."""
    if "gifts" not in new:
        return
    old = old or {}
    before = old.get("gifts", {})
    seen = dict.fromkeys([*old.get("seen", []), *before])
    for key, item in new["gifts"].items():
        if key in before:
            continue
        date = item.get("date")
        if key in seen:
            item["origin"] = "returned"
        elif since and date and date < since - FRESH_MARGIN:
            item["origin"] = "old"
        else:
            item["origin"] = "new"
    new["seen"] = list({**seen, **dict.fromkeys(new["gifts"])})[-MAX_SEEN:]


def _music_order(old: dict, new: dict) -> list[dict]:
    """Только переехавшие треки (добавление и удаление порядок общих не меняют):
    название, откуда и куда; `keys` нужны, чтобы приложить их аудио."""
    before, after = old.get("music", {}), new.get("music", {})
    was = [k for k in before if k in after]
    now = [k for k in after if k in before]
    if was == now:
        return []
    blocks = SequenceMatcher(None, was, now, autojunk=False).get_matching_blocks()
    stayed = {k for b in blocks for k in was[b.a : b.a + b.size]}
    keys = [k for k in now if k not in stayed]
    old_at = {k: n for n, k in enumerate(before, 1)}
    new_at = {k: n for n, k in enumerate(after, 1)}
    moved = [{"title": after[k], "from": old_at[k], "to": new_at[k]} for k in keys]
    return [{"field": "music_order", "old": None, "new": moved, "keys": keys}]


def _photos(old: dict, new: dict) -> list[dict]:
    """Фото профиля: добавленные, удалённые (или скрытые), смена основного, скрытие всех.
    Значения — `file_id`, чтобы фото можно было прислать."""
    if "photos" not in old or "photos" not in new:
        return []
    before, after = old["photos"], new["photos"]
    if before and not after:
        key, main = next(iter(before.items()))
        return [{"field": "photo_hidden", "old": [main], "new": None, "keys": [key]}]
    changes = _items(old, new, "photos", "photo_total", "photo")
    main = next(iter(after), None)
    if before and main in before and main != next(iter(before)):
        changes.append({"field": "photo_main", "old": None, "new": [after[main]]})
    ids = {file_id: key for key, file_id in {**before, **after}.items()}
    for change in changes:  # по этим id лежат сохранённые копии
        change["keys"] = [ids[f] for f in change["new"] or change["old"]]
    return changes


def merge(old: dict | None, new: dict) -> dict:
    old = dict(old or {})
    if old.get("source") != new.get("source"):
        for key in SOURCE_SPECIFIC:
            old.pop(key, None)
    return {**old, **new}

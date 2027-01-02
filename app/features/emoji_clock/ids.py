"""custom_emoji_id минут по стилям: лежат в коде (`emoji_ids.json`), не в БД.

Файл читается один раз на процесс; пишет его только `scripts/clock_sync.py`, новые id
начинают действовать после деплоя. Формат стиля: `packs` (имена паков по порядку) и `ids`
(1440 строк, индекс = час*60+минута)."""

import functools
import json
import os
from pathlib import Path

from app.features.emoji_clock.style import all_time_keys

PATH = Path(__file__).with_name("emoji_ids.json")
NOTE = "minute index = hour*60+minute; ids are strings (ids exceed 2^53)"
_MINUTES = len(all_time_keys())


def _validate(style: str, entry: dict) -> None:
    ids = entry["ids"]
    if len(ids) != _MINUTES or not all(isinstance(i, str) and i.isdigit() for i in ids):
        raise ValueError(f"{PATH.name}: у стиля {style} должно быть {_MINUTES} id")


@functools.cache
def load() -> dict[str, dict]:
    """{стиль: {packs, ids}}. Битый файл роняет запуск, а не молча гасит часы."""
    styles = json.loads(PATH.read_text(encoding="utf-8"))["styles"]
    for style, entry in styles.items():
        _validate(style, entry)
    return styles


def emoji_id(style: str, time_key: str) -> str | None:
    entry = load().get(style)
    return entry["ids"][int(time_key[:2]) * 60 + int(time_key[3:5])] if entry else None


def emojis_at(time_key: str) -> dict[str, str]:
    """{стиль: id} на минуту time_key: живое превью в мини-приложении."""
    return {style: emoji_id(style, time_key) for style in load()}


def pack_counts() -> dict[str, int]:
    return {style: len(entry["packs"]) for style, entry in load().items()}


# --- запись: интерфейс `db` для sync.runner ---------------------------------


async def get_clock_packs(style: str) -> list[dict]:
    names = load().get(style, {}).get("packs", [])
    return [{"pack_name": name, "completed": True} for name in names]


def _dump(styles: dict) -> str:
    """Стиль на строку списка: в diff видно, какой стиль пересобрали."""
    body = ",\n".join(
        f'    {json.dumps(style)}: {{\n      "packs": {json.dumps(e["packs"])},\n'
        f'      "ids": {json.dumps(e["ids"])}\n    }}'
        for style, e in sorted(styles.items())
    )
    return (
        f'{{\n  "version": 1,\n  "note": {json.dumps(NOTE)},\n'
        f'  "styles": {{\n{body}\n  }}\n}}\n'
    )


async def swap_clock_style(style: str, packs: list, emoji: list) -> None:
    """packs — [(индекс, имя, число)], emoji — [(time_key, индекс пака, id)] на все
    минуты. Пишет атомарно: прерванный скрипт не оставляет полфайла."""
    by_key = {time_key: str(custom_id) for time_key, _, custom_id in emoji}
    entry = {
        "packs": [name for _, name, _ in sorted(packs)],
        "ids": [by_key.get(key, "") for key in all_time_keys()],
    }
    _validate(style, entry)
    styles = {**load(), style: entry}
    tmp = PATH.with_suffix(".tmp")
    tmp.write_text(_dump(styles), encoding="utf-8", newline="\n")
    os.replace(tmp, PATH)
    load.cache_clear()

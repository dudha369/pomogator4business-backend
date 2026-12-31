"""Картинки подарков, которые Bot API не отдал вместе с профилем человека.

Юзербот знает id документа стикера; по нему наш бот получает свой `file_id`
(`getCustomEmojiStickers`), а для обычных подарков есть ещё каталог."""

import logging

logger = logging.getLogger("bot.watch.gift_media")

PARTS = (None, "model", "symbol")  # где в подарке лежат стикеры


def _holders(item: dict):
    gift = (item.get("media") or {}).get("gift") or {}
    for part in PARTS:
        holder = gift if part is None else gift.get(part)
        if holder and "doc" in (holder.get("sticker") or {}):
            yield holder


async def _by_document(bot, ids: list[str]) -> dict:
    found = {}
    for start in range(0, len(ids), 200):  # лимит метода
        chunk = ids[start : start + 200]
        for sticker in await bot.get_custom_emoji_stickers(custom_emoji_ids=chunk):
            data = sticker.model_dump(mode="json", exclude_none=True)
            data.pop("thumbnail", None)
            found[sticker.custom_emoji_id] = data
    return found


async def _from_catalog(bot, items: dict) -> None:
    missing = {
        key: item
        for key, item in items.items()
        if item.get("kind") != "unique"
        and item.get("media")
        and not item["media"]["gift"].get("sticker", {}).get("file_id")
    }
    if not missing:
        return
    catalog = {g.id: g for g in (await bot.get_available_gifts()).gifts}
    for key, item in missing.items():
        if gift := catalog.get(key.split(":")[0]):
            item["media"] = {"gift": gift.model_dump(mode="json", exclude_none=True)}


async def fill(bot, items: dict) -> None:
    """`items` — подарки из снимка профиля; меняются на месте."""
    holders = [h for item in items.values() for h in _holders(item)]
    try:
        ids = list(dict.fromkeys(h["sticker"]["doc"] for h in holders))
        stickers = await _by_document(bot, ids) if ids else {}
        for holder in holders:
            if found := stickers.get(holder["sticker"]["doc"]):
                holder["sticker"] = found
    except Exception as exc:
        logger.warning("Стикеры подарков не получены (%s)", type(exc).__name__)
    try:
        await _from_catalog(bot, items)
    except Exception as exc:
        logger.warning("Каталог подарков не получен (%s)", type(exc).__name__)
    left = sum(1 for h in holders if "file_id" not in h["sticker"])
    if left:
        logger.warning("Подарки без картинки: %s", left)

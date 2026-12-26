"""Что добавить к изменениям перед сохранением и отправкой: картинки, файлы, пометки."""

import logging

from app.features.watch import bot_source, snapshot

logger = logging.getLogger("bot.watch.enrich")


async def _photo(bot, user_id: int, old: dict, new: dict) -> None:
    """Держим в снимке `photo_media`, чтобы при смене показать и прежнее фото."""
    if "photo" not in new:
        return
    if new["photo"] is None:
        new["photo_media"] = None
    elif old.get("photo") != new["photo"] or not old.get("photo_media"):
        try:
            new["photo_media"] = await bot_source.photo_file_id(bot, user_id)
        except Exception as exc:
            logger.info("Фото %s не получено (%s)", user_id, bot_source.describe(exc))


async def apply(bot, user_id, old, new: dict, changes: list, since) -> None:
    old = old or {}
    snapshot.mark_gifts(old, new, since)
    await _photo(bot, user_id, old, new)
    for change in changes:
        field = change["field"]
        if field == "photo":
            change["media_old"] = old.get("photo_media")
            change["media_new"] = new.get("photo_media")
        elif field in ("music_added", "music_removed"):
            now, was = new, old
            if field == "music_removed":
                now, was = old, new
            files = now.get("music_media", {})
            change["media"] = [
                files.get(key)
                for key in now.get("music", {})
                if key not in was.get("music", {})
            ]

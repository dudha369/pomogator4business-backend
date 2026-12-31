"""Копии аватарок наблюдаемых: снимаются, пока `file_id` ещё действует."""

import logging

from app.features.watch import queries

logger = logging.getLogger("bot.watch.photos")

KEEP = 10  # сколько первых фото профиля копируем


async def remember(bot, owner_id: int, user_id: int, thumbs: dict) -> None:
    """`thumbs` — {unique_id: file_id миниатюры}. Сбой не мешает проверке профиля."""
    if not thumbs:
        return
    have = await queries.photo_ids(owner_id, user_id)
    for unique_id, file_id in list(thumbs.items())[:KEEP]:
        if unique_id in have:
            continue
        try:
            file = await bot.get_file(file_id)
            data = (await bot.download_file(file.file_path)).read()
            await queries.save_photo(owner_id, user_id, unique_id, data)
        except Exception as exc:
            logger.warning("Копия аватарки не сохранена (%s)", type(exc).__name__)


async def load(owner_id: int, user_id: int, unique_id: str) -> bytes | None:
    return await queries.photo(owner_id, user_id, unique_id)

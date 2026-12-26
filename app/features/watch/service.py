"""Добавление человека под наблюдение (без aiogram: `bot` передаётся аргументом)."""

import logging

from app.features.watch import access, bot_source, queries, wake

logger = logging.getLogger("bot.watch.service")


async def add_person(bot, owner_id: int, user_id: int) -> str:
    """ok | exists | self | limit | not_visible. Добавить можно того, чей профиль бот видит."""
    if user_id == owner_id:
        return "self"
    taken = await queries.watched_ids(owner_id)
    if user_id in taken:
        return "exists"
    limit = await access.people_limit(owner_id)
    if limit is not None and len(taken) >= limit:
        return "limit"
    try:
        chat = await bot.get_chat(user_id)
    except Exception as exc:
        logger.info("Человек %s боту не виден (%s)", user_id, bot_source.describe(exc))
        return "not_visible"
    if chat.type != "private":
        return "not_visible"
    await queries.add(owner_id, user_id)
    wake.nudge()
    return "ok"

"""Добавление человека под наблюдение (без aiogram: `bot` передаётся аргументом)."""

import logging

from app.features.userbot.errors import FloodWait
from app.features.userbot.manager import manager
from app.features.watch import access, bot_source, queries, wake

logger = logging.getLogger("bot.watch.service")


async def add_person(bot, owner_id: int, user_id: int, peer: dict | None = None) -> str:
    """ok | exists | self | limit | not_visible. Добавить можно того, чей профиль видит
    бот, либо того, кого нашёл юзербот (`peer` — ответ `resolve_user`)."""
    if user_id == owner_id:
        return "self"
    taken = await queries.watched_ids(owner_id)
    if user_id in taken:
        return "exists"
    limit = await access.people_limit(owner_id)
    if limit is not None and len(taken) >= limit:
        return "limit"
    if peer:
        await queries.add(owner_id, user_id)
        await queries.save_peer(owner_id, user_id, _initial_state(peer))
        wake.nudge()
        return "ok"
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


def _initial_state(peer: dict) -> dict:
    """`access_hash` нужен, чтобы юзербот нашёл человека и после перезапуска."""
    state = {
        "source": "userbot",
        "username": peer["username"],
        "peer": {"access_hash": peer["access_hash"], "username": peer["username"]},
    }
    if peer["name"] and not peer["contact"]:
        state["name"] = peer["name"]
    return state


async def add_by_username(bot, owner_id: int, username: str) -> tuple[str, int | None]:
    """Результат `add_person` или need_userbot | not_found | busy, и id человека."""
    client = manager.client(owner_id)
    if client is None:
        return "need_userbot", None
    try:
        peer = await client.resolve_user(username)
    except FloodWait:
        return "busy", None
    except Exception as exc:
        logger.warning("Поиск по username не удался (%s)", type(exc).__name__)
        return "not_found", None
    if peer is None:
        return "not_found", None
    return await add_person(bot, owner_id, peer["id"], peer), peer["id"]

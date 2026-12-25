"""Цикл проверок: по одному человеку за раз, с паузами (лимиты Telegram не опубликованы).

Источник — юзербот, если его клиент работает в этом процессе, иначе Bot API."""

import asyncio
import contextlib
import logging
import time

from app.features.userbot.errors import FloodWait
from app.features.userbot.manager import manager
from app.features.watch import access, bot_source, notices, queries, snapshot, wake
from config import settings

logger = logging.getLogger("bot.watch")

IDLE = 600  # страховка: изменение из другого процесса
_userbot_paused_until = 0.0


async def fetch_profile(bot, owner_id: int, user_id: int) -> dict:
    global _userbot_paused_until
    client = manager.client(owner_id)
    if client is not None and time.monotonic() >= _userbot_paused_until:
        try:
            return await client.fetch_profile(user_id)
        except FloodWait as exc:
            _userbot_paused_until = time.monotonic() + exc.seconds
            logger.warning("Юзербот: пауза %sс по требованию Telegram", exc.seconds)
        except Exception as exc:
            logger.info("Профиль через юзербота не получен (%s)", type(exc).__name__)
    return await bot_source.fetch(bot, user_id)


async def check_person(bot, row: dict) -> None:
    owner_id, user_id = row["owner_id"], row["user_id"]
    if not await access.allowed(owner_id):
        return
    if not await access.within_limit(owner_id, user_id):
        return
    person = await queries.person(owner_id, user_id)
    if person is None:
        return
    old = person["state"]
    new = await fetch_profile(bot, owner_id, user_id)
    changes = snapshot.diff(old, new)
    state = snapshot.merge(old, new)
    now = int(time.time())
    if not await queries.save_state(person["id"], owner_id, state, now):
        return  # не зашифровалось: не уведомляем о том, что не запомнили
    if changes:
        await queries.add_changes(owner_id, user_id, changes, now)
        await notices.send_changes(bot, owner_id, user_id, state, changes)
    await check_stories(bot, owner_id, user_id)


async def check_stories(bot, owner_id: int, user_id: int) -> None:
    """Новые истории человека. Отметка о просмотре не отправляется."""
    client = manager.client(owner_id)
    person = await queries.person(owner_id, user_id)
    if client is None or person is None or not person["stories"]:
        return
    if not await access.allowed(owner_id, "userbot_stories"):
        return
    if not await access.within_limit(owner_id, user_id):
        return
    for story in sorted(await client.peer_stories(user_id), key=lambda s: s.id):
        if not await queries.claim_story(person["id"], story.id):
            continue
        data = None
        if not story.protected and story.size <= settings.USERBOT_MEDIA_MAX_BYTES:
            try:
                data = await asyncio.wait_for(
                    story.download(), settings.USERBOT_MEDIA_TIMEOUT
                )
            except Exception as exc:
                logger.warning("История не скачана (%s)", type(exc).__name__)
        await notices.send_story(
            bot, owner_id, user_id, person["state"] or {}, story, data
        )


async def run_once(bot, now: int | None = None) -> float:
    """Проверяет одного, если пора. Возвращает, сколько спать до следующего шага."""
    now = int(time.time()) if now is None else now
    row = await queries.next_due()
    if row is None:
        return IDLE
    if row["next_check_at"] > now:
        return min(row["next_check_at"] - now, IDLE)
    interval = settings.WATCH_INTERVAL_HOURS * 3600
    if await queries.claim(row["id"], row["next_check_at"], now + interval):
        try:
            await check_person(bot, row)
        except Exception as exc:
            logger.warning("Проверка профиля не удалась (%s)", type(exc).__name__)
    return settings.WATCH_SPACING_SECONDS


async def run_watch_loop(bot) -> None:
    wake.reset()
    while True:
        try:
            delay = await run_once(bot)
        except Exception:
            logger.exception("Цикл проверки профилей упал")
            delay = IDLE
        if delay <= settings.WATCH_SPACING_SECONDS:
            await asyncio.sleep(delay)  # пауза между запросами не прерывается
            continue
        wake.event().clear()
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(wake.event().wait(), timeout=delay)

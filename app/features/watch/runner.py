"""Цикл проверок: по одному человеку за раз, с паузами (лимиты Telegram не опубликованы).

Источник — юзербот, если его клиент работает в этом процессе, иначе Bot API.
Интервал зависит от тарифа владельца; после ошибки повтор быстрее обычного."""

import asyncio
import contextlib
import logging
import time

from aiogram.exceptions import TelegramRetryAfter
from tortoise.exceptions import DBConnectionError

from app.features.userbot.errors import FloodWait
from app.features.userbot.manager import manager
from app.features.watch import (
    access,
    bot_source,
    enrich,
    notices,
    photos,
    queries,
    snapshot,
    wake,
)
from app.platform.tasks import spawn
from config import settings

logger = logging.getLogger("bot.watch")

IDLE = 600  # страховка: изменение из другого процесса
MANUAL_COOLDOWN = 15  # «Проверить сейчас» не чаще
DB_RETRY, DB_ALERT_AFTER = 60, 3
_userbot_paused_until = 0.0
_lock = asyncio.Lock()  # цикл и «Проверить сейчас» не проверяют одновременно


def retry_delay(interval: int, fails: int) -> int:
    """Первые три сбоя — быстрые повторы (1, 5, 25 мин, но не реже интервала),
    дальше не чаще раза в 15 минут."""
    if fails <= 3:
        return min(interval, 60 * 5 ** (fails - 1))
    return max(interval, 900)


async def fetch_profile(
    bot, owner_id: int, user_id: int, peer: dict | None = None
) -> dict:
    global _userbot_paused_until
    client = manager.client(owner_id)
    if client is not None and time.monotonic() >= _userbot_paused_until:
        try:
            extra = {"peer": peer} if peer else {}
            profile = await client.fetch_profile(user_id, **extra)
            await bot_source.add_gift_media(bot, user_id, profile)
            await bot_source.add_bot_parts(bot, user_id, profile)
            await bot_source.add_bot_name(bot, user_id, profile)
            return profile
        except FloodWait as exc:
            _userbot_paused_until = time.monotonic() + exc.seconds
            logger.warning("Юзербот: пауза %sс по требованию Telegram", exc.seconds)
        except Exception as exc:
            logger.info("Профиль через юзербота не получен (%s)", type(exc).__name__)
    return await bot_source.fetch(bot, user_id)


async def check_person(bot, row: dict) -> tuple | None:
    """Проверка без отправки. Возвращает аргументы уведомления, если есть о чём."""
    owner_id, user_id = row["owner_id"], row["user_id"]
    if not await access.allowed(owner_id):
        return None
    if not await access.within_limit(owner_id, user_id):
        return None
    person = await queries.person(owner_id, user_id)
    if person is None or person["paused"]:
        return None
    old = person["state"]
    new = await fetch_profile(bot, owner_id, user_id, (old or {}).get("peer"))
    thumbs = new.pop("photo_thumbs", {})
    await photos.remember(bot, owner_id, user_id, thumbs)
    missed = new.pop("missed", [])
    changes = snapshot.diff(old, new)
    enrich.apply(old, new, changes, person["checked_at"])
    state = snapshot.merge(old, new)
    now = int(time.time())
    saved = await queries.save_check(
        person["id"], owner_id, state, now, new["source"], missed
    )
    if not saved:
        return None  # не зашифровалось: не уведомляем о том, что не запомнили
    if changes:
        await queries.add_changes(owner_id, user_id, changes, now)
    return owner_id, user_id, state, changes


async def notify(bot, owner_id: int, user_id: int, state: dict, changes: list):
    """Уведомления и истории — вне общей блокировки: отрисовка подарка бывает долгой."""
    try:
        if changes:
            await notices.send_changes(bot, owner_id, user_id, state, changes)
    except Exception as exc:
        logger.warning(
            "Уведомление о профиле %s не отправлено (%s)",
            user_id,
            bot_source.describe(exc),
        )
    try:
        await check_stories(bot, owner_id, user_id)
    except Exception as exc:
        logger.warning("Истории %s не получены (%s)", user_id, type(exc).__name__)


async def check_stories(bot, owner_id: int, user_id: int) -> None:
    """Новые истории человека. Отметка о просмотре не отправляется."""
    client = manager.client(owner_id)
    if client is None:
        return
    person = await queries.person(owner_id, user_id)
    if person is None or person["paused"] or not person["stories"]:
        return
    if not await access.allowed(owner_id, "userbot_stories"):
        return
    if not await access.within_limit(owner_id, user_id):
        return
    extra = {}
    if peer := (person["state"] or {}).get("peer"):
        extra["peer"] = peer
    stories = await client.peer_stories(user_id, **extra)
    for story in sorted(stories, key=lambda s: s.id):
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


async def attempt(
    bot, row: dict, interval: int, *, background: bool = False
) -> int | None:
    """Проверка с учётом сбоев. Возвращает паузу, если Telegram потребовал ждать."""
    now = int(time.time())
    try:
        async with _lock:
            found = await check_person(bot, row)
        if found and background:  # кнопка не ждёт отрисовку карточек
            spawn(notify(bot, *found), name="watch_notify")
        elif found:
            await notify(bot, *found)
    except TelegramRetryAfter as exc:
        await queries.record_failure(
            row["id"],
            now,
            bot_source.describe(exc),
            row["fails"],
            now + max(interval, exc.retry_after),
        )
        logger.warning("Наблюдение: Telegram просит подождать %sс", exc.retry_after)
        return exc.retry_after
    except Exception as exc:
        fails = row["fails"] + 1
        error = bot_source.describe(exc)
        await queries.record_failure(
            row["id"], now, error, fails, now + retry_delay(interval, fails)
        )
        logger.warning(
            "Проверка профиля %s не удалась, сбой #%s (%s)",
            row["user_id"],
            fails,
            error,
        )
    return None


async def check_now(bot, owner_id: int, user_id: int) -> str:
    """Проверка по кнопке: ok | failed | cooldown | denied | missing."""
    row = await queries.row(owner_id, user_id)
    if row is None:
        return "missing"
    if not await access.allowed(owner_id) or not await access.within_limit(
        owner_id, user_id
    ):
        return "denied"
    now = int(time.time())
    if row["attempted_at"] and now - row["attempted_at"] < MANUAL_COOLDOWN:
        return "cooldown"
    interval = await access.interval(owner_id)
    if not await queries.claim(row["id"], row["next_check_at"], now + interval):
        return "cooldown"  # цикл взял этого человека прямо сейчас
    await attempt(bot, row, interval, background=True)
    fresh = await queries.row(owner_id, user_id)
    return "failed" if fresh and fresh["fails"] else "ok"


async def run_once(bot, now: int | None = None) -> float:
    """Проверяет одного, если пора. Возвращает, сколько спать до следующего шага."""
    now = int(time.time()) if now is None else now
    row = await queries.next_due()
    if row is None:
        return IDLE
    if row["next_check_at"] > now:
        return min(row["next_check_at"] - now, IDLE)
    interval = await access.interval(row["owner_id"])
    claimed = await queries.claim(row["id"], row["next_check_at"], now + interval)
    if claimed and (pause := await attempt(bot, row, interval)):
        return -pause  # отрицательное: пауза, которую будильник не прерывает
    return settings.WATCH_SPACING_SECONDS


async def run_watch_loop(bot) -> None:
    wake.reset()
    db_fails = 0
    while True:
        try:
            delay = await run_once(bot)
            db_fails = 0
        except (OSError, DBConnectionError) as exc:  # TimeoutError тоже OSError
            db_fails += 1
            delay = DB_RETRY
            if db_fails == DB_ALERT_AFTER:
                logger.exception("Наблюдение: база недоступна несколько раз подряд")
            else:
                logger.warning(
                    "Наблюдение: база недоступна (%s), повтор через %sс",
                    type(exc).__name__,
                    DB_RETRY,
                )
        except Exception:
            logger.exception("Цикл проверки профилей упал")
            delay = IDLE
        if delay < 0 or delay <= settings.WATCH_SPACING_SECONDS:
            await asyncio.sleep(abs(delay))  # пауза между запросами не прерывается
            continue
        wake.event().clear()
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(wake.event().wait(), timeout=delay)

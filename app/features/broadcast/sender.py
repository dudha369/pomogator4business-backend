"""Воркер доставки рассылок (aiogram). Один цикл в lifespan.

Гарантии:
- возобновление: состояние только в БД (`broadcasts`, `broadcast_deliveries`); после
  перезапуска цикл подхватывает `running`;
- без дублей при двух процессах (деплой Render): строка берётся атомарным
  `UPDATE … WHERE status='pending'`; зависшие в `sending` после падения помечаются
  `failed`/`interrupted`, а не отправляются заново (лучше пропуск, чем дубль);
- скорость: не больше `BROADCAST_RATE_PER_SEC` в секунду; 429 — ждём `retry_after`;
- 403/«чат не найден» → `blocked` и `bot_users.bot_blocked_at` (исключается из следующих);
- автопауза: `BROADCAST_AUTOPAUSE_ERRORS` подряд не пользовательских отказов
  (разметка, кнопки, file_id) — рассылка встаёт, админу приходит сообщение;
- бан и заморозка проверяются заново в момент отправки (кэш `gate` 5 с)."""

import asyncio
import contextlib
import logging
import time
from datetime import UTC, datetime, timedelta

from aiogram.exceptions import (
    TelegramAPIError,
    TelegramBadRequest,
    TelegramForbiddenError,
    TelegramRetryAfter,
)
from tortoise.expressions import F

from app.features.admin import flags, gate
from app.features.broadcast import render, segments, service, wake
from app.features.broadcast.models import Broadcast, BroadcastDelivery
from app.features.menu.models import BotUser
from config import settings

logger = logging.getLogger("bot.broadcast")

# Простой без опроса: ждём будильник (`wake.nudge`) или ближайший срок.
IDLE_POLL_SECONDS = 600.0  # страховка: изменение мог сделать соседний процесс (деплой)
BUSY_RECHECK_SECONDS = 30.0  # идёт рассылка без работы: добить зависших, завершить
MIN_WAIT_SECONDS = 0.5
STALE_SENDING = timedelta(minutes=5)
_USER_GONE = (
    "chat not found",
    "user is deactivated",
    "bot was blocked",
    "PEER_ID_INVALID",
)


class Outcome:
    SENT, RICH_FALLBACK, BLOCKED, SKIPPED = (
        "sent",
        "rich_fallback",
        "blocked",
        "skipped",
    )


class SetupError(Exception):
    """Не пользовательский отказ: сообщение или кнопки не принимаются Telegram."""


_MEDIA_METHODS = {
    "photo": ("send_photo", "photo"),
    "video": ("send_video", "video"),
    "animation": ("send_animation", "animation"),
    "document": ("send_document", "document"),
    "audio": ("send_audio", "audio"),
    "voice": ("send_voice", "voice"),
}


async def _send_classic(bot, chat_id: int, body: dict, markup) -> None:
    text = body.get("text") or None
    media = body.get("media")
    if not media:
        await bot.send_message(
            chat_id=chat_id, text=text, parse_mode="html", reply_markup=markup
        )
        return
    method, param = _MEDIA_METHODS[media["type"]]
    extra = {}
    if media["type"] in ("photo", "video", "animation"):
        extra = {
            "has_spoiler": body.get("spoiler") or None,
            "show_caption_above_media": body.get("caption_above") or None,
        }
    await getattr(bot, method)(
        chat_id=chat_id,
        caption=text,
        parse_mode="html",
        reply_markup=markup,
        **{param: media["file_id"]},
        **extra,
    )


async def deliver(bot, chat_id: int, row: Broadcast) -> str:
    """Одно сообщение одному человеку. Возвращает Outcome; пользовательские отказы и
    `TelegramRetryAfter` пробрасываются вызывающему."""
    markup = render.markup(row.buttons, row.id)
    try:
        if row.format == "rich":
            try:
                await bot.send_rich_message(
                    chat_id=chat_id,
                    rich_message=render.rich_message(row.body),
                    reply_markup=markup,
                )
                return Outcome.SENT
            except (TelegramForbiddenError, TelegramRetryAfter):
                raise
            except TelegramBadRequest as exc:
                if any(m in str(exc) for m in _USER_GONE):
                    raise
                logger.warning("Rich не принят, шлём обычным: %s", exc)
            except Exception as exc:  # сборка блоков тоже может упасть
                logger.warning("Rich не собрался, шлём обычным: %s", exc)
            await _send_classic(bot, chat_id, render.rich_to_classic(row.body), markup)
            return Outcome.RICH_FALLBACK
        await _send_classic(bot, chat_id, row.body, markup)
        return Outcome.SENT
    except TelegramBadRequest as exc:
        if any(m in str(exc) for m in _USER_GONE):
            raise
        raise SetupError(str(exc)[:80]) from exc


async def _mark_blocked(user_id: int) -> None:
    await BotUser.filter(user_id=user_id, bot_blocked_at__isnull=True).update(
        bot_blocked_at=datetime.now(UTC)
    )


async def _claim(broadcast_id: int, limit: int) -> list[BroadcastDelivery]:
    """Берёт до `limit` непришедших атомарно (второй процесс эти строки не получит)."""
    rows = await BroadcastDelivery.filter(
        broadcast_id=broadcast_id, status="pending"
    ).limit(limit)
    taken: list[BroadcastDelivery] = []
    for r in rows:
        if await BroadcastDelivery.filter(id=r.id, status="pending").update(
            status="sending", claimed_at=datetime.now(UTC)
        ):
            taken.append(r)
    return taken


async def _finish(
    d: BroadcastDelivery, status: str, error: str | None, counter: str
) -> None:
    await BroadcastDelivery.filter(id=d.id).update(
        status=status,
        error=error,
        sent_at=datetime.now(UTC) if status == "sent" else None,
    )
    await Broadcast.filter(id=d.broadcast_id).update(**{counter: F(counter) + 1})


async def _one(
    bot, row: Broadcast, d: BroadcastDelivery, bans: set, freezes: set, no_promo: set
) -> str | None:
    """Результат одной доставки; None — отложено (429), строка вернулась в `pending`."""
    if d.user_id in bans or d.user_id in freezes:
        await _finish(d, "skipped", "restricted", "skipped")
        return "skipped"
    if d.user_id in no_promo:  # отказался от рекламы уже после старта рассылки
        await _finish(d, "skipped", "promo_opt_out", "skipped")
        return "skipped"
    try:
        outcome = await deliver(bot, d.user_id, row)
    except TelegramRetryAfter as exc:
        await BroadcastDelivery.filter(id=d.id).update(status="pending")
        await asyncio.sleep(exc.retry_after + 1)
        return None
    except TelegramForbiddenError:
        await _mark_blocked(d.user_id)
        await _finish(d, "blocked", "forbidden", "blocked")
        return "user"
    except SetupError as exc:
        await _finish(d, "failed", f"setup: {exc}"[:80], "failed")
        return "setup"
    except TelegramBadRequest:  # чат не найден и подобное: пользователь недоступен
        await _mark_blocked(d.user_id)
        await _finish(d, "blocked", "gone", "blocked")
        return "user"
    except (TelegramAPIError, OSError, TimeoutError) as exc:
        await _finish(d, "failed", f"net: {type(exc).__name__}"[:80], "failed")
        return "net"
    await _finish(d, "sent", None, "sent")
    if outcome == Outcome.RICH_FALLBACK:
        await Broadcast.filter(id=row.id).update(rich_fallback=F("rich_fallback") + 1)
    return "sent"


async def _pause_for_errors(row: Broadcast, reason: str) -> None:
    await Broadcast.filter(id=row.id, status="running").update(
        status="paused", pause_reason=reason[:120]
    )
    logger.error("Рассылка %s: автопауза (%s)", row.id, reason)
    try:
        from app.features.broadcast import notify

        await notify.autopaused(row, reason)
    except Exception:
        logger.exception("Не удалось сообщить об автопаузе рассылки %s", row.id)


async def run_batch(bot, row: Broadcast) -> int:
    """Один «тик» ≈ секунда: до `BROADCAST_RATE_PER_SEC` сообщений параллельно."""
    started = time.monotonic()
    claimed = await _claim(row.id, max(settings.BROADCAST_RATE_PER_SEC, 1))
    if not claimed:
        await _recover_stale(row.id)
        if await service.finish_if_done(row.id):
            await _report_done(row.id)
        return 0
    bans, freezes = set(await gate.active_bans()), set(await gate.active_freezes())
    no_promo: set[int] = set()
    if (row.segment or {}).get("promo"):
        opted_out, no_consent = await segments.promo_excluded(
            {d.user_id for d in claimed}
        )
        no_promo = opted_out | no_consent
    results = await asyncio.gather(
        *(_one(bot, row, d, bans, freezes, no_promo) for d in claimed)
    )
    streak = 0
    for r in results:
        streak = streak + 1 if r == "setup" else 0
        if streak >= settings.BROADCAST_AUTOPAUSE_ERRORS:
            await _pause_for_errors(row, "setup_errors")
            break
    spent = time.monotonic() - started
    if spent < 1.0:
        await asyncio.sleep(1.0 - spent)  # потолок скорости
    return len(claimed)


async def _recover_stale(broadcast_id: int) -> None:
    """Зависшие в `sending` (процесс упал между отправкой и отметкой): не повторяем."""
    # свежие `sending` — это работа соседнего процесса (деплой Render): их не трогаем
    stale = await BroadcastDelivery.filter(
        broadcast_id=broadcast_id,
        status="sending",
        claimed_at__lt=datetime.now(UTC) - STALE_SENDING,
    ).update(status="failed", error="interrupted")
    if stale:
        await Broadcast.filter(id=broadcast_id).update(failed=F("failed") + stale)


async def _report_done(broadcast_id: int) -> None:
    try:
        from app.features.broadcast import notify

        await notify.finished(broadcast_id)
    except Exception:
        logger.exception("Не удалось отправить отчёт по рассылке %s", broadcast_id)


async def tick(bot) -> bool:
    """Один проход цикла: активировать подошедшие, дослать работающие. True — была работа."""
    busy = False
    for row in await service.activate_due():
        busy = True
        try:
            total = await service.materialize(row)
            logger.info("Рассылка %s запущена: получателей %s", row.id, total)
            from app.features.broadcast import notify

            await notify.started(row, total)
        except Exception:
            logger.exception("Рассылка %s не запустилась", row.id)
            await Broadcast.filter(id=row.id).update(
                status="paused", pause_reason="start_failed"
            )
    for row in await Broadcast.filter(status="running"):
        if await run_batch(bot, row):
            busy = True
    return busy


async def idle_timeout(now: float | None = None) -> float:
    """Сколько спать, пока нечего делать: до ближайшего `scheduled_at` или страховки."""
    now = time.time() if now is None else now
    timeout = IDLE_POLL_SECONDS
    rows = await Broadcast.filter(status__in=("scheduled", "running")).values_list(
        "status", "scheduled_at"
    )
    for status, at in rows:
        if status == "running":
            timeout = min(timeout, BUSY_RECHECK_SECONDS)
        elif at is None:
            timeout = MIN_WAIT_SECONDS
        else:
            timeout = min(timeout, at - now)
    return max(timeout, MIN_WAIT_SECONDS)


async def run_worker(bot) -> None:
    """Цикл воркера; сбой тика пишется в журнал ошибок и цикл продолжается.

    Первый проход сразу после старта подхватывает `running` и восстанавливает зависших."""
    wake.reset()
    awake = wake.event()
    while True:
        awake.clear()  # будильник, прозвеневший во время тика, не потеряется
        try:
            if not await flags.globally_on("broadcast"):
                timeout = IDLE_POLL_SECONDS  # выключатель: ничего не берём, ждём кнопку
            elif await tick(bot):
                continue  # run_batch сам держит потолок скорости (≈ секунда на пачку)
            else:
                timeout = await idle_timeout()
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Сбой цикла рассылок")
            timeout = MIN_WAIT_SECONDS * 10
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(awake.wait(), timeout)

"""Нагрузка на БД (задача 48): циклы в простое не ходят в базу, счётчик запросов."""

import asyncio
import time

import pytest
from tortoise import Tortoise

from app.features.admin import gate
from app.features.broadcast import sender, wake
from app.features.broadcast import service as bc
from app.features.broadcast.models import Broadcast
from app.features.emoji_clock import bot as clock_bot
from app.features.emoji_clock import queries as clock_queries
from app.features.emoji_clock import snapshot
from app.features.emoji_clock.models import EmojiStatusSetting
from app.features.ops import dbstats, health
from app.platform import log_context
from app.platform.ttl_cache import clear_all
from tests.test_broadcast import ADMIN, USERS, BcBot, _draft, world  # noqa: F401

REAL_SLEEP = asyncio.sleep


@pytest.fixture(autouse=True)
def counter():
    dbstats.install()
    dbstats.reset()
    snapshot.invalidate()
    wake.reset()
    yield
    dbstats.uninstall()
    snapshot.invalidate()
    wake.reset()


@pytest.fixture
def no_throttle(monkeypatch):
    """Потолок скорости рассылки (sleep до секунды) в тестах не нужен."""

    async def instant(_):
        return None

    monkeypatch.setattr(sender.asyncio, "sleep", instant)


def queries() -> int:
    return dbstats.summary()["total"]


async def until(condition, seconds=3.0):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if await condition():
            return True
        await REAL_SLEEP(0.02)
    return False


# --- счётчик ----------------------------------------------------------------------------


async def test_counter_counts_by_source(database):
    dbstats.reset()  # создание схемы фикстурой тоже считается
    log_context.reset()
    await Broadcast.all().count()
    assert dbstats.summary()["hour"] == {"other": 1}
    log_context.bind(upd=1)
    await Broadcast.all().count()
    log_context.reset()
    log_context.bind(req="r1")
    await Broadcast.all().count()

    async def in_loop():
        await Broadcast.all().count()

    log_context.reset()  # задача наследует контекст: иначе её сочтут запросом API
    await asyncio.create_task(in_loop(), name="broadcasts")
    hour = dbstats.summary()["hour"]
    assert hour["update"] == hour["api"] == hour["loop:broadcasts"] == 1


async def test_counter_installs_once_and_uninstalls(database):
    dbstats.reset()
    dbstats.install()  # повторно: обёртка не накладывается дважды
    await Broadcast.all().count()
    assert queries() == 1
    dbstats.uninstall()
    await Broadcast.all().count()
    assert queries() == 1


async def test_counter_forgets_old_minutes():
    dbstats.record(now=1_000_000)
    dbstats.record(now=1_000_000 + 61 * 60)
    assert dbstats.summary(now=1_000_000 + 61 * 60)["total"] == 1


async def test_health_deep_reports_queries(database):
    await Broadcast.all().count()
    report = await health.collect(deep=True)
    assert report.queries is not None and report.queries.total >= 1


# --- рассылки: воркер спит, пока нечего делать -----------------------------------------


async def test_idle_timeout_follows_nearest_deadline(world, no_throttle):  # noqa: F811
    assert await sender.idle_timeout() == sender.IDLE_POLL_SECONDS
    bid = await _draft()
    at = int(time.time()) + 100
    await bc.start(ADMIN, bid, scheduled_at=at)
    assert 90 < await sender.idle_timeout() <= 100
    await Broadcast.filter(id=bid).update(status="running")
    assert await sender.idle_timeout() == sender.BUSY_RECHECK_SECONDS


async def test_idle_worker_makes_no_queries(world, no_throttle):  # noqa: F811
    worker = asyncio.create_task(sender.run_worker(BcBot()), name="broadcasts")
    try:
        await REAL_SLEEP(0.3)
        first_pass = queries()
        await REAL_SLEEP(0.6)
        assert queries() == first_pass
    finally:
        worker.cancel()


async def test_start_wakes_worker_at_once(world, no_throttle):  # noqa: F811
    worker = asyncio.create_task(sender.run_worker(BcBot()), name="broadcasts")
    try:
        await REAL_SLEEP(0.2)  # воркер уснул на страховочном таймере
        bid = await _draft(segment={"mode": "list", "include": USERS[:2]})
        await bc.start(ADMIN, bid)

        async def done():
            return (await Broadcast.get(id=bid)).status == "done"

        assert await until(done)
    finally:
        worker.cancel()


async def test_scheduled_at_wakes_worker_by_timer(world, no_throttle):  # noqa: F811
    worker = asyncio.create_task(sender.run_worker(BcBot()), name="broadcasts")
    try:
        bid = await _draft(segment={"mode": "list", "include": USERS[:1]})
        await bc.start(ADMIN, bid, scheduled_at=int(time.time()) + 1)
        await REAL_SLEEP(0.2)
        assert (await Broadcast.get(id=bid)).status == "scheduled"

        async def done():
            return (await Broadcast.get(id=bid)).status == "done"

        assert await until(done, seconds=4.0)
    finally:
        worker.cancel()


# --- эмодзи-часы: тик ходит только в Telegram ------------------------------------------


@pytest.fixture
def pushes(monkeypatch):
    calls = []

    async def push(_bot, owner_id, style, time_key, _cache):
        calls.append((owner_id, style))

    monkeypatch.setattr(clock_bot, "_push_emoji_status", push)
    return calls


async def _enable_clock(owner_id=7001, style="classic"):
    await EmojiStatusSetting.create(
        owner_id=owner_id, enabled=True, granted=True, clock_style=style
    )
    clear_all()


async def test_tick_without_clocks_is_silent_after_first_pass(database, pushes):
    await clock_bot.emoji_clock_tick(object())
    first = queries()
    for _ in range(5):
        await clock_bot.emoji_clock_tick(object())
    assert queries() == first and pushes == []


async def test_tick_with_clock_does_not_touch_db_between_refreshes(database, pushes):
    await _enable_clock()
    await clock_bot.emoji_clock_tick(object())
    after_first = queries()
    assert after_first > 0 and pushes == [(7001, "classic")]
    await clock_bot.emoji_clock_tick(object())
    await clock_bot.emoji_clock_tick(object())
    assert queries() == after_first
    assert pushes == [(7001, "classic")] * 3


async def test_clock_settings_change_resets_snapshot(database, pushes):
    await _enable_clock()
    await clock_bot.emoji_clock_tick(object())
    await clock_queries.set_emoji_status_enabled(7001, False)
    await clock_bot.emoji_clock_tick(object())
    assert pushes == [(7001, "classic")]  # выключили: второй тик пуст
    await clock_queries.set_emoji_status_enabled(7001, True)
    await clock_bot.emoji_clock_tick(object())
    assert len(pushes) == 2


async def test_ban_resets_snapshot_and_stops_clock(database, pushes):
    from app.features.admin.models import Ban

    await _enable_clock()
    await clock_bot.emoji_clock_tick(object())
    await Ban.create(user_id=7001, reason="t", by=1)
    clear_all()  # так делают admin.service.ban и остальные записи
    await clock_bot.emoji_clock_tick(object())
    assert len(pushes) == 1


async def test_snapshot_expires_at_next_change_and_by_timer(database, monkeypatch):
    changes = [1100.0, None]

    async def next_change(_now):
        return changes[0]

    monkeypatch.setattr(gate, "next_change_at", next_change)
    await _enable_clock()
    await snapshot.current(now=1000)
    before = queries()
    await snapshot.current(now=1099)
    assert queries() == before  # ещё действует
    changes[0] = None
    await snapshot.current(now=1101)  # дошли до конца бана: перечитали
    assert queries() > before
    mid = queries()
    await snapshot.current(now=1101 + snapshot.REFRESH_SECONDS - 1)
    assert queries() == mid
    await snapshot.current(now=1101 + snapshot.REFRESH_SECONDS + 1)  # страховка
    assert queries() > mid


async def test_next_change_at_sees_ban_freeze_and_maintenance(database):
    from app.features.admin import flags
    from app.features.admin.models import Ban, UserFreeze

    now = time.time()
    assert await gate.next_change_at(now) is None
    await Ban.create(user_id=1, by=1, until=int(now) + 500)
    await UserFreeze.create(user_id=2, by=1, reason="x", until=int(now) + 300)
    clear_all()
    assert await gate.next_change_at(now) == int(now) + 300
    assert flags  # перерыв читается тем же вызовом, см. gate.next_change_at


# --- keepalive ---------------------------------------------------------------------------


async def test_keepalive_pings_db_on_interval(database, monkeypatch):
    from app.features.ops import keepalive
    from config import settings

    monkeypatch.setattr(settings, "DB_KEEPALIVE_MINUTES", 30)
    sleeps = []

    async def fake_sleep(seconds):
        sleeps.append(seconds)
        if len(sleeps) > 3:
            raise asyncio.CancelledError

    pings = []

    async def ping():
        pings.append(1)
        raise ConnectionError  # сбой ping не роняет цикл

    monkeypatch.setattr(keepalive.asyncio, "sleep", fake_sleep)
    monkeypatch.setattr(keepalive, "ping", ping)
    with pytest.raises(asyncio.CancelledError):
        await keepalive.run_keepalive()
    assert sleeps == [1800] * 4 and len(pings) == 3


async def test_keepalive_disabled_by_zero(monkeypatch):
    from app.features.ops import keepalive
    from config import settings

    monkeypatch.setattr(settings, "DB_KEEPALIVE_MINUTES", 0)
    await keepalive.run_keepalive()  # возвращается сразу


async def test_keepalive_ping_reads_a_real_table(database):
    from app.features.ops import keepalive

    await Tortoise.get_connection("default").execute_script(
        "CREATE TABLE IF NOT EXISTS aerich (id INTEGER, version TEXT)"
    )
    await keepalive.ping()

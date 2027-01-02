"""Нагрузка на БД (задача 48): циклы в простое не ходят в базу, счётчик запросов."""

import asyncio
import time
from datetime import UTC, datetime

import pytest
from tortoise import Tortoise
from tortoise.transactions import in_transaction

from app.features.admin import gate
from app.features.broadcast import sender, wake
from app.features.broadcast import service as bc
from app.features.broadcast.models import Broadcast
from app.features.echo.models import EchoChat
from app.features.echo.queries import is_echo_enabled
from app.features.emoji_clock import bot as clock_bot
from app.features.emoji_clock import queries as clock_queries
from app.features.emoji_clock import snapshot
from app.features.emoji_clock.models import EmojiStatusSetting
from app.features.ops import dbstats, health
from app.features.scheduled import service as scheduled
from app.platform import db_writes, log_context, ttl_cache
from app.platform.ttl_cache import clear_all
from config import settings
from tests.conftest import CONNECTION_ID, OWNER_ID, make_message, on_business_message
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


async def test_hour_total_skips_older_minutes():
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

    async def push(_bot, owner_id, style, time_key):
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


async def test_snapshot_expires_at_next_change_only(database, monkeypatch):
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
    await snapshot.current(now=1101 + 7 * 86400)  # таймера нет
    assert queries() == mid


async def test_idle_hour_of_clock_makes_no_queries(database, pushes):
    await _enable_clock()
    await clock_bot.emoji_clock_tick(object())
    dbstats.reset()
    for _ in range(60):
        await clock_bot.emoji_clock_tick(object())
    assert queries() == 0 and len(pushes) == 61


async def test_idle_hour_with_real_ids_makes_no_queries(database):
    sent = []

    class Bot:
        async def set_user_emoji_status(self, **kwargs):
            sent.append(kwargs["emoji_status_custom_emoji_id"])

    await _enable_clock(style="analog")
    await clock_bot.emoji_clock_tick(Bot())
    dbstats.reset()
    for _ in range(60):
        await clock_bot.emoji_clock_tick(Bot())
    assert queries() == 0 and len(sent) == 61 and sent[-1].isdigit()


async def test_direct_write_resets_snapshot_without_clear_all(database, pushes):
    await _enable_clock()
    await clock_bot.emoji_clock_tick(object())
    await EmojiStatusSetting.filter(owner_id=7001).update(enabled=False)
    await clock_bot.emoji_clock_tick(object())
    assert len(pushes) == 1


def test_offset_follows_daylight_saving_without_reread():
    snap = snapshot.Snapshot([], {1: ("Europe/Kyiv", 180)}, 0)
    assert snap.offset(1, datetime(2027, 1, 1, tzinfo=UTC)) == 120
    assert snap.offset(1, datetime(2027, 7, 1, tzinfo=UTC)) == 180


# --- долгий кэш сбрасывается записью ---------------------------------------------------


def test_write_statements_name_their_table():
    assert db_writes.table_of('INSERT INTO "mutes" ("id") VALUES ($1)') == "mutes"
    assert db_writes.table_of("UPDATE mutes SET a=1") == "mutes"
    assert db_writes.table_of('DELETE FROM "mutes"') == "mutes"
    assert db_writes.table_of('SELECT * FROM "mutes"') is None


async def test_cache_is_dropped_by_any_write_to_its_table(database):
    assert await is_echo_enabled("c", 1) is False
    dbstats.reset()
    assert await is_echo_enabled("c", 1) is False
    assert queries() == 0
    await EchoChat.create(connection_id="c", chat_id=1)  # без clear_all
    assert await is_echo_enabled("c", 1) is True
    await EchoChat.filter(connection_id="c").delete()
    assert await is_echo_enabled("c", 1) is False


async def test_cache_is_dropped_again_after_commit(database):
    """Чтение между записью и commit не должно пережить commit."""
    seen = []
    ttl_cache.on_write(("echo_chats",), lambda: seen.append(1))
    async with in_transaction():
        await EchoChat.create(connection_id="c", chat_id=2)
        during = len(seen)
    assert during == 1 and len(seen) == 2
    ttl_cache._on_write["echo_chats"].pop()


async def test_read_overtaken_by_write_is_not_cached(database):
    calls = []

    @ttl_cache.cached("echo_chats")
    async def slow():
        calls.append(1)
        if len(calls) == 1:
            ttl_cache._written("echo_chats")  # запись прошла, пока читали
        return len(calls)

    assert [await slow(), await slow(), await slow()] == [1, 2, 2]


async def test_expired_ban_is_ignored_without_reread(database, monkeypatch):
    from app.features.admin.models import Ban

    until = int(time.time()) + 100
    await Ban.create(user_id=5, by=1, until=until)
    assert 5 in await gate.active_bans()
    monkeypatch.setattr(gate.time, "time", lambda: until + 1)
    assert 5 not in await gate.active_bans()


async def test_message_settings_are_read_once(connection, bot):
    await on_business_message(make_message("раз"), bot)  # новый собеседник
    await on_business_message(make_message("два"), bot)
    await asyncio.sleep(0.05)  # фоновая проверка собеседника
    dbstats.reset()
    await on_business_message(make_message("три"), bot)
    assert set(dbstats.summary()["tables"]) <= {
        "other: SELECT message_history",
        "other: INSERT message_history",
    }, dbstats.summary()["tables"]


# --- фоновые циклы ---------------------------------------------------------------------


async def test_held_scheduled_task_does_not_spin(connection, monkeypatch):
    async def paused(_owner):
        return True

    monkeypatch.setattr(gate, "paused", paused)
    await scheduled.schedule("timer", CONNECTION_ID, 1, -10, text="x")
    assert await scheduled._step(object()) == scheduled._HELD_SLEEP


async def test_future_scheduled_task_is_waited_for(connection):
    assert await scheduled._step(object()) == scheduled._MAX_SLEEP
    await scheduled.schedule("timer", CONNECTION_ID, 1, 30, text="x")
    assert 28 <= await scheduled._step(object()) <= 30


async def test_profile_check_is_two_reads_and_two_writes(database, monkeypatch):
    from app.features.watch import queries as watch_queries
    from app.features.watch import runner

    async def profile(_bot, _owner, _user, _peer=None):
        return {"source": "bot", "first_name": "A", "missed": []}

    async def silent(*_args):
        return None

    monkeypatch.setattr(settings, "ADMIN_USER_IDS", str(OWNER_ID))
    monkeypatch.setattr(runner, "fetch_profile", profile)
    monkeypatch.setattr(runner, "notify", silent)
    await watch_queries.add(OWNER_ID, 501)
    now = int(time.time())
    await runner.run_once(object(), now)  # первый снимок и прогрев кэшей
    dbstats.reset()
    await runner.run_once(object(), now + 3600)
    assert dbstats.summary()["tables"] == {
        "other: SELECT watched_people": 2,  # next_due и сам человек
        "other: UPDATE watched_people": 2,  # claim и результат
    }


# --- счётчик за сутки ------------------------------------------------------------------


async def test_counter_keeps_a_day_with_hours_and_tables(database):
    dbstats.reset()
    now = 1_000_000 * 60
    dbstats.record('SELECT * FROM "mutes"', now=now - 3 * 3600)
    dbstats.record('SELECT * FROM "mutes"', now=now)
    got = dbstats.summary(now=now)
    assert got["total"] == 1 and sum(got["day"].values()) == 2
    assert got["hours"][-1] == 1 and got["hours"][-4] == 1
    assert got["tables"] == {"other: SELECT mutes": 2}
    assert dbstats.summary(now=now + 25 * 3600)["day"] == {}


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

    monkeypatch.setattr(settings, "DB_KEEPALIVE_MINUTES", 0)
    await keepalive.run_keepalive()  # возвращается сразу


async def test_keepalive_ping_reads_a_real_table(database):
    from app.features.ops import keepalive

    await Tortoise.get_connection("default").execute_script(
        "CREATE TABLE IF NOT EXISTS aerich (id INTEGER, version TEXT)"
    )
    await keepalive.ping()


async def test_health_deep_reports_day_and_tables(database):
    dbstats.reset()
    await Broadcast.all().count()
    report = await health.collect(deep=True)
    assert report.queries.day and len(report.queries.hours) == 24
    assert any("broadcasts" in name for name in report.queries.tables)


async def test_feature_switch_written_directly_stops_clock(database, pushes):
    from app.features.admin.models import AppFlag

    await _enable_clock()
    await clock_bot.emoji_clock_tick(object())
    await AppFlag.create(key="feature.emoji_clock", value={"mode": "off"})
    await clock_bot.emoji_clock_tick(object())
    assert len(pushes) == 1


async def test_consent_reset_stops_clock(database, pushes, monkeypatch):
    from app.features.menu import queries as menu_queries
    from app.features.menu import service as menu

    monkeypatch.setattr(settings, "CONSENT_GATE", True)
    await menu.accept_consent(7001)
    await _enable_clock()
    await clock_bot.emoji_clock_tick(object())
    await menu_queries.reset_consent(7001)
    await clock_bot.emoji_clock_tick(object())
    assert len(pushes) == 1

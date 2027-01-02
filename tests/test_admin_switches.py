"""Задача 49: реестр выключателей функций, снимок без БД в циклах, словарь статусов
запуска, текущая ошибка вебхука, цветные кружки."""

import asyncio
import time
from types import SimpleNamespace

import pytest
from tortoise import Tortoise

from app.features.admin import flags, gate, service
from app.features.broadcast import sender, wake
from app.features.emoji_clock import bot as clock_bot
from app.features.emoji_clock import snapshot
from app.features.emoji_clock.models import EmojiStatusSetting
from app.features.ops import dbstats, features, health, state
from app.features.ops.models import ErrorEvent
from app.features.ops.notice import View
from app.features.ops.rich import build
from app.platform import emoji, ttl_cache
from app.platform.i18n import t
from app.platform.telegram.registry import registry
from app.platform.ttl_cache import clear_all
from config import settings
from tests.conftest import OWNER_ID

pytestmark = pytest.mark.asyncio

ROOT = 1000


@pytest.fixture(autouse=True)
def root(monkeypatch):
    monkeypatch.setattr(settings, "ADMIN_USER_IDS", str(ROOT))
    snapshot.invalidate()
    wake.reset()
    yield
    snapshot.invalidate()
    wake.reset()


async def _off(name: str, mode: str = "off") -> None:
    await service.set_feature(ROOT, name, mode, "тест")


# --- реестр -----------------------------------------------------------------------------


def test_registry_is_consistent():
    from app.features.ops.sections import SECTIONS

    assert len(flags.FEATURES) == len(set(flags.FEATURES)) == 16
    assert {"emoji_clock", "broadcast", "scamcheck", "gift_notices"} <= set(
        flags.FEATURES
    )
    for spec in flags.REGISTRY:
        assert spec.icon in emoji.REGISTRY, spec.name
        assert spec.section is None or spec.section in SECTIONS, spec.name


@pytest.mark.parametrize("locale", ["ru", "en", "uk"])
def test_every_feature_and_state_has_text_in_all_languages(locale):
    for name in flags.FEATURES:
        for key in (f"ops.fn.{name}", f"adm.fn.{name}"):
            assert t(key, locale) != key, (key, locale)
    for st in features.STATES:
        assert t(f"ops.state.{st}", locale) != f"ops.state.{st}"


async def test_command_modules_map_to_features_without_duplicates():
    from app.features.limits.bot import MODULE_FEATURE

    assert MODULE_FEATURE["timer"] == "scheduled" == MODULE_FEATURE["bomb"]
    assert MODULE_FEATURE["stt"] == "stt" and MODULE_FEATURE["story"] == "story"
    assert MODULE_FEATURE["reminders"] == "reminders"
    assert MODULE_FEATURE["ttt"] == "games"
    assert set(flags.MODULE_FEATURE) <= set(registry.modules())


# --- выключатель: режимы, кэш, журнал ------------------------------------------------------


async def test_new_features_switch_with_audit_and_staff_exception(database):
    from app.features.admin.models import AdminAudit

    await _off("emoji_clock")
    assert not await gate.feature_on("emoji_clock", OWNER_ID)
    assert await gate.feature_on("emoji_clock", ROOT)  # персонал проходит
    assert await AdminAudit.filter(action="feature").count() == 1
    await service.set_feature(ROOT, "emoji_clock", "on", None)
    assert await gate.feature_on("emoji_clock", OWNER_ID)
    with pytest.raises(service.AdminError):  # причина обязательна
        await service.set_feature(ROOT, "scamcheck", "off", None)


async def test_snapshot_is_one_query_and_reset_by_write(database):
    dbstats.install()
    try:
        dbstats.reset()
        for name in flags.FEATURES:  # 14 функций — один запрос
            await flags.feature(name)
        assert dbstats.summary()["total"] == 1
        await _off("ai")
        assert (await flags.feature("ai"))["mode"] == "off"  # сброс сразу
    finally:
        dbstats.uninstall()


async def test_snapshot_expires_by_timer_for_other_process(database, monkeypatch):
    assert await flags.globally_on("broadcast")
    # запись соседнего процесса: execute_script проходит мимо `db_writes`
    await Tortoise.get_connection("default").execute_script(
        """INSERT INTO app_flags ("key", "value", "updated_by", "updated_at")
        VALUES ('feature.broadcast', '{"mode": "off"}', 1, CURRENT_TIMESTAMP)"""
    )
    assert await flags.globally_on("broadcast")  # снимок ещё живёт
    real = time.monotonic()
    monkeypatch.setattr(
        ttl_cache.time, "monotonic", lambda: real + ttl_cache.LONG_TTL + 1
    )
    assert not await flags.globally_on("broadcast")


# --- эмодзи-часы ----------------------------------------------------------------------------


@pytest.fixture
def pushes(monkeypatch):
    calls = []

    async def push(_bot, owner_id, style, time_key):
        calls.append(owner_id)

    monkeypatch.setattr(clock_bot, "_push_emoji_status", push)
    return calls


async def test_clock_stops_when_feature_off_and_returns_when_on(database, pushes):
    await EmojiStatusSetting.create(
        owner_id=7001, enabled=True, granted=True, clock_style="classic"
    )
    clear_all()
    await clock_bot.emoji_clock_tick(object())
    assert pushes == [7001]
    await _off("emoji_clock")
    await clock_bot.emoji_clock_tick(object())
    assert pushes == [7001]  # выключили: статус не обновляется
    await service.set_feature(ROOT, "emoji_clock", "on", None)
    await clock_bot.emoji_clock_tick(object())
    assert pushes == [7001, 7001]


async def test_clock_tick_with_feature_off_does_not_touch_db(database, pushes):
    await EmojiStatusSetting.create(
        owner_id=7001, enabled=True, granted=True, clock_style="classic"
    )
    await _off("emoji_clock")
    dbstats.install()
    try:
        await clock_bot.emoji_clock_tick(object())
        dbstats.reset()
        for _ in range(5):
            await clock_bot.emoji_clock_tick(object())
        assert dbstats.summary()["total"] == 0 and pushes == []
    finally:
        dbstats.uninstall()


async def test_refresh_after_style_change_respects_switch(database, pushes):
    await _off("emoji_clock")
    await clock_bot.refresh_emoji_status(object(), 7001)
    assert pushes == []


# --- рассылки -------------------------------------------------------------------------------


async def test_broadcast_worker_takes_nothing_while_off(database, monkeypatch):
    ticks = []

    async def tick(_bot):
        ticks.append(1)
        return False

    monkeypatch.setattr(sender, "tick", tick)
    await _off("broadcast")
    task = asyncio.create_task(sender.run_worker(object()))
    await asyncio.sleep(0.2)
    assert ticks == []
    await service.set_feature(ROOT, "broadcast", "on", None)  # будит воркер сразу
    await asyncio.sleep(0.2)
    task.cancel()
    assert ticks


# --- шаги конвейера и циклы ----------------------------------------------------------------


async def test_scam_step_skips_check_when_off(connection, monkeypatch):
    from commands import scam

    called = []

    async def handle(*_a):
        called.append(1)

    monkeypatch.setattr(scam, "handle_new_contact", handle)
    inc = SimpleNamespace(
        is_owner=False,
        connection={"owner_id": OWNER_ID},
        enabled=lambda _m: True,
        bot=None,
        message=None,
        chat_id=1,
    )

    async def nxt(*_a):
        return "next"

    await _off("scamcheck")
    assert await scam.new_contact_step(nxt, None, {"inc": inc}) == "next"
    assert called == []
    await service.set_feature(ROOT, "scamcheck", "on", None)
    await scam.new_contact_step(nxt, None, {"inc": inc})
    assert called == [1]


async def test_autoresponder_step_skips_when_off(connection, monkeypatch):
    from app.features.autoresponder import bot as ar

    called = []

    async def handle(*_a):
        called.append(1)

    monkeypatch.setattr(ar, "handle_incoming", handle)
    inc = SimpleNamespace(
        is_owner=False, connection={"owner_id": OWNER_ID}, bot=None, message=None
    )

    async def nxt(*_a):
        return "next"

    await _off("autoresponder")
    assert await ar.autoresponder_step(nxt, None, {"inc": inc}) == "next"
    assert called == []


@pytest.mark.parametrize(
    ("feature", "module"),
    [
        ("scheduled", "timer"),
        ("scheduled", "bomb"),
        ("stt", "stt"),
        ("story", "story"),
        ("reminders", "reminders"),
    ],
)
async def test_command_gate_follows_feature(database, feature, module):
    from app.features.limits.bot import can_use
    from app.features.limits.bot import gate as command_gate

    assert await can_use(OWNER_ID, module)
    await _off(feature)
    assert not await can_use(OWNER_ID, module)
    assert not await command_gate(OWNER_ID, module)
    assert await can_use(ROOT, module)


async def test_scheduled_loop_leaves_tasks_waiting_when_off(database, monkeypatch):
    from app.features.scheduled import service as sched

    task = {"id": 1, "connection_id": "c", "kind": "timer"}

    async def due(_now):
        return [task]

    async def owner_of(_c):
        return OWNER_ID

    claimed = []

    async def claim(_id):
        claimed.append(_id)
        return True

    monkeypatch.setattr(sched, "list_due_scheduled_tasks", due)
    monkeypatch.setattr(sched.vault, "owner_of", owner_of)
    monkeypatch.setattr(sched, "claim_scheduled_task", claim)
    await _off("scheduled")
    assert await sched.process_due(object()) == 0 and claimed == []  # задача ждёт


async def test_gift_edit_goes_to_generic_handler_when_off(connection):
    from app.features.gifts import edits

    message = SimpleNamespace(business_connection_id=connection["connection_id"])
    await _off("gift_notices")
    assert await edits.handle(object(), message, {}) is False


# --- словарь статусов ------------------------------------------------------------------------


async def test_states_use_single_vocabulary(database, monkeypatch):
    monkeypatch.setattr(settings, "AI_API_KEY", "")
    monkeypatch.setattr(settings, "TELEGRAM_API_ID", 0)
    await _off("games")
    await _off("linkscan", "list")
    got = await features.states()
    assert set(got.values()) <= set(features.STATES)
    assert got["games"] == "off" and got["linkscan"] == "staff"
    assert got["ai"] == "not_configured" and got["userbot"] == "not_configured"
    assert got["emoji_clock"] == "working"


async def test_userbot_without_sessions_says_so(database):
    spec = flags.FeatureSpec("userbot", "userbot", "userbot")
    assert await features.state_of(spec) == "no_sessions"


async def test_recent_real_error_marks_function_error_but_benign_does_not(database):
    now = int(time.time())

    async def event(fp, kind):
        await ErrorEvent.create(
            fingerprint=fp, component="scamcheck", kind=kind, place="x:1",
            first_at=now, last_at=now,
        )  # fmt: skip

    await event("a" * 40, "TelegramBadRequest|benign")
    assert (await features.states())["scamcheck"] == "working"
    await event("b" * 40, "ValueError")
    assert (await features.states())["scamcheck"] == "error"
    old = SimpleNamespace(name="scamcheck", section="scamcheck", configured=None)
    assert await features.state_of(old, now=now + 7200) == "working"  # за окном


async def test_no_database_gives_no_data_not_invented_working():
    got = await features.states(db_ok=False)
    assert set(got.values()) == {"no_data"}


async def test_startup_report_has_function_rows_and_separate_db_time(database):
    await _off("emoji_clock")
    report = await health.collect()
    text = str(build(report, View("ru", 0)))
    assert "Эмодзи-часы:</b> выключен" in text
    assert "Рассылки:</b> работает" in text
    assert "работает, " in text and " мс" in text
    assert "в норме" not in text
    assert "Юзербот:</b> не настроен" in text or "Юзербот:</b> нет сессий" in text


async def test_switched_off_feature_is_not_a_warning(database):
    await _off("games")
    report = await health.collect()
    assert all(c.status != "warn" for c in report.checks if c.name == "feature:games")


# --- вебхук: только текущее состояние ---------------------------------------------------------


def _info(age: float, pending: int, now: float):
    return SimpleNamespace(
        last_error_date=now - age,
        last_error_message="Wrong response from the webhook: 429 Too Many Requests",
        pending_update_count=pending,
    )


def test_old_webhook_error_is_not_a_problem(monkeypatch):
    now = time.time()
    monkeypatch.setattr(state, "started_at", now - 600)
    monkeypatch.setattr(state, "last_update_at", None)
    assert health.webhook_error_is_current(
        _info(100, 3, now), now=now
    )  # свежая, очередь
    assert not health.webhook_error_is_current(_info(900, 3, now), now=now)  # до старта
    assert not health.webhook_error_is_current(
        _info(100, 0, now), now=now
    )  # очередь пуста
    assert not health.webhook_error_is_current(
        _info(4000, 3, now), now=now
    )  # старше часа
    monkeypatch.setattr(state, "last_update_at", now - 10)  # после ошибки апдейт принят
    assert not health.webhook_error_is_current(_info(100, 3, now), now=now)


async def test_check_webhook_ignores_error_from_before_start(monkeypatch):
    now = time.time()
    monkeypatch.setattr(settings, "WEBHOOK_BASE_URL", "https://x.test")
    monkeypatch.setattr(state, "started_at", now - 60)
    info = _info(300, 5, now)
    info.url = settings.WEBHOOK_URL

    async def fake():
        return info

    monkeypatch.setattr(health, "_webhook_info", fake)
    check = await health._check_webhook()
    assert check.name == "webhook" and check.status == "ok"


# --- цветные кружки ---------------------------------------------------------------------------


def test_dot_falls_back_to_plain_symbol_until_pack_exists(monkeypatch):
    monkeypatch.setitem(emoji.DOT_IDS, "ok", "")
    assert emoji.dot("ok") == "🟢"
    monkeypatch.setitem(emoji.DOT_IDS, "warn", "123")
    assert emoji.dot("warn") == '<tg-emoji emoji-id="123">🟡</tg-emoji>'
    assert set(emoji.DOT_IDS) == {"ok", "warn", "fail"}


def test_dots_script_draws_three_distinct_dots():
    from scripts import build_dots_pack as pack

    images = {kind: pack.draw_dot(*vals[:3]) for kind, vals in pack.DOTS.items()}
    assert len(set(images.values())) == 3
    assert set(images) == set(emoji.DOT_IDS)

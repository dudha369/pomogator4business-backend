"""Меню.2: «Функционал», «Настройки», доступ к модулям по тарифу (plan_features)."""

import json
import time
import types
from dataclasses import replace

import pytest

from app.features.alerts.models import Alert
from app.features.limits import modules, plans, queries
from app.features.limits.bot import gate
from app.features.limits.models import PlanFeature, UsageCounter
from app.features.menu import bot as menu_bot
from app.features.menu import catalog, screens
from app.features.menu import prefs_service as prefs
from app.features.menu.screens import Ctx
from app.platform import emoji
from app.platform.emoji import strip_tags
from app.platform.i18n import LOCALES
from app.platform.telegram.registry import registry
from app.platform.ttl_cache import clear_all
from config import settings
from db.models.command_alias import add_command_alias
from db.models.connection import get_connection_by_owner, upsert_connection
from db.models.module_settings import list_disabled_modules
from db.models.user_locale import get_locale, get_timezone_name, set_locale
from tests.conftest import CONNECTION_ID, OWNER_ID, make_message, on_business_message

from .test_menu import (
    ALL_RIGHTS,
    USER,
    FakeBot,
    FakeMessage,
    callbacks,
    make_state,
    onboard,
    press,
    start,
    texts,
)

DAY = 86400


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    monkeypatch.setattr("app.features.limits.bot._module_reported", {})
    monkeypatch.setattr(menu_bot, "Message", FakeMessage)
    clear_all()


@pytest.fixture
def spy_ping(monkeypatch):
    calls = []
    cmd = registry.find("ping")

    async def handler(ctx):
        calls.append(ctx)

    monkeypatch.setattr(cmd, "handler", handler)
    return calls


# --- периоды и каталог ----------------------------------------------------------------
def test_window_start_day_week_month():
    now = int(time.mktime((2026, 11, 26, 15, 30, 0, 0, 0, 0))) - time.timezone
    assert plans.window_start("day", now) % DAY == 0
    week = plans.window_start("week", now)
    assert week % DAY == 0 and week <= now < week + 7 * DAY
    from datetime import UTC, datetime

    assert datetime.fromtimestamp(week, UTC).weekday() == 0  # понедельник
    month = plans.window_start("month", now)
    assert datetime.fromtimestamp(month, UTC).day == 1


def test_every_registry_module_has_a_group():
    """Новая команда без группы упала бы в «Прочее»: тест заставляет назначить группу."""
    assert catalog.groups().get(catalog.OTHER) is None
    known = {m for mods in catalog.GROUPS.values() for m in mods}
    assert known <= set(registry.modules())  # в группах нет несуществующих модулей


def test_with_prefix_replaces_leading_dot_only():
    text = ".dem Заголовок | Подзаголовок  ·  .qr [напр. 10m]"
    assert (
        catalog.with_prefix(text, "!")
        == "!dem Заголовок | Подзаголовок  ·  !qr [напр. 10m]"
    )


def test_titles_exist_in_all_languages():
    for module in registry.modules():
        for locale in LOCALES:
            assert catalog.title(module, locale)


# --- доступ к модулям по тарифу ----------------------------------------------------------
async def test_no_rules_means_everything_allowed(database):
    assert (await modules.use(USER, "ttt")).allowed
    assert (await modules.peek(USER, "ttt")).state is modules.State.ok


async def test_locked_module_and_min_plan(database):
    await queries.set_feature("free", "ttt", enabled=False)
    access = await modules.peek(USER, "ttt")
    assert access.state is modules.State.locked and access.min_plan == "pro"
    await queries.set_feature("pro", "ttt", enabled=False)
    assert (await modules.peek(USER, "ttt")).min_plan == "max"
    await queries.set_feature("max", "ttt", enabled=False)
    assert (await modules.peek(USER, "ttt")).min_plan is None


async def test_plan_switch_unlocks(database):
    await queries.set_feature("free", "ttt", enabled=False)
    assert not (await modules.use(USER, "ttt")).allowed
    await queries.set_plan(USER, "pro", "admin")
    assert (await modules.use(USER, "ttt")).allowed


async def test_quota_counts_per_period_and_peek_does_not_consume(database):
    await queries.set_feature("free", "ttt", quota=2, period="day")
    now = 1_800_000_000
    assert (await modules.peek(USER, "ttt", now)).used == 0
    assert (await modules.use(USER, "ttt", now)).allowed
    assert (await modules.use(USER, "ttt", now)).allowed
    denied = await modules.use(USER, "ttt", now)
    assert denied.state is modules.State.quota and (denied.quota, denied.used) == (2, 2)
    assert (await modules.peek(USER, "ttt", now)).state is modules.State.quota
    assert (await modules.use(USER, "ttt", now + DAY)).allowed  # новое окно
    assert (await modules.use(OWNER_ID, "ttt", now)).allowed  # счётчик у каждого свой


async def test_week_quota_spans_days(database):
    await queries.set_feature("free", "ttt", quota=1, period="week")
    start_of_week = plans.window_start("week", 1_800_000_000)
    assert (await modules.use(USER, "ttt", start_of_week)).allowed
    assert not (await modules.use(USER, "ttt", start_of_week + 3 * DAY)).allowed
    assert (await modules.use(USER, "ttt", start_of_week + 7 * DAY)).allowed


async def test_quota_is_atomic_under_parallel_use(database):
    import asyncio

    await queries.set_feature("free", "ttt", quota=5)
    results = await asyncio.gather(
        *(modules.use(USER, "ttt", 1_800_000_000) for _ in range(20))
    )
    assert sum(r.allowed for r in results) == 5


async def test_admin_passes_and_passive_modules_never_locked(database, monkeypatch):
    await queries.set_feature("free", "ttt", enabled=False)
    for name in ("archive", "scam"):
        await queries.set_feature("free", name, enabled=False)
    assert (await modules.use(USER, "archive")).allowed
    assert (await modules.use(USER, "scam")).allowed
    monkeypatch.setattr(settings, "ADMIN_USER_IDS", str(USER))
    clear_all()
    assert (await modules.use(USER, "ttt")).allowed
    assert not await UsageCounter.filter(
        owner_id=USER
    ).exists()  # админ счётчик не пишет


async def test_override_hook_disables_and_hides(database, monkeypatch):
    async def fake():
        return {"ttt": modules.ModuleOverride(disabled=True, hidden=True)}

    monkeypatch.setattr(modules, "overrides", fake)
    assert (await modules.peek(USER, "ttt")).state is modules.State.off
    assert (await modules.peek(USER, "chk")).allowed
    await onboard()
    await upsert_connection(
        CONNECTION_ID, USER, USER, True, rights_json=json.dumps(ALL_RIGHTS)
    )
    overview = await catalog.overview(USER)
    assert "ttt" not in [r.module for rows in overview.values() for r in rows]
    assert await catalog.card(USER, "ttt", "ru") is None


async def test_rules_roundtrip_and_delete(database):
    await queries.set_feature("pro", "echo", enabled=True, quota=3, period="month")
    assert (await queries.feature_rules())[("pro", "echo")] == {
        "enabled": True,
        "quota": 3,
        "period": "month",
    }
    assert await queries.delete_feature("pro", "echo")
    assert not await PlanFeature.all().exists()


# --- диспетчер и личка ---------------------------------------------------------------------
async def test_dispatch_blocks_locked_module_and_alerts_once(
    connection, bot, spy_ping, alerts_bot
):
    await queries.set_feature("free", "ping", enabled=False)
    for _ in range(2):
        await on_business_message(make_message(".ping", from_id=OWNER_ID), bot)
    assert spy_ping == []
    (sent,) = alerts_bot.sent  # один alert, повтор молчит
    assert "ping" in sent["text"]
    assert await Alert.filter(code="module_locked:ping").exists()


async def test_dispatch_quota_then_next_period(connection, bot, spy_ping):
    await queries.set_feature("free", "ping", quota=1)
    await on_business_message(make_message(".ping", from_id=OWNER_ID), bot)
    await on_business_message(make_message(".ping", from_id=OWNER_ID), bot)
    assert len(spy_ping) == 1


async def test_contact_cannot_burn_owner_quota(connection, bot, spy_ping):
    await queries.set_feature("free", "ping", quota=1)
    await on_business_message(make_message(".ping", from_id=7), bot)  # owner_only
    assert spy_ping == []
    assert not await UsageCounter.filter(metric="mod:ping").exists()


async def test_gate_fails_open_and_logs(database, monkeypatch, caplog):
    async def boom(*a, **k):
        raise RuntimeError("db down")

    monkeypatch.setattr(modules, "use", boom)
    assert await gate(USER, "ping") is True
    assert "Проверка доступа" in caplog.text


# --- «Функционал» --------------------------------------------------------------------------
async def connected():
    await onboard()
    await upsert_connection(
        CONNECTION_ID, USER, USER, True, rights_json=json.dumps(ALL_RIGHTS)
    )


async def test_functions_flow_groups_modules_card_and_toggle(database):
    await connected()
    message, state = await start()
    await press(message, "m:fn", state)
    assert "Функционал" in message.last["text"] and "m:fg:games" in callbacks(
        message.last["reply_markup"]
    )
    await press(message, "m:fg:games", state)
    assert "m:fm:ttt" in callbacks(message.last["reply_markup"])
    await press(message, "m:fm:ttt", state)
    assert "✅ Включён" in strip_tags(message.last["text"]) and "m:ft:ttt" in callbacks(
        message.last["reply_markup"]
    )
    call = await press(message, "m:ft:ttt", state)
    assert "ttt" in await list_disabled_modules(CONNECTION_ID)
    assert "❌ Выключен вами" in strip_tags(message.last["text"]) and call.toasts == [
        "Модуль выключен"
    ]
    await press(message, "m:ft:ttt", state)
    assert "ttt" not in await list_disabled_modules(CONNECTION_ID)
    assert not message.problems


async def test_every_screen_has_back_and_respects_limit(database):
    await connected()
    ctx = Ctx(USER, "ru", "helperbot", "Аня")
    for locale in LOCALES:
        await set_locale(USER, locale)
        ctx = replace(ctx, locale=locale)
        names = [
            "fn",
            "set",
            "set_lang",
            "set_tz",
            "set_tz_input",
            "set_prefix",
            "set_archive",
        ]
        names += [f"fg:{g}" for g in catalog.groups()]
        names += [f"fm:{m}" for m in registry.modules()]
        for name in names:
            text, markup = await screens.render(name, ctx)
            assert len(text) <= 1024, (locale, name, len(text))
            assert any(
                b.callback_data in ("m:main", "m:fn", "m:set", "m:tz")
                or (b.callback_data or "").startswith("m:fg:")
                for row in markup.inline_keyboard
                for b in row
            ), (locale, name)


async def test_card_uses_owner_prefix_aliases_and_long_text_fits(database):
    await connected()
    await upsert_connection(
        CONNECTION_ID, USER, USER, True, rights_json=json.dumps(ALL_RIGHTS)
    )
    from db.models.connection import set_prefix

    await set_prefix(CONNECTION_ID, "!")
    await add_command_alias(USER, "куб", "dice")
    text, _ = await screens.render("fm:dice", Ctx(USER, "ru", "b", "A"))
    assert "<code>!dice</code>" in text and "!куб" in text and ".dice" not in text
    text, _ = await screens.render("fm:dem", Ctx(USER, "ru", "b", "A"))
    assert "!дем" in text and "!демотиватор" in text


async def test_card_html_is_escaped(database):
    await connected()
    text, _ = await screens.render("fm:voice", Ctx(USER, "ru", "b", "A"))
    assert "&lt;helium" in text and "<helium" not in text


async def test_locked_module_in_menu_has_lock_and_no_toggle(database):
    await connected()
    await queries.set_feature("free", "ttt", enabled=False)
    ctx = Ctx(USER, "ru", "b", "A")
    text, markup = await screens.render("fg:games", ctx)
    assert any(
        b.icon_custom_emoji_id == emoji.E.lock.id
        for row in markup.inline_keyboard
        for b in row
    )
    text, markup = await screens.render("fm:ttt", ctx)
    assert "🔒" in text and "«pro»" in text and "m:ft:ttt" not in callbacks(markup)
    assert await catalog.toggle(USER, "ttt") is None


async def test_quota_info_in_card(database):
    await connected()
    await queries.set_feature("free", "ttt", quota=3, period="week")
    await modules.use(USER, "ttt")
    text, _ = await screens.render("fm:ttt", Ctx(USER, "ru", "b", "A"))
    assert "использовано 1 из 3 за неделю" in text


async def test_toggle_requires_connection_and_known_module(database):
    assert await catalog.toggle(USER, "ttt") is None
    await connected()
    assert await catalog.toggle(USER, "nonexistent") is None
    text, markup = await screens.render("fm:ttt", Ctx(USER, "ru", "b", "A"))
    assert "m:ft:ttt" in callbacks(markup)


async def test_card_without_connection_is_readonly(database):
    await onboard()
    text, markup = await screens.render("fm:ttt", Ctx(USER, "ru", "b", "A"))
    assert "Подключите бизнес-бота" in text and "m:ft:ttt" not in callbacks(markup)


async def test_card_notes_missing_optional_right(database):
    await onboard()
    rights = {**ALL_RIGHTS, "can_manage_stories": False}
    await upsert_connection(
        CONNECTION_ID, USER, USER, True, rights_json=json.dumps(rights)
    )
    text, _ = await screens.render("fm:story", Ctx(USER, "ru", "b", "A"))
    assert "управлять историями" in text
    text, _ = await screens.render("fm:ttt", Ctx(USER, "ru", "b", "A"))
    assert "Не выдано разрешение" not in text


async def test_unknown_module_or_group_falls_back_to_list(database):
    await connected()
    ctx = Ctx(USER, "ru", "b", "A")
    assert "Функционал" in (await screens.render("fm:nothing", ctx))[0]
    assert "Функционал" in (await screens.render("fg:nothing", ctx))[0]


# --- «Настройки» ------------------------------------------------------------------------
def test_parse_timezone():
    assert prefs.parse_timezone("europe/paris") == ("name", "Europe/Paris")
    assert prefs.parse_timezone("+03:00") == ("offset", 180)
    assert prefs.parse_timezone("UTC-5") == ("offset", -300)
    assert prefs.parse_timezone("GMT+5:30") == ("offset", 330)
    for bad in ("", "abc", "+15:00", "-13", "+3:75", "Mars/Base"):
        assert prefs.parse_timezone(bad) is None


async def test_settings_without_connection_hides_prefix_and_archive(database):
    await onboard()
    message, state = await start()
    await press(message, "m:set", state)
    cbs = callbacks(message.last["reply_markup"])
    assert "m:sl" in cbs and "m:tz" in cbs and "m:pf" not in cbs and "m:ar" not in cbs
    assert "после подключения бизнес-бота" in message.last["text"]


async def test_language_from_settings_returns_to_settings(database):
    await onboard()
    message, state = await start()
    await press(message, "m:sl", state)
    await press(message, "m:sl:en", state)
    assert await get_locale(USER) == "en" and "Settings" in message.last["text"]


async def test_language_command_opens_settings_language_screen(database):
    await onboard()
    await set_locale(USER, "uk")
    state = make_state()
    message = FakeMessage(USER, "/language")
    await menu_bot.cmd_language(message, state, FakeBot())
    markup = message.sent[0]["reply_markup"]
    buttons = {b.callback_data: b for row in markup.inline_keyboard for b in row}
    assert {"m:sl:ru", "m:sl:uk", "m:sl:en", "m:set"} <= set(buttons)
    assert buttons["m:sl:uk"].style == "success" and not buttons["m:sl:en"].style
    assert all(buttons[f"m:sl:{c}"].icon_custom_emoji_id for c in ("ru", "uk", "en"))

    await press(message, "m:sl:en", state)
    assert await get_locale(USER) == "en" and "Settings" in message.last["text"]


async def test_timezone_preset_and_manual_input(database):
    await onboard()
    message, state = await start()
    await press(message, "m:tz", state)
    await press(message, "m:tz:0", state)
    assert await get_timezone_name(USER) == "Europe/Kyiv" and any(
        x.startswith("Kyiv UTC+") for x in texts(message.last["reply_markup"])
    )
    await press(message, "m:tz:man", state)
    assert await state.get_state() == menu_bot.SettingsState.waiting_tz.state
    bad = FakeMessage(USER, "не пояс")
    await menu_bot.on_new_timezone(bad, state, FakeBot())
    assert "Не получилось" in bad.sent[0]["text"]
    assert await state.get_state() == menu_bot.SettingsState.waiting_tz.state
    good = FakeMessage(USER, "Asia/Tokyo")
    await menu_bot.on_new_timezone(good, state, FakeBot())
    assert (
        await get_timezone_name(USER) == "Asia/Tokyo"
        and await state.get_state() is None
    )
    assert not (bad.problems + good.problems)
    await press(message, "m:tz:99", state)  # мусорный индекс не ломает
    assert await get_timezone_name(USER) == "Asia/Tokyo"


async def test_prefix_flow(database):
    await connected()
    message, state = await start()
    await press(message, "m:pf", state)
    assert await state.get_state() == menu_bot.SettingsState.waiting_prefix.state
    bad = FakeMessage(USER, "ab")
    await menu_bot.on_new_prefix(bad, state, FakeBot())
    assert "Префикс должен быть" in bad.sent[0]["text"]
    good = FakeMessage(USER, "!")
    await menu_bot.on_new_prefix(good, state, FakeBot())
    assert (await get_connection_by_owner(USER))["prefix"] == "!"
    assert "Префикс: !" in texts(good.last["reply_markup"])
    assert await state.get_state() is None
    await press(message, "m:pf", state)
    await press(message, "m:set", state)  # «Отмена» выходит из ввода
    assert await state.get_state() is None


async def test_prefix_handlers_ignore_commands_and_non_text():
    handler = next(
        h
        for h in menu_bot.router.message.handlers
        if h.callback.__name__ == "on_new_prefix"
    )
    checks = [f.callback for f in handler.filters[1:]]  # без фильтра состояния

    def passes(text):
        msg = types.SimpleNamespace(
            text=text, chat=types.SimpleNamespace(type="private")
        )
        return all(check(msg) for check in checks)

    assert passes("!") and not passes("/start") and not passes(None)


async def test_archive_toggles_write_same_store_as_mini_app(database):
    await connected()
    message, state = await start()
    await press(message, "m:ar", state)
    before = await prefs.archive_state(USER)
    for key in ("rich", "edit_history", "own_edits", "voice_transcript"):
        await press(message, f"m:ar:{key}", state)
    after = await prefs.archive_state(USER)
    assert (
        after.rich,
        after.edit_history,
        after.own_edits,
        after.voice_transcript,
    ) == (
        not before.rich,
        not before.edit_history,
        not before.own_edits,
        not before.voice_transcript,
    )
    await press(message, "m:ar:album_style", state)
    assert (await prefs.archive_state(USER)).album_style != before.album_style
    await press(message, "m:ar:bogus", state)
    assert not message.problems


async def test_settings_command_opens_screen_and_old_settings_are_gone(database):
    await onboard()
    state = make_state()
    message = FakeMessage(USER, "/settings")
    await menu_bot.cmd_settings(message, state, FakeBot())
    assert "Настройки" in message.sent[0]["text"]
    assert "settings.current_prefix" not in LOCALES["ru"]


async def test_main_menu_has_functions_and_settings(database):
    await onboard()
    message, _ = await start()
    cbs = callbacks(message.last["reply_markup"])
    assert {"m:fn", "m:set"} <= set(cbs) and "m:lang" not in cbs
    assert "Функционал" in texts(message.last["reply_markup"])


def test_locales_complete_for_new_keys():
    keys = {
        k
        for k in LOCALES["ru"]
        if k.startswith(
            (
                "menu.fn.",
                "menu.set.",
                "menu.ar.",
                "menu.tz.",
                "menu.prefix.",
                "limits.module",
                "limits.period",
            )
        )
    }
    for locale in ("en", "uk"):
        assert keys <= set(LOCALES[locale]), keys - set(LOCALES[locale])

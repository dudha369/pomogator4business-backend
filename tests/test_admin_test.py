"""Режим тестирования администратора (задача 37): подмена тарифа, имитация, онбординг, сброс,
образцы уведомлений. Только над собой; архив, подключения, ключи и сессия юзербота целы.
"""

import inspect
import time
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
import pytest_asyncio
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.base import StorageKey
from aiogram.fsm.storage.memory import MemoryStorage
from fastapi import FastAPI

from app.features.admin import bot as admin_bot
from app.features.admin import service, test_actions, test_state, testing
from app.features.admin.models import AdminAudit, AdminTestState, AdminUser
from app.features.admin.retention import purge_test_state
from app.features.alerts.catalog import CATALOG
from app.features.alerts.models import Alert, AlertMute
from app.features.archive.models import ArchiveLog
from app.features.history.models import MessageHistory
from app.features.limits import service as limits
from app.features.limits.models import PlanFeature, UsageCounter
from app.features.menu import service as menu
from app.features.menu.models import BotUser
from app.features.menu.screens import Ctx
from app.features.menu.screens import main as menu_main
from app.platform.api import setup_routers
from app.platform.api.errors import install_error_handlers
from app.platform.emoji import strip_tags
from app.platform.i18n import LOCALES
from app.platform.telegram.registry import registry
from app.platform.ttl_cache import clear_all
from config import settings
from db.models.connection import Connection
from db.models.module_settings import DisabledModule
from db.models.user_locale import UserLocale
from tests.conftest import CONNECTION_ID, OWNER_ID, init_data_headers

pytestmark = pytest.mark.asyncio

ADMIN, SUPPORT, OTHER = OWNER_ID, 1002, 2001


@pytest_asyncio.fixture
async def world(connection, monkeypatch):
    """OWNER_ID (владелец подключения conn-1) — root; support и обычный пользователь."""
    monkeypatch.setattr(settings, "ADMIN_USER_IDS", str(ADMIN))
    monkeypatch.setattr(test_actions, "_PAUSE", 0)
    now = datetime.now(UTC)
    for uid in (ADMIN, SUPPORT, OTHER):
        await BotUser.get_or_create(
            user_id=uid, defaults={"first_seen": now, "last_seen": now}
        )
    await AdminUser.create(user_id=SUPPORT, role="support", added_by=ADMIN)
    clear_all()
    service.set_emitter(None)


@pytest_asyncio.fixture
async def api(world, monkeypatch):
    from app.features.admin import activity

    monkeypatch.setattr(activity, "due", lambda user_id: False)
    app = FastAPI()
    install_error_handlers(app)
    app.include_router(setup_routers(), prefix="/api")
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as c:
        yield c


def _bot():
    return SimpleNamespace(send_message=AsyncMock())


async def _protected() -> dict:
    """Всё, чего режим тестирования трогать не вправе: счёт строк и содержимое."""
    conn = await Connection.get(connection_id=CONNECTION_ID)
    return {
        "history": await MessageHistory.all().count(),
        "archive": await ArchiveLog.all().count(),
        "connection": (conn.is_enabled, conn.rights_json),
        "locale": [r.locale for r in await UserLocale.filter(owner_id=ADMIN)],
    }


# --- подмена тарифа ------------------------------------------------------------------------


async def test_plan_override_only_in_effective_plan(world):
    assert (await limits.plan_of(ADMIN))["plan"] == "admin"
    await testing.set_plan(ADMIN, "free", 1)
    assert (await limits.effective_plan_of(ADMIN))["source"] == "test"
    assert (await limits.effective_plan_of(ADMIN))["plan"] == "free"
    # фоновые пути видят настоящий план: очистка и capacity не тронут архив админа
    assert (await limits.plan_of(ADMIN))["plan"] == "admin"
    await testing.clear_plan(ADMIN)
    assert (await limits.effective_plan_of(ADMIN))["plan"] == "admin"


async def test_background_paths_use_real_plan():
    from pathlib import Path

    for name in ("archive/capacity.py", "archive/retention.py"):
        text = (Path("app/features") / name).read_text(encoding="utf-8")
        assert "effective_plan_of" not in text and "simulate" not in text, name


async def test_override_expires_by_time(world):
    await testing.set_plan(ADMIN, "pro", 1)
    await AdminTestState.filter(owner_id=ADMIN).update(plan_until=int(time.time()) - 1)
    clear_all()
    assert (await limits.effective_plan_of(ADMIN))["plan"] == "admin"
    assert await purge_test_state(time.time()) == 1


async def test_override_does_not_apply_to_regular_user(world):
    await AdminTestState.create(
        owner_id=OTHER, plan="max", plan_until=int(time.time()) + 99
    )
    assert (await limits.effective_plan_of(OTHER))["source"] == "free"


async def test_override_gates_modules_and_limits(world):
    module = next(n for n, cmds in registry.modules().items() if cmds)
    await PlanFeature.create(plan="free", feature=module, enabled=False)
    clear_all()
    from app.features.limits import modules

    assert (await modules.peek(ADMIN, module)).allowed
    await testing.set_plan(ADMIN, "free", 1)
    assert not (await modules.peek(ADMIN, module)).allowed
    # интерактивная проверка лимита видит подмену, пассивная — нет
    denied = await limits.check(ADMIN, "mirrors", current=5, simulate=True)
    assert isinstance(denied, limits.Denied) and denied.plan == "free"
    assert isinstance(await limits.check(ADMIN, "mirrors", current=5), limits.Allowed)
    overview = await __import__(
        "app.features.limits.overview", fromlist=["x"]
    ).overview(ADMIN)
    assert overview["test"] and not overview["is_admin"]


async def test_bad_plan_or_hours_rejected(world):
    for args in (("gold", 1), ("free", 5)):
        with pytest.raises(service.AdminError) as err:
            await testing.set_plan(ADMIN, *args)
        assert err.value.code == "bad_request"


# --- имитация -----------------------------------------------------------------------------


async def test_simulation_is_display_only(world):
    before = await _protected()
    real = await menu.business_status(ADMIN)
    await testing.set_sim(ADMIN, "business", "rights")
    assert (await menu.business_status(ADMIN)).missing
    await testing.set_sim(ADMIN, "mirror", "problem")
    assert (await menu.mirror_status(ADMIN)).state is menu.State.problem
    await testing.set_sim(ADMIN, "userbot", "off")
    assert (await menu.userbot_status(ADMIN)).state is menu.State.off
    await testing.set_sim(ADMIN, "business", "ok")  # снять одну службу
    assert await menu.business_status(ADMIN) == real
    await testing.clear_sim(ADMIN)
    assert await test_state.sim_of(ADMIN) == {}
    assert await _protected() == before


async def test_simulation_rejects_unknown_state(world):
    for args in (("business", "problem"), ("nope", "off")):
        with pytest.raises(service.AdminError):
            await testing.set_sim(ADMIN, *args)


# --- онбординг и сброс --------------------------------------------------------------------


async def test_onboarding_reset_keeps_language_and_analytics(world):
    await UserLocale.update_or_create(
        owner_id=ADMIN, defaults={"locale": "en", "language_chosen": True}
    )
    await BotUser.filter(user_id=ADMIN).update(
        consent_version=1,
        consent_at=datetime.now(UTC),
        source="src1",
        start_arg="src_src1",
    )
    before = await _protected()
    await testing.reset_onboarding(ADMIN)
    row = await UserLocale.get(owner_id=ADMIN)
    user = await BotUser.get(user_id=ADMIN)
    assert row.language_chosen is False and row.locale == "en"
    assert user.consent_version is None and user.source == "src1"
    assert await menu.next_step(ADMIN) == "lang"
    assert await _protected() == before


async def test_reset_touches_only_own_test_rows(world):
    await UsageCounter.create(owner_id=ADMIN, metric="m", period_start=1, value=3)
    await UsageCounter.create(owner_id=OTHER, metric="m", period_start=1, value=3)
    await Alert.create(
        owner_id=ADMIN,
        code="ai_no_key",
        kind="state",
        created_at=1,
        last_at=1,
        notified_at=1,
    )
    await Alert.create(
        owner_id=OTHER,
        code="ai_no_key",
        kind="state",
        created_at=1,
        last_at=1,
        notified_at=1,
    )
    await AlertMute.create(owner_id=ADMIN, code="x")
    await DisabledModule.create(connection_id=CONNECTION_ID, module="dice")
    await DisabledModule.create(connection_id="foreign", module="dice")
    await testing.set_plan(ADMIN, "free", 1)
    before = await _protected()

    preview = await testing.reset_preview(ADMIN)
    assert preview == {"counters": 1, "alerts": 2, "modules": 1}
    done = await test_actions.reset_data(ADMIN)
    assert done == preview

    assert await UsageCounter.filter(owner_id=OTHER).count() == 1
    assert await Alert.filter(owner_id=OTHER).count() == 1
    assert await DisabledModule.filter(connection_id="foreign").count() == 1
    assert await test_state.snapshot(ADMIN) == {
        "plan": None,
        "plan_until": None,
        "sim": {},
    }
    assert await _protected() == before


# --- права и журнал -----------------------------------------------------------------------


async def test_support_and_regular_user_cannot_use_it(world):
    with pytest.raises(service.AdminError):
        await testing.set_plan(SUPPORT, "free", 1)
    with pytest.raises(service.AdminError):
        await testing.reset_preview(OTHER)
    assert await AdminTestState.all().count() == 0


async def test_every_action_is_audited_on_self(world):
    await testing.set_plan(ADMIN, "pro", 6)
    await testing.clear_plan(ADMIN)
    await testing.set_sim(ADMIN, "mirror", "off")
    await testing.clear_sim(ADMIN)
    await testing.reset_onboarding(ADMIN)
    await test_actions.reset_data(ADMIN)
    await test_actions.send_samples(_bot(), ADMIN, "ai_no_key")
    rows = await AdminAudit.filter(actor_id=ADMIN, action__startswith="test_")
    assert {r.action for r in rows} == {
        "test_plan_set", "test_plan_clear", "test_sim_set", "test_sim_clear",
        "test_onboarding_reset", "test_reset", "test_notify",
    }  # fmt: skip
    assert all(r.target_id == ADMIN for r in rows)


def test_service_has_no_target_parameter():
    """Режим «войти как пользователь» невозможен по построению: цели в сигнатурах нет."""
    for name, fn in inspect.getmembers(testing, inspect.iscoroutinefunction):
        if fn.__module__ != testing.__name__:
            continue
        params = list(inspect.signature(fn).parameters)
        assert params[0] == "actor", name
        assert not {"target", "user_id", "owner_id"} & set(params), name


async def test_rest_routes_have_no_target(world):
    app = FastAPI()
    app.include_router(setup_routers(), prefix="/api")
    spec = app.openapi()
    paths = {
        p: ops for p, ops in spec["paths"].items() if p.startswith("/api/admin/test")
    }
    assert paths
    for path, ops in paths.items():
        assert "{" not in path, path
        for op in ops.values():
            extra = [  # только заголовки авторизации: id цели взять неоткуда
                x["name"]
                for x in op.get("parameters", [])
                if x["name"] not in ("X-Telegram-Init-Data", "authorization")
            ]
            assert not extra, path
            body = op.get("requestBody", {}).get("content", {}).get("application/json")
            if body:
                ref = body["schema"]["$ref"].rsplit("/", 1)[-1]
                props = spec["components"]["schemas"][ref]["properties"]
                assert not {"user_id", "target", "owner_id", "id"} & set(props), path


# --- REST ---------------------------------------------------------------------------------


async def test_rest_flow_and_permissions(api):
    admin, other, support = (init_data_headers(u) for u in (ADMIN, OTHER, SUPPORT))
    assert (await api.get("/api/admin/test", headers=other)).status_code == 404
    assert (await api.get("/api/admin/test", headers=support)).status_code == 403
    r = await api.put(
        "/api/admin/test/plan", json={"plan": "free", "hours": 1}, headers=admin
    )
    assert r.status_code == 200 and r.json()["plan"] == "free"
    r = await api.put(
        "/api/admin/test/sim",
        json={"service": "mirror", "state": "problem"},
        headers=admin,
    )
    assert r.json()["sim"] == {"mirror": "problem"}
    assert (
        await api.put(
            "/api/admin/test/plan", json={"plan": "gold", "hours": 1}, headers=admin
        )
    ).status_code == 422
    # опасное без confirm — отказ
    assert (
        await api.post("/api/admin/test/reset", json={}, headers=admin)
    ).status_code == 400
    r = await api.post("/api/admin/test/reset", json={"confirm": True}, headers=admin)
    assert r.status_code == 200
    assert (await api.get("/api/admin/test", headers=admin)).json()["plan"] is None
    me = (await api.get("/api/admin/me", headers=admin)).json()
    assert "test" in me["permissions"]


# --- образцы уведомлений ------------------------------------------------------------------


async def test_samples_render_for_every_code_and_language():
    for code in CATALOG:
        for locale in LOCALES:
            text, _ = test_actions.sample_text(code, locale)
            assert "{" not in text and "}" not in text, (code, locale)
            assert "ТЕСТ" in text or "TEST" in text


async def test_samples_write_nothing_and_have_safe_buttons(world):
    bot = _bot()
    sent, failed = await test_actions.send_samples(bot, ADMIN)
    assert (sent, failed) == (len(CATALOG), 0)
    assert await Alert.all().count() == 0
    for call in bot.send_message.await_args_list:
        data = [
            b.callback_data
            for row in call.kwargs["reply_markup"].inline_keyboard
            for b in row
        ]
        assert all(d in ("m:plan:new", "adm:t:x") for d in data)


async def test_unknown_sample_code_rejected(world):
    with pytest.raises(service.AdminError):
        await test_actions.send_samples(_bot(), ADMIN, "nope")


# --- бот ----------------------------------------------------------------------------------


def _cq(user_id, data):
    message = SimpleNamespace(
        edit_text=AsyncMock(), answer=AsyncMock(), delete=AsyncMock()
    )
    return SimpleNamespace(
        from_user=SimpleNamespace(id=user_id),
        data=data,
        message=message,
        answer=AsyncMock(),
        bot=_bot(),
    )


def _fsm(user_id):
    return FSMContext(MemoryStorage(), StorageKey(1, user_id, user_id))


async def test_bot_reset_needs_second_press(world):
    await UsageCounter.create(owner_id=ADMIN, metric="m", period_start=1, value=1)
    state = _fsm(ADMIN)
    cq = _cq(ADMIN, "adm:t:r")
    await admin_bot.on_button(cq, state)
    assert await UsageCounter.filter(owner_id=ADMIN).count() == 1  # ещё не сброшено
    _, kwargs = cq.message.edit_text.await_args
    token = kwargs["reply_markup"].inline_keyboard[0][0].callback_data.split(":")[-1]
    await admin_bot.on_button(_cq(ADMIN, f"adm:ok:{token}"), state)
    assert await UsageCounter.filter(owner_id=ADMIN).count() == 0


async def test_bot_support_is_denied(world):
    cq = _cq(SUPPORT, "adm:t:p:free:1")
    await admin_bot.on_button(cq, _fsm(SUPPORT))
    assert await AdminTestState.all().count() == 0
    assert cq.answer.await_args.kwargs.get("show_alert")


async def test_bot_plan_and_samples(world):
    state = _fsm(ADMIN)
    await admin_bot.on_button(_cq(ADMIN, "adm:t:p:pro:6"), state)
    assert (await test_state.plan_override(ADMIN))[0] == "pro"
    cq = _cq(ADMIN, "adm:t:n")
    await admin_bot.on_button(cq, state)
    assert cq.bot.send_message.await_count == len(CATALOG)


async def test_menu_banner_and_caption_limit(world):
    ctx = Ctx(owner_id=ADMIN, locale="ru", username="bot", first_name="A")
    text, _ = await menu_main(ctx)
    assert "🧪" not in text
    await testing.set_plan(ADMIN, "free", 1)
    await testing.set_sim(ADMIN, "mirror", "off")
    text, _ = await menu_main(ctx)
    assert strip_tags(text).startswith("🧪 Тест: тариф free, имитация состояний")
    assert len(strip_tags(text)) <= 1024


async def test_bot_home_and_picker_screens(world):
    state = _fsm(ADMIN)
    for data, needle in (
        ("adm:t", "Режим тестирования"),
        ("adm:t:s", "Что имитировать"),
    ):
        cq = _cq(ADMIN, data)
        await admin_bot.on_button(cq, state)
        assert needle in cq.message.edit_text.await_args.args[0], data
    main = _cq(ADMIN, "adm:main")
    await admin_bot.on_button(main, state)
    flat = [
        b.callback_data
        for row in main.message.edit_text.await_args.kwargs[
            "reply_markup"
        ].inline_keyboard
        for b in row
    ]
    assert "adm:t" in flat  # кнопка «Тест» есть у root и admin
    main = _cq(SUPPORT, "adm:main")
    await admin_bot.on_button(main, _fsm(SUPPORT))
    flat = [
        b.callback_data
        for row in main.message.edit_text.await_args.kwargs[
            "reply_markup"
        ].inline_keyboard
        for b in row
    ]
    assert "adm:t" not in flat


def test_test_mode_texts_complete_in_all_languages():
    keys = {k for k in LOCALES["ru"] if k.startswith(("adm.test.", "menu.test."))}
    assert keys
    for locale in ("en", "uk"):
        assert keys <= set(LOCALES[locale]), locale
    for name, states in test_state.SIM_STATES.items():
        for state in states:
            assert f"adm.test.sim.{name}.{state}" in keys

"""Админ-панель (задача 29): роли, баны, перерыв, режим доступа, kill-switch, шлюз бота, REST,
панель в боте, активность. Содержимое переписок панель не читает (тест слоёв)."""

import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
import pytest_asyncio
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.base import StorageKey
from aiogram.fsm.storage.memory import MemoryStorage
from fastapi import FastAPI

from app.features.admin import (
    activity,
    flags,
    gate,
    pending,
    roles,
    screens,
    service,
    users,
)
from app.features.admin import (
    bot as admin_bot,
)
from app.features.admin.middleware import AccessMiddleware, maintenance_gate
from app.features.admin.models import (
    AdminAudit,
    AdminUser,
    Ban,
    UserDaily,
)
from app.features.admin.retention import (
    purge_audit,
    purge_daily,
    sync_expired_bans,
)
from app.features.limits import service as limits_service
from app.features.menu.models import BotUser
from app.features.ops.notice import View
from app.platform.api import setup_routers
from app.platform.api.errors import install_error_handlers
from config import settings
from tests.conftest import CONNECTION_ID, OWNER_ID, init_data_headers

pytestmark = pytest.mark.asyncio

ROOT, STAFF, SUPPORT, USER, USER2 = 1000, 1001, 1002, 2001, 2002


@pytest_asyncio.fixture
async def world(connection, monkeypatch):
    """root из env, admin и support из таблицы, два обычных пользователя в `bot_users`."""
    monkeypatch.setattr(settings, "ADMIN_USER_IDS", str(ROOT))
    monkeypatch.setattr(settings, "MAINTENANCE_MODE", False)
    for uid in (ROOT, STAFF, SUPPORT, USER, USER2, OWNER_ID):
        now = datetime.now(UTC)
        await BotUser.get_or_create(
            user_id=uid,
            defaults={"username": f"u{uid}", "first_seen": now, "last_seen": now},
        )
    await AdminUser.create(user_id=STAFF, role="admin", added_by=ROOT)
    await AdminUser.create(user_id=SUPPORT, role="support", added_by=ROOT)
    from app.platform.ttl_cache import clear_all

    clear_all()
    service.set_emitter(None)


@pytest_asyncio.fixture
async def api(world, monkeypatch):
    monkeypatch.setattr(
        activity, "due", lambda user_id: False
    )  # без фоновой записи активности
    app = FastAPI()
    install_error_handlers(app)
    app.include_router(setup_routers(), prefix="/api")
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as c:
        yield c


def as_(user_id):
    return init_data_headers(user_id)


# --- роли ----------------------------------------------------------------------------------


async def test_roles_and_perms(world):
    assert await roles.role_of(ROOT) == "root"
    assert await roles.role_of(STAFF) == "admin"
    assert await roles.role_of(SUPPORT) == "support"
    assert await roles.role_of(USER) is None
    assert roles.can("support", "ban") and not roles.can("support", "amnesty")
    assert roles.can("admin", "maintenance") and not roles.can("admin", "admins")
    assert await roles.admin_ids() == {
        ROOT,
        STAFF,
    }  # получатели оповещений: root и admin


async def test_plan_of_reads_admin_users(world):
    assert (await limits_service.plan_of(STAFF))["plan"] == "admin"
    assert (await limits_service.plan_of(ROOT))["plan"] == "admin"
    assert (await limits_service.plan_of(SUPPORT))[
        "plan"
    ] != "admin"  # support без безлимита
    assert (await limits_service.plan_of(USER))["plan"] == "free"


async def test_only_root_appoints_and_cannot_touch_root(world):
    with pytest.raises(service.AdminError) as e:
        await service.appoint(STAFF, USER, "admin")
    assert e.value.code == "forbidden"
    await service.appoint(ROOT, USER, "support")
    assert await roles.role_of(USER, fresh=True) == "support"
    with pytest.raises(service.AdminError) as e:
        await service.appoint(ROOT, ROOT, "admin")
    assert e.value.code == "conflict"
    with pytest.raises(service.AdminError) as e:
        await service.dismiss(ROOT, ROOT)
    assert e.value.code == "self"
    await service.dismiss(ROOT, USER)
    assert await roles.role_of(USER, fresh=True) is None
    actions = {a.action async for a in AdminAudit.all()}
    assert {"admin_set", "admin_remove"} <= actions


async def test_appoint_requires_known_user(world):
    with pytest.raises(service.AdminError) as e:
        await service.appoint(ROOT, 999999, "admin")
    assert e.value.code == "not_found"


# --- баны ----------------------------------------------------------------------------------


async def test_ban_blocks_and_unban_restores(world):
    await service.ban(STAFF, USER, reason="spam", until=None)
    block = await gate.user_block(USER)
    assert block.code == "banned" and block.message == "spam"
    assert await gate.paused(USER)
    assert (await BotUser.get(user_id=USER)).banned is True
    assert await service.unban(STAFF, USER) == 1
    assert await gate.user_block(USER) is None
    assert (await BotUser.get(user_id=USER)).banned is False
    with pytest.raises(service.AdminError) as e:
        await service.unban(STAFF, USER)
    assert e.value.code == "not_found"


async def test_ban_protections(world):
    for target, code in (
        (STAFF, "staff_target"),
        (SUPPORT, "staff_target"),
    ):
        with pytest.raises(service.AdminError) as e:
            await service.ban(ROOT, target, reason=None, until=None)
        assert e.value.code == code
    with pytest.raises(service.AdminError) as e:
        await service.ban(STAFF, ROOT, reason=None, until=None)  # root неприкосновенен
    assert e.value.code == "staff_target"
    with pytest.raises(service.AdminError) as e:
        await service.ban(ROOT, ROOT, reason=None, until=None)
    assert e.value.code == "self"
    with pytest.raises(service.AdminError) as e:
        await service.ban(USER2, USER, reason=None, until=None)  # не персонал
    assert e.value.code == "forbidden"
    with pytest.raises(service.AdminError):  # срок в прошлом
        await service.ban(ROOT, USER, reason=None, until=int(time.time()) - 5)


async def test_support_can_ban_forever_and_audit_has_no_content(world):
    await service.ban(SUPPORT, USER, reason="abuse", until=None)
    row = await AdminAudit.get(action="ban")
    assert row.actor_id == SUPPORT and row.target_id == USER
    assert row.details == {"reason": "abuse", "until": None}


async def test_expired_ban_is_not_active(world):
    await Ban.create(user_id=USER, reason="x", until=int(time.time()) - 10, by=ROOT)
    assert await gate.user_block(USER) is None
    await BotUser.filter(user_id=USER).update(banned=True)
    assert await sync_expired_bans(time.time()) == 1
    assert (await BotUser.get(user_id=USER)).banned is False


async def test_amnesty_unbans_everyone_with_one_audit_row(world):
    await service.ban(ROOT, USER, reason=None, until=None)
    await service.ban(ROOT, USER2, reason=None, until=int(time.time()) + 3600)
    with pytest.raises(service.AdminError) as e:
        await service.amnesty(SUPPORT)
    assert e.value.code == "forbidden"
    assert await service.amnesty(STAFF) == 2
    assert await gate.user_block(USER) is None and await gate.user_block(USER2) is None
    row = await AdminAudit.get(action="amnesty")
    assert row.details == {"count": 2}


async def test_warnings_auto_ban_at_limit(world, monkeypatch):
    monkeypatch.setattr(settings, "ADMIN_WARN_LIMIT", 2)
    first = await service.warn(SUPPORT, USER, "a")
    assert first == {"warnings": 1, "auto_ban": False}
    second = await service.warn(SUPPORT, USER, "b")
    assert second == {"warnings": 2, "auto_ban": True}
    assert (await gate.user_block(USER)).code == "banned"
    assert await AdminAudit.filter(action="ban_auto").count() == 1


async def test_rate_limit_for_actions(world, monkeypatch):
    monkeypatch.setattr(settings, "ADMIN_ACTIONS_PER_MINUTE", 2)
    await service.set_label(SUPPORT, USER, "vip", True)
    await service.set_label(SUPPORT, USER, "beta", True)
    with pytest.raises(service.AdminError) as e:
        await service.set_label(SUPPORT, USER, "suspicious", True)
    assert e.value.code == "rate_limited"


# --- перерыв, доступ, функции -----------------------------------------------------------------


async def test_maintenance_modes(world):
    assert await flags.maintenance() is None
    await service.set_maintenance(
        STAFF, "soft", text="работы", until=int(time.time()) + 600
    )
    m = await flags.maintenance()
    assert m.mode == "soft" and m.active and m.text == "работы"
    assert (await gate.user_block(USER)).code == "maintenance"
    assert await gate.user_block(STAFF) is None  # персонал проходит
    assert await gate.user_block(SUPPORT) is None
    await service.set_maintenance(STAFF, None)
    assert await gate.user_block(USER) is None


async def test_planned_and_expired_maintenance(world):
    now = int(time.time())
    await service.set_maintenance(ROOT, "full", starts_at=now + 600, until=now + 1200)
    m = await flags.maintenance()
    assert m is not None and not m.active  # баннер есть, блокировки ещё нет
    assert await gate.user_block(USER) is None
    assert (await flags.maintenance(now + 700)).active
    assert await flags.maintenance(now + 1300) is None  # закончился сам
    with pytest.raises(service.AdminError):
        await service.set_maintenance(ROOT, "full", until=now - 1)


async def test_env_maintenance_is_fallback_and_emergency_switch(world, monkeypatch):
    monkeypatch.setattr(settings, "MAINTENANCE_MODE", True)
    assert (await flags.maintenance()).mode == "full"
    monkeypatch.setattr(settings, "MAINTENANCE_MODE", False)
    await service.set_maintenance(ROOT, "full")
    monkeypatch.setattr(settings, "ADMIN_FLAGS_OFF", True)
    from app.platform.ttl_cache import clear_all

    clear_all()
    assert await flags.maintenance() is None  # аварийный выход игнорирует app_flags


async def test_access_modes_and_registration_limit(world):
    await service.set_access(ROOT, "admins", None)
    assert (await gate.user_block(USER)).code == "not_allowed"
    assert await gate.user_block(SUPPORT) is None
    await service.set_access(ROOT, "beta", None)
    assert (await gate.user_block(USER)).code == "not_allowed"
    await service.set_label(STAFF, USER, "beta", True)
    assert await gate.user_block(USER) is None
    await service.set_access(ROOT, "open", 1)
    assert await gate.registration_closed()  # сегодня уже есть новые пользователи
    await service.set_access(ROOT, "open", None)
    assert not await gate.registration_closed()


async def test_kill_switch_modes(world):
    await service.set_feature(ROOT, "linkscan", "off", "сбой провайдера")
    block = await gate.feature_block("linkscan", USER)
    assert block.code == "feature_disabled" and block.message == "сбой провайдера"
    assert await gate.feature_block("linkscan", STAFF) is None
    await service.set_feature(ROOT, "linkscan", "list", "бета")
    assert await gate.feature_block("linkscan", USER) is not None
    await service.set_label(STAFF, USER, "beta", True)
    assert await gate.feature_block("linkscan", USER) is None
    await service.set_feature(ROOT, "linkscan", "on", None)
    assert await gate.feature_on("linkscan", USER2)
    with pytest.raises(service.AdminError):  # выключение без причины не принимаем
        await service.set_feature(ROOT, "ai", "off", None)
    with pytest.raises(service.AdminError):
        await service.set_feature(ROOT, "nope", "off", "x")


async def test_games_kill_switch_hits_command_gate(world):
    from app.features.limits.bot import MODULE_FEATURE, can_use

    game = sorted(m for m, f in MODULE_FEATURE.items() if f == "games")[0]
    assert await can_use(USER, game)
    await service.set_feature(ROOT, "games", "off", "тех. работы")
    assert not await can_use(USER, game)
    assert await can_use(STAFF, game)


# --- REST ------------------------------------------------------------------------------------


async def test_api_me_and_access_control(api):
    me = (await api.get("/api/admin/me", headers=as_(USER))).json()
    assert me == {"role": None, "permissions": []}  # 200: страница не падает
    res = await api.get("/api/admin/overview", headers=as_(USER))
    assert res.status_code == 404
    res = await api.put(
        "/api/admin/maintenance",
        headers=as_(SUPPORT),
        json={"mode": "soft", "confirm": True},
    )
    assert res.status_code == 403 and res.json()["code"] == "admin_forbidden"
    me = (await api.get("/api/admin/me", headers=as_(SUPPORT))).json()
    assert me["role"] == "support" and "ban" in me["permissions"]


async def test_api_ban_requires_confirm_and_blocks_user(api):
    url = f"/api/admin/users/{USER}/ban"
    res = await api.post(url, headers=as_(STAFF), json={"reason": "spam"})
    assert res.status_code == 400 and res.json()["reason"] == "confirm_required"
    until = int(time.time()) + 3600
    res = await api.post(
        url,
        headers=as_(STAFF),
        json={"reason": "spam", "until": until, "confirm": True},
    )
    assert res.status_code == 200
    blocked = await api.get("/api/admin/me", headers=as_(USER))
    body = blocked.json()
    assert blocked.status_code == 403 and body["code"] == "banned"
    assert body["message"] == "spam" and body["until"] == until
    res = await api.post(f"/api/admin/users/{USER}/unban", headers=as_(STAFF))
    assert res.json() == {"count": 1}
    assert (await api.get("/api/admin/me", headers=as_(USER))).status_code == 200


async def test_api_ban_staff_is_conflict(api):
    res = await api.post(
        f"/api/admin/users/{STAFF}/ban",
        headers=as_(ROOT),
        json={"confirm": True},
    )
    assert res.status_code == 409 and res.json()["reason"] == "staff_target"


async def test_api_maintenance_error_fields(api):
    until = int(time.time()) + 900
    res = await api.put(
        "/api/admin/maintenance",
        headers=as_(STAFF),
        json={"mode": "full", "text": "обновляемся", "until": until, "confirm": True},
    )
    assert res.status_code == 200
    blocked = await api.get("/api/admin/me", headers=as_(USER))
    body = blocked.json()
    assert blocked.status_code == 503 and body["code"] == "maintenance"
    assert body["message"] == "обновляемся" and body["until"] == until
    assert (await api.get("/api/admin/overview", headers=as_(STAFF))).status_code == 200
    status = (await api.get("/api/app-status", headers=as_(STAFF))).json()
    assert status["maintenance"]["mode"] == "full"


async def test_api_feature_disabled_code(api):
    await service.set_feature(ROOT, "userbot", "off", "обновление")
    res = await api.post(
        "/api/userbot/login", headers=as_(USER), json={"consent": True}
    )
    assert res.status_code == 403 and res.json()["code"] == "feature_disabled"
    assert res.json()["message"] == "обновление"
    status = (await api.get("/api/app-status", headers=as_(USER))).json()
    assert "userbot" in status["features_off"]


async def test_api_users_card_audit_and_amnesty(api):
    await service.ban(ROOT, USER2, reason="x", until=None)
    listing = (
        await api.get("/api/admin/users?banned=true", headers=as_(SUPPORT))
    ).json()
    assert [r["user_id"] for r in listing["items"]] == [USER2]
    found = (await api.get("/api/admin/users?q=@U2001", headers=as_(SUPPORT))).json()
    assert [r["user_id"] for r in found["items"]] == [USER]
    card = (await api.get(f"/api/admin/users/{USER2}", headers=as_(SUPPORT))).json()
    assert (
        card["banned"]
        and card["bans"][0]["active"]
        and card["audit"][0]["action"] == "ban"
    )
    assert (
        await api.get("/api/admin/users/777", headers=as_(SUPPORT))
    ).status_code == 404
    log = (await api.get("/api/admin/audit?action=ban", headers=as_(SUPPORT))).json()
    assert len(log) == 1
    res = await api.post(
        "/api/admin/amnesty", headers=as_(SUPPORT), json={"confirm": True}
    )
    assert res.status_code == 403
    res = await api.post("/api/admin/amnesty", headers=as_(STAFF), json={})
    assert res.status_code == 400
    res = await api.post(
        "/api/admin/amnesty", headers=as_(STAFF), json={"confirm": True}
    )
    assert res.json() == {"count": 1}


async def test_api_card_shows_only_alert_codes(api):
    from app.features.alerts import service as alerts

    await alerts.record(USER, "ai_no_key", {})
    card = (await api.get(f"/api/admin/users/{USER}", headers=as_(ROOT))).json()
    assert card["alerts"][0]["code"] == "ai_no_key"
    assert set(card["alerts"][0]) == {"code", "count", "last_at"}


async def test_api_admins_list_and_note(api):
    rows = (await api.get("/api/admin/admins", headers=as_(SUPPORT))).json()
    assert {(r["user_id"], r["role"]) for r in rows} == {
        (ROOT, "root"),
        (STAFF, "admin"),
        (SUPPORT, "support"),
    }
    await api.put(
        f"/api/admin/users/{USER}/note", headers=as_(SUPPORT), json={"note": "VIP?"}
    )
    card = (await api.get(f"/api/admin/users/{USER}", headers=as_(SUPPORT))).json()
    assert card["note"] == "VIP?"
    row = await AdminAudit.get(action="note")
    assert "VIP" not in str(row.details)  # текст заметки в журнал не пишем


# --- активность ------------------------------------------------------------------------------


async def test_seen_is_throttled_and_writes_one_daily_row(world, monkeypatch):
    activity._last_touch.clear()
    activity._days.clear()
    await activity.seen(USER, "NewName", "Иван Петров", profile=True)
    await activity.seen(
        USER, "other", "x", profile=True
    )  # троттлинг: второго write нет
    row = await BotUser.get(user_id=USER)
    assert row.username == "newname" and row.name == "Иван Петров"
    assert await UserDaily.filter(user_id=USER).count() == 1
    activity._last_touch.clear()
    await activity.seen(USER)  # новый «тик», тот же день: вставки нет
    assert await UserDaily.filter(user_id=USER).count() == 1


async def test_require_user_records_activity(api, monkeypatch):
    monkeypatch.setattr(activity, "due", lambda user_id: True)
    activity._last_touch.clear()
    activity._days.clear()
    await api.get("/api/admin/me", headers=as_(USER))
    import asyncio

    for _ in range(20):
        if await UserDaily.filter(user_id=USER).exists():
            break
        await asyncio.sleep(0.05)
    assert await UserDaily.filter(user_id=USER).exists()


async def test_resolve_and_overview(world):
    assert await users.resolve("@U2001") == USER
    assert await users.resolve(str(USER)) == USER
    assert await users.resolve("nobody") is None
    activity._last_touch.clear()
    activity._days.clear()
    await activity.seen(USER)
    o = await users.overview()
    assert o["users"] >= 6 and o["dau"] == 1 and o["mau"] == 1


# --- шлюз бота ---------------------------------------------------------------------------------


def _update(**kw):
    base = {
        "message": None,
        "callback_query": None,
        "business_message": None,
        "edited_business_message": None,
        "deleted_business_messages": None,
        "business_connection": None,
    }
    return SimpleNamespace(**{**base, **kw})


def _dm(user_id):
    return _update(message=SimpleNamespace(from_user=SimpleNamespace(id=user_id)))


def _biz():
    return _update(
        business_message=SimpleNamespace(business_connection_id=CONNECTION_ID)
    )


async def _run(update):
    bot = SimpleNamespace(send_message=AsyncMock(), answer_callback_query=AsyncMock())
    seen = {}

    async def handler(event, data):
        seen["data"] = data
        return "passed"

    result = await AccessMiddleware()(handler, update, {"bot": bot})
    return result, seen, bot


async def test_middleware_passes_normal_traffic(world):
    result, _, bot = await _run(_dm(USER))
    assert result == "passed" and not bot.send_message.called
    result, seen, _ = await _run(_biz())
    assert result == "passed" and "maintenance" not in seen["data"]


async def test_middleware_banned_dm_gets_one_notice(world):
    from app.features.admin import middleware

    middleware._noticed.clear()
    await service.ban(ROOT, USER, reason="spam <b>", until=None)
    result, _, bot = await _run(_dm(USER))
    assert result is None and bot.send_message.call_count == 1
    text = bot.send_message.call_args.args[1]
    assert "spam &lt;b&gt;" in text  # причина экранируется
    _, _, bot = await _run(_dm(USER))
    assert not bot.send_message.called  # не чаще раза в 6 часов


async def test_middleware_banned_owner_business_updates_dropped(world):
    await service.ban(ROOT, OWNER_ID, reason=None, until=None)
    result, seen, _ = await _run(_biz())
    assert result is None and not seen  # архив не пишется, ответов нет


async def test_middleware_soft_and_full_maintenance(world):
    from app.features.admin import middleware

    middleware._noticed.clear()
    await service.set_maintenance(ROOT, "soft")
    result, seen, _ = await _run(_biz())
    assert result == "passed" and seen["data"]["restricted"] == "maintenance"
    await service.set_maintenance(ROOT, "full")
    result, seen, _ = await _run(_biz())
    assert result is None and not seen  # полный перерыв отбрасывает апдейт
    await service.set_maintenance(ROOT, "full")
    result, _, bot = await _run(_dm(USER))
    assert result is None and bot.send_message.called
    result, _, _ = await _run(_dm(STAFF))
    assert result == "passed"


async def test_maintenance_gate_stops_pipeline_only_in_soft_mode(world):
    calls = []

    async def handler(message, data):
        calls.append(1)

    await maintenance_gate(handler, object(), {})
    assert calls == [1]
    await maintenance_gate(handler, object(), {"restricted": "maintenance"})
    assert calls == [1]


async def test_middleware_new_user_blocked_when_registration_closed(world):
    await service.set_access(ROOT, "open", 1)
    result, _, bot = await _run(_dm(555555))  # нет в bot_users
    assert result is None and bot.send_message.called
    result, _, _ = await _run(_dm(USER))  # существующий проходит
    assert result == "passed"


async def test_middleware_failure_does_not_break_bot(world, monkeypatch):
    async def boom(*a, **k):
        raise RuntimeError("db down")

    monkeypatch.setattr("app.features.admin.middleware.is_staff", boom)
    result, _, _ = await _run(_dm(USER))
    assert result == "passed"


async def test_paused_owner_loops(world):
    assert not await gate.paused(USER)
    await service.set_maintenance(ROOT, "soft")
    assert await gate.paused(USER) and not await gate.paused(STAFF)


# --- панель в боте -------------------------------------------------------------------------------


def _cq(user_id, data):
    message = SimpleNamespace(edit_text=AsyncMock(), answer=AsyncMock())
    return SimpleNamespace(
        from_user=SimpleNamespace(id=user_id),
        data=data,
        message=message,
        answer=AsyncMock(),
    )


def _fsm(user_id):
    return FSMContext(MemoryStorage(), StorageKey(1, user_id, user_id))


async def test_pending_token_is_single_use_and_bound_to_actor(world):
    token = pending.put(ROOT, "amnesty")
    assert pending.take(STAFF, token) is None  # чужой токен
    assert pending.take(ROOT, token) == {"action": "amnesty"}
    assert pending.take(ROOT, token) is None  # одноразовый
    old = pending.put(ROOT, "x")
    pending._store[old] = (ROOT, time.monotonic() - 1, {"action": "x"})
    assert pending.take(ROOT, old) is None  # устарел


async def test_panel_denies_non_staff(world):
    cq = _cq(USER, "adm:main")
    await admin_bot.on_button(cq, _fsm(USER))
    assert cq.answer.call_args.kwargs["show_alert"] is True
    assert not cq.message.edit_text.called


async def test_panel_main_screen_fits_and_escapes(world):
    text, markup = await screens.main("root", "ru")
    assert len(text) < 1024 and "Админ-панель" in text
    flat = [
        b.callback_data
        for row in markup.inline_keyboard
        for b in row
        if b.callback_data
    ]
    assert "adm:mt" in flat and "adm:am" in flat
    _, support_markup = await screens.main("support", "ru")
    flat = [
        b.callback_data
        for row in support_markup.inline_keyboard
        for b in row
        if b.callback_data
    ]
    assert "adm:mt" not in flat and "adm:ft" not in flat


async def test_panel_ban_needs_second_tap(world):
    state = _fsm(STAFF)
    await admin_bot.on_button(_cq(STAFF, f"adm:bd:{USER}:1h"), state)
    assert (await state.get_data())["action"] == "ban"
    msg = SimpleNamespace(edit_text=AsyncMock(), answer=AsyncMock())
    ctx = admin_bot.Ctx(STAFF, "admin", "ru", state)
    await admin_bot._after_reason(msg, ctx, await state.get_data(), "спам", edit=False)
    assert await gate.user_block(USER) is None  # пока только экран подтверждения
    markup = msg.answer.call_args.kwargs["reply_markup"]
    token = markup.inline_keyboard[0][0].callback_data.split(":")[-1]
    cq = _cq(STAFF, f"adm:ok:{token}")
    await admin_bot.on_button(cq, state)
    block = await gate.user_block(USER)
    assert block.code == "banned" and block.message == "спам"
    # повторное нажатие токен не принимает
    cq = _cq(STAFF, f"adm:ok:{token}")
    await admin_bot.on_button(cq, state)
    assert cq.answer.call_args.kwargs["show_alert"] is True


async def test_panel_support_cannot_open_maintenance(world):
    cq = _cq(SUPPORT, "adm:mt")
    await admin_bot.on_button(cq, _fsm(SUPPORT))
    assert cq.answer.call_args.kwargs["show_alert"] is True
    assert not cq.message.edit_text.called


async def test_panel_amnesty_flow(world):
    await service.ban(ROOT, USER, reason=None, until=None)
    state = _fsm(ROOT)
    cq = _cq(ROOT, "adm:amn")
    await admin_bot.on_button(cq, state)
    markup = cq.message.edit_text.call_args.kwargs["reply_markup"]
    token = markup.inline_keyboard[0][0].callback_data.split(":")[-1]
    await admin_bot.on_button(_cq(ROOT, f"adm:ok:{token}"), state)
    assert await gate.user_block(USER) is None


async def test_panel_notifies_roots_about_admin_change(world, monkeypatch):
    sent = []

    async def fake(render, *, silent=False, ids=None):
        sent.append((render(View("ru"))[0], ids))

    monkeypatch.setattr("app.features.admin.notify.ops_notify.send_to_admins", fake)
    from app.features.admin import notify

    notify.install()
    await service.appoint(ROOT, USER, "admin")
    await service.set_maintenance(ROOT, "soft")
    assert sent == []  # единственный root — сам автор, уведомлять некого
    monkeypatch.setattr(settings, "ADMIN_USER_IDS", f"{ROOT},{OWNER_ID}")
    await service.set_maintenance(ROOT, None)
    assert sent and sent[0][1] == frozenset({OWNER_ID})
    assert "перерыв" in sent[0][0]


# --- очистка и слои ----------------------------------------------------------------------------------


async def test_retention_tasks(world):
    old = datetime.now(UTC) - timedelta(days=400)
    row = await AdminAudit.create(actor_id=ROOT, action="x", details={})
    await AdminAudit.filter(id=row.id).update(created_at=old)
    await AdminAudit.create(actor_id=ROOT, action="fresh", details={})
    assert await purge_audit(time.time()) == 1
    await UserDaily.create(user_id=USER, day=(old - timedelta(days=100)).date())
    assert await purge_daily(time.time()) == 1


async def test_admin_layer_never_reads_message_content():
    """Жёсткое правило панели: ни расшифровки vault, ни запросов к содержимому архива."""
    forbidden = (
        "open_row",
        "open_value",
        "open_column",
        "history.service",
        "history.queries",
        "archive.queries",
        "archive.service",
        "MessageHistory",
        "ArchiveLog",
        "message_history",
        "archive_log",
    )
    root = Path(__file__).resolve().parents[1] / "app/features/admin"  # noqa: ASYNC240
    for path in root.rglob("*.py"):
        source = path.read_text(encoding="utf-8")
        for word in forbidden:
            assert word not in source, f"{path.name}: {word}"


async def test_admin_service_layers_do_not_import_aiogram():
    root = Path(__file__).resolve().parents[1] / "app/features/admin"  # noqa: ASYNC240
    for name in (
        "service.py",
        "roles.py",
        "flags.py",
        "gate.py",
        "users.py",
        "activity.py",
    ):
        source = (root / name).read_text(encoding="utf-8")
        assert "import aiogram" not in source and "from aiogram" not in source, name

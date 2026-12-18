"""Админ.2 (задача 30): матрица тарифов и лимиты, план и лимиты пользователя, команды,
платежи, промокоды, рефералы, статистика, здоровье."""

import time
from datetime import UTC, datetime, timedelta

import httpx
import pytest
import pytest_asyncio
from fastapi import FastAPI

from app.features.admin import health as admin_health
from app.features.admin import money, plans, service, usage
from app.features.admin.models import (
    AdminAudit,
    AdminUser,
    CommandUsageDaily,
    UserDaily,
)
from app.features.billing import service as billing
from app.features.billing.models import Payment, PromoCode, Referral
from app.features.limits import modules, queries
from app.features.limits import service as limits
from app.features.limits.models import CommandOverride, PlanFeature, PlanLimit
from app.features.limits.plans import base_limit, limit_for, set_db_limits
from app.features.menu.models import BotUser
from app.features.stats import platform as stats
from app.platform.api import setup_routers
from app.platform.api.errors import install_error_handlers
from app.platform.telegram.registry import registry
from app.platform.ttl_cache import clear_all
from config import settings
from tests.conftest import OWNER_ID, init_data_headers

pytestmark = pytest.mark.asyncio

ROOT, SUPPORT, USER = OWNER_ID, 1002, 2001


@pytest_asyncio.fixture
async def world(connection, monkeypatch):
    monkeypatch.setattr(settings, "ADMIN_USER_IDS", str(ROOT))
    now = datetime.now(UTC)
    for uid in (ROOT, SUPPORT, USER):
        await BotUser.get_or_create(
            user_id=uid, defaults={"first_seen": now, "last_seen": now}
        )
    await AdminUser.create(user_id=SUPPORT, role="support", added_by=ROOT)
    clear_all()
    stats.clear_cache()
    set_db_limits({})
    service.set_emitter(None)
    yield
    set_db_limits({})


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


def module_name() -> str:
    return next(m for m in sorted(registry.modules()) if modules.gateable(m))


# --- матрица и лимиты ----------------------------------------------------------------------


async def test_matrix_save_is_atomic_and_audited(world):
    name = module_name()
    res = await plans.save_matrix(
        ROOT,
        [
            {
                "plan": "free",
                "feature": name,
                "enabled": False,
                "quota": None,
                "period": "day",
            }
        ],
        [{"plan": "free", "metric": "mirrors", "value": 5}],
        confirm=False,
    )
    assert res["saved"] is True
    assert (await PlanFeature.get(plan="free", feature=name)).enabled is False
    assert limit_for("free", "mirrors") == 5  # снимок обновлён сразу
    log = await AdminAudit.filter(action="plans_matrix").first()
    assert log and log.actor_id == ROOT


async def test_matrix_invalid_row_saves_nothing(world):
    name = module_name()
    with pytest.raises(service.AdminError):
        await plans.save_matrix(
            ROOT,
            [{"plan": "free", "feature": name, "enabled": False, "period": "day"}],
            [{"plan": "free", "metric": "no_such_metric", "value": 1}],
            confirm=False,
        )
    assert not await PlanFeature.exists()


async def test_limit_priority_owner_over_db_over_env_over_code(world, monkeypatch):
    assert limit_for("free", "mirrors") == base_limit("free", "mirrors") == 1
    monkeypatch.setattr(settings, "PLAN_LIMITS_FREE", "mirrors=2")
    assert limit_for("free", "mirrors") == 2  # env > код
    await plans.save_matrix(
        ROOT, [], [{"plan": "free", "metric": "mirrors", "value": 3}], True
    )
    assert limit_for("free", "mirrors") == 3  # БД > env
    await plans.set_owner_limit(ROOT, USER, "mirrors", 9, None)
    clear_all()
    assert await limits.limit_of(USER, "free", "mirrors") == 9  # владелец > БД
    await plans.save_matrix(
        ROOT, [], [{"plan": "free", "metric": "mirrors", "clear": True}], True
    )
    assert limit_for("free", "mirrors") == 2  # строка убрана: снова env


async def test_expired_owner_override_ignored(world):
    await plans.set_owner_limit(ROOT, USER, "mirrors", 9, int(time.time()) + 60)
    clear_all()
    from app.features.limits.models import OwnerLimitOverride

    await OwnerLimitOverride.filter(owner_id=USER).update(until=int(time.time()) - 1)
    clear_all()
    assert await limits.limit_of(USER, "free", "mirrors") == limit_for(
        "free", "mirrors"
    )


async def test_destructive_change_needs_confirm(world):
    change = [{"plan": "free", "metric": "retention_days", "value": 1}]
    res = await plans.save_matrix(ROOT, [], change, confirm=False)
    assert res["saved"] is False and res["warnings"][0]["kind"] == "destructive"
    assert not await PlanLimit.exists()
    assert (await plans.save_matrix(ROOT, [], change, confirm=True))["saved"] is True
    assert limit_for("free", "retention_days") == 1


async def test_closing_feature_warns_with_recent_users(world):
    name = module_name()
    from app.features.limits.models import UsageCounter

    await UsageCounter.create(
        owner_id=USER,
        metric=modules.metric(name),
        period_start=int(time.time()),
        value=1,
    )
    res = await plans.save_matrix(
        ROOT, [{"plan": "free", "feature": name, "enabled": False}], [], False
    )
    assert res["warnings"] == [
        {"kind": "closed", "plan": "free", "name": name, "recent_users": 1}
    ]


async def test_support_views_matrix_but_cannot_edit(api):
    headers = init_data_headers(SUPPORT)
    assert (
        await api.get("/api/admin/plans/matrix", headers=headers)
    ).status_code == 200
    r = await api.put(
        "/api/admin/plans/matrix", headers=headers, json={"features": [], "limits": []}
    )
    assert r.status_code == 403
    r = await api.put(
        "/api/admin/plans/matrix",
        headers=init_data_headers(ROOT),
        json={"features": [], "limits": []},
    )
    assert r.status_code == 200 and r.json()["saved"] is True


# --- пользователь --------------------------------------------------------------------------


async def test_grant_and_revoke_plan_go_through_billing(world):
    plan, expires = await plans.grant_plan(ROOT, USER, "pro", 7)
    assert plan == "pro" and expires > time.time()
    assert (await queries.get_plan(USER))["source"] == "admin"
    await plans.revoke_plan(ROOT, USER)
    assert (await queries.get_plan(USER))["plan"] == "free"
    assert {a.action async for a in AdminAudit.all()} >= {"plan_grant", "plan_revoke"}


async def test_support_cannot_grant_or_refund(world):
    with pytest.raises(service.AdminError):
        await plans.grant_plan(SUPPORT, USER, "pro", 7)
    with pytest.raises(service.AdminError):
        await money.refund_payment(None, SUPPORT, 1)


# --- команды -------------------------------------------------------------------------------


async def test_command_override_hides_disables_and_describes(api):
    name = module_name()
    headers = init_data_headers(ROOT)
    r = await api.put(
        f"/api/admin/commands/{name}",
        headers=headers,
        json={
            "disabled": True,
            "reason": "ремонт",
            "badge": "beta",
            "description": {"ru": "Мой текст"},
        },
    )
    assert r.status_code == 400  # выключение без confirm
    r = await api.put(
        f"/api/admin/commands/{name}",
        headers=headers,
        json={
            "disabled": True,
            "reason": "ремонт",
            "badge": "beta",
            "description": {"ru": "Мой текст"},
            "confirm": True,
        },
    )
    assert r.status_code == 200
    assert (await modules.peek(USER, name)).state is modules.State.off
    listed = (await api.get("/api/commands", headers=headers)).json()["commands"]
    assert next(c for c in listed if c["module"] == name)["badge"] == "beta"
    await api.put(f"/api/admin/commands/{name}", headers=headers, json={"hidden": True})
    listed = (await api.get("/api/commands", headers=headers)).json()["commands"]
    assert all(c["module"] != name for c in listed)
    await api.put(f"/api/admin/commands/{name}", headers=headers, json={})
    assert not await CommandOverride.exists()  # всё по умолчанию — строка удалена


async def test_disable_command_requires_reason(world):
    with pytest.raises(service.AdminError):
        await plans.set_command(
            ROOT,
            module_name(),
            hidden=False,
            disabled=True,
            reason=None,
            badge=None,
            description={},
        )


# --- платежи, промокоды, рефералы ----------------------------------------------------------


async def test_payments_list_summary_and_filters(api):
    await billing.apply_payment(USER, "c1", "pro", "week", 15, "one_time")
    await billing.apply_payment(USER, "c2", "max", "day", 5, "one_time")
    await Payment.filter(charge_id="c2").update(status="refunded")
    headers = init_data_headers(SUPPORT)  # просмотр доступен всем ролям
    rows = (await api.get("/api/admin/payments?status=paid", headers=headers)).json()
    assert [r["charge_id"] for r in rows] == ["c1"]
    found = (await api.get("/api/admin/payments?charge_id=c2", headers=headers)).json()
    assert found[0]["status"] == "refunded"
    summary = (await api.get("/api/admin/payments/summary", headers=headers)).json()
    assert (
        summary["stars_paid"] == 15
        and summary["stars_refunded"] == 5
        and summary["payers"] == 1
    )


async def test_promo_created_via_billing_and_redeemable(world):
    from app.features.billing import promo

    await money.create_promo(ROOT, "hello1", "pro", 7, 2, 30)
    assert (await PromoCode.get(code="HELLO1")).uses_left == 2
    with pytest.raises(service.AdminError):  # дубль
        await money.create_promo(ROOT, "HELLO1", "pro", 7, 2, None)
    with pytest.raises(service.AdminError):  # плохой код
        await money.create_promo(ROOT, "x", "pro", 7, 2, None)
    assert (await promo.redeem(USER, "hello1"))[0] == "pro"
    listing = await money.promo_list()
    assert listing[0]["used"] == 1
    await money.disable_promo(ROOT, "HELLO1")
    assert await promo.redeem(ROOT, "HELLO1") == "exhausted"


async def test_support_cannot_create_promo(world):
    with pytest.raises(service.AdminError):
        await money.create_promo(SUPPORT, "HELLO2", "pro", 7, 2, None)


async def test_referral_top_and_cancel(world):
    now = int(time.time())
    for i, referred in enumerate((10, 11, 12)):
        await Referral.create(
            referred_id=referred,
            referrer_id=USER,
            created_at=now,
            activated_at=now if i else None,
        )
    top = await money.top_referrers()
    assert top[0] == {"referrer_id": USER, "invited": 3, "activated": 2, "rewarded": 0}
    assert await money.cancel_referral_rewards(ROOT, USER) == 3
    assert not await Referral.filter(referrer_id=USER, rewarded_at=None).exists()


# --- статистика и здоровье -----------------------------------------------------------------


async def test_usage_buffer_flushes_into_daily_counts(world):
    usage.record("dice")
    usage.record("dice")
    usage.record("dice", error=True)
    assert await usage.flush() == 1
    row = await CommandUsageDaily.get(command="dice")
    assert (row.count, row.errors) == (3, 1)
    usage.record("dice")
    await usage.flush()
    assert (await CommandUsageDaily.get(command="dice")).count == 4


async def test_stats_activity_funnel_and_commands(world):
    today = datetime.now(UTC).date()
    for uid in (ROOT, USER):
        await UserDaily.create(user_id=uid, day=today)
    await UserDaily.create(user_id=USER, day=today - timedelta(days=1))
    await BotUser.filter(user_id=USER).update(
        first_seen=datetime.now(UTC) - timedelta(days=1)
    )
    a = await stats.activity(30)
    assert a["dau"] == 2 and a["mau"] == 2 and len(a["series"]) == 30
    assert a["retention"]["d1"] == 1.0  # USER вернулся на следующий день
    f = await stats.funnel(30)
    assert f["started"] >= 2 and f["connected"] >= 1  # ROOT — владелец подключения
    await CommandUsageDaily.create(command="dice", day=today, count=5, errors=1)
    assert (await stats.commands(30))[0] == {"command": "dice", "count": 5, "errors": 1}


async def test_stats_and_health_endpoints_for_support(api):
    headers = init_data_headers(SUPPORT)
    r = await api.get("/api/admin/stats", headers=headers)
    assert r.status_code == 200 and r.json()["activity"]["dau"] >= 0
    r = await api.get("/api/admin/health", headers=headers)
    assert r.status_code == 200 and "db" in r.json() and "virustotal" in r.json()


async def test_tools_require_root_or_admin_and_confirm(api):
    r = await api.post(
        "/api/admin/tools/clear-caches",
        headers=init_data_headers(SUPPORT),
        json={"confirm": True},
    )
    assert r.status_code == 403
    root = init_data_headers(ROOT)
    assert (
        await api.post("/api/admin/tools/clear-caches", headers=root, json={})
    ).status_code == 400
    assert (
        await api.post(
            "/api/admin/tools/clear-caches", headers=root, json={"confirm": True}
        )
    ).status_code == 200
    assert (
        await api.post("/api/admin/tools/nope", headers=root, json={"confirm": True})
    ).status_code == 404


async def test_db_size_does_not_crash_without_postgres(world):
    data = await admin_health.db_size()
    assert "tables" in data


async def test_monitor_alert_is_throttled(world, monkeypatch):
    from app.features.admin import tools
    from app.features.ops.notice import View

    sent = []

    async def fake(render, **kw):
        sent.append(render(View("ru"))[0])
        return 1

    monkeypatch.setattr(tools.ops_notify, "send_to_admins", fake)
    tools._last.clear()
    assert await tools._alert("x", "db", "adm.notice.test") is True
    assert await tools._alert("x", "db", "adm.notice.test") is False  # раз в сутки
    assert len(sent) == 1 and "проверка доставки" in sent[0]
    assert "База данных" in sent[0] and "Монитор" in sent[0]


# --- бот ----------------------------------------------------------------------------------


def _cq(user_id, data):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    message = SimpleNamespace(
        edit_text=AsyncMock(), answer=AsyncMock(), delete=AsyncMock()
    )
    return SimpleNamespace(
        from_user=SimpleNamespace(id=user_id),
        data=data,
        message=message,
        answer=AsyncMock(),
        bot=SimpleNamespace(send_message=AsyncMock(), refund_star_payment=AsyncMock()),
    )


def _fsm(user_id):
    from aiogram.fsm.context import FSMContext
    from aiogram.fsm.storage.base import StorageKey
    from aiogram.fsm.storage.memory import MemoryStorage

    return FSMContext(MemoryStorage(), StorageKey(1, user_id, user_id))


async def test_bot_sections_render_within_caption_limit(world):
    from app.features.admin import bot as admin_bot

    await billing.apply_payment(USER, "c9", "pro", "week", 15, "one_time")
    await money.create_promo(ROOT, "BOTCODE", "pro", 7, 5, None)
    for data in (
        "adm:o",
        "adm:o:st",
        "adm:o:hl",
        "adm:o:pl",
        "adm:o:pl:free",
        "adm:o:pay",
        "adm:o:pr",
        "adm:o:cm",
        "adm:o:tl",
    ):
        cq = _cq(ROOT, data)
        await admin_bot.on_button(cq, _fsm(ROOT))
        text = cq.message.edit_text.await_args.args[0]
        assert 0 < len(text) <= 1024, data


async def test_bot_commands_toggle_hides_module(world):
    from app.features.admin import bot as admin_bot

    name = module_name()
    await admin_bot.on_button(_cq(ROOT, f"adm:o:cm:{name}:0"), _fsm(ROOT))
    assert (await CommandOverride.get(module=name)).hidden is True
    await admin_bot.on_button(_cq(ROOT, f"adm:o:cm:{name}:0"), _fsm(ROOT))
    assert not await CommandOverride.exists()


async def test_bot_refund_needs_second_press_and_role(world):
    from app.features.admin import bot as admin_bot

    await billing.apply_payment(USER, "c10", "pro", "day", 3, "one_time")
    pid = (await Payment.get(charge_id="c10")).id
    cq = _cq(SUPPORT, f"adm:o:rf:{pid}")
    await admin_bot.on_button(cq, _fsm(SUPPORT))
    assert cq.answer.await_args.kwargs.get("show_alert")  # support не может
    cq = _cq(ROOT, f"adm:o:rf:{pid}")
    await admin_bot.on_button(cq, _fsm(ROOT))
    assert (await Payment.get(id=pid)).status == "paid"  # ещё не возвращено
    token = (
        cq.message.edit_text.await_args.kwargs["reply_markup"]
        .inline_keyboard[0][0]
        .callback_data.split(":")[-1]
    )
    await admin_bot.on_button(_cq(ROOT, f"adm:ok:{token}"), _fsm(ROOT))
    assert (await Payment.get(id=pid)).status == "refunded"


async def test_bot_support_cannot_open_tools(world):
    from app.features.admin import bot as admin_bot

    cq = _cq(SUPPORT, "adm:o:tl")
    await admin_bot.on_button(cq, _fsm(SUPPORT))
    assert cq.answer.await_args.kwargs.get("show_alert")

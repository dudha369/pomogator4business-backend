"""Безопасность и антиабьюз (задача 36): оценка с затуханием, жалоба → автозаморозка, заморозка
в шлюзе (архив продолжает писаться), белый список, общий ограничитель, REST, слои."""

# ruff: noqa: F811  (фикстура `world` импортирована из test_admin)
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
import pytest_asyncio
from fastapi import FastAPI

from app.features.admin import gate, service
from app.features.admin.models import AdminAudit, UserFreeze, UserLabel
from app.features.admin.retention import (
    sync_expired_bans,  # noqa: F401  (регистрация задач)
)
from app.features.history.service import get_history_entry
from app.features.security import actions, limiter, scoring, signals
from app.features.security import screens as sec_screens
from app.features.security import service as sec
from app.features.security.models import SecurityComplaint, SecurityEvent
from app.features.security.retention import close_expired_freezes, purge_events
from app.platform.api import setup_routers
from app.platform.api.errors import install_error_handlers
from app.platform.telegram.registry import registry
from config import settings
from tests.conftest import (
    CONNECTION_ID,
    OWNER_ID,
    init_data_headers,
    make_message,
    on_business_message,
)
from tests.test_admin import (  # noqa: F401  (фикстура world)
    ROOT,
    STAFF,
    SUPPORT,
    USER,
    USER2,
    _biz,
    _dm,
    _run,
    world,
)

pytestmark = pytest.mark.asyncio


def now() -> float:
    return time.time()


@pytest.fixture(autouse=True)
def sent_admin(monkeypatch):
    """Сообщения админам и пользователям уходят в заглушку, а не в Telegram."""
    fake = SimpleNamespace(send_message=AsyncMock())
    monkeypatch.setattr("app.features.ops.notify._bot", lambda: fake)
    return fake


def _to(call):
    return call.args[0] if call.args else call.kwargs["chat_id"]


def _text(call):
    return call.args[1] if len(call.args) > 1 else call.kwargs["text"]


async def _event(user_id, kind="rate_limited", weight=10.0, count=1, age=0.0):
    row = await SecurityEvent.create(
        user_id=user_id, kind=kind, weight=weight, details={"count": count}
    )
    if age:
        await SecurityEvent.filter(id=row.id).update(
            created_at=datetime.fromtimestamp(now() - age, UTC)
        )
    return row


# --- оценка ------------------------------------------------------------------------------


async def test_score_halves_every_half_life():
    hour = 3600
    life = settings.SECURITY_HALF_LIFE_HOURS * hour
    assert scoring.decayed(10, 0) == pytest.approx(10)
    assert scoring.decayed(10, life) == pytest.approx(5)
    assert scoring.decayed(10, 2 * life) == pytest.approx(2.5)
    assert scoring.score([(10, now()), (10, now() - life)], now()) == pytest.approx(15)


async def test_row_weight_is_capped_and_env_overrides(monkeypatch):
    assert scoring.row_weight("mirror_attempt", 1) == 3.0
    assert scoring.row_weight("rate_limited", 1000) == scoring.CAP * 1.0
    monkeypatch.setattr(settings, "SECURITY_WEIGHTS", "mirror_attempt=7,bogus=x,nope=1")
    assert scoring.row_weight("mirror_attempt", 1) == 7.0
    assert "nope" not in scoring.weights()


async def test_summary_explains_the_score(world):
    await _event(USER, "mirror_attempt", 3.0, 1)
    await _event(USER, "mirror_attempt", 6.0, 2)
    await _event(USER, "archive_export", 2.0, 1)
    score, parts = await sec.events_view(USER, now())
    assert score > 0
    assert parts[0] == {"kind": "mirror_attempt", "count": 3, "weight": 9.0}
    assert {p["kind"] for p in parts} == {"mirror_attempt", "archive_export"}


async def test_old_events_leave_the_window(world):
    await _event(USER, weight=100.0, age=(settings.SECURITY_WINDOW_HOURS + 1) * 3600)
    score, parts = await sec.events_view(USER, now())
    assert score == 0 and parts == []


# --- сигналы -----------------------------------------------------------------------------


async def test_record_aggregates_and_flush_writes_one_row(world):
    for _ in range(5):
        signals.record(USER, "mirror_attempt")
    assert signals.pending() == 1
    assert await signals.flush() == 1
    rows = await SecurityEvent.filter(user_id=USER).values("kind", "weight", "details")
    assert rows == [{"kind": "mirror_attempt", "weight": 15.0, "details": {"count": 5}}]
    assert signals.pending() == 0


async def test_unknown_kind_is_ignored_with_error_log(world, caplog):
    signals.record(USER, "made_up")
    assert signals.pending() == 0 and "made_up" in caplog.text


async def test_staff_signals_are_not_stored(world):
    signals.record(STAFF, "mirror_attempt")
    signals.record(ROOT, "mirror_attempt")
    await signals.flush()
    assert await SecurityEvent.all().count() == 0


async def test_flush_failure_keeps_signals(world, monkeypatch):
    signals.record(USER, "archive_export", 2)

    async def boom(*a, **k):
        raise RuntimeError("db down")

    monkeypatch.setattr(SecurityEvent, "bulk_create", boom)
    assert await signals.flush() == 0
    assert signals.pending() == 1  # не потеряно


async def test_command_burst_is_only_a_signal(world, monkeypatch):
    monkeypatch.setattr(settings, "SECURITY_CMD_BURST_PER_MINUTE", 3)
    for _ in range(10):
        signals.watch_commands(USER)
    assert signals.pending() == 1  # вид cmd_burst, ничего не блокируется
    await signals.flush()
    event = await SecurityEvent.get(user_id=USER)
    assert event.kind == "cmd_burst" and event.details["count"] == 7


# --- лестница: жалоба → автозаморозка ------------------------------------------------------


async def test_first_threshold_only_complains(world, sent_admin):
    await _event(USER, weight=settings.SECURITY_COMPLAINT_SCORE + 5)
    assert await sec.evaluate(USER, now()) == "complaint"
    complaint = await SecurityComplaint.get(user_id=USER)
    assert complaint.status == "open" and complaint.events
    assert await gate.freeze_of(USER) is None  # заморозки нет
    sent_to = {_to(c) for c in sent_admin.send_message.await_args_list}
    assert sent_to == {ROOT, STAFF}  # жалоба ушла root и admin, support не получает
    text = _text(sent_admin.send_message.await_args)
    assert str(USER) in text and "rate_limited" not in text  # виды переведены


async def test_below_threshold_is_silent(world):
    await _event(USER, weight=settings.SECURITY_COMPLAINT_SCORE - 1)
    assert await sec.evaluate(USER, now()) is None
    assert await SecurityComplaint.all().count() == 0


async def test_second_threshold_does_not_freeze_before_waiting(world):
    await _event(USER, weight=settings.SECURITY_FREEZE_SCORE + 20)
    assert await sec.evaluate(USER, now()) == "complaint"
    assert await sec.evaluate(USER, now() + 1) is None  # жалоба свежая: ждём человека
    assert await gate.freeze_of(USER) is None


async def test_autofreeze_after_unanswered_complaint(world, sent_admin):
    await _event(USER, weight=settings.SECURITY_FREEZE_SCORE + 20)
    assert await sec.evaluate(USER, now()) == "complaint"
    later = now() + settings.SECURITY_FREEZE_AFTER_MINUTES * 60 + 5
    assert await sec.evaluate(USER, later) == "freeze"
    block = await gate.freeze_of(USER)
    assert block and block.code == "frozen"
    freeze = await UserFreeze.get(user_id=USER, lifted_at=None)
    assert freeze.auto and freeze.by == 0
    assert (await SecurityComplaint.get(user_id=USER)).status == "frozen"
    entry = await AdminAudit.get(action="freeze_auto")
    assert entry.actor_id == 0 and entry.target_id == USER
    users_told = [_to(c) for c in sent_admin.send_message.await_args_list]
    assert USER in users_told  # пользователь получил объяснение
    assert users_told.count(ROOT) >= 2  # жалоба и сообщение об автозаморозке


async def test_autofreeze_can_be_disabled(world, monkeypatch):
    monkeypatch.setattr(settings, "SECURITY_AUTOFREEZE", False)
    await _event(USER, weight=settings.SECURITY_FREEZE_SCORE + 20)
    await sec.evaluate(USER, now())
    later = now() + settings.SECURITY_FREEZE_AFTER_MINUTES * 60 + 5
    assert await sec.evaluate(USER, later) is None
    assert await gate.freeze_of(USER) is None


async def test_ignored_complaint_silences_complaints_and_autofreeze(world):
    await _event(USER, weight=settings.SECURITY_FREEZE_SCORE + 20)
    await sec.evaluate(USER, now())
    complaint = await SecurityComplaint.get(user_id=USER)
    await actions.ignore(ROOT, complaint.id)
    later = now() + settings.SECURITY_FREEZE_AFTER_MINUTES * 60 + 5
    assert await sec.evaluate(USER, later) is None
    assert await gate.freeze_of(USER) is None
    assert await SecurityComplaint.filter(user_id=USER).count() == 1
    assert (await AdminAudit.get(action="complaint_ignore")).actor_id == ROOT


async def test_new_complaint_after_cooldown(world):
    await _event(USER, weight=settings.SECURITY_COMPLAINT_SCORE + 5)
    await sec.evaluate(USER, now())
    old = datetime.fromtimestamp(
        now() - (settings.SECURITY_COMPLAINT_COOLDOWN_HOURS + 1) * 3600, UTC
    )
    await SecurityComplaint.filter(user_id=USER).update(created_at=old)
    assert await sec.evaluate(USER, now()) == "complaint"
    assert await SecurityComplaint.filter(user_id=USER).count() == 2


async def test_staff_and_whitelist_and_banned_are_never_scored(world):
    for uid in (STAFF, SUPPORT, ROOT):
        await _event(uid, weight=1000)
        assert await sec.evaluate(uid, now()) is None
    await service.set_label(ROOT, USER, "trusted", True)
    await _event(USER, weight=1000)
    assert await sec.evaluate(USER, now()) is None
    await service.ban(ROOT, USER2, reason=None, until=None)
    await _event(USER2, weight=1000)
    assert await sec.evaluate(USER2, now()) is None
    assert await SecurityComplaint.all().count() == 0


async def test_automation_never_bans(world):
    await _event(USER, weight=10_000)
    await sec.evaluate(USER, now())
    await sec.evaluate(USER, now() + 3600)
    assert await gate.ban_of(USER) is None


# --- действия администраторов --------------------------------------------------------------


async def test_freeze_unfreeze_are_audited_and_extend(world, sent_admin):
    until = await actions.freeze(SUPPORT, USER, hours=2, reason="spam")
    assert until > time.time() + 3600
    block = await gate.freeze_of(USER)
    assert block.code == "frozen" and block.message == "spam" and block.until == until
    longer = await actions.freeze(STAFF, USER, hours=5)
    assert longer > until  # повторная заморозка продлевает
    assert await UserFreeze.filter(user_id=USER, lifted_at=None).count() == 1
    assert await actions.unfreeze(SUPPORT, USER) == 1
    assert await gate.freeze_of(USER) is None
    actions_logged = [a.action async for a in AdminAudit.all().order_by("id")]
    assert actions_logged == ["freeze", "freeze", "unfreeze"]
    with pytest.raises(service.AdminError) as e:
        await actions.unfreeze(SUPPORT, USER)
    assert e.value.code == "not_found"


async def test_freeze_guards(world):
    for target, code in ((ROOT, "staff_target"), (STAFF, "staff_target")):
        with pytest.raises(service.AdminError) as e:
            await actions.freeze(SUPPORT, target)
        assert e.value.code == code
    with pytest.raises(service.AdminError) as e:
        await actions.freeze(SUPPORT, SUPPORT)
    assert e.value.code == "self"
    with pytest.raises(service.AdminError) as e:
        await actions.freeze(USER, USER2)  # не персонал
    assert e.value.code == "forbidden"
    with pytest.raises(service.AdminError) as e:
        await actions.freeze(ROOT, USER, hours=0)
    assert e.value.code == "bad_request"
    await service.set_label(ROOT, USER, "trusted", True)
    with pytest.raises(service.AdminError) as e:
        await actions.freeze(ROOT, USER)
    assert e.value.code == "trusted"


async def test_whitelist_is_senior_only_and_lifts_freeze(world):
    await actions.freeze(SUPPORT, USER)
    complaint = await SecurityComplaint.create(user_id=USER, score=50, status="frozen")
    with pytest.raises(service.AdminError) as e:
        await service.set_label(SUPPORT, USER, "trusted", True)  # support не может
    assert e.value.code == "forbidden"
    await service.set_label(STAFF, USER, "trusted", True)  # admin может
    assert await gate.freeze_of(USER) is None  # заморозка снята
    assert (await SecurityComplaint.get(id=complaint.id)).status == "trusted"
    assert await UserLabel.filter(user_id=USER, label="trusted").exists()


async def test_admin_throttle_counts_audit_rows_in_the_last_minute(world, monkeypatch):
    monkeypatch.setattr(settings, "ADMIN_ACTIONS_PER_MINUTE", 2)
    await service.set_label(SUPPORT, USER, "vip", True)
    await service.set_label(SUPPORT, USER, "beta", True)
    # строки старше минуты не считаются
    await AdminAudit.filter(actor_id=SUPPORT).update(
        created_at=datetime.now(UTC) - timedelta(seconds=120)
    )
    await service.set_label(SUPPORT, USER, "suspicious", True)


# --- шлюз и middleware ---------------------------------------------------------------------


async def test_gate_blocks_frozen_but_not_staff_and_expires(world):
    await actions.freeze(ROOT, USER, hours=1)
    assert (await gate.user_block(USER)).code == "frozen"
    assert await gate.paused(USER)
    assert await gate.user_block(STAFF) is None
    await UserFreeze.filter(user_id=USER).update(until=int(time.time()) - 1)
    from app.platform.ttl_cache import clear_all

    clear_all()
    assert await gate.user_block(USER) is None  # срок вышел — без ручного снятия
    assert not await gate.paused(USER)


async def test_ban_wins_over_freeze(world):
    await actions.freeze(ROOT, USER)
    await service.ban(ROOT, USER, reason=None, until=None)
    assert (await gate.user_block(USER)).code == "banned"


async def test_middleware_frozen_dm_gets_notice_with_support_button(world, monkeypatch):
    from app.features.admin import middleware

    middleware._noticed.clear()
    monkeypatch.setattr(settings, "SUPPORT_URL", "https://t.me/help")
    await actions.freeze(ROOT, USER, reason="spam <b>")
    result, _, bot = await _run(_dm(USER))
    assert result is None and bot.send_message.call_count == 1
    kwargs = bot.send_message.call_args.kwargs
    assert "spam &lt;b&gt;" in bot.send_message.call_args.args[1]
    assert kwargs["reply_markup"].inline_keyboard[0][0].url == "https://t.me/help"
    _, _, bot = await _run(_dm(USER))
    assert not bot.send_message.called  # не чаще раза в 6 часов


async def test_middleware_frozen_owner_business_updates_pass_restricted(world):
    """В отличие от бана, бизнес-апдейты замороженного НЕ отбрасываются: архив пишется."""
    await actions.freeze(ROOT, OWNER_ID)
    result, seen, _ = await _run(_biz())
    assert result == "passed" and seen["data"]["restricted"] == "frozen"


async def frozen_message(message, bot):
    """Сообщение через настоящую цепочку, как после `AccessMiddleware` для замороженного."""
    from app.platform.telegram.pipeline import router

    return await router.propagate_event(
        "business_message", message, bot=bot, restricted="frozen"
    )


async def test_frozen_owner_archive_keeps_recording_commands_stop(
    connection, bot, monkeypatch
):
    calls = []

    async def handler(ctx):
        calls.append(ctx)

    monkeypatch.setattr(registry.find("ping"), "handler", handler)
    incoming = make_message("привет", chat_id=7, from_id=7)
    await frozen_message(incoming, bot)
    assert await get_history_entry(CONNECTION_ID, 7, incoming.message_id) is not None
    await frozen_message(make_message(".ping", chat_id=7, from_id=OWNER_ID), bot)
    assert calls == []  # команды стоят
    await on_business_message(make_message(".ping", chat_id=7, from_id=OWNER_ID), bot)
    assert len(calls) == 1  # без заморозки — работают


async def test_middleware_dm_rate_limit_drops_and_records(world, monkeypatch):
    monkeypatch.setattr(settings, "SECURITY_DM_PER_MINUTE", 3)
    for _ in range(3):
        result, _, _ = await _run(_dm(USER))
        assert result == "passed"
    result, _, bot = await _run(_dm(USER))
    assert result is None
    assert signals.pending() == 1
    result, _, _ = await _run(_dm(STAFF))  # персонал не ограничивается
    assert result == "passed"


async def test_limiter_window_and_rejections_do_not_extend(monkeypatch):
    clock = [100.0]
    monkeypatch.setattr(limiter.time, "monotonic", lambda: clock[0])
    assert limiter.hit("s", 1, 2, 60) is None
    clock[0] += 10
    assert limiter.hit("s", 1, 2, 60) is None
    assert limiter.hit("s", 1, 2, 60) == 50  # отказ: ждать до освобождения окна
    clock[0] += 10
    assert limiter.hit("s", 1, 2, 60) == 40  # отказы окно не продлили
    clock[0] += 41
    assert limiter.hit("s", 1, 2, 60) is None
    assert limiter.hit("s", 2, 2, 60) is None  # другой человек — отдельное окно
    assert limiter.hit("s", 1, 0, 60) is None  # 0 = без ограничения


# --- REST ----------------------------------------------------------------------------------


@pytest_asyncio.fixture
async def api(world, monkeypatch):
    from app.features.admin import activity

    monkeypatch.setattr(activity, "due", lambda user_id: False)
    app = FastAPI()
    install_error_handlers(app)
    app.include_router(setup_routers(), prefix="/api")
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
        client.app = app
        yield client


async def test_api_rate_limit_returns_429_with_retry_after(api, monkeypatch):
    monkeypatch.setattr(settings, "SECURITY_API_PER_MINUTE", 3)
    headers = init_data_headers(USER)
    for _ in range(3):
        assert (
            await api.get("/api/admin/overview", headers=headers)
        ).status_code == 404
    response = await api.get("/api/admin/overview", headers=headers)
    assert response.status_code == 429
    body = response.json()
    assert body["code"] == "rate_limited" and body["retry_after"] >= 1
    assert signals.pending() == 1


async def test_api_staff_is_not_rate_limited(api, monkeypatch):
    monkeypatch.setattr(settings, "SECURITY_API_PER_MINUTE", 2)
    for _ in range(6):
        response = await api.get("/api/admin/me", headers=init_data_headers(ROOT))
        assert response.status_code == 200


async def test_api_frozen_user_gets_frozen_code_with_until(api):
    until = await actions.freeze(ROOT, USER, reason="spam")
    response = await api.get("/api/admin/me", headers=init_data_headers(USER))
    assert response.status_code == 403
    body = response.json()
    assert body["code"] == "frozen" and body["until"] == until
    assert body["message"] == "spam"


async def test_api_freeze_unfreeze_permissions_and_card(api):
    support = init_data_headers(SUPPORT)
    ok = await api.post(
        f"/api/admin/users/{USER}/freeze",
        headers=support,
        json={"hours": 3, "reason": "x"},
    )
    assert ok.status_code == 200 and ok.json()["until"] > time.time()
    card = (await api.get(f"/api/admin/users/{USER}", headers=support)).json()
    assert card["freeze"]["until"] == ok.json()["until"] and not card["freeze"]["auto"]
    assert card["security"] == {"score": 0.0, "events": []}
    stranger = init_data_headers(USER2)
    for path in ("freeze", "unfreeze"):
        denied = await api.post(
            f"/api/admin/users/{USER}/{path}", headers=stranger, json={}
        )
        assert denied.status_code == 404  # не персонал: панели «нет»
    assert (
        await api.post(f"/api/admin/users/{ROOT}/freeze", headers=support, json={})
    ).status_code == 409  # root заморозить нельзя
    assert (
        await api.post(
            f"/api/admin/users/{USER}/freeze", headers=support, json={"hours": 9999}
        )
    ).status_code == 422
    assert (
        await api.post(f"/api/admin/users/{USER}/unfreeze", headers=support)
    ).json() == {"count": 1}
    whitelist = await api.put(
        f"/api/admin/users/{USER}/labels/trusted",
        headers=support,
        json={"on": True},
    )
    assert whitelist.status_code == 403  # белый список — только root и admin


async def test_every_admin_route_rejects_non_staff(api):
    """Админ-действия проверяются на сервере, а не скрытием кнопок: ни один маршрут
    `/api/admin/*` не отвечает не-персоналу ничем, кроме 404."""
    from app.features.admin.api import router

    app_routes = [
        SimpleNamespace(path="/api" + r.path, methods=r.methods)
        for r in router.routes
        if r.path.startswith("/admin") and r.path != "/admin/me"
    ]
    assert app_routes
    headers = init_data_headers(USER2)
    for route in app_routes:
        path = route.path.replace("{user_id}", "1").replace("{name}", "linkscan")
        path = path.replace("{label}", "vip")
        for method in route.methods - {"HEAD", "OPTIONS"}:
            response = await api.request(method, path, headers=headers, json={})
            assert response.status_code in (404, 422), (method, route.path)


# --- карточка в боте -----------------------------------------------------------------------


async def test_card_in_bot_shows_freeze_and_buttons(world):
    from app.features.admin import screens

    text, markup = await screens.card(USER, "support", "ru")
    flat = [b.callback_data for row in markup.inline_keyboard for b in row]
    assert f"sec:fr:{USER}" in flat and "Заморозка: нет" in text
    await actions.freeze(SUPPORT, USER, hours=1)
    text, markup = await screens.card(USER, "support", "ru")
    flat = [b.callback_data for row in markup.inline_keyboard for b in row]
    assert f"sec:un:{USER}" in flat and "Заморозка: до" in text
    _, markup = await screens.card(STAFF, "support", "ru")  # персонал не замораживается
    assert not any(
        (b.callback_data or "").startswith("sec:fr")
        for row in markup.inline_keyboard
        for b in row
    )


async def test_complaint_buttons_follow_state(world):
    complaint = await SecurityComplaint.create(
        user_id=USER,
        score=40,
        events=[{"kind": "rate_limited", "count": 9, "weight": 9}],
    )

    async def data():
        _, markup = await sec_screens.complaint_view(complaint.id, "ru")
        return {b.callback_data for row in markup.inline_keyboard for b in row}

    cid, uid = complaint.id, USER
    assert await data() == {
        f"sec:fr:{uid}:{cid}",
        f"adm:ban:{uid}",
        f"sec:wl:{uid}:{cid}",
        f"sec:ig:{cid}",
        f"adm:u:{uid}",
    }
    await actions.freeze(ROOT, USER, complaint_id=cid)
    assert await data() == {
        f"sec:un:{uid}:{cid}",
        f"adm:ban:{uid}",
        f"sec:wl:{uid}:{cid}",
        f"adm:u:{uid}",
    }
    assert await sec_screens.complaint_view(999999, "ru") is None


async def test_bot_callbacks_check_role_every_press(world):
    from app.features.security import bot as sec_bot

    async def press(user_id, data):
        message = SimpleNamespace(edit_text=AsyncMock())
        cq = SimpleNamespace(
            from_user=SimpleNamespace(id=user_id),
            data=data,
            message=message,
            answer=AsyncMock(),
        )
        await sec_bot.on_button(cq)
        return cq, message

    cq, _ = await press(USER2, f"sec:fr:{USER}")
    assert cq.answer.await_args.kwargs.get("show_alert")  # не персонал: отказ
    assert await gate.freeze_of(USER) is None
    cq, message = await press(SUPPORT, f"sec:fr:{USER}")
    assert await gate.freeze_of(USER) is not None and message.edit_text.await_count == 1
    cq, _ = await press(SUPPORT, f"sec:wl:{USER}")  # support: белый список запрещён
    assert cq.answer.await_args.kwargs.get("show_alert")
    cq, _ = await press(STAFF, f"sec:wl:{USER}")  # admin — можно, снимает заморозку
    assert await gate.freeze_of(USER) is None
    complaint = await SecurityComplaint.create(user_id=USER2, score=40)
    await press(ROOT, f"sec:ig:{complaint.id}")
    assert (await SecurityComplaint.get(id=complaint.id)).status == "ignored"


# --- очистка и слои ------------------------------------------------------------------------


async def test_retention_closes_expired_freezes_and_purges_events(world):
    await UserFreeze.create(user_id=USER, until=int(now()) - 10, by=ROOT)
    await UserFreeze.create(user_id=USER2, until=int(now()) + 3600, by=ROOT)
    assert await close_expired_freezes(now()) == 1
    assert await UserFreeze.filter(lifted_at=None).count() == 1
    await _event(USER, age=(settings.SECURITY_EVENTS_RETENTION_DAYS + 1) * 86400)
    await _event(USER2)
    assert await purge_events(time.time()) == 1
    assert await SecurityEvent.all().count() == 1


async def test_security_layer_never_reads_message_content():
    """Сигналы и жалобы — только виды и счётчики: ни vault, ни архива, ни истории."""
    forbidden = (
        "open_row",
        "open_value",
        "history.service",
        "history.queries",
        "archive.queries",
        "archive.service",
        "MessageHistory",
        "ArchiveLog",
        "message_history",
        "archive_log",
        "vault",
    )
    root = (
        Path(__file__).resolve().parents[1] / "app/features/security"  # noqa: ASYNC240
    )
    for path in root.rglob("*.py"):
        source = path.read_text(encoding="utf-8")
        for word in forbidden:
            assert word not in source, f"{path.name}: {word}"


async def test_security_logic_layers_do_not_import_aiogram():
    root = (
        Path(__file__).resolve().parents[1] / "app/features/security"  # noqa: ASYNC240
    )
    for name in ("service.py", "actions.py", "signals.py", "scoring.py", "limiter.py"):
        source = (root / name).read_text(encoding="utf-8")
        assert "import aiogram" not in source and "from aiogram" not in source, name

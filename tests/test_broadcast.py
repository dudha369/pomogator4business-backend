"""Рассылки (задача 31): содержимое, сегменты, сервис."""

import time
from datetime import UTC, datetime, timedelta

import pytest
import pytest_asyncio

from app.features.admin import gate, service
from app.features.admin.models import AdminAudit, AdminUser, Ban, UserFreeze, UserLabel
from app.features.broadcast import content, segments
from app.features.broadcast import service as bc
from app.features.broadcast.models import Broadcast, BroadcastClick, BroadcastDelivery
from app.features.limits.models import OwnerPlan
from app.features.menu.models import BotUser
from app.platform.emoji import strip_tags
from app.platform.ttl_cache import clear_all
from config import settings
from db.models.user_locale import UserLocale
from tests.conftest import OWNER_ID

ADMIN, SUPPORT = OWNER_ID, 1002
USERS = list(range(3001, 3011))  # 10 обычных пользователей


@pytest_asyncio.fixture
async def world(connection, monkeypatch):
    monkeypatch.setattr(settings, "ADMIN_USER_IDS", str(ADMIN))
    now = datetime.now(UTC)
    for uid in (ADMIN, SUPPORT, *USERS):
        await BotUser.get_or_create(
            user_id=uid, defaults={"first_seen": now, "last_seen": now}
        )
    await AdminUser.create(user_id=SUPPORT, role="support", added_by=ADMIN)
    clear_all()
    service.set_emitter(None)
    yield
    clear_all()


def _classic(text="Привет"):
    return {"text": text}


# --- содержимое ---------------------------------------------------------------------------


def test_classic_needs_text_or_media():
    with pytest.raises(content.ContentError) as e:
        content.validate_body("classic", {"text": "  "})
    assert e.value.code == "empty"


def test_caption_limit_with_media():
    media = {"type": "photo", "file_id": "AgACAgI-xxx"}
    with pytest.raises(content.ContentError) as e:
        content.validate_body("classic", {"text": "x" * 1025, "media": media})
    assert e.value.code == "caption_too_long"
    ok = content.validate_body("classic", {"text": "x" * 1024, "media": media})
    assert ok["media"]["type"] == "photo"


def test_rich_collage_needs_visual_media():
    doc = {"type": "document", "file_id": "BQACAgI-1"}
    photo = {"type": "photo", "file_id": "AgACAgI-1"}
    block = {"t": "media", "items": [photo, doc], "layout": "collage"}
    with pytest.raises(content.ContentError) as e:
        content.validate_body("rich", {"blocks": [block]})
    assert e.value.code == "bad_layout"
    block["items"] = [photo, {"type": "photo", "file_id": "AgACAgI-2"}]
    assert content.validate_body("rich", {"blocks": [block]})


def test_rich_rejects_voice():
    block = {"t": "media", "items": [{"type": "voice", "file_id": "AwACAgI-1"}]}
    with pytest.raises(content.ContentError) as e:
        content.validate_body("rich", {"blocks": [block]})
    assert e.value.code == "rich_voice"


def test_button_rules():
    with pytest.raises(content.ContentError):
        content.validate_buttons(
            [[{"text": "a", "kind": "url", "url": "javascript:1"}]]
        )
    with pytest.raises(content.ContentError):
        content.validate_buttons([[{"text": "a", "kind": "cb", "action": "rm -rf"}]])
    with pytest.raises(content.ContentError):
        content.validate_buttons([[{"text": "a", "kind": "web", "route": "//evil"}]])
    too_many = [[{"text": str(i), "kind": "cb", "action": "ack"}] for i in range(9)]
    with pytest.raises(content.ContentError):
        content.validate_buttons(too_many)


def test_button_lines_parser():
    rows = content.parse_button_lines(
        "+Ок | act:ack=Спасибо ; Тариф | web:/plan\nСайт | https://example.com"
    )
    assert rows[0][0] == {
        "text": "Ок",
        "style": "success",
        "kind": "cb",
        "action": "ack",
        "reply": "Спасибо",
    }
    assert rows[0][1]["route"] == "/plan" and rows[1][0]["url"].startswith("https")
    with pytest.raises(content.ContentError):
        content.parse_button_lines("без разделителя")


# --- сегменты -----------------------------------------------------------------------------


async def test_empty_segment_is_not_everyone(world):
    with pytest.raises(segments.SegmentError):
        segments.parse({"mode": "filter"})
    with pytest.raises(segments.SegmentError):
        segments.parse({"mode": "list"})
    assert segments.parse({"mode": "all"}).mode == "all"


async def test_filters_and_auto_exclusions(world):
    await UserLocale.create(owner_id=USERS[0], locale="en")
    await UserLocale.create(owner_id=USERS[1], locale="en")
    await Ban.create(user_id=USERS[0], by=ADMIN, until=None)
    await UserFreeze.create(user_id=USERS[1], by=ADMIN, until=int(time.time()) + 3600)
    await BotUser.filter(user_id=USERS[2]).update(bot_blocked_at=datetime.now(UTC))
    await UserLocale.create(owner_id=USERS[2], locale="en")
    await UserLocale.create(owner_id=USERS[3], locale="en")
    clear_all()
    res = await segments.resolve(segments.parse({"languages": ["en"]}))
    assert res.ids == [USERS[3]]
    assert res.auto_excluded == {"banned": 1, "frozen": 1, "blocked": 1}


async def test_include_never_overrides_auto_exclusion(world):
    await Ban.create(user_id=USERS[0], by=ADMIN, until=None)
    clear_all()
    seg = segments.parse({"mode": "list", "include": [USERS[0], USERS[1]]})
    assert (await segments.resolve(seg)).ids == [USERS[1]]


async def test_include_adds_and_exclude_removes(world):
    await UserLocale.create(owner_id=USERS[0], locale="uk")
    seg = segments.parse(
        {"languages": ["uk"], "include": [USERS[5]], "exclude": [USERS[0]]}
    )
    res = await segments.resolve(seg)
    assert res.ids == [USERS[5]] and res.manual_excluded == 1


async def test_plan_and_label_and_activity(world):
    await OwnerPlan.create(
        owner_id=USERS[0],
        plan="pro",
        expires_at=int(time.time()) + 999,
        source="payment",
    )
    await OwnerPlan.create(
        owner_id=USERS[1], plan="pro", expires_at=int(time.time()) - 5, source="payment"
    )
    await UserLabel.create(user_id=USERS[0], label="vip", by=ADMIN)
    await BotUser.filter(user_id=USERS[2]).update(
        last_seen=datetime.now(UTC) - timedelta(days=40)
    )
    assert (await segments.resolve(segments.parse({"plans": ["pro"]}))).ids == [
        USERS[0]
    ]
    assert (await segments.resolve(segments.parse({"labels": ["vip"]}))).ids == [
        USERS[0]
    ]
    inactive = await segments.resolve(segments.parse({"inactive_days": 30}))
    assert inactive.ids == [USERS[2]]


async def test_sample_is_deterministic_and_proportional(world):
    seg = segments.parse({"mode": "all", "sample_percent": 50})
    a = (await segments.resolve(seg, salt=7)).ids
    b = (await segments.resolve(seg, salt=7)).ids
    c = (await segments.resolve(seg, salt=8)).ids
    assert a == b and 0 < len(a) < len(USERS) + 2
    assert a != c or len(a) == 0


async def test_prev_broadcast_outcome(world):
    row = await Broadcast.create(format="classic", body=_classic(), created_by=ADMIN)
    for uid, st in ((USERS[0], "sent"), (USERS[1], "sent"), (USERS[2], "failed")):
        await BroadcastDelivery.create(broadcast_id=row.id, user_id=uid, status=st)
    await BroadcastClick.create(broadcast_id=row.id, btn=0, user_id=USERS[0])
    ref = lambda outcome: segments.parse(  # noqa: E731
        {"prev": {"id": row.id, "outcome": outcome}}
    )
    assert (await segments.resolve(ref("not_sent"))).ids == [USERS[2]]
    assert (await segments.resolve(ref("clicked"))).ids == [USERS[0]]
    assert (await segments.resolve(ref("not_clicked"))).ids == [USERS[1]]


async def test_resolve_users_by_id_and_username(world):
    await BotUser.filter(user_id=USERS[0]).update(username="alice")
    ids, unknown = await segments.resolve_users(
        [str(USERS[1]), "@Alice", "@nobody", "999999"]
    )
    assert set(ids) == {USERS[1], USERS[0]}
    assert set(unknown) == {"@nobody", "999999"}


# --- сервис -------------------------------------------------------------------------------


async def _draft(**kw):
    kw.setdefault("title", "t")
    kw.setdefault("fmt", "classic")
    kw.setdefault("body", _classic())
    kw.setdefault("segment", {"mode": "all"})
    return await bc.create(ADMIN, **kw)


async def test_support_cannot_create_but_can_view(world):
    with pytest.raises(service.AdminError) as e:
        await bc.create(SUPPORT, title="x", fmt="classic", body=_classic())
    assert e.value.code == "forbidden"
    bid = await _draft()
    assert (await bc.preview(bid))["count"] == len(USERS) + 2
    assert (await bc.listing())[0]["id"] == bid


async def test_create_validates_and_audits(world):
    with pytest.raises(bc.BroadcastError) as e:
        await bc.create(ADMIN, title="x", fmt="classic", body={"text": ""})
    assert e.value.reason == "empty"
    bid = await _draft()
    log = await AdminAudit.filter(action="broadcast_create").first()
    assert log.details == {"id": bid, "format": "classic"}  # без текста


async def test_start_requires_recipients_and_edits_only_drafts(world):
    empty = await _draft(segment={"mode": "list", "include": [USERS[0]]})
    await Ban.create(user_id=USERS[0], by=ADMIN, until=None)
    clear_all()
    with pytest.raises(bc.BroadcastError) as e:
        await bc.start(ADMIN, empty)
    assert e.value.reason == "no_recipients"
    bid = await _draft()
    await bc.start(ADMIN, bid)
    with pytest.raises(bc.BroadcastError):
        await bc.update(ADMIN, bid, title="new")
    with pytest.raises(bc.BroadcastError):
        await bc.start(ADMIN, bid)  # второй пуск


async def test_materialize_pause_resume_cancel(world):
    bid = await _draft()
    await bc.start(ADMIN, bid)
    started = await bc.activate_due()
    assert [r.id for r in started] == [bid]
    assert await bc.activate_due() == []  # второй воркер ничего не перехватит
    row = await Broadcast.get(id=bid)
    assert await bc.materialize(row) == len(USERS) + 2
    await bc.pause(ADMIN, bid)
    await bc.resume(ADMIN, bid)
    skipped = await bc.cancel(ADMIN, bid)
    assert skipped == len(USERS) + 2
    assert (await Broadcast.get(id=bid)).status == "cancelled"


async def test_scheduled_waits_for_time(world):
    bid = await _draft()
    await bc.start(ADMIN, bid, scheduled_at=int(time.time()) + 3600)
    assert await bc.activate_due() == []
    assert [r.id for r in await bc.activate_due(time.time() + 7200)] == [bid]


async def test_dry_run_targets_only_the_actor(world):
    bid = await _draft()
    clone, would = await bc.dry_run(ADMIN, bid)
    assert would == len(USERS) + 2
    [row] = await bc.activate_due()
    assert row.id == clone
    assert await bc.materialize(row) == 1
    ids = await BroadcastDelivery.filter(broadcast_id=clone).values_list(
        "user_id", flat=True
    )
    assert ids == [ADMIN]
    rep = await bc.report(clone)
    assert rep["dry_run"] and rep["would_send"] == len(USERS) + 2


async def test_retry_only_failed(world):
    bid = await _draft()
    await Broadcast.filter(id=bid).update(status="done", failed=2, blocked=1)
    await BroadcastDelivery.create(broadcast_id=bid, user_id=USERS[0], status="failed")
    await BroadcastDelivery.create(broadcast_id=bid, user_id=USERS[1], status="failed")
    await BroadcastDelivery.create(broadcast_id=bid, user_id=USERS[2], status="blocked")
    assert await bc.retry_failed(ADMIN, bid) == 2
    assert (
        await BroadcastDelivery.filter(broadcast_id=bid, status="pending").count() == 2
    )
    assert (
        await BroadcastDelivery.filter(broadcast_id=bid, status="blocked").count() == 1
    )
    assert (await Broadcast.get(id=bid)).failed == 0


async def test_frozen_unfrozen_check_uses_gate(world):
    assert USERS[0] not in await gate.active_bans()


# --- воркер доставки ----------------------------------------------------------------------

import types  # noqa: E402

import httpx  # noqa: E402
from aiogram.exceptions import (  # noqa: E402
    TelegramBadRequest,
    TelegramForbiddenError,
    TelegramRetryAfter,
)
from aiogram.methods import SendMessage  # noqa: E402
from fastapi import FastAPI  # noqa: E402

from app.features.broadcast import announce, bot_cb, sender  # noqa: E402
from app.platform.api import setup_routers  # noqa: E402
from app.platform.api.errors import install_error_handlers  # noqa: E402
from tests.conftest import init_data_headers  # noqa: E402

_M = SendMessage(chat_id=1, text="x")


class BcBot:
    """Записывает отправки рассылки; `raises[user_id]` — исключение для этого получателя."""

    def __init__(self):
        self.calls: list[tuple[str, dict]] = []
        self.raises: dict[int, Exception] = {}
        self.rich_error: Exception | None = None

    def _go(self, name, kwargs):
        uid = kwargs["chat_id"]
        if uid in self.raises:
            raise self.raises[uid]
        self.calls.append((name, kwargs))
        return types.SimpleNamespace(message_id=1)

    async def send_message(self, **kw):
        return self._go("message", kw)

    async def send_photo(self, **kw):
        return self._go("photo", kw)

    async def send_rich_message(self, **kw):
        if self.rich_error:
            raise self.rich_error
        return self._go("rich", kw)


@pytest.fixture(autouse=True)
def _no_sleep(monkeypatch):
    async def instant(_):
        return None

    monkeypatch.setattr(sender.asyncio, "sleep", instant)


async def _running(**kw) -> Broadcast:
    bid = await _draft(**kw)
    await bc.start(ADMIN, bid)
    [row] = await bc.activate_due()
    await bc.materialize(row)
    return await Broadcast.get(id=bid)


async def _counts(bid) -> dict:
    out: dict = {}
    for s in await BroadcastDelivery.filter(broadcast_id=bid).values_list(
        "status", flat=True
    ):
        out[s] = out.get(s, 0) + 1
    return out


async def test_worker_delivers_to_everyone_and_finishes(world):
    row = await _running(segment={"mode": "list", "include": USERS[:3]})
    bot = BcBot()
    while await sender.tick(bot):
        pass
    done = await Broadcast.get(id=row.id)
    assert (done.status, done.sent) == ("done", 3)
    assert sorted(k["chat_id"] for _, k in bot.calls) == USERS[:3]
    assert bot.calls[0][1]["parse_mode"] == "html"


async def test_media_and_buttons_are_sent(world):
    media = {"type": "photo", "file_id": "AgACAgI-xx"}
    buttons = [[{"text": "Ок", "kind": "cb", "action": "ack"}]]
    row = await _running(
        body={"text": "cap", "media": media},
        buttons=buttons,
        segment={"mode": "list", "include": [USERS[0]]},
    )
    bot = BcBot()
    await sender.run_batch(bot, row)
    name, kw = bot.calls[0]
    assert name == "photo" and kw["photo"] == "AgACAgI-xx" and kw["caption"] == "cap"
    assert kw["reply_markup"].inline_keyboard[0][0].callback_data == f"bc:{row.id}:0"


async def test_forbidden_marks_blocked_and_excludes_next_time(world):
    row = await _running(segment={"mode": "list", "include": USERS[:2]})
    bot = BcBot()
    bot.raises[USERS[0]] = TelegramForbiddenError(
        _M, "Forbidden: bot was blocked by the user"
    )
    await sender.run_batch(bot, row)
    assert await _counts(row.id) == {"blocked": 1, "sent": 1}
    assert (await BotUser.get(user_id=USERS[0])).bot_blocked_at is not None
    clear_all()
    res = await segments.resolve(segments.parse({"mode": "all"}))
    assert USERS[0] not in res.ids and res.auto_excluded["blocked"] == 1


async def test_retry_after_returns_row_to_queue(world):
    row = await _running(segment={"mode": "list", "include": [USERS[0]]})
    bot = BcBot()
    bot.raises[USERS[0]] = TelegramRetryAfter(_M, "Too Many Requests", 3)
    await sender.run_batch(bot, row)
    assert await _counts(row.id) == {"pending": 1}
    bot.raises.clear()
    await sender.run_batch(bot, row)
    assert await _counts(row.id) == {"sent": 1}


async def test_ban_after_start_skips_recipient(world):
    row = await _running(segment={"mode": "list", "include": USERS[:2]})
    await Ban.create(user_id=USERS[0], by=ADMIN, until=None)
    clear_all()
    bot = BcBot()
    await sender.run_batch(bot, row)
    assert await _counts(row.id) == {"skipped": 1, "sent": 1}
    assert [k["chat_id"] for _, k in bot.calls] == [USERS[1]]


async def test_rich_falls_back_to_classic(world):
    body = {"blocks": [{"t": "text", "html": "<b>Привет</b>"}]}
    row = await _running(
        fmt="rich", body=body, segment={"mode": "list", "include": [USERS[0]]}
    )
    bot = BcBot()
    bot.rich_error = TelegramBadRequest(_M, "Bad Request: rich message is invalid")
    await sender.run_batch(bot, row)
    assert [n for n, _ in bot.calls] == ["message"]
    assert (await Broadcast.get(id=row.id)).rich_fallback == 1


async def test_autopause_on_repeated_setup_errors(world, monkeypatch):
    monkeypatch.setattr(settings, "BROADCAST_AUTOPAUSE_ERRORS", 3)
    notified = []

    async def fake(row, reason):
        notified.append(reason)

    from app.features.broadcast import notify

    monkeypatch.setattr(notify, "autopaused", fake)
    row = await _running(segment={"mode": "list", "include": USERS[:5]})
    bot = BcBot()
    for u in USERS[:5]:
        bot.raises[u] = TelegramBadRequest(_M, "Bad Request: can't parse entities")
    await sender.run_batch(bot, row)
    cur = await Broadcast.get(id=row.id)
    assert cur.status == "paused" and cur.pause_reason == "setup_errors"
    assert notified == ["setup_errors"]


async def test_stale_sending_is_failed_not_resent(world):
    row = await _running(segment={"mode": "list", "include": [USERS[0]]})
    long_ago = datetime.now(UTC) - timedelta(minutes=30)
    await BroadcastDelivery.filter(broadcast_id=row.id).update(
        status="sending", claimed_at=long_ago
    )
    bot = BcBot()
    await sender.run_batch(bot, row)
    assert bot.calls == []
    assert await _counts(row.id) == {"failed": 1}
    assert (await Broadcast.get(id=row.id)).failed == 1


async def test_fresh_sending_belongs_to_another_process(world):
    row = await _running(segment={"mode": "list", "include": [USERS[0]]})
    await BroadcastDelivery.filter(broadcast_id=row.id).update(
        status="sending", claimed_at=datetime.now(UTC)
    )
    await sender.run_batch(BcBot(), row)
    assert await _counts(row.id) == {"sending": 1}  # не трогаем: идёт у соседа


async def test_test_send_goes_only_to_actor_and_is_audited(world):
    from app.features.broadcast import actions

    bid = await _draft()
    bot = BcBot()
    assert await actions.send_test(ADMIN, bid, bot=bot) == "sent"
    assert [k["chat_id"] for _, k in bot.calls] == [ADMIN]
    assert await BroadcastDelivery.filter(broadcast_id=bid).count() == 0
    assert await AdminAudit.filter(action="broadcast_test").count() == 1


# --- кнопки -------------------------------------------------------------------------------


async def test_click_counts_once_per_user_and_button(world):
    bid = await _draft(buttons=[[{"text": "Ок", "kind": "cb", "action": "ack"}]])
    assert await bot_cb.record_click(bid, 0, USERS[0]) is True
    assert await bot_cb.record_click(bid, 0, USERS[0]) is False
    await bot_cb.record_click(bid, 0, USERS[1])
    rep = await bc.report(bid)
    assert rep["buttons"] == [{"n": 0, "text": "Ок", "kind": "cb", "clicks": 2}]


async def test_blocked_flag_clears_when_user_writes(world):
    from app.features.menu import queries

    await BotUser.filter(user_id=USERS[0]).update(bot_blocked_at=datetime.now(UTC))
    await queries.touch(USERS[0], datetime.now(UTC))
    assert (await BotUser.get(user_id=USERS[0])).bot_blocked_at is None


# --- объявление ---------------------------------------------------------------------------


async def test_announcement_lifecycle(world):
    await announce.set_announcement(
        ADMIN,
        {"ru": "Скоро перерыв", "en": "Maintenance soon"},
        until=int(time.time()) + 3600,
    )
    assert (await announce.current("en"))["text"] == "Maintenance soon"
    assert (await announce.current("uk"))[
        "text"
    ] == "Скоро перерыв"  # нет перевода — русский
    assert await announce.current("ru", now=time.time() + 7200) is None  # срок вышел
    await announce.clear(ADMIN)
    assert await announce.current("ru") is None
    with pytest.raises(service.AdminError):
        await announce.set_announcement(SUPPORT, {"ru": "x"}, until=None)


async def test_announcement_shown_in_main_menu(world):
    from app.features.menu import screens

    await announce.set_announcement(
        ADMIN, {"ru": "Важное <b>объявление</b>"}, until=None
    )
    ctx = types.SimpleNamespace(locale="ru")
    line = await screens._announcement(ctx)
    assert strip_tags(line).startswith("📣") and "&lt;b&gt;" in line  # экранировано


# --- REST ---------------------------------------------------------------------------------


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


async def test_rest_create_preview_start_flow(api):
    root, support = init_data_headers(ADMIN), init_data_headers(SUPPORT)
    payload = {
        "title": "t",
        "format": "classic",
        "body": {"text": "hi"},
        "segment": {"mode": "all"},
    }
    assert (
        await api.post("/api/admin/broadcasts", headers=support, json=payload)
    ).status_code == 403
    r = await api.post("/api/admin/broadcasts", headers=root, json=payload)
    bid = r.json()["id"]
    pv = await api.post(
        f"/api/admin/broadcasts/{bid}/preview", headers=support, json={}
    )
    assert pv.status_code == 200 and pv.json()["count"] == len(USERS) + 2
    assert (
        await api.post(f"/api/admin/broadcasts/{bid}/start", headers=root, json={})
    ).status_code == 400
    ok = await api.post(
        f"/api/admin/broadcasts/{bid}/start", headers=root, json={"confirm": True}
    )
    assert ok.status_code == 200
    detail = (await api.get(f"/api/admin/broadcasts/{bid}", headers=support)).json()
    assert detail["status"] == "scheduled" and detail["report"]["total"] == 0


async def test_rest_reports_bad_content_reason(api):
    bad = {"title": "t", "format": "classic", "body": {"text": ""}}
    r = await api.post(
        "/api/admin/broadcasts", headers=init_data_headers(ADMIN), json=bad
    )
    assert r.status_code == 400 and r.json()["reason"] == "empty"


async def test_rest_media_upload_uses_main_bot(api, monkeypatch):
    from app.features.broadcast import actions

    class UploadBot:
        async def send_photo(self, chat_id, photo):
            self.sent = (chat_id, photo.filename)
            return types.SimpleNamespace(
                message_id=5,
                photo=[
                    types.SimpleNamespace(file_id="small"),
                    types.SimpleNamespace(file_id="BIG-file-id"),
                ],
            )

        async def delete_message(self, chat_id, message_id):
            self.deleted = message_id

    bot = UploadBot()
    monkeypatch.setattr(actions, "_bot", lambda: bot)
    r = await api.post(
        "/api/admin/broadcasts/media?name=a.png",
        headers={**init_data_headers(ADMIN), "content-type": "image/png"},
        content=b"\x89PNG-bytes",
    )
    assert r.status_code == 200
    assert r.json() == {
        "type": "photo",
        "file_id": "BIG-file-id",
        "name": "a.png",
        "size": 10,
    }
    assert bot.deleted == 5 and bot.sent == (ADMIN, "a.png")


async def test_resolve_users_endpoint(api):
    await BotUser.filter(user_id=USERS[0]).update(username="alice")
    r = await api.post(
        "/api/admin/broadcasts/resolve-users",
        headers=init_data_headers(SUPPORT),
        json={"tokens": ["@alice", "@ghost"]},
    )
    assert r.json() == {"ids": [USERS[0]], "unknown": ["@ghost"]}


# --- слои и тексты ------------------------------------------------------------------------


def test_broadcast_layer_never_reads_message_content():
    import pathlib
    import re

    root = pathlib.Path(__file__).resolve().parent.parent / "app/features/broadcast"
    for path in root.glob("*.py"):
        src = path.read_text(encoding="utf-8")
        for banned in (
            "features.vault",
            "features.history",
            "features.archive.queries",
        ):
            assert not re.search(
                rf"^\s*(from|import) .*{re.escape(banned)}", src, re.M
            ), (path.name, banned)


def test_pure_modules_do_not_import_aiogram():
    import pathlib
    import re

    root = pathlib.Path(__file__).resolve().parent.parent / "app/features/broadcast"
    for name in ("content", "segments", "service", "announce", "texts"):
        src = (root / f"{name}.py").read_text(encoding="utf-8")
        assert not re.search(r"^\s*(from|import) aiogram", src, re.M), name


def test_broadcast_texts_complete_in_all_languages():
    import glob
    import pathlib
    import re

    from app.platform.i18n import LOCALES

    used: set[str] = set()
    for path in glob.glob("app/features/broadcast/*.py"):
        used |= set(
            re.findall(
                r'"(bc\.[a-z0-9_.]+[a-z0-9_])"',
                pathlib.Path(path).read_text(encoding="utf-8"),
            )
        )
    for loc in ("ru", "en", "uk"):
        missing = sorted(k for k in used if k not in LOCALES[loc])
        assert not missing, (loc, missing)


def test_every_status_and_error_has_text():
    from app.platform.i18n import LOCALES

    for st in ("draft", "scheduled", "running", "paused", "done", "cancelled"):
        assert f"bc.status.{st}" in LOCALES["ru"]
    for loc in ("en", "uk"):
        assert {k for k in LOCALES["ru"] if k.startswith("bc.")} == {
            k for k in LOCALES[loc] if k.startswith("bc.")
        }


# --- раздел в боте ------------------------------------------------------------------------

from aiogram.fsm.context import FSMContext  # noqa: E402
from aiogram.fsm.storage.base import StorageKey  # noqa: E402
from aiogram.fsm.storage.memory import MemoryStorage  # noqa: E402

from app.features.broadcast import bot as bcbot  # noqa: E402


class FakeMsg:
    def __init__(self, user_id=ADMIN, text=None, html_text=None, **extra):
        self.from_user = types.SimpleNamespace(id=user_id)
        self.text, self.html_text = text, html_text or text
        self.edits, self.answers = [], []
        for k, v in extra.items():
            setattr(self, k, v)

    async def edit_text(self, text, **kw):
        self.edits.append((text, kw))

    async def answer(self, text, **kw):
        self.answers.append((text, kw))


class FakeCq:
    def __init__(self, user_id=ADMIN):
        self.from_user = types.SimpleNamespace(id=user_id)
        self.message = FakeMsg(user_id)
        self.alerts: list = []

    async def answer(self, text=None, show_alert=False):
        self.alerts.append((text, show_alert))


def _ctx(user_id=ADMIN, role="root"):
    key = StorageKey(bot_id=1, chat_id=user_id, user_id=user_id)
    return bcbot.Ctx(user_id, role, "ru", FSMContext(MemoryStorage(), key))


async def test_bot_flow_text_buttons_segment_and_launch(world):
    ctx = _ctx()
    cq = FakeCq()
    await bcbot.route(cq, ctx, "n", "classic")
    assert "Черновик" in cq.message.edits[-1][0]
    # текст приходит сообщением с сохранением форматирования
    await ctx.state.set_state(bcbot.BcState.text)
    msg = FakeMsg(text="Привет", html_text="<b>Привет</b>")
    await bcbot.on_text(msg, ctx.state)
    assert (await ctx.state.get_data())["bc"]["body"]["text"] == "<b>Привет</b>"
    # кнопки: ошибка не ломает черновик, верная строка принимается
    await ctx.state.set_state(bcbot.BcState.buttons)
    bad = FakeMsg(text="без разделителя")
    await bcbot.on_buttons(bad, ctx.state)
    assert "Не понял строку" in bad.answers[-1][0]
    await bcbot.on_buttons(FakeMsg(text="Тариф | web:/plan"), ctx.state)
    assert (await ctx.state.get_data())["bc"]["buttons"][0][0]["route"] == "/plan"
    # сегмент: язык делает «Все» условием
    await bcbot.route(cq, ctx, "sl", "en")
    seg = (await ctx.state.get_data())["bc"]["seg"]
    assert seg["languages"] == ["en"] and seg["mode"] == "filter"
    await UserLocale.create(owner_id=USERS[0], locale="en")
    # запуск: подтверждение, затем второе нажатие
    await bcbot.route(cq, ctx, "go")
    assert "Получателей: <b>1</b>" in cq.message.edits[-1][0]
    bid = (await ctx.state.get_data())["bc"]["id"]
    await bcbot.route(cq, ctx, "g2", str(bid), "0")
    assert (await Broadcast.get(id=bid)).status == "scheduled"
    await bcbot.route(cq, ctx, "g2", str(bid), "0")  # повтор — одноразово
    assert cq.alerts[-1][1] is True  # показано как предупреждение, не второй запуск


async def test_bot_support_can_view_but_not_create(world):
    bid = await _draft()
    ctx = _ctx(SUPPORT, "support")
    cq = FakeCq(SUPPORT)
    await bcbot.route(cq, ctx, "v", str(bid))
    assert "#" in cq.message.edits[-1][0]
    with pytest.raises(service.AdminError):
        await bcbot.route(cq, ctx, "n", "classic")


async def test_bot_users_input_adds_and_reports_unknown(world):
    ctx = _ctx()
    cq = FakeCq()
    await bcbot.route(cq, ctx, "n", "classic")
    await BotUser.filter(user_id=USERS[0]).update(username="alice")
    await bcbot.route(cq, ctx, "si")
    msg = FakeMsg(text=f"@alice {USERS[1]} @ghost")
    await bcbot.on_users(msg, ctx.state)
    seg = (await ctx.state.get_data())["bc"]["seg"]
    assert set(seg["include"]) == {USERS[0], USERS[1]} and seg["mode"] == "list"
    assert "@ghost" in msg.answers[0][0]


async def test_bot_rich_composer_builds_blocks(world):
    ctx = _ctx()
    cq = FakeCq()
    await bcbot.route(cq, ctx, "n", "rich")
    await bcbot.route(cq, ctx, "ab", "text")
    await bcbot.on_block_text(FakeMsg(text="Абзац"), ctx.state)
    await bcbot.route(cq, ctx, "ab", "details")
    await bcbot.on_block_title(FakeMsg(text="Подробнее"), ctx.state)
    await bcbot.on_block_body(FakeMsg(text="Скрытый текст"), ctx.state)
    await bcbot.route(cq, ctx, "ab", "media")
    photo = [types.SimpleNamespace(file_id="AgACAgI-aa", file_size=1)]
    await bcbot.on_block_media(FakeMsg(photo=photo), ctx.state)
    await bcbot.route(cq, ctx, "mb", "single")
    kinds = [b["t"] for b in (await ctx.state.get_data())["bc"]["body"]["blocks"]]
    assert kinds == ["text", "details", "media"]
    await bcbot.route(cq, ctx, "rb")
    assert len((await ctx.state.get_data())["bc"]["body"]["blocks"]) == 2


async def test_bot_media_message_sets_file_and_caption(world):
    ctx = _ctx()
    cq = FakeCq()
    await bcbot.route(cq, ctx, "n", "classic")
    await ctx.state.set_state(bcbot.BcState.media)
    doc = types.SimpleNamespace(file_id="BQACAgI-doc", file_name="a.pdf", file_size=9)
    msg = FakeMsg(
        photo=None,
        animation=None,
        video=None,
        document=doc,
        audio=None,
        voice=None,
        caption="Описание",
        text=None,
        html_text="<i>Описание</i>",
    )
    await bcbot.on_media(msg, ctx.state)
    body = (await ctx.state.get_data())["bc"]["body"]
    assert body["media"]["type"] == "document" and body["text"] == "<i>Описание</i>"


async def test_member_updates_toggle_blocked_flag(world):
    upd = lambda status: types.SimpleNamespace(  # noqa: E731
        from_user=types.SimpleNamespace(id=USERS[0]),
        new_chat_member=types.SimpleNamespace(status=status),
    )
    await bot_cb.on_member(upd("kicked"))
    assert (await BotUser.get(user_id=USERS[0])).bot_blocked_at is not None
    await bot_cb.on_member(upd("member"))
    assert (await BotUser.get(user_id=USERS[0])).bot_blocked_at is None


# --- сборка сообщений ---------------------------------------------------------------------


def _photo(n):
    return {"type": "photo", "file_id": f"AgACAgI-{n}"}


def test_rich_message_builds_every_block_kind():
    from app.features.broadcast import render

    body = {
        "blocks": [
            {"t": "text", "html": "<b>Привет</b>\nвторая строка"},
            {"t": "quote", "html": "цитата"},
            {"t": "details", "title": "A & B <x>", "html": "скрыто", "open": True},
            {
                "t": "media",
                "items": [_photo(1)],
                "layout": "single",
                "caption": "a < b",
            },
            {
                "t": "media",
                "items": [_photo(2), _photo(3)],
                "layout": "collage",
                "caption": "c",
            },
            {"t": "media", "items": [_photo(4), _photo(5)], "layout": "slideshow"},
            {
                "t": "media",
                "items": [{"type": "document", "file_id": "BQACAgI-1"}],
                "layout": "single",
            },
            {"t": "footer", "html": "подвал"},
        ]
    }
    msg = render.rich_message(content.validate_body("rich", body) | {})
    kinds = [type(b).__name__ for b in msg.blocks]
    assert "InputRichBlockCollage" in kinds and "InputRichBlockSlideshow" in kinds
    assert kinds[-1] == "InputRichBlockFooter"
    assert "InputRichBlockDetails" in kinds and "InputRichBlockBlockQuotation" in kinds


def test_markup_builds_every_button_kind(monkeypatch):
    from app.features.broadcast import render

    monkeypatch.setattr(settings, "WEBAPP_URL", "https://app.example/")
    rows = content.validate_buttons(
        [
            [
                {"text": "Сайт", "kind": "url", "url": "https://example.com"},
                {"text": "Тариф", "kind": "web", "route": "/plan", "style": "primary"},
            ],
            [{"text": "Ок", "kind": "cb", "action": "ack", "style": "success"}],
        ]
    )
    kb = render.markup(rows, 7)
    flat = [b for row in kb.inline_keyboard for b in row]
    assert flat[0].url == "https://example.com"
    assert (
        flat[1].web_app.url == "https://app.example/plan" and flat[1].style == "primary"
    )
    assert flat[2].callback_data == "bc:7:2" and flat[2].style == "success"
    assert render.markup([], 7) is None


def test_rich_to_classic_keeps_text_and_media_when_it_fits():
    from app.features.broadcast import render

    body = {
        "blocks": [
            {"t": "text", "html": "один"},
            {"t": "details", "title": "Заголовок", "html": "внутри"},
            {"t": "media", "items": [_photo(1)], "layout": "single"},
        ]
    }
    out = render.rich_to_classic(body)
    assert "один" in out["text"] and "<b>Заголовок</b>" in out["text"]
    assert out["media"]["file_id"] == "AgACAgI-1"
    long = {"blocks": [{"t": "text", "html": "x" * 2000}, body["blocks"][2]]}
    assert render.rich_to_classic(long)["media"] is None  # подпись не вместила бы текст

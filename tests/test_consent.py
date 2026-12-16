"""Задача 42б: жёсткое согласие, /terms и /paysupport, отказ от рекламных рассылок."""

import re
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
import pytest_asyncio
from fastapi import FastAPI

from app.features.admin import activity, flags, gate
from app.features.admin.middleware import AccessMiddleware
from app.features.admin.models import UserDaily
from app.features.broadcast import segments
from app.features.games.callbacks import GAME_PREFIXES
from app.features.history import rules
from app.features.menu import consent, consent_bot, screens, service
from app.features.menu.consent import CONSENT_VERSION
from app.features.menu.models import BotUser
from app.features.menu.screens import Ctx
from app.features.security import limiter, signals
from app.platform.api import setup_routers
from app.platform.api.errors import install_error_handlers
from app.platform.ttl_cache import clear_all
from config import ROOT_DIR, settings
from tests.conftest import CONNECTION_ID, OWNER_ID, init_data_headers

USER = 7001


@pytest.fixture(autouse=True)
def gate_on(monkeypatch):
    monkeypatch.setattr(settings, "CONSENT_GATE", True)
    monkeypatch.setattr(settings, "ADMIN_USER_IDS", "")
    consent_bot._prompted.clear()


async def _user(uid: int, version: int | None = None, opted_out: bool = False):
    now = datetime.now(UTC)
    await BotUser.create(
        user_id=uid,
        last_seen=now,
        consent_version=version,
        consent_at=now if version else None,
        promo_opt_out_at=now if opted_out else None,
    )
    clear_all()


# --- шлюз ------------------------------------------------------------------------------------


async def test_has_consent_needs_current_version(database, monkeypatch):
    assert not await consent.has_consent(USER)  # нет строки
    await _user(USER, version=1)
    assert not await consent.has_consent(USER)  # старая версия условий
    await service.accept_consent(USER)
    assert await consent.has_consent(USER)  # кэш сброшен сразу
    assert (await BotUser.get(user_id=USER)).consent_version == CONSENT_VERSION
    monkeypatch.setattr(settings, "CONSENT_GATE", False)
    assert await consent.has_consent(USER + 1)  # аварийный выключатель


def _update(**kw):
    base = dict.fromkeys(
        (
            "message",
            "callback_query",
            "business_message",
            "edited_business_message",
            "deleted_business_messages",
            "business_connection",
        )
    )
    return SimpleNamespace(**{**base, **kw})


def _dm(text, uid=USER):
    return _update(
        message=SimpleNamespace(from_user=SimpleNamespace(id=uid), text=text)
    )


def _press(data, uid=USER):
    return _update(
        callback_query=SimpleNamespace(
            id="cb", data=data, from_user=SimpleNamespace(id=uid)
        )
    )


def _biz():
    return _update(
        business_message=SimpleNamespace(business_connection_id=CONNECTION_ID)
    )


async def _run(update):
    bot = SimpleNamespace(send_message=AsyncMock(), answer_callback_query=AsyncMock())
    calls = []

    async def handler(event, data):
        calls.append(event)
        return "passed"

    result = await AccessMiddleware()(handler, update, {"bot": bot})
    return result, bot


@pytest.mark.parametrize(
    "text", ["/start", "/start ref_1_abc", "/paysupport", "/terms@pomo_bot"]
)
async def test_open_commands_work_without_consent(database, text):
    result, bot = await _run(_dm(text))
    assert result == "passed" and not bot.send_message.called


async def test_other_dm_gets_consent_screen_once(database):
    result, bot = await _run(_dm("/help"))
    assert result is None
    assert bot.send_message.call_count == 1  # экран согласия
    assert "m:agree" in str(bot.send_message.call_args.kwargs["reply_markup"])
    result, bot = await _run(_dm("привет"))
    assert result is None and not bot.send_message.called  # не чаще раза в 30 с


@pytest.mark.parametrize("data", ["m:agree", "m:lang:ru", "m:no", "m:main", "bc:5:0"])
async def test_consent_buttons_pass(database, data):
    result, _ = await _run(_press(data))
    assert result == "passed"


@pytest.mark.parametrize(
    "data",
    ["ttt:accept", "chk:12", "ms:cell:3", "g2048:left", "quiz:0:1", "rps:rock"],
)
async def test_game_buttons_pass_for_opponent_without_consent(database, data):
    result, bot = await _run(_press(data))
    assert result == "passed" and not bot.send_message.called
    assert not await BotUser.filter(user_id=USER).exists()


async def test_opponent_ignores_closed_access(database):
    await flags.put("access", {"mode": "admins", "new_per_day": 0}, OWNER_ID)
    clear_all()
    result, _ = await _run(_press("ttt:accept"))
    assert result == "passed"
    result, _ = await _run(_press("m:agree"))
    assert result is None


async def test_game_presses_have_own_limit_without_signals(database, monkeypatch):
    monkeypatch.setattr(settings, "SECURITY_DM_PER_MINUTE", 1)
    limiter.reset()
    signalled = []
    monkeypatch.setattr(signals, "record", lambda *a, **kw: signalled.append(a))
    for _ in range(3):
        result, _ = await _run(_press("g2048:left"))
        assert result == "passed"
    assert not signalled


def test_every_game_button_is_public():
    """Новая кнопка в игре без префикса в `GAME_PREFIXES` уронит этот тест."""
    found = set()
    for path in (ROOT_DIR / "app/features/games/bot").glob("*.py"):
        source = path.read_text(encoding="utf-8")
        found.update(re.findall(r'f?"([a-z0-9]+:)[a-z{]', source))
    assert found == set(GAME_PREFIXES)


async def test_opponent_is_not_counted_as_active_user(database):
    await activity.seen(USER + 5)
    assert not await UserDaily.filter(user_id=USER + 5).exists()


async def test_setting_buttons_blocked_with_toast(database):
    result, bot = await _run(_press("m:ft:games"))
    assert result is None
    assert bot.answer_callback_query.call_args.kwargs["show_alert"] is True


async def test_after_accept_everything_passes(database):
    await service.accept_consent(USER)
    result, _ = await _run(_dm("/help"))
    assert result == "passed"
    result, _ = await _run(_press("m:ft:games"))
    assert result == "passed"


async def test_staff_also_needs_consent(database, monkeypatch):
    monkeypatch.setattr(settings, "ADMIN_USER_IDS", str(USER))
    clear_all()
    result, _ = await _run(_dm("/admin"))
    assert result is None


async def test_business_updates_dropped_until_consent(connection):
    result, _ = await _run(_biz())
    assert result is None  # архив, команды, автоответчик — ничего
    await service.accept_consent(OWNER_ID)
    result, _ = await _run(_biz())
    assert result == "passed"


async def test_archive_and_background_stop_without_consent(connection):
    assert not await rules.should_archive(OWNER_ID, 7, "private", "bot")
    assert await gate.paused(OWNER_ID)
    await service.accept_consent(OWNER_ID)
    assert await rules.should_archive(OWNER_ID, 7, "private", "bot")
    assert not await gate.paused(OWNER_ID)


# --- мини-приложение -------------------------------------------------------------------------


@pytest_asyncio.fixture
async def api(connection, monkeypatch):
    monkeypatch.setattr(activity, "due", lambda user_id: False)
    app = FastAPI()
    install_error_handlers(app)
    app.include_router(setup_routers(), prefix="/api")
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as c:
        yield c


async def test_api_requires_consent_and_accepts_it(api, monkeypatch):
    monkeypatch.setattr(settings, "TERMS_URL", "https://t.example/terms")
    headers = init_data_headers()
    r = await api.get("/api/account", headers=headers)
    assert r.status_code == 403 and r.json()["code"] == "terms_required"
    assert (await api.get("/api/locale", headers=headers)).status_code == 200

    r = await api.get("/api/consent", headers=headers)
    assert r.json() == {
        "accepted": False,
        "version": CONSENT_VERSION,
        "terms_url": "https://t.example/terms",
        "privacy_url": None,
    }
    r = await api.post("/api/consent", headers=headers)
    assert r.json()["accepted"] is True
    assert (await api.get("/api/account", headers=headers)).status_code == 200


async def test_api_promo_opt_out(api):
    headers = init_data_headers()
    await service.accept_consent(OWNER_ID)
    assert (await api.get("/api/account", headers=headers)).json()[
        "promo_opt_out"
    ] is False
    r = await api.post("/api/account/promo", headers=headers, json={"opt_out": True})
    assert r.json() == {"opt_out": True}
    assert await service.promo_opt_out(OWNER_ID)
    await api.post("/api/account/promo", headers=headers, json={"opt_out": False})
    assert not await service.promo_opt_out(OWNER_ID)


# --- рассылки --------------------------------------------------------------------------------


async def test_promo_broadcast_skips_opted_out_and_unconsented(database):
    await _user(1, version=CONSENT_VERSION)
    await _user(2, version=CONSENT_VERSION, opted_out=True)
    await _user(3, version=1)
    service_seg = segments.parse({"mode": "all"})
    assert (await segments.resolve(service_seg)).ids == [1, 2, 3]  # служебная — всем

    res = await segments.resolve(segments.parse({"mode": "all", "promo": True}))
    assert res.ids == [1]
    assert res.auto_excluded["opted_out"] == 1
    assert res.auto_excluded["no_consent"] == 1


# --- документы и поддержка -------------------------------------------------------------------


def _ctx():
    return Ctx(owner_id=USER, locale="ru", username="pomo_bot")


async def test_terms_screen_links_and_support(database, monkeypatch):
    monkeypatch.setattr(settings, "TERMS_URL", "https://t.example/terms")
    monkeypatch.setattr(settings, "PRIVACY_URL", "https://t.example/privacy")
    monkeypatch.setattr(settings, "SUPPORT_EMAIL", "help@example.com")
    monkeypatch.setattr(settings, "SUPPORT_URL", "https://t.me/support")
    text, markup = await screens.render("docs", _ctx())
    assert "help@example.com" in text
    urls = {b.url for row in markup.inline_keyboard for b in row if b.url}
    assert urls == {
        "https://t.example/terms",
        "https://t.example/privacy",
        "https://t.me/support",
    }


async def test_paysupport_without_contacts(database, monkeypatch):
    for name in ("TERMS_URL", "PRIVACY_URL", "SUPPORT_EMAIL", "SUPPORT_URL"):
        monkeypatch.setattr(settings, name, "")
    text, markup = await screens.render("paysupport", _ctx())
    assert "Stars" in text and "скоро появятся" in text
    assert [b.callback_data for row in markup.inline_keyboard for b in row] == [
        "m:main"
    ]


async def test_settings_show_promo_toggle_and_docs(database):
    await _user(USER, version=CONSENT_VERSION)
    _, markup = await screens.render("set", _ctx())
    data = [b.callback_data for row in markup.inline_keyboard for b in row]
    assert "m:ads" in data and "m:docs:set" in data

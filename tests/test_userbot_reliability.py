"""Задача 54: зависания, отключение, вход и статусы юзербота — тест на каждый баг."""

# ruff: noqa: F811 — pytest-фикстура `ub` импортирована из test_userbot

import asyncio
import logging
from types import SimpleNamespace

import pytest
from aiogram.exceptions import TelegramBadRequest

from app.features.alerts.models import Alert
from app.features.history.rules import set_rule
from app.features.menu import service as menu
from app.features.userbot import bot as ubot
from app.features.userbot import events, lock, login, manager, queries, service
from app.features.userbot.errors import FloodWait
from app.features.userbot.models import UserbotSession
from app.platform.i18n import t
from app.platform.logging_config import quiet_telethon

from .conftest import NOW, OWNER_ID
from .test_userbot import (  # noqa: F401 — фикстура ub
    SECRET,
    FakeClient,
    FakeGateway,
    put_session,
    ub,
    until,
)

CHANNEL = -1001234567890


class Hanging(FakeClient):
    async def connect(self):
        if self.session == "HANG":
            await asyncio.Event().wait()
        return await super().connect()


@pytest.fixture
def fast(ub, monkeypatch):
    for name in ("CONNECT_TIMEOUT", "LOGOUT_TIMEOUT", "CLOSE_TIMEOUT"):
        monkeypatch.setattr(manager, name, 0.3)
    monkeypatch.setattr(manager, "RECONCILE_WAIT", 0.05)
    FakeClient.registry = []
    return manager.UserbotManager(client_factory=Hanging)


async def alerts(code):
    return await Alert.filter(code=code).count()


# --- зависший клиент не блокирует остальных ------------------------------------------


async def test_hung_connect_does_not_block_others(fast, alerts_bot):
    await put_session(1, session="HANG")
    await put_session(2)
    await put_session(3, session="HANG", status="removing")
    await asyncio.wait_for(fast.reconcile(), 0.2)  # не ждёт зависших
    await until(lambda: fast.is_running(2))
    await until(lambda: not fast._jobs)  # таймауты сработали
    assert await queries.get_info(3) is None  # отключение довели силой
    info = await queries.get_info(1)
    assert info["last_error"] == "timeout" and not info["connected"]
    assert all(c.closed for c in FakeClient.registry if c.session == "HANG")
    assert await alerts("userbot_logout_failed") == 1
    await fast.stop_all()


async def test_disconnect_cancels_hung_start(fast):
    await put_session(session="HANG")
    await fast.reconcile()
    await queries.set_status(OWNER_ID, "removing")
    await fast.reconcile()
    await until(lambda: not fast._jobs)
    assert await queries.get_info(OWNER_ID) is None
    assert not fast.is_running(OWNER_ID)
    first, second = FakeClient.registry
    assert first.closed and second.closed  # подключение закрыто до отключения


async def test_stop_all_cancels_pending_jobs(fast):
    await put_session(session="HANG")
    await fast.reconcile()
    await fast.stop_all()
    assert not fast._jobs and FakeClient.registry[0].closed


async def test_broken_session_of_one_owner_keeps_loop_alive(fast, monkeypatch):
    real = queries.get_session_string

    async def read(owner_id):
        if owner_id == 1:
            raise RuntimeError("decrypt")
        return await real(owner_id)

    monkeypatch.setattr(queries, "get_session_string", read)
    await put_session(1)
    await put_session(2)
    await fast.reconcile()
    await until(lambda: fast.is_running(2))
    assert (await queries.get_info(1))["last_error"] == "RuntimeError"
    await fast.stop_all()


async def test_failed_logout_warns_owner(ub, alerts_bot):
    class NoLogout(FakeClient):
        async def log_out(self):
            return False

    await put_session(status="removing")
    await manager.UserbotManager(client_factory=NoLogout).reconcile()
    assert await queries.get_info(OWNER_ID) is None
    assert await alerts("userbot_logout_failed") == 1


async def test_flood_wait_is_respected(ub):
    await put_session()
    mgr = manager.UserbotManager(
        client_factory=lambda s: FakeClient(s, fail=FloodWait(900))
    )
    before = asyncio.get_running_loop().time()
    await mgr.reconcile()
    assert mgr._next_try[OWNER_ID] - before > 800


# --- статусы --------------------------------------------------------------------------


async def test_stopped_client_is_not_shown_connected(ub):
    await put_session()
    mgr = manager.UserbotManager(client_factory=FakeClient)
    await mgr.reconcile()
    await mgr.stop_all()
    assert (await service.get_status(OWNER_ID))["status"] == "connecting"


async def test_new_lock_holder_resets_stale_flags(ub):
    await put_session(connected=True)
    await queries.reset_connected()
    assert not (await queries.get_info(OWNER_ID))["connected"]


async def test_status_explains_the_delay(ub, monkeypatch):
    await put_session(last_error="timeout")
    monkeypatch.setattr(service.manager, "holds_lock", False)
    assert (await service.get_status(OWNER_ID))["error"] == "waiting_lock"
    monkeypatch.setattr(service.manager, "holds_lock", True)
    assert (await service.get_status(OWNER_ID))["error"] == "timeout"
    text, markup = await ubot.status_view(OWNER_ID, "ru")
    assert t("userbot.why.timeout", "ru") in text
    assert any(b.callback_data == "ub:menu" for r in markup.inline_keyboard for b in r)


async def test_status_paused(ub, monkeypatch):
    async def denied(owner_id):
        return False

    monkeypatch.setattr(service.manager, "allowed", denied)
    await put_session(connected=True)
    assert (await service.get_status(OWNER_ID))["status"] == "paused"
    assert (await menu.userbot_status(OWNER_ID)).state == menu.State.off


@pytest.mark.parametrize("lang", ["ru", "en", "uk"])
def test_refusal_texts_exist(lang):
    for key in ("unavailable.already_connected", "unavailable.removing"):
        assert t(f"userbot.{key}", lang) != f"userbot.{key}"


# --- отключение из чата ---------------------------------------------------------------


async def off_text(monkeypatch):
    shown = []

    async def present(bot, message, key, text, markup, edit):
        shown.append(text)

    async def answer(*args, **kwargs):
        pass

    monkeypatch.setattr(ubot.media, "present", present)
    call = SimpleNamespace(
        from_user=SimpleNamespace(id=OWNER_ID), message=None, answer=answer
    )
    await ubot.cb_off_yes(call, None)
    return shown[0]


async def test_off_does_not_claim_deleted_while_removing(ub, monkeypatch):
    monkeypatch.setattr(service, "REMOVE_WAIT", 0)
    monkeypatch.setattr(service.manager, "holds_lock", True)
    await put_session()
    text = await off_text(monkeypatch)
    assert t("userbot.off_done", "ru") not in text
    assert (await queries.get_info(OWNER_ID))["status"] == "removing"


async def test_off_without_lock_holder_deletes_and_warns(ub, monkeypatch, alerts_bot):
    monkeypatch.setattr(service, "REMOVE_WAIT", 0)
    monkeypatch.setattr(service.manager, "holds_lock", False)
    await put_session()
    assert t("userbot.off_done", "ru") in await off_text(monkeypatch)
    assert await UserbotSession.all().count() == 0
    assert await alerts("userbot_logout_failed") == 1


# --- вход -----------------------------------------------------------------------------


class Msg:
    def __init__(self, log, message_id=1, photo=None):
        self.log, self.message_id, self.photo = log, message_id, photo
        self.animation = self.video = self.document = None
        self.deleted = False

    async def answer(self, text, **kwargs):
        self.log.append(("answer", text))
        return Msg(self.log, self.message_id + 1)

    async def edit_text(self, text, **kwargs):
        self.log.append(("edit", text))

    async def delete(self):
        if self.deleted:
            raise TelegramBadRequest(method=None, message="message to delete not found")
        self.deleted = True


@pytest.fixture
def chat(ub, monkeypatch):
    log, finished = [], []

    async def show_qr(bot, message, locale, url):
        log.append(("qr", url))
        return Msg(log, message.message_id + 1, photo=[1])

    async def finish(bot, message, owner_id, locale, flow):
        finished.append(flow.state)

    monkeypatch.setattr(ubot, "_show_qr", show_qr)
    monkeypatch.setattr(ubot, "_finish", finish)
    ubot._followers.clear()
    return SimpleNamespace(log=log, finished=finished)


def texts(chat):
    return [value for kind, value in chat.log if kind != "qr"]


async def test_password_asked_once_and_follower_survives(chat):
    gateway = FakeGateway(password="right", accept_after=0.05)
    await login.start(OWNER_ID, NOW, lambda: gateway)
    ubot._watch_login(None, Msg(chat.log), OWNER_ID, "ru")
    await until(lambda: texts(chat))
    await asyncio.sleep(0.1)
    assert texts(chat) == [t("userbot.password", "ru")]
    await login.submit_password(OWNER_ID, "wrong")
    await until(lambda: t("userbot.password_wrong", "ru") in texts(chat))
    await login.submit_password(OWNER_ID, "right")
    await until(lambda: chat.finished == [login.DONE])


async def test_second_agree_does_not_double_the_qr(chat):
    await login.start(OWNER_ID, NOW, lambda: FakeGateway(accept_after=5))
    ubot._watch_login(None, Msg(chat.log), OWNER_ID, "ru")
    ubot._watch_login(None, Msg(chat.log), OWNER_ID, "ru")
    await until(lambda: chat.log)
    await asyncio.sleep(0.05)
    assert [kind for kind, _ in chat.log] == ["qr"]
    await login.cancel(OWNER_ID)  # отмена будит наблюдателя
    await until(lambda: ubot._followers[OWNER_ID][1].done())


async def test_password_has_its_own_deadline(ub, monkeypatch):
    monkeypatch.setattr(login, "QR_TTL", 0.2)
    flow = await login.start(
        OWNER_ID, NOW, lambda: FakeGateway(password="p", accept_after=0.15)
    )
    await until(lambda: flow.state == login.PASSWORD)
    await asyncio.sleep(0.15)  # общий срок QR уже прошёл
    await login.submit_password(OWNER_ID, "p")
    await until(lambda: flow.state == login.DONE)


async def test_hung_connect_on_login_is_network_error(ub, monkeypatch):
    monkeypatch.setattr(login, "STEP_TTL", 0.05)

    class Stuck(FakeGateway):
        async def start(self):
            await asyncio.Event().wait()

    gateway = Stuck()
    flow = await login.start(OWNER_ID, NOW, lambda: gateway)
    await until(lambda: flow.state == login.ERROR)
    assert flow.error == "network"
    await until(lambda: gateway.closed)


async def test_repeated_password_is_not_queued(ub):
    class Slow(FakeGateway):
        async def password(self, pw):
            await asyncio.sleep(0.2)
            await super().password(pw)

    gateway = Slow(password="p")
    flow = await login.start(OWNER_ID, NOW, lambda: gateway)
    await until(lambda: flow.state == login.PASSWORD)
    for _ in range(3):
        assert await login.submit_password(OWNER_ID, "bad")
    assert flow.view()["checking"] and flow.passwords.qsize() <= 1
    await until(lambda: flow.error == "invalid_password")
    assert gateway.attempts == ["bad"]


async def test_login_client_closed_before_manager_is_nudged(ub, monkeypatch):
    seen = []
    gateway = FakeGateway()
    monkeypatch.setattr(service.manager, "nudge", lambda: seen.append(gateway.closed))
    await login.start(OWNER_ID, NOW, lambda: gateway)
    await until(lambda: seen)
    assert seen == [True]


async def test_unsaved_session_is_logged_out(ub, monkeypatch):
    async def refuse(*args, **kwargs):
        return False

    class Tracked(FakeGateway):
        logged_out = False

        async def log_out(self):
            self.logged_out = True

    monkeypatch.setattr(queries, "save_session", refuse)
    gateway = Tracked()
    flow = await login.start(OWNER_ID, NOW, lambda: gateway)
    await until(lambda: flow.state == login.ERROR)
    assert flow.error == "storage" and gateway.logged_out


async def test_login_steps_logged_without_secrets(ub, caplog):
    caplog.set_level(logging.INFO, "bot.userbot.login")
    flow = await login.start(OWNER_ID, NOW, lambda: FakeGateway(password="hunter2"))
    await until(lambda: flow.state == login.PASSWORD)
    await login.submit_password(OWNER_ID, "hunter2")
    await until(lambda: flow.state == login.DONE)
    for step in ("подключение", "QR готов", "нужен пароль", "вход принят", "done"):
        assert step in caplog.text
    assert "hunter2" not in caplog.text and SECRET not in caplog.text
    assert "tg://login" not in caplog.text


# --- блокировка, удаления, шум --------------------------------------------------------


def test_lock_connection_has_keepalive():
    settings_ = lock._pg_kwargs("postgres://u:p@h:1/db")["server_settings"]
    assert settings_["tcp_keepalives_idle"] == "60"


async def test_busy_lock_is_logged_once(caplog):
    class Conn:
        async def fetchrow(self, *args):
            return {"age": 500, "idle": 400}

    lock._logged.clear()
    await lock._log_busy(Conn())
    await lock._log_busy(Conn())
    assert caplog.text.count("занята") == 1 and "500" in caplog.text


async def test_deletion_in_disabled_channel_reads_no_history(ub, monkeypatch):
    calls = []

    async def collect(*args):
        calls.append(args)
        return []

    monkeypatch.setattr(events.service, "collect_deleted", collect)
    await events.handle_deleted(OWNER_ID, CHANNEL, [1, 2, 3])
    assert not calls
    await set_rule(OWNER_ID, CHANNEL, "channel", enabled=True)
    await events.handle_deleted(OWNER_ID, CHANNEL, [1])
    assert len(calls) == 1


def test_telethon_noise_is_muted(caplog):
    quiet_telethon()
    log = logging.getLogger("telethon.client.users")
    log.warning("internal issues %s", "PersistentTimestampOutdatedError")
    log.warning("другое предупреждение")
    logging.getLogger("telethon.client.updates").info("Got difference")
    assert "Persistent" not in caplog.text and "Got difference" not in caplog.text
    assert "другое предупреждение" in caplog.text

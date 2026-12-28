"""Меню.1: реестр пользователей, аргументы /start, статус-кнопки, экраны, первый запуск."""

import ast
import json
import logging
import types
from pathlib import Path

import pytest
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.base import StorageKey
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import ReplyKeyboardRemove

from app.features.menu import bot as menu_bot
from app.features.menu import queries, screens, service, start_args
from app.features.menu.models import BotUser
from app.features.menu.screens import Ctx
from app.features.menu.service import (
    CONSENT_VERSION,
    OPTIONAL_RIGHTS,
    REQUIRED_RIGHTS,
    State,
)
from app.features.mirror.bot import MirrorState
from app.features.mirror.manager import mirror_manager
from app.features.mirror.queries import save_mirror
from app.platform.i18n import LOCALES
from config import settings
from db.models.connection import Connection, upsert_connection
from db.models.user_locale import get_locale, set_locale
from tests import html_guard
from tests.conftest import CONNECTION_ID, OWNER_ID

USER = 777
ALL_RIGHTS = dict.fromkeys(REQUIRED_RIGHTS + OPTIONAL_RIGHTS, True)


@pytest.fixture(autouse=True)
def _reset_throttle():
    service._last_touch.clear()
    yield
    service._last_touch.clear()


# --- фейки Telegram ----------------------------------------------------------------


class FakeMessage:
    """Сообщение с записью ответов; проверяет parse_mode как FakeBot."""

    def __init__(self, user_id=USER, text="/start", first_name="Аня"):
        self.from_user = types.SimpleNamespace(
            id=user_id, first_name=first_name, full_name=first_name, is_bot=False
        )
        self.chat = types.SimpleNamespace(id=user_id, type="private")
        self.text = text
        self.message_id = 1
        self.sent: list[dict] = []
        self.edited: list[dict] = []
        self.deleted = False
        self.problems: list[str] = []
        self.history: list[dict] = []  # всё показанное по порядку
        self.removed: list[int] = []
        self.bot = types.SimpleNamespace(delete_message=self._delete_message)

    async def answer(self, text, **kw):
        self.problems += html_guard.problems("answer", {"text": text, **kw})
        self.sent.append({"text": text, **kw})
        self.history.append(self.sent[-1])
        return types.SimpleNamespace(message_id=len(self.sent))

    async def _delete_message(self, *, chat_id, message_id):
        self.removed.append(message_id)

    async def edit_text(self, text, **kw):
        self.problems += html_guard.problems("edit_text", {"text": text, **kw})
        self.edited.append({"text": text, **kw})
        self.history.append(self.edited[-1])

    async def delete(self):
        self.deleted = True

    @property
    def last(self):
        return self.history[-1]


class FakeCall:
    def __init__(self, message: FakeMessage, data: str):
        self.message = message
        self.data = data
        self.from_user = message.from_user
        self.toasts: list = []

    async def answer(self, text=None, **kw):
        self.toasts.append(text)


class FakeBot:
    async def me(self):
        return types.SimpleNamespace(username="helperbot")


def make_state(user_id=USER) -> FSMContext:
    return FSMContext(
        MemoryStorage(), StorageKey(bot_id=1, chat_id=user_id, user_id=user_id)
    )


@pytest.fixture(autouse=True)
def _as_message(monkeypatch):
    """В тестах сообщение — наш FakeMessage, а не aiogram.Message."""
    monkeypatch.setattr(menu_bot, "Message", FakeMessage)


async def start(arg=None, user_id=USER, state=None):
    state = state or make_state(user_id)
    message = FakeMessage(user_id, "/start" + (f" {arg}" if arg else ""))
    command = types.SimpleNamespace(args=arg)
    await menu_bot.cmd_start(message, command, state, FakeBot())
    return message, state


async def press(message, data, state):
    call = FakeCall(message, data)
    await menu_bot.on_menu(call, state, FakeBot())
    return call


async def onboard(user_id=USER, lang="ru"):
    """Человек уже выбрал язык и принял условия."""
    await set_locale(user_id, lang)
    await service.register(user_id)
    await service.accept_consent(user_id)


def callbacks(markup):
    return [b.callback_data for row in markup.inline_keyboard for b in row]


def texts(markup):
    return [b.text for row in markup.inline_keyboard for b in row]


# --- реестр пользователей -----------------------------------------------------------


async def test_register_creates_once_and_keeps_first_source(database):
    assert await service.register(USER, "promo", "src_promo") is True
    assert await service.register(USER, "other", "src_other") is False
    row = await queries.get_user(USER)
    assert (row["source"], row["start_arg"]) == ("promo", "src_promo")
    assert row["banned"] is False and row["consent_version"] is None


async def test_touch_does_not_create_rows(database):
    assert await queries.touch(USER, service._now()) is False
    assert await BotUser.all().count() == 0


async def test_activity_writes_at_most_once_per_interval(database, monkeypatch):
    await service.register(USER)
    calls = []
    real = queries.touch

    async def counting(user_id, now, **kw):
        calls.append(user_id)
        return await real(user_id, now, **kw)

    monkeypatch.setattr(queries, "touch", counting)
    service._last_touch.clear()
    for _ in range(5):
        await service.activity(USER)
    assert calls == [USER]
    monkeypatch.setattr(settings, "BOT_USERS_TOUCH_MINUTES", 0)
    await service.activity(USER)
    assert len(calls) == 2


async def test_activity_failure_does_not_break_the_update(
    database, monkeypatch, caplog
):
    async def boom(user_id, *args, **kw):
        raise RuntimeError("db down")

    monkeypatch.setattr(service, "activity", boom)
    reached = []

    async def handler(event, data):
        reached.append(True)
        return "ok"

    event = FakeMessage()
    with caplog.at_level(logging.ERROR, logger="bot.menu"):
        result = await menu_bot.ActivityMiddleware()(handler, event, {})
    assert result == "ok" and reached
    # ERROR с exc_info попадает в журнал наблюдаемости (OpsHandler)
    assert [r for r in caplog.records if r.name == "bot.menu" and r.exc_info]


async def test_activity_skips_bots(database, monkeypatch):
    seen = []

    async def spy(user_id):
        seen.append(user_id)

    monkeypatch.setattr(service, "activity", spy)

    async def handler(event, data):
        return None

    event = FakeMessage()
    event.from_user.is_bot = True
    await menu_bot.ActivityMiddleware()(handler, event, {})
    assert seen == []


# --- аргументы /start -----------------------------------------------------------------


@pytest.mark.parametrize(
    "raw,screen,source",
    [
        ("connect", "biz", None),
        ("userbot", "userbot", None),
        ("mirror", "mirror", None),
        ("tut_business", "tut:business", None),
        ("tut_archive", "tut:archive", None),
        ("tut_nope", "tut", None),
        ("src_ads-1", "main", "ads-1"),
        ("ref_abc123", "main", None),
        ("promo_X", "main", None),
        ("whatever", "main", None),
    ],
)
def test_start_args_registry(raw, screen, source):
    arg = start_args.parse(raw)
    assert (arg.screen, arg.source, arg.raw) == (screen, source, raw)


@pytest.mark.parametrize("raw", [None, "", "a b", "x" * 65, "привет", "src_"])
def test_invalid_start_args_are_ignored(raw):
    arg = start_args.parse(raw)
    assert arg is None or (arg.source is None and arg.screen == "main")


# --- состояния статус-кнопок ----------------------------------------------------------------


async def test_business_status_matrix(database):
    assert (await service.business_status(OWNER_ID)).state is State.off

    await upsert_connection(CONNECTION_ID, OWNER_ID, OWNER_ID, False)
    status = await service.business_status(OWNER_ID)
    assert status.state is State.problem and status.disabled

    await upsert_connection(
        CONNECTION_ID, OWNER_ID, OWNER_ID, True, rights_json=json.dumps(ALL_RIGHTS)
    )
    assert (await service.business_status(OWNER_ID)).state is State.ok

    # необязательные права кнопку не краснят, но попадают в пометку
    optional = {**ALL_RIGHTS, "can_delete_all_messages": False, "can_edit_bio": None}
    await upsert_connection(
        CONNECTION_ID, OWNER_ID, OWNER_ID, True, rights_json=json.dumps(optional)
    )
    status = await service.business_status(OWNER_ID)
    assert status.state is State.ok and not status.missing
    assert status.optional == ("can_delete_all_messages", "can_edit_bio")

    partial = {**ALL_RIGHTS, "can_read_messages": False, "can_reply": None}
    await upsert_connection(
        CONNECTION_ID, OWNER_ID, OWNER_ID, True, rights_json=json.dumps(partial)
    )
    status = await service.business_status(OWNER_ID)
    assert status.state is State.problem
    assert status.missing == ("can_read_messages", "can_reply")


async def test_no_rights_data_is_not_a_problem(database):
    await upsert_connection(CONNECTION_ID, OWNER_ID, OWNER_ID, True, rights_json="{}")
    assert (await service.business_status(OWNER_ID)).state is State.ok
    await upsert_connection(CONNECTION_ID, OWNER_ID, OWNER_ID, True, rights_json="oops")
    assert (await service.business_status(OWNER_ID)).state is State.ok


async def test_enabled_connection_wins_over_old_disabled(database):
    await upsert_connection("old", OWNER_ID, OWNER_ID, False)
    await upsert_connection("new", OWNER_ID, OWNER_ID, True)
    assert (await service.business_status(OWNER_ID)).state is State.ok


async def test_every_required_right_has_text():
    for lang in ("ru", "en", "uk"):
        for name in REQUIRED_RIGHTS:
            assert f"menu.right.{name}" in LOCALES[lang]


async def test_mirror_status_matrix(database, monkeypatch):
    assert (await service.mirror_status(OWNER_ID)).state is State.off
    await save_mirror(OWNER_ID, b"enc", 5, "mirrorbot", 1)
    monkeypatch.setattr(mirror_manager, "is_running", lambda owner: False)
    assert (await service.mirror_status(OWNER_ID)).state is State.problem
    monkeypatch.setattr(mirror_manager, "is_running", lambda owner: True)
    assert (await service.mirror_status(OWNER_ID)).state is State.ok


async def test_userbot_status_matrix(database, monkeypatch):
    from app.features.userbot import service as userbot

    monkeypatch.setattr(settings, "TELEGRAM_API_ID", 0)
    assert await service.userbot_status(OWNER_ID) is None  # выключен на сервере

    monkeypatch.setattr(settings, "TELEGRAM_API_ID", 1)
    monkeypatch.setattr(settings, "TELEGRAM_API_HASH", "h")

    async def fake(status):
        async def get_status(owner_id):
            return {"status": status}

        return get_status

    checks = {"userbot_session_revoked": False, "userbot_disconnected": False}

    def make_check(name):
        async def check(owner_id):
            return checks[name]

        return check

    for name in checks:
        monkeypatch.setitem(service.CHECKS, name, make_check(name))

    monkeypatch.setattr(userbot, "get_status", await fake("none"))
    assert (await service.userbot_status(OWNER_ID)).state is State.off
    monkeypatch.setattr(userbot, "get_status", await fake("connected"))
    assert (await service.userbot_status(OWNER_ID)).state is State.ok
    checks["userbot_disconnected"] = True
    monkeypatch.setattr(userbot, "get_status", await fake("connecting"))
    assert (await service.userbot_status(OWNER_ID)).state is State.problem
    checks.update(userbot_disconnected=False, userbot_session_revoked=True)
    monkeypatch.setattr(userbot, "get_status", await fake("revoked"))
    assert (await service.userbot_status(OWNER_ID)).state is State.problem


# --- согласие и первый запуск ----------------------------------------------------------------


async def test_next_step_chain(database, monkeypatch):
    assert await service.next_step(USER) == "lang"
    await set_locale(USER, "ru")
    assert await service.next_step(USER) == "consent"
    await service.accept_consent(USER)
    assert await service.next_step(USER) is None
    row = await queries.get_user(USER)
    assert row["consent_version"] == CONSENT_VERSION and row["consent_at"]

    monkeypatch.setattr(service, "CONSENT_VERSION", CONSENT_VERSION + 1)
    assert await service.next_step(USER) == "consent"  # условия обновились


async def test_first_run_goes_language_consent_menu(database):
    message, state = await start()
    assert "Choose your language" in message.last["text"]
    assert message.last["parse_mode"] == "html"

    call = await press(message, "m:lang:en", state)
    assert await get_locale(USER) == "en"
    assert "Before you start" in message.last["text"]
    assert "m:agree" in callbacks(message.last["reply_markup"])
    assert call.toasts == [None]

    await press(message, "m:agree", state)
    assert "What can the bot do?" in message.last["text"]
    assert message.problems == []


async def test_decline_blocks_menu_until_consent(database):
    await set_locale(USER, "ru")
    message, state = await start()
    await press(message, "m:no", state)
    assert "Без согласия" in message.last["text"]
    assert callbacks(message.last["reply_markup"]) == ["m:consent"]

    await press(message, "m:biz", state)  # обход через кнопку не работает
    assert "Прежде чем начать" in message.last["text"]
    assert await queries.get_user(USER) is not None
    assert (await queries.get_user(USER))["consent_version"] is None


async def test_deep_link_target_survives_language_and_consent(database):
    message, state = await start("connect")
    assert message.deleted  # deep-link: стартовое сообщение убрано
    await press(message, "m:lang:ru", state)
    await press(message, "m:agree", state)
    assert "Подключите бота" in message.last["text"]
    assert (await state.get_data())["pending"] is None


async def test_deep_link_target_shown_at_once_when_onboarded(database):
    await onboard()
    message, _ = await start("tut_mirror")
    assert "Зеркало" in message.last["text"] and message.deleted


async def test_plain_start_keeps_the_message_and_shows_menu(database):
    await onboard()
    message, _ = await start()
    assert not message.deleted
    assert message.sent and "Что умеет бот?" in message.last["text"]


async def test_source_and_start_arg_saved_on_first_start_only(database):
    await start("src_campaign1")
    row = await queries.get_user(USER)
    assert (row["source"], row["start_arg"]) == ("campaign1", "src_campaign1")
    await start("src_other")
    assert (await queries.get_user(USER))["source"] == "campaign1"


async def test_ref_and_promo_are_stubs_that_keep_the_raw_argument(database):
    await set_locale(USER, "ru")
    message, state = await start("ref_abc")
    assert (await queries.get_user(USER))["start_arg"] == "ref_abc"
    await press(message, "m:agree", state)  # заглушка ведёт в главное меню
    assert "Что умеет бот?" in message.last["text"]


async def test_start_leaves_mirror_token_input(database):
    await onboard()
    state = make_state()
    await state.set_state(MirrorState.waiting_for_token)
    await start(state=state)
    assert await state.get_state() is None


# --- главное меню и экраны --------------------------------------------------------------


async def test_main_menu_buttons_and_colours(database, monkeypatch):
    await onboard()
    await upsert_connection(
        CONNECTION_ID, USER, USER, True, rights_json=json.dumps(ALL_RIGHTS)
    )
    monkeypatch.setattr(settings, "WEBAPP_URL", "https://app.example")
    monkeypatch.setattr(settings, "TELEGRAM_API_ID", 0)
    message, _ = await start()
    markup = message.last["reply_markup"]
    by_text = {b.text: b for row in markup.inline_keyboard for b in row}

    assert by_text["Бизнес-бот: подключён"].style == "success"
    assert by_text["Зеркало: нет"].style == "primary"
    assert not any("Юзербот" in text for text in by_text)  # на сервере выключен
    assert by_text["Архив диалогов"].web_app.url == "https://app.example/archive"
    assert by_text["Мини-приложение"].web_app.url == "https://app.example"
    assert {"m:mirror", "m:tut", "m:fn", "m:set", "m:plan"} <= set(callbacks(markup))


async def test_userbot_button_leads_to_menu_screen(database, monkeypatch):
    await onboard()
    monkeypatch.setattr(settings, "TELEGRAM_API_ID", 1)
    monkeypatch.setattr(settings, "TELEGRAM_API_HASH", "h")
    message, _ = await start()
    markup = message.last["reply_markup"]
    assert "m:ub" in callbacks(markup)
    button = next(
        b for r in markup.inline_keyboard for b in r if b.callback_data == "m:ub"
    )
    assert button.style == "primary"


async def test_userbot_screen_has_back_to_menu(database, monkeypatch):
    await onboard()
    monkeypatch.setattr(settings, "TELEGRAM_API_ID", 1)
    monkeypatch.setattr(settings, "TELEGRAM_API_HASH", "h")
    from app.features.userbot.bot import status_view

    _, markup = await status_view(USER, "ru")
    assert callbacks(markup)[-1] == "m:main"


async def test_legal_links_only_when_both_urls_set(database, monkeypatch):
    await onboard()
    message, _ = await start()
    assert "Условия использования" not in message.last["text"]

    monkeypatch.setattr(settings, "TERMS_URL", "https://telegra.ph/terms?a=1&b=2")
    monkeypatch.setattr(settings, "PRIVACY_URL", "https://telegra.ph/privacy")
    message, _ = await start()
    text = message.last["text"]
    assert 'href="https://telegra.ph/terms?a=1&amp;b=2"' in text
    assert message.problems == []


async def test_name_is_escaped(database):
    await onboard()
    message = FakeMessage(first_name="<b>&Аня")
    await menu_bot.cmd_start(
        message, types.SimpleNamespace(args=None), make_state(), FakeBot()
    )
    assert "&lt;b&gt;&amp;Аня" in message.last["text"] and message.problems == []


async def test_business_screen_variants(database):
    await onboard()
    ctx = Ctx(USER, "ru", "helperbot", "Аня")

    text, markup = await screens.render("biz", ctx)  # не подключён
    assert "<code>@helperbot</code>" in text
    copy = markup.inline_keyboard[0][0]
    assert copy.copy_text.text == "@helperbot" and "helperbot" in copy.text
    assert callbacks(markup) == [None, None, "m:main"]
    assert markup.inline_keyboard[1][0].url == "tg://settings/edit"

    await upsert_connection(CONNECTION_ID, USER, USER, False)
    text, _ = await screens.render("biz", ctx)
    assert "Бот отключён" in text and "@helperbot" in text

    partial = {**ALL_RIGHTS, "can_reply": False, "can_read_messages": False}
    await upsert_connection(
        CONNECTION_ID, USER, USER, True, rights_json=json.dumps(partial)
    )
    text, markup = await screens.render("biz", ctx)
    assert "читать сообщения, отвечать на сообщения" in text
    assert callbacks(markup) == [None, "m:main"]
    assert markup.inline_keyboard[0][0].url == "tg://settings/edit"

    await upsert_connection(
        CONNECTION_ID, USER, USER, True, rights_json=json.dumps(ALL_RIGHTS)
    )
    text, _ = await screens.render("biz", ctx)
    assert "Бот подключён" in text and "Не выдано" not in text

    optional = {**ALL_RIGHTS, "can_manage_stories": False}
    await upsert_connection(
        CONNECTION_ID, USER, USER, True, rights_json=json.dumps(optional)
    )
    text, _ = await screens.render("biz", ctx)
    assert "Бот подключён" in text and "Историй" in text


async def test_mirror_screen_and_token_flow(database, monkeypatch):
    await onboard()
    monkeypatch.setattr(settings, "PLAN_LIMITS_FREE", "mirrors=1")
    message = FakeMessage()
    state = make_state()
    await press(message, "m:mirror", state)
    text = message.last["text"]
    assert "Лимит:</b> у вас 0 из 1" in text
    assert "m:mirror:add" in callbacks(message.last["reply_markup"])

    await press(message, "m:mirror:add", state)
    assert await state.get_state() == MirrorState.waiting_for_token.state
    assert "Жду токен" in message.last["text"]
    assert callbacks(message.last["reply_markup"]) == [None, "m:mirror:cancel"]

    await press(message, "m:mirror:cancel", state)
    assert await state.get_state() is None
    assert "Зеркало</b>" in message.last["text"]


async def test_leaving_token_input_by_any_button_clears_state(database):
    await onboard()
    message, state = FakeMessage(), make_state()
    await press(message, "m:mirror:add", state)
    await press(message, "m:main", state)
    assert await state.get_state() is None


async def test_mirror_screen_shows_running_mirror(database, monkeypatch):
    await onboard()
    await save_mirror(USER, b"enc", 5, "mirrorbot", 1)
    monkeypatch.setattr(mirror_manager, "is_running", lambda owner: True)
    text, markup = await screens.render("mirror", Ctx(USER, "ru", "helperbot"))
    assert "@mirrorbot работает" in text
    # работающее зеркало: действия вместо «Создать» (замена токена, отключение)
    assert {"m:mirror:check", "m:mirror:off"} <= set(callbacks(markup))


async def test_tutorials(database):
    await onboard()
    message, state = FakeMessage(), make_state()
    await press(message, "m:tut", state)
    assert callbacks(message.last["reply_markup"])[:4] == [
        f"m:tut:{t}" for t in start_args.TOPICS
    ]
    await press(message, "m:tut:archive", state)
    assert "Архив удалённого" in message.last["text"]
    assert callbacks(message.last["reply_markup"]) == ["m:ar", "m:tut"]
    await press(message, "m:tut:unknown", state)  # неизвестная тема — главное меню
    assert "Что умеет бот?" in message.last["text"]


async def test_language_change_from_menu_returns_to_menu(database):
    await onboard()
    message, state = FakeMessage(), make_state()
    await press(message, "m:lang", state)
    assert "m:main" in callbacks(
        message.last["reply_markup"]
    )  # у выбравшего есть «Назад»
    await press(message, "m:lang:uk", state)
    assert await get_locale(USER) == "uk"
    assert "Що вміє бот?" in message.last["text"]


async def test_unknown_language_code_is_ignored(database):
    await onboard()
    message, state = FakeMessage(), make_state()
    await press(message, "m:lang:xx", state)
    assert await get_locale(USER) == "ru"


async def test_not_modified_is_swallowed(database):
    from aiogram.exceptions import TelegramBadRequest
    from aiogram.methods import EditMessageText

    await onboard()
    message = FakeMessage()

    async def same(text, **kw):
        raise TelegramBadRequest(
            method=EditMessageText(text="x"), message="message is not modified"
        )

    message.edit_text = same
    await press(message, "m:main", make_state())  # не бросает


# --- согласие при подключении мимо /start --------------------------------------------------


async def test_prompt_consent_once(database, bot):
    assert await menu_bot.prompt_consent(bot, USER, 555) is True
    assert "Прежде чем начать" in bot.sent[-1]["text"]
    assert bot.sent[-1]["parse_mode"] == "html" and bot.sent[-1]["chat_id"] == 555
    assert await queries.get_user(USER) is not None  # человек попал в реестр

    await service.accept_consent(USER)
    assert await menu_bot.prompt_consent(bot, USER, 555) is False
    assert len(bot.sent) == 1


async def test_business_connection_asks_for_consent(database, bot):
    from app.features.connection.bot import on_business_connection

    conn = types.SimpleNamespace(
        id="c-new",
        user=types.SimpleNamespace(id=USER, full_name="Аня", username="anya"),
        user_chat_id=USER,
        is_enabled=True,
        rights=None,
    )
    await on_business_connection(conn, bot)
    assert any("Прежде чем начать" in m["text"] for m in bot.sent)
    assert (await Connection.get(connection_id="c-new")).is_enabled


# --- ограничения экранов -----------------------------------------------------------------


@pytest.mark.parametrize("lang", ["ru", "en", "uk"])
async def test_every_screen_fits_caption_and_html(database, lang, monkeypatch):
    """Подпись ≤ 1024 (в задаче 25 к экранам добавится медиа) и корректный HTML."""
    monkeypatch.setattr(
        settings, "TERMS_URL", "https://telegra.ph/Usloviya-ispolzovaniya-11-24"
    )
    monkeypatch.setattr(
        settings, "PRIVACY_URL", "https://telegra.ph/Politika-konfidencialnosti-11-24"
    )
    monkeypatch.setattr(settings, "WEBAPP_URL", "https://app.example")
    await onboard(USER, lang)
    await upsert_connection(
        CONNECTION_ID, USER, USER, True, rights_json=json.dumps({"can_reply": True})
    )
    ctx = Ctx(USER, lang, "a_rather_long_helper_username_bot", "Анна-Мария" * 4)
    names = [
        "main",
        "biz",
        "mirror",
        "mirror_add",
        "tut",
        "lang",
        "consent",
        "declined",
    ]
    names += [f"tut:{topic}" for topic in start_args.TOPICS]
    for name in names:
        text, markup = await screens.render(name, ctx)
        assert len(text) <= 1024, (lang, name, len(text))
        assert (
            html_guard.problems("send_message", {"text": text, "parse_mode": "html"})
            == []
        )
        for button in (b for row in markup.inline_keyboard for b in row):
            assert (
                len(button.text) <= 64
                and (button.callback_data or "").encode().__len__() <= 64
            )


async def test_all_menu_callbacks_have_a_handler_branch(database):
    """Каждая кнопка, которую рисуют экраны, обрабатывается и не падает."""
    await onboard()
    ctx = Ctx(USER, "ru", "helperbot", "Аня")
    for name in [
        "main",
        "biz",
        "mirror",
        "mirror_add",
        "tut",
        "lang",
        "consent",
        "declined",
        "tut:business",
    ]:
        _, markup = await screens.render(name, ctx)
        for data in callbacks(markup):
            if data and data.startswith("m:"):
                message = FakeMessage()
                await press(message, data, make_state())
                assert message.edited, data


# --- слои ----------------------------------------------------------------------------------


def test_menu_logic_layers_do_not_import_aiogram():
    root = Path(__file__).resolve().parent.parent / "app/features/menu"
    for name in ("service", "queries", "models", "start_args"):
        tree = ast.parse((root / f"{name}.py").read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            module = getattr(node, "module", None) or ""
            names = [a.name for a in getattr(node, "names", [])]
            assert "aiogram" not in module and "aiogram" not in names, name


# --- 2, 3. язык и согласие -----------------------------------------------------------


async def test_first_run_language_looks_like_settings(database):
    message, _ = await start()
    text = message.last["text"]
    assert "<b>Выберите язык</b>" in text
    assert "Choose your language" in text and "Оберіть мову" in text
    assert " / " not in text


async def test_consent_has_links_in_text_and_one_button_row(database, monkeypatch):
    monkeypatch.setattr(settings, "TERMS_URL", "https://t.example/terms")
    monkeypatch.setattr(settings, "PRIVACY_URL", "https://t.example/privacy")
    for locale in ("ru", "en", "uk"):
        text, markup = screens.consent(screens.Ctx(USER, locale, "helperbot"))
        assert 'href="https://t.example/terms"' in text
        assert 'href="https://t.example/privacy"' in text
        (row,) = markup.inline_keyboard
        assert [b.callback_data for b in row] == ["m:no", "m:agree"]
        assert "{" not in text


async def test_consent_without_urls_has_no_links(database, monkeypatch):
    monkeypatch.setattr(settings, "TERMS_URL", "")
    text, _ = screens.consent(screens.Ctx(USER, "ru", "helperbot"))
    assert "href" not in text and "Условиями использования" in text


# --- 4. reply-клавиатура -------------------------------------------------------------


def _removals(message: FakeMessage):
    return [
        m
        for m in message.sent
        if isinstance(m.get("reply_markup"), ReplyKeyboardRemove)
    ]


async def test_start_removes_disabled_reply_keyboard(database):
    await onboard()
    message, _ = await start()
    assert len(_removals(message)) == 1
    assert message.removed  # служебное сообщение сразу удалено


async def test_start_keeps_enabled_reply_keyboard(database):
    await onboard()
    await service.toggle_reply_keyboard(USER)
    message, _ = await start()
    assert _removals(message) == []


async def test_start_survives_failed_keyboard_removal(database, monkeypatch):
    await set_locale(USER, "ru")
    message = FakeMessage(USER)
    original = message.answer

    async def answer(text, **kw):
        if isinstance(kw.get("reply_markup"), ReplyKeyboardRemove):
            raise RuntimeError("Telegram down")
        return await original(text, **kw)

    message.answer = answer
    await menu_bot._drop_reply_keyboard(message)

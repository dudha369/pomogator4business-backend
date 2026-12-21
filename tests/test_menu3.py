"""Меню.3: медиа экранов (кэш file_id по ботам), зеркало с действиями, экран тарифа,
юзербот в меню, reply-клавиатура, предупреждение module_locked."""

import ast
import json
import logging
import time
import types
from pathlib import Path

import pytest
from aiogram.exceptions import TelegramBadRequest
from aiogram.methods import GetMe
from aiogram.types import FSInputFile, ReplyKeyboardMarkup, ReplyKeyboardRemove

from app.features.alerts import bot as alerts_bot_module
from app.features.alerts.models import Alert
from app.features.limits import queries as limit_queries
from app.features.limits.bot import gate
from app.features.menu import assets, media, screens, service
from app.features.menu import bot as menu_bot
from app.features.menu.models import BotAsset
from app.features.menu.screens import Ctx
from app.features.mirror.manager import mirror_manager
from app.features.mirror.models import MirrorBot
from app.features.mirror.queries import get_mirror, save_mirror
from app.features.mirror.setup import disconnect_mirror
from app.platform import emoji
from app.platform.emoji import strip_tags
from app.platform.i18n import LOCALES
from app.platform.ttl_cache import clear_all
from config import settings
from db.models.connection import upsert_connection
from tests.conftest import CONNECTION_ID

from .test_menu import (
    ALL_RIGHTS,
    USER,
    FakeCall,
    FakeMessage,
    callbacks,
    make_state,
    onboard,
    press,
    start,
)

LANGS = ("ru", "en", "uk")


@pytest.fixture(autouse=True)
def fresh(monkeypatch, tmp_path):
    monkeypatch.setattr(menu_bot, "Message", FakeMessage)
    monkeypatch.setattr(assets, "ASSETS_DIR", tmp_path)  # файлы оформления — свои
    monkeypatch.setattr(media, "_reported", {})
    assets._versions.clear()
    clear_all()


# --- фейки ----------------------------------------------------------------------------


class Bot:
    def __init__(self, bot_id=1):
        self.id = bot_id

    async def me(self):
        return types.SimpleNamespace(username="helperbot")


class MediaMessage(FakeMessage):
    """FakeMessage с медиа-методами; записывает, что и как было показано."""

    def __init__(self, *, media_kind=None, user_id=USER):
        super().__init__(user_id)
        self.photo = (
            [types.SimpleNamespace(file_id="p")] if media_kind == "photo" else None
        )
        self.animation = (
            types.SimpleNamespace(file_id="a") if media_kind == "animation" else None
        )
        self.video = self.document = None
        self.animations: list[dict] = []
        self.photos: list[dict] = []
        self.media_edits: list[dict] = []
        self.fail: list[Exception] = []  # исключения для ближайших медиа-вызовов

    def _maybe_fail(self):
        if self.fail:
            raise self.fail.pop(0)

    async def answer_animation(self, source, **kw):
        self._maybe_fail()
        self.animations.append({"source": source, **kw})
        self.history.append(self.animations[-1])
        return types.SimpleNamespace(
            animation=types.SimpleNamespace(file_id="FID-A"), photo=None
        )

    async def answer_photo(self, source, **kw):
        self._maybe_fail()
        self.photos.append({"source": source, **kw})
        self.history.append(self.photos[-1])
        return types.SimpleNamespace(
            animation=None, photo=[types.SimpleNamespace(file_id="FID-P")]
        )

    async def edit_media(self, input_media, **kw):
        self._maybe_fail()
        self.media_edits.append({"media": input_media, **kw})
        self.history.append(self.media_edits[-1])
        return types.SimpleNamespace(
            animation=types.SimpleNamespace(file_id="FID-E"), photo=None
        )


def put(tmp_path, name, content=b"x"):
    (tmp_path / name).write_bytes(content)


def bad_request(text="Bad Request: wrong file identifier"):
    return TelegramBadRequest(method=GetMe(), message=text)


# --- ключи и файлы --------------------------------------------------------------------


def test_asset_key_per_screen():
    key = assets.asset_key
    assert key("main") == "main"
    assert key("tut:archive") == "tut_archive"
    assert key("fg:games") == key("fm:ttt") == key("fn") == "fn"
    assert key("set_tz") == key("set_archive") == key("set") == "set"
    assert key("mirror_add") == key("mirror_off") == "mirror"
    assert key("declined") == "consent"


def test_find_picks_file_by_extension_and_changes_version(tmp_path):
    assert assets.find("main") is None
    put(tmp_path, "main.mp4", b"one")
    first = assets.find("main")
    assert (first.kind, first.key) == ("animation", "main")
    put(tmp_path, "main.mp4", b"two!")
    assert assets.find("main").version != first.version
    put(tmp_path, "plan.png")
    assert assets.find("plan").kind == "photo"


def test_find_ignores_file_too_big_for_bot_api(tmp_path, monkeypatch):
    put(tmp_path, "main.mp4", b"12345")
    monkeypatch.setitem(assets.MAX_BYTES, "animation", 4)
    assert assets.find("main") is None


# --- показ экрана ---------------------------------------------------------------------


async def test_without_file_screen_is_plain_text(database):
    message = MediaMessage()
    await media.present(Bot(), message, "main", "text", None, edit=False)
    assert message.sent[0]["parse_mode"] == "html" and not message.animations
    await media.present(Bot(), message, "main", "text2", None, edit=True)
    assert message.edited[0]["text"] == "text2"


async def test_first_show_uploads_file_and_caches_file_id_per_bot(database, tmp_path):
    put(tmp_path, "main.mp4")
    message = MediaMessage()
    await media.present(Bot(1), message, "main", "caption", None, edit=False)
    sent = message.animations[0]
    assert isinstance(sent["source"], FSInputFile)
    assert (sent["caption"], sent["parse_mode"]) == ("caption", "html")
    row = await BotAsset.get(bot_id=1, key="main")
    assert (row.file_id, row.kind) == ("FID-A", "animation")

    # второй показ — по file_id, без загрузки
    other = MediaMessage()
    await media.present(Bot(1), other, "main", "again", None, edit=False)
    assert other.animations[0]["source"] == "FID-A"
    # у другого бота (зеркала) свой file_id: файл грузится заново
    third = MediaMessage()
    await media.present(Bot(2), third, "main", "x", None, edit=False)
    assert isinstance(third.animations[0]["source"], FSInputFile)
    assert await BotAsset.filter(key="main").count() == 2


async def test_new_file_version_replaces_cached_row(database, tmp_path):
    put(tmp_path, "main.mp4", b"v1")
    await media.present(Bot(), MediaMessage(), "main", "t", None, edit=False)
    put(tmp_path, "main.mp4", b"version-two")
    await media.present(Bot(), MediaMessage(), "main", "t", None, edit=False)
    rows = await BotAsset.filter(bot_id=1, key="main")
    assert len(rows) == 1  # старая версия не копится


async def test_photo_file_is_sent_as_photo(database, tmp_path):
    put(tmp_path, "plan.jpg")
    message = MediaMessage()
    await media.present(Bot(), message, "plan", "t", None, edit=False)
    assert message.photos and not message.animations
    assert (await BotAsset.get(key="plan")).file_id == "FID-P"


async def test_text_message_becomes_media_new_first_then_old_deleted(
    database, tmp_path
):
    put(tmp_path, "main.mp4")
    message = MediaMessage()
    await media.present(Bot(), message, "main", "t", None, edit=True)
    assert message.animations and message.deleted and not message.edited


async def test_media_message_edited_in_place(database, tmp_path):
    put(tmp_path, "main.mp4")
    message = MediaMessage(media_kind="animation")
    await media.present(Bot(), message, "main", "t", None, edit=True)
    assert message.media_edits and not message.deleted
    assert message.media_edits[0]["media"].caption == "t"


async def test_media_message_to_screen_without_file_is_replaced_by_text(database):
    message = MediaMessage(media_kind="animation")
    await media.present(Bot(), message, "lang", "t", None, edit=True)
    assert message.sent and message.deleted and not message.edited


async def test_long_caption_goes_without_media(database, tmp_path):
    put(tmp_path, "main.mp4")
    message = MediaMessage()
    await media.present(Bot(), message, "main", "я" * 1025, None, edit=False)
    assert not message.animations and message.sent


async def test_failure_shows_text_and_is_reported_once_a_day(
    database, tmp_path, caplog
):
    put(tmp_path, "main.mp4")
    with caplog.at_level(logging.ERROR, logger="bot.menu"):
        for _ in range(2):
            message = MediaMessage()
            message.fail = [bad_request("Bad Request: wrong type of the web page")]
            await media.present(Bot(), message, "main", "t", None, edit=False)
            assert message.sent and not message.animations  # экран всё равно показан
    # ERROR с exc_info попадает в журнал наблюдаемости; не чаще раза в сутки на экран
    errors = [r for r in caplog.records if r.name == "bot.menu" and r.exc_info]
    assert len(errors) == 1
    assert not await BotAsset.filter(key="main").exists()


async def test_stale_file_id_is_forgotten_and_file_reuploaded(database, tmp_path):
    put(tmp_path, "main.mp4")
    asset = assets.find("main")
    await assets.remember(1, asset, "STALE")
    message = MediaMessage()
    message.fail = [bad_request()]  # первый вызов (по file_id) отказывает
    await media.present(Bot(), message, "main", "t", None, edit=False)
    assert isinstance(message.animations[0]["source"], FSInputFile)
    assert (await BotAsset.get(key="main")).file_id == "FID-A"


async def test_not_modified_is_not_an_error(database, tmp_path, caplog):
    put(tmp_path, "main.mp4")
    message = MediaMessage(media_kind="animation")
    message.fail = [bad_request("Bad Request: message is not modified")]
    with caplog.at_level(logging.ERROR, logger="bot.menu"):
        await media.present(Bot(), message, "main", "t", None, edit=True)
    assert not caplog.records and not message.sent


def test_assets_and_overview_do_not_import_aiogram():
    for path in ("app/features/menu/assets.py", "app/features/limits/overview.py"):
        tree = ast.parse(Path(path).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            names = (
                [a.name for a in node.names]
                if isinstance(node, ast.Import)
                else [node.module or ""]
                if isinstance(node, ast.ImportFrom)
                else []
            )
            assert not any(n.startswith("aiogram") for n in names), path


# --- через меню: media.present используется на всех экранах -----------------------------


async def test_menu_screen_uses_media_when_file_exists(database, tmp_path):
    await onboard()
    put(tmp_path, "main.mp4")
    message = MediaMessage()
    await menu_bot.cmd_start(
        message, types.SimpleNamespace(args=None), make_state(), Bot()
    )
    assert message.animations and message.animations[0]["reply_markup"]


# --- зеркало --------------------------------------------------------------------------


async def test_mirror_screen_by_state(database, monkeypatch):
    await onboard()
    ctx = Ctx(USER, "ru", "helperbot")
    text, markup = await screens.render("mirror", ctx)
    assert callbacks(markup) == ["m:mirror:add", "m:main"]

    await save_mirror(USER, b"enc", 5, "mirrorbot", 1_700_000_000)
    monkeypatch.setattr(mirror_manager, "is_running", lambda owner: True)
    text, markup = await screens.render("mirror", ctx)
    assert "@mirrorbot работает" in text and "Подключено: 14.11.2023" in text
    assert callbacks(markup) == [
        "m:mirror:check",
        "m:mirror:add",
        "m:mirror:off",
        "m:main",
    ]

    monkeypatch.setattr(mirror_manager, "is_running", lambda owner: False)
    text, _ = await screens.render("mirror", ctx)
    assert "не запущено" in text and "/unmirror" not in text


async def test_mirror_disconnect_needs_confirmation_and_stops_manager(
    database, monkeypatch
):
    await onboard()
    await save_mirror(USER, b"enc", 5, "mirrorbot", 1)
    stopped = []

    async def stop(owner_id):
        stopped.append(owner_id)

    monkeypatch.setattr(mirror_manager, "stop_mirror", stop)
    monkeypatch.setattr(mirror_manager, "is_running", lambda owner: True)
    message, state = FakeMessage(), make_state()

    await press(message, "m:mirror:off", state)
    assert (
        "Отключить зеркало?" in message.last["text"]
        and "@mirrorbot" in message.last["text"]
    )
    assert callbacks(message.last["reply_markup"]) == ["m:mirror:yes", "m:mirror"]
    assert await get_mirror(USER) and not stopped  # пока ничего не изменилось

    await press(message, "m:mirror", state)  # «Отмена»
    assert await get_mirror(USER)

    call = await press(message, "m:mirror:yes", state)
    assert stopped == [USER] and await get_mirror(USER) is None
    assert call.toasts == ["Зеркало отключено"]
    assert callbacks(message.last["reply_markup"]) == ["m:mirror:add", "m:main"]


async def test_mirror_check_toast(database, monkeypatch):
    await onboard()
    await save_mirror(USER, b"enc", 5, "mirrorbot", 1)
    monkeypatch.setattr(mirror_manager, "is_running", lambda owner: False)
    call = await press(FakeMessage(), "m:mirror:check", make_state())
    assert call.toasts == ["Зеркало подключено, но не запущено"]


async def test_mirror_replace_token_enters_token_input(database):
    from app.features.mirror.bot import MirrorState

    await onboard()
    await save_mirror(USER, b"enc", 5, "mirrorbot", 1)
    state = make_state()
    await press(FakeMessage(), "m:mirror:add", state)
    assert await state.get_state() == MirrorState.waiting_for_token.state


async def test_disconnect_mirror_is_shared_and_idempotent(database, monkeypatch):
    async def stop(owner_id):
        pass

    monkeypatch.setattr(mirror_manager, "stop_mirror", stop)
    assert await disconnect_mirror(USER) is False
    await save_mirror(USER, b"enc", 5, "mirrorbot", 1)
    assert await disconnect_mirror(USER) is True
    assert not await MirrorBot.filter(owner_id=USER).exists()


# --- юзербот в меню ----------------------------------------------------------------------


async def test_userbot_screen_inside_menu(database, monkeypatch):
    await onboard()
    monkeypatch.setattr(settings, "TELEGRAM_API_ID", 1)
    monkeypatch.setattr(settings, "TELEGRAM_API_HASH", "h")
    monkeypatch.setattr("app.features.userbot.service.unavailable_reason", lambda: None)
    message, state = FakeMessage(), make_state()
    await press(message, "m:ub", state)
    assert "Юзербот" in message.last["text"]
    assert message.last["parse_mode"] == "html"  # раньше разметка шла без parse_mode
    assert {"ub:connect", "m:main"} <= set(callbacks(message.last["reply_markup"]))


async def test_start_userbot_argument_opens_the_same_screen(database, monkeypatch):
    await onboard()
    monkeypatch.setattr(settings, "TELEGRAM_API_ID", 1)
    monkeypatch.setattr(settings, "TELEGRAM_API_HASH", "h")
    message, _ = await start("userbot")
    assert "Юзербот" in message.last["text"]


async def test_userbot_chat_screens_use_html(database, monkeypatch):
    from app.features.userbot import bot as userbot_bot

    monkeypatch.setattr(settings, "TELEGRAM_API_ID", 1)
    monkeypatch.setattr(settings, "TELEGRAM_API_HASH", "h")
    message = MediaMessage(media_kind="animation")
    call = FakeCall(message, "ub:menu")
    await userbot_bot.cb_menu(call, Bot())
    # экран с оформлением пересоздаётся текстом, разметка включена
    assert message.sent and message.sent[0]["parse_mode"] == "html" and message.deleted
    plain = FakeMessage()
    await userbot_bot._edit(plain, "<b>x</b>", None)
    assert plain.edited[0]["parse_mode"] == "html"


# --- тариф ----------------------------------------------------------------------------


async def test_plan_screen_free_shows_limits_and_usage(database):
    await onboard()
    await save_mirror(USER, b"enc", 5, "m", 1)
    text, markup = await screens.render("plan", Ctx(USER, "ru", "helperbot"))
    assert "Тариф: Free</b>" in text
    assert "Зеркала: 1 из 1" in text
    assert "Группы и каналы: 0 из 3" in text
    assert "Файлы в архиве: 0 из 100 МБ" in text
    assert "Хранить записи: 14 дн." in text
    assert callbacks(markup) == ["bill:menu", "bill:ref", "m:main"]
    assert "Группы и каналы: <b>3 / 15 / 50</b>" in text


async def test_plan_screen_paid_plan_with_expiry(database):
    await onboard()
    expires = int(time.time()) + 86400 * 10
    await limit_queries.set_plan(USER, "pro", expires_at=expires, source="payment")
    clear_all()
    text, _ = await screens.render("plan", Ctx(USER, "ru", "helperbot"))
    assert "Тариф: Pro</b>, действует до " in text
    assert "Зеркала: 0 из" in text
    assert "Хранить записи: 60 дн." in text


async def test_plan_screen_for_admin(database, monkeypatch):
    await onboard()
    monkeypatch.setattr(settings, "ADMIN_USER_IDS", str(USER))
    clear_all()
    text, _ = await screens.render("plan", Ctx(USER, "ru", "helperbot"))
    assert "Администратор" in text and "ограничений нет" in text
    assert "Ваши лимиты" not in text


async def test_plan_button_in_main_menu_opens_plan(database):
    await onboard()
    message, state = FakeMessage(), make_state()
    await press(message, "m:plan", state)
    assert "Тариф:" in message.last["text"]


async def test_plan_from_alert_arrives_as_new_message(database):
    await onboard()
    message = FakeMessage()
    await press(message, "m:plan:new", make_state())
    assert message.sent and not message.edited  # предупреждение не заменяется


@pytest.mark.parametrize("lang", LANGS)
async def test_new_screens_fit_caption_limit(database, monkeypatch, lang):
    await onboard(lang=lang)
    await upsert_connection(
        CONNECTION_ID, USER, USER, True, rights_json=json.dumps(ALL_RIGHTS)
    )
    await save_mirror(USER, b"enc", 5, "a_long_mirror_bot_name", 1)
    monkeypatch.setattr(mirror_manager, "is_running", lambda owner: True)
    monkeypatch.setattr(settings, "TELEGRAM_API_ID", 1)
    monkeypatch.setattr(settings, "TELEGRAM_API_HASH", "h")
    ctx = Ctx(USER, lang, "helperbot")
    for screen in ("mirror", "mirror_off", "plan", "userbot", "set", "main"):
        text, _ = await screens.render(screen, ctx)
        assert len(text) <= assets.CAPTION_LIMIT, (screen, lang, len(text))


# --- reply-клавиатура -------------------------------------------------------------------


def _rk_icon(message):
    rows = message.last["reply_markup"].inline_keyboard
    return next(
        b.icon_custom_emoji_id
        for row in rows
        for b in row
        if b.text == "Клавиатура внизу чата"
    )


async def test_reply_keyboard_toggle_in_settings(database):
    await onboard()
    message, state = FakeMessage(), make_state()
    await press(message, "m:set", state)
    assert "m:rk" in callbacks(message.last["reply_markup"])
    assert _rk_icon(message) == emoji.E.cancel.id

    await press(message, "m:rk", state)
    assert isinstance(message.sent[-1]["reply_markup"], ReplyKeyboardMarkup)
    keyboard = message.sent[-1]["reply_markup"]
    # включающее сообщение остаётся: с удалённым клиент прячет и клавиатуру
    assert message.sent[-1]["text"] == "." and not message.removed
    assert [b.text for row in keyboard.keyboard for b in row] == [
        "Меню",
        "Функционал",
        "Тариф",
        "Настройки",
    ]
    assert keyboard.is_persistent
    assert await service.reply_keyboard_enabled(USER)
    assert _rk_icon(message) == emoji.E.ok.id

    await press(message, "m:rk", state)
    assert isinstance(message.sent[-1]["reply_markup"], ReplyKeyboardRemove)
    # убирающее сообщение и прежний носитель клавиатуры удаляются
    assert len(message.removed) == 2
    assert not await service.reply_keyboard_enabled(USER)


async def test_reply_keyboard_is_off_by_default(database):
    await onboard()
    assert not await service.reply_keyboard_enabled(USER)


@pytest.mark.parametrize(
    ("lang", "label", "expected"),
    [
        ("ru", "Тариф", "Тариф:"),
        ("en", "Plan", "Plan:"),
        ("uk", "Налаштування", "Налаштування"),
    ],
)
async def test_reply_button_opens_screen_in_any_language(
    database, lang, label, expected
):
    await onboard(lang=lang)
    message = FakeMessage(text=label)
    await menu_bot.on_reply_button(message, make_state(), Bot())
    assert expected in message.last["text"]


def test_reply_button_texts_cover_every_language():
    for lang in LANGS:
        for key in ("menu.rk.menu", "menu.rk.fn", "menu.rk.plan", "menu.rk.set"):
            assert LOCALES[lang][key] in menu_bot._RK_TEXTS


# --- module_locked --------------------------------------------------------------------


async def test_locked_module_alert_has_own_code_and_plan_button(
    database, alerts_bot, monkeypatch
):
    monkeypatch.setattr("app.features.limits.bot._module_reported", {})
    await limit_queries.set_feature("free", "ping", enabled=False)
    clear_all()
    assert await gate(USER, "ping") is False
    alert = await Alert.get(owner_id=USER)
    assert alert.code == "module_locked:ping"
    (sent,) = alerts_bot.sent
    assert strip_tags(sent["text"]).startswith("🔒 Недоступно на вашем тарифе")
    assert "Ваш тариф: «free»" in sent["text"]
    assert "m:plan:new" in callbacks(sent["reply_markup"])


async def test_quota_alert_mentions_limit(database, alerts_bot, monkeypatch):
    monkeypatch.setattr("app.features.limits.bot._module_reported", {})
    await limit_queries.set_feature("free", "ping", quota=1, period="week")
    clear_all()
    assert await gate(USER, "ping") is True
    assert await gate(USER, "ping") is False
    (sent,) = alerts_bot.sent
    assert "Исчерпан лимит: 1 / неделю" in sent["text"]


async def test_plan_button_under_every_limit_alert(database, alerts_bot):
    for code in ("limit_reached:mirrors", "limit_reached:archive_entries"):
        markup = alerts_bot_module.keyboard(1, "ru", {}, code)
        assert "m:plan:new" in callbacks(markup)
    markup = alerts_bot_module.keyboard(1, "ru", {}, "command_failed:dice")
    assert "m:plan:new" not in callbacks(markup)


@pytest.mark.parametrize("lang", LANGS)
def test_module_locked_texts_exist_in_all_languages(lang):
    for key in (
        "alert.module_locked.title",
        "alert.module_locked.text",
        "alert.btn.plan",
    ):
        assert key in LOCALES[lang]

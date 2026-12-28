"""Задача 53: русские алиасы, их настройка, reply-клавиатура, «Новый собеседник»."""

import types

import pytest

from app.features.games.bot.wordle_dictionary import WORDS
from app.features.games.service import get_game
from app.features.menu import bot as menu_bot
from app.features.menu import screens_aliases, service
from app.features.scamcheck import providers, render
from app.features.scamcheck import service as scam
from app.features.scamcheck.bot import _usernames
from app.platform import emoji
from app.platform.telegram import aliases
from app.platform.telegram.default_aliases import DEFAULT_ALIASES
from app.platform.telegram.registry import fold, registry
from db.models.command_alias import add_command_alias, count_command_aliases
from tests.conftest import (
    CONNECTION_ID,
    OWNER_ID,
    init_data_headers,
    make_message,
    on_business_message,
)
from tests.test_menu import (
    USER,
    FakeMessage,
    callbacks,
    make_state,
    onboard,
    press,
)
from tests.test_menu import FakeBot as MenuBot


@pytest.fixture(autouse=True)
def _as_message(monkeypatch):
    monkeypatch.setattr(menu_bot, "Message", FakeMessage)


# --- набор алиасов -----------------------------------------------------------


def _commands():
    return {c.name: c for cmds in registry.modules().values() for c in cmds}


def test_every_command_has_russian_alias():
    missing = set(_commands()) - set(DEFAULT_ALIASES) - {"2048"}
    assert not missing
    assert not set(DEFAULT_ALIASES) - set(_commands())  # нет опечаток в именах


def test_aliases_do_not_collide():
    seen: dict[str, str] = {}
    for name, cmd in _commands().items():
        for alias in (name, *cmd.aliases):
            key = fold(alias)
            assert seen.setdefault(key, name) == name, (alias, seen[key], name)


def test_default_aliases_are_not_wordle_words():
    words = {fold(w) for w in WORDS}
    assert not words & {fold(a) for names in DEFAULT_ALIASES.values() for a in names}


def test_yo_and_case_are_ignored():
    assert registry.find("САПЕР") is registry.find("сапёр") is registry.find("ms")


# --- настройки владельца ------------------------------------------------------


async def test_owner_can_move_disable_and_restore(database):
    assert (await aliases.resolve(OWNER_ID, "флуд")).name == "spam"

    assert await aliases.remove(OWNER_ID, "флуд")
    assert await aliases.resolve(OWNER_ID, "флуд") is None
    assert not await aliases.remove(OWNER_ID, "флуд")  # уже отключён
    assert await count_command_aliases(OWNER_ID) == 0  # не занимает лимит

    assert await aliases.add(OWNER_ID, "ping", ".Флуд", ".") is None  # перенос
    assert (await aliases.resolve(OWNER_ID, "флуд")).name == "ping"
    assert await aliases.remove(OWNER_ID, "флуд")  # вернулся стандартный
    assert (await aliases.resolve(OWNER_ID, "флуд")).name == "spam"


async def test_canonical_name_cannot_be_taken(database):
    assert await aliases.add(OWNER_ID, "ping", "spam") == "taken"
    assert await aliases.add(OWNER_ID, "ping", "два слова") == "invalid"
    await add_command_alias(OWNER_ID, "dice", "ping")  # старая запись в БД
    assert (await aliases.resolve(OWNER_ID, "dice")).name == "dice"


async def test_old_custom_alias_wins_over_new_default(database):
    await add_command_alias(OWNER_ID, "спам", "ping")
    assert (await aliases.resolve(OWNER_ID, "спам")).name == "ping"


async def test_wordle_guess_is_not_eaten_by_alias(connection, bot):
    await on_business_message(make_message(".word кошка", from_id=OWNER_ID), bot)
    await on_business_message(make_message(".шутка", from_id=OWNER_ID), bot)
    chat_id = make_message("x", from_id=OWNER_ID).chat.id
    game = await get_game("wordle", CONNECTION_ID, chat_id)
    assert "ШУТКА" in game["guesses"]


# --- экран алиасов -----------------------------------------------------------


async def test_alias_screen_toggles_and_adds(database):
    await onboard()
    message, state = FakeMessage(), make_state()
    await press(message, "m:al:spam", state)
    buttons = [c for c in callbacks(message.last["reply_markup"]) if "m:ax:" in c]
    assert len(buttons) == len(DEFAULT_ALIASES["spam"])
    assert all(len(c.encode()) <= 64 for c in buttons)

    await press(message, buttons[0], state)
    off = [a for a in await aliases.of_command(USER, "spam") if not a.on]
    assert len(off) == 1
    await press(message, buttons[0], state)
    assert all(a.on for a in await aliases.of_command(USER, "spam"))

    await press(message, "m:aa:spam", state)
    typed = FakeMessage(text=".потоп")
    await menu_bot.on_new_alias(typed, state, MenuBot())
    assert (await aliases.resolve(USER, "потоп")).name == "spam"


async def test_multi_command_module_asks_for_command(database):
    await onboard()
    message, state = FakeMessage(), make_state()
    await press(message, "m:al:dice", state)
    assert "m:alc:dart" in callbacks(message.last["reply_markup"])


async def test_stale_alias_button_changes_nothing(database):
    assert await screens_aliases.toggle(USER, "spam", "0") == "menu.al.toast.stale"


# --- reply-клавиатура --------------------------------------------------------


class Press(FakeMessage):
    def __init__(self, message_id, deleted):
        super().__init__(text="Меню")
        self.message_id = message_id

        async def delete_message(chat_id, message_id):
            deleted.append(message_id)

        self.bot = types.SimpleNamespace(delete_message=delete_message, id=1)


async def test_reply_button_cleans_press_and_previous_menu(database, monkeypatch):
    await onboard()
    await service.toggle_reply_keyboard(USER)
    menu_bot._rk_menus.clear()
    shown = iter([("main", 500), ("main", 501)])

    async def fake_show(*args, **kwargs):
        return next(shown)

    monkeypatch.setattr(menu_bot, "_show", fake_show)
    deleted: list[int] = []
    await menu_bot.on_reply_button(Press(10, deleted), make_state(), MenuBot())
    await menu_bot.on_reply_button(Press(11, deleted), make_state(), MenuBot())
    assert deleted == [10, 11, 500]


def test_reply_button_works_during_input():
    handler = next(
        h
        for h in menu_bot.router.message.handlers
        if h.callback is menu_bot.on_reply_button
    )
    assert not any("StateFilter" in repr(f.callback) for f in handler.filters)


# --- «Новый собеседник» ------------------------------------------------------


def _user(username="anna"):
    return types.SimpleNamespace(id=555, full_name="Анна", username=username)


def test_notice_lines_and_single_blue_button():
    result = scam.Result(providers.Verdict(), ("cas",))
    text = render.build_text("ru", _user(), result, 2021, ["anna", "anna_shop"])
    assert emoji.E.plane.id in text
    assert "<code>@anna</code>, <code>@anna_shop</code>" in text
    for label in ("Чат:", "Имя пользователя:", "ID:", "Создан:", "Проверка:"):
        assert f"<b>{label}</b>" in text
    rows = render.keyboard("ru").inline_keyboard
    assert [(b.callback_data, b.style) for r in rows for b in r] == [
        ("sc:off", "primary")
    ]


def test_notice_without_username_and_year():
    result = scam.Result(providers.Verdict(), ("cas",))
    text = render.build_text("ru", _user(None), result, None)
    assert "Имя пользователя" not in text and "Создан" not in text


@pytest.mark.parametrize(
    ("chat", "expected"),
    [
        (
            types.SimpleNamespace(active_usernames=["a_one", "a_two"]),
            ["a_one", "a_two"],
        ),
        (types.SimpleNamespace(active_usernames=None), ["anna"]),
        (None, ["anna"]),
    ],
)
async def test_all_active_usernames(chat, expected):
    class Bot:
        async def get_chat(self, chat_id):
            if chat is None:
                raise RuntimeError("chat not found")
            return chat

    assert await _usernames(Bot(), _user()) == expected


# --- сквозные пути -----------------------------------------------------------


async def test_russian_alias_runs_command_in_business_chat(
    connection, bot, monkeypatch
):
    called = []

    async def handler(ctx):
        called.append(ctx.args)

    monkeypatch.setattr(registry.find("ping"), "handler", handler)
    await on_business_message(make_message(".пинг", from_id=OWNER_ID), bot)
    await aliases.remove(OWNER_ID, "пинг")
    await on_business_message(make_message(".пинг", from_id=OWNER_ID), bot)
    assert called == [""]


async def test_api_disable_and_backup_roundtrip(client):
    h = init_data_headers()
    assert (await client.delete("/api/aliases/флуд", headers=h)).status_code == 200
    assert (await client.get("/api/aliases", headers=h)).json() == {"aliases": []}
    backup = (await client.get("/api/backup/export", headers=h)).json()
    assert {"alias": "флуд", "command": ""} in backup["aliases"]

    await aliases.add(OWNER_ID, "spam", "флуд")  # вернули
    r = await client.post("/api/backup/import", headers=h, json=backup)
    assert r.status_code == 200
    assert await aliases.resolve(OWNER_ID, "флуд") is None


async def test_alias_input_reports_taken_name(database):
    await onboard()
    message, state = FakeMessage(), make_state()
    await press(message, "m:aa:ping", state)
    typed = FakeMessage(text="spam")
    await menu_bot.on_new_alias(typed, state, MenuBot())
    assert "занят" in typed.last["text"]

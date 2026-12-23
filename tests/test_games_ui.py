"""Игры (задача 47): регрессии, шашки (разворот, сдаться, отменить), сапёр, повтор."""

import pytest
from aiogram.exceptions import TelegramBadRequest
from aiogram.methods import EditMessageText

from app.features.games.bot.again import on_again
from app.features.games.bot.checkers import cmd_chk, on_chk_callback
from app.features.games.bot.city import cmd_city, next_letter
from app.features.games.bot.g2048 import cmd_2048, on_2048_callback
from app.features.games.bot.minesweeper import (
    cmd_ms,
    on_ms_callback,
    resolve_bomb_count,
)
from app.features.games.bot.rps import on_rps_callback
from app.features.games.service import get_game, save_game

from .conftest import CONNECTION_ID
from .test_games import ANYA, BORIS, CHAT, Call, clean_mentions, command_ctx  # noqa: F401


def buttons(markup):
    return [b for row in markup.inline_keyboard for b in row]


def datas(markup):
    return [b.callback_data for b in buttons(markup)]


async def press(handler, data, user, bot, **kw):
    call = Call(data, user, "Аня" if user == ANYA else "Боря", **kw)
    if handler in (on_again, on_rps_callback):  # им Bot не нужен
        await handler(call)
    else:
        await handler(call, bot)
    return call


async def start_chk(connection, bot):
    await cmd_chk(command_ctx(bot, connection, ANYA, "Аня"))
    await press(on_chk_callback, "chk:accept", BORIS, bot)


async def chk():
    return await get_game("chk", CONNECTION_ID, CHAT)


async def ms():
    return await get_game("ms", CONNECTION_ID, CHAT)


async def start_ms(connection, bot, *setup):
    await cmd_ms(command_ctx(bot, connection, ANYA, "Аня"))
    for data in (*setup, "ms:start"):
        await press(on_ms_callback, data, ANYA, bot)


# --- регрессии ---------------------------------------------------------------


def test_bomb_count_is_clamped_to_field():
    """27 мин с поля 9×9 на 6×6 давали победу первым ходом."""
    assert resolve_bomb_count(6, "27") == 12
    assert resolve_bomb_count(8, "auto") == 9


async def test_minesweeper_fields_fit_telegram_row(connection, bot):
    await cmd_ms(command_ctx(bot, connection, ANYA, "Аня"))
    sizes = [d for d in datas(bot.edited[-1]["reply_markup"]) if "ms:size:" in d]
    assert sizes == ["ms:size:6", "ms:size:8"]


@pytest.mark.parametrize(
    ("game", "command", "handler", "data"),
    [
        ("chk", cmd_chk, on_chk_callback, "chk:accept"),
        ("ms", cmd_ms, on_ms_callback, "ms:start"),
        ("g2048", cmd_2048, on_2048_callback, "g2048:restart"),
    ],
)
async def test_old_message_does_not_control_new_game(
    connection, bot, game, command, handler, data
):
    await command(command_ctx(bot, connection, ANYA, "Аня"))
    before = await get_game(game, CONNECTION_ID, CHAT)
    user = BORIS if game == "chk" else ANYA
    call = await press(handler, data, user, bot, message_id=1)
    assert not call.edits and "неактуальна" in call.answers[-1]
    assert await get_game(game, CONNECTION_ID, CHAT) == before


async def test_coop_partner_can_switch_flag_mode(connection, bot):
    await start_ms(connection, bot, "ms:coop:toggle")
    await press(on_ms_callback, "ms:mode:flag", BORIS, bot)
    assert (await ms())["flag_mode"] is True


async def test_rps_same_result_twice_is_not_an_error(connection, bot):
    call = Call("rps:rock", ANYA, "Аня")

    async def not_modified(*a, **kw):
        raise TelegramBadRequest(
            method=EditMessageText(text="x"), message="message is not modified"
        )

    call.message.edit_text = not_modified
    await on_rps_callback(call)
    assert call.answers[-1]


@pytest.mark.parametrize(
    ("city", "letter"), [("Грозный", "Н"), ("Пермь", "М"), ("Москва", "А")]
)
def test_next_city_letter_is_playable(city, letter):
    assert next_letter(city) == letter


# --- шашки -------------------------------------------------------------------


async def test_board_is_turned_to_the_player_to_move(connection, bot):
    await cmd_chk(command_ctx(bot, connection, ANYA, "Аня"))
    accept = await press(on_chk_callback, "chk:accept", BORIS, bot)
    white = datas(accept.edits[-1]["markup"])[:64]
    assert white.index("chk:23") < white.index("chk:40")  # белые внизу

    await press(on_chk_callback, "chk:40", ANYA, bot)
    move = await press(on_chk_callback, "chk:33", ANYA, bot)
    black = datas(move.edits[-1]["markup"])[:64]
    assert black.index("chk:40") < black.index("chk:23")  # чёрные внизу


async def test_resign_needs_second_press(connection, bot):
    await start_chk(connection, bot)
    first = await press(on_chk_callback, "chk:resign", BORIS, bot)
    assert first.answers[-1] and (await chk())["status"] == "active"
    second = await press(on_chk_callback, "chk:resign", BORIS, bot)
    assert (await chk())["status"] == "finished"
    assert "Аня" in second.edits[-1]["text"] and "сдал" in second.edits[-1]["text"]
    assert "chk:restart" in datas(second.edits[-1]["markup"])


async def test_board_press_resets_resign_confirmation(connection, bot):
    await start_chk(connection, bot)
    await press(on_chk_callback, "chk:resign", ANYA, bot)
    await press(on_chk_callback, "chk:40", ANYA, bot)
    await press(on_chk_callback, "chk:resign", ANYA, bot)
    assert (await chk())["status"] == "active"


async def test_cancel_is_immediate_before_both_moved(connection, bot):
    await start_chk(connection, bot)
    call = await press(on_chk_callback, "chk:cancel", BORIS, bot)
    assert (await chk())["status"] == "finished"
    assert "отменена" in call.edits[-1]["text"]


async def test_cancel_after_opening_needs_opponent(connection, bot):
    await start_chk(connection, bot)
    await save_game("chk", CONNECTION_ID, CHAT, moves=2)
    offer = await press(on_chk_callback, "chk:cancel", ANYA, bot)
    assert (await chk())["status"] == "active"
    assert "предлагает" in offer.edits[-1]["text"]
    await press(on_chk_callback, "chk:cancel", ANYA, bot)  # повтор отзывает
    assert (await chk())["cancel_by"] is None
    await press(on_chk_callback, "chk:cancel", ANYA, bot)
    await press(on_chk_callback, "chk:cancel", BORIS, bot)
    assert (await chk())["status"] == "finished"


async def test_stranger_cannot_resign_or_cancel(connection, bot):
    await start_chk(connection, bot)
    for data in ("chk:resign", "chk:cancel"):
        call = await press(on_chk_callback, data, 999, bot)
        assert call.answers[-1] and not call.edits


async def test_move_withdraws_cancel_offer_and_counts(connection, bot):
    await start_chk(connection, bot)
    await save_game("chk", CONNECTION_ID, CHAT, moves=2)
    await press(on_chk_callback, "chk:cancel", BORIS, bot)
    await press(on_chk_callback, "chk:40", ANYA, bot)
    await press(on_chk_callback, "chk:33", ANYA, bot)
    game = await chk()
    assert game["cancel_by"] is None and game["moves"] == 3


# --- сапёр -------------------------------------------------------------------


async def test_minesweeper_shows_progress_time_and_score(connection, bot):
    await start_ms(connection, bot, "ms:coop:toggle")
    opened = await press(on_ms_callback, "ms:cell:14", BORIS, bot)
    game = await ms()
    count = game["revealed"].count("1")
    assert game["opened_by"] == {str(BORIS): count} and game["started_at"]
    if game["phase"] == "active":
        text = opened.edits[-1]["text"]
        assert f"Открыто: <b>{count}</b> из <b>30</b>" in text
        assert f'<tg-time unix="{game["started_at"]}" format="r">' in text


async def test_minesweeper_final_has_duration_and_players(connection, bot):
    await start_ms(connection, bot, "ms:coop:toggle")
    await press(on_ms_callback, "ms:cell:14", BORIS, bot)
    game = await ms()
    mine = int(game["mines"].strip("[]").split(",")[0])
    await save_game("ms", CONNECTION_ID, CHAT, phase="active", started_at=1)
    lost = await press(on_ms_callback, f"ms:cell:{mine}", ANYA, bot)
    text = lost.edits[-1]["text"]
    assert "Время:" in text and "Боря</a>:" in text


# --- повтор и оформление -----------------------------------------------------


@pytest.mark.parametrize("game", ["quiz", "wordle", "hangman", "guess", "city"])
async def test_again_starts_new_round(connection, bot, game):
    call = await press(on_again, f"again:{game}", BORIS, bot)
    assert call.edits[-1]["parse_mode"] == "html" and "<b>" in call.edits[-1]["text"]
    if game != "quiz":
        assert (await get_game(game, CONNECTION_ID, CHAT))["status"] == "active"


@pytest.mark.parametrize("game", ["wordle", "hangman", "guess", "city"])
async def test_again_does_not_overwrite_running_game(connection, bot, game):
    await press(on_again, f"again:{game}", BORIS, bot)
    before = await get_game(game, CONNECTION_ID, CHAT)
    call = await press(on_again, f"again:{game}", ANYA, bot)
    assert not call.edits and call.answers[-1]
    assert await get_game(game, CONNECTION_ID, CHAT) == before


async def test_city_after_again_accepts_any_letter(connection, bot):
    await press(on_again, "again:city", BORIS, bot)
    ctx = command_ctx(bot, connection, ANYA, "Аня")
    ctx.args = "Уфа"
    await cmd_city(ctx)
    assert (await get_game("city", CONNECTION_ID, CHAT))["next_letter"] == "А"


async def test_ttt_turn_names_the_player(connection, bot):
    from app.features.games.bot.ttt import on_ttt_callback

    from .test_games import start_ttt

    await start_ttt(bot, connection)
    accept = await press(on_ttt_callback, "ttt:accept", BORIS, bot)
    turn = accept.edits[-1]["text"].split("\n")[-1]
    assert "Аня" in turn


# --- часовой пояс и админ-сводка ----------------------------------------------


@pytest.mark.parametrize(
    ("query", "zones"),
    [
        ("paris", ["Europe/Paris"]),
        ("Київ", ["Europe/Kyiv"]),
        ("новосибирск", ["Asia/Novosibirsk"]),
        ("new york", ["America/New_York"]),
        ("zzz", []),
        ("a", []),
    ],
)
def test_timezone_search_by_city(query, zones):
    from app.features.menu.prefs_service import search_zones

    assert search_zones(query) == zones


def test_timezone_search_offers_several():
    from app.features.menu.prefs_service import search_zones
    from app.features.menu.screens_settings import timezone_matches

    zones = search_zones("san")
    assert len(zones) > 1
    _text, markup = timezone_matches("ru", zones)
    assert datas(markup)[: len(zones)] == [f"m:tzz:{z}" for z in zones]


async def test_timezone_saved_by_zone_button(database):
    from app.features.menu import prefs_service

    assert await prefs_service.save_zone(1, "Europe/Paris")
    assert await prefs_service.timezone_name(1) == "Europe/Paris"
    assert not await prefs_service.save_zone(1, "Mars/Olympus")


async def test_admin_overview_has_bots_plans_and_archive(connection):
    import time

    from app.features.admin import users
    from app.features.limits.queries import set_plan
    from app.features.stats.platform import clear_cache

    await set_plan(11, "pro", "admin")
    await set_plan(12, "max", "payment", int(time.time()) + 100)
    await set_plan(13, "max", "payment", int(time.time()) - 100)
    clear_cache()
    o = await users.overview()
    assert o["business"] == 1 and o["paid_pro"] == 1 and o["paid_max"] == 1
    assert o["archive_entries"] == 0 and o["archive_bytes"] == 0

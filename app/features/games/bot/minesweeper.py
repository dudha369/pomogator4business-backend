import json
import random

from aiogram import F, Router
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup

from app.features.games.lock import serialized_game
from app.features.games.service import get_game, save_game
from app.platform.emoji import REGISTRY, E
from app.platform.i18n import t
from app.platform.telegram.registry import command
from db.models.connection import get_connection
from db.models.user_locale import get_locale

router = Router(name="ms")

_AUTO_BOMBS = {6: 6, 8: 9, 9: 12}
_BLANK = "\u200b"
_NUMBER_ICONS = {n: REGISTRY[f"num{n}"].id for n in range(1, 9)}


def resolve_bomb_count(size, bomb_mode):
    return int(bomb_mode) if bomb_mode.isdigit() else _AUTO_BOMBS.get(size, 6)


def generate_mines(size, bomb_count, rng=None, keep_clear=None):
    """`keep_clear` — клетка первого хода: вокруг неё мин нет, и поле раскрывается."""
    rng = rng or random
    clear = set()
    if keep_clear is not None:
        row, col = divmod(keep_clear, size)
        clear = {
            r * size + c
            for r in range(max(row - 1, 0), min(row + 2, size))
            for c in range(max(col - 1, 0), min(col + 2, size))
        }
    free = [i for i in range(size * size) if i not in clear]
    return set(rng.sample(free, min(bomb_count, len(free))))


def adjacent_count(size, mines, index):
    row, col = divmod(index, size)
    count = 0
    for dr in (-1, 0, 1):
        for dc in (-1, 0, 1):
            if dr == 0 and dc == 0:
                continue
            nr, nc = row + dr, col + dc
            if 0 <= nr < size and 0 <= nc < size and (nr * size + nc) in mines:
                count += 1
    return count


def flood_reveal(size, mines, revealed, flagged, start_index):
    if start_index in revealed:
        return
    stack = [start_index]
    while stack:
        idx = stack.pop()
        if idx in revealed or idx in flagged:
            continue
        revealed.add(idx)
        if idx in mines:
            continue
        if adjacent_count(size, mines, idx) == 0:
            row, col = divmod(idx, size)
            for dr in (-1, 0, 1):
                for dc in (-1, 0, 1):
                    if dr == 0 and dc == 0:
                        continue
                    nr, nc = row + dr, col + dc
                    if 0 <= nr < size and 0 <= nc < size:
                        nidx = nr * size + nc
                        if (
                            nidx not in revealed
                            and nidx not in mines
                            and nidx not in flagged
                        ):
                            stack.append(nidx)


def is_win(size, mines, revealed):
    return len(revealed - mines) == size * size - len(mines)


def _set_from_json(raw):
    return set(json.loads(raw)) if raw else set()


def _set_to_json(values):
    return json.dumps(list(values))


def _revealed_from_str(raw, size):
    return {i for i, ch in enumerate(raw) if ch == "1"}


def _revealed_to_str(revealed, size):
    return "".join("1" if i in revealed else "0" for i in range(size * size))


def _cell(text, data, *, style=None, icon=None):
    return InlineKeyboardButton(
        text=text, callback_data=data, style=style, icon_custom_emoji_id=icon
    )


def _settings_keyboard(game, locale):
    size, mode = game["size"], game["bomb_mode"]
    auto = not mode.isdigit()
    coop = bool(game["coop"])
    rows = [
        [_cell(t("ms.btn_field", locale), "ms:noop")],
        [
            _cell(f"{s}×{s}", f"ms:size:{s}", style="primary" if s == size else None)
            for s in (6, 8, 9)
        ],
        [_cell(t("ms.btn_mines", locale), "ms:noop")],
        [
            _cell("−", "ms:bombs:dec"),
            _cell(str(resolve_bomb_count(size, mode)), "ms:noop", icon=E.bomb.id),
            _cell("+", "ms:bombs:inc"),
        ],
        [
            _cell(
                t("ms.btn_auto", locale),
                "ms:bombs:auto",
                style="primary" if auto else None,
            )
        ],
        [
            _cell(
                t("ms.btn_coop_on" if coop else "ms.btn_coop_off", locale),
                "ms:coop:toggle",
                style="primary" if coop else None,
                icon=E.users.id,
            )
        ],
        [_cell(t("ms.btn_start", locale), "ms:start", style="success", icon=E.game.id)],
        [
            _cell(
                t("ms.btn_cancel", locale), "ms:stop", style="danger", icon=E.cancel.id
            )
        ],
    ]
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _mode_row(locale, flag_mode):
    """Два режима нажатия; выбранный подсвечен."""
    return [
        _cell(
            t(f"ms.btn_{mode}", locale),
            f"ms:mode:{mode}",
            style="primary" if (mode == "flag") == bool(flag_mode) else None,
            icon=icon,
        )
        for mode, icon in (("open", E.search.id), ("flag", E.ms_flag.id))
    ]


def _playing_text(locale, size, mines, flagged):
    return t("ms.playing", locale, size=size, bombs=len(mines), flags=len(flagged))


def _game_keyboard(
    locale, size, mines, revealed, flagged, exploded_idx, finished, flag_mode
):
    rows = []
    for r in range(size):
        row_buttons = []
        for c in range(size):
            idx = r * size + c

            text, style, icon = _BLANK, None, None
            callback_data = f"ms:cell:{idx}"
            if idx in revealed or finished:
                callback_data = "ms:noop"
                if idx in flagged:
                    # итог игры: верный флаг — зелёный, ошибочный — красный крест
                    icon, style = (
                        (E.ms_flag.id, "success")
                        if idx in mines
                        else (E.x_still.id, "danger")
                    )
                elif idx in mines:
                    icon = E.blast.id if idx == exploded_idx else E.bomb.id
                    style = "danger"
                elif not (icon := _NUMBER_ICONS.get(adjacent_count(size, mines, idx))):
                    text = "·"
            elif idx in flagged:
                icon, style = E.ms_flag.id, "primary"
            else:
                text = "⬜"

            kwargs = {"text": text, "callback_data": callback_data}
            if style:
                kwargs["style"] = style
            if icon:
                kwargs["icon_custom_emoji_id"] = icon
            row_buttons.append(InlineKeyboardButton(**kwargs))
        rows.append(row_buttons)

    if finished:
        again = t("ms.btn_again", locale)
        rows.append([_cell(again, "ms:again", style="primary", icon=E.refresh.id)])
    else:
        rows.append(_mode_row(locale, flag_mode))
        cancel = t("ms.btn_cancel", locale)
        rows.append([_cell(cancel, "ms:stop", style="danger", icon=E.cancel.id)])

    return InlineKeyboardMarkup(inline_keyboard=rows)


@command(name="ms", module="ms", owner_only=False)
async def cmd_ms(ctx):
    await save_game(
        "ms",
        ctx.connection_id,
        ctx.chat_id,
        size=6,
        bomb_mode="auto",
        coop=0,
        mines="[]",
        revealed="",
        flagged="[]",
        flag_mode=False,
        starter_id=ctx.message.from_user.id,
        phase="settings",
        message_id=None,
    )

    game = await get_game("ms", ctx.connection_id, ctx.chat_id)
    text = t("ms.settings_title", ctx.locale)
    keyboard = _settings_keyboard(game, ctx.locale)

    message_id = await ctx.present(text, reply_markup=keyboard, parse_mode="html")
    await save_game("ms", ctx.connection_id, ctx.chat_id, message_id=message_id)


@router.callback_query(F.data.startswith("ms:"))
@serialized_game
async def on_ms_callback(call: CallbackQuery):
    parts = call.data.split(":")
    action = parts[1]

    if action == "noop":
        await call.answer()
        return

    business_connection_id = call.message.business_connection_id
    chat_id = call.message.chat.id

    game = await get_game("ms", business_connection_id, chat_id)
    if not game:
        await call.answer()
        return

    connection = await get_connection(business_connection_id)
    locale = await get_locale(connection["owner_id"]) if connection else "ru"

    if (
        action in ("size", "bombs", "coop", "start", "stop", "mode", "again")
        and call.from_user.id != game["starter_id"]
    ):
        await call.answer(t("ms.not_starter", locale), show_alert=True)
        return

    if game["phase"] == "finished" and action == "again":
        await save_game("ms", business_connection_id, chat_id, phase="settings")
        game = await get_game("ms", business_connection_id, chat_id)
        await call.message.edit_text(
            t("ms.settings_title", locale),
            reply_markup=_settings_keyboard(game, locale),
            parse_mode="html",
        )
        await call.answer()
        return

    if game["phase"] == "settings":
        if action == "size":
            await save_game("ms", business_connection_id, chat_id, size=int(parts[2]))
        elif action == "bombs":
            mode = parts[2]
            if mode != "auto":
                count = resolve_bomb_count(game["size"], game["bomb_mode"])
                limit = game["size"] ** 2 // 3
                count += 1 if mode == "inc" else -1
                mode = str(max(3, min(count, limit)))
            await save_game("ms", business_connection_id, chat_id, bomb_mode=mode)
        elif action == "coop":
            await save_game(
                "ms", business_connection_id, chat_id, coop=0 if game["coop"] else 1
            )
        elif action == "stop":
            await call.message.edit_text(t("ms.cancelled", locale))
            await call.answer()
            return
        elif action == "start":
            size = game["size"]
            bomb_count = resolve_bomb_count(size, game["bomb_mode"])
            mines = generate_mines(size, bomb_count)
            await save_game(
                "ms",
                business_connection_id,
                chat_id,
                mines=_set_to_json(mines),
                revealed=_revealed_to_str(set(), size),
                flagged=_set_to_json(set()),
                flag_mode=False,
                phase="active",
            )
            game = await get_game("ms", business_connection_id, chat_id)
            await call.message.edit_text(
                _playing_text(locale, size, mines, set()),
                reply_markup=_game_keyboard(
                    locale, size, mines, set(), set(), None, False, False
                ),
                parse_mode="html",
            )
            await call.answer()
            return
        else:
            await call.answer()
            return

        previous, game = game, await get_game("ms", business_connection_id, chat_id)
        if game == previous:  # выбрано то же значение: правка даст «not modified»
            await call.answer()
            return
        await call.message.edit_reply_markup(
            reply_markup=_settings_keyboard(game, locale)
        )
        await call.answer()
        return

    if game["phase"] != "active":
        await call.answer()
        return

    if action == "stop":
        await save_game("ms", business_connection_id, chat_id, phase="finished")
        await call.message.edit_text(t("ms.cancelled", locale))
        await call.answer()
        return

    size = game["size"]
    mines = _set_from_json(game["mines"])
    revealed = _revealed_from_str(game["revealed"], size)
    flagged = _set_from_json(game["flagged"])

    if action == "mode":
        new_mode = parts[2] == "flag"
        if new_mode == bool(game["flag_mode"]):
            await call.answer()
            return
        await save_game("ms", business_connection_id, chat_id, flag_mode=new_mode)
        await call.message.edit_reply_markup(
            reply_markup=_game_keyboard(
                locale, size, mines, revealed, flagged, None, False, new_mode
            )
        )
        await call.answer()
        return

    if action != "cell":
        await call.answer()
        return

    if not game["coop"] and call.from_user.id != game["starter_id"]:
        await call.answer(t("ms.not_starter", locale), show_alert=True)
        return

    idx = int(parts[2])
    if idx in revealed:
        await call.answer()
        return

    if game["flag_mode"]:
        flagged = set(flagged)
        if idx in flagged:
            flagged.discard(idx)
        else:
            flagged.add(idx)
        await save_game(
            "ms", business_connection_id, chat_id, flagged=_set_to_json(flagged)
        )
        await call.message.edit_text(
            _playing_text(locale, size, mines, flagged),
            reply_markup=_game_keyboard(
                locale, size, mines, revealed, flagged, None, False, True
            ),
            parse_mode="html",
        )
        await call.answer()
        return

    if idx in flagged:
        # сначала нужно снять флаг переключением режима — защищаем от случайного открытия
        await call.answer(t("ms.cell_flagged", locale), show_alert=True)
        return

    if not revealed:
        # первый ход открывает область: поле пересобирается вокруг этой клетки
        mines = generate_mines(size, len(mines), keep_clear=idx)
        await save_game(
            "ms", business_connection_id, chat_id, mines=_set_to_json(mines)
        )

    if idx in mines:
        revealed.add(idx)
        await save_game(
            "ms",
            business_connection_id,
            chat_id,
            revealed=_revealed_to_str(revealed, size),
            phase="finished",
        )
        await call.message.edit_text(
            t("ms.lost", locale),
            parse_mode="html",
            reply_markup=_game_keyboard(
                locale, size, mines, revealed, flagged, idx, True, False
            ),
        )
        await call.answer()
        return

    flood_reveal(size, mines, revealed, flagged, idx)

    if is_win(size, mines, revealed):
        await save_game(
            "ms",
            business_connection_id,
            chat_id,
            revealed=_revealed_to_str(revealed, size),
            phase="finished",
        )
        await call.message.edit_text(
            t("ms.won", locale),
            parse_mode="html",
            reply_markup=_game_keyboard(
                locale, size, mines, revealed, flagged, None, True, False
            ),
        )
        await call.answer()
        return

    await save_game(
        "ms", business_connection_id, chat_id, revealed=_revealed_to_str(revealed, size)
    )
    await call.message.edit_reply_markup(
        reply_markup=_game_keyboard(
            locale, size, mines, revealed, flagged, None, False, game["flag_mode"]
        )
    )
    await call.answer()

import json
import random
import time
from datetime import UTC, datetime

from aiogram import Bot, F, Router
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup

from app.features.games.bot.common import is_stale, owner_locale
from app.features.games.lock import serialized_game
from app.features.games.service import get_game, save_game
from app.platform.emoji import REGISTRY, E
from app.platform.i18n import t
from app.platform.telegram.mentions import mention, remember
from app.platform.telegram.registry import command

router = Router(name="ms")

# Telegram не принимает в ряду больше 8 кнопок
_SIZES = (6, 8)
_AUTO_BOMBS = {6: 6, 8: 9}
_BLANK = "\u200b"
_NUMBER_ICONS = {n: REGISTRY[f"num{n}"].id for n in range(1, 9)}


def resolve_bomb_count(size, bomb_mode):
    count = int(bomb_mode) if bomb_mode.isdigit() else _AUTO_BOMBS.get(size, 6)
    # число, выбранное на большом поле, не должно переехать на маленькое
    return min(count, size**2 // 3)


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
            for s in _SIZES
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


def _duration(seconds):
    return f"{seconds // 60}:{seconds % 60:02d}"


async def _text(bot, locale, game, result=None):
    """Сведения над полем. `result` — ключ итога (партия окончена) или None."""
    size = game["size"]
    mines = _set_from_json(game["mines"])
    opened = len(_revealed_from_str(game["revealed"], size) - mines)
    fallback = t("games.someone", locale)
    if game["coop"]:
        who = t("ms.coop", locale)
    else:
        name = await mention(bot, game["starter_id"], fallback)
        who = t("games.player", locale, name=name)

    lines = [t("ms.header", locale, size=size), who, ""]
    if result:
        lines += [t(result, locale), ""]
    lines.append(
        t(
            "ms.progress",
            locale,
            opened=opened,
            total=size * size - len(mines),
            mines=len(mines),
            flags=len(_set_from_json(game["flagged"])),
        )
    )

    if started := game["started_at"]:
        if result:
            seconds = max(int(time.time()) - started, 0)
            lines.append(t("ms.duration", locale, duration=_duration(seconds)))
        else:
            # клиент сам считает «сколько прошло»: править сообщение по таймеру не нужно
            clock = datetime.fromtimestamp(started, UTC).strftime("%H:%M UTC")
            ago = f'<tg-time unix="{started}" format="r">{clock}</tg-time>'
            lines.append(t("ms.started", locale, ago=ago))

    if result and game["coop"]:
        for user_id, count in game["opened_by"].items():
            name = await mention(bot, int(user_id), fallback)
            lines.append(t("ms.score", locale, name=name, count=count))
    return "\n".join(lines)


async def _show(call, bot, locale, game, result=None, exploded=None):
    """Единственное место, где перерисовывается идущая или оконченная партия."""
    size = game["size"]
    await call.message.edit_text(
        await _text(bot, locale, game, result),
        reply_markup=_game_keyboard(
            locale,
            size,
            _set_from_json(game["mines"]),
            _revealed_from_str(game["revealed"], size),
            _set_from_json(game["flagged"]),
            exploded,
            result is not None,
            game["flag_mode"],
        ),
        parse_mode="html",
    )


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
async def on_ms_callback(call: CallbackQuery, bot: Bot):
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

    locale = await owner_locale(business_connection_id)
    if await is_stale(call, game, locale):
        return

    async def save(**fields):
        await save_game("ms", business_connection_id, chat_id, **fields)
        return await get_game("ms", business_connection_id, chat_id)

    is_starter = call.from_user.id == game["starter_id"]
    owner_only = ["size", "bombs", "coop", "start", "stop", "again"]
    if not game["coop"]:
        owner_only += ["mode", "cell"]
    if action in owner_only and not is_starter:
        await call.answer(t("ms.not_starter", locale), show_alert=True)
        return

    if game["phase"] == "finished" and action == "again":
        game = await save(phase="settings")
        await call.message.edit_text(
            t("ms.settings_title", locale),
            reply_markup=_settings_keyboard(game, locale),
            parse_mode="html",
        )
        await call.answer()
        return

    if game["phase"] == "settings":
        previous = game
        if action == "size":
            game = await save(size=int(parts[2]))
        elif action == "bombs":
            mode = parts[2]
            if mode != "auto":
                count = resolve_bomb_count(game["size"], game["bomb_mode"])
                limit = game["size"] ** 2 // 3
                count += 1 if mode == "inc" else -1
                mode = str(max(3, min(count, limit)))
            game = await save(bomb_mode=mode)
        elif action == "coop":
            game = await save(coop=not game["coop"])
        elif action == "stop":
            await call.message.edit_text(t("ms.cancelled", locale))
        elif action == "start":
            size = game["size"]
            count = resolve_bomb_count(size, game["bomb_mode"])
            game = await save(
                mines=_set_to_json(generate_mines(size, count)),
                revealed=_revealed_to_str(set(), size),
                flagged=_set_to_json(set()),
                flag_mode=False,
                phase="active",
                started_at=None,
                opened_by={},
            )
            await _show(call, bot, locale, game)
        # выбрано то же значение: правка даст «not modified»
        if action in ("size", "bombs", "coop") and game != previous:
            await call.message.edit_reply_markup(
                reply_markup=_settings_keyboard(game, locale)
            )
        await call.answer()
        return

    if game["phase"] != "active":
        await call.answer()
        return

    if action == "stop":
        await save(phase="finished")
        await call.message.edit_text(t("ms.cancelled", locale))
        await call.answer()
        return

    size = game["size"]
    mines = _set_from_json(game["mines"])
    revealed = _revealed_from_str(game["revealed"], size)
    flagged = _set_from_json(game["flagged"])

    if action == "mode":
        new_mode = parts[2] == "flag"
        if new_mode != bool(game["flag_mode"]):
            await save(flag_mode=new_mode)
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

    idx = int(parts[2])
    if idx in revealed:
        await call.answer()
        return

    if game["flag_mode"]:
        flagged ^= {idx}
        await _show(call, bot, locale, await save(flagged=_set_to_json(flagged)))
        await call.answer()
        return

    if idx in flagged:
        # сначала нужно снять флаг переключением режима — защищаем от случайного открытия
        await call.answer(t("ms.cell_flagged", locale), show_alert=True)
        return

    if not revealed:
        # первый ход открывает область: поле пересобирается вокруг этой клетки
        mines = generate_mines(size, len(mines), keep_clear=idx)

    remember(call.from_user)
    before = len(revealed - mines)
    if idx in mines:
        revealed.add(idx)
        result = "ms.lost"
    else:
        flood_reveal(size, mines, revealed, flagged, idx)
        result = "ms.won" if is_win(size, mines, revealed) else None

    opened_by = dict(game["opened_by"])
    user = str(call.from_user.id)
    opened_by[user] = opened_by.get(user, 0) + len(revealed - mines) - before
    game = await save(
        mines=_set_to_json(mines),
        revealed=_revealed_to_str(revealed, size),
        phase="finished" if result else "active",
        started_at=game["started_at"] or int(time.time()),
        opened_by=opened_by,
    )
    await _show(call, bot, locale, game, result, idx if result == "ms.lost" else None)
    await call.answer()

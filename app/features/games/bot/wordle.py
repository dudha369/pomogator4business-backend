import json
import random

from app.features.games.bot.common import again_markup
from app.features.games.bot.wordle_dictionary import WORDS
from app.features.games.lock import game_lock, serialized_command
from app.features.games.service import get_game, save_game
from app.platform.i18n import t
from app.platform.telegram.registry import command, registry
from app.platform.telegram.self_actions import delete_own_messages
from app.platform.utils import log_suppressed

_MAX_ATTEMPTS = 6
_CIRCLES = {"green": "🟢", "blue": "🔵", "red": "🔴"}


def evaluate_guess(guess, secret):
    length = len(secret)
    result = ["red"] * length
    remaining = {}

    for i in range(length):
        if guess[i] == secret[i]:
            result[i] = "green"
        else:
            remaining[secret[i]] = remaining.get(secret[i], 0) + 1

    for i in range(length):
        if result[i] == "green":
            continue
        ch = guess[i]
        if remaining.get(ch, 0) > 0:
            result[i] = "blue"
            remaining[ch] -= 1

    return result


def _render_board(locale, secret_length, guesses, status, secret):
    lines = [
        t("wordle.title", locale),
        t("wordle.subtitle", locale, length=secret_length),
        t("wordle.legend_green", locale),
        t("wordle.legend_blue", locale),
        t("wordle.legend_red", locale),
        "",
    ]

    for guess in guesses:
        colors = evaluate_guess(guess, secret)
        lines.append(guess)
        lines.append("".join(_CIRCLES[c] for c in colors))

    remaining_rows = _MAX_ATTEMPTS - len(guesses)
    for _ in range(remaining_rows):
        lines.append("⬛" * secret_length)

    if status == "won":
        lines.append("")
        lines.append(t("wordle.won", locale))
    elif status == "lost":
        lines.append("")
        lines.append(t("wordle.lost", locale, secret=secret))
    else:
        lines.append("")
        lines.append(t("wordle.hint", locale))
        lines.append(t("wordle.attempts", locale, used=len(guesses), max=_MAX_ATTEMPTS))

    return "\n".join(lines)


async def _new_game(connection_id, chat_id, secret, starter_id, message_id=None):
    await save_game(
        "wordle",
        connection_id,
        chat_id,
        secret=secret,
        guesses="[]",
        status="active",
        message_id=message_id,
        starter_id=starter_id,
    )


async def replay(call, locale):
    secret = random.choice(WORDS)
    message = call.message
    await _new_game(
        message.business_connection_id,
        message.chat.id,
        secret,
        call.from_user.id,
        message.message_id,
    )
    return _render_board(locale, len(secret), [], "active", secret), None


@command(name="word", module="wordle", owner_only=False)
@serialized_command
async def cmd_word(ctx):
    raw = ctx.args.strip().upper()
    if raw:
        secret = "".join(ch for ch in raw if ch.isalpha())
        if len(secret) < 3:
            await ctx.reply(ctx.th("wordle.invalid_word"), parse_mode="html")
            return
    else:
        secret = random.choice(WORDS)

    await _new_game(ctx.connection_id, ctx.chat_id, secret, ctx.message.from_user.id)

    text = _render_board(ctx.locale, len(secret), [], "active", secret)
    message_id = await ctx.present(text, parse_mode="html")
    await save_game("wordle", ctx.connection_id, ctx.chat_id, message_id=message_id)


async def handle_wordle_guess(bot, connection, message, locale, raw_guess):
    async with game_lock(connection["connection_id"], message.chat.id):
        return await _handle_wordle_guess(bot, connection, message, locale, raw_guess)


async def _guess_unknown_alias(bot, connection, message, locale, alias):
    return await handle_wordle_guess(bot, connection, message, locale, alias)


# `.слово` без такой команды — это попытка угадать слово
registry.add_fallback("wordle", _guess_unknown_alias)


async def _handle_wordle_guess(bot, connection, message, locale, raw_guess):
    game = await get_game("wordle", connection["connection_id"], message.chat.id)
    if not game or game["status"] != "active":
        return False

    secret = game["secret"]
    guess = "".join(ch for ch in raw_guess.upper() if ch.isalpha())
    if len(guess) != len(secret):
        return False

    guesses = json.loads(game["guesses"])
    guesses.append(guess)

    if guess == secret:
        status = "won"
    elif len(guesses) >= _MAX_ATTEMPTS:
        status = "lost"
    else:
        status = "active"

    await save_game(
        "wordle",
        connection["connection_id"],
        message.chat.id,
        guesses=json.dumps(guesses, ensure_ascii=False),
        status=status,
    )

    text = _render_board(locale, len(secret), guesses, status, secret)

    await delete_own_messages(
        bot, connection["connection_id"], message.chat.id, [message.message_id]
    )

    markup = None if status == "active" else again_markup("wordle", locale)
    try:
        if game["message_id"]:
            await bot.edit_message_text(
                business_connection_id=connection["connection_id"],
                chat_id=message.chat.id,
                message_id=game["message_id"],
                text=text,
                reply_markup=markup,
                parse_mode="html",
            )
        else:
            sent = await bot.send_message(
                business_connection_id=connection["connection_id"],
                chat_id=message.chat.id,
                text=text,
                reply_markup=markup,
                parse_mode="html",
            )
            await save_game(
                "wordle",
                connection["connection_id"],
                message.chat.id,
                message_id=sent.message_id,
            )
    except Exception:
        log_suppressed("app/features/games/bot/wordle.py:147", benign=True)

    return True

import json
import random

from app.features.games.bot.common import again_markup
from app.features.games.bot.wordle_dictionary import WORDS
from app.features.games.lock import serialized_command
from app.features.games.service import get_game, save_game
from app.platform.i18n import t
from app.platform.telegram.registry import command
from app.platform.utils import log_suppressed

_MAX_MISTAKES = 6

_STAGES = [
    " +---+\n |   |\n     |\n     |\n     |\n=========",
    " +---+\n |   |\n O   |\n     |\n     |\n=========",
    " +---+\n |   |\n O   |\n |   |\n     |\n=========",
    " +---+\n |   |\n O   |\n/|   |\n     |\n=========",
    " +---+\n |   |\n O   |\n/|\\  |\n     |\n=========",
    " +---+\n |   |\n O   |\n/|\\  |\n/    |\n=========",
    " +---+\n |   |\n O   |\n/|\\  |\n/ \\  |\n=========",
]


def _render(locale, game):
    guessed = json.loads(game["guessed_letters"])
    secret = game["secret"]
    display = " ".join(ch if ch in guessed else "_" for ch in secret)
    stage = _STAGES[min(game["mistakes"], _MAX_MISTAKES)]

    lines = [t("hangman.title", locale), f"<code>{stage}</code>", "", display, ""]

    if guessed:
        lines.append(t("hangman.guessed", locale, letters=", ".join(sorted(guessed))))

    if game["status"] == "won":
        lines.append(t("hangman.won", locale))
    elif game["status"] == "lost":
        lines.append(t("hangman.lost", locale, secret=secret))
    else:
        lines.append(
            t("hangman.hint", locale, mistakes=game["mistakes"], max=_MAX_MISTAKES)
        )

    return "\n".join(lines)


async def _new_game(connection_id, chat_id, secret, message_id=None):
    await save_game(
        "hangman",
        connection_id,
        chat_id,
        secret=secret,
        guessed_letters="[]",
        mistakes=0,
        status="active",
        message_id=message_id,
    )


async def replay(call, locale):
    message = call.message
    key = (message.business_connection_id, message.chat.id)
    await _new_game(*key, random.choice(WORDS), message.message_id)
    return _render(locale, await get_game("hangman", *key)), None


async def _start(ctx, secret):
    await _new_game(ctx.connection_id, ctx.chat_id, secret)
    game = await get_game("hangman", ctx.connection_id, ctx.chat_id)
    text = _render(ctx.locale, game)

    message_id = await ctx.present(text, parse_mode="html")
    await save_game("hangman", ctx.connection_id, ctx.chat_id, message_id=message_id)


async def _handle_guess(ctx, game, letter):
    guessed = json.loads(game["guessed_letters"])
    if letter in guessed:
        await ctx.reply(ctx.th("hangman.already_guessed"), parse_mode="html")
        return

    guessed.append(letter)
    mistakes = game["mistakes"]
    if letter not in game["secret"]:
        mistakes += 1

    status = "active"
    if all(ch in guessed for ch in game["secret"]):
        status = "won"
    elif mistakes >= _MAX_MISTAKES:
        status = "lost"

    await save_game(
        "hangman",
        ctx.connection_id,
        ctx.chat_id,
        guessed_letters=json.dumps(guessed, ensure_ascii=False),
        mistakes=mistakes,
        status=status,
    )
    game = await get_game("hangman", ctx.connection_id, ctx.chat_id)
    text = _render(ctx.locale, game)

    markup = None if status == "active" else again_markup("hangman", ctx.locale)
    await ctx.delete_command_message()

    if game["message_id"]:
        try:
            await ctx.bot.edit_message_text(
                business_connection_id=ctx.connection_id,
                chat_id=ctx.chat_id,
                message_id=game["message_id"],
                text=text,
                reply_markup=markup,
                parse_mode="html",
            )
            return
        except Exception:
            log_suppressed("app/features/games/bot/hangman.py:102", benign=True)

    sent = await ctx.reply(text, reply_markup=markup, parse_mode="html")
    await save_game(
        "hangman", ctx.connection_id, ctx.chat_id, message_id=sent.message_id
    )


@command(name="hangman", module="hangman", owner_only=False)
@serialized_command
async def cmd_hangman(ctx):
    raw = ctx.args.strip()
    game = await get_game("hangman", ctx.connection_id, ctx.chat_id)

    if game and game["status"] == "active" and len(raw) == 1 and raw.isalpha():
        await _handle_guess(ctx, game, raw.upper())
        return

    if raw and len(raw) > 1:
        secret = "".join(ch for ch in raw.upper() if ch.isalpha())
        if len(secret) < 3:
            await ctx.reply(ctx.th("hangman.invalid_word"), parse_mode="html")
            return
    else:
        secret = random.choice(WORDS)

    await _start(ctx, secret)

import json

from app.features.games.bot.common import again_markup
from app.features.games.lock import serialized_command
from app.features.games.service import get_game, save_game
from app.platform.i18n import t
from app.platform.telegram.registry import command

_SKIP_LETTERS = "ЬЪЫЙ"


def next_letter(word):
    word = word.upper()
    for letter in reversed(word):  # «Грозный»: и Й, и Ы пропускаются
        if letter.isalpha() and letter not in _SKIP_LETTERS:
            return letter
    return word[-1]


def is_valid_city_text(word):
    if len(word) < 2:
        return False
    return all(ch.isalpha() or ch in " -" for ch in word)


async def replay(call, locale):
    await save_game(
        "city",
        call.message.business_connection_id,
        call.message.chat.id,
        used_words="[]",
        next_letter=None,  # первый город — любой
        status="active",
    )
    return t("city.new", locale), None


@command(name="city", module="city", owner_only=False)
@serialized_command
async def cmd_city(ctx):
    raw = ctx.args.strip()

    if raw.lower() == "stop":
        await save_game("city", ctx.connection_id, ctx.chat_id, status="finished")
        await ctx.reply(
            ctx.t("city.stopped"),
            reply_markup=again_markup("city", ctx.locale),
            parse_mode="html",
        )
        return

    if not is_valid_city_text(raw):
        await ctx.hint("city.usage")
        return

    city = raw.upper()
    game = await get_game("city", ctx.connection_id, ctx.chat_id)

    if not game or game["status"] != "active":
        await save_game(
            "city",
            ctx.connection_id,
            ctx.chat_id,
            used_words=json.dumps([city], ensure_ascii=False),
            next_letter=next_letter(city),
            status="active",
        )
        await ctx.reply(
            ctx.t("city.started", city=city, letter=next_letter(city)),
            parse_mode="html",
        )
        return

    used = json.loads(game["used_words"])

    if city in used:
        await ctx.reply(ctx.th("city.already_used", city=city), parse_mode="html")
        return

    if game["next_letter"] and city[0] != game["next_letter"]:
        text = ctx.th("city.wrong_letter", letter=game["next_letter"])
        await ctx.reply(text, parse_mode="html")
        return

    used.append(city)
    new_next = next_letter(city)
    await save_game(
        "city",
        ctx.connection_id,
        ctx.chat_id,
        used_words=json.dumps(used, ensure_ascii=False),
        next_letter=new_next,
    )
    await ctx.reply(ctx.t("city.accepted", city=city, letter=new_next))

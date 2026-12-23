import random

from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup

from app.features.games.bot.common import owner_locale
from app.features.games.lock import serialized_game
from app.platform.i18n import t
from app.platform.telegram.mentions import format_mention
from app.platform.telegram.registry import command

router = Router(name="rps")

_CHOICES = ["rock", "scissors", "paper"]
_EMOJI = {"rock": "🪨", "scissors": "✂️", "paper": "📄"}
_BEATS = {"rock": "scissors", "scissors": "paper", "paper": "rock"}


def _keyboard():
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text=_EMOJI[c], callback_data=f"rps:{c}")
                for c in _CHOICES
            ]
        ]
    )


@command(name="rps", module="rps", owner_only=False)
async def cmd_rps(ctx):
    await ctx.present(
        t("rps.prompt", ctx.locale), reply_markup=_keyboard(), parse_mode="html"
    )


@router.callback_query(F.data.startswith("rps:"))
@serialized_game
async def on_rps_callback(call: CallbackQuery):
    choice = call.data.split(":", 1)[1]
    if choice not in _CHOICES:
        await call.answer()
        return

    locale = await owner_locale(call.message.business_connection_id)

    bot_choice = random.choice(_CHOICES)

    if choice == bot_choice:
        result = t("rps.draw", locale)
    elif _BEATS[choice] == bot_choice:
        result = t("rps.win", locale)
    else:
        result = t("rps.lose", locale)

    player = call.from_user
    text = t(
        "rps.result",
        locale,
        name=format_mention(player.full_name, player.username, player.id),
        player=_EMOJI[choice],
        bot=_EMOJI[bot_choice],
        result=result,
    )

    try:
        await call.message.edit_text(text, reply_markup=_keyboard(), parse_mode="html")
    except TelegramBadRequest as error:
        # тот же выбор и тот же ответ бота: текст не изменился, скажем тостом
        if "not modified" not in str(error):
            raise
        await call.answer(result)
        return
    await call.answer()

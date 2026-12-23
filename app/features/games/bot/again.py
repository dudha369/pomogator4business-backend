"""«Ещё раз» для игр без своей клавиатуры ходов: новый раунд в том же сообщении.

Модуль игры даёт `replay(call, locale) -> (текст, клавиатура)`."""

from aiogram import F, Router
from aiogram.types import CallbackQuery

from app.features.games.bot import city, guess_number, hangman, quiz, wordle
from app.features.games.bot.common import owner_locale
from app.features.games.lock import serialized_game
from app.features.games.service import get_game
from app.platform.i18n import t

router = Router(name="again")

_REPLAY = {
    "quiz": quiz.replay,
    "wordle": wordle.replay,
    "hangman": hangman.replay,
    "guess": guess_number.replay,
    "city": city.replay,
}
_STATELESS = {"quiz"}


@router.callback_query(F.data.startswith("again:"))
@serialized_game
async def on_again(call: CallbackQuery):
    name = call.data.split(":", 1)[1]
    replay = _REPLAY.get(name)
    if not replay:
        await call.answer()
        return

    connection_id = call.message.business_connection_id
    locale = await owner_locale(connection_id)
    if name not in _STATELESS:
        game = await get_game(name, connection_id, call.message.chat.id)
        if game and game["status"] == "active":
            await call.answer(t("games.busy", locale))
            return

    text, markup = await replay(call, locale)
    await call.message.edit_text(text, reply_markup=markup, parse_mode="html")
    await call.answer()

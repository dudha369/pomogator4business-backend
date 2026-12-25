from aiogram import F, Router
from aiogram.types import CallbackQuery

from app.features.watch import keywords, queries
from app.platform.i18n import t
from app.platform.utils import log_suppressed
from db.models.user_locale import get_locale

router = Router(name="watch")


@router.callback_query(F.data.startswith("wt:kx:"))
async def on_mute_chat(call: CallbackQuery):
    """«Не из этого чата» под уведомлением о ключевом слове."""
    owner_id = call.from_user.id
    chat_id = int(call.data.rsplit(":", 1)[1])
    config = await queries.keywords(owner_id)
    await queries.save_keywords(
        owner_id,
        keywords.without_chat(
            config, chat_id, keywords.titles.get(chat_id, str(chat_id))
        ),
    )
    await call.answer(t("watch.chat_muted", await get_locale(owner_id)))
    try:
        await call.message.edit_reply_markup(reply_markup=None)
    except Exception:
        log_suppressed("watch/bot.py:on_mute_chat")

"""Подтверждение входа в боте: /start login_<токен> и кнопки `wl:`."""

from html import escape

from aiogram import F, Router
from aiogram.filters import CommandObject, CommandStart
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message

from app.features.admin import flags
from app.features.weblogin import service
from app.platform.i18n import t
from app.platform.telegram.buttons import button
from app.platform.utils import log_suppressed
from db.models.user_locale import get_locale

router = Router(name="weblogin")
PREFIX = "login_"


def _keyboard(*buttons) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[list(buttons)])


@router.message(
    CommandStart(deep_link=True, magic=F.args.startswith(PREFIX)),
    F.chat.type == "private",
)
async def on_login_link(message: Message, command: CommandObject):
    locale = await get_locale(message.from_user.id)
    link = command.args.removeprefix(PREFIX)
    try:
        await message.delete()  # токен не остаётся в чате
    except Exception:
        log_suppressed("app/features/weblogin/bot.py:delete_start", benign=True)
    row = await service.pending(link)
    if row is None or not await flags.globally_on("web_login"):
        await message.answer(t("weblogin.expired", locale), parse_mode="HTML")
        return
    await message.answer(
        t("weblogin.ask", locale, device=escape(row.user_agent[:80]), code=row.code),
        parse_mode="HTML",
        reply_markup=_keyboard(
            button(
                t("weblogin.btn.confirm", locale),
                "ok",
                "success",
                callback_data=f"wl:ok:{link}",
            ),
            button(
                t("weblogin.btn.cancel", locale), "back", callback_data=f"wl:no:{link}"
            ),
        ),
    )


@router.callback_query(F.data.startswith("wl:"))
async def on_login_button(call: CallbackQuery):
    user_id = call.from_user.id
    locale = await get_locale(user_id)
    action, _, link = call.data.removeprefix("wl:").partition(":")
    markup = None
    if (
        action == "ok"
        and await flags.globally_on("web_login")
        and await service.confirm(link, user_id)
    ):
        text = t("weblogin.done", locale)
        markup = _keyboard(
            button(
                t("weblogin.btn.revoke", locale),
                "trash",
                "danger",
                callback_data="wl:revoke",
            )
        )
    elif action == "no":
        await service.cancel(link)
        text = t("weblogin.cancelled", locale)
    elif action == "revoke":
        await service.revoke_all(user_id)
        text = t("weblogin.revoked", locale)
    else:
        text = t("weblogin.expired", locale)
    await call.message.edit_text(text, parse_mode="HTML", reply_markup=markup)
    await call.answer()

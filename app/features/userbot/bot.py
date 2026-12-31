"""Юзербот в чате с ботом: /userbot, согласие, QR, статус, отключение.

Тонкий транспорт над `service`/`login`. Пароль облачного 2FA в чате НЕ принимаем: он
попал бы в историю чата на серверах Telegram; для него кнопка мини-приложения."""

import asyncio
import contextlib
import html
import logging

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command
from aiogram.types import (
    BufferedInputFile,
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InputMediaPhoto,
    Message,
    WebAppInfo,
)

from app.features.menu import media
from app.features.userbot import login, qr, service
from app.platform.i18n import t
from app.platform.tasks import spawn
from app.platform.telegram.buttons import button
from app.platform.telegram.settings_links import DEVICES, settings_button
from config import settings
from db.models.user_locale import get_locale

logger = logging.getLogger("bot.userbot.chat")
router = Router(name="userbot")

# одно слежение за входом на владельца: (id исходного сообщения, задача)
_followers: dict[int, tuple[int, asyncio.Task]] = {}


def _btn(
    locale: str, key: str, data: str, icon: str, style: str | None = None
) -> InlineKeyboardButton:
    return button(t(key, locale), icon, style, callback_data=data)


def _kb(*rows: list[InlineKeyboardButton]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=list(rows))


def _app_row(locale: str) -> list[InlineKeyboardButton]:
    if not settings.WEBAPP_URL:
        return []
    return [
        button(
            t("userbot.btn.open_app", locale),
            "app",
            web_app=WebAppInfo(url=f"{settings.WEBAPP_URL.rstrip('/')}/userbot"),
        )
    ]


def _name(username: str | None) -> str:
    return f" (@{html.escape(username)})" if username else ""


async def status_view(owner_id: int, locale: str) -> tuple[str, InlineKeyboardMarkup]:
    state = await service.get_status(owner_id)
    back = [_btn(locale, "menu.btn.back", "m:main", "back")]
    if state["reason"]:
        return t(f"userbot.unavailable.{state['reason']}", locale), _kb(back)
    status = state["status"]
    key = "none" if status == "login" else status
    text = t(f"userbot.status.{key}", locale, name=_name(state["username"]))
    if state["error"]:
        text += "\n" + t(f"userbot.why.{state['error']}", locale)
    if status in ("none", "revoked", "login"):
        rows = [[_btn(locale, "userbot.btn.connect", "ub:connect", "add", "primary")]]
    elif status == "removing":
        rows = []
    else:
        rows = [[_btn(locale, "userbot.btn.off", "ub:off", "power_off", "danger")]]
    if status in ("connecting", "removing"):
        rows.append([_btn(locale, "userbot.btn.refresh", "ub:menu", "refresh")])
    if status == "connected":
        rows.append([settings_button(locale, "menu.btn.devices", DEVICES, "app")])
    rows.append(_app_row(locale))
    rows.append(back)
    return text, _kb(*[r for r in rows if r])


@router.message(Command("userbot"), F.chat.type == "private")
async def cmd_userbot(message: Message, bot: Bot):
    locale = await get_locale(message.from_user.id)
    text, markup = await status_view(message.from_user.id, locale)
    await media.present(bot, message, "userbot", text, markup, edit=False)


@router.callback_query(F.data == "ub:menu")
async def cb_menu(call: CallbackQuery, bot: Bot):
    locale = await get_locale(call.from_user.id)
    text, markup = await status_view(call.from_user.id, locale)
    await media.present(bot, call.message, "userbot", text, markup, edit=True)
    await call.answer()


@router.callback_query(F.data == "ub:connect")
async def cb_connect(call: CallbackQuery):
    locale = await get_locale(call.from_user.id)
    if reason := service.unavailable_reason():
        await call.answer(t(f"userbot.unavailable.{reason}", locale), show_alert=True)
        return
    markup = _kb(
        [_btn(locale, "userbot.btn.agree", "ub:agree", "ok", "success")],
        [_btn(locale, "userbot.btn.cancel", "ub:menu", "cancel")],
    )
    await _edit(call.message, t("userbot.consent", locale), markup)
    await call.answer()


@router.callback_query(F.data == "ub:agree")
async def cb_agree(call: CallbackQuery, bot: Bot):
    owner_id = call.from_user.id
    locale = await get_locale(owner_id)
    if reason := await service.start_login(owner_id):
        await call.answer(t(f"userbot.unavailable.{reason}", locale), show_alert=True)
        return
    await call.answer()
    _watch_login(bot, call.message, owner_id, locale)


def _watch_login(bot: Bot, message: Message, owner_id: int, locale: str) -> None:
    """Повторное «Согласен» на том же сообщении не плодит второй QR."""
    if current := _followers.get(owner_id):
        message_id, task = current
        if not task.done():
            if message_id == message.message_id:
                return
            task.cancel()
    task = spawn(
        _follow_login(bot, message, owner_id, locale), name=f"ub-chat-{owner_id}"
    )
    _followers[owner_id] = (message.message_id, task)


@router.callback_query(F.data == "ub:cancel")
async def cb_cancel(call: CallbackQuery, bot: Bot):
    await login.cancel(call.from_user.id)
    await cb_menu(call, bot)


@router.callback_query(F.data == "ub:off")
async def cb_off(call: CallbackQuery):
    locale = await get_locale(call.from_user.id)
    markup = _kb(
        [_btn(locale, "userbot.btn.off_yes", "ub:off:yes", "power_off", "danger")],
        [_btn(locale, "userbot.btn.cancel", "ub:menu", "cancel")],
    )
    await _edit(call.message, t("userbot.confirm_off", locale), markup)
    await call.answer()


@router.callback_query(F.data == "ub:off:yes")
async def cb_off_yes(call: CallbackQuery, bot: Bot):
    locale = await get_locale(call.from_user.id)
    await call.answer()
    gone = await service.disconnect(call.from_user.id)
    text, markup = await status_view(call.from_user.id, locale)
    if gone:
        text = t("userbot.off_done", locale) + "\n\n" + text
    await media.present(bot, call.message, "userbot", text, markup, edit=True)


async def _edit(message: Message, text: str, markup) -> Message:
    """Экран заменяется на месте; сообщение с медиа (QR, оформление) пересоздаётся."""
    try:
        if media.has_media(message):
            sent = await message.answer(text, reply_markup=markup, parse_mode="html")
            with contextlib.suppress(TelegramBadRequest):
                await message.delete()  # уже удалено — не повод бросать слежение
            return sent
        await message.edit_text(text, reply_markup=markup, parse_mode="html")
    except TelegramBadRequest as exc:
        if "not modified" not in str(exc):
            raise
    return message


async def _qr_markup(locale: str, url: str, with_link: bool) -> InlineKeyboardMarkup:
    rows = []
    if with_link:
        rows.append([button(t("userbot.qr.link", locale), "link", url=url)])
    rows.append([_btn(locale, "userbot.btn.cancel", "ub:cancel", "cancel")])
    return _kb(*rows)


async def _show_qr(bot: Bot, message: Message, locale: str, url: str) -> Message:
    """QR-картинка. Кнопка-ссылка tg://login не всегда принимается Bot API: тогда без неё."""
    png = await asyncio.to_thread(qr.render_png, url)
    photo = BufferedInputFile(png, filename="qr.png")
    caption = t("userbot.qr.caption", locale)
    for with_link in (True, False):
        markup = await _qr_markup(locale, url, with_link)
        try:
            if message.photo:
                input_media = InputMediaPhoto(
                    media=photo, caption=caption, parse_mode="html"
                )
                return await bot.edit_message_media(
                    input_media,
                    chat_id=message.chat.id,
                    message_id=message.message_id,
                    reply_markup=markup,
                )
            await message.delete()
            return await bot.send_photo(
                message.chat.id,
                photo,
                caption=caption,
                reply_markup=markup,
                parse_mode="html",
            )
        except TelegramBadRequest:
            if not with_link:
                raise
    raise RuntimeError("unreachable")


async def _follow_login(bot: Bot, message: Message, owner_id: int, locale: str) -> None:
    """Обновляет сообщение, пока идёт вход: QR, пароль, затем итог."""
    shown_qr = 0
    shown_password: tuple | None = None  # ошибка, с которой просьба уже показана
    try:
        while True:
            flow = login.get(owner_id)
            if flow is None:
                return
            seen = flow.revision
            if flow.state == login.QR and flow.qr_version != shown_qr:
                shown_qr = flow.qr_version
                message = await _show_qr(bot, message, locale, flow.qr_url)
            elif flow.state == login.PASSWORD and shown_password != (flow.error,):
                shown_password = (flow.error,)
                key = "userbot.password_wrong" if flow.error else "userbot.password"
                markup = _kb(_app_row(locale)) if _app_row(locale) else None
                message = await _edit(message, t(key, locale), markup)
            elif flow.state in (login.DONE, login.ERROR):
                await _finish(bot, message, owner_id, locale, flow)
                return
            await flow.wait_change(seen)
    except Exception:
        logger.exception("Не удалось показать ход входа юзербота")


async def _finish(bot: Bot, message: Message, owner_id: int, locale: str, flow) -> None:
    if flow.state == login.DONE:
        info = (await service.get_status(owner_id))["username"]
        text = t("userbot.done", locale, name=_name(info))
    else:
        text = t(f"userbot.error.{flow.error}", locale)
    status_text, markup = await status_view(owner_id, locale)
    await media.present(
        bot, message, "userbot", text + "\n\n" + status_text, markup, edit=True
    )

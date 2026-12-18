"""Админ-панель в боте: `/admin`, callbacks `adm:`. Роль проверяется заново на КАЖДОМ нажатии и
на каждом вводе текста; опасное — вторым нажатием (одноразовый токен, `pending`)."""

import logging
import time

from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message

from app.features.admin import (
    bot_ops,
    bot_test,
    flags,
    notify,
    pending,
    screens,
    service,
    users,
)
from app.features.admin.filters import IsStaff
from app.features.admin.models import UserLabel
from app.features.admin.roles import can, role_of
from app.features.broadcast import bot as broadcast_bot
from app.platform.i18n import t
from db.models.user_locale import get_locale

logger = logging.getLogger("bot.admin")
router = Router(name="admin")
notify.install()  # события для root (назначение админов, перерыв, амнистия)


class AdminState(StatesGroup):
    search = State()
    reason = State()
    note = State()
    appoint = State()
    feature_reason = State()


class Ctx:
    def __init__(self, user_id: int, role: str, locale: str, state: FSMContext):
        self.user_id, self.role, self.locale, self.state = user_id, role, locale, state

    def t(self, key: str, **kw) -> str:
        return t(key, self.locale, **kw)


async def _edit(message: Message, text: str, markup) -> None:
    if rich := getattr(text, "rich", None):
        try:
            await message.edit_text(rich_message=rich, reply_markup=markup)
            return
        except TelegramBadRequest as error:
            if "not modified" in str(error):
                return
            logger.warning("Rich-сводка не принята: %s", error)
    try:
        await message.edit_text(text, parse_mode="html", reply_markup=markup)
    except TelegramBadRequest as error:
        if "not modified" not in str(error):  # иначе кнопка выглядела бы мёртвой
            logger.warning("Экран панели не обновился: %s", error)
            await message.answer(text, parse_mode="html", reply_markup=markup)


async def _send(message: Message, text: str, markup) -> None:
    if rich := getattr(text, "rich", None):
        try:
            await message.answer_rich(rich_message=rich, reply_markup=markup)
            return
        except TelegramBadRequest as error:
            logger.warning("Rich-сводка не принята: %s", error)
    await message.answer(text, parse_mode="html", reply_markup=markup)


# --- вход ------------------------------------------------------------------------------------


@router.message(Command("admin"), F.chat.type == "private", IsStaff())
async def open_panel(message: Message, state: FSMContext) -> None:
    await state.clear()
    locale = await get_locale(message.from_user.id)
    role = await role_of(message.from_user.id, fresh=True)
    await _send(message, *await screens.main(role, locale))


@router.callback_query(F.data.startswith("adm:"))
async def on_button(cq: CallbackQuery, state: FSMContext) -> None:
    locale = await get_locale(cq.from_user.id)
    role = await role_of(cq.from_user.id, fresh=True)
    if role is None or cq.message is None:
        await cq.answer(t("adm.denied", locale), show_alert=True)
        return
    ctx = Ctx(cq.from_user.id, role, locale, state)
    name, *args = cq.data.split(":")[1:]
    handler = _ROUTES.get(name)
    try:
        if handler is None:
            await cq.answer()
        else:
            await handler(cq, ctx, *args)
    except service.AdminError as exc:
        await cq.answer(ctx.t(f"adm.error.{exc.code}"), show_alert=True)
    except Exception:
        logger.exception("Сбой панели администратора")
        await cq.answer(ctx.t("adm.error.bad_request"), show_alert=True)


# --- экраны ----------------------------------------------------------------------------------


async def _main(cq, ctx: Ctx) -> None:
    await ctx.state.clear()
    await _edit(cq.message, *await screens.main(ctx.role, ctx.locale))
    await cq.answer()


async def _panel(cq, ctx: Ctx) -> None:
    """Сводка отдельным сообщением: уведомление, под которым кнопка, остаётся."""
    await ctx.state.clear()
    await _send(cq.message, *await screens.main(ctx.role, ctx.locale))
    await cq.answer()


async def _user(cq, ctx: Ctx, user_id: str) -> None:
    await ctx.state.clear()
    view = await screens.card(int(user_id), ctx.role, ctx.locale)
    if view is None:
        await cq.answer(ctx.t("adm.error.not_found"), show_alert=True)
        return
    await _edit(cq.message, *view)
    await cq.answer()


async def _users(cq, ctx: Ctx) -> None:
    await ctx.state.set_state(AdminState.search)
    await _edit(
        cq.message, ctx.t("adm.users.ask"), screens.markup(screens.back(ctx.locale))
    )
    await cq.answer()


async def _ask_reason(cq, ctx: Ctx, action: str, user_id: str, **extra) -> None:
    await ctx.state.set_state(AdminState.reason)
    await ctx.state.update_data(action=action, target=int(user_id), **extra)
    key = "adm.ban.reason" if action == "ban" else "adm.warn.reason"
    await _edit(
        cq.message,
        ctx.t(key),
        screens.no_reason(ctx.locale, f"u:{user_id}"),
    )
    await cq.answer()


async def _warn(cq, ctx: Ctx, user_id: str) -> None:
    _need(ctx, "warn")
    await _ask_reason(cq, ctx, "warn", user_id)


async def _ban(cq, ctx: Ctx, user_id: str) -> None:
    _need(ctx, "ban")
    await _edit(cq.message, *screens.ban_durations(int(user_id), ctx.locale))
    await cq.answer()


async def _ban_duration(cq, ctx: Ctx, user_id: str, code: str) -> None:
    if code not in screens.BAN_DURATIONS:
        await cq.answer()
        return
    _need(ctx, "ban")
    await _ask_reason(cq, ctx, "ban", user_id, duration=code)


async def _no_reason(cq, ctx: Ctx) -> None:
    data = await ctx.state.get_data()
    if data.get("action") not in ("warn", "ban"):
        await cq.answer()
        return
    await cq.answer()
    await _after_reason(cq.message, ctx, data, None, edit=True)


async def _after_reason(message: Message, ctx: Ctx, data: dict, reason, *, edit: bool):
    """Причина получена (текстом или кнопкой): предупреждение — сразу, бан — на подтверждение."""
    await ctx.state.clear()
    target = data["target"]
    if data["action"] == "warn":
        result = await service.warn(ctx.user_id, target, reason)
        view = await screens.card(target, ctx.role, ctx.locale)
        text, markup = view
        prefix = f"⚠️ {result['warnings']}" + (
            " · ⛔ auto" if result["auto_ban"] else ""
        )
        await _reply(message, f"{prefix}\n\n{text}", markup, edit)
        return
    seconds = screens.BAN_DURATIONS[data["duration"]]
    until = int(time.time()) + seconds if seconds else None
    token = pending.put(ctx.user_id, "ban", target=target, reason=reason, until=until)
    text = ctx.t(
        "adm.confirm.ban",
        id=target,
        until=(
            ctx.t("adm.confirm.until", until=screens.utc(until))
            if until
            else ctx.t("adm.confirm.forever")
        ),
        reason=(
            ctx.t("adm.confirm.reason", reason=screens.esc(reason)) if reason else ""
        ),
    )
    await _reply(
        message, *screens.confirm(text, token, ctx.locale, f"u:{target}"), edit
    )


async def _reply(message: Message, text: str, markup, edit: bool) -> None:
    if edit:
        await _edit(message, text, markup)
    else:
        await message.answer(text, parse_mode="html", reply_markup=markup)


async def _unban(cq, ctx: Ctx, user_id: str) -> None:
    target = int(user_id)
    await service.unban(ctx.user_id, target)
    await notify.tell_unbanned(target)
    await cq.answer(ctx.t("adm.done"))
    await _user(cq, ctx, user_id)


async def _label(cq, ctx: Ctx, user_id: str, label: str) -> None:
    target = int(user_id)
    on = not await UserLabel.filter(user_id=target, label=label).exists()
    await service.set_label(ctx.user_id, target, label, on)
    await _user(cq, ctx, user_id)


async def _note(cq, ctx: Ctx, user_id: str) -> None:
    _need(ctx, "note")
    await ctx.state.set_state(AdminState.note)
    await ctx.state.update_data(target=int(user_id))
    await _edit(
        cq.message,
        ctx.t("adm.note.ask"),
        screens.markup(screens.back(ctx.locale, f"u:{user_id}")),
    )
    await cq.answer()


async def _confirm_action(cq, ctx: Ctx, action: str, user_id: str, key: str) -> None:
    token = pending.put(ctx.user_id, action, target=int(user_id))
    await _edit(
        cq.message,
        *screens.confirm(ctx.t(key, id=user_id), token, ctx.locale, f"u:{user_id}"),
    )
    await cq.answer()


async def _disconnect_userbot(cq, ctx: Ctx, user_id: str) -> None:
    _need(ctx, "connections")
    await _confirm_action(
        cq, ctx, "disconnect_userbot", user_id, "adm.confirm.disconnect_userbot"
    )


async def _disconnect_mirror(cq, ctx: Ctx, user_id: str) -> None:
    _need(ctx, "connections")
    await _confirm_action(
        cq, ctx, "disconnect_mirror", user_id, "adm.confirm.disconnect_mirror"
    )


async def _reset_alerts(cq, ctx: Ctx, user_id: str) -> None:
    await service.reset_alerts(ctx.user_id, int(user_id))
    await cq.answer(ctx.t("adm.done"))


async def _reset_counters(cq, ctx: Ctx, user_id: str) -> None:
    await service.reset_counters(ctx.user_id, int(user_id))
    await cq.answer(ctx.t("adm.done"))


async def _amnesty(cq, ctx: Ctx) -> None:
    _need(ctx, "amnesty")
    count = (await users.overview())["banned"]
    token = pending.put(ctx.user_id, "amnesty")
    await _edit(
        cq.message,
        *screens.confirm(ctx.t("adm.confirm.amnesty", count=count), token, ctx.locale),
    )
    await cq.answer()


async def _maintenance(
    cq, ctx: Ctx, mode: str | None = None, preset: str | None = None
):
    _need(ctx, "maintenance")
    if mode is None:
        await _edit(cq.message, *screens.maintenance_menu(ctx.locale))
        await cq.answer()
        return
    if mode == "off":
        token = pending.put(ctx.user_id, "maintenance_off")
        text = ctx.t("adm.confirm.maintenance_off")
    else:
        minutes = screens.MT_PRESETS.get(preset or "")
        until = int(time.time()) + minutes * 60 if minutes else None
        token = pending.put(ctx.user_id, "maintenance", mode=mode, until=until)
        text = ctx.t(
            "adm.confirm.maintenance",
            mode=ctx.t(f"adm.mt.{mode}"),
            until=ctx.t("adm.mt.until", until=screens.utc(until)) if until else "",
            effect=ctx.t(f"adm.effect.{mode}"),
        )
    await _edit(cq.message, *screens.confirm(text, token, ctx.locale, "mt"))
    await cq.answer()


async def _features(cq, ctx: Ctx, name: str | None = None, mode: str | None = None):
    _need(ctx, "features")
    if name is None:
        await _edit(cq.message, *await screens.features_menu(ctx.locale))
    elif name not in flags.FEATURES:
        await cq.answer()
        return
    elif mode is None:
        await _edit(cq.message, *await screens.feature_pick(name, ctx.locale))
    elif mode == "on":
        await service.set_feature(ctx.user_id, name, "on", None)
        await _edit(cq.message, *await screens.features_menu(ctx.locale))
    else:
        await ctx.state.set_state(AdminState.feature_reason)
        await ctx.state.update_data(name=name, mode=mode)
        await _edit(
            cq.message,
            ctx.t("adm.feature.reason"),
            screens.markup(screens.back(ctx.locale, f"ft:{name}")),
        )
    await cq.answer()


async def _access(cq, ctx: Ctx, mode: str | None = None) -> None:
    _need(ctx, "access")
    if mode is None:
        await _edit(cq.message, *await screens.access_menu(ctx.locale))
    elif mode in flags.ACCESS_MODES:
        token = pending.put(ctx.user_id, "access", mode=mode)
        text = ctx.t("adm.confirm.access", mode=ctx.t(f"adm.access.{mode}"))
        await _edit(cq.message, *screens.confirm(text, token, ctx.locale, "ac"))
    await cq.answer()


async def _admins(cq, ctx: Ctx, role: str | None = None) -> None:
    if role is None:
        await _edit(cq.message, *await screens.admins_menu(ctx.role, ctx.locale))
    else:
        _need(ctx, "admins")
        await ctx.state.set_state(AdminState.appoint)
        await ctx.state.update_data(role=role)
        await _edit(
            cq.message,
            ctx.t("adm.admins.ask"),
            screens.markup(screens.back(ctx.locale, "am")),
        )
    await cq.answer()


async def _dismiss(cq, ctx: Ctx, user_id: str) -> None:
    _need(ctx, "admins")
    token = pending.put(ctx.user_id, "dismiss", target=int(user_id))
    await _edit(
        cq.message,
        *screens.confirm(
            ctx.t("adm.confirm.dismiss", id=user_id), token, ctx.locale, "am"
        ),
    )
    await cq.answer()


async def _audit(cq, ctx: Ctx) -> None:
    await _edit(cq.message, *await screens.audit_menu(ctx.locale))
    await cq.answer()


def _need(ctx: Ctx, perm: str) -> None:
    if not can(ctx.role, perm):
        raise service.AdminError("forbidden")


# --- подтверждение ---------------------------------------------------------------------------


async def _ok(cq, ctx: Ctx, token: str) -> None:
    action = pending.take(ctx.user_id, token)
    if action is None:
        await cq.answer(ctx.t("adm.expired"), show_alert=True)
        return
    if action["action"].startswith("test_"):  # раздел «Тест» (задача 37)
        await bot_test.confirmed(cq, ctx, action["action"])
        return
    if action["action"].startswith(
        "ops_"
    ):  # платежи, промокоды, инструменты (задача 30)
        await bot_ops.confirmed(cq, ctx, action)
        return
    name, uid = action["action"], ctx.user_id
    target = action.get("target")
    if name == "ban":
        await service.ban(uid, target, reason=action["reason"], until=action["until"])
    elif name == "disconnect_userbot":
        await service.disconnect_userbot(uid, target)
    elif name == "disconnect_mirror":
        await service.disconnect_mirror(uid, target)
    elif name == "amnesty":
        count = await service.amnesty(uid)
        await cq.answer(ctx.t("adm.sent_amnesty", count=count), show_alert=True)
        await _edit(cq.message, *await screens.main(ctx.role, ctx.locale))
        return
    elif name == "maintenance":
        await service.set_maintenance(uid, action["mode"], until=action["until"])
    elif name == "maintenance_off":
        await service.set_maintenance(uid, None)
    elif name == "feature":
        await service.set_feature(uid, action["name"], action["mode"], action["reason"])
    elif name == "access":
        await service.set_access(
            uid, action["mode"], (await flags.access())["new_per_day"]
        )
    elif name == "appoint":
        await service.appoint(uid, target, action["role"])
    elif name == "dismiss":
        await service.dismiss(uid, target)
    await cq.answer(ctx.t("adm.done"))
    if target and name in ("ban", "disconnect_userbot", "disconnect_mirror"):
        await _user(cq, ctx, str(target))
    else:
        await _edit(cq.message, *await screens.main(ctx.role, ctx.locale))


async def _cancel(cq, ctx: Ctx) -> None:
    await cq.answer(ctx.t("adm.cancelled"))
    await _main(cq, ctx)


_ROUTES = {
    "panel": _panel,
    "main": _main,
    "users": _users,
    "u": _user,
    "warn": _warn,
    "ban": _ban,
    "bd": _ban_duration,
    "nr": _no_reason,
    "unban": _unban,
    "lab": _label,
    "note": _note,
    "cu": _disconnect_userbot,
    "cm": _disconnect_mirror,
    "ra": _reset_alerts,
    "rc": _reset_counters,
    "amn": _amnesty,
    "mt": _maintenance,
    "ft": _features,
    "ac": _access,
    "am": _admins,
    "ad": _dismiss,
    "log": _audit,
    "t": bot_test.route,
    "o": bot_ops.route,
    "b": broadcast_bot.route,
    "ok": _ok,
    "cancel": _cancel,
}


# --- ввод текста (состояния) ------------------------------------------------------------------


async def _text_ctx(message: Message, state: FSMContext) -> Ctx | None:
    role = await role_of(message.from_user.id, fresh=True)
    if role is None:
        await state.clear()
        return None
    return Ctx(
        message.from_user.id, role, await get_locale(message.from_user.id), state
    )


_TEXT = F.text & ~F.text.startswith("/")


@router.message(AdminState.search, _TEXT)
async def on_search(message: Message, state: FSMContext) -> None:
    ctx = await _text_ctx(message, state)
    if ctx is None:
        return
    user_id = await users.resolve(message.text)
    view = await screens.card(user_id, ctx.role, ctx.locale) if user_id else None
    if view is None:
        await message.answer(ctx.t("adm.users.none"))
        return
    await state.clear()
    await message.answer(view[0], parse_mode="html", reply_markup=view[1])


@router.message(AdminState.reason, _TEXT)
async def on_reason(message: Message, state: FSMContext) -> None:
    ctx = await _text_ctx(message, state)
    if ctx is None:
        return
    data = await state.get_data()
    try:
        await _after_reason(message, ctx, data, message.text.strip()[:500], edit=False)
    except service.AdminError as exc:
        await message.answer(ctx.t(f"adm.error.{exc.code}"))


@router.message(AdminState.note, _TEXT)
async def on_note(message: Message, state: FSMContext) -> None:
    ctx = await _text_ctx(message, state)
    if ctx is None:
        return
    target = (await state.get_data())["target"]
    await state.clear()
    text = message.text.strip()
    try:
        await service.set_note(ctx.user_id, target, None if text == "-" else text)
    except service.AdminError as exc:
        await message.answer(ctx.t(f"adm.error.{exc.code}"))
        return
    view = await screens.card(target, ctx.role, ctx.locale)
    if view:
        await message.answer(view[0], parse_mode="html", reply_markup=view[1])


@router.message(AdminState.feature_reason, _TEXT)
async def on_feature_reason(message: Message, state: FSMContext) -> None:
    ctx = await _text_ctx(message, state)
    if ctx is None:
        return
    data = await state.get_data()
    await state.clear()
    reason = message.text.strip()[:500]
    token = pending.put(
        ctx.user_id, "feature", name=data["name"], mode=data["mode"], reason=reason
    )
    text = ctx.t(
        "adm.confirm.feature",
        name=data["name"],
        mode=ctx.t(f"adm.feature.{data['mode']}"),
        reason=screens.esc(reason),
    )
    markup_text = screens.confirm(text, token, ctx.locale, "ft")
    await message.answer(markup_text[0], parse_mode="html", reply_markup=markup_text[1])


@router.message(AdminState.appoint, _TEXT)
async def on_appoint(message: Message, state: FSMContext) -> None:
    ctx = await _text_ctx(message, state)
    if ctx is None:
        return
    target = await users.resolve(message.text)
    if target is None:
        await message.answer(ctx.t("adm.users.none"))
        return
    role = (await state.get_data())["role"]
    await state.clear()
    token = pending.put(ctx.user_id, "appoint", target=target, role=role)
    text = ctx.t("adm.confirm.appoint", id=target, role=ctx.t(f"adm.role.{role}"))
    view = screens.confirm(text, token, ctx.locale, "am")
    await message.answer(view[0], parse_mode="html", reply_markup=view[1])

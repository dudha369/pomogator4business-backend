"""Раздел «📣 Рассылки» панели в боте: callbacks `adm:b:<действие>` и ввод текста.

Подключается из `admin/bot.py` (`_ROUTES["b"] = route`); роль проверена там на каждом нажатии
(`role_of(fresh=True)`), а сервис проверяет её ещё раз. Черновик (формат, тело, кнопки,
сегмент) живёт в FSM-данных `bc` и сохраняется в БД по «Сохранить» или перед действием,
которому нужен id (предпросмотр, тест, dry-run, запуск). Опасное (запуск, отмена) — вторым
нажатием: сам переход состояния в сервисе одноразовый, повтор вернёт `conflict`."""

import contextlib
import logging
import time

from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import Message

from app.features.admin.roles import can, role_of
from app.features.admin.service import AdminError
from app.features.broadcast import (
    actions,
    announce,
    content,
    screens,
    segments,
    service,
    texts,
)
from app.platform.i18n import t
from db.models.user_locale import get_locale

logger = logging.getLogger("bot.broadcast")
router = Router(name="broadcast_bot")


class BcState(StatesGroup):
    text = State()
    media = State()
    buttons = State()
    users = State()  # data["bc_users"] = "include" | "exclude"
    block_text = State()  # data["bc_kind"] = text | quote | footer
    block_title = State()
    block_body = State()
    block_media = State()
    banner = State()


class Ctx:
    def __init__(self, user_id: int, role: str, locale: str, state: FSMContext):
        self.user_id, self.role, self.locale, self.state = user_id, role, locale, state

    def t(self, key: str, **kw) -> str:
        return t(key, self.locale, **kw)


async def _edit(message: Message, text: str, kb) -> None:
    with contextlib.suppress(TelegramBadRequest):  # «message is not modified»
        await message.edit_text(text, parse_mode="html", reply_markup=kb)


# --- черновик --------------------------------------------------------------------------------


def _blank(fmt: str) -> dict:
    body = {"text": ""} if fmt == "classic" else {"blocks": []}
    return {
        "id": None,
        "title": "",
        "fmt": fmt,
        "body": body,
        "buttons": [],
        "seg": {"mode": "all"},
    }


async def _draft(ctx: Ctx) -> dict | None:
    return (await ctx.state.get_data()).get("bc")


async def _store(ctx: Ctx, d: dict) -> None:
    await ctx.state.update_data(bc=d)


async def _sync(ctx: Ctx, d: dict) -> int:
    """Черновик -> БД (создать или обновить). Ошибки содержимого — BroadcastError."""
    title = d.get("title") or f"{time.strftime('%d.%m %H:%M')}"
    if d["id"] is None:
        d["id"] = await service.create(
            ctx.user_id,
            title=title,
            fmt=d["fmt"],
            body=d["body"],
            buttons=d["buttons"],
            segment=d["seg"],
        )
    else:
        await service.update(
            ctx.user_id,
            d["id"],
            title=title,
            fmt=d["fmt"],
            body=d["body"],
            buttons=d["buttons"],
            segment=d["seg"],
        )
    d["title"] = title
    await _store(ctx, d)
    return d["id"]


def _need(ctx: Ctx) -> None:
    if not can(ctx.role, "broadcast"):
        raise AdminError("forbidden")


async def _lost(cq, ctx: Ctx) -> None:
    await cq.answer(ctx.t("bc.lost"), show_alert=True)
    await _home(cq, ctx)


# --- экраны ----------------------------------------------------------------------------------


async def _home(cq, ctx: Ctx) -> None:
    await ctx.state.set_state(None)
    await _edit(
        cq.message, *screens.home(await service.listing(6), ctx.role, ctx.locale)
    )
    await cq.answer()


async def _editor(cq, ctx: Ctx, d: dict) -> None:
    await ctx.state.set_state(None)
    await _edit(cq.message, *screens.editor(d, ctx.locale))
    await cq.answer()


async def _editor_msg(message: Message, ctx: Ctx, d: dict) -> None:
    await ctx.state.set_state(None)
    text, kb = screens.editor(d, ctx.locale)
    await message.answer(text, parse_mode="html", reply_markup=kb)


async def _card(cq, ctx: Ctx, broadcast_id: int) -> None:
    await ctx.state.set_state(None)
    rep = await service.report(broadcast_id)
    seg = (await service.view(broadcast_id))["segment"]
    await _edit(cq.message, *screens.card(rep, seg, ctx.role, ctx.locale))
    await cq.answer()


# --- действия --------------------------------------------------------------------------------


async def route(cq, ctx: Ctx, action: str = "", *args: str) -> None:
    """`adm:b` -> главный экран раздела; `adm:b:<действие>[:арг…]` -> действие."""
    try:
        await _route(cq, ctx, action, *args)
    except service.BroadcastError as exc:
        await cq.answer(screens.err_text(ctx.locale, exc.reason), show_alert=True)


async def _route(cq, ctx: Ctx, action: str, *args: str) -> None:
    if not action:
        await _home(cq, ctx)
        return
    if action == "v":  # просмотр доступен всем ролям
        await _card(cq, ctx, int(args[0]))
        return
    _need(ctx)
    handler = _HANDLERS.get(action)
    if handler is None:
        await cq.answer()
        return
    await handler(cq, ctx, *args)


async def _new(cq, ctx: Ctx, fmt: str = "") -> None:
    if fmt not in ("classic", "rich"):
        await _edit(cq.message, *screens.new_format(ctx.locale))
        await cq.answer()
        return
    d = _blank(fmt)
    await _store(ctx, d)
    await _editor(cq, ctx, d)


async def _ed(cq, ctx: Ctx) -> None:
    d = await _draft(ctx)
    if d is None:
        await _lost(cq, ctx)
        return
    await _editor(cq, ctx, d)


async def _ask(
    cq, ctx: Ctx, state: State, key: str, back: str = "adm:b:ed", **kw
) -> None:
    if await _draft(ctx) is None:
        await _lost(cq, ctx)
        return
    await ctx.state.set_state(state)
    await _edit(cq.message, ctx.t(key, **kw), screens.back_markup(ctx.locale, back))
    await cq.answer()


async def _tx(cq, ctx: Ctx) -> None:
    await _ask(cq, ctx, BcState.text, "bc.ask.text")


async def _md(cq, ctx: Ctx) -> None:
    await _ask(cq, ctx, BcState.media, "bc.ask.media")


async def _bt(cq, ctx: Ctx, arg: str = "") -> None:
    d = await _draft(ctx)
    if arg == "clear" and d is not None:
        d["buttons"] = []
        await _store(ctx, d)
        await _editor(cq, ctx, d)
        return
    await _ask(cq, ctx, BcState.buttons, "bc.ask.buttons")


async def _sv(cq, ctx: Ctx) -> None:
    d = await _draft(ctx)
    if d is None:
        await _lost(cq, ctx)
        return
    await _sync(ctx, d)
    await cq.answer(ctx.t("bc.saved"))
    await _editor(cq, ctx, d)


async def _pv(cq, ctx: Ctx) -> None:
    d = await _draft(ctx)
    if d is None:
        await _lost(cq, ctx)
        return
    info = await service.preview(await _sync(ctx, d))
    await _edit(
        cq.message,
        texts.preview_text(info, ctx.locale),
        screens.back_markup(ctx.locale),
    )
    await cq.answer()


async def _ts(cq, ctx: Ctx) -> None:
    d = await _draft(ctx)
    if d is None:
        await _lost(cq, ctx)
        return
    outcome = await actions.send_test(ctx.user_id, await _sync(ctx, d))
    await cq.answer(ctx.t(f"bc.test.{outcome}"), show_alert=outcome != "sent")


async def _dr(cq, ctx: Ctx) -> None:
    d = await _draft(ctx)
    if d is None:
        await _lost(cq, ctx)
        return
    clone, _ = await service.dry_run(ctx.user_id, await _sync(ctx, d))
    await cq.answer(ctx.t("bc.dry.started"))
    await _card(cq, ctx, clone)


async def _go(cq, ctx: Ctx) -> None:
    d = await _draft(ctx)
    if d is None:
        await _lost(cq, ctx)
        return
    info = await service.preview(await _sync(ctx, d))
    await _edit(cq.message, *screens.confirm_start(info, d, ctx.locale))
    await cq.answer()


async def _go2(cq, ctx: Ctx, broadcast_id: str, hours: str) -> None:
    at = int(time.time()) + int(hours) * 3600 if int(hours) else None
    await service.start(ctx.user_id, int(broadcast_id), scheduled_at=at)
    await ctx.state.clear()
    await cq.answer(ctx.t("bc.go.started"))
    await _card(cq, ctx, int(broadcast_id))


async def _pa(cq, ctx: Ctx, broadcast_id: str) -> None:
    await service.pause(ctx.user_id, int(broadcast_id))
    await _card(cq, ctx, int(broadcast_id))


async def _rs(cq, ctx: Ctx, broadcast_id: str) -> None:
    await service.resume(ctx.user_id, int(broadcast_id))
    await _card(cq, ctx, int(broadcast_id))


async def _cx(cq, ctx: Ctx, broadcast_id: str) -> None:
    await _edit(cq.message, *screens.confirm_cancel(int(broadcast_id), ctx.locale))
    await cq.answer()


async def _cx2(cq, ctx: Ctx, broadcast_id: str) -> None:
    await service.cancel(ctx.user_id, int(broadcast_id))
    await _card(cq, ctx, int(broadcast_id))


async def _rt(cq, ctx: Ctx, broadcast_id: str) -> None:
    await service.retry_failed(ctx.user_id, int(broadcast_id))
    await _card(cq, ctx, int(broadcast_id))


async def _dl(cq, ctx: Ctx, broadcast_id: str) -> None:
    await service.delete(ctx.user_id, int(broadcast_id))
    await _home(cq, ctx)


async def _ld(cq, ctx: Ctx, broadcast_id: str) -> None:
    v = await service.view(int(broadcast_id))
    d = {
        "id": v["id"],
        "title": v["title"],
        "fmt": v["format"],
        "body": v["body"],
        "buttons": v["buttons"],
        "seg": v["segment"],
    }
    await _store(ctx, d)
    await _editor(cq, ctx, d)


# --- сегмент ---------------------------------------------------------------------------------


async def _seg_screen(cq, ctx: Ctx, d: dict) -> None:
    await _store(ctx, d)
    await _edit(cq.message, *screens.segment(d["seg"], ctx.locale))
    await cq.answer()


def _toggle(items: list, value: str) -> list:
    return [i for i in items if i != value] if value in items else [*items, value]


async def _sg(cq, ctx: Ctx, *_: str) -> None:
    d = await _draft(ctx)
    if d is None:
        await _lost(cq, ctx)
        return
    await ctx.state.set_state(None)
    await _seg_screen(cq, ctx, d)


async def _seg_edit(cq, ctx: Ctx, change) -> None:
    d = await _draft(ctx)
    if d is None:
        await _lost(cq, ctx)
        return
    seg = d["seg"]
    if seg.get("mode") == "all":
        seg["mode"] = "filter"  # любой фильтр — это уже не «все»
    change(seg)
    await _seg_screen(cq, ctx, d)


async def _sm(cq, ctx: Ctx, mode: str) -> None:
    d = await _draft(ctx)
    if d is None:
        await _lost(cq, ctx)
        return
    d["seg"]["mode"] = mode if mode in ("all", "filter", "list") else "all"
    await _seg_screen(cq, ctx, d)


async def _sl(cq, ctx: Ctx, code: str) -> None:
    await _seg_edit(
        cq,
        ctx,
        lambda s: s.__setitem__("languages", _toggle(s.get("languages", []), code)),
    )


async def _sp(cq, ctx: Ctx, plan: str) -> None:
    await _seg_edit(
        cq, ctx, lambda s: s.__setitem__("plans", _toggle(s.get("plans", []), plan))
    )


async def _sa(cq, ctx: Ctx, kind: str) -> None:
    def change(s: dict) -> None:
        key, days = ("active_days", 7) if kind == "a7" else ("inactive_days", 30)
        other = "inactive_days" if key == "active_days" else "active_days"
        s[key] = None if s.get(key) == days else days
        s[other] = None

    await _seg_edit(cq, ctx, change)


async def _sc(cq, ctx: Ctx, value: str) -> None:
    want = value == "1"
    await _seg_edit(
        cq,
        ctx,
        lambda s: s.__setitem__(
            "connected", None if s.get("connected") is want else want
        ),
    )


async def _sr(cq, ctx: Ctx) -> None:
    """Рекламная ↔ служебная: рекламная не идёт отказавшимся и тем, кто без согласия."""
    await _seg_edit(cq, ctx, lambda s: s.__setitem__("promo", not s.get("promo")))


async def _ss(cq, ctx: Ctx) -> None:
    def change(s: dict) -> None:
        cur = s.get("sample_percent")
        i = screens.SAMPLES.index(cur) if cur in screens.SAMPLES else 0
        s["sample_percent"] = screens.SAMPLES[(i + 1) % len(screens.SAMPLES)]

    await _seg_edit(cq, ctx, change)


async def _sz(cq, ctx: Ctx) -> None:
    d = await _draft(ctx)
    if d is None:
        await _lost(cq, ctx)
        return
    d["seg"]["include"], d["seg"]["exclude"] = [], []
    await _seg_screen(cq, ctx, d)


async def _si(cq, ctx: Ctx, mode: str = "include") -> None:
    await ctx.state.update_data(bc_users=mode)
    await _ask(cq, ctx, BcState.users, f"bc.ask.{mode}", back="adm:b:sg")


async def _sx(cq, ctx: Ctx) -> None:
    await _si(cq, ctx, "exclude")


# --- Rich: блоки -----------------------------------------------------------------------------


async def _ab(cq, ctx: Ctx, kind: str = "") -> None:
    d = await _draft(ctx)
    if d is None or d["fmt"] != "rich":
        await _lost(cq, ctx)
        return
    if not kind:
        await _edit(cq.message, *screens.block_menu(ctx.locale))
        await cq.answer()
        return
    await ctx.state.update_data(bc_kind=kind, bc_items=[])
    if kind == "media":
        await _ask(cq, ctx, BcState.block_media, "bc.ask.block_media", back="adm:b:ab")
    elif kind == "details":
        await _ask(cq, ctx, BcState.block_title, "bc.ask.block_title", back="adm:b:ab")
    else:
        await _ask(cq, ctx, BcState.block_text, f"bc.ask.block_{kind}", back="adm:b:ab")


async def _mb(cq, ctx: Ctx, layout: str) -> None:
    """Готово: собрать накопленные файлы в блок медиа."""
    d, data = await _draft(ctx), await ctx.state.get_data()
    items = data.get("bc_items") or []
    if d is None or not items:
        await cq.answer(ctx.t("bc.block.no_media"), show_alert=True)
        return
    if len(items) == 1:
        layout = "single"
    d["body"]["blocks"].append({"t": "media", "items": items, "layout": layout})
    await _validated(cq, ctx, d)


async def _rb(cq, ctx: Ctx) -> None:
    d = await _draft(ctx)
    if d is None:
        await _lost(cq, ctx)
        return
    if d["body"].get("blocks"):
        d["body"]["blocks"].pop()
    await _store(ctx, d)
    await _editor(cq, ctx, d)


async def _validated(cq, ctx: Ctx, d: dict) -> None:
    """Проверяет тело сразу, чтобы ошибка была видна у блока, а не при запуске."""
    try:
        content.validate_body(d["fmt"], d["body"])
    except content.ContentError as exc:
        if d["fmt"] == "rich" and d["body"].get("blocks"):
            d["body"]["blocks"].pop()
        await cq.answer(screens.err_text(ctx.locale, exc.code), show_alert=True)
    await _store(ctx, d)
    await _editor(cq, ctx, d)


# --- объявление ------------------------------------------------------------------------------


async def _an(cq, ctx: Ctx) -> None:
    await ctx.state.set_state(None)
    raw = await announce.get()
    active = bool(await announce.current(ctx.locale))
    await _edit(cq.message, *screens.announce(raw, active, ctx.locale))
    await cq.answer()


async def _ans(cq, ctx: Ctx) -> None:
    await ctx.state.set_state(BcState.banner)
    await _edit(
        cq.message,
        ctx.t("bc.an.ask", n=announce.MAX_LEN),
        screens.back_markup(ctx.locale, "adm:b:an"),
    )
    await cq.answer()


async def _anu(cq, ctx: Ctx, days: str) -> None:
    data = await ctx.state.get_data()
    text = data.get("bc_banner")
    if not text:
        await cq.answer(ctx.t("bc.lost"), show_alert=True)
        return
    until = int(time.time()) + int(days) * 86400 if int(days) else None
    await announce.set_announcement(
        ctx.user_id, dict.fromkeys(announce.LOCALES, text), until=until
    )
    await ctx.state.clear()
    await cq.answer(ctx.t("bc.an.saved"))
    await _an(cq, ctx)


async def _anc(cq, ctx: Ctx) -> None:
    await announce.clear(ctx.user_id)
    await _an(cq, ctx)


_HANDLERS = {
    "new": _new,
    "n": _new,
    "ed": _ed,
    "tx": _tx,
    "md": _md,
    "bt": _bt,
    "sv": _sv,
    "pv": _pv,
    "ts": _ts,
    "dr": _dr,
    "go": _go,
    "g2": _go2,
    "pa": _pa,
    "rs": _rs,
    "cx": _cx,
    "cx2": _cx2,
    "rt": _rt,
    "dl": _dl,
    "ld": _ld,
    "sg": _sg,
    "sm": _sm,
    "sl": _sl,
    "sp": _sp,
    "sa": _sa,
    "sc": _sc,
    "ss": _ss,
    "sr": _sr,
    "sz": _sz,
    "si": _si,
    "sx": _sx,
    "ab": _ab,
    "mb": _mb,
    "rb": _rb,
    "an": _an,
    "ans": _ans,
    "anu": _anu,
    "anc": _anc,
}


# --- ввод текста и файлов --------------------------------------------------------------------


async def _text_ctx(message: Message, state: FSMContext) -> Ctx | None:
    role = await role_of(message.from_user.id, fresh=True)
    if role is None or not can(role, "broadcast"):
        await state.clear()
        return None
    return Ctx(
        message.from_user.id, role, await get_locale(message.from_user.id), state
    )


_TEXT = F.text & ~F.text.startswith("/")
_MEDIA = F.photo | F.video | F.animation | F.document | F.audio | F.voice


def media_of(message: Message) -> dict | None:
    """Вложение сообщения -> описание медиа рассылки (GIF раньше документа)."""
    if message.photo:
        p = message.photo[-1]
        return {"type": "photo", "file_id": p.file_id, "size": p.file_size}
    for kind in ("animation", "video", "document", "audio", "voice"):
        obj = getattr(message, kind, None)
        if obj is not None:
            return {
                "type": kind,
                "file_id": obj.file_id,
                "name": getattr(obj, "file_name", None),
                "size": obj.file_size,
            }
    return None


async def _apply(message: Message, ctx: Ctx, d: dict, *, rollback=None) -> None:
    """Проверить тело и показать редактор; при ошибке откатить изменение и сказать причину."""
    try:
        content.validate_body(d["fmt"], d["body"])
    except content.ContentError as exc:
        if rollback:
            rollback()
        await message.answer(screens.err_text(ctx.locale, exc.code), parse_mode="html")
        return
    await _store(ctx, d)
    await _editor_msg(message, ctx, d)


@router.message(BcState.text, _TEXT)
async def on_text(message: Message, state: FSMContext) -> None:
    ctx = await _text_ctx(message, state)
    d = await _draft(ctx) if ctx else None
    if ctx is None or d is None:
        return
    before = dict(d["body"])
    d["body"]["text"] = message.html_text
    await _apply(message, ctx, d, rollback=lambda: d.__setitem__("body", before))


@router.message(BcState.media, _MEDIA)
async def on_media(message: Message, state: FSMContext) -> None:
    ctx = await _text_ctx(message, state)
    d = await _draft(ctx) if ctx else None
    if ctx is None or d is None:
        return
    before = dict(d["body"])
    d["body"]["media"] = media_of(message)
    if message.caption and not d["body"].get("text"):
        d["body"]["text"] = message.html_text
    await _apply(message, ctx, d, rollback=lambda: d.__setitem__("body", before))


@router.message(BcState.buttons, _TEXT)
async def on_buttons(message: Message, state: FSMContext) -> None:
    ctx = await _text_ctx(message, state)
    d = await _draft(ctx) if ctx else None
    if ctx is None or d is None:
        return
    try:
        d["buttons"] = content.parse_button_lines(message.text)
    except content.ContentError as exc:
        await message.answer(screens.err_text(ctx.locale, exc.code), parse_mode="html")
        return
    await _store(ctx, d)
    await _editor_msg(message, ctx, d)


@router.message(BcState.users, _TEXT)
async def on_users(message: Message, state: FSMContext) -> None:
    ctx = await _text_ctx(message, state)
    d = await _draft(ctx) if ctx else None
    if ctx is None or d is None:
        return
    mode = (await state.get_data()).get("bc_users", "include")
    tokens = message.text.replace(",", " ").split()
    ids, unknown = await segments.resolve_users(tokens)
    seg = d["seg"]
    seg[mode] = sorted(set(seg.get(mode, [])) | set(ids))
    if mode == "include" and seg.get("mode") == "all":
        seg["mode"] = "list"  # «добавить поштучно» без фильтров — это список
    await _store(ctx, d)
    text = ctx.t("bc.users.added", n=len(ids))
    if unknown:
        text += "\n" + ctx.t(
            "bc.users.unknown", v=", ".join(unknown[:20]).replace("<", "&lt;")
        )
    await message.answer(text, parse_mode="html")
    await state.set_state(None)
    out, kb = screens.segment(seg, ctx.locale)
    await message.answer(out, parse_mode="html", reply_markup=kb)


@router.message(BcState.block_text, _TEXT)
async def on_block_text(message: Message, state: FSMContext) -> None:
    ctx = await _text_ctx(message, state)
    d = await _draft(ctx) if ctx else None
    if ctx is None or d is None:
        return
    kind = (await state.get_data()).get("bc_kind", "text")
    d["body"]["blocks"].append({"t": kind, "html": message.html_text})
    await _apply(message, ctx, d, rollback=lambda: d["body"]["blocks"].pop())


@router.message(BcState.block_title, _TEXT)
async def on_block_title(message: Message, state: FSMContext) -> None:
    ctx = await _text_ctx(message, state)
    if ctx is None:
        return
    await state.update_data(bc_title=message.text[:200])
    await state.set_state(BcState.block_body)
    await message.answer(ctx.t("bc.ask.block_details"), parse_mode="html")


@router.message(BcState.block_body, _TEXT)
async def on_block_body(message: Message, state: FSMContext) -> None:
    ctx = await _text_ctx(message, state)
    d = await _draft(ctx) if ctx else None
    if ctx is None or d is None:
        return
    title = (await state.get_data()).get("bc_title", "")
    d["body"]["blocks"].append(
        {"t": "details", "title": title, "html": message.html_text}
    )
    await _apply(message, ctx, d, rollback=lambda: d["body"]["blocks"].pop())


@router.message(BcState.block_media, _MEDIA)
async def on_block_media(message: Message, state: FSMContext) -> None:
    ctx = await _text_ctx(message, state)
    if ctx is None:
        return
    items = (await state.get_data()).get("bc_items") or []
    if len(items) >= 10:
        await message.answer(ctx.t("bc.block.max_media"))
        return
    items.append(media_of(message))
    await state.update_data(bc_items=items)
    from app.features.admin.screens import button, markup

    await message.answer(
        ctx.t("bc.block.media_got", n=len(items)),
        parse_mode="html",
        reply_markup=markup(
            [
                button(ctx.t("bc.layout.single"), "adm:b:mb:single"),
                button(ctx.t("bc.layout.slideshow"), "adm:b:mb:slideshow"),
                button(ctx.t("bc.layout.collage"), "adm:b:mb:collage"),
            ],
            [button(ctx.t("adm.btn.cancel"), "adm:b:ed")],
        ),
    )


@router.message(BcState.banner, _TEXT)
async def on_banner(message: Message, state: FSMContext) -> None:
    ctx = await _text_ctx(message, state)
    if ctx is None:
        return
    if len(message.text) > announce.MAX_LEN:
        await message.answer(screens.err_text(ctx.locale, "too_long"))
        return
    await state.update_data(bc_banner=message.text)
    await state.set_state(None)
    text, kb = screens.announce_until(ctx.locale)
    await message.answer(text, parse_mode="html", reply_markup=kb)

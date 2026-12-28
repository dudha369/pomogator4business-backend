"""Экраны «Функционал»: группы → модули группы → карточка модуля. Подписи ≤ 1024."""

from app.features.limits.modules import State
from app.features.menu import catalog
from app.features.menu import keyboards as k
from app.features.menu.catalog import esc
from app.features.menu.screens import Ctx, Screen
from app.platform.emoji import strip_tags
from app.platform.i18n import t
from app.platform.telegram.buttons import button, zigzag

LIMIT = 1024
COLUMNS = 2

# группа команд → имя эмодзи в реестре
_GROUP_ICON = {
    "games": "game",
    "fun": "fun",
    "tools": "tools",
    "chat": "chats",
    "protect": "lock",
    "other": "other",
}


async def groups(ctx: Ctx) -> Screen:
    loc = ctx.locale
    overview = await catalog.overview(ctx.owner_id)
    buttons = [
        k.btn(loc, f"menu.fn.group.{g}", f"m:fg:{g}", _GROUP_ICON[g])
        for g in catalog.GROUP_ORDER
        if g in overview
    ]
    buttons.append(k.btn(loc, "menu.btn.watch", "wt:hub", "eye"))
    return t("menu.fn.title", loc), k.kb(*zigzag(buttons), k.back(loc))


async def group(ctx: Ctx, name: str) -> Screen:
    loc = ctx.locale
    rows = (await catalog.overview(ctx.owner_id)).get(name)
    if not rows:
        return await groups(ctx)
    buttons = [
        button(
            catalog.title(r.module, loc),
            catalog.mark(r),
            callback_data=f"m:fm:{r.module}",
        )
        for r in rows
    ]
    text = t("menu.fn.group_title", loc, group=t(f"menu.fn.group.{name}", loc))
    return text, k.kb(*_chunks(buttons), k.back(loc, "m:fn"))


def _status(card: catalog.Card, loc: str) -> str:
    acc = card.access
    if acc.state is State.locked:
        return t("menu.fn.st.locked", loc, plan=acc.min_plan or "—")
    if acc.state is State.off:
        return t("menu.fn.st.admin_off", loc)
    if acc.state is State.quota:
        return t("menu.fn.st.quota", loc, quota=_quota(acc, loc))
    head = t("menu.fn.st.on" if card.enabled else "menu.fn.st.off", loc)
    if acc.quota is not None and card.enabled:
        head += t("menu.fn.st.used", loc, used=acc.used, quota=_quota(acc, loc))
    return head


def _quota(acc, loc: str) -> str:
    return t(
        "menu.fn.quota",
        loc,
        quota=acc.quota,
        period=t(f"limits.period.{acc.period}", loc),
    )


def _body(card: catalog.Card, loc: str, shown: int) -> str:
    parts = [f"<b>{esc(card.title)}</b>\n{_status(card, loc)}"]
    if card.description:
        parts.append(esc(card.description))
    if not card.commands:
        parts.append(t(f"menu.fn.passive.{card.module}", loc))
    else:
        lines = []
        for c in card.commands[:shown]:
            both = t("menu.fn.both", loc) if c["both"] else ""
            lines.append(f"• <code>{esc(c['usage'])}</code>{both}\n  {esc(c['short'])}")
        if shown < len(card.commands):
            lines.append("…")
        body = "\n".join(lines)
        parts.append(t("menu.fn.commands", loc) + f"\n<blockquote>{body}</blockquote>")
    if card.aliases:
        parts.append(t("menu.fn.aliases", loc, aliases=esc(", ".join(card.aliases))))
    if card.missing_rights:
        names = ", ".join(t(f"menu.right.{r}", loc) for r in card.missing_rights)
        parts.append(t("menu.fn.rights", loc, rights=names))
    if not card.has_connection:
        parts.append(t("menu.fn.no_conn", loc))
    return "\n\n".join(parts)


def _text(card: catalog.Card, loc: str) -> str:
    """Карточка в пределах подписи: сначала убираем описание, потом лишние команды."""
    # Telegram считает подпись без тегов
    text = _body(card, loc, len(card.commands))
    if len(strip_tags(text)) > LIMIT and card.description:
        card = _replace(card, description="")
        text = _body(card, loc, len(card.commands))
    shown = len(card.commands)
    while len(strip_tags(text)) > LIMIT and shown > 1:
        shown -= 1
        text = _body(card, loc, shown)
    return text if len(strip_tags(text)) <= LIMIT else strip_tags(text)[:LIMIT]


def _replace(card: catalog.Card, **changes) -> catalog.Card:
    from dataclasses import replace

    return replace(card, **changes)


async def module(ctx: Ctx, name: str) -> Screen:
    loc = ctx.locale
    card = await catalog.card(ctx.owner_id, name, loc)
    if card is None:
        return await groups(ctx)
    rows = []
    can_toggle = card.has_connection and card.access.state in (State.ok, State.quota)
    if can_toggle:
        key = "menu.btn.fn_off" if card.enabled else "menu.btn.fn_on"
        look = ("power_off", "danger") if card.enabled else ("ok", "success")
        rows.append([k.btn(loc, key, f"m:ft:{name}", *look)])
    edit = [k.webapp_button(loc, "menu.btn.prefix_app", "prefix", "/settings")]
    if card.commands:
        edit.insert(0, k.btn(loc, "menu.btn.aliases", f"m:al:{name}", "edit"))
    rows.append(edit)
    return _text(card, loc), k.kb(*rows, k.back(loc, f"m:fg:{catalog.group_of(name)}"))


def _chunks(items: list) -> list[list]:
    return [items[i : i + COLUMNS] for i in range(0, len(items), COLUMNS)]


async def render(screen: str, ctx: Ctx) -> Screen:
    """`fn`, `fg:<группа>`, `fm:<модуль>`."""
    kind, _, arg = screen.partition(":")
    if kind == "fg":
        return await group(ctx, arg)
    if kind == "fm":
        return await module(ctx, arg)
    return await groups(ctx)

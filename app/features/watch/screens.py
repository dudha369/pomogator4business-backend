"""Экраны «Наблюдения» в чате с ботом: хаб, люди, карточка, сводка, подарки, слова."""

import html
import time
from datetime import UTC, datetime

from app.features.menu import keyboards as k
from app.features.userbot.manager import manager
from app.features.watch import access, notices, queries
from app.platform.i18n import t
from app.platform.telegram.buttons import button, page_of, pager

PEOPLE_PAGE, CHANGES_PAGE, GIFTS_PAGE, WORDS_PAGE = 6, 8, 8, 6
CLIP = 120


def when(timestamp: int) -> str:
    """Относительное время (клиент обновляет сам), запасной текст — дата в UTC."""
    fallback = datetime.fromtimestamp(timestamp, UTC).strftime("%d.%m %H:%M UTC")
    return f'<tg-time unix="{int(timestamp)}" format="r">{fallback}</tg-time>'


def _clip(value) -> str:
    text = str(value)
    return html.escape(text if len(text) <= CLIP else text[: CLIP - 1] + "…")


def _title(person: dict) -> str:
    state = person["state"] or {}
    return state.get("name") or str(person["user_id"])


async def _person(owner_id: int, user_id: int) -> dict | None:
    return await queries.person(owner_id, user_id)


async def hub(owner_id: int, loc: str):
    people = await queries.watched_ids(owner_id)
    words = (await queries.keywords(owner_id))["words"]
    minutes = await access.interval(owner_id) // 60
    day = await queries.changes_since(owner_id, None, int(time.time()) - 86400)
    text = t(
        "watch.ui.hub",
        loc,
        people=len(people),
        words=len(words),
        minutes=minutes,
        changes=day,
    )
    if not await access.allowed(owner_id):
        text += "\n\n" + t("watch.ui.unavailable", loc)
    if manager.client(owner_id) is None:
        text += "\n\n" + t("watch.ui.no_userbot", loc)
    return text, k.kb(
        [k.btn(loc, "watch.ui.btn.people", "wt:l:0", "users", "primary")],
        [k.btn(loc, "watch.ui.btn.words", "wt:kw:0", "note")],
        k.back(loc),
    )


async def people_list(owner_id: int, loc: str, page: int = 0):
    people = await queries.people(owner_id)
    shown, page, pages = page_of(people, page, PEOPLE_PAGE)
    limit = await access.people_limit(owner_id)
    text = t(
        "watch.ui.list" if people else "watch.ui.list_empty",
        loc,
        count=len(people),
        limit="∞" if limit is None else limit,
        minutes=await access.interval(owner_id) // 60,
    )
    rows = [
        [button(_title(p)[:40], "user", callback_data=f"wt:p:{p['user_id']}:{page}")]
        for p in shown
    ]
    return text, k.kb(
        *rows,
        pager(page, pages, "wt:l"),
        [k.btn(loc, "watch.ui.btn.add", "wt:add", "add", "success")],
        k.back(loc, "wt:hub"),
    )


async def card(owner_id: int, loc: str, user_id: int, page: int = 0):
    person = await _person(owner_id, user_id)
    if person is None:
        return await people_list(owner_id, loc, page)
    state = person["state"] or {}
    username = state.get("username")
    head = f"<b>{html.escape(_title(person))}</b>"
    if username:
        head += f" @{html.escape(username)}"
    lines = [t("watch.ui.card", loc, who=head)]
    if person["checked_at"]:
        source = t(
            f"watch.ui.source.{person['source'] or state.get('source') or 'bot'}", loc
        )
        lines.append(
            t("watch.ui.checked", loc, when=when(person["checked_at"]), source=source)
        )
    else:
        lines.append(t("watch.ui.never", loc))
    if person["error"]:
        lines.append(
            t(
                "watch.ui.error",
                loc,
                when=when(person["attempted_at"]),
                error=_clip(person["error"]),
            )
        )
    if person["missed"]:
        parts = ", ".join(
            t(f"watch.ui.part.{p}", loc) for p in person["missed"].split(",")
        )
        lines.append(t("watch.ui.missed", loc, parts=parts))
    facts = []
    for key in ("bio", "birthday"):
        if state.get(key):
            facts.append(f"{t(f'watch.field.{key}', loc)}: {_clip(state[key])}")
    if channel := state.get("channel"):
        name = channel.get("title") or channel.get("username")
        facts.append(f"{t('watch.field.channel', loc)}: {_clip(name)}")
    if "gift_total" in state:
        facts.append(t("watch.ui.gift_count", loc, n=state["gift_total"]))
    if "music_total" in state:
        facts.append(t("watch.ui.music_count", loc, n=state["music_total"]))
    if facts:
        lines.append("")
        lines.extend(facts)

    ids = f"{user_id}:{page}"
    if manager.client(owner_id) is None:
        lines.append("\n" + t("watch.ui.stories_need_userbot", loc))
        stories = k.btn(loc, "watch.ui.btn.connect", "m:ub", "userbot")
    else:
        on = person["stories"]
        stories = k.btn(
            loc,
            "watch.ui.btn.stories_on" if on else "watch.ui.btn.stories_off",
            f"wt:st:{ids}",
            "ok" if on else "film",
            "success" if on else None,
        )
    return "\n".join(lines), k.kb(
        [
            k.btn(loc, "watch.ui.btn.summary", f"wt:s:{ids}:0", "stats"),
            k.btn(loc, "watch.ui.btn.gifts", f"wt:g:{ids}:0", "promo"),
        ],
        [k.btn(loc, "watch.ui.btn.check", f"wt:c:{ids}", "refresh", "primary")],
        [stories],
        [k.btn(loc, "watch.ui.btn.remove", f"wt:del:{ids}", "trash", "danger")],
        k.back(loc, f"wt:l:{page}"),
    )


def _change(change: dict, loc: str) -> str:
    """Одна короткая строка изменения для сводки."""
    field, label = change["field"], t(f"watch.field.{change['field']}", loc)
    if field.endswith(("_added", "_removed")):
        items = change["new"] or change["old"]
        titles = ", ".join(i["title"] if isinstance(i, dict) else i for i in items)
        return f"{label}: {_clip(titles)}"
    if field in ("photo", "name_color", "name_emoji", "profile_color", "profile_emoji"):
        return label
    old, new = (notices._value(field, change[key], loc) for key in ("old", "new"))
    return f"{label}: {old} → {new}"


async def summary(owner_id: int, loc: str, user_id: int, back_page: int, page: int = 0):
    person = await _person(owner_id, user_id)
    if person is None:
        return await people_list(owner_id, loc, back_page)
    now = int(time.time())
    changes = await queries.changes(owner_id, user_id, limit=200)
    shown, page, pages = page_of(changes, page, CHANGES_PAGE)
    text = t(
        "watch.ui.summary",
        loc,
        who=html.escape(_title(person)),
        day=await queries.changes_since(owner_id, user_id, now - 86400),
        week=await queries.changes_since(owner_id, user_id, now - 7 * 86400),
    )
    if shown:
        text += "\n\n" + "\n".join(
            f"{when(c['ts'])} · {_change(c, loc)}" for c in shown
        )
    else:
        text += "\n\n" + t("watch.ui.no_changes", loc)
    return text, k.kb(
        pager(page, pages, f"wt:s:{user_id}:{back_page}"),
        k.back(loc, f"wt:p:{user_id}:{back_page}"),
    )


async def gifts(owner_id: int, loc: str, user_id: int, back_page: int, page: int = 0):
    person = await _person(owner_id, user_id)
    if person is None:
        return await people_list(owner_id, loc, back_page)
    state = person["state"] or {}
    items = list(state.get("gifts", {}).values())
    shown, page, pages = page_of(items, page, GIFTS_PAGE)
    text = t(
        "watch.ui.gifts",
        loc,
        who=html.escape(_title(person)),
        total=state.get("gift_total", len(items)),
    )
    if shown:
        text += "\n\n" + "\n".join(notices.gift_line(item, loc) for item in shown)
    return text, k.kb(
        pager(page, pages, f"wt:g:{user_id}:{back_page}"),
        k.back(loc, f"wt:p:{user_id}:{back_page}"),
    )


async def confirm_remove(owner_id: int, loc: str, user_id: int, page: int):
    person = await _person(owner_id, user_id)
    if person is None:
        return await people_list(owner_id, loc, page)
    return t("watch.ui.remove_confirm", loc, who=html.escape(_title(person))), k.kb(
        [
            k.btn(
                loc,
                "watch.ui.btn.remove_yes",
                f"wt:delok:{user_id}:{page}",
                "trash",
                "danger",
            )
        ],
        [k.btn(loc, "menu.btn.cancel", f"wt:p:{user_id}:{page}", "cancel")],
    )


async def words(owner_id: int, loc: str, page: int = 0):
    config = await queries.keywords(owner_id)
    listed = list(enumerate(config["words"]))
    shown, page, pages = page_of(listed, page, WORDS_PAGE)
    selected = config["mode"] == "selected"
    chats = config["include" if selected else "exclude"]
    text = t(
        "watch.ui.words",
        loc,
        count=len(listed),
        mode=t(f"watch.ui.mode.{config['mode']}", loc, n=len(chats)),
    )
    if manager.client(owner_id) is None:
        text += "\n\n" + t("watch.ui.words_need_userbot", loc)
    rows = [
        [button(word[:40], "trash", callback_data=f"wt:kd:{index}:{page}")]
        for index, word in shown
    ]
    return text, k.kb(
        *rows,
        pager(page, pages, "wt:kw"),
        [k.btn(loc, "watch.ui.btn.word_add", "wt:ka", "add", "success")],
        [k.btn(loc, f"watch.ui.btn.mode_{config['mode']}", "wt:km", "chats")],
        [k.webapp_button(loc, "watch.ui.btn.chats", "app", "/watch")],
        k.back(loc, "wt:hub"),
    )

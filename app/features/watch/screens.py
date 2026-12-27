"""Экраны «Наблюдения»: хаб, люди, карточка, сводка, пропавшие подарки, слова.

Правила вида: мало текста, по значку на строку, счётчики в скобках, ряды кнопок
чередуются, без «·»."""

import html
from datetime import UTC, datetime, timedelta

from app.features.menu import keyboards as k
from app.features.userbot.manager import manager
from app.features.watch import access, notices, queries
from app.platform.emoji import E
from app.platform.i18n import t
from app.platform.telegram.buttons import button, page_of, pager, zigzag
from db.models.user_locale import get_timezone_offset

PEOPLE_PAGE, CHANGES_PAGE, WORDS_PAGE = 6, 6, 6
HISTORY = 200


def _name(person: dict) -> str:
    return notices.display_name(person["state"] or {}, person["user_id"])


def _mention(person: dict) -> str:
    return notices.mention(person["state"] or {}, person["user_id"])


async def hub(owner_id: int, loc: str):
    people = await queries.people(owner_id)
    words = (await queries.keywords(owner_id))["words"]
    userbot = manager.client(owner_id) is not None
    text = t("watch.ui.hub", loc)
    if not await access.allowed(owner_id):
        text += "\n\n" + t("watch.ui.unavailable", loc)
    if not userbot:
        text += "\n\n" + t("watch.ui.no_userbot", loc)
    watching = any(not p["paused"] for p in people)
    label = t("watch.ui.btn.people", loc)
    people_button = button(
        f"{label} ({len(people)})" if people else label,
        "users",
        "success" if watching else "primary",
        callback_data="wt:l:0",
    )
    label = t("watch.ui.btn.words", loc)
    words_button = button(
        f"{label} ({len(words)})" if userbot and words else label,
        "note",
        ("success" if words else "primary") if userbot else "danger",
        callback_data="wt:kw:0",
    )
    return text, k.kb([people_button, words_button], k.back(loc, "m:fn"))


async def people_list(owner_id: int, loc: str, page: int = 0):
    people = await queries.people(owner_id)
    shown, page, pages = page_of(people, page, PEOPLE_PAGE)
    limit = await access.people_limit(owner_id)
    count = str(len(people))
    if limit is not None:
        count = t("watch.ui.of", loc, n=count, limit=limit)
    minutes = await access.interval(owner_id) // 60
    text = t("watch.ui.list", loc, count=count) + "\n" + _every(loc, minutes)
    offset = timedelta(minutes=await get_timezone_offset(owner_id))
    rows = []
    for person in shown:
        label, style = _name(person)[:32], "success"
        if person["paused"]:
            label, style = f"{label} ({t('watch.ui.paused_short', loc)})", "primary"
        elif person["error"]:
            style = "danger"
        elif person["checked_at"]:
            checked = datetime.fromtimestamp(person["checked_at"], UTC) + offset
            label = f"{label} ({checked:%H:%M})"
        data = f"wt:p:{person['user_id']}:{page}"
        rows.append([button(label, "user", style, callback_data=data)])
    return text, k.kb(
        *rows,
        pager(page, pages, "wt:l"),
        [
            *k.back(loc, "wt:hub"),
            k.btn(loc, "watch.ui.btn.add", "wt:add", "add", "success"),
        ],
    )


def _every(loc: str, minutes: int) -> str:
    if minutes == 1:
        return t("watch.ui.every_minute", loc)
    return t("watch.ui.every", loc, minutes=minutes)


async def card(owner_id: int, loc: str, user_id: int, page: int = 0):
    person = await queries.person(owner_id, user_id)
    if person is None:
        return await people_list(owner_id, loc, page)
    state = person["state"] or {}
    lines = [t("watch.ui.card", loc, who=_mention(person))]
    if person["paused"]:
        lines.append(t("watch.ui.on_pause", loc))
    if person["checked_at"]:
        lines.append(
            t("watch.ui.data_at", loc, when=notices.when(person["checked_at"], "t"))
        )
    else:
        lines.append(t("watch.ui.never", loc))
    if person["error"] and "chat not found" in person["error"]:
        lines.append(t("watch.ui.hidden_from_bot", loc))
    elif person["error"]:
        error = html.escape(person["error"])
        lines.append(t("watch.ui.error", loc, error=error))
    if person["missed"]:
        parts = ", ".join(
            t(f"watch.ui.part.{p}", loc) for p in person["missed"].split(",")
        )
        lines.append(t("watch.ui.missed", loc, parts=parts))
    facts = []
    if state.get("bio"):
        facts.append(t("watch.ui.bio", loc, bio=html.escape(state["bio"])))
    if state.get("birthday"):
        facts.append(t("watch.ui.birthday", loc, date=html.escape(state["birthday"])))
    if channel := state.get("channel"):
        name = html.escape(channel.get("title") or channel.get("username") or "?")
        if channel.get("username"):
            name = f'<a href="https://t.me/{channel["username"]}">{name}</a>'
        facts.append(t("watch.ui.channel", loc, name=name))
    for key, total in (
        ("gift_count", "gift_total"),
        ("music_count", "music_total"),
        ("photo_count", "photo_total"),
    ):
        if total in state:
            facts.append(t(f"watch.ui.{key}", loc, n=state[total]))
    if facts:
        lines += ["", *facts]

    ids = f"{user_id}:{page}"
    changes = await queries.changes(owner_id, user_id, limit=HISTORY)
    total, lost = len(_entries(changes)), len(_lost(changes))
    rows = [
        [
            _counted(loc, "watch.ui.btn.summary", total, f"wt:s:{ids}:0", "stats"),
            _counted(loc, "watch.ui.btn.lost", lost, f"wt:lg:{ids}:0", "gift"),
        ]
    ]
    pause = button(
        t("watch.ui.btn.resume" if person["paused"] else "watch.ui.btn.pause", loc),
        "resume" if person["paused"] else "stop",
        "success" if person["paused"] else "primary",
        callback_data=f"wt:pa:{ids}",
    )
    remove = k.btn(loc, "watch.ui.btn.remove", f"wt:del:{ids}", "trash", "danger")
    if not person["paused"]:
        rows.append(
            [k.btn(loc, "watch.ui.btn.check", f"wt:c:{ids}", "refresh", "primary")]
        )
    rows.append([pause, remove])
    if manager.client(owner_id) is not None:
        on = person["stories"]
        rows.append(
            [
                k.btn(
                    loc,
                    "watch.ui.btn.stories_on" if on else "watch.ui.btn.stories_off",
                    f"wt:st:{ids}",
                    "film",
                    "success" if on else None,
                )
            ]
        )
    return "\n".join(lines), k.kb(*rows, k.back(loc, f"wt:l:{page}"))


def _counted(loc: str, key: str, count: int, data: str, icon: str):
    label = t(key, loc)
    return button(f"{label} ({count})" if count else label, icon, callback_data=data)


def _entries(changes: list) -> list[tuple[dict, int, object]]:
    """Строки сводки: подарки по одному, прочее — по изменению."""
    out = []
    for change in changes:
        if change["field"].startswith("gift_"):
            items = change["new"] or change["old"]
            out += [(change, index, item) for index, item in enumerate(items)]
        else:
            out.append((change, 0, None))
    return out


def _saved(item: dict) -> bool:
    """У записей до задачи 52 есть только название и тип: показать нечего."""
    return "media" in item or "from" in item


def _lost(changes: list) -> list[tuple[dict, int]]:
    """Пропавшие из профиля подарки, свежие первыми: в профиле их уже не увидеть."""
    return [
        (change, index)
        for change, index, item in _entries(changes)
        if change["field"] == "gift_removed" and _saved(item)
    ]


def _short(change: dict, item, loc: str) -> str:
    field = {"photo": "photo_main"}.get(change["field"], change["field"])
    if item is not None and field == "gift_added":
        field = f"gift_{item.get('origin', 'new')}"
    return t(f"watch.short.{field}", loc)


def _event(loc: str, offset, change, index, item, page, back_page, user_id):
    """Кнопка события: время слева, значок — сам подарок."""
    at = datetime.fromtimestamp(change["ts"], UTC) + offset
    data = f"wt:e:{user_id}:{back_page}:{page}:{change['id']}:{index}"
    icon = "gift" if item is not None else "info"
    row = button(f"{at:%d.%m %H:%M} {_short(change, item, loc)}", icon,
                 callback_data=data)  # fmt: skip
    emoji_id = item is not None and notices.gift_emoji_id(item)
    return (
        row.model_copy(update={"icon_custom_emoji_id": emoji_id}) if emoji_id else row
    )


async def summary(owner_id: int, loc: str, user_id: int, back_page: int, page: int = 0):
    person = await queries.person(owner_id, user_id)
    if person is None:
        return await people_list(owner_id, loc, back_page)
    entries = _entries(await queries.changes(owner_id, user_id, limit=HISTORY))
    shown, page, pages = page_of(entries, page, CHANGES_PAGE)
    text = t("watch.ui.summary", loc, n=len(entries))
    text += f"\n{E.user.html} {_mention(person)}"
    if not entries:
        text += "\n\n" + t("watch.ui.no_changes", loc)
    offset = timedelta(minutes=await get_timezone_offset(owner_id))
    rows = [[_event(loc, offset, *entry, page, back_page, user_id)] for entry in shown]
    return text, k.kb(
        *rows,
        pager(page, pages, f"wt:s:{user_id}:{back_page}"),
        k.back(loc, f"wt:p:{user_id}:{back_page}"),
    )


async def entry(owner_id: int, loc: str, change_id: int, index: int):
    """Запись истории для показа: (кто, запись) или None. `LookupError` — от записи
    сохранилось только название."""
    change = await queries.change(owner_id, change_id)
    if change is None:
        return None
    person = await queries.person(owner_id, change["user_id"])
    if person is None:
        return None
    if change["field"].startswith("gift_"):
        items = change["new"] or change["old"]
        if not _saved(items[min(index, len(items) - 1)]):
            raise LookupError(change_id)
    return _mention(person), change


async def lost_gift(owner_id: int, loc: str, user_id: int, back_page: int, page: int):
    """(кто, запись, номер подарка в ней, клавиатура) или None."""
    person = await queries.person(owner_id, user_id)
    lost = _lost(await queries.changes(owner_id, user_id, limit=HISTORY))
    if person is None or not lost:
        return None
    shown, page, pages = page_of(lost, page, 1)
    markup = k.kb(
        pager(page, pages, f"wt:lg:{user_id}:{back_page}"),
        k.back(loc, f"wt:p:{user_id}:{back_page}"),
    )
    return _mention(person), *shown[0], markup


async def confirm_remove(owner_id: int, loc: str, user_id: int, page: int):
    person = await queries.person(owner_id, user_id)
    if person is None:
        return await people_list(owner_id, loc, page)
    data = f"wt:delok:{user_id}:{page}"
    return t("watch.ui.remove_confirm", loc, who=_mention(person)), k.kb(
        [k.btn(loc, "watch.ui.btn.remove_yes", data, "trash", "danger")],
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
        text += "\n\n" + t("watch.ui.no_userbot", loc)
    buttons = [
        button(word[:40], "trash", callback_data=f"wt:kd:{index}:{page}")
        for index, word in shown
    ]
    return text, k.kb(
        *zigzag(buttons),
        pager(page, pages, "wt:kw"),
        [k.btn(loc, f"watch.ui.btn.mode_{config['mode']}", "wt:km", "chats")],
        [k.webapp_button(loc, "watch.ui.btn.chats", "app", "/watch")],
        [
            *k.back(loc, "wt:hub"),
            k.btn(loc, "watch.ui.btn.word_add", "wt:ka", "add", "success"),
        ],
    )

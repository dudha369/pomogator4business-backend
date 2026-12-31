"""Экраны «Наблюдения»: хаб, люди, карточка, сводка, пропавшие подарки, слова.

Правила вида: мало текста, по значку на строку, счётчики в скобках, ряды кнопок
чередуются, без «·»."""

import html
import time
from datetime import UTC, datetime, timedelta

from app.features.menu import keyboards as k
from app.features.userbot.manager import manager
from app.features.watch import access, notices, queries
from app.platform.i18n import t
from app.platform.telegram.buttons import button, page_of, pager, zigzag
from db.models.user_locale import get_timezone_offset

PEOPLE_PAGE, CHANGES_PAGE, WORDS_PAGE = 6, 6, 6
HISTORY = 200


def _name(person: dict, loc: str) -> str:
    return notices.display_name(person["state"] or {}, person["user_id"], loc)


def _mention(person: dict, loc: str) -> str:
    return notices.mention(person["state"] or {}, person["user_id"], loc)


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
        label, style = _name(person, loc)[:32], "success"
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
            k.btn(loc, "watch.ui.btn.add", "wt:add", "add"),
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
    lines = [t("watch.ui.card", loc, who=_mention(person, loc))]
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
    entries = _entries(await queries.changes(owner_id, user_id, limit=HISTORY))

    def section(category: str, icon: str):
        count = sum(1 for e in entries if _matches(e[0], category))
        label = t(f"watch.ui.cat.{category}", loc)
        data = f"wt:s:{ids}:0:{CATEGORIES.index(category)}"
        return button(f"{label} ({count})", icon, callback_data=data)

    paused = person["paused"]
    refresh = []
    if not paused:
        refresh.append(k.btn(loc, "watch.ui.btn.check", f"wt:c:{ids}", "refresh"))
    if manager.client(owner_id) is not None:
        on = person["stories"]
        refresh.append(
            k.btn(
                loc,
                "watch.ui.btn.stories_on" if on else "watch.ui.btn.stories_off",
                f"wt:st:{ids}",
                "film",
                "success" if on else None,
            )
        )
    pause = button(
        t("watch.ui.btn.resume" if paused else "watch.ui.btn.pause", loc),
        "resume" if paused else "stop",
        "success" if paused else "primary",
        callback_data=f"wt:pa:{ids}",
    )
    remove = k.btn(loc, "watch.ui.btn.remove", f"wt:del:{ids}", "trash", "danger")
    rows = [
        [section("gifts", "gift"), section("photo", "camera")],
        [section("all", "stats")],
        [section("profile", "user"), section("music", "music")],
        *([refresh] if refresh else []),
        [pause, remove],
    ]
    return "\n".join(lines), k.kb(*rows, k.back(loc, f"wt:l:{page}"))


# порядок задаёт номер категории в callback: новые только в конец
CATEGORIES = ("all", "gifts", "photo", "profile", "music")


def _matches(change: dict, category: str) -> bool:
    field = change["field"]
    if category == "all":
        return True
    groups = {"gifts": ("gift_", "collections"), "photo": "photo", "music": "music_"}
    if category == "profile":
        return not field.startswith(("gift_", "collections", "photo", "music_"))
    return field.startswith(groups[category])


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


# значок кнопки события по полю (подарки берут свой эмодзи)
_ICONS = {
    "name": "user",
    "username": "users",
    "bio": "info",
    "birthday": "birthday",
    "channel": "ads",
    "collections": "gift",
    "name_color": "mask",
    "profile_color": "mask",
    "name_emoji": "smile",
    "profile_emoji": "smile",
}
DAY = 86400


def _field(change: dict, item) -> str:
    field = {"photo": "photo_main"}.get(change["field"], change["field"])
    if item is not None and field == "gift_added":
        return f"gift_{item.get('origin', 'new')}"
    return field


def _icon(field: str) -> str:
    if field.startswith("gift_"):
        return "gift"
    if field.startswith("photo"):
        return "camera"
    if field.startswith("music"):
        return "music"
    return _ICONS.get(field, "info")


def _stamp(ts: int, offset, now: float) -> str:
    """За последние сутки — время, раньше — дата."""
    at = datetime.fromtimestamp(ts, UTC) + offset
    return f"{at:%H:%M}" if now - ts < DAY else f"{at:%d.%m}"


def _event(loc: str, offset, change, index, item, page, back_page, user_id, cat):
    """Кнопка события: «когда | что», значок — сам подарок."""
    field = _field(change, item)
    data = f"wt:e:{user_id}:{back_page}:{page}:{change['id']}:{index}:{cat}"
    label = f"{_stamp(change['ts'], offset, time.time())} | "
    row = button(label + t(f"watch.short.{field}", loc), _icon(field),
                 callback_data=data)  # fmt: skip
    emoji_id = item is not None and notices.gift_emoji_id(item)
    return (
        row.model_copy(update={"icon_custom_emoji_id": emoji_id}) if emoji_id else row
    )


async def summary(
    owner_id: int,
    loc: str,
    user_id: int,
    back_page: int,
    page: int = 0,
    cat: int = 0,
):
    person = await queries.person(owner_id, user_id)
    if person is None:
        return await people_list(owner_id, loc, back_page)
    category = CATEGORIES[cat]
    changes = await queries.changes(owner_id, user_id, limit=HISTORY)
    entries = [e for e in _entries(changes) if _matches(e[0], category)]
    shown, page, pages = page_of(entries, page, CHANGES_PAGE)
    text = t("watch.ui.summary", loc, title=t(f"watch.ui.cat.{category}", loc),
             n=len(entries))  # fmt: skip
    text += "\n" + notices.profile_line(_mention(person, loc), loc)
    offset = timedelta(minutes=await get_timezone_offset(owner_id))
    rows = [
        [_event(loc, offset, *entry, page, back_page, user_id, cat)] for entry in shown
    ]
    if not entries:  # кнопка-заглушка вместо строки в тексте
        rows = [[k.btn(loc, "watch.ui.no_changes", "wt:noop", "info")]]
    pages_row = [
        b.model_copy(update={"callback_data": f"{b.callback_data}:{cat}"})
        for b in pager(page, pages, f"wt:s:{user_id}:{back_page}")
    ]
    return text, k.kb(*rows, pages_row, k.back(loc, f"wt:p:{user_id}:{back_page}"))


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
    return _mention(person, loc), change


async def confirm_remove(owner_id: int, loc: str, user_id: int, page: int):
    person = await queries.person(owner_id, user_id)
    if person is None:
        return await people_list(owner_id, loc, page)
    data = f"wt:delok:{user_id}:{page}"
    return t("watch.ui.remove_confirm", loc, who=_mention(person, loc)), k.kb(
        [
            k.btn(loc, "menu.btn.cancel", f"wt:p:{user_id}:{page}", "cancel"),
            k.btn(loc, "watch.ui.btn.remove_yes", data, "trash", "danger"),
        ]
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

"""Сообщение Telethon -> словарь-снимок (тот же формат, что у `history.adapter.build_snapshot`).

Часть адаптера Telethon: знает имена его классов, но сам библиотеку не импортирует
(работает с атрибутами и именами типов), поэтому тестируется на простых подменах.

`file_id` у юзербота пустой: он привязан к боту. Байты файла юзербот скачивает отдельно
(часть 2), а бот отправляет их заново."""

from app.features.userbot.ub_types import UbChat, UbStory
from app.features.watch.snapshot import put

_ENTITY_TYPES = {
    "MessageEntityBold": "bold",
    "MessageEntityItalic": "italic",
    "MessageEntityUnderline": "underline",
    "MessageEntityStrike": "strikethrough",
    "MessageEntitySpoiler": "spoiler",
    "MessageEntityCode": "code",
    "MessageEntityPre": "pre",
    "MessageEntityUrl": "url",
    "MessageEntityTextUrl": "text_link",
    "MessageEntityMention": "mention",
    "MessageEntityMentionName": "text_mention",
    "MessageEntityHashtag": "hashtag",
    "MessageEntityCashtag": "cashtag",
    "MessageEntityBotCommand": "bot_command",
    "MessageEntityEmail": "email",
    "MessageEntityPhone": "phone_number",
    "MessageEntityBlockquote": "blockquote",
    "MessageEntityCustomEmoji": "custom_emoji",
}


def entities(message) -> list[dict] | None:
    """Сущности в формате Bot API. offset/length у Telegram и так в UTF-16."""
    out = []
    for ent in getattr(message, "entities", None) or []:
        kind = _ENTITY_TYPES.get(type(ent).__name__)
        if kind is None:
            continue
        item = {"type": kind, "offset": ent.offset, "length": ent.length}
        if kind == "blockquote" and getattr(ent, "collapsed", False):
            item["type"] = "expandable_blockquote"
        if kind == "text_link":
            item["url"] = ent.url
        elif kind == "pre":
            item["language"] = getattr(ent, "language", "") or None
        elif kind == "text_mention":
            item["user"] = {"id": ent.user_id}
        elif kind == "custom_emoji":
            item["custom_emoji_id"] = str(ent.document_id)
        out.append({k: v for k, v in item.items() if v is not None})
    return out or None


# (атрибут Message Telethon, kind); порядок важен: у голосового и видеокружка есть document
_FILE_KINDS = (
    ("photo", "photo"),
    ("sticker", "sticker"),
    ("voice", "voice"),
    ("video_note", "video_note"),
    ("gif", "animation"),
    ("video", "video"),
    ("audio", "audio"),
    ("document", "document"),
)
_PAYLOAD_KINDS = ("contact", "poll", "dice")


def _file_payload(message) -> dict | None:
    f = getattr(message, "file", None)
    payload = {
        "duration": getattr(f, "duration", None),
        "width": getattr(f, "width", None),
        "height": getattr(f, "height", None),
        "title": getattr(f, "title", None),
        "performer": getattr(f, "performer", None),
    }
    return {k: v for k, v in payload.items() if v not in (None, "")} or None


def _geo(message) -> dict | None:
    geo = getattr(message, "geo", None)
    if geo is None:
        return None
    return {"latitude": geo.lat, "longitude": geo.long}


def build_snapshot(message) -> dict | None:
    """None — в сообщении нечего хранить (служебное)."""
    text = getattr(message, "message", None) or None
    f = getattr(message, "file", None)
    snap = {
        "kind": None,
        "text": text,
        "entities": entities(message) if text else None,
        "show_caption_above": bool(getattr(message, "invert_media", False)),
        "has_spoiler": False,
        "file_id": None,
        "file_unique_id": None,
        "file_size": getattr(f, "size", None),
        "media_mime": getattr(f, "mime_type", None),
        "media_name": getattr(f, "name", None),
        "payload": None,
        "forward": None,
        "raw_json": None,
        "bot_id": None,
        "media_group_id": (
            str(message.grouped_id) if getattr(message, "grouped_id", None) else None
        ),
    }
    for attr, kind in _FILE_KINDS:
        if getattr(message, attr, None):
            snap.update(kind=kind, payload=_file_payload(message))
            return snap
    if getattr(message, "venue", None):
        snap.update(kind="venue", payload=_geo(message))
        return snap
    if _geo(message):
        snap.update(kind="location", payload=_geo(message))
        return snap
    for kind in _PAYLOAD_KINDS:
        if getattr(message, kind, None):
            snap["kind"] = kind  # подробности (опрос, контакт) — часть 2
            return snap
    if getattr(message, "media", None):
        snap["kind"] = "other"
        return snap
    if text is not None:
        snap["kind"] = "text"
        return snap
    return None


def message_ts(message) -> int:
    return int(message.date.timestamp())


def chat_kind(chat) -> str:
    """Вид чата по типу объекта Telethon (User / Chat / Channel)."""
    name = type(chat).__name__
    if name == "User":
        return "private"
    if name == "Channel":
        return "supergroup" if getattr(chat, "megagroup", False) else "channel"
    return "group"


def display_name(entity) -> str | None:
    """Название чата или имя человека."""
    title = getattr(entity, "title", None)
    if title:
        return title
    parts = [getattr(entity, "first_name", None), getattr(entity, "last_name", None)]
    return " ".join(p for p in parts if p) or None


def person_name(entity) -> str | None:
    """Имя или None для контакта: там подпись владельца, а не имя человека."""
    return None if getattr(entity, "contact", False) else display_name(entity)


def ub_message(message, chat, sender, download=None):
    """Сообщение Telethon -> `UbMessage` (None, если хранить нечего)."""
    from app.features.userbot.ub_types import UbMessage

    snap = build_snapshot(message)
    if snap is None:
        return None
    media = getattr(message, "media", None)
    inner = getattr(media, "document", None) or getattr(media, "photo", None)
    if getattr(inner, "id", None) is not None:
        # без него «замену файла при правке» не заметить (у юзербота нет file_unique_id)
        snap["file_unique_id"] = str(inner.id)
    ub_chat = UbChat(
        id=message.chat_id,
        kind=chat_kind(chat),
        title=person_name(chat),
        username=getattr(chat, "username", None),
    )
    return UbMessage(
        chat=ub_chat,
        message_id=message.id,
        ts=message_ts(message),
        is_out=bool(getattr(message, "out", False)),
        snapshot=snap,
        sender_id=getattr(sender, "id", None),
        sender_name=person_name(sender) if sender is not None else None,
        sender_username=getattr(sender, "username", None),
        download=download,
    )


# --- наблюдение за профилем --------------------------------------------------------


def ub_chat(chat_id: int, entity) -> UbChat:
    return UbChat(
        id=chat_id,
        kind=chat_kind(entity),
        title=display_name(entity),
        username=getattr(entity, "username", None),
    )


def profile(full, user_id: int) -> dict:
    user = next(u for u in full.users if u.id == user_id)
    info = full.full_user
    born = info.birthday
    channel = next((c for c in full.chats if c.id == info.personal_channel_id), None)
    name_color, profile_color = user.color, user.profile_color
    username = user.username or next(
        (u.username for u in user.usernames or [] if u.active), None
    )
    return {
        "source": "userbot",
        "contact": bool(getattr(user, "contact", False)),
        "name": " ".join(filter(None, (user.first_name, user.last_name))),
        "username": username,
        "bio": info.about or None,
        "birthday": f"{born.day:02}.{born.month:02}"
        + (f".{born.year}" if born.year else "")
        if born
        else None,
        "channel": {"title": channel.title, "username": channel.username}
        if channel
        else None,
        "photo": str(user.photo.photo_id)
        if getattr(user.photo, "photo_id", None)
        else None,
        "name_color": getattr(name_color, "color", None),
        "name_emoji": _emoji(name_color),
        "profile_color": getattr(profile_color, "color", None),
        "profile_emoji": _emoji(profile_color),
    }


def _emoji(color) -> str | None:
    found = getattr(color, "background_emoji_id", None)
    return str(found) if found else None


def _sender(result, peer) -> dict | None:
    user_id = getattr(peer, "user_id", None)
    user = next(
        (u for u in getattr(result, "users", None) or [] if u.id == user_id), None
    )
    if user is None:
        return None
    name = " ".join(filter(None, (user.first_name, user.last_name)))
    contact = bool(getattr(user, "contact", False))
    return {"id": user.id, "name": name, "username": user.username, "contact": contact}


def _attribute(gift, kind: str) -> str | None:
    return next(
        (
            a.name
            for a in getattr(gift, "attributes", None) or []
            if type(a).__name__ == kind
        ),
        None,
    )


def _stamp(saved) -> int | None:
    date = getattr(saved, "date", None)
    return int(date.timestamp()) if date else None


def _doc_sticker(document) -> dict:
    """Ссылка на стикер: `file_id` для нашего бота добирает `watch.gift_media`."""
    attributes = getattr(document, "attributes", None) or []
    alt = next((a.alt for a in attributes if getattr(a, "alt", None)), "🎁")
    return {"doc": str(document.id), "emoji": alt}


def _colors(source, *names) -> dict | None:
    return {n: getattr(source, n) for n in names} if source else None


def _regular_media(gift) -> dict:
    data = {"star_count": gift.stars, "sticker": _doc_sticker(gift.sticker)}
    background = getattr(gift, "background", None)
    if colors := _colors(background, "center_color", "edge_color", "text_color"):
        data["background"] = colors
    return {"gift": data}


def _unique_media(gift) -> dict | None:
    parts = {type(a).__name__: a for a in getattr(gift, "attributes", None) or []}
    model = parts.get("StarGiftAttributeModel")
    backdrop = parts.get("StarGiftAttributeBackdrop")
    if not model or not backdrop:
        return None
    pattern = parts.get("StarGiftAttributePattern")
    colors = _colors(backdrop, "center_color", "edge_color", "text_color")
    data = {
        "base_name": gift.title,
        "name": gift.slug,
        "number": gift.num,
        "model": {
            "name": model.name,
            "rarity_per_mille": getattr(model.rarity, "permille", None),
            "sticker": _doc_sticker(model.document),
        },
        "backdrop": {
            "name": backdrop.name,
            "colors": {**colors, "symbol_color": backdrop.pattern_color},
        },
    }
    if pattern:
        data["symbol"] = {"sticker": _doc_sticker(pattern.document)}
    return {"gift": data}


def gifts(result, items: dict | None = None) -> dict:
    """`items` — накопленное с прошлых страниц."""
    items = {} if items is None else items
    for saved in result.gifts:
        gift = saved.gift
        sender = _sender(result, getattr(saved, "from_id", None))
        if type(gift).__name__ == "StarGiftUnique":
            put(
                items,
                gift.slug,
                {
                    "title": f"{gift.title} #{gift.num}",
                    "kind": "unique",
                    "from": sender,
                    "date": _stamp(saved),
                    "model": _attribute(gift, "StarGiftAttributeModel"),
                    "backdrop": _attribute(gift, "StarGiftAttributeBackdrop"),
                    "media": _unique_media(gift),
                },
            )
        else:
            media = _regular_media(gift)
            put(
                items,
                f"{gift.id}:{int(saved.date.timestamp())}",
                {
                    "title": gift.title or media["gift"]["sticker"]["emoji"],
                    "kind": "limited" if gift.limited else "regular",
                    "from": sender,
                    "date": _stamp(saved),
                    "text": getattr(getattr(saved, "message", None), "text", None),
                    "media": media,
                },
            )
    return {"gifts": items, "gift_total": result.count}


def collections(result) -> dict:
    found = getattr(result, "collections", None)
    if found is None:  # NotModified
        return {}
    return {"collections": {c.title: c.gifts_count for c in found}}


def music(result) -> dict:
    documents = getattr(result, "documents", None)
    if documents is None:
        return {}
    items = {}
    for document in documents:
        audio = next(
            (
                a
                for a in document.attributes
                if type(a).__name__ == "DocumentAttributeAudio"
            ),
            None,
        )
        title = " — ".join(
            filter(
                None, (getattr(audio, "performer", None), getattr(audio, "title", None))
            )
        )
        items[str(document.id)] = title or "?"
    return {"music": items, "music_total": result.count}


def story(item, download) -> UbStory:
    document = getattr(item.media, "document", None)
    return UbStory(
        id=item.id,
        video=document is not None,
        size=document.size if document else 0,
        caption=item.caption or None,
        protected=bool(item.noforwards),
        download=download,
    )

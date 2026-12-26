"""Уведомления владельцу: изменения профиля, истории, ключевые слова."""

import logging
from datetime import UTC, datetime

from aiogram import html
from aiogram.types import BufferedInputFile, InlineKeyboardMarkup, MessageEntity
from aiogram.utils.text_decorations import html_decoration

from app.features.gifts import present
from app.features.watch import keywords
from app.features.watch.bot_source import describe
from app.platform.emoji import E
from app.platform.i18n import t
from app.platform.telegram.buttons import button
from db.models.user_locale import get_locale

QUOTE = 200
MAX_MESSAGES = 10  # за одну проверку; остальное — в сводке

logger = logging.getLogger("bot.watch.notices")


def _who(user_id: int, state: dict) -> str:
    name = html.quote(state.get("name") or str(user_id))
    username = state.get("username")
    return (
        f'<a href="https://t.me/{username}">{name}</a>'
        if username
        else f"<b>{name}</b>"
    )


def _clip(value) -> str:
    text = str(value)
    return html.quote(text if len(text) <= QUOTE else text[: QUOTE - 1] + "…")


def _value(field: str, value, locale: str) -> str:
    if value in (None, "", {}, []):
        return t("watch.empty", locale)
    if field == "channel":
        return _clip(value.get("title") or value.get("username"))
    if field == "collections":
        return _clip(", ".join(f"{k} ({v})" for k, v in value.items()))
    return _clip(value)


def person_link(person: dict) -> str:
    name = html.quote(person.get("name") or str(person.get("id")))
    url = (
        f"https://t.me/{person['username']}"
        if person.get("username")
        else f"tg://user?id={person['id']}"
    )
    return f'<a href="{url}">{name}</a>'


def _gift_text(item: dict) -> str:
    """Подпись дарителя с исходным форматированием и эмодзи."""
    entities = [MessageEntity.model_validate(e) for e in item.get("entities") or []]
    return html_decoration.unparse(item["text"], entities)


def gift_line(item: dict, locale: str) -> str:
    """Название, тип, кто подарил, модель и фон, дата, подпись дарителя."""
    head = f"<b>{html.quote(item['title'])}</b> · " + t(
        f"watch.gift.kind.{item['kind']}", locale
    )
    if item.get("stars"):
        head += f" · {E.star.html} {item['stars']}"
    sender = item.get("from")
    lines = [head]
    if "from" in item:  # снимки до задачи 52 дарителя не хранили: не выдумываем
        lines.append(
            t("watch.gift.from", locale, name=person_link(sender))
            if sender
            else t("watch.gift.hidden", locale)
        )
    details = [
        t(f"watch.gift.{key}", locale, name=html.quote(item[key]))
        for key in ("model", "backdrop")
        if item.get(key)
    ]
    if details:
        lines.append(" · ".join(details))
    if item.get("date"):
        lines.append(t("watch.gift.date", locale, date=_date(item["date"])))
    if item.get("text"):
        lines.append(f"<blockquote>{_gift_text(item)}</blockquote>")
    return "\n".join(lines)


def _date(timestamp: int) -> str:
    fallback = datetime.fromtimestamp(timestamp, UTC).strftime("%d.%m.%Y")
    return f'<tg-time unix="{int(timestamp)}" format="d">{fallback}</tg-time>'


def _emoji(value) -> str:
    return f'<tg-emoji emoji-id="{int(value)}">⭐</tg-emoji>'


def change_text(change: dict, locale: str) -> str:
    """Тело уведомления об одном изменении (кроме подарков и музыки)."""
    field, old, new = change["field"], change["old"], change["new"]
    if field == "photo":
        return t("watch.photo.removed" if new is None else "watch.photo.new", locale)
    if field in ("name_emoji", "profile_emoji"):
        shown = [_emoji(v) if v else t("watch.empty", locale) for v in (old, new)]
    elif field in ("name_color", "profile_color"):
        shown = [
            t("watch.empty", locale) if v is None else t("watch.color", locale, n=v)
            for v in (old, new)
        ]
    elif field == "username":
        shown = [
            f"@{html.quote(v)}" if v else t("watch.empty", locale) for v in (old, new)
        ]
    elif field == "channel":
        shown = [_channel(v, locale) for v in (old, new)]
    else:
        shown = [_value(field, v, locale) for v in (old, new)]
    if field in ("bio", "collections"):
        shown = [f"<blockquote>{v}</blockquote>" for v in shown]
    return t("watch.was_now", locale, old=shown[0], new=shown[1])


def _channel(value: dict | None, locale: str) -> str:
    if not value:
        return t("watch.empty", locale)
    title = html.quote(value.get("title") or value.get("username") or "?")
    if value.get("username"):
        return f'<a href="https://t.me/{value["username"]}">{title}</a>'
    return title


def _markup(user_id: int, state: dict, locale: str) -> InlineKeyboardMarkup:
    row = [
        button(t("watch.btn.card", locale), "eye", callback_data=f"wt:open:{user_id}")
    ]
    if state.get("username"):
        url = f"https://t.me/{state['username']}"
        row.append(button(t("watch.btn.profile", locale), "user", url=url))
    return InlineKeyboardMarkup(inline_keyboard=[row])


def _head(field: str, who: str, locale: str) -> str:
    return f"{t(f'watch.n.{field}', locale)}\n{who}"


def _items(changes: list) -> list[tuple[dict, object, object]]:
    """Одно изменение на сообщение: каждый подарок и трек отдельно."""
    out = []
    for change in changes:
        field = change["field"]
        if field.startswith(("gift_", "music_")):
            values = change["new"] or change["old"]
            files = change.get("media") or []
            for index, value in enumerate(values):
                file_id = files[index] if index < len(files) else None
                out.append((change, value, file_id))
        else:
            out.append((change, None, None))
    return out


async def _send_one(bot, chat_id, locale, who, markup, change, value, file_id):
    field = change["field"]
    if field.startswith("gift_"):
        title = field
        if field == "gift_added":
            title = f"gift_{value.get('origin', 'new')}"
        caption = f"{_head(title, who, locale)}\n\n{gift_line(value, locale)}"
        if field == "gift_removed":
            caption += "\n\n" + t("watch.gift.removed_hint", locale)
        await present.send(bot, chat_id, value.get("media"), caption, markup)
        return
    head = _head(field, who, locale)
    if field.startswith("music_"):
        text = f"{head}\n\n<b>{html.quote(value)}</b>"
        if file_id:
            await bot.send_audio(
                chat_id=chat_id,
                audio=file_id,
                caption=text,
                parse_mode="html",
                reply_markup=markup,
            )
            return
    else:
        text = f"{head}\n\n{change_text(change, locale)}"
    if field == "photo" and (photo := change.get("media_new")):
        if previous := change.get("media_old"):
            await bot.send_photo(
                chat_id=chat_id,
                photo=previous,
                caption=_head("photo_old", who, locale),
                parse_mode="html",
            )
        await bot.send_photo(
            chat_id=chat_id,
            photo=photo,
            caption=text,
            parse_mode="html",
            reply_markup=markup,
        )
        return
    await bot.send_message(
        chat_id=chat_id, text=text, parse_mode="html", reply_markup=markup
    )


async def send_changes(bot, owner_id: int, user_id: int, state: dict, changes: list):
    locale = await get_locale(owner_id)
    who = _who(user_id, state)
    markup = _markup(user_id, state, locale)
    items = _items(changes)
    for change, value, file_id in items[:MAX_MESSAGES]:
        try:
            await _send_one(bot, owner_id, locale, who, markup, change, value, file_id)
        except Exception as exc:  # одно неудачное не съедает остальные
            logger.warning(
                "Изменение %s не отправлено (%s)", change["field"], describe(exc)
            )
    if len(items) > MAX_MESSAGES:
        await bot.send_message(
            chat_id=owner_id,
            text=t("watch.more", locale, who=who, n=len(items) - MAX_MESSAGES),
            parse_mode="html",
            reply_markup=markup,
        )


async def send_story(bot, owner_id: int, user_id: int, state: dict, story, data):
    """`data` None — файл не скачан (запрет пересылки, размер, сбой)."""
    locale = await get_locale(owner_id)
    text = t("watch.story", locale, who=_who(user_id, state))
    if story.protected:
        text += "\n" + t("watch.story_protected", locale)
    if story.caption:
        text += f"\n<blockquote>{_clip(story.caption)}</blockquote>"
    markup = _markup(user_id, state, locale)
    if data is None:
        await bot.send_message(
            chat_id=owner_id, text=text, parse_mode="html", reply_markup=markup
        )
    elif story.video:
        media = BufferedInputFile(data, filename="story.mp4")
        await bot.send_video(
            chat_id=owner_id,
            video=media,
            caption=text,
            parse_mode="html",
            reply_markup=markup,
        )
    else:
        media = BufferedInputFile(data, filename="story.jpg")
        await bot.send_photo(
            chat_id=owner_id,
            photo=media,
            caption=text,
            parse_mode="html",
            reply_markup=markup,
        )


def message_url(chat_id: int, username: str | None, message_id: int) -> str | None:
    """Ссылка есть только у каналов и супергрупп."""
    if username:
        return f"https://t.me/{username}/{message_id}"
    peer = str(chat_id)
    return (
        f"https://t.me/c/{peer[4:]}/{message_id}" if peer.startswith("-100") else None
    )


async def send_keyword(bot, owner_id: int, chat, message_id: int, text: str, word: str):
    keywords.titles[chat.id] = (chat.title or str(chat.id))[:256]
    locale = await get_locale(owner_id)
    body = t(
        "watch.keyword",
        locale,
        word=html.quote(word),
        chat=html.quote(chat.title or str(chat.id)),
    )
    rows = []
    if url := message_url(chat.id, chat.username, message_id):
        rows.append([button(t("watch.btn.open", locale), "app", url=url)])
    rows.append(
        [
            button(
                t("watch.btn.mute_chat", locale),
                "mute",
                callback_data=f"wt:kx:{chat.id}",
            )
        ]
    )
    await bot.send_message(
        chat_id=owner_id,
        text=f"{body}\n<blockquote>{_clip(text)}</blockquote>",
        parse_mode="html",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
    )

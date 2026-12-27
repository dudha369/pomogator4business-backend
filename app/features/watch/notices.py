"""Уведомления владельцу: изменения профиля, истории, ключевые слова."""

import logging
import re
import time
import unicodedata
from datetime import UTC, datetime

from aiogram import html
from aiogram.types import (
    BufferedInputFile,
    InlineKeyboardMarkup,
    InputMediaAudio,
    InputMediaPhoto,
    InputRichBlockAudio,
    InputRichBlockPhoto,
    InputRichMessage,
    MessageEntity,
)
from aiogram.utils.text_decorations import html_decoration

from app.features.archive.render.rich import paragraphs, spacer_block
from app.features.gifts import present
from app.features.watch import keywords
from app.features.watch.bot_source import describe
from app.platform.emoji import E
from app.platform.i18n import t
from app.platform.telegram.buttons import button
from app.platform.telegram.mentions import format_mention
from db.models.user_locale import get_locale

MAX_MESSAGES = 10  # за одну проверку; остальное — в сводке
MAX_TRACKS = 20
LATE = 600
_GIFT_WORD = re.compile(r"(подарок|подарунок|gift)", re.IGNORECASE)

logger = logging.getLogger("bot.watch.notices")

# символы, которые Telegram принимает в имени, но на экране они пустые
_BLANK = set("\u2800\u3164\uffa0\u115f\u1160")


def display_name(state: dict, user_id: int) -> str:
    """Имя из одних невидимых символов заменяем на @username или id."""
    name = state.get("name") or ""
    if any(unicodedata.category(c)[0] in "LNPS" and c not in _BLANK for c in name):
        return name
    return f"@{state['username']}" if state.get("username") else str(user_id)


def mention(state: dict, user_id: int) -> str:
    return format_mention(display_name(state, user_id), state.get("username"), user_id)


def _value(field: str, value, locale: str) -> str:
    if value in (None, "", {}, []):
        return t("watch.empty", locale)
    if field == "collections":
        return html.quote(", ".join(f"{k} ({v})" for k, v in value.items()))
    return html.quote(str(value))


def when(timestamp: int, fmt: str = "d") -> str:
    """`tg-time`: клиент сам показывает в поясе читающего; `r` — «5 минут назад»."""
    fallback = datetime.fromtimestamp(timestamp, UTC).strftime("%d.%m.%Y")
    return f'<tg-time unix="{int(timestamp)}" format="{fmt}">{fallback}</tg-time>'


def gift_emoji_id(item: dict) -> str | None:
    """Премиум-эмодзи самого подарка, если он у него есть."""
    gift = (item.get("media") or {}).get("gift") or {}
    sticker = gift.get("sticker") or (gift.get("model") or {}).get("sticker") or {}
    return sticker.get("custom_emoji_id")


def gift_icon(item: dict) -> str:
    """Эмодзи самого подарка: премиум, если он у подарка есть (NFT и временные тоже)."""
    gift = (item.get("media") or {}).get("gift") or {}
    sticker = gift.get("sticker") or (gift.get("model") or {}).get("sticker") or {}
    char = sticker.get("emoji") or ("🎁" if item["kind"] == "unique" else item["title"])
    if emoji_id := sticker.get("custom_emoji_id"):
        return f'<tg-emoji emoji-id="{emoji_id}">{html.quote(char)}</tg-emoji>'
    return E.gift.html if char == "🎁" else html.quote(char)


def profile_line(who: str, locale: str) -> str:
    return t("watch.profile", locale, who=who)


def nft_url(item: dict) -> str | None:
    """Ссылка на коллекционный подарок: по ней Telegram сам рисует его превью."""
    gift = (item.get("media") or {}).get("gift") or {}
    name = gift.get("name")
    return f"https://t.me/nft/{name}" if item["kind"] == "unique" and name else None


def gift_head(title: str, who: str, item: dict, locale: str) -> str:
    """Что случилось, чей профиль и когда заметили."""
    heading = t(f"watch.n.{title}", locale)
    if url := nft_url(item):
        heading = _GIFT_WORD.sub(rf'<a href="{url}">\1</a>', heading, count=1)
    lines = [heading, profile_line(who, locale)]
    date, seen = item.get("date"), item.get("seen_at")
    if seen and title == "gift_removed":
        lines.append(t("watch.gift.gone_at", locale, date=when(seen, "dt")))
    elif seen and date and seen - date > LATE:  # заметили сильно позже подарка
        lines.append(t("watch.gift.seen_at", locale, date=when(seen, "dt")))
    return "\n".join(lines)


def gift_sender(item: dict) -> str | None:
    """Только имя-ссылка. Анонимный и неизвестный даритель строки не получают."""
    sender = item.get("from")
    if not sender:
        return None
    return format_mention(sender.get("name"), sender.get("username"), sender["id"])


def gift_date(item: dict, locale: str) -> str | None:
    if not item.get("date"):
        return None
    return t("watch.gift.date", locale, date=when(item["date"]))


def gift_quote(item: dict) -> str | None:
    """Подпись дарителя с исходным форматированием и эмодзи."""
    if not item.get("text"):
        return None
    entities = [MessageEntity.model_validate(e) for e in item.get("entities") or []]
    return html_decoration.unparse(item["text"], entities)


async def send_gift(bot, chat_id, locale, title, who, item, markup) -> None:
    head = gift_head(title, who, item, locale)
    sender, date = gift_sender(item), gift_date(item, locale)
    await present.send_rich(
        bot,
        chat_id,
        item.get("media"),
        head,
        gift_quote(item),
        markup,
        placeholder=f"{gift_icon(item)} {t('watch.gift.drawing', locale)}",
        above=sender,
        below=date,
    )


def _emoji(value) -> str:
    return f'<tg-emoji emoji-id="{int(value)}">⭐</tg-emoji>'


def change_text(change: dict, locale: str) -> str:
    """Тело уведомления о смене простого поля: «Было» и «Стало», как в архиве."""
    field, old, new = change["field"], change["old"], change["new"]
    if field == "music_order":
        return "\n".join(f"{n}. {html.quote(x)}" for n, x in enumerate(new, 1))
    return "\n".join(
        _side(field, key, value, locale) for key, value in (("was", old), ("now", new))
    )


def _side(field: str, key: str, value, locale: str) -> str:
    label = t(f"watch.{key}", locale)
    if value in (None, "", {}, []):  # курсивом: видно, что это не текст из профиля
        return f"{label} <i>{t('watch.empty', locale)}</i>"
    if field in ("bio", "collections"):
        return f"{label}\n<blockquote>{_value(field, value, locale)}</blockquote>"
    if field in ("name_emoji", "profile_emoji"):
        shown = _emoji(value)
    elif field in ("name_color", "profile_color"):
        shown = f"<code>{t('watch.color', locale, n=value)}</code>"
    elif field == "username":
        shown = f"<code>@{html.quote(value)}</code>"
    elif field == "channel":
        shown = _channel(value, locale)
    else:
        shown = f"<code>{_value(field, value, locale)}</code>"
    return f"{label} {shown}"


def _channel(value: dict | None, locale: str) -> str:
    if not value:
        return t("watch.empty", locale)
    title = html.quote(value.get("title") or value.get("username") or "?")
    if value.get("username"):
        return f'<a href="https://t.me/{value["username"]}">{title}</a>'
    return title


def notice_markup(user_id: int, locale: str, paused: bool = False):
    """Под уведомлением: пауза (или возобновить) и «не следить»."""
    pause = button(
        t("watch.ui.btn.resume" if paused else "watch.ui.btn.pause", locale),
        "resume" if paused else "stop",
        "success" if paused else "primary",
        callback_data=f"wt:np:{user_id}:{int(not paused)}",
    )
    drop = button(
        t("watch.btn.unwatch", locale),
        "trash",
        "danger",
        callback_data=f"wt:nd:{user_id}",
    )
    return InlineKeyboardMarkup(inline_keyboard=[[pause, drop]])


def _head(field: str, who: str, locale: str) -> str:
    return f"{t(f'watch.n.{field}', locale)}\n{profile_line(who, locale)}"


# поля, где каждый элемент — отдельное сообщение
_PER_ITEM = ("gift_", "music_added", "music_removed", "photo_")


def _items(changes: list) -> list[tuple[dict, object, object]]:
    out = []
    for change in changes:
        if change["field"].startswith(_PER_ITEM):
            values = change["new"] or change["old"]
            files = change.get("media") or []
            for index, value in enumerate(values):
                file_id = files[index] if index < len(files) else None
                out.append((change, value, file_id))
        else:
            out.append((change, None, None))
    return out


async def _rich(bot, chat_id, head: str, media: list, markup) -> bool:
    """Заголовок, отступ и вложения одним Rich-сообщением. False — не вышло."""
    try:
        await bot.send_rich_message(
            chat_id=chat_id,
            rich_message=InputRichMessage(
                blocks=[*paragraphs(head), spacer_block(), *media],
                skip_entity_detection=True,
            ),
            reply_markup=markup,
        )
    except Exception as exc:
        logger.warning("Rich с вложением не отправлен (%s)", type(exc).__name__)
        return False
    return True


def _audio(file_id: str):
    return InputRichBlockAudio(audio=InputMediaAudio(media=file_id))


async def _send_one(bot, chat_id, locale, who, markup, change, value, file_id):
    # «photo» — записи до появления списка фото
    field = {"photo": "photo_main"}.get(change["field"], change["field"])
    if field.startswith("gift_"):
        title = field
        if field == "gift_added":
            title = f"gift_{value.get('origin', 'new')}"
        value = {"seen_at": change.get("ts"), **value}
        await send_gift(bot, chat_id, locale, title, who, value, markup)
        return
    head = _head(field, who, locale)
    if ts := change.get("ts"):
        head += "\n" + t("watch.gift.seen_at", locale, date=when(ts, "dt"))
    send = {"chat_id": chat_id, "parse_mode": "html", "reply_markup": markup}
    if field.startswith("photo_") and change["field"] != "photo":
        block = InputRichBlockPhoto(photo=InputMediaPhoto(media=value))
        if not await _rich(bot, chat_id, head, [block], markup):
            await bot.send_photo(photo=value, caption=head, **send)
        return
    if field in ("music_added", "music_removed"):
        text = f"{head}\n\n{E.music.html} <b>{html.quote(value)}</b>"
        if not file_id:
            await bot.send_message(text=text, **send)
        elif not await _rich(bot, chat_id, text, [_audio(file_id)], markup):
            await bot.send_audio(audio=file_id, caption=text, **send)
        return
    text = f"{head}\n\n{change_text(change, locale)}"
    if field == "music_order":
        tracks = [_audio(f) for f in change.get("media") or [] if f]
        if tracks and await _rich(bot, chat_id, text, tracks[:MAX_TRACKS], markup):
            return
    await bot.send_message(text=text, **send)


async def send_entry(
    bot, chat_id, locale, who, markup, change: dict, index: int
) -> None:
    """Одна запись сводки тем же видом, что и уведомление."""
    entries = _items([change])
    _, value, file_id = entries[min(index, len(entries) - 1)]
    await _send_one(bot, chat_id, locale, who, markup, change, value, file_id)


async def send_changes(bot, owner_id: int, user_id: int, state: dict, changes: list):
    locale = await get_locale(owner_id)
    who = mention(state, user_id)
    markup = notice_markup(user_id, locale)
    now = int(time.time())
    items = _items([{"ts": now, **change} for change in changes])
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
    text = _head("story", mention(state, user_id), locale)
    if story.protected:
        text += "\n\n" + t("watch.story_protected", locale)
    if story.caption:
        text += f"\n<blockquote>{html.quote(story.caption)}</blockquote>"
    markup = notice_markup(user_id, locale)
    common = {"chat_id": owner_id, "parse_mode": "html", "reply_markup": markup}
    if data is None:
        await bot.send_message(text=text, **common)
    elif story.video:
        media = BufferedInputFile(data, filename="story.mp4")
        await bot.send_video(video=media, caption=text, **common)
    else:
        media = BufferedInputFile(data, filename="story.jpg")
        await bot.send_photo(photo=media, caption=text, **common)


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
        text=f"{body}\n<blockquote>{html.quote(text[:200])}</blockquote>",
        parse_mode="html",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
    )

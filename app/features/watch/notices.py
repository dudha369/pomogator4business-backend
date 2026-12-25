"""Уведомления владельцу: изменения профиля, истории, ключевые слова."""

from aiogram import html
from aiogram.types import BufferedInputFile, InlineKeyboardMarkup

from app.features.watch import keywords
from app.platform.i18n import t
from app.platform.telegram.buttons import button
from db.models.user_locale import get_locale

QUOTE = 200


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


def change_line(change: dict, locale: str) -> str:
    field, label = change["field"], t(f"watch.field.{change['field']}", locale)
    if field.endswith(("_added", "_removed")):
        items = change["new"] or change["old"]
        titles = [i["title"] if isinstance(i, dict) else i for i in items]
        return f"{label}: {_clip(', '.join(titles))}"
    # id фото и эмодзи человеку ничего не говорят — только факт изменения
    if field in ("photo", "name_color", "name_emoji", "profile_color", "profile_emoji"):
        return label
    old, new = (_value(field, change[k], locale) for k in ("old", "new"))
    return f"{label}: {old} → {new}"


async def send_changes(bot, owner_id: int, user_id: int, state: dict, changes: list):
    locale = await get_locale(owner_id)
    lines = "\n".join(change_line(c, locale) for c in changes)
    await bot.send_message(
        chat_id=owner_id,
        text=f"{t('watch.changed', locale, who=_who(user_id, state))}\n{lines}",
        parse_mode="html",
    )


async def send_story(bot, owner_id: int, user_id: int, state: dict, story, data):
    """`data` None — файл не скачан (запрет пересылки, размер, сбой)."""
    locale = await get_locale(owner_id)
    text = t("watch.story", locale, who=_who(user_id, state))
    if story.protected:
        text += "\n" + t("watch.story_protected", locale)
    if story.caption:
        text += f"\n<blockquote>{_clip(story.caption)}</blockquote>"
    if data is None:
        await bot.send_message(chat_id=owner_id, text=text, parse_mode="html")
    elif story.video:
        media = BufferedInputFile(data, filename="story.mp4")
        await bot.send_video(
            chat_id=owner_id, video=media, caption=text, parse_mode="html"
        )
    else:
        media = BufferedInputFile(data, filename="story.jpg")
        await bot.send_photo(
            chat_id=owner_id, photo=media, caption=text, parse_mode="html"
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

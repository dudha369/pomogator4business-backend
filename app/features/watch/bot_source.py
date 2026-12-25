"""Снимок профиля через Bot API (юзербот не нужен). `bot` передаётся аргументом."""

import logging

logger = logging.getLogger("bot.watch.bot_source")

PAGE_GIFTS, PAGE_MUSIC = 100, 50


def birthday_text(day: int, month: int, year: int | None) -> str:
    return f"{day:02}.{month:02}" + (f".{year}" if year else "")


def full_name(first: str | None, last: str | None) -> str:
    return " ".join(filter(None, (first, last)))


async def fetch(bot, user_id: int) -> dict:
    """Исключение `getChat` уходит наверх; подарки и музыка необязательны."""
    chat = await bot.get_chat(user_id)
    born, channel = chat.birthdate, chat.personal_chat
    profile = {
        "source": "bot",
        "name": full_name(chat.first_name, chat.last_name),
        "username": chat.username,
        "bio": chat.bio,
        "birthday": birthday_text(born.day, born.month, born.year) if born else None,
        "channel": {"title": channel.title, "username": channel.username}
        if channel
        else None,
        "photo": chat.photo.big_file_unique_id if chat.photo else None,
        "name_color": chat.accent_color_id,
        "name_emoji": chat.background_custom_emoji_id,
        "profile_color": chat.profile_accent_color_id,
        "profile_emoji": chat.profile_background_custom_emoji_id,
    }
    for part in (_gifts, _music):
        try:
            profile.update(await part(bot, user_id))
        except Exception as exc:
            logger.info("Часть профиля не получена (%s)", type(exc).__name__)
    return profile


async def _gifts(bot, user_id: int) -> dict:
    owned = await bot.get_user_gifts(user_id=user_id, limit=PAGE_GIFTS)
    items = {}
    for item in owned.gifts:
        gift = item.gift
        if item.type == "unique":
            items[gift.name] = {
                "title": f"{gift.base_name} #{gift.number}",
                "kind": "unique",
            }
        else:
            items[f"{gift.id}:{item.send_date}"] = {
                "title": gift.sticker.emoji or "🎁",
                "kind": "limited" if gift.total_count else "regular",
            }
    return {"gifts": items, "gift_total": owned.total_count}


async def _music(bot, user_id: int) -> dict:
    found = await bot.get_user_profile_audios(user_id=user_id, limit=PAGE_MUSIC)
    items = {
        a.file_unique_id: " — ".join(filter(None, (a.performer, a.title)))
        or a.file_name
        or "?"
        for a in found.audios
    }
    return {"music": items, "music_total": found.total_count}

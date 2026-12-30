"""Снимок профиля через Bot API (юзербот не нужен). `bot` передаётся аргументом.

Профиль, подарки и музыка независимы: отказ одной части не замораживает остальные.
Имена неполученных частей — в `missed`."""

import logging

from aiogram.exceptions import TelegramAPIError, TelegramRetryAfter

from app.features.watch.snapshot import put

logger = logging.getLogger("bot.watch.bot_source")

PAGE_GIFTS, MAX_GIFT_PAGES, PAGE_MUSIC, PAGE_PHOTOS = 100, 5, 50, 100
PARTS = ("profile", "photos", "gifts", "music")


def describe(exc: BaseException) -> str:
    """Метод и ответ Telegram (в них нет содержимого); для прочих ошибок — только класс."""
    if isinstance(exc, TelegramAPIError):
        method = getattr(exc.method, "__api_method__", "?")
        return f"{method}: {exc.message}"
    return type(exc).__name__


def birthday_text(day: int, month: int, year: int | None) -> str:
    return f"{day:02}.{month:02}" + (f".{year}" if year else "")


def full_name(first: str | None, last: str | None) -> str:
    return " ".join(filter(None, (first, last)))


async def fetch(bot, user_id: int) -> dict:
    """Ошибка уходит наверх, только если не получено ничего (или 429)."""
    profile: dict = {"source": "bot"}
    missed, first_error = [], None
    for name in PARTS:
        part = _PARTS[name]
        try:
            profile.update(await part(bot, user_id))
        except TelegramRetryAfter:
            raise
        except Exception as exc:
            missed.append(name)
            first_error = first_error or exc
            logger.warning(
                "Профиль %s: часть %s не получена (%s)", user_id, name, describe(exc)
            )
    if len(missed) == len(PARTS):
        raise first_error
    return {**profile, "missed": missed}


async def _profile(bot, user_id: int) -> dict:
    chat = await bot.get_chat(user_id)
    born, channel = chat.birthdate, chat.personal_chat
    return {
        "name": full_name(chat.first_name, chat.last_name),
        "username": chat.username,
        "bio": chat.bio,
        "birthday": birthday_text(born.day, born.month, born.year) if born else None,
        "channel": {"title": channel.title, "username": channel.username}
        if channel
        else None,
        "name_color": chat.accent_color_id,
        "name_emoji": chat.background_custom_emoji_id,
        "profile_color": chat.profile_accent_color_id,
        "profile_emoji": chat.profile_background_custom_emoji_id,
    }


def _sender(user) -> dict | None:
    """None — даритель скрыт."""
    if user is None:
        return None
    return {
        "id": user.id,
        "name": full_name(user.first_name, user.last_name),
        "username": user.username,
    }


def _media(gift) -> dict:
    """Только то, что нужно карточке (`gifts.card.spec_from_payload`): полный объект
    переписывался бы в `state` при каждой проверке."""
    data = gift.model_dump(mode="json", exclude_none=True)
    keep = ("sticker", "star_count", "total_count", "background", "base_name", "name")
    slim = {k: data[k] for k in (*keep, "number") if k in data}
    for part in ("model", "symbol", "backdrop"):
        if part in data:
            slim[part] = data[part]
    for holder in (slim, slim.get("model") or {}, slim.get("symbol") or {}):
        if sticker := holder.get("sticker"):
            sticker.pop("thumbnail", None)
            sticker.pop("premium_animation", None)
    return {"gift": slim}


def _gift(item) -> tuple[str, dict]:
    gift = item.gift
    common = {
        "from": _sender(getattr(item, "sender_user", None)),
        "date": item.send_date,
        "media": _media(gift),
    }
    if item.type == "unique":
        return gift.name, {
            "title": f"{gift.base_name} #{gift.number}",
            "kind": "unique",
            "model": getattr(gift.model, "name", None),
            "backdrop": getattr(gift.backdrop, "name", None),
            **common,
        }
    entities = getattr(item, "entities", None)
    return f"{gift.id}:{item.send_date}", {
        "title": gift.sticker.emoji or "🎁",
        "kind": "limited" if gift.total_count else "regular",
        "stars": gift.star_count,
        "text": item.text,
        "entities": [e.model_dump(mode="json", exclude_none=True) for e in entities]
        if entities
        else None,
        **common,
    }


async def _gifts(bot, user_id: int) -> dict:
    items: dict = {}
    offset, total = "", 0
    for _ in range(MAX_GIFT_PAGES):
        owned = await bot.get_user_gifts(
            user_id=user_id, offset=offset, limit=PAGE_GIFTS
        )
        total = owned.total_count
        for item in owned.gifts:
            put(items, *_gift(item))
        offset = owned.next_offset
        if not offset:
            break
    return {"gifts": items, "gift_total": total}


async def _music(bot, user_id: int) -> dict:
    found = await bot.get_user_profile_audios(user_id=user_id, limit=PAGE_MUSIC)
    items = {
        a.file_unique_id: " — ".join(filter(None, (a.performer, a.title)))
        or a.file_name
        or "?"
        for a in found.audios
    }
    files = {a.file_unique_id: a.file_id for a in found.audios}
    return {"music": items, "music_total": found.total_count, "music_media": files}


async def add_gift_media(bot, user_id: int, profile: dict) -> None:
    """Юзербот не даёт `file_id` для нашего бота: берём картинки подарков из Bot API
    (ключи у источников одинаковые). Не вышло — уведомление будет текстом."""
    if not profile.get("gifts"):
        return
    try:
        seen = (await _gifts(bot, user_id))["gifts"]
    except TelegramRetryAfter:
        raise
    except Exception as exc:
        logger.info("Картинки подарков %s не получены (%s)", user_id, describe(exc))
        return
    for key, item in profile["gifts"].items():
        if key in seen:
            item["media"] = seen[key]["media"]


async def _photos(bot, user_id: int) -> dict:
    """Все видимые фото профиля, основное первым. `file_id` нужен, чтобы прислать
    удалённое или скрытое фото."""
    found = await bot.get_user_profile_photos(user_id=user_id, limit=PAGE_PHOTOS)
    items = {sizes[-1].file_unique_id: sizes[-1].file_id for sizes in found.photos}
    return {"photos": items, "photo_total": found.total_count}


_PARTS = {"profile": _profile, "photos": _photos, "gifts": _gifts, "music": _music}


async def add_bot_name(bot, user_id: int, profile: dict) -> None:
    """Имя всегда из Bot API: юзербот видит имя из контактов владельца (его подпись),
    а не настоящее. Смена источника выглядела бы как переименование. Не получили —
    ключа нет, значение «неизвестно», ложного изменения не будет."""
    profile.pop("name", None)
    try:
        chat = await bot.get_chat(user_id)
    except TelegramRetryAfter:
        raise
    except Exception as exc:
        logger.info("Имя не получено из Bot API (%s)", describe(exc))
        return
    profile["name"] = full_name(chat.first_name, chat.last_name)


async def add_bot_parts(bot, user_id: int, profile: dict) -> None:
    """Фото и музыку всегда берём из Bot API: только у него есть `file_id` для
    пересылки, а ключи юзербота другие (смена источника выглядела бы как замена)."""
    for name in ("photos", "music"):
        for key in (name, f"{name[:5]}_total", "music_total", "music_media"):
            profile.pop(key, None)
    profile.pop("photo", None)
    for name in ("photos", "music"):
        try:
            profile.update(await _PARTS[name](bot, user_id))
        except TelegramRetryAfter:
            raise
        except Exception as exc:
            logger.info("Часть %s не получена (%s)", name, describe(exc))

"""Спасение исчезающего медиа: чистые решения (без aiogram и без БД).

Bot API не сообщает признак «исчезающее»: отдельным апдейтом такое медиа боту не
приходит, а в `reply_to_message` ответа владельца оно вложено. Критерий поэтому
эвристический: владелец ответил на сообщение собеседника с медиа, а у нас по нему нет
ни записи, ни файла (либо осталась пустая запись-заглушка)."""

MEDIA_FIELDS = (
    "photo",
    "video",
    "video_note",
    "voice",
    "animation",
    "audio",
    "sticker",
    "document",
)
_COMMON_FIELDS = {"message_id", "date", "chat", "from_user", "business_connection_id"}

# решения (они же попадают в диагностику)
NEW = "new"  # записи нет: спасаем
STUB = "stub"  # есть пустая запись-заглушка: спасаем и заполняем
KNOWN = "known"  # обычное медиа, бот видел его апдейтом: исчезающим не считается
DUPLICATE = "duplicate"  # те же байты уже сохранены
OWN = "own_message"  # автор — владелец
OFF = "module_off"  # архив у владельца выключен
NO_MEDIA = "no_media"  # в reply_to_message нет медиа


def reply_shape(replied) -> dict:
    """Форма ответа для диагностики: только имена полей, без содержимого."""
    present = getattr(replied, "model_fields_set", None) or ()
    return {
        "fields": sorted(set(present) - _COMMON_FIELDS),
        "media": [f for f in MEDIA_FIELDS if getattr(replied, f, None)],
        "protected": bool(getattr(replied, "has_protected_content", False)),
    }


def is_stub(entry: dict) -> bool:
    """Запись без текста, файла и данных типа: след сообщения, содержимого которого бот
    не увидел."""
    empty = not (
        entry.get("media_data")
        or entry.get("file_id")
        or entry.get("text")
        or entry.get("payload")
    )
    return empty and entry.get("kind") in (None, "text", "other")


def decide(
    *,
    enabled: bool,
    author_is_owner: bool,
    has_media: bool,
    entry: dict | None,
    unique_id: str | None,
) -> str:
    if not enabled:
        return OFF
    if author_is_owner:
        return OWN
    if not has_media:
        return NO_MEDIA
    if entry is None:
        return NEW
    if entry.get("media_data"):
        same = unique_id is None or entry.get("file_unique_id") in (None, unique_id)
        return DUPLICATE if same else NEW
    return STUB if is_stub(entry) else KNOWN


def should_save(decision: str) -> bool:
    return decision in (NEW, STUB)


# Уведомление владельцу живёт в фиче `archive` (история про уведомления не знает):
# она регистрирует функцию при импорте, как у `admin.service.set_emitter`.
# Подпись: `async (bot, connection, entry, sender) -> None`.
_notifier = None


def set_notifier(func) -> None:
    global _notifier
    _notifier = func


async def notify(bot, connection, entry, sender) -> None:
    if _notifier is not None:
        await _notifier(bot, connection, entry, sender)

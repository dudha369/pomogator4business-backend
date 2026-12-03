"""Спасённое исчезающее медиа — владельцу в личку (основным ботом).

Само спасение делает шаг конвейера `history.bot.rescue_replied_media`; здесь только
уведомление, оно подключается через `history.rescue.set_notifier`."""

from app.features.archive.bot import send_classic
from app.features.archive.prefs import load_prefs
from app.features.history import rescue
from app.features.history.snapshot import entry_snapshot
from app.platform.telegram.mentions import format_mention
from db.models.user_locale import get_locale

HEADER_KEY = "archive.rescued_header"


async def notify_rescued(bot, connection, entry, sender) -> None:
    prefs = await load_prefs(connection["connection_id"])
    if not prefs.rescue_media:
        return
    mention = format_mention(sender["name"], sender["username"], sender["id"])
    await send_classic.deleted(
        bot,
        connection["owner_chat_id"],
        await get_locale(connection["owner_id"]),
        mention,
        sender,
        entry_snapshot(entry),
        entry,
        HEADER_KEY,
        False,
    )


rescue.set_notifier(notify_rescued)

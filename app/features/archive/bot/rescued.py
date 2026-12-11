"""Спасённое исчезающее медиа — владельцу в личку (основным ботом).

Само спасение делает шаг конвейера `history.bot.rescue_replied_media`; здесь только
уведомление, оно подключается через `history.rescue.set_notifier`."""

from app.features.archive import service
from app.features.archive.bot import send_classic
from app.features.archive.prefs import load_prefs
from app.features.history import rescue
from app.features.history.snapshot import entry_snapshot
from app.platform.telegram.mentions import format_mention
from db.models.user_locale import get_locale


async def notify_rescued(bot, connection, entry, sender) -> None:
    prefs = await load_prefs(connection["connection_id"])
    if not prefs.rescue_media:
        return
    mention = format_mention(sender["name"], sender["username"], sender["id"])
    snap = entry_snapshot(entry)
    await send_classic.deleted(
        bot,
        connection["owner_chat_id"],
        await get_locale(connection["owner_id"]),
        mention,
        sender,
        snap,
        entry,
        service.rescued_header_key(snap["kind"]),
        False,
        rescued=True,
    )


rescue.set_notifier(notify_rescued)

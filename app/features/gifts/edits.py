"""Правки сообщений о подарках: обмен на звёзды и прочие изменения."""

import logging
import time

from app.features.admin import gate
from app.features.archive import capacity
from app.features.archive.bot.notices import notice_allowed
from app.features.archive.queries import has_archive_event, log_archive_event
from app.features.gifts import changes, notices, probe
from app.features.history.service import get_history_entry, save_history
from app.features.history.snapshot import entry_snapshot
from app.platform.tasks import spawn
from app.platform.telegram.mentions import format_mention
from app.platform.utils import log_suppressed
from db.models.connection import get_connection
from db.models.user_locale import get_locale

logger = logging.getLogger("bot.gifts")


async def handle(bot, message, snap) -> bool:
    """Правка сообщения, которое в истории числится подарком.

    True — правка разобрана здесь, общий обработчик правок не нужен. False — не подарок
    или изменений, о которых стоит сообщать, нет (дальше всё как обычно)."""
    connection = await get_connection(message.business_connection_id)
    if not connection or not await gate.feature_on(
        "gift_notices", connection["owner_id"]
    ):
        return (
            False  # выключено: правка идёт общим обработчиком, как у любого сообщения
        )
    chat_id, message_id = message.chat.id, message.message_id
    entry = await get_history_entry(connection["connection_id"], chat_id, message_id)
    old = entry_snapshot(entry)
    if not old or old.get("kind") not in changes.GIFT_KINDS:
        return False
    spawn(probe.observe("edited_business_message", message, old_kind=old["kind"]))
    change = changes.detect(old, snap)
    if change is None:
        return False
    # обмен бывает один раз: повторная такая же правка — без уведомления и записи
    if change == changes.CONVERTED and await has_archive_event(
        connection["connection_id"], chat_id, message_id, change
    ):
        return True

    owner_id = connection["owner_id"]
    notice_id = None
    if await notice_allowed(owner_id):
        who = message.from_user or message.chat
        try:
            notice_id = await notices.edited(
                bot,
                connection,
                message,
                await get_locale(owner_id),
                format_mention(who.full_name, getattr(who, "username", None), chat_id),
                change,
                old,
            )
        except Exception:
            log_suppressed("gifts/edits.py:notify")
    now = int(time.time())
    admission = await capacity.admit(connection["connection_id"])
    if admission and admission.write:
        await log_archive_event(
            connection["connection_id"],
            chat_id,
            message_id,
            "edited",
            old.get("text"),
            (snap or {}).get("text"),
            now,
            kind=(snap or old)["kind"],
            edit_kind=change,
            old_snapshot=old,
            new_snapshot=snap,
            notice_message_id=notice_id,
            is_owner=bool(entry.get("is_owner")),
        )
    if admission:
        await capacity.report_full(connection["connection_id"], admission)
    if snap is not None:  # служебное сообщение без разбора историю не затирает
        await save_history(
            connection["connection_id"],
            chat_id,
            message_id,
            bool(entry.get("is_owner")),
            snap.get("text"),
            now,
            snapshot=snap,
        )
    return True

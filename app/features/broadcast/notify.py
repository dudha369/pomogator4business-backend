"""Сообщения администраторам о ходе рассылки: запуск, автопауза, итог. Не бросают."""

import logging

from app.features.admin.roles import root_ids
from app.features.broadcast import service, texts
from app.features.broadcast.models import Broadcast
from app.features.ops import notify as ops_notify
from app.platform.i18n import t

logger = logging.getLogger("bot.broadcast")


async def started(row: Broadcast, total: int) -> None:
    """Другим root — одно сообщение о запуске (автору пришёл экран подтверждения)."""
    if row.dry_run:
        return
    ids = frozenset(root_ids() - {row.created_by})
    if ids:
        await ops_notify.send_to_admins(
            lambda loc: (
                t(
                    "bc.note.started",
                    loc,
                    id=row.id,
                    title=row.title or "—",
                    n=total,
                    actor=row.created_by,
                ),
                None,
            ),
            ids=ids,
        )


async def autopaused(row: Broadcast, reason: str) -> None:
    ids = frozenset(root_ids() | {row.created_by})
    await ops_notify.send_to_admins(
        lambda loc: (
            t("bc.note.autopause", loc, id=row.id, title=row.title or "—"),
            None,
        ),
        ids=ids,
    )


async def finished(broadcast_id: int) -> None:
    rep = await service.report(broadcast_id)
    row = await Broadcast.get(id=broadcast_id)
    ids = frozenset({row.created_by} if row.dry_run else root_ids() | {row.created_by})
    await ops_notify.send_to_admins(
        lambda loc: (t("bc.note.done", loc) + "\n" + texts.report(rep, loc), None),
        ids=ids,
        silent=True,
    )

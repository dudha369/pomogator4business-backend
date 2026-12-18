"""Сообщения администраторам о ходе рассылки: запуск, автопауза, итог. Не бросают."""

import logging

from app.features.admin.roles import root_ids
from app.features.broadcast import service, texts
from app.features.broadcast.models import Broadcast
from app.features.ops import notify as ops_notify
from app.features.ops.notice import View, code, esc, panel

logger = logging.getLogger("bot.broadcast")


def _name(row: Broadcast) -> str:
    return esc(f"#{row.id} {row.title or '—'}")


async def started(row: Broadcast, total: int) -> None:
    """Другим root — одно сообщение о запуске (автору пришёл экран подтверждения)."""
    if row.dry_run:
        return
    ids = frozenset(root_ids() - {row.created_by})
    if not ids:
        return

    def render(view: View):
        rows = [
            view.row("ads", "broadcast", _name(row)),
            view.row("users", "recipients", str(total)),
            view.row("user", "admin", code(row.created_by)),
        ]
        return panel("ok", view.t("bc.note.started"), rows), None

    await ops_notify.send_to_admins(render, ids=ids)


async def autopaused(row: Broadcast, reason: str) -> None:
    ids = frozenset(root_ids() | {row.created_by})

    def render(view: View):
        rows = [
            view.row("ads", "broadcast", _name(row)),
            view.row("warning", "description", view.t("bc.note.autopause.text")),
        ]
        return panel("fail", view.t("bc.note.autopause"), rows), None

    await ops_notify.send_to_admins(render, ids=ids)


async def finished(broadcast_id: int) -> None:
    rep = await service.report(broadcast_id)
    row = await Broadcast.get(id=broadcast_id)
    ids = frozenset({row.created_by} if row.dry_run else root_ids() | {row.created_by})

    def render(view: View):
        body = texts.report(rep, view.locale)
        return panel("ok", view.t("bc.note.done"), body=body), None

    await ops_notify.send_to_admins(render, ids=ids, silent=True)

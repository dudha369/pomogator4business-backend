"""Сообщения вне панели: уведомления root о важных действиях и «ограничение снято» пользователю."""

import logging

from app.features.admin import service
from app.features.admin.roles import root_ids
from app.features.ops import notify as ops_notify
from app.features.ops.notice import View, code, panel
from app.platform.i18n import t
from db.models.user_locale import get_locale

logger = logging.getLogger("bot.admin")


def _rows(view: View, kind: str, actor: int, info: dict) -> list:
    who = view.row("user", "admin", code(actor))
    if kind == "maintenance":
        if info["mode"] is None:
            return [
                who,
                view.row("ok", "description", view.t("admin.notice.maintenance_off")),
            ]
        rows = [
            who,
            view.row("tools", "description", view.t("admin.notice.maintenance_on")),
            view.row("settings", "mode", view.t(f"adm.mt.{info['mode']}")),
        ]
        if info.get("until"):
            rows.append(view.row("clock", "until", view.time(info["until"])))
        return rows
    if kind == "admin_set":
        return [
            who,
            view.row("add", "description", view.t("admin.notice.admin_set")),
            view.row("user", "target", code(info["target"])),
            view.row("badge", "role", view.t(f"adm.role.{info['role']}")),
        ]
    if kind == "admin_remove":
        return [
            who,
            view.row("minus", "description", view.t("admin.notice.admin_remove")),
            view.row("user", "target", code(info["target"])),
        ]
    return [
        who,
        view.row("mercy", "description", view.t("admin.notice.amnesty")),
        view.row("users", "unbanned", str(info["count"])),
    ]


async def _emit(kind: str, actor: int, **info) -> None:
    """Каждому root, кроме самого автора действия. Не бросает: сбой отправки — только в лог."""
    ids = frozenset(root_ids() - {actor})
    if not ids:
        return
    dot = "warn" if kind == "maintenance" and info["mode"] else "ok"

    def render(view: View):
        title = view.t("ops.title.action")
        return panel(dot, title, _rows(view, kind, actor, info)), None

    try:
        await ops_notify.send_to_admins(render, ids=ids)
    except Exception:
        logger.exception("Не удалось уведомить root о действии %s", kind)


def install() -> None:
    service.set_emitter(_emit)


async def tell_unbanned(user_id: int) -> None:
    """Одно сообщение «ограничение снято»; сбой отправки (бот заблокирован) не важен."""
    try:
        locale = await get_locale(user_id)
        await ops_notify._bot().send_message(user_id, t("admin.unbanned", locale))
    except Exception as exc:
        logger.warning("Уведомление о разбане не доставлено: %s", type(exc).__name__)

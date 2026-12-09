"""Сообщения вне панели: уведомления root о важных действиях и «ограничение снято» пользователю."""

import logging

from app.features.admin import service
from app.features.admin.roles import root_ids
from app.features.ops import notify as ops_notify
from app.platform.i18n import t
from db.models.user_locale import get_locale

logger = logging.getLogger("bot.admin")


def _until(ts: int | None, locale: str) -> str:
    from app.features.admin.screens import utc

    return t("adm.mt.until", locale, until=utc(ts)) if ts else ""


async def _emit(kind: str, actor: int, **info) -> None:
    """Каждому root, кроме самого автора действия. Не бросает: сбой отправки — только в лог."""
    ids = frozenset(root_ids() - {actor})
    if not ids:
        return

    def render(locale: str):
        if kind == "maintenance":
            if info["mode"] is None:
                return t("admin.notice.maintenance_off", locale, actor=actor), None
            mode = t(f"adm.mt.{info['mode']}", locale)
            until = _until(info.get("until"), locale)
            return (
                t(
                    "admin.notice.maintenance_on",
                    locale,
                    actor=actor,
                    mode=mode,
                    until=until,
                ),
                None,
            )
        if kind == "admin_set":
            role = t(f"adm.role.{info['role']}", locale)
            return (
                t(
                    "admin.notice.admin_set",
                    locale,
                    actor=actor,
                    target=info["target"],
                    role=role,
                ),
                None,
            )
        if kind == "admin_remove":
            return (
                t(
                    "admin.notice.admin_remove",
                    locale,
                    actor=actor,
                    target=info["target"],
                ),
                None,
            )
        return t("admin.notice.amnesty", locale, actor=actor, count=info["count"]), None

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

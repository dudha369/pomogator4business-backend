"""Инструменты администратора (задача 30): ручной запуск очистки и бэкфилла, очистка кэшей,
тестовое уведомление себе, оповещения о состоянии системы. С aiogram (через `ops.notify`).
"""

import logging
import time

from app.features.admin import health
from app.features.admin.service import audit, authorize
from app.features.ops import health as ops_health
from app.features.ops import notify as ops_notify
from app.features.ops.notice import View, code, esc, panel
from app.features.stats import platform as stats
from app.features.vault import backfill
from app.platform.retention import run_retention_once
from app.platform.ttl_cache import clear_all
from config import settings

logger = logging.getLogger("admin.tools")


async def run_retention(actor: int) -> dict:
    await authorize(actor, "maintenance")
    result = await run_retention_once()
    await audit(actor, "tool_retention", None, tasks=len(result))
    return result


async def run_backfill(actor: int) -> int:
    await authorize(actor, "maintenance")
    done = await backfill.backfill(settings.VAULT_BACKFILL_MAX)
    await audit(actor, "tool_backfill", None, rows=done)
    return done


async def clear_caches(actor: int) -> None:
    await authorize(actor, "maintenance")
    clear_all()
    stats.clear_cache()
    ops_health.clear_cache()
    await audit(actor, "tool_clear_caches")


async def test_notice(actor: int) -> int:
    """Тестовое сообщение только самому администратору."""
    await authorize(actor, "maintenance")

    def render(view: View):
        rows = [
            view.row("idea", "description", view.t("adm.notice.test")),
            view.row("tag", "build", code(settings.BUILD)),
        ]
        return panel("ok", view.t("ops.title.test"), rows), None

    sent = await ops_notify.send_to_admins(render, ids=frozenset({actor}))
    await audit(actor, "tool_test_notice", None, delivered=sent)
    return sent


# --- оповещения о состоянии (задача retention `admin_monitor`) --------------------------------

_last: dict[str, float] = {}
REPEAT = 24 * 3600  # одно и то же оповещение не чаще раза в сутки


async def _alert(code_: str, section: str, key: str, **kw) -> bool:
    now = time.time()
    if now - _last.get(code_, 0) < REPEAT:
        return False
    _last[code_] = now

    def render(view: View):
        rows = [
            view.row("functions", "section", view.t(f"ops.section.{section}")),
            view.row("warning", "description", view.t(key, **kw)),
        ]
        return panel("warn", view.t("ops.title.monitor"), rows), None

    await ops_notify.send_to_admins(render)
    return True


async def monitor() -> int:
    """БД выше порога, исчерпан бюджет VirusTotal, массовый отзыв сессий юзербота."""
    from app.features.userbot.models import UserbotSession

    sent = 0
    size = (await health.db_size())["bytes"]
    limit = settings.DB_SIZE_ALERT_MB
    if limit and size and size > limit * 1024 * 1024:
        sent += await _alert(
            "db_size", "db", "adm.notice.db_size", mb=size // 1048576, limit=limit
        )
    vt = health.virustotal()
    if vt["enabled"] and vt["exhausted"]:
        sent += await _alert("vt_exhausted", "linkscan", "adm.notice.vt_exhausted")
    revoked = await UserbotSession.filter(status="revoked").count()
    if settings.USERBOT_REVOKE_ALERT and revoked >= settings.USERBOT_REVOKE_ALERT:
        sent += await _alert(
            "userbot_revoked", "userbot", "adm.notice.userbot_revoked", n=revoked
        )
    return sent


async def payment_received(owner_id: int, plan: str, period: str, amount: int) -> None:
    """Сообщение root о платеже; выключается флагом `notify.payments` = {"off": true}."""
    from app.features.admin import flags
    from app.features.admin.roles import root_ids

    try:
        if (await flags.get("notify.payments")).get("off"):
            return

        def render(view: View):
            rows = [
                view.row("user", "user", code(owner_id)),
                view.row("star", "amount", f"{amount} Stars"),
                view.row("plan", "plan", esc(f"{plan}/{period}")),
            ]
            return panel("ok", view.t("ops.title.payment"), rows), None

        await ops_notify.send_to_admins(render, ids=root_ids())
    except Exception:
        logger.exception("Уведомление о платеже не отправлено")

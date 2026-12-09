"""Сводка о приложении в виде Rich Message: главное видно сразу, подробности раскрываются.

Если Rich не принялся, вызывающий код шлёт короткий текст `health.render_text`."""

import time
from datetime import UTC, datetime

from aiogram.types import (
    InputRichBlockDetails,
    InputRichBlockFooter,
    InputRichBlockParagraph,
    InputRichMessage,
)

from app.features.archive.render.rich_text import html_to_rich
from app.features.ops.notify import esc
from app.platform.i18n import t

_REQUIRED_ENV = ("ADMIN_USER_IDS", "WEBHOOK_BASE_URL", "DATA_MASTER_KEYS")
_ICON = {"ok": "🟢", "degraded": "🟡", "fail": "🔴"}
_SYMBOL = {"ok": "✓", "warn": "⚠️", "fail": "✗", "info": "ℹ️"}
# краткие названия проверок для одной строки; техническими словами, одинаково на всех языках
_SHORT = {
    "db": "DB",
    "migrations": "migrations",
    "migrations_skipped": "migrations",
    "vault": "vault",
    "vault_off": "vault",
    "vault_failed": "vault",
    "webhook": "webhook",
    "webhook_off": "webhook",
    "webhook_error": "webhook",
    "webhook_missing": "webhook",
    "webhook_error_recent": "webhook",
    "userbot": "userbot",
    "userbot_other": "userbot",
    "env": "env",
    "env_missing": "env",
}


def _p(html: str) -> InputRichBlockParagraph:
    return InputRichBlockParagraph(text=html_to_rich(html))


def _lines(*items: str) -> list:
    return [_p(item) for item in items if item]


def _details(summary: str, blocks: list, *, is_open: bool = False):
    return InputRichBlockDetails(
        summary=html_to_rich(summary), blocks=blocks, is_open=is_open
    )


def _uptime(seconds: int) -> str:
    minutes = seconds // 60
    if minutes < 60:
        return f"{minutes} min"
    hours, minutes = divmod(minutes, 60)
    return (
        f"{hours} h {minutes} min" if hours < 24 else f"{hours // 24} d {hours % 24} h"
    )


def _check_line(check, locale: str) -> str:
    info = {k: esc(v) if v is not None else "—" for k, v in check.info.items()}
    return f"{_SYMBOL[check.status]} " + t(f"ops.check.{check.name}", locale, **info)


def _summary_line(report) -> str:
    return "  ".join(
        f"{_SYMBOL[c.status]} {_SHORT.get(c.name, c.name)}" for c in report.checks
    )


def _value(overview: dict, key: str, locale: str) -> str:
    value = overview.get(key)
    return str(value) if value is not None else t("ops.rich.p.unknown", locale)


def _people(overview: dict, locale: str) -> list:
    keys = ("users", "connections", "mirrors", "userbots", "bans")
    return _lines(
        *(t(f"ops.rich.p.{k}", locale, v=_value(overview, k, locale)) for k in keys)
    )


def _modes(overview: dict, locale: str) -> list:
    maintenance = overview.get("maintenance")
    first = (
        t(
            "ops.rich.m.maintenance",
            locale,
            v=t(f"ops.rich.m.mode.{maintenance}", locale),
        )
        if maintenance
        else t("ops.rich.m.maintenance_off", locale)
    )
    access = overview.get("access")
    features = overview.get("features_off") or []
    return _lines(
        first,
        (
            t("ops.rich.m.access", locale, v=t(f"ops.rich.m.access.{access}", locale))
            if access
            else ""
        ),
        (
            t("ops.rich.m.features_off", locale, v=esc(", ".join(features)))
            if features
            else t("ops.rich.m.features_ok", locale)
        ),
    )


def _build(report, overview: dict, env: dict[str, bool], locale: str) -> list:
    flags = ", ".join(
        f"{'✓' if on else '✗'} {name}" for name, on in sorted(env.items())
    )
    return _lines(
        t("ops.rich.b.build", locale, v=esc(report.build)),
        t(
            "ops.rich.b.migration",
            locale,
            db=report.migration or "—",
            repo=report.migration_repo,
        ),
        t("ops.rich.b.runtime", locale, py=overview["python"], ag=overview["aiogram"]),
        t("ops.rich.b.uptime", locale, v=_uptime(report.uptime_s)),
        t("ops.rich.b.env", locale),
        f"<code>{esc(flags)}</code>",
    )


def _errors(report, locale: str) -> list:
    errors = report.errors
    if errors is None or not errors.events_24h:
        return []
    top = _lines(
        *(
            t(
                "ops.rich.e.line",
                locale,
                component=esc(e.component),
                kind=esc(e.kind),
                place=esc(e.place),
                count=e.count,
            )
            for e in errors.top
        )
    )
    return [_details(t("ops.rich.errors", locale, n=errors.events_24h), top)]


def build(
    report, overview: dict, env: dict[str, bool], locale: str, *, started: bool
) -> InputRichMessage:
    """Итог запуска или /status. Проблемы — сразу на виду, остальное раскрывается."""
    title_key = "ops.rich.title.started" if started else "ops.rich.title.status"
    blocks = _lines(
        t(
            title_key,
            locale,
            icon=_ICON[report.status],
            build=esc(report.build),
            uptime=_uptime(report.uptime_s),
        ),
        t(
            "ops.rich.line",
            locale,
            mig=report.migration if report.migration is not None else "—",
            py=overview["python"],
            ag=overview["aiogram"],
        ),
        _summary_line(report),
    )
    problems = [c for c in report.checks if c.status in ("warn", "fail")]
    if problems:
        blocks += _lines(
            t("ops.rich.problems", locale), *(_check_line(c, locale) for c in problems)
        )
    else:
        blocks += _lines(t("ops.rich.allok", locale))

    blocks += [
        _details(
            t("ops.rich.checks", locale, n=len(report.checks)),
            _lines(*(_check_line(c, locale) for c in report.checks)),
        ),
        _details(t("ops.rich.build", locale), _build(report, overview, env, locale)),
        _details(t("ops.rich.people", locale), _people(overview, locale)),
        _details(t("ops.rich.modes", locale), _modes(overview, locale)),
        *_errors(report, locale),
    ]
    stamp = datetime.fromtimestamp(time.time(), UTC).strftime("%H:%M")
    blocks.append(
        InputRichBlockFooter(
            text=html_to_rich(t("ops.rich.footer", locale, time=stamp))
        )
    )
    return InputRichMessage(blocks=blocks, skip_entity_detection=True)

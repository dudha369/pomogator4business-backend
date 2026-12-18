"""Сообщение о запуске и `/status`: по строке на проверку, проблемные — со значком."""

from app.features.ops.notice import Row, View, code, esc, panel

_DOT = {"ok": "ok", "degraded": "warn", "fail": "fail"}
_PROBLEM = {"warn", "fail"}
_DASH = "—"


def _value(check, view: View) -> str:
    """Текст строки по одной проверке."""
    info = {k: esc(v) if v is not None else _DASH for k, v in check.info.items()}
    ok = view.t("ops.status.ok")
    table = {
        "db": lambda: (
            view.t("ops.v.db", ms=info["ms"])
            if check.status == "ok"
            else view.t("ops.v.error", text=info["kind"])
        ),
        "migrations": lambda: (
            info["repo"]
            if check.status == "ok"
            else view.t("ops.v.migration_lag", **info)
        ),
        "migrations_skipped": lambda: view.t("ops.v.migration_skipped", **info),
        "webhook_off": lambda: view.t("ops.status.off"),
        "webhook_error": lambda: view.t("ops.v.telegram", text=info["kind"]),
        "webhook_error_recent": lambda: view.t("ops.v.telegram", text=info["error"]),
        "webhook_missing": lambda: view.t("ops.v.webhook_missing"),
        "vault_off": lambda: view.t("ops.status.off"),
        "vault_failed": lambda: view.t("ops.v.vault_owners", n=info["owners"]),
        "userbot_other": lambda: view.t("ops.v.userbot_other"),
        "env_missing": lambda: view.t("ops.v.env", names=info["names"]),
    }
    return table.get(check.name, lambda: ok)()


# проверка → строка: (префикс имени, подпись, значок)
_ROWS = (
    ("migrations", "migration", "refresh"),
    ("db", "db", "save"),
    ("webhook", "webhook", "link"),
    ("vault", "vault", "lock"),
    ("userbot", "userbot", "userbot"),
    ("env", "env", "settings"),
)


def _row(report, view: View, prefix: str, label: str, icon: str) -> Row | None:
    found = [c for c in report.checks if c.name.startswith(prefix)]
    # из нескольких проверок одной строки показываем проблемную
    check = next((c for c in found if c.status in _PROBLEM), None)
    check = check or (found[0] if found else None)
    if check is None:
        # юзербот не настроен — строки нет; без БД шифрование не проверялось
        if prefix != "vault":
            return None
        return view.row(icon, label, view.t("ops.status.none"))
    if prefix == "env" and check.status == "ok":
        return None
    return view.row(
        "warning" if check.status in _PROBLEM else icon, label, _value(check, view)
    )


def build(report, view: View):
    rows = [view.row("tag", "build", code(report.build))]
    rows += [r for spec in _ROWS if (r := _row(report, view, *spec))]
    return panel(_DOT[report.status], view.t("ops.title.started"), rows)

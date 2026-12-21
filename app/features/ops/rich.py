"""Сообщение о запуске и `/status`: по строке на проверку и на функцию.

Слова статусов — единый словарь `ops.state.*` (работает, выключен, не настроен, нет сессий,
ошибка, нет данных); время ответа БД — отдельная строка, не часть статуса."""

from app.features.admin import flags
from app.features.ops.features import CHECK_PREFIX, ERROR
from app.features.ops.notice import Row, View, code, esc, panel

_DOT = {"ok": "ok", "degraded": "warn", "fail": "fail"}
_PROBLEM = {"warn", "fail"}
_DASH = "—"


def _value(check, view: View) -> str:
    """Текст строки по одной проверке."""
    info = {k: esc(v) if v is not None else _DASH for k, v in check.info.items()}
    ok = view.t("ops.state.working")
    table = {
        "db": lambda: (
            ok if check.status == "ok" else view.t("ops.v.error", text=info["kind"])
        ),
        "migrations": lambda: (
            info["repo"]
            if check.status == "ok"
            else view.t("ops.v.migration_lag", **info)
        ),
        "migrations_skipped": lambda: view.t("ops.v.migration_skipped", **info),
        "webhook_off": lambda: view.t("ops.state.not_configured"),
        "webhook_error": lambda: view.t("ops.v.telegram", text=info["kind"]),
        "webhook_error_recent": lambda: view.t("ops.v.telegram", text=info["error"]),
        "webhook_missing": lambda: view.t("ops.v.webhook_missing"),
        "vault_off": lambda: view.t("ops.state.not_configured"),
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
        return view.row(icon, label, view.t("ops.state.no_data"))
    if prefix == "env" and check.status == "ok":
        return None
    return view.row(
        "warning" if check.status in _PROBLEM else icon, label, _value(check, view)
    )


def _ping_row(report, view: View) -> Row | None:
    """Ответ БД отдельным значением: «26 мс», а не «в норме, 26 мс»."""
    check = next((c for c in report.checks if c.name == "db"), None)
    if check is None or check.status != "ok" or check.info.get("ms") is None:
        return None
    return view.row("save", "db_ping", view.t("ops.v.ms", ms=esc(check.info["ms"])))


def _feature_rows(report, view: View) -> list[Row]:
    """По строке на переключаемую функцию в порядке реестра; значок — её эмодзи."""
    found = {
        c.name[len(CHECK_PREFIX) :]: c
        for c in report.checks
        if c.name.startswith(CHECK_PREFIX)
    }
    rows = []
    for spec in flags.REGISTRY:
        check = found.get(spec.name)
        if check is None:
            continue
        state = str(check.info.get("state"))
        icon = "warning" if state == ERROR else spec.icon
        rows.append(
            Row(icon, view.t(f"ops.fn.{spec.name}"), view.t(f"ops.state.{state}"))
        )
    return rows


def build(report, view: View):
    rows = [view.row("tag", "build", code(report.build))]
    for spec in _ROWS:
        if row := _row(report, view, *spec):
            rows.append(row)
        if spec[0] == "db" and (ping := _ping_row(report, view)):
            rows.append(ping)
    rows += _feature_rows(report, view)
    return panel(_DOT[report.status], view.t("ops.title.started"), rows)

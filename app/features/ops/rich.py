"""Сообщение о запуске и `/status`: короткий итог, полный список — в раскрывающемся блоке.

Сверху только то, что нужно всегда (сборка, миграция, БД) или требует внимания.

Слова статусов — единый словарь `ops.state.*` (работает, выключен, не настроен, нет сессий,
ошибка, нет данных)."""

from app.features.admin import flags
from app.features.ops.features import CHECK_PREFIX, ERROR, NO_DATA, WORKING
from app.features.ops.notice import Row, View, code, esc, panel

_DOT = {"ok": "ok", "degraded": "warn", "fail": "fail"}
_PROBLEM = {"warn", "fail"}
_DASH = "—"


def _value(check, view: View) -> str:
    """Текст строки по одной проверке."""
    info = {k: esc(v) if v is not None else _DASH for k, v in check.info.items()}
    ok = view.t("ops.state.working")
    if check.name == "db" and check.status == "ok" and "ms" in info:
        return view.t("ops.v.db_ok", ms=info["ms"])
    if check.name == "env":
        return view.t("ops.v.env_ok")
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
_ALWAYS = (("migrations", "migration", "refresh"), ("db", "db", "save"))
_SYSTEM = (
    ("webhook", "webhook", "link"),
    ("vault", "vault", "lock"),
    ("env", "env", "settings"),
)


def _find(report, prefix: str):
    """Проверка строки; из нескольких показываем проблемную."""
    found = [c for c in report.checks if c.name.startswith(prefix)]
    problem = next((c for c in found if c.status in _PROBLEM), None)
    return problem or (found[0] if found else None)


def _row(report, view: View, prefix: str, label: str, icon: str) -> Row | None:
    check = _find(report, prefix)
    if check is None:
        # без БД шифрование не проверялось
        if prefix != "vault":
            return None
        return view.row(icon, label, view.t("ops.state.no_data"))
    return view.row(
        "warning" if check.status in _PROBLEM else icon, label, _value(check, view)
    )


def _features(report) -> list[tuple]:
    """(спецификация, состояние) переключаемых функций в порядке реестра."""
    found = {
        c.name[len(CHECK_PREFIX) :]: str(c.info.get("state"))
        for c in report.checks
        if c.name.startswith(CHECK_PREFIX)
    }
    return [(spec, found[spec.name]) for spec in flags.REGISTRY if spec.name in found]


def _feature_row(view: View, spec, state: str) -> Row:
    icon = "warning" if state == ERROR else spec.icon
    return Row(icon, view.t(f"ops.fn.{spec.name}"), view.t(f"ops.state.{state}"))


def _summary_row(view: View, states: list[str]) -> Row:
    if all(state == NO_DATA for state in states):
        value = view.t("ops.state.no_data")
    else:
        value = view.t(
            "ops.v.functions", working=states.count(WORKING), total=len(states)
        )
    return view.row("functions", "functions", value)


def build(report, view: View):
    features = _features(report)
    rows = [view.row("tag", "build", code(report.build))]
    rows += [row for spec in _ALWAYS if (row := _row(report, view, *spec))]
    for spec in _SYSTEM:
        check = _find(report, spec[0])
        if check is not None and check.status in _PROBLEM:
            rows.append(_row(report, view, *spec))
    rows += [_feature_row(view, s, state) for s, state in features if state == ERROR]
    rows.append(_summary_row(view, [state for _, state in features]))
    full = [row for spec in _SYSTEM if (row := _row(report, view, *spec))]
    full += [_feature_row(view, s, state) for s, state in features]
    return panel(
        _DOT[report.status],
        view.t("ops.title.started"),
        rows,
        details=(view.t("ops.title.all"), full),
    )

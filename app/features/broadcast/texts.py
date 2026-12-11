"""Тексты отчёта и сводка сегмента (без aiogram): общие для бота и уведомлений."""

from datetime import UTC, datetime

from app.platform.i18n import t


def when(value, locale: str) -> str:
    if value is None:
        return "—"
    if isinstance(value, int | float):
        value = datetime.fromtimestamp(value, UTC)
    return value.astimezone(UTC).strftime("%d.%m %H:%M")


def eta(seconds: int, locale: str) -> str:
    if seconds < 90:
        return t("bc.eta.sec", locale, n=max(seconds, 1))
    return t("bc.eta.min", locale, n=round(seconds / 60))


def report(rep: dict, locale: str) -> str:
    lines = [
        t(
            "bc.report.head",
            locale,
            id=rep["id"],
            title=rep["title"] or "—",
            status=t(f"bc.status.{rep['status']}", locale),
            test="🧪 " if rep["dry_run"] else "",
        ),
        t(
            "bc.report.counts",
            locale,
            total=rep["total"],
            sent=rep["sent"],
            blocked=rep["blocked"],
            failed=rep["failed"],
            skipped=rep["skipped"],
            pending=rep["pending"],
        ),
    ]
    if rep["rich_fallback"]:
        lines.append(t("bc.report.rich", locale, n=rep["rich_fallback"]))
    if rep["status"] == "running" and rep["pending"]:
        lines.append(t("bc.report.eta", locale, eta=eta(rep["eta_seconds"], locale)))
    if rep["status"] == "scheduled" and rep["scheduled_at"]:
        lines.append(t("bc.report.at", locale, at=when(rep["scheduled_at"], locale)))
    if rep["status"] == "paused" and rep["pause_reason"]:
        lines.append(t("bc.report.paused", locale, reason=rep["pause_reason"]))
    if rep["would_send"] is not None:
        lines.append(t("bc.report.would", locale, n=rep["would_send"]))
    for b in rep["buttons"]:
        if b["kind"] == "cb":
            lines.append(t("bc.report.click", locale, text=b["text"], n=b["clicks"]))
    return "\n".join(lines)


def segment_line(seg: dict, locale: str) -> str:
    """Короткое описание сегмента одной строкой."""
    mode = seg.get("mode", "filter")
    parts = [t(f"bc.seg.mode.{mode}", locale)]
    if seg.get("promo"):
        parts.append(t("bc.seg.promo", locale))
    if seg.get("languages"):
        parts.append(t("bc.seg.lang", locale, v=", ".join(seg["languages"])))
    if seg.get("plans"):
        parts.append(t("bc.seg.plan", locale, v=", ".join(seg["plans"])))
    if seg.get("sources"):
        parts.append(t("bc.seg.src", locale, v=", ".join(seg["sources"])))
    if seg.get("labels"):
        parts.append(t("bc.seg.label", locale, v=", ".join(seg["labels"])))
    if seg.get("active_days"):
        parts.append(t("bc.seg.active", locale, n=seg["active_days"]))
    if seg.get("inactive_days"):
        parts.append(t("bc.seg.inactive", locale, n=seg["inactive_days"]))
    if seg.get("connected") is not None:
        parts.append(
            t("bc.seg.conn.yes" if seg["connected"] else "bc.seg.conn.no", locale)
        )
    if seg.get("prev"):
        parts.append(
            t(
                "bc.seg.prev",
                locale,
                id=seg["prev"]["id"],
                o=t(f"bc.outcome.{seg['prev']['outcome']}", locale),
            )
        )
    if seg.get("sample_percent"):
        parts.append(t("bc.seg.sample", locale, n=seg["sample_percent"]))
    if seg.get("include"):
        parts.append(t("bc.seg.include", locale, n=len(seg["include"])))
    if seg.get("exclude"):
        parts.append(t("bc.seg.exclude", locale, n=len(seg["exclude"])))
    return " · ".join(parts)


def preview_text(info: dict, locale: str) -> str:
    auto = info["auto_excluded"]
    lines = [t("bc.preview.count", locale, n=info["count"])]
    if info["by_language"]:
        lines.append(
            t(
                "bc.preview.langs",
                locale,
                v=", ".join(f"{k} {v}" for k, v in sorted(info["by_language"].items())),
            )
        )
    if info["by_plan"]:
        lines.append(
            t(
                "bc.preview.plans",
                locale,
                v=", ".join(f"{k} {v}" for k, v in sorted(info["by_plan"].items())),
            )
        )
    if any(auto.values()) or info["manual_excluded"] or info["sampled_out"]:
        lines.append(
            t(
                "bc.preview.excluded",
                locale,
                banned=auto["banned"],
                frozen=auto["frozen"],
                blocked=auto["blocked"],
                manual=info["manual_excluded"],
                sampled=info["sampled_out"],
            )
        )
    if "opted_out" in auto:  # рекламная рассылка
        lines.append(
            t(
                "bc.preview.promo",
                locale,
                opted_out=auto["opted_out"],
                no_consent=auto["no_consent"],
            )
        )
    for u in info["sample"][:10]:
        who = f"@{u['username']}" if u["username"] else (u["name"] or "—")
        lines.append(f"• <code>{u['user_id']}</code> {who} · {u['language']}")
    return "\n".join(lines)

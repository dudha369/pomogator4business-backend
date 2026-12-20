"""Рассылки: создание, проверка, запуск, пауза, отмена, повтор, dry-run, отчёт. Без aiogram.

Правила как у остальной админки: роль проверяется свежо на каждом действии
(`admin.service.authorize`), действие и строка `admin_audit` — одна транзакция, в журнал
идут только id, сегмент, числа и сроки (текст рассылки не пишется). Права: `broadcast` —
root и admin, просмотр (`view`) — все роли.

Запуск всегда идёт одним путём: `start` ставит статус `scheduled`, а воркер (`sender`)
превращает его в `running`, когда подошло время: фиксирует получателей и начинает слать.
Так «сейчас» и «по расписанию» — один и тот же код."""

import time
from datetime import UTC, datetime

from tortoise.expressions import F
from tortoise.transactions import in_transaction

from app.features.admin import service as admin
from app.features.broadcast import content, segments, wake
from app.features.broadcast.models import Broadcast, BroadcastClick, BroadcastDelivery
from config import settings

EDITABLE = ("draft",)
ACTIVE = ("scheduled", "running", "paused")


class BroadcastError(admin.AdminError):
    """code — как у AdminError (not_found | conflict | bad_request | forbidden…);
    reason — что именно не так (для интерфейса)."""

    def __init__(self, code: str, reason: str | None = None):
        super().__init__(code)
        self.reason = reason or code


def _now() -> datetime:
    return datetime.now(UTC)


async def _get(
    broadcast_id: int, *, statuses: tuple[str, ...] | None = None
) -> Broadcast:
    row = await Broadcast.get_or_none(id=broadcast_id)
    if row is None:
        raise BroadcastError("not_found")
    if statuses is not None and row.status not in statuses:
        raise BroadcastError("conflict", f"status_{row.status}")
    return row


def _checked(
    fmt: str, body: dict, buttons: list, segment: dict
) -> tuple[dict, list, dict]:
    try:
        clean_body = content.validate_body(fmt, body)
        clean_buttons = content.validate_buttons(buttons)
        seg = segments.parse(segment)
    except content.ContentError as exc:
        raise BroadcastError("bad_request", exc.code) from exc
    except segments.SegmentError as exc:
        raise BroadcastError("bad_request", exc.code) from exc
    except ValueError as exc:  # pydantic: неверные типы в сегменте
        raise BroadcastError("bad_request", "invalid_segment") from exc
    # дополнительные ключи сегмента (origin_id у dry-run) сохраняем как есть
    extra = {k: v for k, v in (segment or {}).items() if k == "origin_id"}
    return clean_body, clean_buttons, seg.model_dump(mode="json") | extra


async def create(
    actor: int,
    *,
    title: str,
    fmt: str,
    body: dict,
    buttons: list | None = None,
    segment: dict | None = None,
) -> int:
    await admin.authorize(actor, "broadcast")
    body, buttons, segment = _checked(
        fmt, body, buttons or [], segment or {"mode": "all"}
    )
    async with in_transaction():
        row = await Broadcast.create(
            title=(title or "").strip()[:80],
            format=fmt,
            body=body,
            buttons=buttons,
            segment=segment,
            created_by=actor,
        )
        await admin.audit(actor, "broadcast_create", id=row.id, format=fmt)
    return row.id


async def update(
    actor: int,
    broadcast_id: int,
    *,
    title: str | None = None,
    fmt: str | None = None,
    body: dict | None = None,
    buttons: list | None = None,
    segment: dict | None = None,
) -> None:
    await admin.authorize(actor, "broadcast")
    row = await _get(broadcast_id, statuses=EDITABLE)
    fmt = fmt or row.format
    clean_body, clean_buttons, clean_seg = _checked(
        fmt,
        row.body if body is None else body,
        row.buttons if buttons is None else buttons,
        row.segment if segment is None else segment,
    )
    async with in_transaction():
        await Broadcast.filter(id=broadcast_id, status="draft").update(
            title=row.title if title is None else title.strip()[:80],
            format=fmt,
            body=clean_body,
            buttons=clean_buttons,
            segment=clean_seg,
        )
        await admin.audit(actor, "broadcast_update", id=broadcast_id)


async def delete(actor: int, broadcast_id: int) -> None:
    await admin.authorize(actor, "broadcast")
    await _get(broadcast_id, statuses=EDITABLE)
    async with in_transaction():
        await Broadcast.filter(id=broadcast_id, status="draft").delete()
        await admin.audit(actor, "broadcast_delete", id=broadcast_id)


async def preview(broadcast_id: int, *, segment: dict | None = None) -> dict:
    """Число получателей, разбивка и первые получатели. Видят все роли (метаданные)."""
    row = await _get(broadcast_id)
    try:
        seg = segments.parse(row.segment if segment is None else segment)
        return await segments.preview(seg, salt=row.id)
    except segments.SegmentError as exc:
        raise BroadcastError("bad_request", exc.code) from exc


async def recipients(broadcast_id: int, *, offset: int, limit: int) -> list[dict]:
    row = await _get(broadcast_id)
    try:
        return await segments.page(
            segments.parse(row.segment), salt=row.id, offset=offset, limit=limit
        )
    except segments.SegmentError as exc:
        raise BroadcastError("bad_request", exc.code) from exc


async def start(
    actor: int, broadcast_id: int, *, scheduled_at: int | None = None
) -> dict:
    """draft -> scheduled. Получатели фиксируются, когда воркер запустит рассылку."""
    await admin.authorize(actor, "broadcast")
    row = await _get(broadcast_id, statuses=EDITABLE)
    if scheduled_at is not None and scheduled_at < time.time() - 60:
        raise BroadcastError("bad_request", "past")
    info = await preview(broadcast_id)
    if info["count"] == 0:
        raise BroadcastError("bad_request", "no_recipients")
    async with in_transaction():
        changed = await Broadcast.filter(id=broadcast_id, status="draft").update(
            status="scheduled", scheduled_at=scheduled_at
        )
        if not changed:
            raise BroadcastError("conflict", "status_changed")
        await admin.audit(
            actor,
            "broadcast_start",
            id=broadcast_id,
            count=info["count"],
            scheduled_at=scheduled_at,
            segment=row.segment,
        )
    wake.nudge()  # после коммита: воркер увидит `scheduled`
    return info


async def pause(actor: int, broadcast_id: int) -> None:
    await admin.authorize(actor, "broadcast")
    async with in_transaction():
        n = await Broadcast.filter(id=broadcast_id, status="running").update(
            status="paused", pause_reason=None
        )
        if not n:
            raise BroadcastError("conflict", "not_running")
        await admin.audit(actor, "broadcast_pause", id=broadcast_id)


async def resume(actor: int, broadcast_id: int) -> None:
    await admin.authorize(actor, "broadcast")
    async with in_transaction():
        n = await Broadcast.filter(id=broadcast_id, status="paused").update(
            status="running", pause_reason=None
        )
        if not n:
            raise BroadcastError("conflict", "not_paused")
        await admin.audit(actor, "broadcast_resume", id=broadcast_id)
    wake.nudge()


async def cancel(actor: int, broadcast_id: int) -> int:
    """Отмена: непришедшим ставится `skipped`; уже отправленное не отзывается."""
    await admin.authorize(actor, "broadcast")
    async with in_transaction():
        n = await Broadcast.filter(
            id=broadcast_id, status__in=("draft", *ACTIVE)
        ).update(status="cancelled", finished_at=_now())
        if not n:
            raise BroadcastError("conflict", "not_cancellable")
        skipped = await BroadcastDelivery.filter(
            broadcast_id=broadcast_id, status__in=("pending", "sending")
        ).update(status="skipped", error="cancelled")
        await Broadcast.filter(id=broadcast_id).update(skipped=F("skipped") + skipped)
        await admin.audit(actor, "broadcast_cancel", id=broadcast_id, skipped=skipped)
    wake.nudge()
    return skipped


async def retry_failed(actor: int, broadcast_id: int) -> int:
    """Повтор только неудачным (`failed`); заблокировавшие бота не повторяются."""
    await admin.authorize(actor, "broadcast")
    await _get(broadcast_id, statuses=("done", "paused"))
    async with in_transaction():
        n = await BroadcastDelivery.filter(
            broadcast_id=broadcast_id, status="failed"
        ).update(status="pending", error=None)
        if not n:
            raise BroadcastError("conflict", "nothing_to_retry")
        await Broadcast.filter(id=broadcast_id).update(
            status="running", failed=F("failed") - n, finished_at=None
        )
        await admin.audit(actor, "broadcast_retry", id=broadcast_id, count=n)
    wake.nudge()
    return n


async def dry_run(actor: int, broadcast_id: int) -> tuple[int, int]:
    """Полный прогон по настоящему пути на одного получателя — самого администратора.

    Создаётся копия с `dry_run=True`; воркер, лимитер, отчёт, пауза и отмена те же.
    Возвращает (id копии, сколько получателей дал бы настоящий сегмент)."""
    await admin.authorize(actor, "broadcast")
    row = await _get(broadcast_id)
    would = (await preview(broadcast_id))["count"]
    async with in_transaction():
        clone = await Broadcast.create(
            title=f"🧪 {row.title}"[:80],
            format=row.format,
            body=row.body,
            buttons=row.buttons,
            segment={"mode": "list", "include": [actor], "origin_id": row.id},
            dry_run=True,
            status="scheduled",
            created_by=actor,
        )
        await admin.audit(
            actor, "broadcast_dry_run", id=clone.id, origin=row.id, would_send=would
        )
    wake.nudge()
    return clone.id, would


# --- воркер: активация и учёт ---------------------------------------------------------------


async def materialize(row: Broadcast) -> int:
    """Фиксирует получателей. Вызывает воркер при переходе scheduled -> running."""
    seg = segments.parse(row.segment)
    res = await segments.resolve(seg, salt=row.id)
    for i in range(0, len(res.ids), 1000):
        await BroadcastDelivery.bulk_create(
            [
                BroadcastDelivery(broadcast_id=row.id, user_id=uid)
                for uid in res.ids[i : i + 1000]
            ],
            ignore_conflicts=True,
        )
    await Broadcast.filter(id=row.id).update(total=len(res.ids))
    return len(res.ids)


async def activate_due(now: float | None = None) -> list[Broadcast]:
    """scheduled, чьё время пришло -> running (атомарно, второй процесс не перехватит)."""
    now = time.time() if now is None else now
    out: list[Broadcast] = []
    for row in await Broadcast.filter(status="scheduled"):
        if row.scheduled_at is not None and row.scheduled_at > now:
            continue
        claimed = await Broadcast.filter(id=row.id, status="scheduled").update(
            status="running", started_at=_now()
        )
        if claimed:
            out.append(row)
    return out


async def finish_if_done(broadcast_id: int) -> bool:
    left = await BroadcastDelivery.filter(
        broadcast_id=broadcast_id, status__in=("pending", "sending")
    ).exists()
    if left:
        return False
    n = await Broadcast.filter(id=broadcast_id, status="running").update(
        status="done", finished_at=_now()
    )
    return bool(n)


# --- чтение ---------------------------------------------------------------------------------


async def _click_counts(broadcast_id: int, stored: dict) -> dict[int, int]:
    counts = {int(k): int(v) for k, v in (stored or {}).items() if str(k).isdigit()}
    live: dict[int, int] = {}
    for btn in await BroadcastClick.filter(broadcast_id=broadcast_id).values_list(
        "btn", flat=True
    ):
        live[btn] = live.get(btn, 0) + 1
    return {**counts, **live}


async def report(broadcast_id: int) -> dict:
    row = await _get(broadcast_id)
    pending = await BroadcastDelivery.filter(
        broadcast_id=broadcast_id, status__in=("pending", "sending")
    ).count()
    clicks = await _click_counts(broadcast_id, row.clicks)
    buttons = [
        {"n": i, "text": b["text"], "kind": b["kind"], "clicks": clicks.get(i, 0)}
        for i, b in enumerate(content.flat_buttons(row.buttons))
    ]
    out = {
        "id": row.id,
        "title": row.title,
        "format": row.format,
        "status": row.status,
        "dry_run": row.dry_run,
        "total": row.total,
        "sent": row.sent,
        "blocked": row.blocked,
        "failed": row.failed,
        "skipped": row.skipped,
        "pending": pending,
        "rich_fallback": row.rich_fallback,
        "pause_reason": row.pause_reason,
        "created_by": row.created_by,
        "created_at": row.created_at,
        "scheduled_at": row.scheduled_at,
        "started_at": row.started_at,
        "finished_at": row.finished_at,
        "eta_seconds": round(pending / max(settings.BROADCAST_RATE_PER_SEC, 1)),
        "buttons": buttons,
        "would_send": None,
    }
    origin = (row.segment or {}).get("origin_id")
    if row.dry_run and origin:
        try:
            out["would_send"] = (await preview(origin))["count"]
        except BroadcastError:
            out["would_send"] = None
    return out


async def view(broadcast_id: int) -> dict:
    """Рассылка целиком (для редактора)."""
    row = await _get(broadcast_id)
    return {
        "id": row.id,
        "title": row.title,
        "format": row.format,
        "body": row.body,
        "buttons": row.buttons,
        "segment": row.segment,
        "status": row.status,
        "dry_run": row.dry_run,
        "scheduled_at": row.scheduled_at,
    }


async def listing(limit: int = 30) -> list[dict]:
    rows = await Broadcast.all().order_by("-id").limit(limit)
    return [
        {
            "id": r.id,
            "title": r.title,
            "format": r.format,
            "status": r.status,
            "dry_run": r.dry_run,
            "total": r.total,
            "sent": r.sent,
            "blocked": r.blocked,
            "failed": r.failed,
            "created_at": r.created_at,
            "scheduled_at": r.scheduled_at,
        }
        for r in rows
    ]

"""REST рассылок: `/api/admin/broadcasts*` и `/api/admin/announcement` (задача 31).

Права: просмотр — все роли персонала, остальное — `broadcast` (root и admin); не персонал
получает 404 (`need`). Опасное (запуск, отмена, удаление) — только с `confirm=true`."""

import time
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request

from app.features.admin.api import Staff, need
from app.features.broadcast import actions, announce, segments, service
from app.features.broadcast import schemas as s
from app.platform.api.errors import ApiErrorCode, api_error

router = APIRouter()

DEP_VIEW = Depends(need("view"))
DEP_BROADCAST = Depends(need("broadcast"))


def _error(exc: service.BroadcastError):
    if exc.code == "forbidden":
        return api_error(403, ApiErrorCode.admin_forbidden)
    if exc.code == "rate_limited":
        return api_error(429, ApiErrorCode.rate_limited, retry_after=60)
    if exc.code == "not_found":
        return api_error(404, ApiErrorCode.not_found)
    if exc.code == "conflict":
        return api_error(
            409, ApiErrorCode.conflict, reason=getattr(exc, "reason", exc.code)
        )
    return api_error(
        400, ApiErrorCode.bad_request, reason=getattr(exc, "reason", exc.code)
    )


async def _run(coro):
    try:
        return await coro
    except (
        service.admin.AdminError
    ) as exc:  # и BroadcastError, и ошибки admin.authorize
        raise _error(exc) from exc


def _confirmed(ok: bool) -> None:
    if not ok:
        raise api_error(400, ApiErrorCode.bad_request, reason="confirm_required")


@router.get("/admin/broadcasts", response_model=list[s.BroadcastRowOut])
async def list_broadcasts(_: Staff = DEP_VIEW):
    return await service.listing()


@router.post("/admin/broadcasts", response_model=s.BroadcastIdOut)
async def create_broadcast(body: s.BroadcastIn, staff: Staff = DEP_BROADCAST):
    new_id = await _run(
        service.create(
            staff.id,
            title=body.title,
            fmt=body.format,
            body=body.body,
            buttons=body.buttons,
            segment=body.segment,
        )
    )
    return {"id": new_id}


@router.post("/admin/broadcasts/media", response_model=s.BroadcastMediaOut)
async def upload_media(request: Request, name: str = "", staff: Staff = DEP_BROADCAST):
    """Файл сырым телом запроса (без multipart): Content-Type — тип файла, `?name=` — имя."""
    if int(request.headers.get("content-length") or 0) > actions.MAX_UPLOAD:
        raise api_error(400, ApiErrorCode.bad_request, reason="bad_size")
    data = await request.body()
    return await _run(
        actions.upload_media(
            staff.id,
            data,
            request.headers.get("content-type", "application/octet-stream"),
            name,
        )
    )


@router.post("/admin/broadcasts/resolve-users", response_model=s.BroadcastResolveOut)
async def resolve_users(body: s.BroadcastResolveIn, _: Staff = DEP_VIEW):
    ids, unknown = await segments.resolve_users(body.tokens)
    return {"ids": ids, "unknown": unknown}


@router.get("/admin/broadcasts/{broadcast_id}", response_model=s.BroadcastDetailOut)
async def get_broadcast(broadcast_id: int, _: Staff = DEP_VIEW):
    view = await _run(service.view(broadcast_id))
    return {**view, "report": await _run(service.report(broadcast_id))}


@router.put("/admin/broadcasts/{broadcast_id}", response_model=s.BroadcastIdOut)
async def update_broadcast(
    broadcast_id: int, body: s.BroadcastPatchIn, staff: Staff = DEP_BROADCAST
):
    await _run(
        service.update(
            staff.id,
            broadcast_id,
            title=body.title,
            fmt=body.format,
            body=body.body,
            buttons=body.buttons,
            segment=body.segment,
        )
    )
    return {"id": broadcast_id}


@router.delete("/admin/broadcasts/{broadcast_id}", response_model=s.BroadcastIdOut)
async def delete_broadcast(broadcast_id: int, staff: Staff = DEP_BROADCAST):
    await _run(service.delete(staff.id, broadcast_id))
    return {"id": broadcast_id}


@router.post(
    "/admin/broadcasts/{broadcast_id}/preview", response_model=s.BroadcastPreviewOut
)
async def preview_broadcast(
    broadcast_id: int, body: s.BroadcastPreviewIn, _: Staff = DEP_VIEW
):
    return await _run(service.preview(broadcast_id, segment=body.segment))


@router.get(
    "/admin/broadcasts/{broadcast_id}/recipients",
    response_model=list[s.BroadcastRecipientOut],
)
async def recipients(
    broadcast_id: int,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    _: Staff = DEP_VIEW,
):
    return await _run(service.recipients(broadcast_id, offset=offset, limit=limit))


@router.post("/admin/broadcasts/{broadcast_id}/test", response_model=s.BroadcastTestOut)
async def test_broadcast(broadcast_id: int, staff: Staff = DEP_BROADCAST):
    return {"outcome": await _run(actions.send_test(staff.id, broadcast_id))}


@router.post(
    "/admin/broadcasts/{broadcast_id}/dry-run", response_model=s.BroadcastDryRunOut
)
async def dry_run(broadcast_id: int, staff: Staff = DEP_BROADCAST):
    clone, would = await _run(service.dry_run(staff.id, broadcast_id))
    return {"id": clone, "would_send": would}


@router.post(
    "/admin/broadcasts/{broadcast_id}/start", response_model=s.BroadcastPreviewOut
)
async def start_broadcast(
    broadcast_id: int, body: s.BroadcastStartIn, staff: Staff = DEP_BROADCAST
):
    _confirmed(body.confirm)
    return await _run(
        service.start(staff.id, broadcast_id, scheduled_at=body.scheduled_at)
    )


@router.post("/admin/broadcasts/{broadcast_id}/pause", response_model=s.BroadcastIdOut)
async def pause_broadcast(broadcast_id: int, staff: Staff = DEP_BROADCAST):
    await _run(service.pause(staff.id, broadcast_id))
    return {"id": broadcast_id}


@router.post("/admin/broadcasts/{broadcast_id}/resume", response_model=s.BroadcastIdOut)
async def resume_broadcast(broadcast_id: int, staff: Staff = DEP_BROADCAST):
    await _run(service.resume(staff.id, broadcast_id))
    return {"id": broadcast_id}


@router.post(
    "/admin/broadcasts/{broadcast_id}/cancel", response_model=s.BroadcastCountOut
)
async def cancel_broadcast(
    broadcast_id: int, body: s.BroadcastConfirmIn, staff: Staff = DEP_BROADCAST
):
    _confirmed(body.confirm)
    return {"count": await _run(service.cancel(staff.id, broadcast_id))}


@router.post(
    "/admin/broadcasts/{broadcast_id}/retry", response_model=s.BroadcastCountOut
)
async def retry_broadcast(broadcast_id: int, staff: Staff = DEP_BROADCAST):
    return {"count": await _run(service.retry_failed(staff.id, broadcast_id))}


# --- объявление ----------------------------------------------------------------------------


@router.get("/admin/announcement", response_model=s.AnnouncementOut)
async def get_announcement(_: Staff = DEP_VIEW):
    raw = await announce.get() or {}
    return {
        "texts": raw.get("texts", {}),
        "until": raw.get("until"),
        "starts_at": raw.get("starts_at"),
        "active": announce._active(raw, time.time()),
    }


@router.put("/admin/announcement", response_model=s.AnnouncementOut)
async def put_announcement(body: s.AnnouncementIn, staff: Staff = DEP_BROADCAST):
    await _run(
        announce.set_announcement(
            staff.id, body.texts, until=body.until, starts_at=body.starts_at
        )
    )
    return await get_announcement(staff)


@router.delete("/admin/announcement", response_model=s.AnnouncementOut)
async def delete_announcement(staff: Staff = DEP_BROADCAST):
    await _run(announce.clear(staff.id))
    return await get_announcement(staff)

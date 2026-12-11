"""REST админ-панели: `/api/admin/*`. Роль проверяется на сервере на КАЖДОМ запросе
(не скрытием кнопок). Только метаданные; содержимое переписок не читается."""

from dataclasses import dataclass

from fastapi import APIRouter, Depends, Query

from app.features.admin import flags, gate, service, users
from app.features.admin import schemas as s
from app.features.admin.roles import PERMS, can, role_of
from app.platform.api.deps import require_user, require_user_any
from app.platform.api.errors import ApiErrorCode, api_error

router = APIRouter()


@dataclass
class Staff:
    id: int
    role: str


def need(perm: str):
    """Зависимость: не персонал — 404 (существование панели не раскрываем), роли не хватает
    прав — 403 `admin_forbidden` (не закрывает приложение, в отличие от `not_allowed`).
    """

    async def dep(user: dict = Depends(require_user)) -> Staff:
        role = await role_of(user["id"])
        if role is None:
            raise api_error(404, ApiErrorCode.not_found)
        if not can(role, perm):
            raise api_error(403, ApiErrorCode.admin_forbidden)
        return Staff(user["id"], role)

    return dep


def _error(exc: service.AdminError):
    code = exc.code
    if code == "forbidden":
        return api_error(403, ApiErrorCode.admin_forbidden)
    if code == "rate_limited":
        return api_error(429, ApiErrorCode.rate_limited, retry_after=60)
    if code == "not_found":
        return api_error(404, ApiErrorCode.not_found)
    if code in ("self", "staff_target", "conflict", "trusted"):
        return api_error(409, ApiErrorCode.conflict, reason=code)
    return api_error(400, ApiErrorCode.bad_request, reason=code)


async def _run(coro):
    try:
        return await coro
    except service.AdminError as exc:
        raise _error(exc) from exc


def _confirmed(body: s.AdminConfirm) -> None:
    if not body.confirm:
        raise api_error(400, ApiErrorCode.bad_request, reason="confirm_required")


def _maintenance_out(m: flags.Maintenance | None) -> dict | None:
    return None if m is None else vars(m)


# зависимости по правам: объявлены один раз (ruff B008)
DEP_ACCESS = Depends(need("access"))
DEP_ADMINS = Depends(need("admins"))
DEP_AMNESTY = Depends(need("amnesty"))
DEP_BAN = Depends(need("ban"))
DEP_CONNECTIONS = Depends(need("connections"))
DEP_FEATURES = Depends(need("features"))
DEP_FREEZE = Depends(need("freeze"))
DEP_UNFREEZE = Depends(need("unfreeze"))
DEP_LABEL = Depends(need("label"))
DEP_MAINTENANCE = Depends(need("maintenance"))
DEP_NOTE = Depends(need("note"))
DEP_UNBAN = Depends(need("unban"))
DEP_VIEW = Depends(need("view"))
DEP_WARN = Depends(need("warn"))


# --- общее ---------------------------------------------------------------------------------


@router.get("/admin/me", response_model=s.AdminMeOut)
async def me(user: dict = Depends(require_user)):
    """Роль текущего пользователя; для остальных `role=null` (200: страница не должна падать)."""
    role = await role_of(user["id"])
    return {"role": role, "permissions": sorted(p for p in PERMS if can(role, p))}


@router.get("/app-status", response_model=s.AdminAppStatusOut)
async def app_status(user: dict = Depends(require_user_any)):
    """Баннер планового перерыва и выключенные функции — для любого пользователя."""
    off = [
        name
        for name in flags.FEATURES
        if await gate.feature_block(name, user["id"]) is not None
    ]
    from app.features.broadcast import (
        announce,
    )  # лениво: broadcast импортирует admin.api
    from db.models.user_locale import get_locale

    return {
        "maintenance": _maintenance_out(await flags.maintenance()),
        "features_off": off,
        "announcement": await announce.current(await get_locale(user["id"])),
    }


@router.get("/admin/overview", response_model=s.AdminOverviewOut)
async def overview(_: Staff = DEP_VIEW):
    return {
        **await users.overview(),
        "maintenance": _maintenance_out(await flags.maintenance()),
        "access": await flags.access(),
        "features": [{"name": n, **await flags.feature(n)} for n in flags.FEATURES],
    }


# --- пользователи ---------------------------------------------------------------------------


@router.get("/admin/users", response_model=s.AdminUsersOut)
async def list_users(
    q: str | None = None,
    banned: bool | None = None,
    label: str | None = None,
    source: str | None = None,
    plan: str | None = None,
    active_days: int | None = Query(default=None, ge=1, le=365),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=users.PAGE, ge=1, le=100),
    _: Staff = DEP_VIEW,
):
    return await users.listing(
        q=q,
        banned=banned,
        label=label,
        source=source,
        plan=plan,
        active_days=active_days,
        offset=offset,
        limit=limit,
    )


@router.get("/admin/users/{user_id}", response_model=s.AdminUserCardOut)
async def user_card(user_id: int, _: Staff = DEP_VIEW):
    card = await users.card(user_id)
    if card is None:
        raise api_error(404, ApiErrorCode.not_found)
    return card


@router.post("/admin/users/{user_id}/ban", response_model=s.AdminBanResultOut)
async def ban(user_id: int, body: s.AdminBanIn, who: Staff = DEP_BAN):
    _confirmed(body)
    ban_id = await _run(
        service.ban(who.id, user_id, reason=body.reason, until=body.until)
    )
    return {"id": ban_id}


@router.post("/admin/users/{user_id}/unban", response_model=s.AdminCountOut)
async def unban(user_id: int, who: Staff = DEP_UNBAN):
    return {"count": await _run(service.unban(who.id, user_id))}


@router.post("/admin/users/{user_id}/freeze", response_model=s.AdminFreezeResultOut)
async def freeze(user_id: int, body: s.AdminFreezeIn, who: Staff = DEP_FREEZE):
    from app.features.security import actions

    until = await _run(
        actions.freeze(who.id, user_id, hours=body.hours, reason=body.reason)
    )
    return {"until": until}


@router.post("/admin/users/{user_id}/unfreeze", response_model=s.AdminCountOut)
async def unfreeze(user_id: int, who: Staff = DEP_UNFREEZE):
    from app.features.security import actions

    return {"count": await _run(actions.unfreeze(who.id, user_id))}


@router.post("/admin/users/{user_id}/warn", response_model=s.AdminWarnOut)
async def warn(user_id: int, body: s.AdminWarnIn, who: Staff = DEP_WARN):
    return await _run(service.warn(who.id, user_id, body.reason))


@router.put("/admin/users/{user_id}/note", response_model=s.AdminOkOut)
async def note(user_id: int, body: s.AdminNoteIn, who: Staff = DEP_NOTE):
    await _run(service.set_note(who.id, user_id, body.note))
    return {"ok": True}


@router.put("/admin/users/{user_id}/labels/{label}", response_model=s.AdminOkOut)
async def label(user_id: int, label: str, body: s.AdminLabelIn, who: Staff = DEP_LABEL):
    await _run(service.set_label(who.id, user_id, label, body.on))
    return {"ok": True}


@router.post("/admin/users/{user_id}/disconnect-userbot", response_model=s.AdminOkOut)
async def disconnect_userbot(
    user_id: int, body: s.AdminConfirm, who: Staff = DEP_CONNECTIONS
):
    _confirmed(body)
    await _run(service.disconnect_userbot(who.id, user_id))
    return {"ok": True}


@router.post("/admin/users/{user_id}/disconnect-mirror", response_model=s.AdminOkOut)
async def disconnect_mirror(
    user_id: int, body: s.AdminConfirm, who: Staff = DEP_CONNECTIONS
):
    _confirmed(body)
    await _run(service.disconnect_mirror(who.id, user_id))
    return {"ok": True}


@router.post("/admin/users/{user_id}/reset-alerts", response_model=s.AdminCountOut)
async def reset_alerts(user_id: int, who: Staff = DEP_CONNECTIONS):
    return {"count": await _run(service.reset_alerts(who.id, user_id))}


@router.post("/admin/users/{user_id}/reset-counters", response_model=s.AdminCountOut)
async def reset_counters(user_id: int, who: Staff = DEP_CONNECTIONS):
    return {"count": await _run(service.reset_counters(who.id, user_id))}


@router.post("/admin/amnesty", response_model=s.AdminCountOut)
async def amnesty(body: s.AdminConfirm, who: Staff = DEP_AMNESTY):
    """Амнистия: разбанить всех. Только с `confirm=true`."""
    _confirmed(body)
    return {"count": await _run(service.amnesty(who.id))}


# --- перерыв, доступ, функции ---------------------------------------------------------------


@router.put("/admin/maintenance", response_model=s.AdminOkOut)
async def set_maintenance(body: s.AdminMaintenanceIn, who: Staff = DEP_MAINTENANCE):
    _confirmed(body)
    await _run(
        service.set_maintenance(
            who.id,
            body.mode,
            text=body.text,
            starts_at=body.starts_at,
            until=body.until,
        )
    )
    return {"ok": True}


@router.put("/admin/access", response_model=s.AdminOkOut)
async def set_access(body: s.AdminAccessIn, who: Staff = DEP_ACCESS):
    await _run(service.set_access(who.id, body.mode, body.new_per_day))
    return {"ok": True}


@router.put("/admin/features/{name}", response_model=s.AdminOkOut)
async def set_feature(name: str, body: s.AdminFeatureIn, who: Staff = DEP_FEATURES):
    if body.mode != "on":
        _confirmed(body)
    await _run(service.set_feature(who.id, name, body.mode, body.reason))
    return {"ok": True}


# --- администраторы и журнал ---------------------------------------------------------------


@router.get("/admin/admins", response_model=list[s.AdminRow])
async def list_admins(_: Staff = DEP_VIEW):
    return await users.admins()


@router.put("/admin/admins/{user_id}", response_model=s.AdminOkOut)
async def set_admin(user_id: int, body: s.AdminRoleIn, who: Staff = DEP_ADMINS):
    _confirmed(body)
    await _run(service.appoint(who.id, user_id, body.role))
    return {"ok": True}


@router.delete("/admin/admins/{user_id}", response_model=s.AdminOkOut)
async def remove_admin(user_id: int, who: Staff = DEP_ADMINS):
    await _run(service.dismiss(who.id, user_id))
    return {"ok": True}


@router.get("/admin/audit", response_model=list[s.AdminAuditOut])
async def audit(
    actor: int | None = None,
    target: int | None = None,
    action: str | None = None,
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=users.PAGE, ge=1, le=100),
    _: Staff = DEP_VIEW,
):
    return await users.audit_log(
        actor=actor, target=target, action=action, offset=offset, limit=limit
    )


# режим тестирования (задача 37): отдельный файл, чтобы не раздувать этот; импорт в конце,
# потому что `api_test` берёт отсюда `need`, `_run` и `_confirmed`
from app.features.admin.api_test import router as _test_router  # noqa: E402

# маршруты добавляются в тот же роутер плоско: тесты обходят `router.routes` (не вложенные роутеры)
router.routes.extend(_test_router.routes)

from app.features.admin.api_plans import router as _plans_router  # noqa: E402

router.routes.extend(_plans_router.routes)

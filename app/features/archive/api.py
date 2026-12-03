import urllib.parse
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel

from app.features.archive.api_delete import router as delete_router
from app.features.archive.api_export import router as export_router
from app.features.archive.api_rules import router as rules_router
from app.features.archive.media import attach_media_info, content_type, load_media
from app.features.archive.prefs import (
    ALBUM_STYLES,
    RICH_KINDS,
    load_prefs,
    update_prefs,
)
from app.features.archive.queries import get_archive_page
from app.features.archive.scope import ArchiveScope, archive_scope

router = APIRouter()


class SnapshotView(BaseModel):
    """Снимок сообщения для интерфейса (без raw_json и file_id — файл через /media)."""

    kind: str | None
    text: str | None
    entities: list[dict[str, Any]] | None
    show_caption_above: bool
    has_spoiler: bool
    has_file: bool
    file_size: int | None
    too_large: bool
    mime: str | None
    file_name: str | None
    payload: dict[str, Any] | None
    forward: dict[str, Any] | None
    media_group_id: str | None
    transcript: str | None


class ArchiveEntry(BaseModel):
    log_id: int
    connection_id: str
    chat_id: int
    message_id: int
    event: Literal["deleted", "edited"]
    old_text: str | None
    new_text: str | None
    kind: str | None
    is_owner: bool  # автор сообщения: True — владелец, False — собеседник
    edit_kind: str | None
    created_at: int
    old: SnapshotView | None
    new: SnapshotView | None
    media_type: str | None
    media_mime: str | None
    media_name: str | None
    media_status: str | None
    media_available: bool
    source: Literal["bot", "userbot"]  # откуда запись: бизнес-бот или юзербот
    chat_title: str | None  # название чата (у юзербота; у бизнес-бота — по chat_id)
    chat_kind: str | None  # private | group | supergroup | channel
    sender_name: str | None  # автор сообщения (у юзербота)


class ArchivePage(BaseModel):
    entries: list[ArchiveEntry]
    has_more: bool
    next_before_id: int | None


class ArchivePrefsOut(BaseModel):
    rich: bool
    rich_kinds: list[str]
    album_style: str
    collapse_media: bool
    edit_history: bool
    caption_edit_media: bool
    location_map: bool
    voice_transcript: bool
    own_edits: bool
    rescue_media: bool


class ArchiveOptions(BaseModel):
    # допустимые значения — чтобы интерфейс не хранил их у себя копией
    album_style: list[str]
    rich_kinds: list[str]


class ArchiveSettingsOut(BaseModel):
    prefs: ArchivePrefsOut
    options: ArchiveOptions


@router.get("/archive", response_model=ArchivePage)
async def get_archive(
    before_id: int | None = Query(default=None),
    limit: int = Query(default=30, ge=1, le=100),
    event: str | None = Query(default=None, pattern="^(edited|deleted)$"),
    search: str | None = Query(default=None),
    chat_id: int | None = Query(default=None),
    date_from: int | None = Query(default=None),
    date_to: int | None = Query(default=None),
    sort: str = Query(default="desc", pattern="^(asc|desc)$"),
    scope: ArchiveScope = Depends(archive_scope),
):
    entries, has_more = await get_archive_page(
        scope.connection_ids,
        before_id,
        limit,
        event=event,
        search=search,
        chat_id=chat_id,
        date_from=date_from,
        date_to=date_to,
        ascending=(sort == "asc"),
    )

    await attach_media_info(scope.connection_ids, entries)

    next_cursor = entries[-1]["log_id"] if entries and has_more else None
    return {
        "entries": entries,
        "has_more": has_more,
        "next_before_id": next_cursor,
    }


@router.get(
    "/archive/{log_id}/media",
    response_class=Response,
    # байты файла, не JSON: response_model здесь не применим
    responses={
        200: {"content": {"*/*": {"schema": {"type": "string", "format": "binary"}}}}
    },
)
async def get_archive_media(
    log_id: int,
    which: str = Query(default="auto", pattern="^(auto|old|new)$"),
    scope: ArchiveScope = Depends(archive_scope),
):
    media = await load_media(scope.connection_ids, log_id, which)
    if media is None:
        raise HTTPException(status_code=404, detail="Медиа не сохранено")

    media_type, mime, name, data = media
    headers = {"Cache-Control": "private, max-age=3600"}
    if name:
        headers["Content-Disposition"] = (
            f"inline; filename*=UTF-8''{urllib.parse.quote(name)}"
        )
    return Response(
        content=data, media_type=content_type(media_type, mime), headers=headers
    )


class ArchivePrefsPatch(BaseModel):
    """Частичное обновление: присылайте только то, что изменилось."""

    rich: bool | None = None
    rich_kinds: list[str] | None = None
    album_style: str | None = None
    collapse_media: bool | None = None
    edit_history: bool | None = None
    caption_edit_media: bool | None = None
    location_map: bool | None = None
    voice_transcript: bool | None = None
    own_edits: bool | None = None
    rescue_media: bool | None = None


def _prefs_response(prefs):
    return {
        "prefs": prefs.as_dict(),
        # допустимые значения — чтобы интерфейс не хранил их у себя копией
        "options": {"album_style": list(ALBUM_STYLES), "rich_kinds": list(RICH_KINDS)},
    }


@router.get("/archive/settings", response_model=ArchiveSettingsOut)
async def get_archive_settings(scope: ArchiveScope = Depends(archive_scope)):
    return _prefs_response(await load_prefs(scope.settings_connection_id))


@router.post("/archive/settings", response_model=ArchiveSettingsOut)
async def update_archive_settings(
    patch: ArchivePrefsPatch, scope: ArchiveScope = Depends(archive_scope)
):
    changes = patch.model_dump(exclude_none=True)
    try:
        prefs = await update_prefs(scope.settings_connection_id, changes)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _prefs_response(prefs)


router.include_router(
    export_router
)  # тот же префикс /archive, после основных маршрутов
router.include_router(rules_router)
router.include_router(delete_router)

"""Экспорт архива файлом.

Мини-приложение (WebView Telegram) плохо скачивает файлы, поэтому готовый
файл бот отправляет владельцу документом в личные сообщения — оттуда его
можно сохранить или переслать."""

import logging
import time
from typing import Literal

from aiogram.types import BufferedInputFile
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.features.archive import export
from app.features.archive.media import attach_media_info, load_media
from app.features.archive.queries import get_archive_page
from app.features.archive.scope import ArchiveScope, archive_scope
from app.features.security import signals
from app.platform.api.errors import ApiErrorCode, api_error
from db.models.user_locale import get_locale, get_timezone_offset

logger = logging.getLogger("bot.archive_export")
router = APIRouter()

_MAX_FILE_BYTES = (
    45 * 1024 * 1024
)  # лимит Bot API на загрузку документа — 50 МБ, берём с запасом
_MAX_EMBEDDED_PHOTO_BYTES = 30 * 1024 * 1024
_MAX_CHAT_NAMES = 50
_PAGE = 1000

_running: set[int] = set()  # владельцы, у которых экспорт уже идёт


class ExportRequest(BaseModel):
    format: Literal["html", "csv", "json"] = "html"
    include_media: bool = False  # вшить фото в HTML (видео и голосовые не включаются)
    group_by_chat: bool = True
    # те же фильтры, что у вкладки «Архив»
    event: Literal["edited", "deleted"] | None = None
    search: str | None = None
    chat_id: int | None = None
    date_from: int | None = None
    date_to: int | None = None
    max_entries: int = Field(default=5000, ge=1, le=20000)


class ExportResult(BaseModel):
    sent: Literal[True]
    entries: int
    bytes: int
    truncated: bool
    photos_embedded: int


async def _collect_entries(connection_id, req: ExportRequest):
    entries, cursor = [], None
    while len(entries) < req.max_entries:
        page, has_more = await get_archive_page(
            connection_id,
            cursor,
            min(_PAGE, req.max_entries - len(entries)),
            event=req.event,
            search=req.search,
            chat_id=req.chat_id,
            date_from=req.date_from,
            date_to=req.date_to,
            ascending=True,
        )
        entries.extend(page)
        if not has_more or not page:
            break
        cursor = page[-1]["log_id"]
    truncated = len(entries) >= req.max_entries
    return entries, truncated


async def _chat_names(bot, chat_ids):
    names = {}
    for chat_id in list(dict.fromkeys(chat_ids))[:_MAX_CHAT_NAMES]:
        try:
            names[chat_id] = (await bot.get_chat(chat_id)).full_name
        except Exception:
            logger.debug("Не удалось получить имя чата %s", chat_id, exc_info=True)
    return names


async def _collect_photos(connection_id, entries):
    """Байты фото, которые можно вшить в HTML (суммарно не больше лимита)."""
    photos, total = {}, 0
    for e in entries:
        if e.get("media_type") != "photo" or not e.get("media_available"):
            continue
        media = await load_media(connection_id, e["log_id"])
        if media is None:
            continue
        data = media[3]
        if total + len(data) > _MAX_EMBEDDED_PHOTO_BYTES:
            break
        photos[e["log_id"]] = data
        total += len(data)
    return photos


@router.post("/archive/export", response_model=ExportResult)
async def export_archive(
    req: ExportRequest, scope: ArchiveScope = Depends(archive_scope)
):
    owner_id = scope.id
    if owner_id in _running:
        raise api_error(
            429,
            ApiErrorCode.rate_limited,
            message="Export already running",
            retry_after=30,
        )

    signals.record(owner_id, "archive_export")
    _running.add(owner_id)
    try:
        entries, truncated = await _collect_entries(scope.connection_ids, req)
        if not entries:
            raise HTTPException(status_code=404, detail="Nothing to export")

        from bot_instance import bot

        # типы медиа нужны всем форматам (для подписи), байты фото — только HTML
        await attach_media_info(scope.connection_ids, entries)
        photos = {}
        if req.format == "html" and req.include_media:
            photos = await _collect_photos(scope.connection_ids, entries)

        names = await _chat_names(bot, [e["chat_id"] for e in entries])
        # группы и каналы юзербота бот не видит: берём названия из самих записей
        names.update(
            {e["chat_id"]: e["chat_title"] for e in entries if e["chat_title"]}
        )
        offset = await get_timezone_offset(owner_id)
        locale = await get_locale(owner_id)
        now = int(time.time())

        if req.format == "html":
            content = export.build_html(
                entries,
                names,
                offset,
                locale,
                now,
                photos=photos,
                group_by_chat=req.group_by_chat,
            )
        elif req.format == "csv":
            content = export.build_csv(
                entries, names, offset, locale, group_by_chat=req.group_by_chat
            )
        else:
            content = export.build_json(
                entries, names, offset, locale, now, group_by_chat=req.group_by_chat
            )

        if len(content) > _MAX_FILE_BYTES:
            raise HTTPException(
                status_code=413, detail="Export is too large; narrow the filters"
            )

        stamp = export.format_ts(now, offset)[:10]
        try:
            await bot.send_document(
                chat_id=scope.owner_chat_id,
                document=BufferedInputFile(
                    content, filename=f"archive_{stamp}.{req.format}"
                ),
                caption=f"{export.labels(locale)['title']}: {len(entries)}",
            )
        except Exception:
            logger.exception("Не удалось отправить экспорт")
            raise HTTPException(
                status_code=502, detail="Telegram request failed"
            ) from None

        return {
            "sent": True,
            "entries": len(entries),
            "bytes": len(content),
            "truncated": truncated,
            "photos_embedded": len(photos),
        }
    finally:
        _running.discard(owner_id)

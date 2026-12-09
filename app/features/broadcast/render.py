"""Сборка сообщений рассылки (aiogram): клавиатура, обычный вид, Rich Message.

Rich собирается теми же блоками, что и уведомления архива (`archive.render.rich`): документы,
карусель и коллаж, сворачиваемые блоки, подпись. Любой отказ Telegram → обычное сообщение
(`rich_to_classic`), как у архива; счётчик `rich_fallback` виден в отчёте."""

import html

from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InputRichBlockCollage,
    InputRichBlockFooter,
    InputRichBlockSlideshow,
    InputRichMessage,
    WebAppInfo,
)

from app.features.archive.render.rich import (
    details_block,
    media_block,
    paragraphs,
    quote_block,
)
from app.features.archive.render.rich_text import html_to_rich
from app.features.broadcast import content
from config import settings


def _snap(media: dict, *, spoiler: bool = False) -> dict:
    return {
        "kind": media["type"],
        "file_id": media["file_id"],
        "has_spoiler": spoiler,
    }


def markup(rows: list[list[dict]], broadcast_id: int) -> InlineKeyboardMarkup | None:
    """Строки кнопок -> клавиатура; `bc:<id>:<n>` — сквозной номер кнопки."""
    if not rows:
        return None
    keyboard: list[list[InlineKeyboardButton]] = []
    n = 0
    for row in rows:
        line = []
        for b in row:
            extra = {"style": b["style"]} if b.get("style") else {}
            if b["kind"] == "url":
                line.append(InlineKeyboardButton(text=b["text"], url=b["url"], **extra))
            elif b["kind"] == "web":
                url = settings.WEBAPP_URL.rstrip("/") + b["route"]
                line.append(
                    InlineKeyboardButton(
                        text=b["text"], web_app=WebAppInfo(url=url), **extra
                    )
                )
            else:
                line.append(
                    InlineKeyboardButton(
                        text=b["text"], callback_data=f"bc:{broadcast_id}:{n}", **extra
                    )
                )
            n += 1
        keyboard.append(line)
    return InlineKeyboardMarkup(inline_keyboard=keyboard)


def rich_message(body: dict) -> InputRichMessage:
    blocks: list = []
    for raw in body["blocks"]:
        kind = raw["t"]
        if kind == "text":
            blocks += paragraphs(raw["html"])
        elif kind == "quote":
            blocks.append(quote_block(None, html=raw["html"]))
        elif kind == "details":
            blocks.append(
                details_block(
                    raw["title"],
                    paragraphs(raw["html"]),
                    is_open=raw.get("open", False),
                )
            )
        elif kind == "footer":
            blocks.append(InputRichBlockFooter(text=html_to_rich(raw["html"])))
        else:  # media
            spoiler = raw.get("spoiler", False)
            caption = html.escape(raw["caption"]) if raw.get("caption") else None
            layout = raw.get("layout", "single")
            if layout == "single":
                blocks.append(
                    media_block(_snap(raw["items"][0], spoiler=spoiler), caption)
                )
                continue
            items = [media_block(_snap(m, spoiler=spoiler)) for m in raw["items"]]
            album = (
                InputRichBlockCollage
                if layout == "collage"
                else InputRichBlockSlideshow
            )
            blocks.append(album(blocks=items))
            if caption:
                blocks += paragraphs(caption)
    return InputRichMessage(blocks=blocks, skip_entity_detection=True)


def rich_to_classic(body: dict) -> dict:
    """Запасной вид для Rich: текстовые блоки подряд, первое медиа — только если текст
    помещается в подпись. Лучше обычное сообщение, чем пропавшее."""
    parts: list[str] = []
    first_media: dict | None = None
    for raw in body["blocks"]:
        kind = raw["t"]
        if kind in ("text", "footer"):
            parts.append(raw["html"])
        elif kind == "quote":
            parts.append(f"<blockquote>{raw['html']}</blockquote>")
        elif kind == "details":
            parts.append(f"<b>{raw['title']}</b>\n{raw['html']}")
        elif first_media is None:
            first_media = raw["items"][0]
            if raw.get("caption"):
                parts.append(raw["caption"])
    text = "\n\n".join(parts)[: content.MAX_TEXT]
    media = first_media if first_media and len(text) <= content.MAX_CAPTION else None
    return {"text": text, "media": media}

"""Общий вид служебных уведомлений: Rich-таблица «подпись — значение» и запасной HTML.

Результат — `Panel` (HTML-строка с Rich-вариантом), как у сводки `/admin`."""

import html
import time
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from aiogram.types import (
    InputRichBlockDetails,
    InputRichBlockParagraph,
    InputRichBlockPreformatted,
    InputRichBlockTable,
    InputRichMessage,
    RichBlockTableCell,
)

from app.features.admin.rich import Panel
from app.features.archive.render.rich_text import html_to_rich
from app.platform.emoji import DOT_CHARS, REGISTRY, dot
from app.platform.i18n import t

# обычные символы: запасной вариант, пока не создан набор кружков (`scripts/build_dots_pack.py`)
DOTS = DOT_CHARS
DEFAULT_OFFSET = 180


def esc(value) -> str:
    return html.escape(str(value), quote=False)


def code(value) -> str:
    return f"<code>{esc(value)}</code>"


@dataclass(frozen=True)
class Row:
    icon: str  # имя в реестре эмодзи
    label: str
    value: str  # готовый безопасный HTML


@dataclass(frozen=True)
class View:
    """Получатель: язык и смещение часового пояса из его настроек."""

    locale: str = "ru"
    offset: int = DEFAULT_OFFSET

    def t(self, key: str, **kw) -> str:
        return t(key, self.locale, **kw)

    def row(self, icon: str, label: str, value: str) -> Row:
        return Row(icon, self.t(f"ops.label.{label}"), value)

    def time(self, ts: int | None, now: int | None = None) -> str:
        """`HH:MM` за сегодня, иначе с датой."""
        if not ts:
            return "—"
        shift = timedelta(minutes=self.offset)
        local = datetime.fromtimestamp(ts, UTC) + shift
        today = datetime.fromtimestamp(now or time.time(), UTC) + shift
        return local.strftime(
            "%H:%M" if local.date() == today.date() else "%d.%m %H:%M"
        )


def _cell(value: str) -> RichBlockTableCell:
    return RichBlockTableCell(align="left", valign="top", text=html_to_rich(value))


def _lines(rows: list[Row]) -> list[str]:
    return [f"{REGISTRY[r.icon].html} <b>{esc(r.label)}:</b> {r.value}" for r in rows]


def _table(rows: list[Row]) -> InputRichBlockTable:
    return InputRichBlockTable(
        cells=[
            [_cell(f"{REGISTRY[r.icon].html} {esc(r.label)}"), _cell(r.value)]
            for r in rows
        ],
        is_bordered=True,
    )


def panel(
    kind: str,
    title: str,
    rows: Iterable[Row] = (),
    *,
    body: str = "",
    trace: str = "",
    details: tuple[str, list[Row]] | None = None,
) -> Panel:
    """`body` — готовый HTML под таблицей, `trace` — сырой текст моноширинным блоком,
    `details` — (заголовок, строки) в раскрывающемся блоке."""
    rows = list(rows)
    head = f"{dot(kind)} <b>{esc(title)}</b>"
    text = [head, "", *_lines(rows)]
    blocks: list = [InputRichBlockParagraph(text=html_to_rich(head))]
    if rows:
        blocks.append(_table(rows))
    if body:
        text += ["", body]
        blocks.append(InputRichBlockParagraph(text=html_to_rich(body)))
    if trace:
        text += ["", f"<pre>{esc(trace)}</pre>"]
        blocks.append(InputRichBlockPreformatted(text=trace))
    if details:
        summary, hidden = details
        inner = "\n".join([f"<b>{esc(summary)}</b>", *_lines(hidden)])
        text += ["", f"<blockquote expandable>{inner}</blockquote>"]
        blocks.append(
            InputRichBlockDetails(
                summary=html_to_rich(esc(summary)), blocks=[_table(hidden)]
            )
        )
    return Panel(
        "\n".join(text).strip(),
        InputRichMessage(blocks=blocks, skip_entity_detection=True),
    )

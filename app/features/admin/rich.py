"""Сводка админ-панели в виде Rich Message: заголовок и две таблицы.

Если Rich не принялся, вызывающий код показывает обычный HTML того же экрана."""

from aiogram.types import (
    InputRichBlockParagraph,
    InputRichBlockSectionHeading,
    InputRichBlockTable,
    InputRichMessage,
    RichBlockTableCell,
)

from app.features.archive.render.rich_text import html_to_rich
from app.platform.i18n import t


class Panel(str):
    """HTML экрана (запасной вид) вместе с его Rich-вариантом."""

    rich: InputRichMessage

    def __new__(cls, html: str, rich: InputRichMessage):
        panel = super().__new__(cls, html)
        panel.rich = rich
        return panel


def _cell(html: str, align: str = "left", header: bool = False):
    return RichBlockTableCell(
        text=html_to_rich(html), align=align, valign="middle", is_header=header or None
    )


def _table(cells: list[list]) -> InputRichBlockTable:
    return InputRichBlockTable(cells=cells, is_bordered=True, is_striped=True)


def summary(
    locale: str, role: str, o: dict, states: dict[str, str]
) -> InputRichMessage:
    """`states` — подписи и значения состояний: ключ локали → готовый HTML."""

    def tr(key: str, **kw) -> str:
        return t(key, locale, **kw)

    def numbers(*values) -> list:
        return [_cell(f"<b>{v}</b>", "center") for v in values]

    activity = [
        [
            _cell(tr(f"adm.rich.{name}"), "center", header=True)
            for name in ("today", "week", "month")
        ],
        numbers(o["dau"], o["wau"], o["mau"]),
    ]
    users = [
        [_cell(tr("adm.rich.total")), *numbers(o["users"])],
        [_cell(tr("adm.rich.new")), *numbers(o["new_24h"])],
        [_cell(tr("adm.rich.banned")), *numbers(o["banned"])],
    ]
    return InputRichMessage(
        blocks=[
            InputRichBlockSectionHeading(
                text=html_to_rich(tr("adm.rich.title", role=role)), size=3
            ),
            InputRichBlockParagraph(text=html_to_rich(tr("adm.rich.users"))),
            _table(users),
            InputRichBlockParagraph(text=html_to_rich(tr("adm.rich.active"))),
            _table(activity),
            InputRichBlockParagraph(text=html_to_rich(tr("adm.rich.states"))),
            _table(
                [
                    [_cell(tr(key)), _cell(f"<code>{value}</code>", "center")]
                    for key, value in states.items()
                ]
            ),
        ]
    )

"""Сводка админ-панели в виде Rich Message: заголовок и свёрнутые разделы.

Если Rich не принялся, вызывающий код показывает обычный HTML того же экрана."""

from aiogram.types import (
    InputRichBlockDetails,
    InputRichBlockParagraph,
    InputRichMessage,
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


def _section(title: str, lines: list[str]) -> InputRichBlockDetails:
    return InputRichBlockDetails(
        summary=html_to_rich(title),
        blocks=[InputRichBlockParagraph(text=html_to_rich("\n".join(lines)))],
    )


def summary(
    locale: str, role: str, o: dict, states: dict[str, str]
) -> InputRichMessage:
    """`states` — подписи и значения состояний: ключ локали → готовый HTML."""

    def tr(key: str, **kw) -> str:
        return t(key, locale, **kw)

    def line(key: str, value) -> str:
        return f"{tr(key)}: <b>{value}</b>"

    people = [
        line("adm.rich.total", o["users"]),
        line("adm.rich.new", o["new_24h"]),
        line("adm.rich.banned", o["banned"]),
        "",
        tr("adm.rich.active"),
        line("adm.rich.today", o["dau"]),
        line("adm.rich.week", o["wau"]),
        line("adm.rich.month", o["mau"]),
    ]
    business = [
        line("adm.rich.bots", o["business"]),
        line("adm.rich.pro", o["paid_pro"]),
        line("adm.rich.max", o["paid_max"]),
        line("adm.rich.entries", o["archive_entries"]),
        line("adm.rich.media", round(o["archive_bytes"] / 1024 / 1024)),
    ]
    status = [f"{tr(key)}: <code>{value}</code>" for key, value in states.items()]
    return InputRichMessage(
        blocks=[
            InputRichBlockParagraph(text=html_to_rich(tr("adm.rich.title", role=role))),
            _section(f"{tr('adm.rich.users')} · {o['users']}", people),
            _section(tr("adm.rich.business"), business),
            _section(tr("adm.rich.states"), status),
        ]
    )

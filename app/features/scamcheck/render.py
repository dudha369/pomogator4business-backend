"""Уведомление «Новый собеседник»: Rich Message (запасной вид — обычный HTML) и кнопка выключения.

Итог проверки — одна строка. Подробности (какая база что сказала) — только при находке,
в раскрывающемся блоке. Базы, которые не ответили, не упоминаются."""

import re

from aiogram.types import (
    InlineKeyboardMarkup,
    InputRichBlockDetails,
    InputRichBlockParagraph,
    InputRichMessage,
)

from app.features.archive.render.rich_text import html_to_rich
from app.features.linkscan.verdict import DANGER, SUSPICIOUS
from app.features.scamcheck.service import Result
from app.platform.i18n import t
from app.platform.telegram.buttons import button
from app.platform.telegram.mentions import format_mention

_USERNAME_RE = re.compile(r"^[A-Za-z0-9_]{3,32}$")


def verdict_key(result: Result) -> str:
    if not result.checked:
        return "unknown"
    if result.verdict.level >= DANGER:
        return "danger"
    if result.verdict.level >= SUSPICIOUS:
        return "suspicious"
    return "clean"


def has_findings(result: Result) -> bool:
    return result.checked and result.verdict.level >= SUSPICIOUS


def fact_lines(locale: str, user, year: int | None, usernames=()) -> list[str]:
    mention = format_mention(user.full_name, user.username, user.id)
    lines = [t("sc.chat", locale, mention=mention)]
    names = ", ".join(
        f"<code>@{name}</code>" for name in usernames if _USERNAME_RE.match(name)
    )
    if names:
        lines.append(t("sc.username", locale, names=names))
    lines.append(t("sc.id", locale, id=int(user.id)))
    if year:
        lines.append(t("sc.age", locale, year=year))
    return lines


def detail_lines(locale: str, result: Result) -> list[str]:
    lines = [t(f"sc.r.{reason}", locale) for reason in result.verdict.reasons]
    return [*lines, t("sc.hint", locale)]


def build_text(
    locale: str, user, result: Result, year: int | None, usernames=()
) -> str:
    facts = fact_lines(locale, user, year, usernames)
    parts = [t("sc.title", locale), "", *facts]
    parts.append(t(f"sc.v.{verdict_key(result)}", locale))
    if has_findings(result):
        body = "\n".join(detail_lines(locale, result))
        parts += ["", f"<blockquote expandable>{body}</blockquote>"]
    return "\n".join(parts)


def _p(text: str) -> InputRichBlockParagraph:
    return InputRichBlockParagraph(text=html_to_rich(text))


def build_rich(
    locale: str, user, result: Result, year: int | None, usernames=()
) -> InputRichMessage:
    blocks = [_p(t("sc.title", locale))]
    blocks += [_p(line) for line in fact_lines(locale, user, year, usernames)]
    blocks.append(_p(t(f"sc.v.{verdict_key(result)}", locale)))
    if has_findings(result):
        blocks.append(
            InputRichBlockDetails(
                summary=html_to_rich(t("sc.details", locale)),
                blocks=[_p(line) for line in detail_lines(locale, result)],
                is_open=False,
            )
        )
    return InputRichMessage(blocks=blocks, skip_entity_detection=True)


def keyboard(locale: str) -> InlineKeyboardMarkup:
    off = button(t("sc.btn.off", locale), "bell_off", "primary", callback_data="sc:off")
    return InlineKeyboardMarkup(inline_keyboard=[[off]])

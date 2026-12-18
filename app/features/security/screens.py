"""Тексты и кнопки жалобы администраторам. Бот-слой без логики решений."""

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from app.features.admin import gate
from app.features.admin.models import UserLabel
from app.features.menu.models import BotUser
from app.features.ops.notice import DEFAULT_OFFSET, View, esc, panel
from app.features.security import service
from app.features.security.models import SecurityComplaint
from app.platform.i18n import t
from config import settings


def _button(text: str, data: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(text=text, callback_data=data)


def _utc(ts: int) -> str:
    from datetime import UTC, datetime

    return datetime.fromtimestamp(ts, UTC).strftime("%d.%m.%Y %H:%M")


async def _status(complaint: SecurityComplaint, view: View) -> tuple[str, str]:
    """(текст статуса, фактическое состояние: open|frozen|banned|trusted|ignored)."""
    user_id, locale = complaint.user_id, view.locale
    if await UserLabel.filter(user_id=user_id, label=service.TRUSTED).exists():
        return t("sec.status.trusted", locale), "trusted"
    if await gate.ban_of(user_id):
        return t("sec.status.banned", locale), "banned"
    freeze = (await gate.active_freezes()).get(user_id)
    if freeze:
        row = await _freeze_row(user_id)
        key = "sec.status.auto_frozen" if row and row.auto else "sec.status.frozen"
        return t(key, locale, until=view.time(freeze["until"])), "frozen"
    if complaint.status == "ignored":
        return t("sec.status.ignored", locale), "ignored"
    return t("sec.status.open", locale), "open"


async def _freeze_row(user_id: int):
    from app.features.admin.models import UserFreeze

    return (
        await UserFreeze.filter(user_id=user_id, lifted_at=None).order_by("-id").first()
    )


async def complaint_view(complaint_id: int, locale: str, offset: int = DEFAULT_OFFSET):
    """(уведомление, клавиатура) или None, если жалобы нет."""
    complaint = await SecurityComplaint.get_or_none(id=complaint_id)
    if complaint is None:
        return None
    view = View(locale, offset)
    user = await BotUser.get_or_none(user_id=complaint.user_id)
    events = "\n".join(
        view.t(
            "sec.event",
            kind=view.t(f"sec.kind.{e['kind']}"),
            count=e["count"],
            weight=e["weight"],
        )
        for e in complaint.events
    ) or view.t("sec.events.none")
    status_text, state = await _status(complaint, view)
    name = f" @{esc(user.username)}" if user and user.username else ""
    rows_ = [
        view.row(
            "user",
            "user",
            f'<a href="tg://user?id={complaint.user_id}">{complaint.user_id}</a>{name}',
        ),
        view.row(
            "chart",
            "score",
            view.t(
                "sec.score",
                score=round(complaint.score, 1),
                threshold=settings.SECURITY_COMPLAINT_SCORE,
            ),
        ),
        view.row("eye", "signals", esc(events)),
        view.row("info", "state", esc(status_text)),
    ]
    dot = "ok" if state in ("trusted", "ignored") else "warn"
    text = panel(dot, view.t("sec.complaint"), rows_)
    uid, cid = complaint.user_id, complaint.id
    rows: list[list[InlineKeyboardButton]] = []
    if state in ("open", "ignored"):
        rows.append(
            [
                _button(
                    t("sec.btn.freeze", locale, hours=settings.SECURITY_FREEZE_HOURS),
                    f"sec:fr:{uid}:{cid}",
                ),
                _button(t("sec.btn.ban", locale), f"adm:ban:{uid}"),
            ]
        )
        rows.append(
            [
                _button(t("sec.btn.trust", locale), f"sec:wl:{uid}:{cid}"),
                _button(t("sec.btn.ignore", locale), f"sec:ig:{cid}"),
            ]
        )
    elif state == "frozen":
        rows.append(
            [
                _button(t("sec.btn.unfreeze", locale), f"sec:un:{uid}:{cid}"),
                _button(t("sec.btn.ban", locale), f"adm:ban:{uid}"),
            ]
        )
        rows.append([_button(t("sec.btn.trust", locale), f"sec:wl:{uid}:{cid}")])
    rows.append([_button(t("sec.btn.card", locale), f"adm:u:{uid}")])
    return text, InlineKeyboardMarkup(inline_keyboard=rows)


async def card_block(
    user_id: int, locale: str, freeze: dict | None, security: dict
) -> str:
    """Строка для карточки пользователя в боте."""
    frozen = (
        t("sec.card.freeze_until", locale, until=_utc(freeze["until"]))
        if freeze
        else t("sec.card.freeze_none", locale)
    )
    return t(
        "sec.card",
        locale,
        score=security["score"],
        events=sum(e["count"] for e in security["events"]),
        freeze=frozen,
    )

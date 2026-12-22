"""Отправка оповещений администраторам (ADMIN_USER_IDS) основным ботом."""

import logging
import time
from collections.abc import Callable
from datetime import UTC, datetime

from aiogram.types import InlineKeyboardMarkup, WebAppInfo

from app.features.admin.roles import admin_ids
from app.features.ops import service
from app.features.ops.models import ErrorEvent
from app.features.ops.notice import (
    DEFAULT_OFFSET,
    Row,
    View,
    code,
    esc,
    panel,
)
from app.platform.i18n import t
from app.platform.telegram.buttons import button
from config import settings
from db.models.user_locale import get_locale, get_timezone_offset

logger = logging.getLogger("bot.ops")

# получатель → (HTML или Panel, клавиатура)
Render = Callable[[View], tuple[str, InlineKeyboardMarkup | None]]


def _bot():
    from bot_instance import bot  # лениво: bot_instance импортирует роутеры фич

    return bot


def fmt_time(ts: int | None) -> str:
    """Время в UTC для экранов админ-панели (не уведомлений)."""
    if not ts:
        return "—"
    return datetime.fromtimestamp(ts, UTC).strftime("%d.%m %H:%M")


async def view_of(user_id: int) -> View:
    try:
        return View(await get_locale(user_id), await get_timezone_offset(user_id))
    except Exception:  # БД может быть недоступна: тогда русский и пояс по умолчанию
        return View("ru", DEFAULT_OFFSET)


async def deliver(
    user_id: int, text: str, markup=None, *, silent: bool = False
) -> None:
    """Одно сообщение: Rich, при отказе — обычный HTML того же содержимого."""
    if rich := getattr(text, "rich", None):
        try:
            await _bot().send_rich_message(
                chat_id=user_id,
                rich_message=rich,
                reply_markup=markup,
                disable_notification=silent,
            )
            return
        except Exception as exc:
            logger.warning(
                "Rich-уведомление администратору %s не доставлено: %s",
                user_id,
                type(exc).__name__,
            )
    await _bot().send_message(
        chat_id=user_id,
        text=str(text),
        parse_mode="html",
        reply_markup=markup,
        disable_notification=silent,
    )


async def edit(message, text: str, markup) -> None:
    """Правка уведомления на месте (тот же запасной путь, что у отправки)."""
    if rich := getattr(text, "rich", None):
        try:
            await message.edit_text(rich_message=rich, reply_markup=markup)
            return
        except Exception as exc:
            if "not modified" in str(exc):
                return
            logger.warning("Rich-уведомление не обновилось: %s", type(exc).__name__)
    await message.edit_text(str(text), parse_mode="html", reply_markup=markup)


async def send_to_admins(
    render: Render,
    *,
    silent: bool = False,
    ids: frozenset[int] | None = None,
    view: View | None = None,
) -> int:
    """Рассылает всем администраторам, вид — на языке и в поясе каждого. Не бросает.

    `ids` и `view` вместе дают отправку без БД (отказ запуска): получатели из env,
    язык и пояс одни для всех. Иначе получатели и вид берутся из БД."""
    sent = 0
    for user_id in sorted(ids if ids is not None else await admin_ids()):
        user_view = view or await view_of(user_id)
        try:
            text, markup = render(user_view)
            await deliver(user_id, text, markup, silent=silent)
            sent += 1
        except Exception as exc:  # без exc_info: текст ошибки Telegram не нужен
            logger.warning(
                "Оповещение администратору %s не доставлено: %s",
                user_id,
                type(exc).__name__,
            )
    return sent


async def send_health(
    report, *, silent: bool = False, ids: frozenset[int] | None = None
) -> int:
    """Сводка о приложении администраторам с кнопкой «Админ-панель». Не бросает."""
    from app.features.ops import rich

    def render(view: View):
        row = [button(view.t("ops.btn.panel"), "settings", callback_data="adm:panel")]
        if settings.WEBAPP_URL:
            url = f"{settings.WEBAPP_URL.rstrip('/')}/admin?tab=health"
            health_app = WebAppInfo(url=url)
            row.insert(0, button(view.t("ops.btn.health"), "app", web_app=health_app))
        markup = InlineKeyboardMarkup(inline_keyboard=[row])
        return rich.build(report, view), markup

    return await send_to_admins(render, silent=silent, ids=ids)


def handled(row: ErrorEvent, now: int | None = None) -> tuple[str, int] | None:
    """Что администратор уже сделал с ошибкой: («muted», до) | («acked», когда)."""
    now = now_ts() if now is None else now
    if row.severity != 1 and row.muted_until and row.muted_until > now:
        return "muted", row.muted_until
    # после нового оповещения notified_at уходит вперёд: отметка «принято» гаснет
    if row.acked_at and row.acked_at == row.notified_at:
        return "acked", row.acked_at
    return None


def keyboard(
    event_id: int,
    locale: str,
    *,
    since: int = 0,
    details: bool = False,
    critical: bool = False,
    done: bool = False,
) -> InlineKeyboardMarkup:
    """`since` уезжает в callback: «Свернуть» возвращает тот же вид сообщения.
    Критичные не заглушаются; после нажатия (`done`) остаётся только «Подробнее»."""
    action, label, icon = (
        ("less", "ops.btn.less", "minus")
        if details
        else ("info", "ops.btn.info", "info")
    )
    rows = [
        [
            button(
                t(label, locale),
                icon,
                callback_data=f"ops:{action}:{event_id}:{since}",
            )
        ]
    ]
    if not done:
        answers = [
            button(
                t("ops.btn.ok", locale),
                "ok",
                callback_data=f"ops:ok:{event_id}:{since}",
            )
        ]
        if not critical:
            answers.append(
                button(
                    t("ops.btn.mute", locale),
                    "bell_off",
                    callback_data=f"ops:mute:{event_id}:{since}",
                )
            )
        rows.append(answers)
    return InlineKeyboardMarkup(inline_keyboard=rows)


def describe_row(row: ErrorEvent, view: View) -> str:
    """Наш текст из журнала или короткое описание по классу исключения."""
    if row.description:
        return esc(row.description)
    key = f"ops.desc.{row.kind}"
    text = view.t(key)
    return view.t("ops.desc.default") if text == key else text


def _section(row: ErrorEvent, view: View) -> str:
    key = f"ops.section.{row.component}"
    text = view.t(key)
    return esc(row.component) if text == key else text


def render_event(
    row: ErrorEvent,
    view: View,
    *,
    since: int = 0,
    hidden: int = 0,
    details: bool = False,
):
    """`since` > 0 — повтор: столько новых случаев с прошлого сообщения."""
    title = "critical" if row.severity == 1 else "repeat" if since else "new"
    rows = [
        view.row("functions", "section", _section(row, view)),
        view.row("note", "description", describe_row(row, view)),
        view.row(
            "refresh",
            "repeats",
            view.t("ops.v.repeats", count=row.count, first=view.time(row.first_at)),
        ),
    ]
    if since:
        rows.append(view.row("stats", "new_repeats", str(since)))
    rows.append(view.row("tag", "build", code(row.last_build or "?")))
    if mark := handled(row):
        kind, at = mark
        label = "alerts" if kind == "muted" else "state"
        icon = "bell_off" if kind == "muted" else "ok"
        rows.append(view.row(icon, label, view.t(f"ops.v.{kind}", at=view.time(at))))
    if hidden:
        rows.append(view.row("bell_off", "hidden", str(hidden)))
    return panel(
        "fail",
        view.t(f"ops.title.{title}"),
        rows,
        trace=row.sample if details else "",
    )


def render_burst(top: list[ErrorEvent], total: int, view: View):
    rows = [
        Row("warning", _section(r, view), f"{r.count}, {describe_row(r, view)}")
        for r in top
    ]
    rows += [
        view.row("stats", "total", str(total)),
        view.row(
            "bell_off",
            "alerts",
            view.t("ops.v.paused", minutes=service.BURST_PAUSE // 60),
        ),
    ]
    return panel("fail", view.t("ops.title.burst"), rows)


async def dispatch(decisions: list[service.Decision], burst: bool, now: int) -> None:
    th = service.throttle
    if burst:
        top = await service.top_recent(now)
        total = sum(c for _, c in th.events)
        await send_to_admins(lambda view: (render_burst(top, total, view), None))
    for d in decisions:
        critical = d.row.severity == 1
        if not th.allow(critical, now):
            continue
        hidden = th.take_hidden()
        since = d.since if d.kind == "repeat" else 0

        def render(view: View, row=d.row, since=since, hidden=hidden):
            text = render_event(row, view, since=since, hidden=hidden)
            markup = keyboard(
                row.id, view.locale, since=since, critical=row.severity == 1
            )
            return text, markup

        if await send_to_admins(render):
            th.mark_sent(critical, now)
            await service.mark_notified(d.row, now)


def render_db_unreachable(view: View):
    return panel(
        "fail",
        view.t("ops.title.critical"),
        [
            view.row("functions", "section", view.t("ops.section.db")),
            view.row("warning", "description", view.t("ops.v.db_down")),
        ],
    )


async def db_unreachable() -> None:
    await send_to_admins(lambda view: (render_db_unreachable(view), None))


def now_ts() -> int:
    return int(time.time())

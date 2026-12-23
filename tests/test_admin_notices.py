"""Служебные уведомления администраторам (задача 45): вид, раздел, место, безобидные ошибки."""

import ast
import contextlib
import logging
import re
import types
from pathlib import Path

import pytest
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError

from app.features import FEATURES
from app.features.ops import notify, scrub, sections, sink
from app.features.ops.models import ErrorEvent
from app.features.ops.notice import View, panel
from app.platform.emoji import dot
from app.platform.i18n import LOCALES
from tests import test_ops
from tests.test_ops import ADMIN, SECRET_TEXT, texts

ops_bot = test_ops.ops_bot  # та же фикстура
ROOT = Path(__file__).resolve().parent.parent


def bad_request(text: str) -> TelegramBadRequest:
    return TelegramBadRequest(method=None, message=f"Bad Request: {text}")


def raised(exc: BaseException) -> BaseException:
    try:
        raise exc
    except BaseException as caught:
        return caught


# --- место ошибки и трейс ------------------------------------------------------------


def _fake_tb(frames: list[str]):
    """Исключение со стеком из указанных файлов проекта (внутренний кадр — последний)."""
    exc = RuntimeError("x")
    tb = None
    for name in reversed(frames):
        code = compile("raise RuntimeError('x')", str(ROOT / name), "exec")
        try:
            exec(code, {})
        except RuntimeError as inner:
            frame = inner.__traceback__.tb_next or inner.__traceback__
            tb = types.TracebackType(tb, frame.tb_frame, frame.tb_lasti, 10)
    return exc.with_traceback(tb)


def test_place_skips_intermediary_layers_inside_the_failure():
    exc = _fake_tb(
        [
            "app/platform/telegram/pipeline.py",
            "app/features/games/bot/minesweeper.py",
            "app/features/history/outgoing.py",
            "app/platform/telegram/emoji_middleware.py",
        ]
    )
    d = scrub.describe(exc)
    assert "minesweeper.py" in d.place and "outgoing" not in d.place


def test_place_falls_back_to_deepest_own_frame_if_all_are_layers():
    exc = _fake_tb(
        ["app/platform/telegram/pipeline.py", "app/features/history/outgoing.py"]
    )
    assert "outgoing.py" in scrub.describe(exc).place


def test_trace_keeps_only_own_code_even_with_many_library_frames():
    exc = _fake_tb(["app/features/games/bot/minesweeper.py"])
    d = scrub.describe(exc)
    lines = d.sample.splitlines()[1:]
    assert lines and all(
        re.match(r"(app|commands|db|tests)/|\w+\.py", x) for x in lines
    )
    assert not any("site-packages" in x or "aiogram" in x for x in lines)


# --- безобидные ошибки ---------------------------------------------------------------


@pytest.mark.parametrize(
    "exc,benign",
    [
        (bad_request("message is not modified: specified new message content"), True),
        (bad_request("query is too old and response timeout expired"), True),
        (bad_request("query ID is invalid"), True),
        (
            TelegramForbiddenError(
                method=None, message="Forbidden: bot was blocked by the user"
            ),
            True,
        ),
        (
            TelegramForbiddenError(
                method=None, message="Forbidden: user is deactivated"
            ),
            True,
        ),
        (
            TelegramForbiddenError(method=None, message="Forbidden: not enough rights"),
            False,
        ),
        (bad_request("chat not found"), False),
        (ValueError("message is not modified"), False),
    ],
)
def test_benign_list(exc, benign):
    assert scrub.is_benign(exc) is benign


async def test_benign_goes_to_journal_but_not_to_admins(database, ops_bot):
    logging.getLogger("bot.games").error(
        "Сбой хода", exc_info=raised(bad_request("message is not modified"))
    )
    await sink.flush_once(now=1000)
    assert texts(ops_bot) == []
    assert (await ErrorEvent.get()).kind == "TelegramBadRequest"


async def test_benign_does_not_hide_a_real_error_of_the_same_place(database, ops_bot):
    log = logging.getLogger("bot.games")

    def fail(text):
        raise bad_request(text)

    for text in ("message is not modified", "chat not found"):
        try:
            fail(text)
        except Exception as exc:
            log.error("Сбой хода", exc_info=exc)
    await sink.flush_once(now=1000)
    assert len(texts(ops_bot)) == 1 and await ErrorEvent.all().count() == 2


async def test_benign_errors_do_not_count_toward_burst(database, ops_bot, monkeypatch):
    from config import settings

    monkeypatch.setattr(settings, "OPS_BURST_THRESHOLD", 3)
    for i in range(5):
        ns = {}
        exec(f"def f{i}():\n    raise KeyError({i})", ns)
        with contextlib.suppress(KeyError):
            ns[f"f{i}"]()
        logging.getLogger("bot.x").error(
            "e", exc_info=raised(bad_request("message is not modified"))
        )
    await sink.flush_once(now=1000)
    assert not any("Всплеск" in t for t in texts(ops_bot))


# --- раздел и описание ---------------------------------------------------------------


def test_section_by_logger_then_by_path():
    assert sections.section_for("bot.gifts", "app/features/archive/x.py:1 f") == "gifts"
    assert (
        sections.section_for("bot.updates", "app/features/games/bot/minesweeper.py:9 f")
        == "games"
    )
    assert sections.section_for("bot.updates", "commands/dice.py:3 f") == "commands"
    assert sections.section_for("bot.retention", "app/platform/x.py:1 f") == "task"
    assert sections.section_for("uvicorn.error", "?:0 ?") == "api"
    assert sections.section_for("bot.updates", "?:0 ?") == "bot"


def test_every_feature_and_section_has_a_name_in_all_languages():
    for lang, strings in LOCALES.items():
        missing = [
            n
            for n in sections.SECTIONS | {"db", "migration"}
            if f"ops.section.{n}" not in strings
        ]
        assert missing == [], (lang, missing)
    assert set(FEATURES) <= sections.SECTIONS


def test_description_is_our_template_without_values():
    d = sections.description_for
    assert (
        d("bot.gifts", "Не удалось собрать карточку %s (владелец %s)")
        == "Не удалось собрать карточку"
    )
    assert d("bot.x", "Сбой обновления owner_id=%s update_id=%d") == "Сбой обновления"
    assert (
        d("bot.updates", "✗ %s (%.0f ms)") == ""
    )  # нет нашего текста: опишем по классу
    assert d("aiogram.event", "Cause exception while process update") == ""
    assert (
        d("bot.x", f"Ошибка {SECRET_TEXT}".replace(SECRET_TEXT, "token=abc123")).count(
            "abc123"
        )
        == 0
    )


def test_logger_exception_calls_never_use_fstrings():
    """Описание берётся из шаблона: f-строка занесла бы в журнал значения."""
    bad = []
    for path in [*(ROOT / "app").rglob("*.py"), *(ROOT / "commands").rglob("*.py")]:
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if (
                isinstance(node, ast.Call)
                and getattr(node.func, "attr", "") in {"exception", "error"}
                and getattr(node.func.value, "id", "") in {"logger", "log"}
                and node.args
                and isinstance(node.args[0], ast.JoinedStr)
            ):
                bad.append(f"{path.relative_to(ROOT)}:{node.lineno}")
    assert bad == []


async def test_description_and_class_fallback_in_notice(database, ops_bot):
    logging.getLogger("bot.gifts").error(
        "Сбой карточки %s", "СЕКРЕТ", exc_info=raised(ValueError(SECRET_TEXT))
    )
    logging.getLogger("bot.updates").error(
        "✗ %s", "x", exc_info=raised(bad_request("chat not found"))
    )
    await sink.flush_once(now=1000)
    first, second = texts(ops_bot)
    assert (
        "Сбой карточки" in first and "СЕКРЕТ" not in first and SECRET_TEXT not in first
    )
    assert "Telegram отклонил запрос" in second


async def test_details_show_only_own_code_and_can_collapse(database, ops_bot):

    log = logging.getLogger("bot.x")
    log.error("e", exc_info=raised(ValueError(SECRET_TEXT)))
    await sink.flush_once(now=1000)
    row = await ErrorEvent.get()
    html_view = notify.render_event(row, View("ru", 0), details=True)
    assert (
        "<pre>" in html_view
        and "ValueError" in html_view
        and SECRET_TEXT not in html_view
    )
    assert "site-packages" not in html_view and "aiogram/" not in html_view


# --- время в поясе получателя ----------------------------------------------------------


def test_time_is_in_the_recipients_zone():
    ts = 1_800_000_000  # 2027-01-15 08:00 UTC
    assert View("ru", 0).time(ts, now=ts) == "08:00"
    assert View("ru", 180).time(ts, now=ts) == "11:00"
    assert View("ru", 180).time(ts, now=ts + 2 * 86400).endswith("11:00")
    assert "." in View("ru", 180).time(ts, now=ts + 2 * 86400)


async def test_repeat_row_uses_owner_timezone(database, ops_bot):
    from db.models.user_locale import set_timezone_offset

    await set_timezone_offset(ADMIN, 180)
    logging.getLogger("bot.x").error("e", exc_info=raised(ValueError("v")))
    await sink.flush_once(now=1000)
    row = await ErrorEvent.get()
    assert View("ru", 180).time(row.first_at) in texts(ops_bot)[0]


# --- вид -------------------------------------------------------------------------------


def test_panel_has_table_and_html_fallback_with_premium_emoji():
    p = panel("warn", "Заголовок", [View("ru").row("tag", "build", "<code>x</code>")])
    assert "tg-emoji" in str(p) and "<b>Сборка:</b>" in str(p) and "·" not in str(p)
    assert [b.type for b in p.rich.blocks] == ["paragraph", "table"]
    assert str(p).startswith(dot("warn"))


def test_new_service_texts_have_no_separator_and_exist_in_three_languages():
    keys = {
        k for k in LOCALES["ru"] if k.startswith(("ops.", "adm.notice.", "bc.note."))
    }
    for lang in LOCALES:
        assert keys <= set(LOCALES[lang]), lang
    assert not [k for k in keys if "·" in LOCALES["ru"][k]]


# --- сапёр -----------------------------------------------------------------------------


async def test_minesweeper_same_setting_does_not_edit_message(connection, bot):
    from app.features.games.bot.minesweeper import cmd_ms, on_ms_callback
    from app.features.games.service import get_game
    from tests.conftest import CONNECTION_ID
    from tests.test_games import ANYA, CHAT, Call, command_ctx

    await cmd_ms(command_ctx(bot, connection, ANYA, "Аня"))
    size = (await get_game("ms", CONNECTION_ID, CHAT))["size"]
    calls = []
    for data in (f"ms:size:{size}", "ms:bombs:auto"):
        call = Call(data, ANYA, "Аня")
        marker = []

        async def edit_markup(*, store=marker, **kw):
            store.append(kw)

        call.message.edit_reply_markup = edit_markup
        await on_ms_callback(call, bot)
        calls.append((call, marker))
    assert all(not marker and call.answers == [None] for call, marker in calls)
    other = Call(f"ms:size:{size + 1 if size < 8 else size - 1}", ANYA, "Аня")
    marker = []

    async def edit_other(**kw):
        marker.append(kw)

    other.message.edit_reply_markup = edit_other
    await on_ms_callback(other, bot)
    assert len(marker) == 1  # настоящая смена по-прежнему правит клавиатуру

"""Наблюдаемость (задача 35): журнал ошибок, scrub, оповещения, проверка старта."""

import asyncio
import logging
import types

import pytest
from fastapi.testclient import TestClient
from tortoise import Tortoise

from app.features.ops import health, notify, scrub, service, sink, startup
from app.features.ops.models import ErrorEvent
from app.features.ops.notice import View
from app.features.ops.rich import build
from app.platform import log_context
from app.platform.logging_config import SecretsFormatter, redact_secrets
from config import settings
from tests.conftest import FakeBot

SECRET_TEXT = "СЕКРЕТНЫЙ_ТЕКСТ_ПЕРЕПИСКИ_777"
ADMIN = 4242


@pytest.fixture
def ops_bot(monkeypatch):
    """Администратор в ADMIN_USER_IDS, а основной бот — FakeBot."""
    bot = FakeBot()
    monkeypatch.setattr(settings, "ADMIN_USER_IDS", str(ADMIN))
    monkeypatch.setattr(notify, "_bot", lambda: bot)
    service.throttle = service.Throttle()
    sink.drain()
    sink.install()
    health.clear_cache()
    yield bot
    sink.uninstall()
    sink.drain()


def boom(text: str = SECRET_TEXT):
    raise ValueError(f"плохой ввод: {text}")


def caught(fn=boom, *args) -> BaseException:
    try:
        fn(*args)
    except Exception as exc:
        return exc
    raise AssertionError("не упало")


def texts(bot) -> list[str]:
    """Всё, что ушло администраторам: Rich-сообщения и обычные тексты."""
    rich = [m["rich_message"].model_dump_json() for m in bot.rich_sent]
    return rich + [m["text"] for m in bot.sent]


def callbacks(message: dict) -> list[str]:
    return [
        b.callback_data for row in message["reply_markup"].inline_keyboard for b in row
    ]


# --- scrub и отпечаток -------------------------------------------------------------


def test_sample_has_no_exception_text_for_unknown_types():
    d = scrub.describe(caught())
    assert SECRET_TEXT not in d.sample
    assert "ValueError (текст скрыт)" in d.sample
    assert "tests/test_ops.py" in d.sample and "boom" in d.sample


def test_known_safe_types_keep_redacted_message():
    from aiogram.exceptions import TelegramBadRequest

    exc = TelegramBadRequest(
        method=None, message=f"Bad Request: key=abc123 {'x' * 200}"
    )
    d = scrub.describe(exc)
    assert "key=<hidden>" in d.sample and "abc123" not in d.sample
    assert len(d.sample) < scrub.MAX_SAMPLE + 10


def test_tokens_urls_and_blobs_are_redacted():
    text = (
        f"{settings.BOT_TOKEN} 123456789:AAH{'a' * 33} tg://login?token=zzz "
        f"https://x.io/p?api_key=1&b=2 {'Q' * 60}"
    )
    out = scrub.scrub_text(text)
    for leak in (settings.BOT_TOKEN, "AAH", "zzz", "api_key=1", "Q" * 60):
        assert leak not in out


def test_fingerprint_stable_between_lines_and_distinct_by_function():
    a = scrub.describe(caught())
    b = scrub.describe(caught())
    assert a.fingerprint_key == b.fingerprint_key  # файл:функция, не строка
    assert ":" in a.place and " boom" in a.place  # для людей: файл:строка функция

    def other():
        raise ValueError("x")

    c = scrub.describe(caught(other))
    assert c.fingerprint_key != a.fingerprint_key


def test_critical_kinds_detected():
    from app.features.vault.service import VaultError

    assert scrub.describe(
        caught(lambda: (_ for _ in ()).throw(VaultError("k")))
    ).critical
    assert not scrub.describe(caught()).critical


# --- логи --------------------------------------------------------------------------


def test_log_formatter_hides_secrets_but_keeps_everything_else():
    fmt = SecretsFormatter("%(message)s")
    rec = logging.LogRecord(
        "x",
        logging.ERROR,
        "f",
        1,
        f"url https://a.b/?token=zz {settings.BOT_TOKEN} ok",
        (),
        None,
    )
    out = fmt.format(rec)
    assert "zz" not in out and settings.BOT_TOKEN not in out and "ok" in out
    assert redact_secrets("обычный текст 12345") == "обычный текст 12345"


def test_log_context_rendered_in_line():
    log_context.reset()
    log_context.bind(upd=7, owner=42, comp="bot", step="record_history")
    rec = logging.LogRecord("x", logging.INFO, "f", 1, "msg", (), None)
    assert log_context.ContextFilter().filter(rec)
    assert rec.ctx == "[upd=7 owner=42 comp=bot step=record_history] "


# --- приёмник и журнал -------------------------------------------------------------


async def test_handler_collects_and_groups_repeats(database, ops_bot):
    log = logging.getLogger("bot.something")
    for _ in range(3):
        log.error("сбой", exc_info=caught())
    log.warning("подавлено", exc_info=caught())  # WARNING — не ошибка
    await sink.flush_once(now=1000)
    rows = await ErrorEvent.all()
    assert len(rows) == 1 and rows[0].count == 3
    assert SECRET_TEXT not in rows[0].sample and SECRET_TEXT not in rows[0].place


async def test_same_exception_logged_twice_counts_once(database, ops_bot):
    exc = caught()
    logging.getLogger("bot.updates").error("✗ апдейт", exc_info=exc)
    logging.getLogger("bot.webhook").error("не удалось", exc_info=exc)
    await sink.flush_once(now=1000)
    assert (await ErrorEvent.get()).count == 1


async def test_own_logger_is_ignored(database, ops_bot):
    logging.getLogger("bot.ops").error("внутреннее", exc_info=caught())
    assert sink.drain() == []


async def test_section_comes_from_logger_then_from_place(database, ops_bot):
    logging.getLogger("bot.gifts").error("e", exc_info=caught())
    await sink.flush_once(now=1000)
    assert (await ErrorEvent.get()).component == "gifts"


async def test_message_content_never_reaches_journal_or_alert(database, ops_bot):
    logging.getLogger("bot.x").error("e", exc_info=caught())
    await sink.flush_once(now=1000)
    everything = " ".join(texts(ops_bot))
    everything += " ".join(
        str(v) for r in await ErrorEvent.all().values() for v in r.values()
    )
    assert SECRET_TEXT not in everything


# --- оповещения --------------------------------------------------------------------


async def test_new_error_alerts_admin_with_buttons(database, ops_bot):
    logging.getLogger("bot.gifts").error("Сбой карточки подарка", exc_info=caught())
    await sink.flush_once(now=1000)
    assert len(ops_bot.rich_sent) == 1 and not ops_bot.sent
    msg = ops_bot.rich_sent[0]
    dump = msg["rich_message"].model_dump_json()
    assert msg["chat_id"] == ADMIN and "Новая ошибка" in dump
    for needle in ("Подарки", "Сбой карточки подарка", "Повторы", "Сборка"):
        assert needle in dump
    assert "·" not in dump and "Подробнее" not in dump
    data = callbacks(msg)
    assert [d.split(":")[1] for d in data] == ["info", "ok", "mute"]
    icons = [
        b.icon_custom_emoji_id for r in msg["reply_markup"].inline_keyboard for b in r
    ]
    assert all(icons)  # иконка на каждой кнопке


def test_decide_rules():
    base = {
        "critical": False,
        "count": 5,
        "notified_count": 1,
        "notified_at": 0,
        "muted_until": None,
        "now": 4000,
        "repeat_seconds": 3600,
    }
    assert service.decide(**{**base, "notified_at": None}) == "new"
    assert service.decide(**base) == "repeat"
    assert service.decide(**{**base, "now": 100}) is None  # рано
    assert service.decide(**{**base, "count": 1}) is None  # нет новых
    assert service.decide(**{**base, "muted_until": 9999}) is None
    # критичная: не глушится, но не чаще 10 минут
    crit = {**base, "critical": True, "muted_until": 9999}
    assert service.decide(**{**crit, "now": 700}) == "repeat"
    assert service.decide(**{**crit, "now": 300}) is None


async def test_repeat_once_per_hour_with_counter(database, ops_bot):
    log = logging.getLogger("bot.x")
    log.error("e", exc_info=caught())
    await sink.flush_once(now=1000)
    log.error("e", exc_info=caught())
    await sink.flush_once(now=1500)  # рано
    assert len(texts(ops_bot)) == 1
    log.error("e", exc_info=caught())
    await sink.flush_once(now=1000 + 3600)
    sent = texts(ops_bot)
    assert len(sent) == 2 and "Ошибка повторяется" in sent[1]
    assert "Новых повторов" in sent[1]


async def test_burst_message_and_pause(database, ops_bot, monkeypatch):
    monkeypatch.setattr(settings, "OPS_BURST_THRESHOLD", 5)
    for i in range(6):
        # разные функции — разные отпечатки
        ns = {}
        exec(f"def g{i}():\n    raise KeyError({i})", ns)
        logging.getLogger("bot.x").error("e", exc_info=caught(ns[f"g{i}"]))
    await sink.flush_once(now=1000)
    sent = texts(ops_bot)
    assert any("Всплеск ошибок" in t for t in sent)
    assert not any("Новая ошибка" in t for t in sent)  # обычные приостановлены


async def test_hourly_cap_counts_hidden(database, ops_bot, monkeypatch):
    monkeypatch.setattr(settings, "OPS_MAX_PER_HOUR", 1)
    for i in range(2):
        ns = {}
        exec(f"def h{i}():\n    raise KeyError({i})", ns)
        logging.getLogger("bot.x").error("e", exc_info=caught(ns[f"h{i}"]))
    await sink.flush_once(now=1000)
    assert len(texts(ops_bot)) == 1
    assert service.throttle.hidden == 1


async def test_critical_bypasses_cap_and_mute(database, ops_bot, monkeypatch):
    from app.features.vault.service import VaultError

    monkeypatch.setattr(settings, "OPS_MAX_PER_HOUR", 0)
    logging.getLogger("bot.vault").error(
        "e", exc_info=caught(lambda: (_ for _ in ()).throw(VaultError("k")))
    )
    await sink.flush_once(now=1000)
    assert len(texts(ops_bot)) == 1 and "Критичная" in texts(ops_bot)[0]


async def test_db_failure_requeues_and_notifies_once(database, ops_bot, monkeypatch):
    async def broken(items, now):
        raise RuntimeError("db down")

    monkeypatch.setattr(service, "process", broken)
    monkeypatch.setattr(sink, "_last_db_notice", 0.0)
    logging.getLogger("bot.x").error("e", exc_info=caught())
    assert await sink.flush_once(now=1000) == 0
    assert any("База данных" in t and "недоступна" in t for t in texts(ops_bot))
    assert len(sink._pending) == 1  # событие не потеряно


# --- кнопки ------------------------------------------------------------------------


def _cq(user_id, data):
    answers, edits = [], []

    async def answer(text=None, show_alert=False):
        answers.append(text)

    async def edit_text(text=None, **kw):
        edits.append(
            {
                "text": text,
                "rich": kw.get("rich_message"),
                "markup": kw.get("reply_markup"),
            }
        )

    msg = types.SimpleNamespace(edit_text=edit_text)
    cq = types.SimpleNamespace(
        from_user=types.SimpleNamespace(id=user_id),
        data=data,
        message=msg,
        answer=answer,
    )
    return cq, answers, edits


async def test_buttons_check_admin_every_time(database, ops_bot):
    from app.features.ops.bot import on_button

    row = await ErrorEvent.create(
        fingerprint="f" * 40,
        component="bot",
        kind="K",
        place="a.py:1 f",
        first_at=1,
        last_at=1,
        sample="S",
    )
    cq, answers, _ = _cq(111, f"ops:ok:{row.id}")  # не админ
    await on_button(cq)
    assert answers == ["Нет доступа"]
    assert (await ErrorEvent.get(id=row.id)).acked_at is None

    cq, _, _ = _cq(ADMIN, f"ops:ok:{row.id}")
    await on_button(cq)
    assert (await ErrorEvent.get(id=row.id)).acked_at

    cq, _, _ = _cq(ADMIN, f"ops:mute:{row.id}")
    await on_button(cq)
    assert (await ErrorEvent.get(id=row.id)).muted_until

    cq, _, edits = _cq(ADMIN, f"ops:info:{row.id}:0")
    await on_button(cq)
    assert edits[0]["rich"].model_dump_json().count("S") and "Свернуть" in str(
        edits[0]["markup"]
    )
    cq, _, edits = _cq(ADMIN, f"ops:less:{row.id}:0")
    await on_button(cq)
    assert "Подробнее" in str(edits[0]["markup"])


# --- проверка старта ---------------------------------------------------------------


async def _set_aerich(version):
    conn = Tortoise.get_connection("default")
    await conn.execute_script(
        'CREATE TABLE IF NOT EXISTS "aerich" (id INTEGER PRIMARY KEY, version VARCHAR(255), '
        "app VARCHAR(100), content TEXT)"
    )
    await conn.execute_script('DELETE FROM "aerich"')
    if version:
        await conn.execute_query(
            (
                "INSERT INTO aerich (id, version, app, content) VALUES (1, ?, 'models', '{}')"
                if "sqlite" in settings.DB_URL
                else "INSERT INTO aerich (id, version, app, content) VALUES (1, $1, 'models', '{}')"
            ),
            [version],
        )


def test_repo_version_is_last_migration_file():
    assert startup.repo_version() >= 25


async def test_migration_equal_passes(database):
    await _set_aerich(f"{startup.repo_version()}_20261126000000_x.py")
    await startup.check_migrations()


@pytest.mark.parametrize("delta", [-1, 1])
async def test_migration_mismatch_refuses_both_directions(database, delta):
    await _set_aerich(f"{startup.repo_version() + delta}_20261126000000_x.py")
    with pytest.raises(startup.MigrationMismatch):
        await startup.check_migrations()


async def test_no_aerich_table_is_mismatch(database):
    with pytest.raises(startup.MigrationMismatch) as info:
        await startup.check_migrations()
    assert info.value.db is None


async def test_skip_flag_disables_check_only_when_set(database, monkeypatch):
    monkeypatch.setattr(settings, "SKIP_MIGRATION_CHECK", True)
    await startup.check_migrations()


async def test_failure_is_announced_to_admin(database, ops_bot):
    await startup.announce_failure(startup.MigrationMismatch(24, 25))
    text = texts(ops_bot)[0]
    assert ops_bot.rich_sent[0]["chat_id"] == ADMIN
    assert "24" in text and "25" in text and "aerich upgrade" in text


async def test_failure_text_has_no_dsn(database, ops_bot):
    await startup.announce_failure(
        RuntimeError(f"connect {settings.DB_URL} failed"), stage="db"
    )
    assert settings.DB_URL not in texts(ops_bot)[0]


async def test_vault_failure_announced(database, ops_bot):
    from app.features.vault.service import VaultError

    await startup.announce_failure(
        VaultError("нет мастер-ключа версии 2"), stage="vault"
    )
    assert "нет мастер-ключа версии 2" in texts(ops_bot)[0]


async def test_started_report_silent_when_green(database, ops_bot, monkeypatch):
    await _set_aerich(f"{startup.repo_version()}_x.py")
    monkeypatch.setattr(settings, "WEBHOOK_BASE_URL", "")
    monkeypatch.setattr(settings, "ADMIN_USER_IDS", str(ADMIN))
    await startup.report_started(delay=0)
    sent = ops_bot.rich_sent[0]
    assert sent["disable_notification"] is False  # webhook пуст → не «зелёное»
    dump = sent["rich_message"].model_dump_json()
    assert ("Запуск бота" in dump and "в норме" not in dump) or "мс" in dump


def _rich_dump(ops_bot) -> str:
    return ops_bot.rich_sent[0]["rich_message"].model_dump_json()


async def test_started_is_a_two_column_table_without_noise(
    database, ops_bot, monkeypatch
):
    await _set_aerich(f"{startup.repo_version()}_x.py")
    monkeypatch.setattr(settings, "ADMIN_USER_IDS", str(ADMIN))
    await startup.report_started(delay=0)
    message = ops_bot.rich_sent[0]["rich_message"]
    kinds = [block.type for block in message.blocks]
    assert "table" in kinds and "details" in kinds  # полный список свёрнут (задача 50)
    dump = message.model_dump_json()
    assert settings.DB_URL not in dump and settings.BOT_TOKEN not in dump
    for label in ("Сборка", "Миграция", "База данных", "Вебхук", "Шифрование"):
        assert label in dump
    for noise in ("·", "Подробнее", "Все проверки", "Всё в порядке"):
        assert noise not in dump
    assert callbacks(ops_bot.rich_sent[0]) == ["adm:panel"]


async def test_userbot_line_hidden_when_not_configured(database, ops_bot, monkeypatch):
    await _set_aerich(f"{startup.repo_version()}_x.py")
    monkeypatch.setattr(settings, "ADMIN_USER_IDS", str(ADMIN))
    monkeypatch.setattr(settings, "TELEGRAM_API_ID", 0)
    monkeypatch.setattr(settings, "TELEGRAM_API_HASH", "")
    report = await health.collect()
    assert "userbot_off" not in {c.name for c in report.checks}
    assert not any(c.name.startswith("userbot") for c in report.checks)


async def test_started_falls_back_to_html_when_rich_fails(
    database, ops_bot, monkeypatch
):
    await _set_aerich(f"{startup.repo_version()}_x.py")
    monkeypatch.setattr(settings, "ADMIN_USER_IDS", str(ADMIN))

    async def broken(**_kwargs):
        raise RuntimeError("rich down")

    monkeypatch.setattr(ops_bot, "send_rich_message", broken)
    await startup.report_started(delay=0)
    text = ops_bot.sent[0]["text"]
    assert "Запуск бота" in text and "<b>Сборка:</b>" in text
    assert not ops_bot.html_problems


# --- /health/deep и /status --------------------------------------------------------


async def test_collect_reports_failed_migration(database, ops_bot):
    report = await health.collect(deep=True)
    assert report.status == "fail"
    assert {c.name: c.status for c in report.checks}["migrations"] == "fail"
    assert report.errors is not None and report.env["BOT_TOKEN"] is True


def test_health_deep_requires_secret_or_admin(monkeypatch):
    from app.main import app

    monkeypatch.setattr(settings, "HEALTH_SECRET", "s3cret-value")
    client = TestClient(app)
    assert client.get("/health/deep").status_code == 403
    assert (
        client.get("/health/deep", headers={"X-Health-Secret": "wrong"}).status_code
        == 403
    )
    assert client.get("/health").json() == {"status": "ok"}  # лёгкий остаётся лёгким


def test_request_id_header_and_500_body():
    """Отдельное приложение с теми же middleware и обработчиком: глобальный `app`
    (его схему сверяют другие тесты) не трогаем."""
    from fastapi import FastAPI

    from app.features.ops.middleware import RequestContextMiddleware
    from app.main import app as real_app
    from app.main import unhandled_error

    mini = FastAPI()
    mini.add_middleware(RequestContextMiddleware)
    mini.exception_handler(Exception)(unhandled_error)

    @mini.get("/_boom")
    async def _boom():
        raise RuntimeError(SECRET_TEXT)

    client = TestClient(mini, raise_server_exceptions=False)
    res = client.get("/_boom")
    assert res.status_code == 500
    body = res.json()
    assert body["code"] == "internal_error"
    assert body["request_id"] == res.headers["x-request-id"]
    assert SECRET_TEXT not in res.text
    # и на настоящем приложении заголовок есть
    assert TestClient(real_app).get("/health").headers["x-request-id"]


async def test_status_command_only_for_admin(database, ops_bot, monkeypatch):
    from app.features.admin.filters import IsAdmin

    check = IsAdmin()
    assert await check(types.SimpleNamespace(from_user=types.SimpleNamespace(id=ADMIN)))
    assert not await check(types.SimpleNamespace(from_user=types.SimpleNamespace(id=1)))
    assert not await check(types.SimpleNamespace(from_user=None))


async def test_retention_purges_old_events(database):
    from app.features.ops.retention import purge_error_events

    await ErrorEvent.create(
        fingerprint="a" * 40,
        component="bot",
        kind="K",
        place="p",
        first_at=1,
        last_at=1,
    )
    await ErrorEvent.create(
        fingerprint="b" * 40,
        component="bot",
        kind="K",
        place="p",
        first_at=10**10,
        last_at=10**10,
    )
    assert await purge_error_events(now=10**9) == 1
    assert await ErrorEvent.all().count() == 1


async def test_background_task_failure_goes_to_journal(database, ops_bot):
    from app.platform.tasks import spawn

    async def dies():
        raise KeyError("x")

    spawn(dies(), name="dies")
    await asyncio.sleep(0.05)
    await sink.flush_once(now=1000)
    assert (await ErrorEvent.get()).kind == "KeyError"


# --- сквозные ----------------------------------------------------------------------


async def test_webhook_failure_logs_no_message_text(database, caplog, monkeypatch):
    """Раньше при сбое в лог Render уходил ВЕСЬ апдейт, то есть текст переписки."""
    import hmac as _hmac  # noqa: F401

    from app import main

    async def failing(bot, data):
        raise ValueError("упало")

    monkeypatch.setattr(main.dp, "feed_webhook_update", failing)
    request = types.SimpleNamespace(
        json=lambda: _async({"update_id": 99, "message": {"text": SECRET_TEXT}})
    )
    with caplog.at_level(logging.INFO):
        res = await main.telegram_webhook(request, settings.WEBHOOK_SECRET)
    assert res.status_code == 200
    assert SECRET_TEXT not in caplog.text
    assert "апдейт 99" in caplog.text


async def _async(value):
    return value


async def test_aiogram_failure_end_to_end(database, ops_bot, caplog):
    """Настоящий Dispatcher: ошибка хендлера попадает в журнал один раз, контекст в логе."""
    from aiogram import Bot, Dispatcher, Router
    from aiogram.types import Chat, Message, Update, User

    from app.features.ops.middleware import OpsContextMiddleware
    from app.platform.logging_config import configure_logging
    from app.platform.telegram.middleware import UpdateLoggingMiddleware

    router = Router()

    @router.message()
    async def handler(message):
        raise KeyError("x")

    dp = Dispatcher()
    dp.update.outer_middleware(OpsContextMiddleware("bot"))
    dp.update.outer_middleware(UpdateLoggingMiddleware())
    dp.include_router(router)
    update = Update(
        update_id=555,
        message=Message(
            message_id=1,
            date=1,
            chat=Chat(id=7, type="private"),
            from_user=User(id=7, is_bot=False, first_name="x"),
            text=SECRET_TEXT,
        ),
    )
    configure_logging()
    sink.install()
    with caplog.at_level(logging.INFO), pytest.raises(KeyError):
        await dp.feed_update(Bot("1:T"), update)
    await sink.flush_once(now=1000)
    row = await ErrorEvent.get()
    assert row.component == "bot" and row.count == 1 and row.kind == "KeyError"
    assert SECRET_TEXT not in caplog.text


async def test_pipeline_step_name_bound_to_context():
    from app.platform.telegram.pipeline import _named

    async def record_history(handler, message, data):
        return log_context.current().get("step")

    log_context.reset()
    assert await _named(record_history)(None, None, {}) == "record_history"


async def test_health_deep_with_secret(database, ops_bot, monkeypatch):
    from app.features.ops.health_api import health_deep

    monkeypatch.setattr(settings, "HEALTH_SECRET", "s3cret-value")
    report = await health_deep(
        x_health_secret="s3cret-value", x_telegram_init_data=None
    )
    assert report.build and report.env["BOT_TOKEN"]
    dumped = report.model_dump_json()
    assert "s3cret-value" not in dumped and settings.BOT_TOKEN not in dumped


# --- scripts/smoke.py --------------------------------------------------------------


def test_smoke_init_data_is_valid_for_the_server():
    import json as _json

    from app.platform.telegram.auth import validate_init_data
    from scripts.smoke import make_init_data

    parsed = validate_init_data(
        make_init_data(settings.BOT_TOKEN, ADMIN), settings.BOT_TOKEN
    )
    assert _json.loads(parsed["user"])["id"] == ADMIN


def test_smoke_picks_only_safe_get_endpoints():
    from app.main import app
    from scripts.smoke import pick_endpoints

    paths = pick_endpoints(app.openapi())
    assert "/api/home" in paths
    assert not any("{" in p or "export" in p or "avatar" in p for p in paths)


async def test_smoke_vault_counts_failures_without_alerts(database, monkeypatch):
    import time as _time

    from app.features.ai.models import AiDraft
    from app.features.alerts.models import Alert
    from app.features.vault import service as vault
    from scripts.smoke import check_vault
    from tests.conftest import TEST_MASTER_KEYS

    vault.configure(TEST_MASTER_KEYS)
    sealed = await vault.seal_values("ai_drafts", ADMIN, {"text": "привет"})
    await AiDraft.create(
        owner_id=ADMIN,
        chat_id=1,
        source_message_id=1,
        created_at=int(_time.time()),
        **sealed,
    )
    assert await check_vault(10) == ([], 1)

    # ломаем шифротекст: проблема найдена, владельцу alert НЕ уходит
    await AiDraft.all().update(text="AAAA")
    problems, checked = await check_vault(10)
    assert checked == 1 and "ai_drafts" in problems[0]
    assert await Alert.all().count() == 0
    assert not vault.failed_owners


def test_ops_logic_modules_do_not_import_aiogram():
    from pathlib import Path

    base = Path(__file__).resolve().parent.parent / "app" / "features" / "ops"
    for name in ("service.py", "scrub.py", "models.py", "state.py"):
        text = (base / name).read_text(encoding="utf-8")
        assert "import aiogram" not in text and "from aiogram" not in text, name


# --- отказ запуска без БД (задача 48) ------------------------------------------------


async def _break_db(monkeypatch):
    """Любое обращение к БД бросает: таблиц нет или хост недоступен."""
    from tortoise import Tortoise

    async def boom(*_a, **_kw):
        raise ConnectionError("БД недоступна")

    conn = Tortoise.get_connection("default")
    for name in ("execute_query", "execute_query_dict", "execute_script"):
        monkeypatch.setattr(conn, name, boom)


async def test_failure_is_announced_even_when_db_is_down(
    database, ops_bot, monkeypatch
):
    """Получатели из env, язык по умолчанию, пояс UTC: БД не нужна вовсе."""
    from app.platform.ttl_cache import clear_all

    clear_all()  # кэши ролей и языка не должны спасать тест
    await _break_db(monkeypatch)
    await startup.announce_failure(startup.DbUnavailable("TimeoutError"), stage="db")
    assert ops_bot.rich_sent[0]["chat_id"] == ADMIN
    assert "нет связи с базой" in texts(ops_bot)[0]


async def test_failure_is_announced_without_admin_tables(database, ops_bot):
    """Чистая база без миграций: таблиц admin_users и user_locale ещё нет."""
    from tortoise import Tortoise

    from app.platform.ttl_cache import clear_all

    await Tortoise.get_connection("default").execute_script(
        "DROP TABLE admin_users; DROP TABLE user_locale;"
    )
    clear_all()
    await startup.announce_failure(startup.MigrationMismatch(None, 39))
    assert ops_bot.rich_sent[0]["chat_id"] == ADMIN
    assert "39" in texts(ops_bot)[0]


async def test_check_db_retries_before_giving_up(database, monkeypatch):
    from tortoise import Tortoise

    calls = []

    async def flaky(sql, *a, **kw):
        calls.append(sql)
        if len(calls) < 3:
            raise TimeoutError
        return None

    monkeypatch.setattr(Tortoise.get_connection("default"), "execute_query", flaky)
    await startup.check_db()
    assert len(calls) == 3


async def test_check_db_fails_after_all_attempts(database, monkeypatch):
    from tortoise import Tortoise

    async def boom(*_a, **_kw):
        raise ConnectionError

    monkeypatch.setattr(Tortoise.get_connection("default"), "execute_query", boom)
    monkeypatch.setattr(startup, "_DB_ATTEMPT_TIMEOUTS", (1, 1))
    with pytest.raises(startup.DbUnavailable, match="ConnectionError"):
        await startup.check_db()


# --- 1. сообщение о запуске ----------------------------------------------------------


async def _report(monkeypatch, *, broken: str | None = None):
    await _set_aerich(f"{startup.repo_version()}_x.py")
    report = await health.collect()
    if broken:
        check = next(c for c in report.checks if c.name == f"feature:{broken}")
        check.status, check.info = "warn", {"state": "error"}
    return build(report, View("ru", 0))


def _split(panel):
    head, _, full = str(panel).partition("<blockquote expandable>")
    return head, full


async def test_startup_short_part_has_only_problems(database, monkeypatch):
    panel = await _report(monkeypatch, broken="linkscan")
    head, full = _split(panel)
    assert "Linkscan:</b> ошибка" in head
    assert "Рассылки" not in head and "Шифрование" in full
    assert "Функции:</b> работают" in head and " мс" in head
    assert "Все статусы" in full and "Рассылки:</b> работает" in full
    kinds = [block.type for block in panel.rich.blocks]
    assert kinds.count("table") == 1 and "details" in kinds


async def test_startup_buttons_open_health_tab(database, ops_bot, monkeypatch):
    monkeypatch.setattr(settings, "WEBAPP_URL", "https://app.example/")
    await notify.send_health(await health.collect(), ids=frozenset({ADMIN}))
    (row,) = ops_bot.rich_sent[0]["reply_markup"].inline_keyboard
    assert row[0].web_app.url == "https://app.example/admin?tab=health"
    assert row[1].callback_data == "adm:panel"


# --- 5. «Понятно» и «Заглушить» ------------------------------------------------------


async def _event(severity: int = 0) -> ErrorEvent:
    return await ErrorEvent.create(
        fingerprint=str(severity) * 40,
        component="bot",
        kind="K",
        place="a.py:1 f",
        severity=severity,
        count=5,
        notified_count=2,
        notified_at=1,
        first_at=1,
        last_at=1,
        sample="S",
    )


async def _press(data: str):
    from app.features.ops.bot import on_button

    cq, answers, edits = _cq(ADMIN, data)
    await on_button(cq)
    return answers, edits


def _actions(markup) -> list[str]:
    return [b.callback_data.split(":")[1] for r in markup.inline_keyboard for b in r]


async def test_ack_restarts_usual_interval_and_is_shown(database, ops_bot):
    row = await _event()
    _, edits = await _press(f"ops:ok:{row.id}:0")
    row = await ErrorEvent.get(id=row.id)
    assert row.notified_count == 5 and row.notified_at == row.acked_at
    assert row.muted_until is None
    assert "принято" in edits[0]["rich"].model_dump_json()
    assert _actions(edits[0]["markup"]) == ["info"]
    base = {
        "critical": False,
        "count": 6,
        "notified_count": 5,
        "notified_at": row.notified_at,
        "muted_until": None,
        "repeat_seconds": 3600,
    }
    assert service.decide(**base, now=row.notified_at + 100) is None
    assert service.decide(**base, now=row.notified_at + 3600) == "repeat"


async def test_mute_is_shown_and_survives_expand(database, ops_bot):
    row = await _event()
    _, edits = await _press(f"ops:mute:{row.id}:0")
    assert "заглушены до" in edits[0]["rich"].model_dump_json()
    assert _actions(edits[0]["markup"]) == ["info"]
    _, edits = await _press(f"ops:info:{row.id}:0")
    assert "заглушены до" in edits[0]["rich"].model_dump_json()
    assert _actions(edits[0]["markup"]) == ["less"]


async def test_critical_error_cannot_be_muted(database, ops_bot):
    row = await _event(severity=1)
    keyboard = notify.keyboard(row.id, "ru", critical=True)
    assert _actions(keyboard) == ["info", "ok"]
    answers, _ = await _press(f"ops:mute:{row.id}:0")  # старое сообщение
    assert "не заглушаются" in answers[0]
    assert (await ErrorEvent.get(id=row.id)).muted_until is None

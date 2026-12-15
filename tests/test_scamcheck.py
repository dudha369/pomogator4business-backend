"""Scamcheck: базы (CAS, lols.bot), кэш, защита от сбоев, уведомление, кнопка выключения."""

import asyncio
import logging
import types

import pytest

from app.features.chats.queries import is_known_chat
from app.features.linkscan.verdict import CLEAN, DANGER, SUSPICIOUS
from app.features.scamcheck import age, providers, render, service
from app.features.scamcheck.bot import turn_off
from app.platform.tasks import _tasks
from config import settings
from db.models.module_settings import list_disabled_modules
from tests.conftest import (
    CONNECTION_ID,
    OWNER_ID,
    make_message,
    on_business_message,
)

CHAT = 777


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    """Сети нет: ответы баз подставляет тест. Кэш и состояние баз — чистые."""
    service.clear_cache()
    monkeypatch.setattr(providers, "SOURCES", (providers.CAS(), providers.Lols()))
    calls = []

    async def no_network(method, url, **kwargs):
        calls.append(url)
        return 0, None

    monkeypatch.setattr(providers, "http_json", no_network)
    return calls


def fake_http(monkeypatch, cas=None, lols=None):
    calls = []

    async def http(method, url, **kwargs):
        calls.append(url)
        return (lols if "lols" in url else cas) or (0, None)

    monkeypatch.setattr(providers, "http_json", http)
    return calls


CAS_HIT = (200, {"ok": True, "result": {"offenses": 2}})
CAS_NONE = (200, {"ok": False, "description": "Record not found."})
LOLS_CLEAN = (200, {"ok": True, "banned": False})


async def drain():
    while _tasks:
        await asyncio.gather(*list(_tasks))


# --- базы -------------------------------------------------------------------


async def test_cas_verdicts(monkeypatch):
    cas = providers.CAS()
    fake_http(monkeypatch, cas=CAS_HIT)
    verdict = await cas.lookup(1)
    assert (verdict.level, verdict.reasons) == (DANGER, ("cas_ban",))
    fake_http(monkeypatch, cas=CAS_NONE)
    assert (await cas.lookup(1)).level == CLEAN
    fake_http(monkeypatch, cas=(500, None))
    assert await cas.lookup(1) is None
    fake_http(monkeypatch, cas=(200, {"ok": False, "description": "Bad request"}))
    assert await cas.lookup(1) is None  # чужая ошибка — не «чисто»


@pytest.mark.parametrize(
    ("body", "level", "reasons"),
    [
        ({"ok": True, "banned": True}, DANGER, ("lols_ban",)),
        ({"banned": False, "scammer": 1}, DANGER, ("lols_scammer",)),
        ({"ok": True, "banned": False, "scammer": "false"}, CLEAN, ()),
    ],
)
async def test_lols_verdicts(monkeypatch, body, level, reasons):
    fake_http(monkeypatch, lols=(200, body))
    verdict = await providers.Lols().lookup(1)
    assert (verdict.level, verdict.reasons) == (level, reasons)


async def test_lols_unknown_shape_is_no_answer(monkeypatch):
    fake_http(monkeypatch, lols=(200, {"error": "x"}))
    assert await providers.Lols().lookup(1) is None


async def test_lols_spam_factor_threshold(monkeypatch):
    fake_http(monkeypatch, lols=(200, {"ok": True, "banned": False, "spam_factor": 70}))
    assert (await providers.Lols().lookup(1)).level == CLEAN  # порог выключен
    monkeypatch.setattr(settings, "SCAMCHECK_LOLS_SPAM_FACTOR", 50)
    verdict = await providers.Lols().lookup(1)
    assert (verdict.level, verdict.reasons) == (SUSPICIOUS, ("lols_spam",))


async def test_failures_pause_source(monkeypatch):
    calls = fake_http(monkeypatch, cas=(500, None))
    cas = providers.CAS()
    for _ in range(providers.FAIL_LIMIT + 2):
        assert await cas.check(1) is None
    assert len(calls) == providers.FAIL_LIMIT  # дальше база на паузе: сеть не трогаем


async def test_rate_limit_skips_request(monkeypatch):
    monkeypatch.setattr(settings, "SCAMCHECK_CAS_PER_MIN", 1)
    calls = fake_http(monkeypatch, cas=CAS_NONE)
    cas = providers.CAS()
    assert await cas.check(1) is not None
    assert await cas.check(2) is None
    assert len(calls) == 1


async def test_disabled_source_is_not_called(monkeypatch):
    monkeypatch.setattr(settings, "SCAMCHECK_CAS", False)
    calls = fake_http(monkeypatch, cas=CAS_HIT, lols=LOLS_CLEAN)
    result = await service.check(5)
    assert result.answered == ("lols",)
    assert all("cas.chat" not in url for url in calls)


# --- сервис и кэш -------------------------------------------------------------


async def test_service_merges_and_caches(monkeypatch):
    calls = fake_http(monkeypatch, cas=CAS_HIT, lols=LOLS_CLEAN)
    result = await service.check(9)
    assert result.verdict.level == DANGER
    assert set(result.answered) == {"cas", "lols"}
    await service.check(9)
    assert len(calls) == 2  # второй раз — из кэша


async def test_service_does_not_cache_failures(monkeypatch):
    calls = fake_http(monkeypatch)
    result = await service.check(9)
    assert not result.checked
    await service.check(9)
    assert len(calls) == 4


async def test_service_survives_timeout(monkeypatch):
    monkeypatch.setattr(settings, "SCAMCHECK_TIMEOUT", 0.05)

    async def slow(method, url, **kwargs):
        await asyncio.sleep(1)
        return 200, {}

    monkeypatch.setattr(providers, "http_json", slow)
    result = await service.check(3)
    assert not result.checked


# --- возраст ---------------------------------------------------------------


def test_age_is_monotonic_and_bounded():
    years = [
        age.approx_year(i)
        for i in (50_000_000, 150_000_000, 1_000_000_000, 6_000_000_000, 9_500_000_000)
    ]
    assert years == sorted(years)
    assert age.approx_year(0) is None
    assert age.approx_year(9_500_000_000) == 2026


# --- уведомление -------------------------------------------------------------


def _user(username=None):
    return types.SimpleNamespace(id=555, full_name="Аня <b>", username=username)


def test_clean_notice_has_one_line_and_no_details():
    result = service.Result(providers.Verdict(), ("cas",))
    text = render.build_text("ru", _user("anya_x"), result, 2024)
    assert "В базах не найден" in text
    assert "blockquote" not in text and "CAS" not in text
    assert "@anya_x" in text and "≈ 2024" in text
    assert "&lt;b&gt;" in text  # имя экранируется


def test_finding_notice_has_expandable_details_for_answered_sources_only():
    verdict = providers.Verdict(DANGER, ("lols_ban",), ("lols",))
    text = render.build_text("ru", _user(), service.Result(verdict, ("lols",)), None)
    assert "Найден в базе" in text
    assert "<blockquote expandable>" in text and "lols.bot" in text
    assert "CAS" not in text


def test_unreachable_notice_mentions_no_databases():
    text = render.build_text("ru", _user(), service.Result(providers.Verdict()), None)
    assert "Проверить не удалось" in text
    assert "lols" not in text and "CAS" not in text and "API" not in text


def test_notice_texts_exist_in_all_languages():
    from app.platform.i18n import LOCALES

    keys = {k for k in LOCALES["ru"] if k.startswith("sc.")}
    assert keys
    for locale in ("en", "uk"):
        assert keys == {k for k in LOCALES[locale] if k.startswith("sc.")}


# --- конвейер ----------------------------------------------------------------


async def test_new_contact_gets_single_rich_notice(connection, bot, monkeypatch):
    fake_http(monkeypatch, cas=CAS_NONE, lols=LOLS_CLEAN)
    await on_business_message(make_message("привет", chat_id=CHAT, from_id=CHAT), bot)
    await drain()
    assert len(bot.rich_sent) == 1 and not bot.sent
    assert await is_known_chat(OWNER_ID, CHAT)
    buttons = [
        b for row in bot.rich_sent[0]["reply_markup"].inline_keyboard for b in row
    ]
    assert [b.callback_data for b in buttons if b.callback_data] == ["sc:off"]
    await on_business_message(make_message("ещё", chat_id=CHAT, from_id=CHAT), bot)
    await drain()
    assert len(bot.rich_sent) == 1  # только один раз


async def test_pipeline_not_blocked_by_slow_database(connection, bot, monkeypatch):
    gate = asyncio.Event()

    async def hang(method, url, **kwargs):
        await gate.wait()
        return 0, None

    monkeypatch.setattr(providers, "http_json", hang)
    await asyncio.wait_for(
        on_business_message(make_message("привет", chat_id=CHAT, from_id=CHAT), bot), 1
    )
    gate.set()
    await drain()


async def test_rich_failure_falls_back_to_html(connection, bot, monkeypatch):
    fake_http(monkeypatch, cas=CAS_HIT)

    async def broken(**kwargs):
        raise RuntimeError("no rich")

    monkeypatch.setattr(bot, "send_rich_message", broken, raising=False)
    await on_business_message(make_message("привет", chat_id=CHAT, from_id=CHAT), bot)
    await drain()
    assert len(bot.sent) == 1
    assert "<blockquote expandable>" in bot.sent[0]["text"]


async def test_logs_have_no_message_text(connection, bot, monkeypatch, caplog):
    fake_http(monkeypatch, cas=CAS_NONE)
    with caplog.at_level(logging.DEBUG):
        await on_business_message(
            make_message("секретный текст", chat_id=CHAT, from_id=CHAT), bot
        )
        await drain()
    ours = [r.getMessage() for r in caplog.records if r.name == "bot.scamcheck"]
    assert "секретный текст" not in " ".join(ours)  # SQL-отладка драйвера не в счёт


class FakeCall:
    def __init__(self, markup):
        self.from_user = types.SimpleNamespace(id=OWNER_ID)
        self.answers = []
        self.message = types.SimpleNamespace(reply_markup=markup, edited=None)

        async def edit(reply_markup):
            self.message.edited = reply_markup

        self.message.edit_reply_markup = edit

    async def answer(self, text=None, **kwargs):
        self.answers.append(text)


async def test_turn_off_button_disables_module(connection):
    markup = render.keyboard("ru", _user("anya_x"))
    call = FakeCall(markup)
    await turn_off(call)
    assert "scam" in await list_disabled_modules(CONNECTION_ID)
    assert call.answers
    left = [b.text for row in call.message.edited.inline_keyboard for b in row]
    assert len(left) == 1  # осталась кнопка профиля

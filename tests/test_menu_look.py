"""Меню и инструкции (задача 46): уведомления о подключении, ссылки в настройки,
экран тарифа и покупка в два шага."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from aiogram.exceptions import TelegramBadRequest
from aiogram.methods import SendMessage
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from app.features.billing import bot as billing_bot
from app.features.billing.models import BillingState
from app.features.connection import marks, notices
from app.features.menu import screens, service
from app.features.menu.screens import Ctx
from app.platform.emoji import strip_tags
from app.platform.telegram.settings_links import (
    EDIT_PROFILE,
    SettingsLinkMiddleware,
)
from db.models.user_locale import set_locale
from tests import html_guard

USER = 901
RIGHTS = dict.fromkeys(service.REQUIRED_RIGHTS + service.OPTIONAL_RIGHTS, True)
ALL = json.dumps(RIGHTS)
NO_READ = json.dumps({**RIGHTS, "can_read_messages": False})


@pytest.fixture(autouse=True)
def _clean_marks():
    marks.clear()
    yield
    marks.clear()


class Bot:
    id = 1

    def __init__(self):
        self.sent: list[dict] = []
        self.removed: list[int] = []

    async def send_message(self, **kwargs):
        assert html_guard.problems("send_message", kwargs) == []
        self.sent.append(kwargs)
        return SimpleNamespace(message_id=100 + len(self.sent))

    async def delete_message(self, *, chat_id, message_id):
        self.removed.append(message_id)


async def onboard():
    await set_locale(USER, "ru")
    await service.accept_consent(USER)


def urls(markup):
    return [b.url for row in markup.inline_keyboard for b in row if b.url]


async def test_connected_notice_replaces_the_guide(database):
    await onboard()
    bot = Bot()
    marks.remember(USER, bot.id, "guide", 55)
    await notices.post(bot, USER, USER, True, ALL)
    assert bot.removed == [55]
    assert "Бот подключён" in bot.sent[0]["text"]
    assert marks.get(USER).message_id == 101


async def test_disconnect_then_reconnect_keeps_one_notice(database):
    await onboard()
    bot = Bot()
    await notices.post(bot, USER, USER, False, ALL)
    assert urls(bot.sent[0]["reply_markup"]) == [EDIT_PROFILE]
    await notices.post(bot, USER, USER, True, ALL)
    assert bot.removed == [101]


async def test_missing_rights_notice_turns_into_connected(database):
    await onboard()
    bot = Bot()
    await notices.post(bot, USER, USER, True, NO_READ)
    assert "читать сообщения" in bot.sent[0]["text"]
    await notices.rights_changed(bot, USER, USER, NO_READ)
    assert len(bot.sent) == 1
    await notices.rights_changed(bot, USER, USER, ALL)
    assert "Бот подключён" in bot.sent[1]["text"] and bot.removed == [101]


async def test_without_consent_the_notice_does_not_promise_work(database):
    bot = Bot()
    await notices.post(bot, USER, USER, True, ALL)
    assert "остался один шаг" in bot.sent[0]["text"]
    assert bot.sent[0]["reply_markup"] is None


async def test_message_reused_by_another_screen_is_not_deleted(database):
    await onboard()
    bot = Bot()
    marks.remember(USER, bot.id, "guide", 55)
    marks.forget(USER, 55)
    await notices.post(bot, USER, USER, True, ALL)
    assert bot.removed == []


async def test_foreign_bot_message_is_not_deleted(database):
    await onboard()
    bot = Bot()
    marks.remember(USER, 2, "guide", 55)
    await notices.post(bot, USER, USER, True, ALL)
    assert bot.removed == []


def _send_with_settings_button():
    markup = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="a", url=EDIT_PROFILE)],
            [InlineKeyboardButton(text="b", callback_data="m:main")],
        ]
    )
    return SendMessage(chat_id=1, text="x", reply_markup=markup)


async def test_rejected_settings_link_is_dropped_and_resent():
    method = _send_with_settings_button()
    error = TelegramBadRequest(method=method, message="Bad Request: BUTTON_URL_INVALID")
    request = AsyncMock(side_effect=[error, "ok"])
    assert await SettingsLinkMiddleware()(request, None, method) == "ok"
    resent = request.await_args.args[1]
    assert len(resent.reply_markup.inline_keyboard) == 1


async def test_other_errors_are_not_retried():
    method = _send_with_settings_button()
    error = TelegramBadRequest(method=method, message="Bad Request: chat not found")
    request = AsyncMock(side_effect=error)
    with pytest.raises(TelegramBadRequest):
        await SettingsLinkMiddleware()(request, None, method)
    assert request.await_count == 1


@pytest.mark.parametrize("locale", ["ru", "en", "uk"])
async def test_screens_fit_caption_and_keep_valid_html(database, locale):
    await onboard()
    ctx = Ctx(USER, locale, "a" * 32, "A")
    names = ["plan", "biz", "tut", "mirror", "set", "fn"]
    names += [f"tut:{topic}" for topic in ("business", "userbot", "mirror", "archive")]
    for name in names:
        text, _ = await screens.render(name, ctx)
        assert len(strip_tags(text)) <= 1024, name
        assert html_guard.problems(name, {"text": text, "parse_mode": "html"}) == []
        assert "[[" not in text, name


async def test_cancel_subscription_button_only_with_subscription(database):
    await onboard()
    ctx = Ctx(USER, "ru", "bot", "A")
    _, markup = await screens.render("plan", ctx)
    data = [b.callback_data for row in markup.inline_keyboard for b in row]
    assert "bill:ref" in data and "bill:sub" not in data
    await BillingState.create(owner_id=USER, sub_charge_id="charge")
    _, markup = await screens.render("plan", ctx)
    data = [b.callback_data for row in markup.inline_keyboard for b in row]
    assert "bill:sub" in data


def _call(data):
    message = SimpleNamespace(edit_text=AsyncMock(), answer=AsyncMock())
    return SimpleNamespace(
        data=data,
        from_user=SimpleNamespace(id=USER),
        message=message,
        answer=AsyncMock(),
    )


async def test_purchase_takes_two_steps(database):
    await onboard()
    first = _call("bill:menu")
    await billing_bot.on_menu(first)
    markup = first.message.edit_text.await_args.kwargs["reply_markup"]
    data = [b.callback_data for row in markup.inline_keyboard for b in row]
    assert data == ["bill:plan:pro", "bill:plan:max", "m:plan"]

    second = _call("bill:plan:max")
    await billing_bot.on_plan(second)
    markup = second.message.edit_text.await_args.kwargs["reply_markup"]
    data = [b.callback_data for row in markup.inline_keyboard for b in row]
    assert data == [
        "bill:buy:max:day",
        "bill:buy:max:week",
        "bill:buy:max:month",
        "bill:menu",
    ]

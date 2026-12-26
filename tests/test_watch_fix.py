"""Наблюдение: надёжность проверки, частота, подарки, экраны бота (задача 52)."""

import asyncio
import logging
import time
import types

import pytest
from aiogram.exceptions import TelegramBadRequest, TelegramRetryAfter
from aiogram.methods import GetChat
from aiogram.types import MessageOriginHiddenUser

from app.features.gifts import present
from app.features.gifts import service as service_ready
from app.features.history.service import save_history
from app.features.userbot import events
from app.features.userbot.manager import manager
from app.features.watch import (
    access,
    bot_source,
    notices,
    queries,
    runner,
    screens,
    service,
    snapshot,
)
from app.features.watch import bot as watch_bot
from app.features.watch.models import WatchedPerson
from app.platform.i18n import LOCALES
from config import settings
from tests.conftest import CONNECTION_ID, OWNER_ID

PERSON = 7


def bad_request():
    return TelegramBadRequest(method=GetChat(chat_id=PERSON), message="chat not found")


class Gift:
    total_count, star_count = None, 25
    sticker = types.SimpleNamespace(emoji="🎁")

    def __init__(self, n):
        self.id = str(n)

    def model_dump(self, **kwargs):
        sticker = {"file_id": f"st{self.id}", "file_unique_id": self.id}
        return {"id": self.id, "star_count": 25, "sticker": sticker}


def gift(n, sender=None, text=None, when=100):
    return types.SimpleNamespace(
        type="regular",
        send_date=when,
        sender_user=sender,
        text=text,
        entities=None,
        gift=Gift(n),
    )


class Bot:
    """Bot API для проверки профиля: каждую часть можно «сломать»."""

    id = 1

    def __init__(self, chat_error=None, gift_pages=None, send_error=None):
        self.chat_error, self.send_error = chat_error, send_error
        self.gift_pages = gift_pages or [[gift(1)]]
        self.sent, self.name = [], "Ann"

    async def get_chat(self, user_id):
        if self.chat_error:
            raise self.chat_error
        return types.SimpleNamespace(
            type="private",
            first_name=self.name,
            last_name=None,
            username="ann",
            bio="hi",
            birthdate=None,
            personal_chat=None,
            photo=None,
            accent_color_id=1,
            background_custom_emoji_id=None,
            profile_accent_color_id=None,
            profile_background_custom_emoji_id=None,
        )

    async def get_user_gifts(self, user_id, offset, limit):
        page = int(offset or 0)
        return types.SimpleNamespace(
            gifts=self.gift_pages[page],
            total_count=sum(map(len, self.gift_pages)),
            next_offset=str(page + 1) if page + 1 < len(self.gift_pages) else None,
        )

    async def get_user_profile_audios(self, user_id, limit):
        return types.SimpleNamespace(audios=[], total_count=0)

    async def send_message(self, **kwargs):
        if self.send_error:
            raise self.send_error
        self.sent.append(kwargs)


@pytest.fixture(autouse=True)
def no_userbot(monkeypatch):
    monkeypatch.setattr(manager, "slots", {})


async def watched(user_id=PERSON):
    await queries.add(OWNER_ID, user_id)
    return await queries.row(OWNER_ID, user_id)


# --- части профиля и сбои -------------------------------------------------------


async def test_gifts_are_saved_when_get_chat_fails(connection):
    row = await watched()
    await runner.attempt(Bot(chat_error=bad_request()), row, 60)
    person = await queries.person(OWNER_ID, PERSON)
    assert person["state"]["gift_total"] == 1
    assert person["missed"] == "profile"
    assert person["checked_at"] and person["error"] is None


async def test_total_failure_is_recorded_and_retried_soon(connection, caplog):
    row = await watched()
    broken = Bot(chat_error=bad_request())

    async def fail(*args, **kwargs):
        raise bad_request()

    broken.get_user_gifts = broken.get_user_profile_audios = fail
    await runner.attempt(broken, row, 3600)
    saved = await WatchedPerson.get(id=row["id"])
    assert saved.fails == 1
    assert saved.error == "getChat: chat not found"
    assert saved.next_check_at - saved.attempted_at == 60  # не через час
    assert "getChat: chat not found" in caplog.text


def test_retry_delays():
    assert [runner.retry_delay(3600, n) for n in (1, 2, 3, 4)] == [60, 300, 1500, 3600]
    assert [runner.retry_delay(60, n) for n in (1, 3, 4)] == [60, 60, 900]


async def test_retry_after_pauses_the_loop(connection):
    await watched()
    flood = TelegramRetryAfter(GetChat(chat_id=PERSON), "slow", retry_after=42)
    assert await runner.run_once(Bot(chat_error=flood)) == -42


async def test_failed_notice_does_not_fail_the_check(connection):
    row = await watched()
    bot = Bot()
    await runner.attempt(bot, row, 60)
    bot.name, bot.send_error = "Bob", bad_request()
    await runner.attempt(bot, row, 60)
    person = await queries.person(OWNER_ID, PERSON)
    assert person["state"]["name"] == "Bob" and person["fails"] == 0


async def test_short_db_outage_alerts_only_after_three(monkeypatch, caplog):
    calls = 0

    async def down(bot):
        nonlocal calls
        calls += 1
        if calls > 3:
            raise asyncio.CancelledError
        raise TimeoutError

    async def no_sleep(delay):
        assert delay == runner.DB_RETRY

    monkeypatch.setattr(runner, "run_once", down)
    monkeypatch.setattr(runner.wake, "event", _Never)
    monkeypatch.setattr(runner.asyncio, "wait_for", _timeout(no_sleep))
    with caplog.at_level(logging.WARNING), pytest.raises(asyncio.CancelledError):
        await runner.run_watch_loop(None)
    levels = [r.levelno for r in caplog.records if r.name == "bot.watch"]
    assert levels == [logging.WARNING, logging.WARNING, logging.ERROR]


class _Never:
    def clear(self):
        pass

    async def wait(self):
        pass


def _timeout(check):
    async def wait_for(coro, timeout):  # noqa: ASYNC109 — подмена asyncio.wait_for
        coro.close()
        await check(timeout)
        raise TimeoutError

    return wait_for


# --- частота --------------------------------------------------------------------


async def test_interval_follows_the_plan(connection, monkeypatch):
    assert await access.interval(OWNER_ID) == 3600
    for plan, seconds in (("pro", 900), ("max", 60), ("admin", 60)):

        async def plan_of(owner_id, plan=plan):
            return {"plan": plan}

        monkeypatch.setattr(access, "plan_of", plan_of)
        assert await access.interval(OWNER_ID) == seconds


async def test_userbot_event_rechecks_after_seconds_not_minutes(connection):
    row = await watched()
    await WatchedPerson.filter(id=row["id"]).update(
        checked_at=int(time.time()) - 30, next_check_at=10**10
    )
    await events.Sink(OWNER_ID).profile_changed(PERSON)
    assert (await WatchedPerson.get(id=row["id"])).next_check_at == 0


async def test_check_now_has_a_cooldown(connection):
    await watched()
    assert await runner.check_now(Bot(), OWNER_ID, PERSON) == "ok"
    assert await runner.check_now(Bot(), OWNER_ID, PERSON) == "cooldown"
    assert await runner.check_now(Bot(), OWNER_ID, 999) == "missing"


# --- подарки ----------------------------------------------------------------------


async def test_all_gift_pages_are_read_and_twins_kept():
    bot = Bot(gift_pages=[[gift(1), gift(1)], [gift(2)]])
    profile = await bot_source.fetch(bot, PERSON)
    assert len(profile["gifts"]) == 3 and profile["gift_total"] == 3


def test_gift_line_names_sender_and_caption():
    sender = {"id": 5, "name": "Bob <b>", "username": "bob"}
    item = {"title": "🎁", "kind": "regular", "from": sender, "text": "hi <3"}
    line = notices.gift_line(item, "ru")
    assert '<a href="https://t.me/bob">Bob &lt;b&gt;</a>' in line and "hi &lt;3" in line
    anon = notices.gift_line({"title": "x", "kind": "unique", "from": None}, "ru")
    assert "анонимно" in anon
    old = notices.gift_line({"title": "x", "kind": "unique"}, "ru")
    assert "От:" not in old


# --- добавление -------------------------------------------------------------------


async def test_add_person_results(connection, monkeypatch):
    bot = Bot()
    assert await service.add_person(bot, OWNER_ID, OWNER_ID) == "self"
    assert await service.add_person(bot, OWNER_ID, PERSON) == "ok"
    assert await service.add_person(bot, OWNER_ID, PERSON) == "exists"
    hidden = Bot(chat_error=bad_request())
    assert await service.add_person(hidden, OWNER_ID, 8) == "not_visible"
    await service.add_person(bot, OWNER_ID, 9)
    await service.add_person(bot, OWNER_ID, 10)
    assert await service.add_person(bot, OWNER_ID, 11) == "limit"


class State:
    def __init__(self):
        self.value = "waiting"

    async def set_state(self, value):
        self.value = value


def message(**extra):
    answers = []

    async def answer(text, **kwargs):
        answers.append((text, kwargs.get("reply_markup")))
        return types.SimpleNamespace(message_id=len(answers))

    user = types.SimpleNamespace(id=OWNER_ID)
    return types.SimpleNamespace(
        from_user=user, answer=answer, answers=answers, **extra
    )


@pytest.mark.parametrize(
    ("handler", "extra"),
    [
        (
            watch_bot.on_picked,
            {
                "users_shared": types.SimpleNamespace(
                    users=[types.SimpleNamespace(user_id=PERSON)]
                )
            },
        ),
        (watch_bot.on_contact, {"contact": types.SimpleNamespace(user_id=PERSON)}),
    ],
)
async def test_adding_from_the_chat_shows_the_card(connection, handler, extra):
    msg, state = message(**extra), State()
    await handler(msg, state, Bot())
    assert state.value is None
    assert PERSON in await queries.watched_ids(OWNER_ID)
    assert "Ann" in msg.answers[-1][0]


async def test_hidden_forward_is_explained(connection):
    origin = MessageOriginHiddenUser(date=1, sender_user_name="x")
    msg = message(forward_origin=origin)
    await watch_bot.on_forwarded(msg, State(), Bot())
    assert "скрыт" in msg.answers[0][0]
    assert not await queries.watched_ids(OWNER_ID)


# --- экраны -----------------------------------------------------------------------


def datas(markup):
    return [b.callback_data for row in markup.inline_keyboard for b in row]


async def test_people_are_buttons_with_a_pager(connection):
    for user_id in range(20, 27):
        await queries.add(OWNER_ID, user_id)
    text, markup = await screens.people_list(OWNER_ID, "ru", 0)
    assert sum(d.startswith("wt:p:") for d in datas(markup)) == screens.PEOPLE_PAGE
    assert [b.text for b in markup.inline_keyboard[-3]] == ["‹", "1/2", "›"]
    assert datas(markup)[-2:] == ["wt:add", "wt:hub"]
    _, second = await screens.people_list(OWNER_ID, "ru", 1)
    assert sum(d.startswith("wt:p:") for d in datas(second)) == 1


async def test_card_explains_stories_without_userbot(connection):
    row = await watched()
    await runner.attempt(Bot(), row, 60)
    text, markup = await screens.card(OWNER_ID, "ru", PERSON)
    assert "только с юзерботом" in text and "m:ub" in datas(markup)
    assert f"wt:s:{PERSON}:0:0" in datas(markup)


@pytest.mark.parametrize("locale", list(LOCALES))
async def test_every_screen_renders(connection, locale):
    row = await watched()
    await runner.attempt(Bot(), row, 60)
    await queries.save_keywords(OWNER_ID, {**queries.EMPTY_KEYWORDS, "words": ["cat"]})
    for text, _ in (
        await screens.hub(OWNER_ID, locale),
        await screens.people_list(OWNER_ID, locale),
        await screens.card(OWNER_ID, locale, PERSON),
        await screens.summary(OWNER_ID, locale, PERSON, 0),
        await screens.gifts(OWNER_ID, locale, PERSON, 0),
        await screens.confirm_remove(OWNER_ID, locale, PERSON, 0),
        await screens.words(OWNER_ID, locale),
    ):
        assert "watch." not in text and "{" not in text and len(text) <= 4096


# --- API --------------------------------------------------------------------------


async def test_api_check_now_and_status(client, api_bot, monkeypatch):
    from app.features.watch import api

    monkeypatch.setattr(api, "bot", Bot(chat_error=bad_request()))
    await save_history(CONNECTION_ID, PERSON, 1, False, "hi", 1)
    await queries.add(OWNER_ID, PERSON)
    response = await client.post(
        f"/api/watch/people/{PERSON}/check", headers=client.owner
    )
    body = response.json()
    assert body["result"] == "ok"
    person = body["state"]["people"][0]
    assert person["missed"] == ["profile"] and person["source"] == "bot"
    assert body["state"]["interval_minutes"] == 60
    profile = await client.get(f"/api/watch/people/{PERSON}", headers=client.owner)
    assert profile.json()["gifts"][0]["sender"] is None
    assert settings.WATCH_SPACING_SECONDS == 1


async def test_main_menu_and_command_lead_to_watching(connection):
    from app.features.menu import screens as menu_screens

    _, markup = await menu_screens.main(menu_screens.Ctx(OWNER_ID, "ru", "bot"))
    assert "wt:hub" in datas(markup)
    msg = message()
    await watch_bot.cmd_watch(msg, State(), Bot())
    assert "wt:l:0" in datas(msg.answers[0][1])


# --- уведомления ------------------------------------------------------------------


def test_gift_origin_is_told_apart():
    old = {"gifts": {"a": {}}, "seen": ["a", "back"]}
    new = {
        "gifts": {
            "a": {},
            "back": {"date": 10},
            "hidden": {"date": 10},
            "fresh": {"date": 5000},
        }
    }
    snapshot.mark_gifts(old, new, since=1000)
    origins = [new["gifts"][k]["origin"] for k in ("back", "hidden", "fresh")]
    assert origins == ["returned", "old", "new"]
    assert set(new["seen"]) == {"a", "back", "hidden", "fresh"}


async def test_each_change_is_a_separate_message(connection, monkeypatch):
    monkeypatch.setattr(settings, "GIFT_VIDEO", False)
    row = await watched()
    bot = Bot()
    await runner.attempt(bot, row, 60)
    now = int(time.time())
    sender = types.SimpleNamespace(
        id=5, first_name="Bob", last_name=None, username=None
    )
    bot.name = "Kate"
    bot.gift_pages = [[gift(2, sender, "for you", now), gift(3, when=now)]]
    bot.stickers = []

    async def send_sticker(**kwargs):
        bot.stickers.append(kwargs["sticker"])

    bot.send_sticker = send_sticker
    await runner.attempt(bot, row, 60)
    texts = [m["text"] for m in bot.sent]
    assert len(texts) == 4  # имя, два подарка, один пропавший
    assert "Сменил имя" in texts[0] and "Было: Ann" in texts[0]
    assert "новый подарок" in texts[1] and "for you" in texts[1]
    assert 'href="tg://user?id=5"' in texts[1]
    assert "пропал" in texts[3]
    assert bot.stickers == ["st2", "st3", "st1"]
    assert f"wt:open:{PERSON}" in datas(bot.sent[0]["reply_markup"])


async def test_gift_is_sent_as_card_with_caption(connection, monkeypatch):
    sent = []

    async def ready(bot, spec):
        return service_ready.Ready(file_id="mp4")

    async def send_animation(**kwargs):
        sent.append(kwargs)

    monkeypatch.setattr(service_ready, "ready", ready)
    bot = types.SimpleNamespace(send_animation=send_animation)
    payload = {
        "gift": {
            "star_count": 25,
            "sticker": {"file_id": "s", "file_unique_id": "u", "is_animated": True},
        }
    }
    await present.send(bot, OWNER_ID, payload, "caption", None)
    assert (sent[0]["animation"], sent[0]["caption"]) == ("mp4", "caption")


async def test_photo_change_shows_previous_and_new(connection):
    photos = []

    async def send_photo(**kwargs):
        photos.append(kwargs["photo"])

    bot = types.SimpleNamespace(send_photo=send_photo)
    change = {"field": "photo", "old": "a", "new": "b"}
    change |= {"media_old": "old-file", "media_new": "new-file"}
    await notices.send_changes(bot, OWNER_ID, PERSON, {"name": "Ann"}, [change])
    assert photos == ["old-file", "new-file"]

"""Наблюдение: надёжность проверки, частота, подарки, экраны бота (задача 52)."""

import asyncio
import colorsys
import itertools
import logging
import re
import time
import types

import pytest
from aiogram.exceptions import TelegramBadRequest, TelegramRetryAfter
from aiogram.methods import GetChat
from aiogram.types import MessageOriginHiddenUser, ReplyKeyboardRemove
from PIL import Image

from app.features.gifts import card, prerender, present
from app.features.gifts import service as service_ready
from app.features.history.service import save_history
from app.features.userbot import events
from app.features.userbot.manager import manager
from app.features.watch import (
    access,
    bot_source,
    notices,
    pipeline,
    queries,
    runner,
    screens,
    service,
    snapshot,
)
from app.features.watch import bot as watch_bot
from app.features.watch.models import WatchedPerson
from app.platform.i18n import LOCALES
from app.platform.telegram.buttons import zigzag
from config import settings
from scripts import build_emoji_pack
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
        self.photos, self.rich = ["p1"], []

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

    async def get_user_profile_photos(self, user_id, limit):
        sizes = [
            [types.SimpleNamespace(file_id=f"file-{p}", file_unique_id=p)]
            for p in self.photos
        ]
        return types.SimpleNamespace(photos=sizes, total_count=len(sizes))

    async def me(self):
        return types.SimpleNamespace(username="helper_bot")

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
    broken.get_user_profile_photos = fail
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


def test_gift_sender_is_a_bare_link_and_anonymous_is_skipped():
    sender = {"id": 5, "name": "Bob <b>", "username": "bob"}
    item = {"title": "🌹", "kind": "regular", "from": sender, "text": "hi <3"}
    assert (
        notices.gift_sender(item, "ru")
        == '<a href="https://t.me/bob">Bob &lt;b&gt;</a>'
    )
    assert notices.gift_quote(item) == "hi &lt;3"
    assert notices.gift_sender({"from": None}, "ru") is None
    assert notices.gift_sender({}, "ru") is None  # снимок без дарителя
    assert "Профиль:" in notices.gift_head("gift_new", "Ann", item, "ru")


def test_invisible_name_falls_back_to_username():
    assert notices.display_name({"name": "\u2800 \u3164", "username": "yx"}, 7) == "@yx"
    assert notices.display_name({"name": ""}, 7) == "7"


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
        self.value, self.data = "waiting", {}

    async def set_state(self, value):
        self.value = value

    async def get_data(self):
        return dict(self.data)

    async def update_data(self, **kwargs):
        self.data.update(kwargs)


def message(**extra):
    answers = []

    async def answer(text, **kwargs):
        answers.append((text, kwargs.get("reply_markup")))
        return types.SimpleNamespace(message_id=len(answers))

    removed = []

    async def delete():
        removed.append(True)

    user = types.SimpleNamespace(id=OWNER_ID)
    return types.SimpleNamespace(
        from_user=user,
        answer=answer,
        answers=answers,
        delete=delete,
        removed=removed,
        **extra,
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
    assert [b.text for b in markup.inline_keyboard[-2]] == ["\u2800", "1/2", "\u2800"]
    assert [b.callback_data for b in markup.inline_keyboard[-1]] == [
        "wt:hub",
        "wt:add",
    ]
    _, second = await screens.people_list(OWNER_ID, "ru", 1)
    assert sum(d.startswith("wt:p:") for d in datas(second)) == 1


async def test_card_has_no_userbot_button_and_no_separator(connection):
    row = await watched()
    await runner.attempt(Bot(), row, 60)
    text, markup = await screens.card(OWNER_ID, "ru", PERSON)
    assert "m:ub" not in datas(markup) and "·" not in text
    assert '<a href="https://t.me/ann">Ann</a>' in text
    for category in range(len(screens.CATEGORIES)):
        assert f"wt:s:{PERSON}:0:0:{category}" in datas(markup)
    assert f"wt:pa:{PERSON}:0" in datas(markup)


def test_watch_texts_have_no_middle_dot():
    from app.features.watch.locales import watch as texts

    values = [v for name in ("RU", "EN", "UK") for v in getattr(texts, name).values()]
    assert not [v for v in values if "·" in v]


def test_menu_rows_alternate_without_two_singles_in_a_row():
    for n in range(1, 10):
        sizes = [len(row) for row in zigzag(list(range(n)))]
        assert sum(sizes) == n
        assert all(a != b for a, b in itertools.pairwise(sizes)), sizes


async def test_hub_counts_on_buttons_and_colours(connection):
    await watched()
    text, markup = await screens.hub(OWNER_ID, "ru")
    people, words = markup.inline_keyboard[0]
    assert (people.text, people.style) == ("Люди (1)", "success")
    assert (words.text, words.style) == ("Ключевые слова", "danger")
    assert "/userbot" in text and "Изменений" not in text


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
        await screens.confirm_remove(OWNER_ID, locale, PERSON, 0),
        await screens.words(OWNER_ID, locale),
    ):
        assert "watch." not in text and "{" not in text and len(text) <= 4096
        assert "·" not in text


async def test_summary_is_buttons_with_time_first(connection):
    row = await watched()
    bot = Bot()
    await runner.attempt(bot, row, 60)
    bot.gift_pages = [[gift(2)]]
    await runner.attempt(bot, row, 60)
    text, markup = await screens.summary(OWNER_ID, "ru", PERSON, 0)
    assert "start=" not in text
    events = [
        b for r in markup.inline_keyboard for b in r if "wt:e:" in r[0].callback_data
    ]
    assert len(events) == 2 and events[0].text[2] == ":"  # сегодняшнее — «чч:мм | …»
    assert " | " in events[0].text
    *_, change_id, index, category = events[0].callback_data.split(":")
    assert category == "0"
    who, change = await screens.entry(OWNER_ID, "ru", int(change_id), int(index))
    assert change["field"].startswith("gift_")
    assert await screens.entry(OWNER_ID + 1, "ru", int(change_id), 0) is None
    _, gifts = await screens.summary(OWNER_ID, "ru", PERSON, 0, cat=1)
    _, music = await screens.summary(OWNER_ID, "ru", PERSON, 0, cat=4)
    assert sum("wt:e:" in d for d in datas(gifts)) == 2
    assert not any("wt:e:" in d for d in datas(music))


async def test_record_saved_without_details_is_not_shown_as_a_gift(connection):
    await watched()
    old = {"title": "🌹", "kind": "regular"}  # формат до задачи 52
    change = {"field": "gift_removed", "old": [old], "new": None}
    await queries.add_changes(OWNER_ID, PERSON, [change], int(time.time()))
    saved = (await queries.changes(OWNER_ID, PERSON, limit=1))[0]
    with pytest.raises(LookupError):
        await screens.entry(OWNER_ID, "ru", saved["id"], 0)


@pytest.mark.parametrize(
    ("field", "category"),
    [
        ("gift_added", "gifts"),
        ("collections", "gifts"),
        ("photo_main", "photo"),
        ("music_order", "music"),
        ("bio", "profile"),
        ("name_color", "profile"),
    ],
)
def test_every_change_has_exactly_one_category(field, category):
    found = [c for c in screens.CATEGORIES[1:] if screens._matches({"field": field}, c)]
    assert found == [category]


def test_late_detection_is_shown_next_to_the_gift_date():
    item = {"title": "🌹", "kind": "regular", "date": 1000, "seen_at": 100_000}
    assert "Замечен" in notices.gift_head("gift_old", "Ann", item, "ru")
    fresh = {**item, "seen_at": 1060}
    assert "Замечен" not in notices.gift_head("gift_new", "Ann", fresh, "ru")
    assert "Пропал:" in notices.gift_head("gift_removed", "Ann", fresh, "ru")


# --- фото, музыка, пауза ----------------------------------------------------------


def photos(*ids, total=None):
    items = {i: f"file-{i}" for i in ids}
    return {"photos": items, "photo_total": len(ids) if total is None else total}


@pytest.mark.parametrize(
    ("old", "new", "expected"),
    [
        (("a",), ("b", "a"), [("photo_added", ["file-b"])]),
        (("a", "b"), ("a",), [("photo_removed", ["file-b"])]),
        (("a", "b"), ("b", "a"), [("photo_main", ["file-b"])]),
        (("a", "b"), (), [("photo_hidden", ["file-a"])]),
        (("a",), ("a",), []),
    ],
)
def test_photo_changes(old, new, expected):
    changes = snapshot.diff(photos(*old), photos(*new))
    assert [(c["field"], c["new"] or c["old"]) for c in changes] == expected


def test_music_reorder_is_reported_but_adding_is_not_a_reorder():
    before = {"music": {"a": "A", "b": "B"}, "music_total": 2}
    swapped = {"music": {"b": "B", "a": "A"}, "music_total": 2}
    added = {"music": {"c": "C", "a": "A", "b": "B"}, "music_total": 3}
    assert [c["field"] for c in snapshot.diff(before, swapped)] == ["music_order"]
    assert [c["field"] for c in snapshot.diff(before, added)] == ["music_added"]


async def test_paused_person_is_not_checked(connection):
    await watched()
    await queries.set_paused(OWNER_ID, PERSON, True)
    assert await queries.next_due() is None
    _, markup = await screens.people_list(OWNER_ID, "ru")
    assert markup.inline_keyboard[0][0].style == "primary"
    await queries.set_paused(OWNER_ID, PERSON, False)
    assert (await queries.next_due())["next_check_at"] == 0


async def test_failed_add_keeps_the_picker(connection):
    contact = types.SimpleNamespace(user_id=PERSON)
    msg, state = message(contact=contact), State()
    await watch_bot.on_contact(msg, state, Bot(chat_error=bad_request()))
    assert state.value == watch_bot.WatchState.waiting_person
    assert msg.answers[0][1].keyboard[0][0].request_users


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
    assert person["paused"] is False
    assert body["state"]["interval_minutes"] == 60
    profile = await client.get(f"/api/watch/people/{PERSON}", headers=client.owner)
    assert profile.json()["gifts"][0]["sender"] is None
    assert settings.WATCH_SPACING_SECONDS == 1


async def test_functions_screen_and_command_lead_to_watching(connection):
    from app.features.menu import screens as menu_screens
    from app.features.menu import screens_commands

    ctx = menu_screens.Ctx(OWNER_ID, "ru", "bot")
    _, markup = await menu_screens.main(ctx)
    assert "wt:hub" not in datas(markup)
    _, markup = await screens_commands.groups(ctx)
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
    assert "Сменил имя" in texts[0]
    assert "<b>Было:</b> <code>Ann</code>" in texts[0]
    assert "Новый подарок" in texts[1] and "for you" in texts[1]
    assert 'href="tg://user?id=5"' in texts[1]
    assert "пропал" in texts[3]
    assert not any("·" in text for text in texts)
    assert bot.stickers == ["st2", "st3", "st1"]
    assert datas(bot.sent[0]["reply_markup"]) == [
        f"wt:np:{PERSON}:1",
        f"wt:nd:{PERSON}",
    ]


async def test_gift_is_one_rich_message_with_card_and_quote(connection, monkeypatch):
    sent = []

    async def ready(bot, spec):
        return service_ready.Ready(file_id="mp4")

    async def send_rich_message(**kwargs):
        sent.append(kwargs)

    monkeypatch.setattr(service_ready, "ready", ready)
    bot = types.SimpleNamespace(send_rich_message=send_rich_message)
    payload = {
        "gift": {
            "star_count": 25,
            "sticker": {"file_id": "s", "file_unique_id": "u", "is_animated": True},
        }
    }
    await present.send_rich(bot, OWNER_ID, payload, "a\n\nb", "quote", None)
    kinds = [block.type for block in sent[0]["rich_message"].blocks]
    assert kinds == ["paragraph", "paragraph", "paragraph", "animation", "blockquote"]


async def test_removed_photo_is_sent_back(connection):
    sent = []

    async def send_photo(**kwargs):
        sent.append(kwargs["photo"])

    bot = types.SimpleNamespace(send_photo=send_photo)
    change = {"field": "photo_removed", "old": ["file-a"], "new": None}
    await notices.send_changes(bot, OWNER_ID, PERSON, {"name": "Ann"}, [change])
    assert sent == ["file-a"]


# --- карточка подарка и стрелки ---------------------------------------------------


def test_background_differs_between_gifts_and_contrasts_with_them():
    pink = Image.new("RGBA", (32, 32), (230, 40, 150, 255))
    hue = card.dominant_hue(pink)
    centers = {card.palette(pink, f"gift{n}")[0] for n in range(40)}
    assert len(centers) > 4  # у разных подарков разные фоны
    for center in centers:
        other = colorsys.rgb_to_hsv(*(v / 255 for v in center))[0]
        assert min(abs(other - hue), 1 - abs(other - hue)) > 0.1
    assert card.palette(pink, "a") == card.palette(pink, "a")


def test_dominant_hue_is_not_an_average_of_two_colours():
    image = Image.new("RGBA", (48, 48), (230, 40, 150, 255))  # розовый
    image.paste((240, 210, 20, 255), (0, 0, 48, 12))  # жёлтая лента
    assert card.dominant_hue(image) > 0.8  # розовый, а не бурый между ними


def test_stars_icon_is_the_telegram_one_and_loads():
    assert card.STARS_ICON.exists()
    assert card._stars_icon(64) is not None


def test_next_arrow_is_appended_to_the_end_of_the_pack():
    names = list(build_emoji_pack.ICONS)
    assert names[0] == "back" and names[-1] == "next"


async def test_old_photo_records_still_have_a_title(connection):
    await watched()
    change = {"field": "photo", "old": "a", "new": "b"}
    await queries.add_changes(OWNER_ID, PERSON, [change], int(time.time()))
    _, markup = await screens.summary(OWNER_ID, "ru", PERSON, 0)
    assert markup.inline_keyboard[0][0].text.endswith("аватар (гл.)")


async def test_message_from_a_hidden_person_retries_at_once(connection):
    row = await watched()
    await WatchedPerson.filter(id=row["id"]).update(
        fails=3, attempted_at=int(time.time()) - 120, next_check_at=10**10
    )
    user = types.SimpleNamespace(
        id=PERSON, first_name="Ann", last_name=None, username=None
    )
    await pipeline.note_sender(OWNER_ID, user)
    assert (await queries.next_due())["next_check_at"] == 0


async def test_queued_render_is_not_counted_as_failed(connection, monkeypatch):
    monkeypatch.setattr(settings, "GIFT_VIDEO_TIMEOUT", -4)  # срок рендера 1 с

    async def slow(bot, spec, deadline):
        await asyncio.sleep(0.7)
        return b"mp4", 3.0

    monkeypatch.setattr(service_ready, "_render", slow)
    specs = [
        card.spec_from_payload(
            {
                "gift": {
                    "star_count": n,
                    "sticker": {
                        "file_id": "s",
                        "file_unique_id": f"q{n}",
                        "is_animated": True,
                    },
                }
            }
        )
        for n in (1, 2)
    ]
    bot = types.SimpleNamespace(id=1)
    done = await asyncio.gather(*(service_ready.ready(bot, s) for s in specs))
    assert all(done)


async def test_placeholder_is_shown_while_drawing_and_then_removed(
    connection, monkeypatch
):
    sent, deleted = [], []

    async def ready(bot, spec):
        assert len(sent) == 1  # заглушка уже в чате
        return service_ready.Ready(file_id="mp4")

    async def send_rich_message(**kwargs):
        sent.append([block.type for block in kwargs["rich_message"].blocks])
        return types.SimpleNamespace(message_id=len(sent))

    async def delete_message(chat_id, message_id):
        deleted.append(message_id)

    monkeypatch.setattr(service_ready, "ready", ready)
    bot = types.SimpleNamespace(
        id=1, send_rich_message=send_rich_message, delete_message=delete_message
    )
    sticker = {"file_id": "s", "file_unique_id": "ph", "is_animated": True}
    payload = {"gift": {"star_count": 25, "sticker": sticker}}
    await present.send_rich(bot, OWNER_ID, payload, "a", None, None, "wait")
    assert sent[0][-1] == "paragraph" and sent[1][-1] == "animation"
    assert deleted == [1]


@pytest.mark.parametrize(
    "title", ["gift_new", "gift_old", "gift_returned", "gift_removed"]
)
def test_only_the_word_gift_links_to_the_collectible(title):
    item = {
        "title": "Snake Box #1",
        "kind": "unique",
        "media": {"gift": {"name": "SnakeBox-1"}},
    }
    head = notices.gift_head(title, "Ann", item, "ru").split("\n")[0]
    assert head.count('<a href="https://t.me/nft/SnakeBox-1">') == 1
    word = re.search(r'<a href="[^"]+">([^<]+)</a>', head)[1]
    assert word.lower() == "подарок"


async def test_empty_section_is_a_stub_button(connection):
    await watched()
    text, markup = await screens.summary(OWNER_ID, "ru", PERSON, 0, cat=2)
    stub = markup.inline_keyboard[0][0]
    assert (stub.callback_data, stub.text) == ("wt:noop", "Изменений пока не было.")
    assert "Изменений" not in text


async def test_avatar_change_is_a_rich_message(connection):
    sent = []

    async def send_rich_message(**kwargs):
        sent.append([b.type for b in kwargs["rich_message"].blocks])

    bot = types.SimpleNamespace(send_rich_message=send_rich_message)
    change = {"field": "photo_added", "old": None, "new": ["file-a"]}
    await notices.send_changes(bot, OWNER_ID, PERSON, {"name": "Ann"}, [change])
    assert sent[0][-1] == "photo"


class Chat(Bot):
    def __init__(self):
        super().__init__()
        self.deleted = []

    async def delete_message(self, chat_id, message_id):
        self.deleted.append(message_id)


async def test_cancel_removes_the_question_and_leaves_no_new_messages(connection):
    bot, state, msg = Chat(), State(), message()
    state.data["picker"] = 41
    await watch_bot.on_cancel_add(msg, state, bot)
    assert bot.deleted == [41] and msg.removed and not msg.answers
    assert state.value is None and state.data["picker"] is None


async def test_cancel_on_a_stale_keyboard_still_removes_it(connection):
    msg = message()  # после перезапуска вопрос уже неизвестен
    await watch_bot.on_cancel_add(msg, State(), Chat())
    assert isinstance(msg.answers[0][1], ReplyKeyboardRemove)


def test_empty_value_is_plain_italic_not_a_quote():
    text = notices.change_text({"field": "bio", "old": None, "new": "Aa"}, "ru")
    assert "<i>пусто</i>" in text and "скрыто" not in text
    assert text.count("<blockquote>") == 1


async def test_catalog_is_drawn_once(connection, monkeypatch):
    stored, sent = {}, []

    class Catalog:
        star_count = 25
        sticker = types.SimpleNamespace(emoji="🌹")

        def model_dump(self, **kwargs):
            sticker = {"file_id": "s", "file_unique_id": "c1", "is_animated": True}
            return {"star_count": 25, "sticker": sticker}

    async def get_available_gifts():
        return types.SimpleNamespace(gifts=[Catalog()])

    async def send_animation(**kwargs):
        sent.append(kwargs["caption"])
        return types.SimpleNamespace(animation=types.SimpleNamespace(file_id="f"))

    async def send_message(chat_id, text):
        stored["report"] = text

    async def render(bot, spec, deadline):
        return b"mp4", 3.0

    monkeypatch.setattr(service_ready, "_render", render)
    bot = types.SimpleNamespace(
        id=77,
        get_available_gifts=get_available_gifts,
        send_animation=send_animation,
        send_message=send_message,
    )
    assert await prerender.catalog(bot, OWNER_ID) == (1, 0)
    assert await prerender.catalog(bot, OWNER_ID) == (0, 0)
    assert sent == ["🌹 25"]

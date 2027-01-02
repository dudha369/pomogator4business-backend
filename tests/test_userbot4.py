"""Наблюдение за профилями, истории, ключевые слова (задача 18)."""

import types
from datetime import UTC, datetime
from pathlib import Path

import pytest

from app.features.history.models import MessageHistory
from app.features.history.service import save_history
from app.features.userbot import events, telethon_snapshot
from app.features.userbot.errors import FloodWait
from app.features.userbot.manager import manager
from app.features.userbot.ub_types import UbChat, UbStory
from app.features.watch import (
    access,
    bot_source,
    keywords,
    notices,
    pipeline,
    queries,
    runner,
    snapshot,
)
from app.features.watch import (
    bot as watch_bot,
)
from app.features.watch.models import ProfileChange, WatchedPerson
from app.platform.retention import run_retention_once
from config import settings
from tests.conftest import CONNECTION_ID, OWNER_ID

PERSON = 7
CHAT = UbChat(id=-1001234, kind="supergroup", title="Group")


def profile(**changes):
    return {
        "source": "bot",
        "name": "Ann",
        "username": "ann",
        "bio": "hi",
        "photo": "p1",
        "gifts": {"a": {"title": "🎁", "kind": "regular"}},
        "gift_total": 1,
        "music": {},
        "music_total": 0,
        **changes,
    }


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    keywords.reset()
    pipeline._seen.clear()
    monkeypatch.setattr(runner, "_userbot_paused_until", 0.0)
    monkeypatch.setattr(manager, "slots", {})


class Client:
    def __init__(self, profile=None, stories=(), error=None):
        self.profile, self.stories, self.error = profile, list(stories), error

    async def fetch_profile(self, user_id):
        if self.error:
            raise self.error
        return dict(self.profile)

    async def peer_stories(self, user_id):
        return self.stories


def userbot(client):
    manager.slots[OWNER_ID] = types.SimpleNamespace(client=client, dialogs=None)


def story(sid=1, protected=False, downloads=None):
    async def download():
        if downloads is not None:
            downloads.append(sid)
        return b"data"

    return UbStory(sid, False, 4, "cap", protected, download)


# --- сравнение снимков --------------------------------------------------------


def test_first_snapshot_is_a_silent_baseline():
    assert snapshot.diff(None, profile()) == []


def test_unknown_part_is_not_reported_and_is_kept():
    old = profile()
    new = {k: v for k, v in profile().items() if k not in ("gifts", "bio")}
    assert snapshot.diff(old, new) == []
    assert snapshot.merge(old, new)["gifts"] == old["gifts"]


def test_source_switch_ignores_incomparable_fields():
    changes = snapshot.diff(profile(), profile(source="userbot", photo="999", bio="yo"))
    assert [c["field"] for c in changes] == ["bio"]


def test_gift_removal_needs_the_full_list():
    partial = profile(gifts={"b": {"title": "x", "kind": "unique"}}, gift_total=500)
    assert [c["field"] for c in snapshot.diff(profile(), partial)] == ["gift_added"]
    full = {**partial, "gift_total": 1}
    assert [c["field"] for c in snapshot.diff(profile(), full)] == [
        "gift_added",
        "gift_removed",
    ]


# --- проверка человека --------------------------------------------------------


async def test_change_is_stored_and_reported(connection, bot, monkeypatch):
    profiles = [profile(), profile(bio="<new>")]

    async def fetch(_bot, _user):
        return profiles.pop(0)

    monkeypatch.setattr(bot_source, "fetch", fetch)
    await queries.add(OWNER_ID, PERSON)
    assert await runner.run_once(bot, now=100) == settings.WATCH_SPACING_SECONDS
    assert bot.sent == []
    await queries.request_check(OWNER_ID, PERSON)
    await runner.run_once(bot, now=200)
    assert "&lt;new&gt;" in bot.sent[0]["text"]
    assert (await queries.changes(OWNER_ID, PERSON))[0]["field"] == "bio"


async def test_state_is_encrypted(connection, monkeypatch):
    from app.features.vault import service as vault
    from tests.conftest import TEST_MASTER_KEYS

    vault.configure(TEST_MASTER_KEYS)
    await queries.add(OWNER_ID, PERSON)
    row = await WatchedPerson.first()
    await queries.save_check(row.id, OWNER_ID, profile(bio="secret"), 1, "bot", [])
    await queries.add_changes(
        OWNER_ID, PERSON, [{"field": "bio", "old": "secret", "new": "x"}], 1
    )
    raw = [(await WatchedPerson.first()).state, (await ProfileChange.first()).data]
    assert "secret" not in str(raw)
    assert (await queries.person(OWNER_ID, PERSON))["state"]["bio"] == "secret"
    assert (await queries.changes(OWNER_ID, PERSON))[0]["old"] == "secret"


async def test_not_due_and_claimed_people_are_not_checked(connection, bot):
    await queries.add(OWNER_ID, PERSON)
    row = await queries.next_due()
    assert await queries.claim(row["id"], row["next_check_at"], 5000)
    assert not await queries.claim(row["id"], row["next_check_at"], 6000)
    assert await runner.run_once(bot, now=4990) == 10


async def test_flood_wait_pauses_userbot_and_falls_back(monkeypatch, bot):
    async def fetch(_bot, _user):
        return profile()

    monkeypatch.setattr(bot_source, "fetch", fetch)
    client = Client(error=FloodWait(60))
    userbot(client)
    assert (await runner.fetch_profile(bot, OWNER_ID, PERSON))["source"] == "bot"
    client.error = AssertionError("must not be called while paused")
    assert (await runner.fetch_profile(bot, OWNER_ID, PERSON))["source"] == "bot"


async def test_people_over_plan_limit_are_skipped(connection, monkeypatch):
    for user_id in (1, 2, 3, 4):
        await queries.add(OWNER_ID, user_id)
    monkeypatch.setattr(settings, "ADMIN_USER_IDS", "")
    assert await access.people_limit(OWNER_ID) == 3
    assert await access.within_limit(OWNER_ID, 3)
    assert not await access.within_limit(OWNER_ID, 4)


async def test_name_change_in_chat_schedules_a_check(connection):
    await queries.add(OWNER_ID, PERSON)
    await WatchedPerson.all().update(next_check_at=999)

    def sender(name):
        return types.SimpleNamespace(
            id=PERSON, first_name=name, last_name=None, username=None
        )

    await pipeline.note_sender(OWNER_ID, sender("Ann"))
    assert (await queries.next_due())["next_check_at"] == 999
    await pipeline.note_sender(OWNER_ID, sender("Anna"))
    assert (await queries.next_due())["next_check_at"] == 0


async def test_old_changes_expire(connection):
    await queries.add_changes(OWNER_ID, PERSON, [{"field": "bio"}], 1)
    await run_retention_once()
    assert await ProfileChange.all().count() == 0


# --- истории ------------------------------------------------------------------


async def enable_stories():
    await queries.add(OWNER_ID, PERSON)
    await queries.set_stories(OWNER_ID, PERSON, True)


async def test_story_is_sent_once(connection, bot, monkeypatch):
    sent = []

    async def send_photo(**kwargs):
        sent.append(kwargs)

    bot.send_photo = send_photo
    await enable_stories()
    userbot(Client(stories=[story(5)]))
    await runner.check_stories(bot, OWNER_ID, PERSON)
    await runner.check_stories(bot, OWNER_ID, PERSON)
    assert len(sent) == 1 and "cap" in sent[0]["caption"]


async def test_protected_story_is_not_downloaded(connection, bot):
    downloads = []
    await enable_stories()
    userbot(Client(stories=[story(5, protected=True, downloads=downloads)]))
    await runner.check_stories(bot, OWNER_ID, PERSON)
    assert downloads == [] and len(bot.sent) == 1


async def test_stories_are_off_by_default(connection, bot):
    await queries.add(OWNER_ID, PERSON)
    userbot(Client(stories=[story()]))
    await runner.check_stories(bot, OWNER_ID, PERSON)
    assert bot.sent == []


def test_stories_are_never_marked_as_read():
    source = Path("app/features/userbot/telethon_adapter.py").read_text(
        encoding="utf-8"
    )
    assert "ReadStoriesRequest" not in source
    assert "IncrementStoryViews" not in source


# --- ключевые слова -----------------------------------------------------------


def test_keyword_matches_whole_words_only():
    words = keywords.normalize(["  Купить  ", "купить", "c++"])
    assert words == ["купить", "c++"]
    assert keywords.match("Хочу КУПИТЬ кота", words) == "купить"
    assert keywords.match("перекупить", words) is None
    assert keywords.match("знаю c++, давно", words) == "c++"


def test_keyword_throttle():
    assert keywords.throttle(1, 2, "a", now=0)
    assert not keywords.throttle(1, 2, "a", now=10)
    assert keywords.throttle(1, 2, "a", now=keywords.COOLDOWN + 1)
    keywords.reset()
    sent = sum(keywords.throttle(1, chat, "a", now=0) for chat in range(100))
    assert sent == keywords.HOURLY_MAX


def test_keyword_chat_scope():
    base = queries.EMPTY_KEYWORDS
    muted = keywords.without_chat(base, -1, "x")
    assert keywords.covers(base, -1) and not keywords.covers(muted, -1)
    selected = {**base, "mode": "selected", "include": [{"id": -1, "title": "x"}]}
    assert keywords.covers(selected, -1) and not keywords.covers(selected, -2)
    assert not keywords.covers(keywords.without_chat(selected, -1, "x"), -1)


async def test_keyword_notifies_without_writing_history(connection, bot):
    await queries.save_keywords(OWNER_ID, {**queries.EMPTY_KEYWORDS, "words": ["cat"]})
    sink = events.Sink(OWNER_ID)
    assert await sink.keyword_hit(CHAT.id, "a cat here") == "cat"
    await notices.send_keyword(bot, OWNER_ID, CHAT, 5, "a <cat> here", "cat")
    assert "&lt;cat&gt;" in bot.sent[0]["text"]
    url = bot.sent[0]["reply_markup"].inline_keyboard[0][0].url
    assert url == "https://t.me/c/1234/5"
    assert await MessageHistory.all().count() == 0


# --- адаптер ------------------------------------------------------------------


def test_telethon_profile_and_gifts_conversion():
    ns = types.SimpleNamespace
    user = ns(
        id=PERSON,
        first_name="Ann",
        last_name=None,
        username=None,
        usernames=[ns(username="nft", active=True)],
        color=ns(color=2, background_emoji_id=11),
        profile_color=None,
        photo=ns(photo_id=5),
    )
    info = ns(
        about="", birthday=ns(day=1, month=2, year=None), personal_channel_id=None
    )
    out = telethon_snapshot.profile(ns(users=[user], chats=[], full_user=info), PERSON)
    assert (out["username"], out["bio"], out["birthday"]) == ("nft", None, "01.02")
    assert (out["name_color"], out["name_emoji"], out["profile_color"]) == (
        2,
        "11",
        None,
    )

    class StarGiftUnique:
        slug, title, num = "Cap-1", "Cap", 1

    gift = ns(gift=StarGiftUnique(), date=datetime.now(UTC))
    found = telethon_snapshot.gifts(ns(gifts=[gift], count=1))
    assert found["gifts"]["Cap-1"]["title"] == "Cap #1"
    assert found["gifts"]["Cap-1"]["kind"] == "unique"


# --- API ----------------------------------------------------------------------


async def test_api_adds_only_people_from_own_chats(client, api_bot):
    headers = client.owner
    denied = await client.post(
        "/api/watch/people", json={"user_id": 555}, headers=headers
    )
    assert denied.status_code == 404
    await save_history(CONNECTION_ID, PERSON, 1, False, "hi", 1)
    added = await client.post(
        "/api/watch/people", json={"user_id": PERSON}, headers=headers
    )
    assert added.status_code == 200
    assert added.json()["people"][0]["user_id"] == PERSON


async def test_api_keywords_are_normalized(client, api_bot):
    body = {"words": [" A ", "a"], "mode": "all", "include": [], "exclude": []}
    response = await client.put("/api/watch/keywords", json=body, headers=client.owner)
    assert response.json()["keywords"]["words"] == ["a"]


async def test_api_own_appearance(client, api_bot, monkeypatch):
    import bot_instance

    async def get_chat(chat_id):
        return types.SimpleNamespace(
            accent_color_id=3,
            background_custom_emoji_id="1",
            profile_accent_color_id=None,
            profile_background_custom_emoji_id="2",
            emoji_status_custom_emoji_id=None,
            unique_gift_colors=None,
        )

    monkeypatch.setattr(bot_instance.bot, "get_chat", get_chat)
    response = await client.get("/api/profile/appearance", headers=client.owner)
    assert response.json()["profile_background_custom_emoji_id"] == "2"


async def test_profile_event_is_debounced_and_mute_keeps_title(connection, bot):
    await queries.add(OWNER_ID, PERSON)
    sink = events.Sink(OWNER_ID)
    await WatchedPerson.all().update(next_check_at=999, checked_at=10**12)
    await sink.profile_changed(PERSON)
    assert (await queries.next_due())["next_check_at"] == 999
    await WatchedPerson.all().update(checked_at=1)
    await sink.profile_changed(PERSON)
    assert (await queries.next_due())["next_check_at"] == 0

    await notices.send_keyword(bot, OWNER_ID, CHAT, 5, "cat", "cat")
    edited = []

    async def noop(*args, **kwargs):
        edited.append(args)

    call = types.SimpleNamespace(
        from_user=types.SimpleNamespace(id=OWNER_ID),
        data=f"wt:kx:{CHAT.id}",
        answer=noop,
        message=types.SimpleNamespace(edit_reply_markup=noop),
    )
    await watch_bot.on_mute_chat(call)
    assert (await queries.keywords(OWNER_ID))["exclude"] == [
        {"id": CHAT.id, "title": "Group"}
    ]


async def test_userbot_profile_takes_the_name_from_bot_api(monkeypatch):
    """Юзербот видит имя из контактов владельца: настоящее берём у Bot API."""

    async def noop(*_args):
        return None

    monkeypatch.setattr(bot_source, "add_gift_media", noop)
    monkeypatch.setattr(bot_source, "add_bot_parts", noop)
    userbot(Client(profile(name="эля🐣", source="userbot")))

    class Api:
        def __init__(self, error=None):
            self.error = error

        async def get_chat(self, _user_id):
            if self.error:
                raise self.error
            return types.SimpleNamespace(first_name="⠀", last_name=None)

    got = await runner.fetch_profile(Api(), OWNER_ID, PERSON)
    assert got["name"] == bot_source.full_name("⠀", None)
    unknown = await runner.fetch_profile(Api(RuntimeError("x")), OWNER_ID, PERSON)
    assert "name" not in unknown

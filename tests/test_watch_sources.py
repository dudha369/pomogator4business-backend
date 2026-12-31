"""Задача 55: источники наблюдения — фото, подарки, имена, музыка, добавление по @username."""

import types
from datetime import UTC, datetime

import pytest
from aiogram.exceptions import TelegramBadRequest
from aiogram.methods import GetChat
from aiogram.types import RichTextTextMention
from telethon.tl import types as tl

from app.features.archive.render.rich_text import html_to_rich
from app.features.gifts import card
from app.features.gifts import service as gift_service
from app.features.userbot import events, telethon_snapshot
from app.features.userbot.manager import manager
from app.features.userbot.ub_types import UbChat, UbMessage
from app.features.watch import bot as watch_bot
from app.features.watch import (
    bot_source,
    gift_media,
    notices,
    photos,
    queries,
    runner,
    service,
    snapshot,
)
from app.platform.telegram import mentions
from config import settings
from tests.conftest import OWNER_ID

PERSON = 7


def refused(*args, **kwargs):
    raise TelegramBadRequest(method=GetChat(chat_id=PERSON), message="chat not found")


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    monkeypatch.setattr(manager, "slots", {})
    mentions.clear_cache()


class Bot:
    id = 1

    def __init__(self, names=None, broken=()):
        self.names, self.broken = names or {}, set(broken)
        self.sent, self.photos_sent, self.rich = [], [], []
        self.stickers, self.catalog = {}, []

    async def get_chat(self, user_id):
        if user_id not in self.names:
            refused()
        first = self.names[user_id]
        return types.SimpleNamespace(
            type="private",
            first_name=first,
            last_name=None,
            full_name=first,
            username=None,
        )

    async def send_message(self, **kwargs):
        self.sent.append(kwargs)

    async def send_photo(self, photo, **kwargs):
        if photo in self.broken:
            raise TelegramBadRequest(
                method=GetChat(chat_id=1), message="FILE_REFERENCE_EXPIRED"
            )
        self.photos_sent.append(photo)

    async def send_rich_message(self, **kwargs):
        for block in kwargs["rich_message"].blocks:
            media = getattr(getattr(block, "photo", None), "media", None)
            if isinstance(media, str) and media in self.broken:
                refused()
        self.rich.append(kwargs)
        return types.SimpleNamespace(message_id=1)

    async def get_custom_emoji_stickers(self, custom_emoji_ids):
        return [self.stickers[i] for i in custom_emoji_ids if i in self.stickers]

    async def get_available_gifts(self):
        return types.SimpleNamespace(gifts=self.catalog)

    async def get_file(self, file_id):
        return types.SimpleNamespace(file_path=file_id)

    async def download_file(self, path):
        return types.SimpleNamespace(read=lambda: f"bytes-{path}".encode())


class Sticker:
    def __init__(self, emoji_id):
        self.custom_emoji_id = emoji_id

    def model_dump(self, **kwargs):
        return {
            "file_id": f"file-{self.custom_emoji_id}",
            "file_unique_id": f"u-{self.custom_emoji_id}",
            "custom_emoji_id": self.custom_emoji_id,
            "is_animated": True,
            "emoji": "🧸",
        }


# --- удалённая аватарка ---------------------------------------------------------


async def test_new_photos_are_stored_and_survive_removal(database):
    bot = Bot()
    await photos.remember(bot, OWNER_ID, PERSON, {"a": "thumb-a"})
    await photos.remember(bot, OWNER_ID, PERSON, {})
    assert await photos.load(OWNER_ID, PERSON, "a") == b"bytes-thumb-a"


def test_photo_changes_carry_unique_ids():
    old = {"photos": {"a": "fa", "b": "fb"}, "photo_total": 2}
    new = {"photos": {"b": "fb"}, "photo_total": 1}
    removed = next(c for c in snapshot.diff(old, new) if c["field"] == "photo_removed")
    assert removed["keys"] == ["a"]


async def test_removed_avatar_is_sent_from_stored_copy(database):
    bot = Bot(broken={"dead"})
    await photos.remember(bot, OWNER_ID, PERSON, {"a": "thumb-a"})
    change = {"field": "photo_removed", "old": ["dead"], "new": None, "keys": ["a"]}
    await notices.send_changes(bot, OWNER_ID, PERSON, {"name": "Ann"}, [change])
    sent = bot.rich[0]["rich_message"].blocks[-1].photo.media
    assert sent.data == b"bytes-thumb-a"


async def test_removed_avatar_without_copy_is_still_reported(database):
    bot = Bot(broken={"dead"})
    change = {"field": "photo_removed", "old": ["dead"], "new": None}
    await notices.send_changes(bot, OWNER_ID, PERSON, {"name": "Ann"}, [change])
    assert len(bot.sent) == 1 and "Ann" in bot.sent[0]["text"]


# --- подарки без картинки из Bot API --------------------------------------------


def ub_gift(doc="555", kind="regular"):
    media = {"gift": {"star_count": 50, "sticker": {"doc": doc, "emoji": "🧸"}}}
    return {
        "title": "🧸",
        "kind": kind,
        "from": {"id": 9, "name": "тренер", "username": None, "contact": True},
        "date": 100,
        "media": media,
    }


async def test_gift_picture_comes_from_sticker_document_id(database):
    """Bot API не отдал подарки человека — карточка всё равно рисуется."""
    bot = Bot()
    bot.stickers["555"] = Sticker("555")
    profile = {"gifts": {"900:100": ub_gift()}}
    await bot_source.add_gift_media(bot, PERSON, profile)
    item = profile["gifts"]["900:100"]
    spec = card.spec_from_payload(item["media"])
    assert spec.model_file_id == "file-555" and spec.stars == 50
    assert notices.gift_emoji_id(item) == "555"


async def test_gift_picture_falls_back_to_catalog(database):
    bot = Bot()
    bot.catalog = [
        types.SimpleNamespace(
            id="900",
            model_dump=lambda **kw: {
                "id": "900",
                "star_count": 50,
                "sticker": {
                    "file_id": "cat",
                    "file_unique_id": "c",
                    "is_animated": True,
                },
            },
        )
    ]
    profile = {"gifts": {"900:100": ub_gift()}}
    await bot_source.add_gift_media(bot, PERSON, profile)
    media = profile["gifts"]["900:100"]["media"]
    assert card.spec_from_payload(media).model_file_id == "cat"


async def test_unresolved_gift_has_no_unconfirmed_emoji_id(database):
    profile = {"gifts": {"900:100": ub_gift()}}
    await gift_media.fill(Bot(), profile["gifts"])
    assert notices.gift_emoji_id(profile["gifts"]["900:100"]) is None


def test_userbot_gift_snapshot_keeps_data_for_card():
    document = types.SimpleNamespace(
        id=555, attributes=[types.SimpleNamespace(alt="🧸")]
    )
    gift = types.SimpleNamespace(
        id=900,
        stars=50,
        sticker=document,
        limited=True,
        title=None,
        background=tl.StarGiftBackground(1, 2, 3),
    )
    saved = types.SimpleNamespace(
        gift=gift, from_id=None, date=datetime.fromtimestamp(100, UTC), message=None
    )
    result = types.SimpleNamespace(gifts=[saved], count=1, users=[])
    item = telethon_snapshot.gifts(result)["gifts"]["900:100"]
    data = item["media"]["gift"]
    assert data["sticker"] == {"doc": "555", "emoji": "🧸"}
    assert data["background"]["edge_color"] == 2


async def test_render_is_skipped_when_memory_is_low(database, monkeypatch):
    monkeypatch.setattr(gift_service, "rss_mb", lambda: 10_000)
    monkeypatch.setattr(gift_service, "_render", refused)  # не должен вызываться
    spec = card.spec_from_payload(
        {
            "gift": {
                "star_count": 1,
                "sticker": {
                    "file_id": "x",
                    "file_unique_id": "low",
                    "is_animated": True,
                },
            }
        }
    )
    assert await gift_service.ready(Bot(), spec) is None
    assert gift_service._videos.get(gift_service._key(spec)) == (False, None)


# --- имена ----------------------------------------------------------------------


@pytest.mark.parametrize(
    "names, contact, username, expected",
    [
        ({9: "Real"}, True, None, "Real"),
        ({}, False, None, "Public"),
        ({}, True, "nick", "@nick"),
        ({}, True, None, None),
    ],
)
async def test_contact_label_is_never_a_name(names, contact, username, expected):
    ub_name = "тренер" if contact else "Public"
    assert await mentions.name_of(Bot(names), 9, ub_name, username, contact) == expected


async def test_gift_sender_uses_bot_name_not_contact_label(database):
    profile = {"gifts": {"900:100": ub_gift()}}
    await bot_source.add_gift_media(Bot({9: "Real Name"}), PERSON, profile)
    sender = profile["gifts"]["900:100"]["from"]
    assert sender == {"id": 9, "name": "Real Name", "username": None}


def test_unknown_sender_is_called_deleted_account():
    line = notices.gift_sender({"from": {"id": 9, "name": None}}, "ru")
    assert "Удалённый аккаунт" in line and ">?<" not in line


def test_sender_without_username_is_a_real_mention_in_rich():
    node = html_to_rich('<a href="tg://user?id=9">Имя</a>')
    assert isinstance(node, RichTextTextMention) and node.user.id == 9


async def test_userbot_archive_sender_gets_bot_name(monkeypatch):
    import bot_instance

    monkeypatch.setattr(bot_instance, "bot", Bot({9: "Real Name"}))
    msg = UbMessage(
        chat=UbChat(id=-100, kind="group", title="G"),
        message_id=1,
        ts=1,
        is_out=False,
        snapshot={},
        sender_id=9,
        sender_name=None,
    )
    await events._name_sender(msg)
    assert msg.sender_name == "Real Name"


def test_userbot_snapshot_hides_contact_label():
    entity = types.SimpleNamespace(contact=True, first_name="тренер", last_name=None)
    assert telethon_snapshot.person_name(entity) is None


async def test_watched_name_from_userbot_only_for_non_contacts():
    visible = {"name": "Public", "contact": False}
    await bot_source.add_bot_name(Bot(), PERSON, visible)
    hidden = {"name": "тренер", "contact": True}
    await bot_source.add_bot_name(Bot(), PERSON, hidden)
    assert visible == {"name": "Public"} and hidden == {}


# --- музыка ---------------------------------------------------------------------


def test_reorder_reports_only_moved_tracks():
    old = {"music": {"a": "A", "b": "B", "c": "C"}}
    new = {"music": {"c": "C", "a": "A", "b": "B"}}
    change = next(c for c in snapshot.diff(old, new) if c["field"] == "music_order")
    assert change["new"] == [{"title": "C", "from": 3, "to": 1}]
    assert change["keys"] == ["c"]


async def test_reorder_notice_has_no_duplicate_list(database):
    bot = Bot()
    change = {
        "field": "music_order",
        "old": None,
        "new": [{"title": "Song", "from": 3, "to": 1}],
        "media": ["audio-c"],
    }
    await notices.send_changes(bot, OWNER_ID, PERSON, {"name": "Ann"}, [change])
    blocks = bot.rich[0]["rich_message"].blocks
    assert "Song" not in str([b for b in blocks if b.type != "audio"])
    assert blocks[-1].audio.media == "audio-c" and "3 → 1" in str(blocks[-1].caption)


async def test_reorder_without_files_is_text(database):
    bot = Bot()
    change = {
        "field": "music_order",
        "old": None,
        "new": [{"title": "Song", "from": 3, "to": 1}],
    }
    await notices.send_changes(bot, OWNER_ID, PERSON, {"name": "Ann"}, [change])
    assert "Song: 3 → 1" in bot.sent[0]["text"]


# --- добавление по @username ----------------------------------------------------


@pytest.mark.parametrize(
    "text, expected",
    [
        ("@some_user", "some_user"),
        ("t.me/some_user", "some_user"),
        ("https://t.me/some_user/", "some_user"),
        ("привет", None),
        ("t.me/+abcdef", None),
        ("some_user", None),
    ],
)
def test_parse_username(text, expected):
    assert watch_bot.parse_username(text) == expected


class Client:
    def __init__(self):
        self.peers = []

    async def resolve_user(self, username):
        if username != "stranger":
            return None
        return {
            "id": PERSON,
            "access_hash": 123,
            "username": username,
            "name": "Stranger",
            "contact": False,
        }

    async def fetch_profile(self, user_id, peer=None):
        self.peers.append(peer)
        return {"source": "userbot", "name": "Stranger", "contact": False}


async def test_add_by_username_needs_userbot(database):
    result = await service.add_by_username(Bot(), OWNER_ID, "stranger")
    assert result == ("need_userbot", None)


async def test_add_by_username_stores_peer_for_later_checks(database, monkeypatch):
    client = Client()
    monkeypatch.setattr(manager, "client", lambda owner_id: client)
    assert await service.add_by_username(Bot(), OWNER_ID, "stranger") == ("ok", PERSON)
    person = await queries.person(OWNER_ID, PERSON)
    assert person["state"]["peer"] == {"access_hash": 123, "username": "stranger"}
    assert person["checked_at"] is None
    await runner.fetch_profile(Bot(), OWNER_ID, PERSON, person["state"]["peer"])
    assert client.peers == [person["state"]["peer"]]


async def test_add_by_unknown_username(database, monkeypatch):
    monkeypatch.setattr(manager, "client", lambda owner_id: Client())
    assert await service.add_by_username(Bot(), OWNER_ID, "nobody") == (
        "not_found",
        None,
    )


def test_render_limit_setting_exists():
    assert settings.GIFT_RENDER_MAX_RSS_MB > 0

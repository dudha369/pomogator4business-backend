"""Значки игр: формат TGS, соответствие реестру и запись id после заливки."""

import gzip
import json

from aiogram.exceptions import TelegramRetryAfter
from aiogram.types import InlineKeyboardButton

from app.platform.emoji import REGISTRY, E
from app.platform.telegram.emoji_middleware import _without_icon
from scripts import build_emoji_pack as pack
from scripts.build_emoji_pack import ICONS, patch_registry


def test_every_icon_is_a_small_tgs_and_is_registered():
    for name, (data, char) in ICONS.items():
        lottie = json.loads(gzip.decompress(data))
        assert (lottie["w"], lottie["h"], lottie["fr"]) == (512, 512, 60), name
        assert len(data) <= 64 * 1024
        assert REGISTRY[name].char == char
    assert next(iter(ICONS)) == "back"  # id ищутся по позиции в наборе


def test_patch_registry_writes_ids(tmp_path):
    path = tmp_path / "emoji.py"
    path.write_text(
        '    bomb = Emoji("1", "💣")\n    bomb_anim = Emoji("2", "💣")\n', "utf-8"
    )
    patch_registry(['    bomb = Emoji("555", "💣")'], path)
    assert path.read_text("utf-8").splitlines() == [
        '    bomb = Emoji("555", "💣")',
        '    bomb_anim = Emoji("2", "💣")',
    ]


def test_blank_board_button_gets_the_character_when_premium_is_refused():
    button = InlineKeyboardButton(
        text="\u200b", callback_data="x", icon_custom_emoji_id=E.bomb.id
    )
    plain = _without_icon(button)
    assert (plain.text, plain.icon_custom_emoji_id) == ("💣", None)


async def test_pack_upload_waits_for_telegram_limit(monkeypatch):
    calls, pauses = [], []

    async def add(**kwargs):
        calls.append(kwargs)
        if len(calls) == 1:
            raise TelegramRetryAfter(method=None, message="flood", retry_after=5)
        return True

    async def sleep(seconds):
        pauses.append(seconds)

    monkeypatch.setattr(pack.asyncio, "sleep", sleep)

    assert await pack._patient(add, name="x")
    assert (len(calls), pauses) == (2, [6])

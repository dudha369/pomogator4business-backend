"""Инструменты эмодзи (задача 40): выгрузка пака и вывод пробы."""

import csv
import io
from types import SimpleNamespace

from aiogram.exceptions import TelegramBadRequest
from PIL import Image

from scripts import build_emoji_pack as pack_script
from scripts import export_emoji_pack as export_script
from scripts import probe_emoji as probe_script


def _webp(alpha: int = 255) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGBA", (100, 100), (0, 0, 0, alpha)).save(buffer, "WEBP")
    return buffer.getvalue()


def _sticker(emoji_id: str, char: str = "🗂"):
    return SimpleNamespace(
        custom_emoji_id=emoji_id,
        emoji=char,
        set_name="pack",
        is_animated=False,
        is_video=False,
        needs_repainting=True,
    )


class PackBot:
    async def get_sticker_set(self, name):
        return SimpleNamespace(stickers=[_sticker("1"), _sticker("2")])

    async def download(self, sticker):
        return io.BytesIO(_webp())

    async def get_custom_emoji_stickers(self, ids):
        return [_sticker(i) for i in ids]


def test_set_name_accepts_link_and_name():
    assert export_script.set_name("https://t.me/addemoji/tgmacicons/") == "tgmacicons"
    assert export_script.set_name("tgmacicons") == "tgmacicons"


def test_code_ids_are_read_from_tags(tmp_path):
    (tmp_path / "app").mkdir()
    (tmp_path / "commands").mkdir()
    (tmp_path / "app" / "a.py").write_text(
        """A = '<tg-emoji emoji-id="42">x</tg-emoji>'\n"""
        """B = "<tg-emoji emoji-id='43'>x</tg-emoji>"\n""",
        encoding="utf-8",
    )
    assert export_script.code_ids(tmp_path) == ["42", "43"]


def test_most_opaque_skips_empty_frame():
    empty = Image.new("RGBA", (4, 4), (0, 0, 0, 0))
    full = Image.new("RGBA", (4, 4), (0, 0, 0, 255))
    assert export_script.most_opaque([empty, full]) is full
    assert export_script.most_opaque([]) is None


def test_broken_files_do_not_raise():
    assert export_script.render(b"junk", "tgs") is None
    assert export_script.render(b"junk", "webp") is None


async def test_export_writes_originals_sheet_and_tables(tmp_path, monkeypatch):
    monkeypatch.setattr(export_script, "code_ids", lambda: ["2"])

    await export_script.export(PackBot(), ["pack"], tmp_path)

    assert (tmp_path / "pack" / "001_1.webp").exists()
    assert (tmp_path / "pack_sheet_01.png").exists()
    with (tmp_path / "emoji.csv").open(encoding="utf-8-sig") as file:
        assert [r["custom_emoji_id"] for r in csv.DictReader(file)] == ["1", "2"]
    with (tmp_path / "existing_ids.csv").open(encoding="utf-8-sig") as file:
        assert next(csv.DictReader(file))["number"] == "2"


def test_probe_reports_silently_dropped_emoji():
    message = SimpleNamespace(entities=None, text="x", rich_message=None)
    message.reply_markup = None
    assert probe_script.describe(message) == "эмодзи в тексте: False"


async def test_own_pack_is_created_once_and_prints_registry_lines():
    calls = []

    class OwnPackBot:
        def __init__(self):
            self.stickers = []

        async def get_me(self):
            return SimpleNamespace(username="bot")

        async def get_sticker_set(self, name):
            if not self.stickers:
                raise TelegramBadRequest(method=None, message="STICKERSET_INVALID")
            return SimpleNamespace(stickers=self.stickers)

        async def create_new_sticker_set(self, **kwargs):
            calls.append(kwargs["name"])
            self.stickers = [
                SimpleNamespace(custom_emoji_id=str(7 + i), is_animated=True)
                for i in range(len(kwargs["stickers"]))
            ]

        async def add_sticker_to_set(self, **kwargs):
            new = str(7 + len(self.stickers))
            self.stickers.append(SimpleNamespace(custom_emoji_id=new, is_animated=True))

    bot = OwnPackBot()
    lines = await pack_script.build(bot, 1)
    await pack_script.build(bot, 1)

    assert calls == ["pomogator_ui_by_bot"]
    assert lines[0] == '    back = Emoji("7", "◀️")'
    assert len(lines) == len(pack_script.ICONS)


async def test_own_pack_replaces_static_sticker():
    replaced = []

    class StaticPackBot:
        def __init__(self):
            old = SimpleNamespace(custom_emoji_id="7", file_id="old", is_animated=False)
            self.stickers = [old]

        async def get_me(self):
            return SimpleNamespace(username="bot")

        async def get_sticker_set(self, name):
            return SimpleNamespace(stickers=self.stickers)

        async def replace_sticker_in_set(self, **kwargs):
            replaced.append((kwargs["old_sticker"], kwargs["sticker"].format))
            self.stickers[0] = SimpleNamespace(custom_emoji_id="8", is_animated=True)

        async def add_sticker_to_set(self, **kwargs):
            self.stickers.append(SimpleNamespace(custom_emoji_id="9", is_animated=True))

    lines = await pack_script.build(StaticPackBot(), 1)

    assert replaced == [("old", "animated")]
    assert lines[0] == '    back = Emoji("8", "◀️")'

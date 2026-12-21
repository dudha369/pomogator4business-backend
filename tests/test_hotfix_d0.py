"""Регрессии горячих исправлений: тень `gate` в часах и приёмник sha256 для aiogram 3.31."""

import hashlib

from aiogram import Bot

from app.features.emoji_clock import bot as clock_bot
from app.features.emoji_clock import snapshot
from app.features.linkscan.bot import _Sha256


async def test_clock_tick_skips_paused_owner(monkeypatch):
    """Тик с непустыми настройками не падает; приостановленный владелец пропускается."""
    pushed = []

    async def settings():
        return [(1, "classic"), (2, "classic")]

    async def paused(owner_id):
        return owner_id == 2

    async def offsets(_owners):
        return {}

    async def push(_bot, owner_id, _style, _time_key, _cache):
        pushed.append(owner_id)

    async def next_change(_now):
        return None

    async def feature_on(_name, _owner_id):
        return True

    snapshot.invalidate()
    monkeypatch.setattr(snapshot.gate, "feature_on", feature_on)
    monkeypatch.setattr(snapshot, "get_active_emoji_status_settings", settings)
    monkeypatch.setattr(snapshot.gate, "paused", paused)
    monkeypatch.setattr(snapshot.gate, "next_change_at", next_change)
    monkeypatch.setattr(snapshot, "get_timezone_offsets_for", offsets)
    monkeypatch.setattr(clock_bot, "_push_emoji_status", push)

    await clock_bot.emoji_clock_tick(object())

    assert pushed == [1]
    snapshot.invalidate()


async def test_sha256_sink_works_with_real_aiogram_download(monkeypatch):
    """Настоящий `Bot.download_file` (а не FakeBot) вызывает flush() у приёмника."""
    bot = Bot("123456:TEST")
    chunks = [b"abc", b"def", b"g"]

    async def stream(*_args, **_kwargs):
        for chunk in chunks:
            yield chunk

    monkeypatch.setattr(bot.session, "stream_content", stream)
    sink = _Sha256()
    try:
        await bot.download_file("files/doc.pdf", destination=sink)
    finally:
        await bot.session.close()

    assert sink.hexdigest() == hashlib.sha256(b"".join(chunks)).hexdigest()

"""Сбой сети при установке вебхука не должен оставлять бота без апдейтов."""

import asyncio
from types import SimpleNamespace

import pytest

from app.platform import webhook


class FakeBot:
    def __init__(self, fail_times=0, url=""):
        self.fail_times = fail_times
        self.calls = 0
        self.url = url

    async def set_webhook(self, **kwargs):
        self.calls += 1
        if self.calls <= self.fail_times:
            raise ConnectionResetError("reset by peer")
        self.url = kwargs["url"]

    async def get_webhook_info(self):
        return SimpleNamespace(url=self.url)


@pytest.fixture(autouse=True)
def _no_sleep(monkeypatch):
    async def fast(_):
        return None

    monkeypatch.setattr(webhook.asyncio, "sleep", fast)


async def test_retries_until_success():
    bot = FakeBot(fail_times=2)
    ok = await webhook.set_webhook_retry(bot, url="https://x/w", secret="s", allowed=[])
    assert ok and bot.calls == 3 and bot.url == "https://x/w"


async def test_gives_up_after_all_attempts():
    bot = FakeBot(fail_times=99)
    ok = await webhook.set_webhook_retry(bot, url="https://x/w", secret="s", allowed=[])
    assert not ok and bot.calls == len(webhook.RETRY_DELAYS) + 1


async def test_watchdog_restores_missing_webhook(monkeypatch):
    bot = FakeBot(url="")
    sleeps = 0

    async def sleep(_):
        nonlocal sleeps
        sleeps += 1
        if sleeps > 1:
            raise asyncio.CancelledError

    monkeypatch.setattr(webhook.asyncio, "sleep", sleep)
    with pytest.raises(asyncio.CancelledError):
        await webhook.run_webhook_watchdog(
            bot, url="https://x/w", secret="s", allowed=[], interval=1
        )
    assert bot.url == "https://x/w"

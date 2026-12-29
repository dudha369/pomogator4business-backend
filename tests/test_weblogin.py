from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from starlette.exceptions import HTTPException

from app.features.weblogin import bot, service
from app.features.weblogin.models import WebSession
from app.platform.api import deps
from tests.conftest import OWNER_ID


async def test_login_is_single_use(database):
    link, poll, code = await service.start("Firefox")
    assert (await service.pending(link)).code == code
    assert await service.exchange(poll) is None  # ещё не подтверждён

    assert await service.confirm(link, OWNER_ID)
    assert not await service.confirm(link, 7)  # чужой не перехватит
    assert await service.exchange(link) is None  # ссылка не заменяет секрет браузера

    token = await service.exchange(poll)
    assert await service.authenticate(token) == OWNER_ID
    assert await service.exchange(poll) is None
    assert await WebSession.filter(token_hash=token).count() == 0  # в БД только хеш


async def test_expiry_and_revoke(database, monkeypatch):
    now = 1_800_000_000
    monkeypatch.setattr(service.time, "time", lambda: now)
    link, poll, _ = await service.start("x")
    now += service.LOGIN_TTL
    assert not await service.confirm(link, OWNER_ID)

    link, poll, _ = await service.start("x")
    await service.confirm(link, OWNER_ID)
    token = await service.exchange(poll)
    now += service.SESSION_TTL - 1
    assert await service.authenticate(token) == OWNER_ID  # продлил
    now += service.SESSION_TTL - 1
    assert await service.authenticate(token) == OWNER_ID
    await service.revoke_all(OWNER_ID)
    assert await service.authenticate(token) is None


def _request(path="/api/home", method="GET"):
    url = SimpleNamespace(path=path)
    return SimpleNamespace(url=url, method=method, headers={}, client=None)


async def _token():
    link, poll, _ = await service.start("x")
    await service.confirm(link, OWNER_ID)
    return await service.exchange(poll)


async def test_bearer_auth_and_closed_paths(database):
    bearer = f"Bearer {await _token()}"
    user = await deps.require_user_any(_request(), None, bearer)
    assert user == {"id": OWNER_ID, "web": True}
    await deps.require_user_any(_request("/api/userbot"), None, bearer)  # чтение можно
    for request in (_request("/api/admin/x"), _request("/api/userbot", "DELETE")):
        with pytest.raises(HTTPException) as error:
            await deps.require_user_any(request, None, bearer)
        assert error.value.status_code == 403
    # неверный initData не подменяется веб-сеансом
    for init_data, header in ((None, "Bearer nope"), (None, None), ("bad", bearer)):
        with pytest.raises(HTTPException) as error:
            await deps.require_user_any(_request(), init_data, header)
        assert error.value.status_code == 401


async def test_bot_confirms_and_revokes(database):
    link, poll, code = await service.start("<Firefox>")
    message = SimpleNamespace(
        from_user=SimpleNamespace(id=OWNER_ID), delete=AsyncMock(), answer=AsyncMock()
    )
    await bot.on_login_link(message, SimpleNamespace(args=f"login_{link}"))
    text = message.answer.await_args.args[0]
    assert code in text and "&lt;Firefox&gt;" in text
    assert len(f"wl:ok:{link}".encode()) <= 64

    def call(data):
        return SimpleNamespace(
            data=data,
            from_user=SimpleNamespace(id=OWNER_ID),
            message=SimpleNamespace(edit_text=AsyncMock()),
            answer=AsyncMock(),
        )

    await bot.on_login_button(call(f"wl:ok:{link}"))
    token = await service.exchange(poll)
    assert await service.authenticate(token) == OWNER_ID
    await bot.on_login_button(call("wl:revoke"))
    assert await service.authenticate(token) is None

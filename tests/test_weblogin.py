from app.features.weblogin import service
from app.features.weblogin.models import WebSession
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

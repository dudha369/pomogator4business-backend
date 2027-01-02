"""Запросы фичи. `state` и `data` читаются и пишутся ТОЛЬКО здесь (vault)."""

import time

from app.features.vault import service as vault
from app.features.watch.models import (
    KeywordConfig,
    ProfileChange,
    WatchedPerson,
    WatchPhoto,
)
from app.platform.ttl_cache import cached, clear_all, ttl_cache

PEOPLE, CHANGES, PHOTOS = "watched_people", "profile_changes", "watch_photos"
MAX_PHOTOS = 20  # копий на человека; старые вытесняются
EMPTY_KEYWORDS = {"words": [], "mode": "all", "include": [], "exclude": []}


async def people(owner_id: int) -> list[dict]:
    rows = await WatchedPerson.filter(owner_id=owner_id).order_by("id").values()
    return await vault.open_rows(PEOPLE, owner_id, rows)


async def person(owner_id: int, user_id: int) -> dict | None:
    rows = await WatchedPerson.filter(owner_id=owner_id, user_id=user_id).values()
    return await vault.open_row(PEOPLE, owner_id, rows[0]) if rows else None


@cached("watched_people")
async def watched_ids(owner_id: int) -> frozenset[int]:
    ids = await WatchedPerson.filter(owner_id=owner_id).values_list(
        "user_id", flat=True
    )
    return frozenset(ids)


async def add(owner_id: int, user_id: int) -> None:
    await WatchedPerson.get_or_create(
        owner_id=owner_id, user_id=user_id, defaults={"created_at": int(time.time())}
    )
    clear_all()


async def remove(owner_id: int, user_id: int) -> None:
    await WatchedPerson.filter(owner_id=owner_id, user_id=user_id).delete()
    await ProfileChange.filter(owner_id=owner_id, user_id=user_id).delete()
    await WatchPhoto.filter(owner_id=owner_id, user_id=user_id).delete()
    clear_all()


async def set_stories(owner_id: int, user_id: int, enabled: bool) -> bool:
    return bool(
        await WatchedPerson.filter(owner_id=owner_id, user_id=user_id).update(
            stories=enabled, next_check_at=0
        )
    )


async def next_due() -> dict | None:
    query = WatchedPerson.filter(paused=False)
    rows = await query.order_by("next_check_at").limit(1).values()
    return rows[0] if rows else None


async def claim(row_id: int, expected: int, next_at: int) -> bool:
    """Забрать проверку: при деплое два процесса не проверяют одного дважды."""
    return bool(
        await WatchedPerson.filter(id=row_id, next_check_at=expected).update(
            next_check_at=next_at
        )
    )


async def request_check(owner_id: int, user_id: int, older_than: int | None = None):
    """Проверить вне очереди. `older_than` — не чаще: события Telegram приходят пачками."""
    query = WatchedPerson.filter(owner_id=owner_id, user_id=user_id)
    if older_than is not None:
        query = query.filter(checked_at__lt=older_than)
    return await query.update(next_check_at=0)


async def retry_failed(owner_id: int, user_id: int, older_than: int) -> int:
    """Человек написал: бот снова мог «увидеть» профиль, не ждём расписания."""
    return await WatchedPerson.filter(
        owner_id=owner_id,
        user_id=user_id,
        fails__gt=0,
        attempted_at__lt=older_than,
    ).update(next_check_at=0)


async def record_failure(row_id: int, now: int, error: str, fails: int, retry_at: int):
    await WatchedPerson.filter(id=row_id).update(
        attempted_at=now, error=error[:128], fails=fails, next_check_at=retry_at
    )


async def row(owner_id: int, user_id: int) -> dict | None:
    """Строка без расшифровки: расписание и статус проверки."""
    rows = await WatchedPerson.filter(owner_id=owner_id, user_id=user_id).values(
        "id",
        "owner_id",
        "user_id",
        "next_check_at",
        "attempted_at",
        "fails",
    )
    return rows[0] if rows else None


async def changes_since(owner_id: int, user_id: int | None, since: int) -> int:
    query = ProfileChange.filter(owner_id=owner_id, ts__gte=since)
    if user_id is not None:
        query = query.filter(user_id=user_id)
    return await query.count()


async def set_paused(owner_id: int, user_id: int, paused: bool) -> None:
    values = {"paused": paused}
    if not paused:
        values["next_check_at"] = 0  # после паузы проверяем сразу
    await WatchedPerson.filter(owner_id=owner_id, user_id=user_id).update(**values)


async def change(owner_id: int, change_id: int) -> dict | None:
    """Одна запись истории — только своя."""
    rows = await ProfileChange.filter(owner_id=owner_id, id=change_id).values(
        "id", "user_id", "data", "enc_ver", "ts"
    )
    rows = await vault.open_rows(CHANGES, owner_id, rows)
    if not rows or not rows[0]["data"]:
        return None
    row = rows[0]
    return {**row["data"], "user_id": row["user_id"], "ts": row["ts"]}


async def claim_story(row_id: int, story_id: int) -> bool:
    return bool(
        await WatchedPerson.filter(id=row_id, last_story_id__lt=story_id).update(
            last_story_id=story_id
        )
    )


async def save_check(
    row_id: int, owner_id: int, state: dict, now: int, source: str, missed: list
) -> bool:
    """Удачная проверка одним обновлением. False — не зашифровалось, не записано ничего."""
    sealed = await vault.seal_values(PEOPLE, owner_id, {"state": state})
    if sealed is None:
        return False
    await WatchedPerson.filter(id=row_id).update(
        **sealed,
        checked_at=now,
        attempted_at=now,
        source=source,
        missed=",".join(missed) or None,
        error=None,
        fails=0,
    )
    return True


async def add_changes(owner_id: int, user_id: int, changes: list, now: int) -> None:
    for change in changes:
        sealed = await vault.seal_values(CHANGES, owner_id, {"data": change})
        if sealed is not None:
            await ProfileChange.create(
                owner_id=owner_id, user_id=user_id, ts=now, **sealed
            )


async def changes(owner_id: int, user_id: int, limit: int = 50) -> list[dict]:
    rows = (
        await ProfileChange.filter(owner_id=owner_id, user_id=user_id)
        .order_by("-ts", "-id")
        .limit(limit)
        .values("id", "data", "enc_ver", "ts")
    )
    rows = await vault.open_rows(CHANGES, owner_id, rows)
    return [{**r["data"], "id": r["id"], "ts": r["ts"]} for r in rows if r["data"]]


async def purge_changes(before: int) -> int:
    return await ProfileChange.filter(ts__lt=before).delete()


@ttl_cache
async def keywords(owner_id: int) -> dict:
    row = await KeywordConfig.filter(owner_id=owner_id).values_list("data", flat=True)
    return {**EMPTY_KEYWORDS, **(row[0] if row else {})}


async def save_keywords(owner_id: int, data: dict) -> None:
    await KeywordConfig.update_or_create(owner_id=owner_id, defaults={"data": data})
    clear_all()


async def save_peer(owner_id: int, user_id: int, state: dict) -> None:
    """Начальные данные человека, найденного юзерботом; проверкой это не считается."""
    sealed = await vault.seal_values(PEOPLE, owner_id, {"state": state})
    if sealed is not None:
        await WatchedPerson.filter(owner_id=owner_id, user_id=user_id).update(**sealed)


async def photo_ids(owner_id: int, user_id: int) -> set[str]:
    query = WatchPhoto.filter(owner_id=owner_id, user_id=user_id)
    return set(await query.values_list("unique_id", flat=True))


async def save_photo(owner_id: int, user_id: int, unique_id: str, data: bytes) -> None:
    sealed = await vault.seal_values(PHOTOS, owner_id, {"data": data})
    if sealed is None:
        return
    key = {"owner_id": owner_id, "user_id": user_id}
    await WatchPhoto.get_or_create(**key, unique_id=unique_id, defaults=sealed)
    old = await (
        WatchPhoto.filter(**key)
        .order_by("-id")
        .offset(MAX_PHOTOS)
        .limit(MAX_PHOTOS)
        .values_list("id", flat=True)
    )
    if old:
        await WatchPhoto.filter(id__in=list(old)).delete()


async def photo(owner_id: int, user_id: int, unique_id: str) -> bytes | None:
    rows = await WatchPhoto.filter(
        owner_id=owner_id, user_id=user_id, unique_id=unique_id
    ).values("data", "enc_ver")
    rows = await vault.open_rows(PHOTOS, owner_id, rows)
    return rows[0]["data"] if rows else None

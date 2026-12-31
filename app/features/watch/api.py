"""«Наблюдение» в мини-приложении: люди, история изменений, ключевые слова."""

import asyncio
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.features.history import service as history
from app.features.userbot.manager import manager
from app.features.watch import access, keywords, queries, runner, wake
from app.platform.api.deps import require_user
from bot_instance import bot
from db.models.connection import get_connection_by_owner

router = APIRouter()

CANDIDATES = 30


class Person(BaseModel):
    user_id: int
    name: str | None
    username: str | None
    stories: bool
    checked_at: int | None
    attempted_at: int | None
    source: str | None
    missed: list[str]
    error: str | None
    paused: bool


class ChatRef(BaseModel):
    id: int
    title: str = Field(max_length=256)


class Keywords(BaseModel):
    words: list[str] = Field(max_length=keywords.MAX_WORDS)
    mode: Literal["all", "selected"]
    include: list[ChatRef] = Field(max_length=200)
    exclude: list[ChatRef] = Field(max_length=200)


class WatchOut(BaseModel):
    people: list[Person]
    limit: int | None
    interval_minutes: int
    userbot: bool  # клиент юзербота работает: доступны истории и ключевые слова
    keywords: Keywords


class Candidate(BaseModel):
    user_id: int
    name: str
    username: str | None


class Change(BaseModel):
    field: str
    old: str | None
    new: str | None
    ts: int


class Gift(BaseModel):
    title: str
    kind: Literal["regular", "limited", "unique"]
    sender: str | None
    sender_url: str | None
    text: str | None
    model: str | None
    backdrop: str | None


class CheckOut(BaseModel):
    result: Literal["ok", "failed", "cooldown", "denied", "missing"]
    state: WatchOut


class ProfileOut(BaseModel):
    bio: str | None
    birthday: str | None
    gift_total: int | None
    gifts: list[Gift]
    collections: dict[str, int]
    music: list[str]
    changes: list[Change]


class AddIn(BaseModel):
    user_id: int


class StoriesIn(BaseModel):
    enabled: bool


async def _state(owner_id: int) -> dict:
    return {
        "people": [
            {
                "user_id": p["user_id"],
                "name": (p["state"] or {}).get("name"),
                "username": (p["state"] or {}).get("username"),
                "stories": p["stories"],
                "checked_at": p["checked_at"],
                "attempted_at": p["attempted_at"],
                "source": p["source"],
                "missed": p["missed"].split(",") if p["missed"] else [],
                "error": p["error"],
                "paused": p["paused"],
            }
            for p in await queries.people(owner_id)
        ],
        "limit": await access.people_limit(owner_id),
        "interval_minutes": await access.interval(owner_id) // 60,
        "userbot": manager.client(owner_id) is not None,
        "keywords": await queries.keywords(owner_id),
    }


async def _candidate_ids(owner_id: int) -> dict[int, tuple | None]:
    """user_id → (имя, username) или None, если имя ещё надо спросить у Telegram."""
    found: dict[int, tuple | None] = {}
    for dialog in await manager.dialogs(owner_id) or []:
        if dialog.kind == "private" and not dialog.is_bot:
            name = None if dialog.contact else dialog.title
            found[dialog.id] = (name, dialog.username)
    if connection := await get_connection_by_owner(owner_id):
        for chat_id in await history.recent_private_chats(
            connection["connection_id"], CANDIDATES
        ):
            found.setdefault(chat_id, None)
    found.pop(owner_id, None)
    return found


async def _resolve(user_id: int, known: tuple | None) -> dict | None:
    """`known` без имени — контакт из юзербота: имя спрашиваем у бота."""
    name, username = known or (None, None)
    if name is None:
        try:
            chat = await bot.get_chat(user_id)
        except Exception:
            if known is None:
                return None
            name = f"@{username}" if username else None
        else:
            name = " ".join(filter(None, (chat.first_name, chat.last_name)))
            username = chat.username
    return {"user_id": user_id, "name": name or str(user_id), "username": username}


@router.get("/watch", response_model=WatchOut)
async def get_watch(user: dict = Depends(require_user)):
    return await _state(user["id"])


@router.get("/watch/candidates", response_model=list[Candidate])
async def get_candidates(user: dict = Depends(require_user)):
    owner_id = user["id"]
    taken = await queries.watched_ids(owner_id)
    pairs = [
        (i, k) for i, k in (await _candidate_ids(owner_id)).items() if i not in taken
    ]
    limit = asyncio.Semaphore(5)

    async def one(user_id, known):
        async with limit:
            return await _resolve(user_id, known)

    resolved = await asyncio.gather(*(one(*p) for p in pairs[:100]))
    return [r for r in resolved if r]


@router.post("/watch/people", response_model=WatchOut)
async def add_person(payload: AddIn, user: dict = Depends(require_user)):
    owner_id = user["id"]
    # только из своих чатов: по произвольному id следить нельзя
    if payload.user_id not in await _candidate_ids(owner_id):
        raise HTTPException(status_code=404, detail={"reason": "not_in_your_chats"})
    limit = await access.people_limit(owner_id)
    taken = await queries.watched_ids(owner_id)
    if limit is not None and payload.user_id not in taken and len(taken) >= limit:
        raise HTTPException(status_code=409, detail={"reason": "limit_reached"})
    await queries.add(owner_id, payload.user_id)
    wake.nudge()
    return await _state(owner_id)


@router.patch("/watch/people/{user_id}", response_model=WatchOut)
async def set_stories(
    user_id: int, payload: StoriesIn, user: dict = Depends(require_user)
):
    if not await queries.set_stories(user["id"], user_id, payload.enabled):
        raise HTTPException(status_code=404, detail={"reason": "not_watched"})
    wake.nudge()
    return await _state(user["id"])


@router.delete("/watch/people/{user_id}", response_model=WatchOut)
async def remove_person(user_id: int, user: dict = Depends(require_user)):
    await queries.remove(user["id"], user_id)
    return await _state(user["id"])


@router.get("/watch/people/{user_id}", response_model=ProfileOut)
async def get_profile(user_id: int, user: dict = Depends(require_user)):
    person = await queries.person(user["id"], user_id)
    if person is None:
        raise HTTPException(status_code=404, detail={"reason": "not_watched"})
    state = person["state"] or {}
    return {
        "bio": state.get("bio"),
        "birthday": state.get("birthday"),
        "gift_total": state.get("gift_total"),
        "gifts": [_gift(g) for g in state.get("gifts", {}).values()],
        "collections": state.get("collections", {}),
        "music": list(state.get("music", {}).values()),
        "changes": [
            {
                **c,
                "old": _plain(c["field"], c["old"]),
                "new": _plain(c["field"], c["new"]),
            }
            for c in await queries.changes(user["id"], user_id)
        ],
    }


def _url(person: dict | None) -> str | None:
    if person and person.get("username"):
        return f"https://t.me/{person['username']}"
    return None


def _gift(item: dict) -> dict:
    """Снимки до задачи 52 не знают дарителя и подписи."""
    return {
        "title": item["title"],
        "kind": item["kind"],
        "sender": (item.get("from") or {}).get("name"),
        "sender_url": _url(item.get("from")),
        "text": item.get("text"),
        "model": item.get("model"),
        "backdrop": item.get("backdrop"),
    }


@router.post("/watch/people/{user_id}/check", response_model=CheckOut)
async def check_person(user_id: int, user: dict = Depends(require_user)):
    result = await runner.check_now(bot, user["id"], user_id)
    return {"result": result, "state": await _state(user["id"])}


def _plain(field: str, value) -> str | None:
    if field.startswith("photo"):  # там file_id, человеку они не нужны
        return None
    if value is None:
        return None
    if isinstance(value, list):
        return ", ".join(v["title"] if isinstance(v, dict) else str(v) for v in value)
    if isinstance(value, dict):
        return value.get("title") or ", ".join(f"{k} ({v})" for k, v in value.items())
    return str(value)


@router.put("/watch/keywords", response_model=WatchOut)
async def put_keywords(payload: Keywords, user: dict = Depends(require_user)):
    data = payload.model_dump()
    data["words"] = keywords.normalize(data["words"])
    await queries.save_keywords(user["id"], data)
    return await _state(user["id"])

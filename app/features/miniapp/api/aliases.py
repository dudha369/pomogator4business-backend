"""Пользовательские алиасы команд: `.п` → profile и т.п.

Встроенные алиасы (registry) отдаёт /commands; здесь только то, что владелец
добавил или перенёс сам. Правила — app/platform/telegram/aliases.py."""

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.platform.api.deps import Owner, current_owner, require_user
from app.platform.api.schemas import CommandAlias
from app.platform.telegram import aliases
from app.platform.telegram.registry import registry
from db.models.command_alias import list_command_aliases

router = APIRouter()


class AliasesOut(BaseModel):
    aliases: list[CommandAlias]


class Deleted(BaseModel):
    deleted: Literal[True]


@router.get("/aliases", response_model=AliasesOut)
async def list_aliases(user: dict = Depends(require_user)):
    rows = await list_command_aliases(user["id"])
    return {"aliases": [r for r in rows if r["command"]]}


class AliasCreate(BaseModel):
    command: str
    alias: str


_ERRORS = {
    "invalid": (400, "Alias must be 1-32 characters without spaces"),
    "taken": (409, "Alias is already taken"),
    "limit": (400, "Too many aliases"),
}


@router.post("/aliases", response_model=CommandAlias)
async def create_alias(payload: AliasCreate, owner: Owner = Depends(current_owner)):
    user, connection = owner.user, owner.connection

    cmd = registry.find(payload.command.strip())
    if cmd is None:
        raise HTTPException(status_code=404, detail="Unknown command")

    prefix = connection["prefix"]
    error = await aliases.add(user["id"], cmd.name, payload.alias, prefix)
    if error:
        status, detail = _ERRORS[error]
        raise HTTPException(status_code=status, detail=detail)
    return {"alias": aliases.normalize(payload.alias, prefix), "command": cmd.name}


@router.delete("/aliases/{alias}", response_model=Deleted)
async def delete_alias(alias: str, user: dict = Depends(require_user)):
    if not await aliases.remove(user["id"], alias):
        raise HTTPException(status_code=404, detail="Alias not found")
    return {"deleted": True}

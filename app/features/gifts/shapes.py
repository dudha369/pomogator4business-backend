"""Форма сообщения о подарке для разведки (без aiogram и БД).

В форму попадают ТОЛЬКО имена полей и безопасные признаки: bool и значения из
белого списка. Всё остальное (тексты, имена, числа, идентификаторы) отбрасывается."""

import hashlib
import json

GIFT_FIELDS = ("gift", "unique_gift", "gift_upgrade_sent")
_FLAGS = ("can_be_upgraded", "is_upgrade_separate", "is_private")
_ORIGINS = {"upgrade", "transfer", "resale", "gifted_upgrade", "offer"}
# что в сообщении считаем «шумом»: общие поля, которые есть у любого сообщения
_NOISE = {"message_id", "date", "chat", "from_user", "business_connection_id"}


def _info_shape(info: dict) -> dict:
    shape = {"keys": sorted(info)}
    flags = {f: bool(info[f]) for f in _FLAGS if f in info}
    if flags:
        shape["flags"] = flags
    if info.get("origin") in _ORIGINS:
        shape["origin"] = info["origin"]
    shape["has_text"] = bool(info.get("text"))
    return shape


def message_shape(update_type: str, message: dict, *, old_kind: str | None = None):
    """Форма сообщения (`message` — `model_dump(exclude_none=True)`) или None, если в нём
    нет подарка и это не правка известного подарка (`old_kind`)."""
    gifts = {f: _info_shape(message[f]) for f in GIFT_FIELDS if message.get(f)}
    if not gifts and not old_kind:
        return None
    shape: dict = {
        "update": update_type,
        "fields": sorted(k for k in message if k not in _NOISE),
    }
    if gifts:
        shape["gifts"] = gifts
    if old_kind:
        shape["old_kind"] = old_kind
    return shape


def shape_hash(shape: dict) -> str:
    return hashlib.sha1(json.dumps(shape, sort_keys=True).encode()).hexdigest()

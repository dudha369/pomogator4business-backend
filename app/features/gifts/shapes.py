"""Форма сообщения о подарке для разведки (без aiogram и БД).

В форму попадают ТОЛЬКО имена полей и безопасные признаки: bool, цены в звёздах и
значения из белых списков. Тексты, имена, идентификаторы и прочие числа отбрасываются."""

import hashlib
import json

GIFT_FIELDS = ("gift", "unique_gift", "gift_upgrade_sent")
_STARS = ("convert_star_count", "prepaid_upgrade_star_count", "transfer_star_count")
_ORIGINS = {"upgrade", "transfer", "resale", "gifted_upgrade", "offer"}
# что в сообщении считаем «шумом»: общие поля, которые есть у любого сообщения
_NOISE = {"message_id", "date", "chat", "from_user", "business_connection_id"}


def _info_shape(info: dict) -> dict:
    shape = {"keys": sorted(info)}
    flags = {k: v for k, v in info.items() if isinstance(v, bool)}
    if flags:
        shape["flags"] = flags
    stars = {f: info[f] for f in _STARS if type(info.get(f)) is int}
    price = (info.get("gift") or {}).get("star_count")
    if type(price) is int:
        stars["star_count"] = price
    if stars:
        shape["stars"] = stars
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

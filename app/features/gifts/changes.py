"""Что изменилось в сообщении о подарке при правке (без aiogram и БД).

Bot API не описывает правки сообщений о подарках, поэтому сравниваем снимки по
признакам, которые документированы, а неизвестное называем нейтрально. Уточняется
по данным разведки (`gift_event_shapes`)."""

from app.features.history.snapshot import GIFT_KINDS

CONVERTED = "gift_converted"
CHANGED = "gift_changed"


def _flags(snap) -> dict:
    payload = (snap or {}).get("payload") or {}
    # file_id стикера между апдейтами меняется, поэтому подарок сравниваем по id
    return {
        "gift": (payload.get("gift") or {}).get("id"),
        "convert": payload.get("convert_star_count"),
        "upgrade": bool(payload.get("can_be_upgraded")),
        "private": bool(payload.get("is_private")),
        "owned": payload.get("owned_gift_id"),
        "text": payload.get("text"),
        "entities": payload.get("entities"),
    }


def detect(old, new) -> str | None:
    """`gift_converted` (обмен на звёзды), `gift_changed` (иное изменение) или None.

    `new` может быть None: сообщение стало служебным и мы его не разобрали."""
    if not old or old.get("kind") not in GIFT_KINDS:
        return None
    if new is None or new.get("kind") not in GIFT_KINDS:
        return CHANGED
    if old["kind"] != new["kind"]:
        return CHANGED
    before, after = _flags(old), _flags(new)
    if before["convert"] and not after["convert"]:
        return CONVERTED
    if before["upgrade"] and not after["upgrade"]:
        return CHANGED
    # реальный обмен приходит правкой с теми же полями: у обычного подарка, который
    # можно было обменять, правка без видимых отличий — вероятный обмен
    if old["kind"] == "gift" and before["convert"] and before == after:
        return CONVERTED
    return None

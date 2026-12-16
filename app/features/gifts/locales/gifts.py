_E = "[[edit]]"
_U = "[[user]]"


def _header(title: str, chat: str) -> str:
    """Заголовок в общем стиле архива: ✏️ жирный заголовок + строка чата."""
    return f"{_E} <b>{title}</b>\n{_U} <b>{chat}:</b> {{mention}}"


RU = {
    "gifts.converted_header": _header("Подарок, похоже, обменян на звёзды", "Чат"),
    "gifts.changed_header": _header("Сообщение о подарке изменено!", "Чат"),
}
EN = {
    "gifts.converted_header": _header("Gift was likely exchanged for Stars", "Chat"),
    "gifts.changed_header": _header("Gift message changed!", "Chat"),
}
UK = {
    "gifts.converted_header": _header("Подарунок, схоже, обміняно на зірки", "Чат"),
    "gifts.changed_header": _header("Повідомлення про подарунок змінено!", "Чат"),
}

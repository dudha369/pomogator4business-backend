_E = '<tg-emoji emoji-id="5258215635996908355">✏️</tg-emoji>'
_U = '<tg-emoji emoji-id="5260399854500191689">👤</tg-emoji>'


def _header(title: str, chat: str) -> str:
    """Заголовок в общем стиле архива: ✏️ жирный заголовок + строка чата."""
    return f"{_E} <b>{title}</b>\n{_U} <b>{chat}:</b> {{mention}}"


RU = {
    "gifts.converted_header": _header("Подарок обменян на звёзды!", "Чат"),
    "gifts.changed_header": _header("Сообщение о подарке изменено!", "Чат"),
}
EN = {
    "gifts.converted_header": _header("Gift exchanged for Stars!", "Chat"),
    "gifts.changed_header": _header("Gift message changed!", "Chat"),
}
UK = {
    "gifts.converted_header": _header("Подарунок обміняно на зірки!", "Чат"),
    "gifts.changed_header": _header("Повідомлення про подарунок змінено!", "Чат"),
}

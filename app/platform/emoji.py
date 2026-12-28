"""Все эмодзи бота: смысловое имя → id премиум-эмодзи и запасной символ.

Основной пак — https://t.me/addemoji/tgmacicons; в конце `#N` — номер на листе-превью
(`scripts/export_emoji_pack.py`). Заменить картинку = поменять id в одной строке.
В коде — `E.имя.id` и `E.имя.html`, в локалях — метка `[[имя]]`, в `button()` — имя строкой.
Новый пак: выгрузить листы тем же скриптом и добавить секцию в `E`."""

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Emoji:
    id: str
    char: str  # обычный символ: запасной вариант

    @property
    def html(self) -> str:
        return f'<tg-emoji emoji-id="{self.id}">{self.char}</tg-emoji>'


class E:
    """Эмодзи по смыслу: `E.trash.id` — в кнопку, `E.trash.html` — в HTML-текст."""

    # === tgmacicons: основной пак (#N — номер на листе-превью) ===
    archive = Emoji("5258389041006518073", "📦")  # #7
    trash = Emoji("5258130763148172425", "🗑")  # #34
    user = Emoji("5260399854500191689", "👤")  # #57
    forward = Emoji("5260450573768990626", "↪️")  # #40
    link = Emoji("5260730055880876557", "🔗")  # #29
    edit = Emoji("5258215635996908355", "✏️")  # #25
    was = Emoji("5258419835922030550", "⏲️")  # #75
    now = Emoji("5258258882022612173", "⏱️")  # #76
    photo = Emoji("5258254475386167466", "🖼")  # #83
    camera = Emoji("5258205968025525531", "📸")  # #24
    video = Emoji("5258077307985207053", "📹")  # #98
    film = Emoji("5258391252914676042", "🎞")  # #100
    gif = Emoji("5258212268742549391", "🎞")  # #66
    mic = Emoji("5260652149469094137", "🎤")  # #105
    music = Emoji("5258289810082111221", "🎵")  # #52
    file = Emoji("5257965810634202885", "📄")  # #38
    sticker = Emoji("5258318251355545562", "🙂")  # #102
    pin = Emoji("5258509201306557640", "📍")  # #47
    smile = Emoji("5258262708838472996", "🤝")  # #89
    star = Emoji("5258165702707125574", "⭐")  # #108
    diamond = Emoji("5298988357538328017", "💎")  # #138
    stats = Emoji("5258330865674494479", "📊")  # #61
    game = Emoji("5258508428212445001", "🎮")  # #41
    close = Emoji("5258453452631056344", "❌")  # #92
    cancel = Emoji("5260342697075416641", "❌")  # #28
    checklist = Emoji("5260341314095947411", "☑️")  # #77
    home = Emoji("5257963315258204021", "🏠")  # #44
    ok = Emoji("5260416304224936047", "✅")  # #78
    lock = Emoji("5258476306152038031", "🔒")  # #48
    app = Emoji("5260233433107407649", "📱")  # #36
    bot = Emoji("5258093637450866522", "🤖")  # #19
    mirror = Emoji("5260687681733533075", "🪞")  # #67
    userbot = Emoji("5258011929993026890", "👤")  # #54
    functions = Emoji("5226513232549664618", "🧩")  # #2
    plan = Emoji("5280962371207077415", "💎")  # #70
    settings = Emoji("5258096772776991776", "⚙️")  # #107
    guide = Emoji("5258328383183396223", "📖")  # #18
    refresh = Emoji("5258420634785947640", "🔄")  # #64
    copy = Emoji("5258477770735885832", "📋")  # #31
    add = Emoji("5258108352008823107", "➕")  # #60
    power_off = Emoji("5258084656674250503", "🔌")  # #45
    terms = Emoji("5257965810634202885", "📄")  # #38
    support = Emoji("5287595522993991899", "💬")  # #87
    language = Emoji("5260512129240276089", "🌐")  # #94
    clock = Emoji("5258419835922030550", "🕓")  # #75
    prefix = Emoji("5258331647358540449", "✏️")  # #35
    keyboard = Emoji("5257965174979042426", "⌨️")  # #15
    ads = Emoji("5260268501515377807", "📣")  # #26
    docs = Emoji("5257969839313526622", "📁")  # #39
    buy = Emoji("5258204546391351475", "👛")  # #106
    fun = Emoji("5258262708838472996", "🎭")  # #89
    tools = Emoji("5258152182150077732", "🛠")  # #17
    chats = Emoji("5260535596941582167", "💬")  # #50
    other = Emoji("5429411030960711866", "⋯")  # #112
    album = Emoji("5257974976094412956", "🖼")  # #30
    users = Emoji("5258513401784573443", "👥")  # #33
    warning = Emoji("5258474669769497337", "⚠️")  # #69
    note = Emoji("5258331647358540449", "📝")  # #35
    stop = Emoji("5260249440450520061", "⛔")  # #72
    launch = Emoji("5258115571848846212", "🚀")  # #59
    save = Emoji("5258336354642697821", "💾")  # #74
    resume = Emoji("5260652420052032852", "▶️")  # #81
    timer = Emoji("5258258882022612173", "⏰")  # #76
    sound = Emoji("5260325873688518261", "🔔")  # #115
    journal = Emoji("5257965174979042426", "📜")  # #15
    mercy = Emoji("5258179403652801593", "🕊")  # #43
    promo = Emoji("5359629206948976159", "🎟")  # #135
    wallet = Emoji("5258204546391351475", "💳")  # #106
    chart = Emoji("5258391025281408576", "📈")  # #91
    health = Emoji("5255813559572508065", "🩺")  # #119
    idea = Emoji("5258216851472654189", "🧪")  # #46
    mask = Emoji("5258430848218176413", "🎭")  # #37
    eye = Emoji("5253959125838090076", "👁")  # #127
    minus = Emoji("5258453452631056344", "➖")  # #92
    grid = Emoji("5226513232549664618", "🔘")  # #2
    search = Emoji("5429571366384842791", "🔍")  # #126
    mute = Emoji("5258267368877989660", "🔇")  # #90
    bell_off = Emoji("5260264520080695245", "🔕")  # #53

    # === FlagsEmoji ===
    flag_ru = Emoji("5398017006165305287", "🇷🇺")  # #191
    flag_uk = Emoji("5445118241758257251", "🇺🇦")  # #239
    flag_en = Emoji("5458416160586342331", "🇬🇧")  # #241
    flag_by = Emoji("5370547112599629768", "🇧🇾")
    flag_kz = Emoji("5228885231318088701", "🇰🇿")
    flag_uz = Emoji("5445378486711623503", "🇺🇿")
    flag_ge = Emoji("5474255312779227745", "🇬🇪")
    flag_pl = Emoji("5411521663244184810", "🇵🇱")
    flag_de = Emoji("5409324508299405361", "🇩🇪")
    flag_us = Emoji("5474446335744680905", "🇺🇸")

    # === tgmacicons ===
    claps = Emoji("5258501105293205250", "👏")  # #63
    night = Emoji("5258011861273551368", "🌘")  # #51
    day = Emoji("5258089153505009279", "☀️")  # #93
    badge = Emoji("5357069174512303778", "✅")  # #131
    info = Emoji("5258503720928288433", "ℹ️")  # #86
    tag = Emoji("5296348778012361146", "🏷")  # #121
    pushpin = Emoji("5258461531464539536", "📌")  # #58

    # === pomogator_ui_by_pomogator_app: свой пак (scripts/build_emoji_pack.py) ===
    back = Emoji("5262617212971167944", "◀️")
    # зеркальная `back`: пока пак не пересобран, стоит ▶️ основного пака
    next = Emoji("5296279873852063597", "▶️")
    # значки игр того же пака: id впишет build_emoji_pack.py
    x_anim = Emoji("5262477617944112783", "❌")
    o_anim = Emoji("5260255414750080127", "⭕")
    bomb_anim = Emoji("5262647973526942702", "💣")
    ms_flag_anim = Emoji("5262995848698046996", "🚩")
    blast_anim = Emoji("5262819106498846813", "💥")
    x_still = Emoji("5262614292393402920", "❌")
    o_still = Emoji("5262797133446163566", "⭕")
    bomb = Emoji("5262813312587968937", "💣")
    ms_flag = Emoji("5262989543686056492", "🚩")
    blast = Emoji("5260509934512029229", "💥")
    man_white = Emoji("5262748982567805633", "⚪")
    man_black = Emoji("5262846186267650480", "⚫")
    king_white = Emoji("5262668701039109952", "🤍")
    king_black = Emoji("5262625802905759667", "🖤")
    num1 = Emoji("5262746401292466512", "1\ufe0f\u20e3")
    num2 = Emoji("5262614855034119902", "2\ufe0f\u20e3")
    num3 = Emoji("5262788564986406845", "3\ufe0f\u20e3")
    num4 = Emoji("5262495433468454122", "4\ufe0f\u20e3")
    num5 = Emoji("5263012070789523079", "5\ufe0f\u20e3")
    num6 = Emoji("5262855914368575313", "6\ufe0f\u20e3")
    num7 = Emoji("5262833387265107206", "7\ufe0f\u20e3")
    num8 = Emoji("5260378907944727258", "8\ufe0f\u20e3")
    shield = Emoji("5262840701594413376", "🛡")

    # === паки игр ===
    ttt_x = Emoji("5404337815045583229", "❌")
    ttt_o = Emoji("5402467554356668905", "⭕️")
    coin_toss = Emoji("5920267974043766795", "🪙")
    coin = Emoji("5379600444098093058", "🪙")

    # самолётик: заголовок «Новый собеседник»
    plane = Emoji("5258073068852485953", "✈️")

    # === TgAndroidIcons: подарка в основном паке нет ===
    gift = Emoji("5963213811597970978", "🎁")
    # день рождения: своего значка пока нет, замените id на нужный
    birthday = Emoji("5258503720928288433", "🎂")


# имя → эмодзи: для меток в локалях и мест, где имя приходит строкой
REGISTRY: dict[str, Emoji] = {
    name: value for name, value in vars(E).items() if isinstance(value, Emoji)
}

# Цветные кружки статуса. Основной пак красится в цвет текста, поэтому они живут в отдельном
# наборе без перекраски: `uv run python scripts/build_dots_pack.py` создаёт его и вписывает
# id сюда. Пока id пусты, заголовки идут обычными символами.
DOT_IDS = {
    "ok": "5280508968689511013",
    "warn": "5280504570643001248",
    "fail": "5283008446382255715",
}
DOT_CHARS = {"ok": "🟢", "warn": "🟡", "fail": "🔴"}


def dot(kind: str) -> str:
    """Кружок статуса для заголовка: премиум, если набор создан, иначе обычный символ."""
    emoji_id = DOT_IDS.get(kind)
    char = DOT_CHARS[kind]
    return f'<tg-emoji emoji-id="{emoji_id}">{char}</tg-emoji>' if emoji_id else char


_TOKEN = re.compile(r"\[\[([a-z_0-9]+)\]\]")
_TAG = re.compile(r"<tg-emoji emoji-id=[\"']\d+[\"']>(.*?)</tg-emoji>", re.S)


def expand(text: str) -> str:
    """Метки `[[имя]]` → теги."""
    return _TOKEN.sub(lambda match: REGISTRY[match[1]].html, text)


# Обычный эмодзи в начале подписи кнопки → имя в реестре. Telegram получает подпись без
# символа и с иконкой (`EmojiMiddleware`); здесь и в локалях символ нужен только как метка.
ICON_BY_CHAR = {
    "🚩": "ms_flag",
    "👤": "user", "👥": "users", "🛠": "tools", "🧩": "functions", "🔐": "lock",
    "🔒": "lock", "📜": "journal", "🕊": "mercy", "🖥": "app", "📱": "app", "✅": "ok",
    "✖": "cancel", "❌": "cancel", "⚠": "warning", "⛔": "stop", "🧊": "stop",
    "⏸": "stop", "📝": "note", "🔌": "power_off", "🧹": "trash", "🗑": "trash",
    "♻": "refresh", "🔄": "refresh", "🔁": "refresh", "➕": "add", "➖": "minus",
    "📊": "stats", "📈": "chart", "🩺": "health", "💳": "wallet", "⭐": "star",
    "🎟": "promo", "↩": "back", "🔔": "sound", "🧪": "idea", "🎭": "mask", "📣": "ads",
    "📢": "ads", "✏": "edit", "🖼": "photo", "🔘": "grid", "👁": "eye",
    "🚀": "launch", "💾": "save", "▶": "resume", "🎲": "game", "🎮": "game",
    "⏰": "timer", "⏱": "timer", "⌛": "timer", "🤖": "bot", "⚙": "settings",
    "📦": "archive", "📄": "file", "📁": "docs", "💬": "support", "📋": "copy",
    "🔗": "link", "🔍": "search", "🔎": "search", "🔇": "mute", "🔕": "bell_off",
    "🔊": "sound",
}  # fmt: skip


# В тексте сообщений набор шире и «↩️» значит «переслано», а не «назад»
TEXT_ICONS = ICON_BY_CHAR | {
    "↩": "forward", "⚡": "tools", "⏳": "timer", "⌛": "timer", "🚨": "warning",
    "✓": "ok", "🏆": "claps", "🤝": "users", "💣": "bomb_anim", "💥": "blast_anim", "🌐": "language", "🛡": "shield", "🌘": "night", "☀": "day", "📖": "guide", "🎁": "gift", "🎙": "mic", "📌": "pushpin",
    "🏷": "tag", "🕒": "clock",
}  # fmt: skip
# готовые теги и <code>/<pre> (внутри них премиум-эмодзи нельзя) не трогаются
_SKIP = re.compile(
    r"(<tg-emoji[^>]*>.*?</tg-emoji>|<code>.*?</code>|<pre>.*?</pre>)", re.S
)
_CHAR = re.compile(f"({'|'.join(TEXT_ICONS)})\ufe0f?")


def premium(text: str) -> str:
    """Обычные эмодзи шаблона → премиум из реестра. Только для своих текстов."""
    parts = _SKIP.split(text)
    parts[::2] = [
        _CHAR.sub(lambda m: REGISTRY[TEXT_ICONS[m[1]]].html, part)
        for part in parts[::2]
    ]
    return "".join(parts)


def split_label(label: str) -> tuple[str, str | None]:
    """«⛔ Бан» → («Бан», "stop"). Символ без пары в таблице остаётся в подписи."""
    name = ICON_BY_CHAR.get(label[:1])
    if name is None:
        return label, None
    return label[1:].lstrip("\ufe0f "), name


def strip_tags(text: str) -> str:
    """Теги → запасные символы."""
    return _TAG.sub(r"\1", text)

"""Карточка подарка: фон, узор из символа, анимированная модель, имя и редкость.

Без aiogram и БД. Фон и надписи рисуются один раз, на каждый кадр кладётся только
модель. Цвета берутся из самого подарка (Bot API: `backdrop.colors`, `Gift.background`)."""

import colorsys
from dataclasses import dataclass, field
from functools import lru_cache

from PIL import Image, ImageDraw, ImageFont

from app.features.gifts import lottie
from config import ROOT_DIR

# Раскладка снята с карточки коллекционного подарка самого Telegram (1600×968).
WIDTH, HEIGHT = 1080, 654  # коллекционный
REGULAR_HEIGHT = 580  # обычный: внизу только цена, лишнее место не держим
MODEL_SIZE = 370
MODEL_CENTER = (WIDTH // 2, 240)
SYMBOL_SIZE = 50
TITLE_Y, CAPTION_Y = 534, 594  # базовые линии надписей
PRICE_Y = 490
TITLE_PT, NUMBER_PT, MODEL_PT, RARITY_PT = 53, 42, 35, 24
FONTS = ROOT_DIR / "assets" / "fonts"
STARS_ICON = ROOT_DIR / "assets" / "gifts" / "stars.tgs"  # значок Telegram Stars
VERSION = 4  # вид карточки: входит в ключ кэша

# обычный подарок без своих цветов: фон подбирается по самому подарку
_NEUTRAL = ((0x3A, 0x47, 0x63), (0x1A, 0x21, 0x31), (0xFF, 0xFF, 0xFF))

# узор вокруг модели: (x от центра в обе стороны, y); два эллипса, как в Telegram
_RING = (
    (0, 68),
    (-137, 39),
    (-306, 93),
    (-171, 171),
    (-411, 270),
    (-274, 270),
    (-171, 368),
    (-306, 445),
    (0, 478),
    (-183, 493),
)


def rgb(value: int) -> tuple[int, int, int]:
    return (value >> 16) & 0xFF, (value >> 8) & 0xFF, value & 0xFF


@dataclass(frozen=True)
class CardSpec:
    """Что рисуем. Всё, кроме file_id, влияет на картинку (и на ключ кэша)."""

    kind: str  # unique | regular
    title: str
    number: int | None
    model_name: str | None
    rarity_percent: str | None
    stars: int | None
    center: tuple[int, int, int]
    edge: tuple[int, int, int]
    text: tuple[int, int, int]
    symbol: tuple[int, int, int]
    model_file_id: str
    model_unique_id: str
    symbol_file_id: str | None = None
    extra: dict = field(default_factory=dict, compare=False, hash=False)

    def cache_key(self) -> str:
        import hashlib

        raw = "|".join(
            str(x)
            for x in (
                VERSION,
                self.kind,
                self.title,
                self.number,
                self.model_name,
                self.rarity_percent,
                self.stars,
                self.center,
                self.edge,
                self.text,
                self.symbol,
                self.model_unique_id,
            )
        )
        return hashlib.sha1(raw.encode()).hexdigest()[:24]


def _percent(per_mille) -> str | None:
    if not isinstance(per_mille, int) or per_mille <= 0:
        return None
    value = per_mille / 10
    return f"{value:g}%"


def spec_from_payload(payload: dict | None) -> CardSpec | None:
    """CardSpec из payload снимка (`gift`/`unique_gift`/`gift_upgrade`) или None, если
    в нём нет анимации модели (тогда карточку не делаем)."""
    gift = (payload or {}).get("gift") or {}
    model = gift.get("model") or {}
    if model.get("sticker"):  # уникальный подарок
        sticker = model["sticker"]
        colors = (gift.get("backdrop") or {}).get("colors") or {}
        if not sticker.get("file_id") or not colors:
            return None
        symbol = (gift.get("symbol") or {}).get("sticker") or {}
        return CardSpec(
            kind="unique",
            title=gift.get("base_name") or gift.get("name") or "",
            number=gift.get("number"),
            model_name=model.get("name"),
            rarity_percent=_percent(model.get("rarity_per_mille")),
            stars=None,
            center=rgb(colors.get("center_color", 0)),
            edge=rgb(colors.get("edge_color", 0)),
            text=rgb(colors.get("text_color", 0xFFFFFF)),
            symbol=rgb(colors.get("symbol_color", 0xFFFFFF)),
            model_file_id=sticker["file_id"],
            model_unique_id=sticker.get("file_unique_id") or "",
            symbol_file_id=symbol.get("file_id"),
        )
    sticker = gift.get("sticker") or {}
    if not sticker.get("file_id") or not sticker.get("is_animated"):
        return None
    background = gift.get("background") or {}
    if background:
        center = rgb(background.get("center_color", 0))
        edge = rgb(background.get("edge_color", 0))
        text = rgb(background.get("text_color", 0xFFFFFF))
    else:
        center, edge, text = _NEUTRAL
    return CardSpec(
        extra={"auto": not background},
        kind="regular",
        title="",
        number=None,
        model_name=None,
        rarity_percent=None,
        stars=gift.get("star_count"),
        center=center,
        edge=edge,
        text=text,
        symbol=text,
        model_file_id=sticker["file_id"],
        model_unique_id=sticker.get("file_unique_id") or "",
    )


@lru_cache(maxsize=8)
def _font(size: int, weight: str = "Bold"):
    try:
        return ImageFont.truetype(str(FONTS / f"Inter-{weight}.otf"), size)
    except OSError:  # шрифта нет — встроенный, чтобы карточка всё равно получилась
        return ImageFont.load_default(size)


@lru_cache(maxsize=1)
def _stars_icon(size: int) -> Image.Image | None:
    clip = lottie.load(STARS_ICON.read_bytes()) if STARS_ICON.exists() else None
    if clip is None:
        return None
    # последний кадр: анимация значка начинается с увеличения
    image = clip.frame_at(clip.seconds - 1 / clip.fps, size)
    return image.crop(image.getbbox())


def palette(model: Image.Image) -> tuple[tuple[int, int, int], tuple[int, int, int]]:
    """(центр, край) фона по преобладающему цвету подарка: глубокий, не кричащий."""
    pixels = model.resize((48, 48)).convert("RGBA").getdata()
    weighted = [0.0, 0.0, 0.0]
    total = 0.0
    for r, g, b, a in pixels:
        weight = (max(r, g, b) - min(r, g, b)) * (a / 255)  # серое не в счёт
        total += weight
        for i, value in enumerate((r, g, b)):
            weighted[i] += value * weight
    if total < 1:
        return _NEUTRAL[0], _NEUTRAL[1]
    hue = colorsys.rgb_to_hsv(*(v / total / 255 for v in weighted))[0]

    def shade(saturation: float, value: float):
        return tuple(int(c * 255) for c in colorsys.hsv_to_rgb(hue, saturation, value))

    return shade(0.50, 0.62), shade(0.68, 0.27)


def size(spec: CardSpec) -> tuple[int, int]:
    return WIDTH, HEIGHT if spec.kind == "unique" else REGULAR_HEIGHT


def _gradient(center, edge, height: int) -> Image.Image:
    """Радиальный градиент с серединой за моделью."""
    size = (WIDTH * 2, height * 2)
    mask = Image.radial_gradient("L").resize(size, Image.BICUBIC)
    left, top = size[0] // 2 - MODEL_CENTER[0], size[1] // 2 - MODEL_CENTER[1]
    mask = mask.crop((left, top, left + WIDTH, top + height))
    mask = mask.point(lambda v: min(int(v * 1.5), 255))
    return Image.composite(
        Image.new("RGB", (WIDTH, height), edge),
        Image.new("RGB", (WIDTH, height), center),
        mask,
    ).convert("RGBA")


def _tint(image: Image.Image, color, opacity: float) -> Image.Image:
    """Силуэт символа одним цветом с прозрачностью."""
    alpha = image.getchannel("A").point(lambda a: int(a * opacity))
    tinted = Image.new("RGBA", image.size, (*color, 0))
    tinted.putalpha(alpha)
    return tinted


def _pattern(canvas, symbol: Image.Image, color, opacity: float) -> None:
    tile = _tint(
        symbol.resize((SYMBOL_SIZE, SYMBOL_SIZE), Image.LANCZOS), color, opacity
    )
    half = SYMBOL_SIZE // 2
    for dx, y in _RING:
        if y > canvas.height - 160:  # нижние значки не заезжают на надписи и цену
            continue
        for x in {WIDTH // 2 + dx, WIDTH // 2 - dx}:  # узор симметричен
            canvas.alpha_composite(tile, (x - half, y - half))


def _centered(draw, y, parts) -> None:
    """Строка из кусков (текст, шрифт, цвет) по центру."""
    widths = [draw.textlength(text, font=font) for text, font, _ in parts]
    x = WIDTH / 2 - sum(widths) / 2
    for (text, font, color), width in zip(parts, widths, strict=True):
        draw.text((x, y), text, font=font, fill=color, anchor="ls")
        x += width


def _fit(draw, text: str, size: int, limit: int):
    """Шрифт заголовка: длинное название уменьшаем, а не обрезаем."""
    while size > 24 and draw.textlength(text, font=_font(size)) > limit:
        size -= 2
    return _font(size)


def background(
    spec: CardSpec,
    symbol: Image.Image | None,
    model: Image.Image | None = None,
) -> Image.Image:
    """Неподвижная часть карточки: фон, узор и надписи. `model` — первый кадр, по нему
    подбирается фон обычного подарка без своих цветов."""
    center, edge = spec.center, spec.edge
    if spec.extra.get("auto") and model is not None:
        center, edge = palette(model)
    canvas = _gradient(center, edge, size(spec)[1])
    if spec.kind == "unique":
        if symbol is not None:
            _pattern(canvas, symbol, spec.symbol, 0.36)
    elif (icon := _stars_icon(SYMBOL_SIZE * 4)) is not None:
        _pattern(canvas, icon, spec.text, 0.13)
    layer = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    strong = (*spec.text, 255)
    soft = (*spec.text, 120)  # номер заметно тише названия
    if spec.kind == "unique":
        # разряды через тонкий пробел, как в Telegram: #11 129
        digits = f"{spec.number:,}".replace(",", "\u2009") if spec.number else ""
        number = f" #{digits}" if digits else ""
        font = _fit(draw, spec.title + number, TITLE_PT, WIDTH - 80)
        small = _font(font.size * NUMBER_PT // TITLE_PT)
        _centered(draw, TITLE_Y, [(spec.title, font, strong), (number, small, soft)])
        _caption_row(draw, spec, CAPTION_Y)
    elif spec.stars:
        _price(layer, draw, spec, PRICE_Y)
    canvas.alpha_composite(layer)
    return canvas


def _price(layer, draw, spec: CardSpec, y: int) -> None:
    """Значок Telegram Stars и цена по центру."""
    label, font = str(spec.stars), _font(52)
    width = draw.textlength(label, font=font)
    icon = _stars_icon(50)
    icon_width = icon.width + 12 if icon else 0
    left = int(WIDTH / 2 - (icon_width + width) / 2)
    if icon:
        tinted = _tint(icon, spec.text, 1.0)
        layer.alpha_composite(tinted, (left, y - 19 - icon.height // 2))
    draw.text((left + icon_width, y), label, font=font, fill=(*spec.text, 255),
              anchor="ls")  # fmt: skip


def _caption_row(draw, spec: CardSpec, y: int) -> None:
    """Название модели и плашка с её редкостью."""
    font, small = _font(MODEL_PT, "Medium"), _font(RARITY_PT, "Medium")
    name = spec.model_name or ""
    pill = spec.rarity_percent
    name_w = draw.textlength(name, font=font)
    gap = 14 if name and pill else 0
    pill_w = draw.textlength(pill, font=small) + 24 if pill else 0
    x = WIDTH / 2 - (name_w + gap + pill_w) / 2
    if name:
        draw.text((x, y), name, font=font, fill=(*spec.text, 215), anchor="ls")
    if pill:
        x += name_w + gap
        draw.rounded_rectangle(
            (x, y - 29, x + pill_w, y + 7), radius=18, fill=(*spec.text, 40)
        )
        draw.text((x + 12, y - 2), pill, font=small, fill=(*spec.text, 200),
                  anchor="ls")  # fmt: skip

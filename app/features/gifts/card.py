"""Карточка подарка: фон, узор из символа, анимированная модель, имя и редкость.

Без aiogram и БД. Фон и надписи рисуются один раз, на каждый кадр кладётся только
модель. Цвета берутся из самого подарка (Bot API: `backdrop.colors`, `Gift.background`)."""

from dataclasses import dataclass, field
from functools import lru_cache

from PIL import Image, ImageDraw, ImageFont

from config import ROOT_DIR

WIDTH, HEIGHT = 640, 400
MODEL_SIZE = 210
MODEL_CENTER = (WIDTH // 2, 150)
SYMBOL_SIZE = 36
TEXT_TOP = 286  # ниже этой линии идут надписи
FONT_PATH = ROOT_DIR / "assets" / "fonts" / "Baloo2-Bold.ttf"

# обычный подарок без своих цветов: спокойный тёмный фон
_NEUTRAL = ((0x3A, 0x47, 0x63), (0x1A, 0x21, 0x31), (0xFF, 0xFF, 0xFF))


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
def _font(size: int):
    try:
        return ImageFont.truetype(str(FONT_PATH), size)
    except OSError:  # шрифта нет — встроенный, чтобы карточка всё равно получилась
        return ImageFont.load_default()


def _gradient(center, edge) -> Image.Image:
    mask = Image.radial_gradient("L").resize((WIDTH, HEIGHT), Image.BICUBIC)
    return Image.composite(
        Image.new("RGB", (WIDTH, HEIGHT), edge),
        Image.new("RGB", (WIDTH, HEIGHT), center),
        mask,
    ).convert("RGBA")


def _tint(image: Image.Image, color, opacity: float) -> Image.Image:
    """Силуэт символа одним цветом с прозрачностью."""
    alpha = image.getchannel("A").point(lambda a: int(a * opacity))
    tinted = Image.new("RGBA", image.size, (*color, 0))
    tinted.putalpha(alpha)
    return tinted


def _pattern(canvas: Image.Image, symbol: Image.Image, color) -> None:
    """Шахматная сетка символов; под моделью оставляем свободное место."""
    tile = _tint(symbol.resize((SYMBOL_SIZE, SYMBOL_SIZE), Image.LANCZOS), color, 0.5)
    step_x, step_y = 96, 74
    cx, cy = MODEL_CENTER
    for row, y in enumerate(range(10, HEIGHT - 10, step_y)):
        shift = step_x // 2 if row % 2 else 0
        for x in range(-20 + shift, WIDTH, step_x):
            if abs(x + SYMBOL_SIZE / 2 - cx) < MODEL_SIZE * 0.42 and (
                abs(y + SYMBOL_SIZE / 2 - cy) < MODEL_SIZE * 0.42
            ):
                continue
            if y + SYMBOL_SIZE > TEXT_TOP and abs(x + SYMBOL_SIZE / 2 - cx) < 200:
                continue  # под надписями узор не рисуем
            canvas.alpha_composite(tile, (x, y))


def _centered(draw, y, parts, anchor_x=WIDTH // 2):
    """Строка из кусков (текст, шрифт, цвет) по центру. Возвращает её ширину."""
    widths = [draw.textlength(text, font=font) for text, font, _ in parts]
    x = anchor_x - sum(widths) / 2
    for (text, font, color), width in zip(parts, widths, strict=True):
        draw.text((x, y), text, font=font, fill=color, anchor="ls")
        x += width
    return sum(widths)


def _star(draw, cx, cy, radius, color):
    import math

    points = []
    for i in range(10):
        r = radius if i % 2 == 0 else radius * 0.45
        angle = -math.pi / 2 + i * math.pi / 5
        points.append((cx + r * math.cos(angle), cy + r * math.sin(angle)))
    draw.polygon(points, fill=color)


def background(spec: CardSpec, symbol: Image.Image | None) -> Image.Image:
    """Неподвижная часть карточки: фон, узор и надписи."""
    canvas = _gradient(spec.center, spec.edge)
    if symbol is not None and spec.kind == "unique":
        _pattern(canvas, symbol, spec.symbol)
    layer = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    strong = (*spec.text, 255)
    soft = (*spec.text, 170)
    if spec.kind == "unique":
        parts = [(spec.title, _font(34), strong)]
        if spec.number:
            parts.append((f" #{spec.number}", _font(34), soft))
        _centered(draw, 318, parts)
        _caption_row(draw, spec, 360)
    elif spec.stars:
        label = str(spec.stars)
        font = _font(34)
        width = draw.textlength(label, font=font)
        left = WIDTH / 2 - (width + 40) / 2
        _star(draw, left + 14, 308, 15, strong)
        draw.text((left + 40, 320), label, font=font, fill=strong, anchor="ls")
    canvas.alpha_composite(layer)
    return canvas


def _caption_row(draw, spec: CardSpec, y: int) -> None:
    """«Модель · 3%» с плашкой под процентом."""
    small = _font(21)
    soft = (*spec.text, 190)
    name = spec.model_name or ""
    pill = spec.rarity_percent
    name_w = draw.textlength(name, font=small)
    dot_w = draw.textlength("  ·  ", font=small) if name and pill else 0
    pill_w = draw.textlength(pill, font=small) + 20 if pill else 0
    x = WIDTH / 2 - (name_w + dot_w + pill_w) / 2
    if name:
        draw.text((x, y), name, font=small, fill=soft, anchor="ls")
        x += name_w
    if pill:
        x += dot_w
        draw.rounded_rectangle(
            (x, y - 22, x + pill_w, y + 7), radius=14, fill=(*spec.text, 55)
        )
        draw.text((x + 10, y), pill, font=small, fill=soft, anchor="ls")


def compose_frame(base: Image.Image, model: Image.Image) -> Image.Image:
    """Кадр: неподвижная часть + текущий кадр модели."""
    frame = base.copy()
    frame.alpha_composite(
        model, (MODEL_CENTER[0] - MODEL_SIZE // 2, MODEL_CENTER[1] - MODEL_SIZE // 2)
    )
    return frame.convert("RGB")

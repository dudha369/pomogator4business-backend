"""Содержимое рассылки: валидация текста, медиа, кнопок и Rich-блоков. Без aiogram и БД.

Хранится как JSON в `broadcasts.body` / `broadcasts.buttons`; сюда же смотрят бот, REST и
отправитель. Текст — Telegram-HTML (`parse_mode="html"`), как и везде в проекте."""

from typing import Annotated, Literal

from pydantic import BaseModel, Field, ValidationError, field_validator, model_validator

MEDIA_TYPES = ("photo", "video", "animation", "document", "audio", "voice")
VISUAL = ("photo", "video", "animation")
MAX_TEXT = 4096  # обычное сообщение
MAX_CAPTION = 1024  # подпись к медиа
MAX_RICH_CHARS = 20000  # лимит Rich — 32768 на сообщение, как в archive/render/rich.py
MAX_BLOCKS = 30
MAX_ROWS, MAX_PER_ROW, MAX_BUTTONS = 8, 3, 12

# действия callback-кнопок: список фиксированный, произвольного кода нет
ACTIONS = ("ack", "dismiss", "menu", "plan", "settings")
STYLES = ("success", "primary", "danger")


class ContentError(ValueError):
    """Понятная причина отказа: `code` для клиента, `detail` — для администратора."""

    def __init__(self, code: str, detail: str = ""):
        super().__init__(code)
        self.code = code
        self.detail = detail


class Media(BaseModel):
    type: Literal["photo", "video", "animation", "document", "audio", "voice"]
    file_id: str = Field(min_length=5, max_length=255)
    name: str | None = Field(default=None, max_length=120)  # для карточки в панели
    size: int | None = None


class ClassicBody(BaseModel):
    text: str = Field(default="", max_length=MAX_TEXT)
    media: Media | None = None
    spoiler: bool = False
    caption_above: bool = False

    @model_validator(mode="after")
    def _check(self):
        text = self.text.strip()
        if not text and self.media is None:
            raise ContentError("empty")
        if self.media is not None and len(text) > MAX_CAPTION:
            raise ContentError("caption_too_long")
        if self.media is not None and self.media.type not in VISUAL:
            self.spoiler = self.caption_above = False  # флаги только для фото/видео/GIF
        elif self.media is not None and self.media.type == "animation":
            pass
        return self


class _Block(BaseModel):
    pass


class TextBlock(_Block):
    t: Literal["text"] = "text"
    html: str = Field(min_length=1, max_length=MAX_RICH_CHARS)


class QuoteBlock(_Block):
    t: Literal["quote"] = "quote"
    html: str = Field(min_length=1, max_length=MAX_RICH_CHARS)


class DetailsBlock(_Block):
    t: Literal["details"] = "details"
    title: str = Field(min_length=1, max_length=200)
    html: str = Field(min_length=1, max_length=MAX_RICH_CHARS)
    open: bool = False


class FooterBlock(_Block):
    t: Literal["footer"] = "footer"
    html: str = Field(min_length=1, max_length=500)


class MediaBlock(_Block):
    t: Literal["media"] = "media"
    items: list[Media] = Field(min_length=1, max_length=10)
    layout: Literal["single", "slideshow", "collage"] = "single"
    caption: str | None = Field(default=None, max_length=MAX_CAPTION)
    spoiler: bool = False

    @model_validator(mode="after")
    def _check(self):
        if any(m.type == "voice" for m in self.items):
            raise ContentError(
                "rich_voice"
            )  # на iPhone Rich показывает «Unknown track»
        if self.layout != "single":
            if len(self.items) < 2 or any(m.type not in VISUAL for m in self.items):
                raise ContentError("bad_layout")
        elif len(self.items) != 1:
            raise ContentError("bad_layout")
        return self


Block = Annotated[
    TextBlock | QuoteBlock | DetailsBlock | FooterBlock | MediaBlock,
    Field(discriminator="t"),
]


class RichBody(BaseModel):
    blocks: list[Block] = Field(min_length=1, max_length=MAX_BLOCKS)

    @model_validator(mode="after")
    def _check(self):
        total = sum(
            len(getattr(b, "html", "") or "") + len(getattr(b, "title", "") or "")
            for b in self.blocks
        )
        if total > MAX_RICH_CHARS:
            raise ContentError("rich_too_long")
        return self


class Button(BaseModel):
    text: str = Field(min_length=1, max_length=40)
    kind: Literal["url", "web", "cb"]
    url: str | None = Field(default=None, max_length=500)  # kind=url
    route: str | None = Field(
        default=None, max_length=100
    )  # kind=web: путь мини-приложения
    action: str | None = None  # kind=cb: одно из ACTIONS
    reply: str | None = Field(default=None, max_length=150)  # kind=cb: тост в ответ
    style: str | None = None

    @field_validator("style")
    @classmethod
    def _style(cls, v):
        if v is not None and v not in STYLES:
            raise ContentError("bad_style")
        return v

    @model_validator(mode="after")
    def _check(self):
        if self.kind == "url":
            if not (self.url or "").startswith(
                ("https://", "http://", "tg://", "t.me/")
            ):
                raise ContentError("bad_url", self.text)
        elif self.kind == "web":
            if not (self.route or "").startswith("/") or "//" in (self.route or ""):
                raise ContentError("bad_route", self.text)
        elif self.action not in ACTIONS:
            raise ContentError("bad_action", self.text)
        return self


def validate_body(fmt: str, body: dict) -> dict:
    """Проверенное тело (то, что кладём в БД). Нарушение -> ContentError."""
    model = {"classic": ClassicBody, "rich": RichBody}.get(fmt)
    if model is None:
        raise ContentError("bad_format")
    try:
        return model.model_validate(body).model_dump(mode="json", exclude_none=True)
    except ValidationError as exc:
        # ContentError, брошенный внутри валидатора, pydantic заворачивает: достаём её
        for err in exc.errors():
            original = (err.get("ctx") or {}).get("error")
            if isinstance(original, ContentError):
                raise original from None
        loc = ".".join(str(p) for p in exc.errors()[0]["loc"]) if exc.errors() else ""
        raise ContentError("invalid", loc) from None


def validate_buttons(rows: list) -> list[list[dict]]:
    """Строки кнопок: не больше 8 строк, 3 в строке, 12 всего."""
    if not rows:
        return []
    if len(rows) > MAX_ROWS or sum(len(r) for r in rows) > MAX_BUTTONS:
        raise ContentError("too_many_buttons")
    out: list[list[dict]] = []
    for row in rows:
        if not row or len(row) > MAX_PER_ROW:
            raise ContentError("too_many_buttons")
        try:
            out.append(
                [
                    Button.model_validate(b).model_dump(mode="json", exclude_none=True)
                    for b in row
                ]
            )
        except ValidationError as exc:
            for err in exc.errors():
                original = (err.get("ctx") or {}).get("error")
                if isinstance(original, ContentError):
                    raise original from None
            raise ContentError("invalid", "button") from None
    return out


def flat_buttons(rows: list[list[dict]]) -> list[dict]:
    """Сквозная нумерация кнопок (номер идёт в `bc:<id>:<n>`)."""
    return [b for row in rows for b in row]


def parse_button_lines(text: str) -> list[list[dict]]:
    """Ввод в боте: строка = строка кнопок. Кнопки в строке разделены ` ; `.
    Форма кнопки: `Текст | https://…` · `Текст | web:/plan` · `Текст | act:menu`
    · `Текст | act:ack=Спасибо!` (ответ-тост). Перед кнопкой можно поставить `!`
    (красная), `+` (зелёная) или `*` (синяя)."""
    rows: list[list[dict]] = []
    marks = {"!": "danger", "+": "success", "*": "primary"}
    for line in (text or "").splitlines():
        if not line.strip():
            continue
        row = []
        for raw in line.split(" ; "):
            label, sep, target = raw.partition("|")
            label, target = label.strip(), target.strip()
            if not sep or not label or not target:
                raise ContentError("bad_line", raw.strip())
            style = marks.get(label[0])
            if style:
                label = label[1:].strip()
            button: dict = {"text": label}
            if style:
                button["style"] = style
            if target.startswith("web:"):
                button |= {"kind": "web", "route": target[4:]}
            elif target.startswith("act:"):
                action, _, reply = target[4:].partition("=")
                button |= {"kind": "cb", "action": action.strip()}
                if reply.strip():
                    button["reply"] = reply.strip()
            else:
                button |= {"kind": "url", "url": target}
            row.append(button)
        rows.append(row)
    return validate_buttons(rows)

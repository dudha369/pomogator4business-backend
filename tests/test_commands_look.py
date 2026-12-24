"""Задача 51: ответы команд — заголовок, премиум-эмодзи, форматирование, RU/EN/UK."""

import importlib
import types

import pytest

from app.platform.i18n import LOCALES, t
from app.platform.telegram.context import CommandContext
from tests.conftest import OWNER_ID, make_message

LANGS = ("ru", "en", "uk")
CHAT_ID = 7


def make_ctx(bot, connection, args="", *, reply_to=None, locale="ru", text=None):
    msg = make_message(
        text or f".x {args}".strip(),
        chat_id=CHAT_ID,
        from_id=OWNER_ID,
        reply_to=reply_to,
    )
    return CommandContext(
        bot=bot, message=msg, connection=connection, args=args, locale=locale
    )


def command(path: str):
    module, name = path.rsplit(".", 1)
    return getattr(importlib.import_module(module), name)


def in_chat(bot) -> str:
    """Последний текст, оставшийся в чате с собеседником."""
    return bot.edited[-1]["text"]


def to_owner(bot) -> str:
    """Последний текст владельцу в личку (без business_connection_id)."""
    return [m for m in bot.sent if not m.get("business_connection_id")][-1]["text"]


def assert_card(text: str):
    assert "<tg-emoji" in text, text
    assert "<b>" in text, text


def leaked(bot) -> list[str]:
    """Сообщения, ушедшие в бизнес-чат новым сообщением."""
    return [m["text"] for m in bot.sent if m.get("business_connection_id")]


# --------------------------------- помощники ---------------------------------


async def test_th_escapes_values_and_uses_owner_prefix(connection, bot):
    ctx = make_ctx(bot, {**connection, "prefix": "!"})
    text = ctx.th("tpl.not_found", name="<b>&")
    assert "&lt;b&gt;&amp;" in text
    assert "!t" in text


async def test_hint_goes_to_owner_and_keeps_typed_command(connection, bot):
    ctx = make_ctx(bot, connection, "abc <x>", text=".mute abc <x>")
    await command("app.features.mute.bot.cmd_mute")(ctx)
    text = to_owner(bot)
    assert_card(text)
    assert "<code>.mute abc &lt;x&gt;</code>" in text
    assert bot.deleted and not leaked(bot) and not bot.edited


# ------------------------------ ошибки — в личку ------------------------------

PHOTO_LESS = object()

ERRORS = [
    ("commands.calc.cmd_calc", "2+", None),
    ("commands.calc.cmd_calc", "", None),
    ("commands.timer.cmd_timer", "zz text", None),
    ("commands.timer.cmd_timer", "", None),
    ("commands.bomb.cmd_bomb", "zz text", None),
    ("commands.bomb.cmd_bomb", "", None),
    ("commands.typing_.cmd_typing", "zz", None),
    ("commands.typing_.cmd_typing", "5s nope", None),
    ("app.features.mute.bot.cmd_wmute", "3 zz", None),
    ("app.features.mute.bot.cmd_wmute", "x", None),
    ("app.features.voice_effects.bot.cmd_voice", "nope", None),
    ("app.features.profile.bot.cmd_restore", "", None),
    ("app.features.profile.bot.cmd_profile", "", None),
    ("app.features.templates.bot.cmd_template", "nope", None),
    ("app.features.story.bot.cmd_story", "", None),
    ("app.features.reminders.bot.cmd_waiting", "zz", None),
    ("app.features.games.bot.city.cmd_city", "", None),
    ("commands.ascii_.cmd_ascii", "", None),
    ("commands.dem.cmd_dem", "", None),
    ("commands.text_.cmd_text", "", None),
    ("commands.fake.cmd_fake", "", None),
    ("commands.fake.cmd_fake", "", {}),
    ("commands.quote.cmd_quote", "", None),
    ("commands.quote.cmd_quote", "", {}),
    ("commands.qr.cmd_qr", "", None),
    ("commands.qr.cmd_qr", "a" * 1001, None),
    ("commands.poll.cmd_poll", "", None),
    ("commands.stt.cmd_stt", "", None),
    ("commands.sw.cmd_sw", "", None),
    ("commands.split.cmd_split", "", None),
    ("commands.tr.cmd_tr", "", None),
    ("commands.spam.cmd_spam", "", None),
    ("commands.panic.cmd_panic", "", None),
    ("commands.check.cmd_check", "", None),
    ("commands.readall.cmd_readall", "zz", None),
    ("commands.eightball.cmd_8ball", "", None),
]


@pytest.mark.parametrize("locale", LANGS)
@pytest.mark.parametrize(("path", "args", "reply"), ERRORS)
async def test_errors_go_to_owner_dm(
    connection, bot, monkeypatch, locale, path, args, reply
):
    from config import settings

    monkeypatch.setattr(settings, "VT_API_KEY", "key")
    target = None
    if reply is not None:  # ответ на сообщение без текста и медиа
        target = make_message(None, chat_id=CHAT_ID, from_id=CHAT_ID)
    ctx = make_ctx(bot, connection, args, reply_to=target, locale=locale)
    await command(path)(ctx)
    assert_card(to_owner(bot))
    assert not leaked(bot)
    assert not bot.edited


# -------------------------------- результаты ---------------------------------

RESULTS = [
    ("app.features.mute.bot.cmd_mute", ""),
    ("app.features.mute.bot.cmd_mute", "5m"),
    ("app.features.mute.bot.cmd_wmute", "3"),
    ("app.features.mute.bot.cmd_wmute", ""),
    ("app.features.echo.bot.cmd_echo", ""),
    ("app.features.voice_effects.bot.cmd_voice", "robot"),
    ("app.features.voice_effects.bot.cmd_voice", "off"),
    ("app.features.story.bot.cmd_storyautopost", ""),
    ("commands.readall.cmd_fav", ""),
    ("commands.readall.cmd_readall", ""),
    ("commands.timer.cmd_timer", "10m hi"),
    ("commands.ping.cmd_ping", ""),
    ("commands.eightball.cmd_8ball", "<ok?> & more"),
]


@pytest.mark.parametrize("locale", LANGS)
@pytest.mark.parametrize(("path", "args"), RESULTS)
async def test_results_replace_command_with_card(
    connection, bot, monkeypatch, locale, path, args
):
    async def health(_bot):
        return {"telegram_ms": 12, "db_ms": None, "uptime_seconds": 90}

    monkeypatch.setattr("commands.ping.measure_health", health)
    await command(path)(make_ctx(bot, connection, args, locale=locale))
    assert_card(in_chat(bot))
    assert bot.edited[-1]["parse_mode"] == "html"


@pytest.mark.parametrize(
    ("path", "flag"),
    [("cmd_noauto", "noauto"), ("cmd_noai", "noai"), ("cmd_noremind", "noremind")],
)
async def test_flags_confirm_to_owner_with_contact_name(connection, bot, path, flag):
    ctx = make_ctx(bot, connection)
    ctx.message.chat.full_name = "Аня <3"
    for _ in range(2):
        await command(f"commands.flags.{path}")(ctx)
        assert_card(to_owner(bot))
        assert "Аня &lt;3" in to_owner(bot)
    assert not leaked(bot) and not bot.edited


async def test_calc_result_is_formatted_reply(connection, bot):
    await command("commands.calc.cmd_calc")(make_ctx(bot, connection, "2+2"))
    text = leaked(bot)[-1]
    assert_card(text)
    assert "<code>2+2</code> = <code>4</code>" in text


async def test_templates_list_is_copyable(connection, bot):
    from app.features.templates.models import QuickTemplate

    await QuickTemplate.create(owner_id=OWNER_ID, name="hi", text="x")
    await command("app.features.templates.bot.cmd_template")(make_ctx(bot, connection))
    assert_card(to_owner(bot))
    assert "<code>hi</code>" in to_owner(bot)


async def test_profile_copied_lists_items(connection, bot, monkeypatch):
    from app.features.profile import bot as profile

    async def nothing(*args, **kwargs):
        return None

    async def bio(*args):
        return "bio"

    bot.set_business_account_name = nothing
    bot.set_business_account_bio = nothing
    monkeypatch.setattr(profile, "download_user_avatar", nothing)
    monkeypatch.setattr(profile, "_get_bio", bio)
    target = make_message("x", chat_id=CHAT_ID, from_id=CHAT_ID)
    await profile.cmd_profile(make_ctx(bot, connection, reply_to=target))
    text = in_chat(bot)
    assert_card(text)
    assert "• имя" in text and "• био" in text


async def test_stt_replaces_command_with_one_card(connection, bot, monkeypatch):
    from commands import stt

    async def transcribe(*args):
        return "раз <два>"

    async def get_file(file_id):
        return types.SimpleNamespace(file_path="p")

    async def download_file(path):
        return types.SimpleNamespace(read=lambda: b"x")

    bot.get_file, bot.download_file = get_file, download_file
    monkeypatch.setattr(stt, "transcribe_audio", transcribe)
    voice = types.SimpleNamespace(file_id="v", duration=3)
    target = make_message(None, voice=voice)
    await stt.cmd_stt(make_ctx(bot, connection, reply_to=target))
    assert len(bot.edited) == 2
    assert_card(in_chat(bot))
    assert "<blockquote expandable>раз &lt;два&gt;</blockquote>" in in_chat(bot)
    assert not bot.sent


@pytest.mark.parametrize("locale", LANGS)
async def test_flip_is_translated(connection, bot, monkeypatch, locale):
    from commands import flip

    async def no_sleep(_):
        return None

    monkeypatch.setattr(flip.asyncio, "sleep", no_sleep)
    monkeypatch.setattr(flip.random, "choice", lambda items: items[0])
    await flip.cmd_flip(make_ctx(bot, connection, locale=locale))
    assert_card(in_chat(bot))
    assert t("flip.heads", locale) in in_chat(bot)


# ------------------------------------ игры -----------------------------------


@pytest.mark.parametrize(
    ("path", "setup", "bad"),
    [
        ("app.features.games.bot.city.cmd_city", "Москва", "Москва"),
        ("app.features.games.bot.hangman.cmd_hangman", "", "ab"),
        ("app.features.games.bot.wordle.cmd_word", "", "ab"),
    ],
)
async def test_game_errors_stay_in_chat_with_header(connection, bot, path, setup, bad):
    handler = command(path)
    if setup:
        await handler(make_ctx(bot, connection, setup))
    await handler(make_ctx(bot, connection, bad))
    assert_card(leaked(bot)[-1])


# ----------------------------------- личка -----------------------------------


class Msg:
    def __init__(self, text="", user_id=OWNER_ID):
        self.text = text
        self.from_user = types.SimpleNamespace(id=user_id)
        self.chat = types.SimpleNamespace(id=user_id, type="private")
        self.answers = []

    async def answer(self, text, **kwargs):
        self.answers.append((text, kwargs))

    async def delete(self):
        pass


class State:
    async def set_state(self, state):
        pass

    async def clear(self):
        pass


def buttons(kwargs) -> list[str]:
    markup = kwargs.get("reply_markup")
    rows = markup.inline_keyboard if markup else []
    assert all(b.icon_custom_emoji_id for row in rows for b in row)
    return [b.callback_data or b.url for row in rows for b in row]


def assert_dm(msg: Msg) -> list[str]:
    text, kwargs = msg.answers[-1]
    assert_card(text)
    assert kwargs.get("parse_mode") == "html"
    return buttons(kwargs)


async def test_mirror_commands(connection, monkeypatch):
    from app.features.mirror import bot as mirror

    msg = Msg()
    await mirror.cmd_unmirror(msg)
    assert_dm(msg)  # зеркала ещё нет

    async def disconnected(_):
        return True

    await mirror.cmd_mirror(msg, State())
    assert "m:mirror:cancel" in assert_dm(msg)
    monkeypatch.setattr(mirror, "disconnect_mirror", disconnected)
    await mirror.cmd_unmirror(msg)
    assert "m:mirror:add" in assert_dm(msg)
    await mirror.cmd_cancel(msg, State())
    assert_dm(msg)
    bad = Msg("nope")
    await mirror.on_token_received(bad, State())
    assert_dm(bad)


@pytest.mark.parametrize(
    "code", ["invalid_format", "limit_reached", "feature_disabled"]
)
async def test_mirror_errors(connection, monkeypatch, code):
    from app.features.mirror import bot as mirror

    async def fail(*args):
        raise mirror.MirrorSetupError(code)

    monkeypatch.setattr(mirror, "connect_mirror", fail)
    msg = Msg("token")
    await mirror.on_token_received(msg, State())
    assert_dm(msg)


@pytest.mark.parametrize("args", [None, "NOPE"])
async def test_promo_reply_has_header_and_plan_button(connection, args):
    from app.features.billing import bot as billing

    msg = Msg()
    await billing.cmd_promo(msg, types.SimpleNamespace(args=args))
    pressed = assert_dm(msg)
    assert pressed == (["m:plan"] if args else [])


async def test_promo_api_answer_is_plain_text(connection):
    from app.features.billing import promo
    from app.features.billing.start import promo_result

    await promo.create("GIFT", "pro", 3, 1, None)
    ok, text = await promo_result(OWNER_ID, "GIFT")
    assert ok and "<" not in text


def test_fake_watermark_has_no_markup():
    for lang in LANGS:
        assert "<" not in t("fake.watermark", lang)


async def test_refund_card(connection, monkeypatch):
    from app.features.billing import bot as billing

    async def yes(_):
        return True

    payment = types.SimpleNamespace(
        id=1, owner_id=5, plan="pro", period="day", amount=3, status="paid"
    )

    async def get(**kwargs):
        return payment if kwargs["charge_id"] == "ok" else None

    monkeypatch.setattr(billing, "is_admin", yes)
    monkeypatch.setattr(billing.Payment, "get_or_none", get)
    msg = Msg()
    await billing.cmd_refund(msg, types.SimpleNamespace(args="ok"))
    assert assert_dm(msg) == ["bill:rf:1"]
    await billing.cmd_refund(msg, types.SimpleNamespace(args="x"))
    assert_dm(msg)


@pytest.mark.parametrize(
    ("text", "disabled", "target"),
    [("/mute", False, None), ("/readall", True, "m:biz")],
)
async def test_dm_refusals(database, bot, text, disabled, target):
    from app.platform.telegram.dm import on_dm_command

    msg = Msg(text)
    await on_dm_command(msg, bot)
    pressed = assert_dm(msg)
    assert pressed == ([target] if target else [])


async def test_dm_module_disabled(connection, bot):
    from app.platform.telegram.dm import on_dm_command
    from db.models.module_settings import disable_module

    await disable_module(connection["connection_id"], "readall")
    msg = Msg("/readall")
    await on_dm_command(msg, bot)
    assert "m:fn" in assert_dm(msg)


@pytest.mark.parametrize(
    ("handler", "text"),
    [
        ("cmd_spam", ".spam"),
        ("cmd_dspam", ".dspam"),
        ("cmd_dspam", ".dspam x 1 a"),
        ("cmd_dspam", ".dspam 1 x a"),
        ("cmd_wspam", ".wspam"),
        ("cmd_lspam", ".lspam"),
    ],
)
async def test_mirror_spam_usage(connection, bot, handler, text):
    from app.features.mirror.mirror_bot import spam

    msg = Msg(text)
    await getattr(spam, handler)(msg, bot, OWNER_ID)
    assert_dm(msg)


def test_reply_texts_do_not_hardcode_the_dot_prefix():
    keys = [k for k in LOCALES["ru"] if k.endswith(("usage", "usage_reply"))]
    keys = [k for k in keys if not k.startswith(("cmdmeta.", "mirror."))]
    for lang in LANGS:
        bad = [k for k in keys if "<code>." in t(k, lang)]
        assert not bad, (lang, bad)
        bad = [
            k for k in keys if k != "billing.promo.usage" and "{p}" not in t(k, lang)
        ]
        assert not bad, (lang, bad)

import random

from aiogram import F, Router
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup

from app.features.games.bot.common import again_markup, owner_locale
from app.features.games.lock import serialized_game
from app.platform.i18n import t
from app.platform.telegram.context import CommandContext
from app.platform.telegram.mentions import format_mention
from app.platform.telegram.registry import command

router = Router(name="quiz")

QUESTIONS = [
    ("Столица Австралии?", ["Сидней", "Канберра", "Мельбурн", "Перт"], 1),
    ("Самая длинная река в мире?", ["Амазонка", "Нил", "Янцзы", "Миссисипи"], 1),
    ("Сколько костей в теле взрослого человека?", ["186", "206", "226", "246"], 1),
    ('Кто написал "Войну и мир"?', ["Достоевский", "Чехов", "Толстой", "Тургенев"], 2),
    ("Какая планета ближе всех к Солнцу?", ["Венера", "Земля", "Меркурий", "Марс"], 2),
    (
        "В каком году человек впервые полетел в космос?",
        ["1957", "1961", "1969", "1965"],
        1,
    ),
    ("Сколько цветов в радуге?", ["5", "6", "7", "8"], 2),
    (
        "Самый большой океан на Земле?",
        ["Атлантический", "Индийский", "Северный Ледовитый", "Тихий"],
        3,
    ),
    (
        "Какой газ преобладает в атмосфере Земли?",
        ["Кислород", "Азот", "Углекислый газ", "Водород"],
        1,
    ),
    (
        'Автор картины "Мона Лиза"?',
        ["Рафаэль", "Микеланджело", "да Винчи", "Донателло"],
        2,
    ),
    ("Столица Японии?", ["Осака", "Киото", "Токио", "Иокогама"], 2),
    ("Сколько дней в високосном году?", ["364", "365", "366", "367"], 2),
    (
        "Самое большое млекопитающее?",
        ["Слон", "Синий кит", "Жираф", "Белый медведь"],
        1,
    ),
    ("Химический символ золота?", ["Ag", "Au", "Gd", "Go"], 1),
    ("Сколько сторон у шестиугольника?", ["5", "6", "7", "8"], 1),
]


def _keyboard(question_index, options):
    buttons = [
        [InlineKeyboardButton(text=opt, callback_data=f"quiz:{question_index}:{i}")]
        for i, opt in enumerate(options)
    ]
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def _question_text(locale, question, *extra):
    return "\n\n".join([t("quiz.title", locale), question, *extra])


def _new_question(locale):
    index = random.randrange(len(QUESTIONS))
    question, options, _correct = QUESTIONS[index]
    return _question_text(locale, question), _keyboard(index, options)


async def replay(call, locale):
    return _new_question(locale)


@command(name="quiz", module="quiz", owner_only=False)
async def cmd_quiz(ctx: CommandContext):
    text, keyboard = _new_question(ctx.locale)
    await ctx.present(text, reply_markup=keyboard, parse_mode="html")


@router.callback_query(F.data.startswith("quiz:"))
@serialized_game
async def on_quiz_callback(call: CallbackQuery):
    _, q_index_raw, choice_raw = call.data.split(":")
    q_index, choice = int(q_index_raw), int(choice_raw)

    if q_index >= len(QUESTIONS):
        await call.answer()
        return

    question, options, correct = QUESTIONS[q_index]

    locale = await owner_locale(call.message.business_connection_id)

    if choice == correct:
        result = t("quiz.correct", locale)
    else:
        result = t("quiz.wrong", locale, answer=options[correct])

    player = call.from_user
    name = format_mention(player.full_name, player.username, player.id)
    who = t("quiz.answered", locale, name=name)
    await call.message.edit_text(
        _question_text(locale, question, f"{who}\n{result}"),
        reply_markup=again_markup("quiz", locale),
        parse_mode="html",
    )
    await call.answer()

"""Значки игр для своего пака (TGS = Lottie в gzip). Поле 180x180, центр (90, 90).

Анимированные версии — для текста сообщений, неподвижные — для клеток поля."""

import gzip
import json
import math

WHITE = (1, 1, 1)


def static(value):
    return {"a": 0, "k": value}


def keys(points):
    curve = {"i": {"x": 0.4, "y": 1}, "o": {"x": 0.6, "y": 0}}
    frames = [{**curve, "t": t, "s": v} for t, v in points[:-1]]
    return {"a": 1, "k": [*frames, {"t": points[-1][0], "s": points[-1][1]}]}


def path(vertices, closed=False, into=None, out=None):
    zero = [[0, 0]] * len(vertices)
    return {
        "ty": "sh",
        "ks": static({"v": vertices, "i": into or zero, "o": out or zero, "c": closed}),
    }


def circle(x, y, d):
    return {"ty": "el", "p": static([x, y]), "s": static([d, d])}


def stroke(color=WHITE, width=11):
    return {
        "ty": "st",
        "c": static([*color, 1]),
        "o": static(100),
        "w": static(width),
        "lc": 2,
        "lj": 2,
    }


def fill(color=WHITE):
    return {"ty": "fl", "c": static([*color, 1]), "o": static(100)}


def trim(start, end):
    return {
        "ty": "tm",
        "s": static(0),
        "e": keys([(start, [0]), (end, [100])]),
        "o": static(0),
        "m": 1,
    }


def group(*items):
    transform = {
        "ty": "tr",
        "p": static([0, 0]),
        "a": static([0, 0]),
        "s": static([100, 100]),
        "r": static(0),
        "o": static(100),
    }
    return {"ty": "gr", "it": [*items, transform]}


def tgs(name, groups, *, scale=None, rotation=None, anchor=(90, 90)):
    """`groups` идут сверху вниз: первая группа рисуется поверх остальных."""
    k = 512 / 180
    s = [k * 100, k * 100, 100]
    frames = (
        keys([(t, [s[0] * v / 100, s[1] * v / 100, 100]) for t, v in scale])
        if scale
        else static(s)
    )
    layer = {
        "ind": 1,
        "ty": 4,
        "nm": name,
        "ip": 0,
        "op": 180,
        "st": 0,
        "ks": {
            "o": static(100),
            "r": keys([(t, [v]) for t, v in rotation]) if rotation else static(0),
            "a": static([*anchor, 0]),
            "p": static([anchor[0] * k, anchor[1] * k, 0]),
            "s": frames,
        },
        "shapes": groups,
    }
    data = {
        "tgs": 1,
        "v": "5.9.6",
        "fr": 60,
        "ip": 0,
        "op": 180,
        "w": 512,
        "h": 512,
        "nm": name,
        "layers": [layer],
    }
    return gzip.compress(json.dumps(data, separators=(",", ":")).encode(), mtime=0)


# Ритм как у `tgmacicons`: цикл 3 с, движение в начале, дальше покой
def shape(start, *curves, closed=False):
    """Контур из кубических кривых `(c1, c2, конец)`; прямая — `конец`."""
    v, i, o = [list(start)], [[0, 0]], [[0, 0]]
    for part in curves:
        c1, c2, end = part if isinstance(part[0], tuple) else (v[-1], part, part)
        o[-1] = [c1[0] - v[-1][0], c1[1] - v[-1][1]]
        v.append(list(end))
        i.append([c2[0] - end[0], c2[1] - end[1]])
        o.append([0, 0])
    return path(v, closed, i, o)


def cross(moving):
    """Линии стираются и рисуются заново по очереди."""
    lines = []
    for index, ends in enumerate(([[50, 50], [130, 130]], [[130, 50], [50, 130]])):
        items = [path(ends)]
        if moving:
            begin = 14 + index * 26
            items.append(
                {
                    "ty": "tm",
                    "s": static(0),
                    "o": static(0),
                    "m": 1,
                    "e": keys(
                        [(0, [100]), (10, [0]), (begin, [0]), (begin + 26, [100])]
                    ),
                }
            )
        lines.append(group(*items, stroke()))
    return tgs("cross", lines)


def nought(moving):
    ring = [group(circle(90, 90, 100), stroke())]
    return tgs(
        "nought", ring, scale=[(0, 100), (22, 112), (50, 100)] if moving else None
    )


FUSE = ((122, 57), (126, 36), (146, 28), (154, 48))


def on_fuse(u):
    a, b, c, d = FUSE
    return [
        (1 - u) ** 3 * a[i]
        + 3 * (1 - u) ** 2 * u * b[i]
        + 3 * (1 - u) * u**2 * c[i]
        + u**3 * d[i]
        for i in (0, 1)
    ]


def linear(points):
    frames = [
        {"i": {"x": 1, "y": 1}, "o": {"x": 0, "y": 0}, "t": t, "s": v}
        for t, v in points[:-1]
    ]
    return {"a": 1, "k": [*frames, {"t": points[-1][0], "s": points[-1][1]}]}


def bomb(moving):
    """Фитиль догорает, бомба мигает, фитиль вырастает обратно."""
    rays = [
        path([[6 * math.cos(a), 6 * math.sin(a)], [16 * math.cos(a), 16 * math.sin(a)]])
        for a in (math.radians(d) for d in range(0, 360, 60))
    ]
    spark = group(*rays, stroke(width=7))
    fuse_items = [shape(FUSE[0], (FUSE[1], FUSE[2], FUSE[3]))]
    place = spark["it"][-1]
    if moving:
        burn = [(t, on_fuse(1 - t / 72)) for t in range(0, 73, 9)]
        place["p"] = linear([*burn, (130, on_fuse(0)), (131, on_fuse(1))])
        # искра мерцает, пока горит, и гаснет у корпуса
        place["r"] = linear([(0, [0]), (72, [240])])
        place["o"] = linear(
            [(0, [100]), (72, [100]), (76, [0]), (140, [0]), (148, [100])]
        )
        fuse_items.append(
            {
                "ty": "tm",
                "s": static(0),
                "o": static(0),
                "m": 1,
                "e": linear([(0, [100]), (72, [0]), (126, [0]), (148, [100])]),
            }
        )
    else:
        place["p"] = static(on_fuse(1))
    flash = group(circle(82, 100, 100), fill())
    flash["it"][-1]["o"] = (
        linear(
            [
                (0, [0]),
                (76, [0]),
                (80, [100]),
                (88, [100]),
                (92, [0]),
                (100, [0]),
                (104, [100]),
                (112, [100]),
                (116, [0]),
            ]
        )
        if moving
        else static(0)
    )
    body = [
        group(path([[108, 71], [122, 57]]), stroke(width=22)),
        group(*fuse_items, stroke(width=8)),
        flash,
        group(circle(82, 100, 100), stroke()),
        group(shape((55, 96), ((57, 83), (65, 74), (78, 72))), stroke(width=9)),
    ]
    pulse = [(0, 100), (72, 100), (84, 109), (96, 100), (108, 109), (122, 100)]
    return tgs(
        "bomb", [spark, *body], scale=pulse if moving else None, anchor=(82, 100)
    )


def cloth(phase):
    """Полотнище: древко неподвижно, волна бежит к свободному краю."""

    def y(base, x):
        return base + 11 * math.sin(phase - x / 30) * (x - 56) / 84

    xs = (82, 110, 142)
    data = {
        "v": [[56, 40], [142, y(42, 142)], [142, y(96, 142)], [56, 94]],
        "o": [
            [xs[0] - 56, y(26, 80) - 40],
            [0, 0],
            [110 - 142, y(112, 112) - y(96, 142)],
            [0, 0],
        ],
        "i": [
            [0, 0],
            [110 - 142, y(58, 112) - y(42, 142)],
            [0, 0],
            [82 - 56, y(80, 80) - 94],
        ],
        "c": True,
    }
    return data


def flag(moving):
    if moving:
        frames = [
            {
                "i": {"x": 0.66, "y": 0.66},
                "o": {"x": 0.33, "y": 0.33},
                "t": t * 12,
                "s": [cloth(t * math.tau / 8)],
            }
            for t in range(8)
        ]
        ks = {"a": 1, "k": [*frames, {"t": 96, "s": [cloth(0)]}]}
    else:
        ks = static(cloth(0))
    return tgs(
        "flag",
        [
            group(path([[56, 34], [56, 148]]), stroke()),
            group({"ty": "sh", "ks": ks}, stroke()),
            group(path([[38, 148], [76, 148]]), stroke()),
        ],
    )


def blast(moving):
    """Вспышка из точки: облако распахивается, осколки улетают наружу."""
    rays = [
        (-92, 68),
        (-72, 34),
        (-48, 56),
        (-24, 36),
        (2, 70),
        (26, 33),
        (46, 52),
        (70, 35),
        (98, 62),
        (122, 32),
        (148, 68),
        (170, 36),
        (194, 54),
        (214, 34),
        (232, 64),
        (250, 30),
    ]
    size = 0.77  # вокруг облака нужно место для осколков
    points = [
        [
            90 + size * r * math.cos(math.radians(a)),
            90 + size * r * math.sin(math.radians(a)),
        ]
        for a, r in rays
    ]
    shards = [
        path(
            [
                [90 + 63 * math.cos(a), 90 + 63 * math.sin(a)],
                [90 + 80 * math.cos(a), 90 + 80 * math.sin(a)],
            ]
        )
        for a in (math.radians(d) for d in (-68, -20, 24, 68, 112, 160, 204, 248))
    ]
    core = group(circle(90, 90, 24), fill())
    cloud = group(path(points, True), stroke(width=10))
    cut = []
    if moving:
        cut = [
            {
                "ty": "tm",
                "o": static(0),
                "m": 1,
                "s": keys(
                    [(0, [0]), (1, [0]), (22, [0]), (44, [100]), (90, [100]), (91, [0])]
                ),
                "e": keys(
                    [
                        (0, [100]),
                        (8, [0]),
                        (14, [0]),
                        (32, [100]),
                        (90, [100]),
                        (91, [0]),
                        (112, [100]),
                    ]
                ),
            }
        ]
        swell = keys(
            [
                (0, [100, 100]),
                (8, [20, 20]),
                (26, [118, 118]),
                (40, [94, 94]),
                (52, [100, 100]),
            ]
        )
        for part in (core, cloud):  # растёт только облако, осколки летят сами
            move = part["it"][-1]
            move["a"], move["p"], move["s"] = static([90, 90]), static([90, 90]), swell
    return tgs("blast", [core, cloud, group(*shards, *cut, stroke(width=9))])


CROWN = [[58, 114], [53, 66], [74, 84], [90, 56], [106, 84], [127, 66], [122, 114]]


def white(king):
    """Белая — заполненное кольцо; у дамки корона вырезана из сплошного круга."""
    if not king:
        return tgs("white", [group(circle(90, 90, 97), stroke(width=33))])
    cut = fill() | {"r": 2}  # чётно-нечётное правило: корона остаётся прозрачной
    return tgs("white", [group(circle(90, 90, 131), path(CROWN, True), cut)])


def black(king):
    """Чёрная — пустая; у дамки вместо внутреннего круга контур короны."""
    inner = group(path(CROWN, True), stroke(width=9)) if king else None
    core = inner or group(circle(90, 90, 50), stroke(width=9))
    return tgs("black", [core, group(circle(90, 90, 121), stroke(width=10))])


def digit(n):
    lines = {
        1: [shape((70, 62), (94, 40), (94, 140))],
        2: [
            shape(
                (62, 68),
                ((62, 50), (74, 40), (90, 40)),
                ((106, 40), (118, 51), (118, 66)),
                ((118, 78), (112, 86), (102, 96)),
                (62, 140),
                (120, 140),
            )
        ],
        3: [
            shape(
                (64, 52),
                ((70, 44), (79, 40), (90, 40)),
                ((105, 40), (116, 49), (116, 64)),
                ((116, 79), (104, 87), (88, 87)),
                ((106, 87), (119, 97), (119, 113)),
                ((119, 130), (106, 140), (89, 140)),
                ((77, 140), (68, 135), (62, 127)),
            )
        ],
        4: [shape((104, 140), (104, 40), (60, 112), (124, 112))],
        5: [
            shape(
                (112, 40),
                (70, 40),
                (66, 88),
                ((73, 82), (81, 79), (91, 79)),
                ((108, 79), (119, 92), (119, 109)),
                ((119, 127), (107, 140), (89, 140)),
                ((78, 140), (69, 136), (63, 129)),
            )
        ],
        6: [
            shape(
                (110, 44),
                ((104, 41), (99, 40), (93, 40)),
                ((73, 40), (63, 62), (63, 92)),
                ((63, 122), (73, 140), (91, 140)),
                ((107, 140), (118, 127), (118, 111)),
                ((118, 95), (107, 83), (92, 83)),
                ((78, 83), (66, 93), (64, 106)),
            )
        ],
        7: [shape((62, 40), (118, 40), (78, 140))],
        8: [
            shape(
                (90, 40),
                ((104, 40), (114, 49), (114, 63)),
                ((114, 77), (104, 87), (90, 87)),
                ((76, 87), (66, 77), (66, 63)),
                ((66, 49), (76, 40), (90, 40)),
            ),
            shape(
                (90, 87),
                ((107, 87), (119, 98), (119, 113)),
                ((119, 129), (107, 140), (90, 140)),
                ((73, 140), (61, 129), (61, 113)),
                ((61, 98), (73, 87), (90, 87)),
            ),
        ],
    }[n]
    return tgs(f"digit_{n}", [group(*lines, stroke(width=13))])


_MOVING = {
    "x_anim": (cross, "❌"), "o_anim": (nought, "⭕"), "bomb_anim": (bomb, "💣"),
    "ms_flag_anim": (flag, "🚩"), "blast_anim": (blast, "💥"),
}  # fmt: skip
_STILL = {
    "x_still": (cross, "❌"), "o_still": (nought, "⭕"), "bomb": (bomb, "💣"),
    "ms_flag": (flag, "🚩"), "blast": (blast, "💥"),
}  # fmt: skip

# имя в реестре → (TGS, запасной символ); порядок менять нельзя
ICONS = (
    {name: (draw(True), char) for name, (draw, char) in _MOVING.items()}
    | {name: (draw(False), char) for name, (draw, char) in _STILL.items()}
    | {
        "man_white": (white(False), "⚪"), "man_black": (black(False), "⚫"),
        "king_white": (white(True), "🤍"), "king_black": (black(True), "🖤"),
    }
    | {f"num{n}": (digit(n), f"{n}\ufe0f\u20e3") for n in range(1, 9)}
)  # fmt: skip

# крупнее и чуть жирнее, чтобы не теряться рядом со значками `tgmacicons` (≈130 из 180)
_ZOOM = {"x": 1.4, "o": 1.15, "ms_flag": 1.08, "num": 1.14}
_WEIGHT = 1.1


def _fit(data: bytes, zoom: float) -> bytes:
    lottie = json.loads(gzip.decompress(data))

    def widths(node):
        if isinstance(node, dict):
            if node.get("ty") == "st":
                node["w"]["k"] = round(node["w"]["k"] * _WEIGHT / zoom, 2)
            for value in node.values():
                widths(value)
        elif isinstance(node, list):
            for value in node:
                widths(value)

    for layer in lottie["layers"]:
        scale = layer["ks"]["s"]
        for frame in scale["k"] if scale["a"] else [{"s": scale["k"]}]:
            frame["s"][0] *= zoom
            frame["s"][1] *= zoom
        widths(layer["shapes"])
    return gzip.compress(json.dumps(lottie, separators=(",", ":")).encode(), mtime=0)


def _zoom(name: str) -> float:
    return next((z for prefix, z in _ZOOM.items() if name.startswith(prefix)), 1)


# у шашек толщины заданы точно
ICONS = {
    name: (
        data if name.startswith(("man_", "king_")) else _fit(data, _zoom(name)),
        char,
    )
    for name, (data, char) in ICONS.items()
}
ICONS["shield"] = (
    tgs(
        "shield",
        [
            group(path([[68, 90], [84, 106], [114, 74]]), stroke()),
            group(
                shape(
                    (90, 26),
                    ((106, 38), (122, 43), (140, 44)),
                    (140, 86),
                    ((140, 122), (118, 144), (90, 156)),
                    ((62, 144), (40, 122), (40, 86)),
                    (40, 44),
                    ((58, 43), (74, 38), (90, 26)),
                    closed=True,
                ),
                stroke(),
            ),
        ],
    ),
    "🛡",
)

"""Синтетические TGS для тестов подарков (настоящих стикеров без Telegram нет)."""

import gzip
import json


def _transform(rotation_end=360):
    return {
        "o": {"a": 0, "k": 100},
        "r": {
            "a": 1,
            "k": [
                {"t": 0, "s": [0], "e": [rotation_end]},
                {"t": 60, "s": [rotation_end]},
            ],
        },
        "p": {"a": 0, "k": [256, 256, 0]},
        "a": {"a": 0, "k": [0, 0, 0]},
        "s": {"a": 0, "k": [100, 100, 100]},
    }


def tgs(color=(0.9, 0.3, 0.2), frames=60, size=140) -> bytes:
    """Вращающийся скруглённый квадрат: 512x512, 60 кадров, 60 fps (1 секунда)."""
    layer = {
        "ty": 4,
        "ind": 1,
        "ip": 0,
        "op": frames,
        "st": 0,
        "ks": _transform(),
        "shapes": [
            {
                "ty": "gr",
                "it": [
                    {
                        "ty": "rc",
                        "p": {"a": 0, "k": [0, 0]},
                        "s": {"a": 0, "k": [size, size]},
                        "r": {"a": 0, "k": 30},
                    },
                    {
                        "ty": "fl",
                        "c": {"a": 0, "k": [*color, 1]},
                        "o": {"a": 0, "k": 100},
                    },
                    {
                        "ty": "tr",
                        "p": {"a": 0, "k": [0, 0]},
                        "a": {"a": 0, "k": [0, 0]},
                        "s": {"a": 0, "k": [100, 100]},
                        "r": {"a": 0, "k": 0},
                        "o": {"a": 0, "k": 100},
                    },
                ],
            }
        ],
    }
    doc = {
        "v": "5.5.2",
        "fr": 60,
        "ip": 0,
        "op": frames,
        "w": 512,
        "h": 512,
        "layers": [layer],
    }
    return gzip.compress(json.dumps(doc).encode())


def unique_payload(**over):
    """payload снимка `unique_gift` (как его сохраняет `_dump`), в духе «Surge Board #23264»."""
    gift = {
        "gift_id": "1",
        "base_name": "Surge Board",
        "name": "SurgeBoard-23264",
        "number": 23264,
        "model": {
            "name": "Drakkar",
            "rarity_per_mille": 30,
            "sticker": {
                "file_id": "model-f",
                "file_unique_id": "model-u",
                "is_animated": True,
            },
        },
        "symbol": {
            "name": "Spade",
            "rarity_per_mille": 10,
            "sticker": {
                "file_id": "symbol-f",
                "file_unique_id": "symbol-u",
                "is_animated": True,
            },
        },
        "backdrop": {
            "name": "Raspberry",
            "rarity_per_mille": 20,
            "colors": {
                "center_color": 0xD9768C,
                "edge_color": 0xA84A73,
                "symbol_color": 0x9A3F68,
                "text_color": 0xFFFFFF,
            },
        },
    }
    payload = {"gift": gift, "origin": "upgrade", **over}
    return payload


def regular_payload(text=None, **over):
    payload = {
        "gift": {
            "id": "5170145012310081615",
            "star_count": 50,
            "sticker": {
                "file_id": "gift-f",
                "file_unique_id": "gift-u",
                "is_animated": True,
            },
        },
        "convert_star_count": 25,
        "can_be_upgraded": True,
        "owned_gift_id": "abc",
    }
    if text:
        payload["text"] = text
    payload.update(over)
    return payload

import importlib
import pkgutil
import re

import app.platform.locales as platform_locales_pkg
import commands.locales as commands_locales_pkg
from app.features import FEATURES, feature_module
from app.platform.emoji import expand, premium

DEFAULT_LOCALE = "ru"
LANGUAGE_NAMES = {"ru": "Русский", "en": "English", "uk": "Українська"}
_LANG_ATTR = {"ru": "RU", "en": "EN", "uk": "UK"}


# подписи кнопок (иконку ставит middleware), тосты и тексты для мини-приложения
_PLAIN_KEYS = re.compile(
    r"(^|[._])(btn|button)([._]|$)|^cmdmeta\.|toast|^bc\.go\.|^menu\.(rk|fn\.group|ar)\."
)


def _prepare(key: str, value: str) -> str:
    value = expand(value)
    return value if _PLAIN_KEYS.search(key) else premium(value)


def _merge_all():
    merged = {"ru": {}, "en": {}, "uk": {}}
    packages = [platform_locales_pkg, commands_locales_pkg]
    packages += [m for m in (feature_module(n, "locales") for n in FEATURES) if m]
    for package in packages:
        for info in pkgutil.iter_modules(package.__path__):
            mod = importlib.import_module(f"{package.__name__}.{info.name}")
            for locale, attr in _LANG_ATTR.items():
                merged[locale].update(
                    {k: _prepare(k, v) for k, v in getattr(mod, attr, {}).items()}
                )
    return merged


LOCALES = _merge_all()


def t(key, locale=DEFAULT_LOCALE, **kwargs):
    strings = LOCALES.get(locale, LOCALES[DEFAULT_LOCALE])
    template = strings.get(key) or LOCALES[DEFAULT_LOCALE].get(key) or key

    if not kwargs:
        return template

    try:
        return template.format(**kwargs)
    except (KeyError, IndexError):
        return template

"""The language of KNXplain and its translation. The code holds English texts. A catalog per language maps an English
text to the
translated one (`de.json`), the same catalog serves the server and the interface (/i18n.js).

The default language is set at startup from knxplain.toml (`settings.ui_settings`), English without an entry.
A text without a catalog entry stays English. Placeholders are named (`{count}`), so translations can reorder them.
"""
from __future__ import annotations

import json
from contextlib import contextmanager
from contextvars import ContextVar
from functools import cache
from pathlib import Path

LANGUAGES = ("en", "de")
DEFAULT_LANGUAGE = "en"
LOCALES = {"en": "en-US", "de": "de-DE"}  # for date and number formats
_FOLDER = Path(__file__).parent
_CATALOGS: dict[str, dict[str, str]] = {}
_state = {"language": DEFAULT_LANGUAGE}
_language_override: ContextVar[str | None] = ContextVar("language_override", default=None)


@cache
def _read(code: str) -> dict[str, str]:
    path = _FOLDER / f"{code}.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def catalog(code: str) -> dict[str, str]:
    """English text -> text in `code`. English has none: its texts are the code itself."""
    if code == DEFAULT_LANGUAGE:
        return {}
    return _CATALOGS.get(code) or _read(code)


def set_language(code: str) -> None:
    if code not in LANGUAGES:
        raise ValueError(
            f"Unknown language {code!r}. Possible: {', '.join(LANGUAGES)}."
        )  # i18n-ok: server start only, the language comes from knxplain.toml
    _state["language"] = code


def language() -> str:
    return _language_override.get() or _state["language"]


@contextmanager
def using_language(code: str | None):
    token = _language_override.set(code if code in LANGUAGES else None)
    try:
        yield
    finally:
        _language_override.reset(token)


class Translated(str):
    """A text from t() that remembers its English source and values, so english() can rebuild it. str methods, f-strings
    and +
    return a plain str: such a text has lost its source."""

    def __new__(cls, text: str, source: str, values: dict[str, object]) -> Translated:
        made = super().__new__(cls, text)
        made.source, made.values = source, values
        return made

    def __getnewargs__(self) -> tuple[str, str, dict[str, object]]:
        return str(self), self.source, self.values


def t(text: str, **values: object) -> Translated:
    """`text` in the language of KNXplain, with the named placeholders filled in."""
    found = catalog(language()).get(text, text)
    return Translated(found.format(**values) if values else found, text, values)


def english(text: str) -> str:
    """The English text of a t() result, also for values that are t() results themselves. Any other text stays as it
    is."""
    if not isinstance(text, Translated):
        return text
    if not text.values:
        return text.source
    return text.source.format(
        **{name: english(value) if isinstance(value, str) else value for name, value in text.values.items()}
    )


def message(error: BaseException | str) -> str:
    """The text of `error`. A t() text keeps its source, where str(error) would lose it. A text stays as it is."""
    if isinstance(error, str):
        return error
    text = error.args[0] if len(error.args) == 1 else None
    return text if isinstance(text, str) else str(error)


def t_plural(one: str, many: str, count: int, **values: object) -> Translated:
    """The form for one or for many, by `count`; `{count}` is filled in too. Same rule for English and German."""
    return t(one if count == 1 else many, count=count, **values)

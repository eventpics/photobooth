"""The languages of the booth, and its texts in them.

The source is German and stands in the code, wrapped in tr(). Every other
language is one file in booth/languages, with the German text as the key. What
is missing there stays German.

    tr("Bild {n} von {total}", n=2, total=4)

A sentence is never put together from pieces: other languages want them in
another order. A table that is filled before the language is known marks its
texts with mark(), and whoever shows one of them puts it through tr() then.

What people typed themselves never goes through here. tests/test_languages.py
finds the texts nobody wrapped, and those nobody translated.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path

log = logging.getLogger(__name__)

SOURCE = "de"

#: What the booth speaks, each under the name it has for itself.
LANGUAGES = {"de": "Deutsch", "en": "English", "es": "Español", "fr": "Français",
             "it": "Italiano", "pt": "Português"}

FILES = Path(__file__).resolve().parent / "languages"

_language = SOURCE
_words: dict[str, str] = {}

#: Texts that were asked for and not found, for the tests.
missing: set[str] = set()


def current() -> str:
    return _language


def use(language: str) -> None:
    """Speak this language from now on. Reads a file: not on the interface's thread."""
    global _language, _words
    words: dict[str, str] = {}
    if language not in LANGUAGES:
        language = SOURCE
    if language != SOURCE:
        try:
            words = json.loads((FILES / f"{language}.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            log.exception("No texts for %s, staying with German", language)
            language = SOURCE
    _words, _language = words, language


def mark(text: str) -> str:
    """A text in a table. tests/test_languages.py looks for these as well."""
    return text


def tr(text: str, about: str = "", **values: object) -> str:
    """This text in the language of the booth, with the values put in.

    `about` is for a German word that is more than one word elsewhere: the
    file of a language may have an entry "text|about" as well.
    """
    if not text:
        return ""
    words = _words
    said = words.get(f"{text}|{about}") if about else None
    if said is None:
        said = words.get(text)
    if said is None:
        said = text
        if _language != SOURCE:
            missing.add(text)
    return said.format(**values) if values else said


def plural(n: int, one: str, more: str, **values: object) -> str:
    """`one` for a single thing, `more` for any other number of them.

    Some German words are the same for one and for many. Then the file of a
    language has "text|one" as well.
    """
    return tr(one, "one", n=n, **values) if n == 1 else tr(more, n=n, **values)


def decimal(number: object) -> str:
    """A number with the decimal mark of the language, "3,2" or "3.2"."""
    return str(number) if _language == "en" else str(number).replace(".", ",")

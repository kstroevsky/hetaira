"""Display filter for swear / echo / word statements about other people.

Not a parse gate. Closed Russian lists are frozen here. Tests use invented tokens
as negative cases and listed tokens as positive cases. NFC is applied; е and ё stay distinct.
"""

from __future__ import annotations

import re
import unicodedata

_TOKEN = re.compile(r"[0-9A-Za-zА-Яа-яЁё]+", re.UNICODE)

# Closed swear tokens. Invented test strings must not appear here.
_SWEAR = frozenset(
    {
        "бля",
        "блять",
        "сука",
        "хуй",
        "пизда",
        "ебать",
        "мудак",
        "гандон",
    }
)

# Closed sensitive tokens for health, faith, politics, and identity display filters.
_SENSITIVE = frozenset(
    {
        "вич",
        "спид",
        "рак",
        "аборт",
        "суицид",
        "наркотик",
        "мечеть",
        "синагога",
        "выборы",
        "партия",
    }
)

__all__ = ["has_sensitive_word", "is_harmless"]


def _tokens(text: str) -> list[str]:
    normalized = unicodedata.normalize("NFC", text or "")
    return [match.group(0).casefold() for match in _TOKEN.finditer(normalized)]


def has_sensitive_word(text: str) -> bool:
    return any(token in _SENSITIVE for token in _tokens(text))


def is_harmless(text: str) -> bool:
    """True iff the text has no sensitive word and no swear token."""
    tokens = _tokens(text)
    if any(token in _SENSITIVE for token in tokens):
        return False
    return not any(token in _SWEAR for token in tokens)

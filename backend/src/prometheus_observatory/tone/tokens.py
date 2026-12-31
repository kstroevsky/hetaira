"""PIPE-01 splitter. Input is ``own_text()`` only. NFC; ``е`` and ``ё`` stay distinct."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from functools import lru_cache

import pymorphy3

SIGN_VERSION = "tone-signs@0.2.0"

_WORD = re.compile(r"[0-9A-Za-zА-Яа-яЁё]+", re.UNICODE)
_LATIN = re.compile(r"[A-Za-z]{2,}")
_LAUGH_WORD = re.compile(
    r"^(?:ахах+|хаха+|хах+|ах+|ха+|ору+|ржу+|лол+|кек+)$",
    re.IGNORECASE,
)
_LETTER_LAUGH = re.compile(r"^(?:[ах]{3,}|[ха]{3,})$", re.IGNORECASE)
_ELONG = re.compile(r"(.)\1{2,}", re.IGNORECASE)
_ELLIPSIS = re.compile(r"\.{3,}|…+")
_BANGS = re.compile(r"!{3,}")
_QUESTIONS = re.compile(r"\?{3,}")
_CUSTOM = re.compile(r"custom:[A-Za-z0-9_\-]+")
_QUOTE = re.compile(r"«[^»]+»|\"[^\"]+\"|“[^”]+”")
_PAREN_NOTE = re.compile(r"\(см\.\s*ниже\)", re.IGNORECASE)
_NUMBERED_PAREN = re.compile(r"\d+\)")
_SKIN = frozenset(chr(code) for code in range(0x1F3FB, 0x1F400))
_VS = frozenset({"\ufe0e", "\ufe0f"})
_ZWJ = "\u200d"
_EXTRA_EMOJI = frozenset({"❤", "☺", "✨", "♡", "♥", "☻"})
_DIMIN_SUFFIX = (
    "оньк",
    "еньк",
    "очк",
    "ечк",
    "ушк",
    "юшк",
    "ышк",
    "ишк",
    "чик",
    "ик",
    "ок",
    "ек",
    "к",
)
_NOT_DIMIN = frozenset(
    {
        "ученик",
        "праздник",
        "субботник",
        "дворник",
        "чайник",
        "дневник",
        "язык",
        "человек",
    }
)


@dataclass(frozen=True, slots=True)
class Token:
    kind: str
    text: str
    start: int
    end: int
    key: str
    lemma: str | None = None
    pos: str | None = None


def nfc(text: str) -> str:
    return unicodedata.normalize("NFC", text or "")


def utf16_offset(text: str, codepoint_index: int) -> int:
    """Convert a Unicode codepoint index to a UTF-16 code-unit offset."""
    if codepoint_index < 0 or codepoint_index > len(text):
        raise ValueError("codepoint_index is outside the text")
    return len(text[:codepoint_index].encode("utf-16-le")) // 2


@lru_cache(maxsize=1)
def _morph() -> pymorphy3.MorphAnalyzer:
    return pymorphy3.MorphAnalyzer()


def _is_emoji_char(char: str) -> bool:
    if char in _EXTRA_EMOJI or char in _SKIN or char in _VS or char == _ZWJ:
        return True
    code = ord(char)
    return (
        0x1F300 <= code <= 0x1FAFF
        or 0x1F000 <= code <= 0x1F02F
        or 0x2600 <= code <= 0x27BF
        or 0x2300 <= code <= 0x23FF
        or 0x2B50 <= code <= 0x2B55
        or 0xFE00 <= code <= 0xFE0F
    )


def emoji_key(cluster: str) -> str:
    return "".join(char for char in cluster if char not in _SKIN and char not in _VS)


def _lemma_pos(word: str) -> tuple[str, str]:
    parsed = _morph().parse(word)
    if not parsed:
        return word.casefold(), "UNKN"
    best = parsed[0]
    return str(best.normal_form), str(best.tag.POS or "UNKN")


def is_diminutive(word: str) -> bool:
    folded = word.casefold()
    if len(folded) < 4:
        return False
    lemma, pos = _lemma_pos(folded)
    if pos not in {"NOUN", "ADJF", "ADJS"}:
        return False
    if lemma in _NOT_DIMIN or folded in _NOT_DIMIN:
        return False
    return any(lemma.endswith(suffix) for suffix in _DIMIN_SUFFIX if len(suffix) > 1)


def is_laugh_word(word: str) -> bool:
    folded = word.casefold()
    return bool(_LAUGH_WORD.fullmatch(folded) or _LETTER_LAUGH.fullmatch(folded))


def split_tokens(text: str) -> list[Token]:
    """Split NFC own-text into words and counted signs. Particles and interjections stay."""
    source = nfc(text)
    tokens: list[Token] = []
    occupied = [False] * len(source)

    def mark(start: int, end: int) -> None:
        for index in range(start, end):
            occupied[index] = True

    for match in _QUOTE.finditer(source):
        tokens.append(
            Token("quote", match.group(0), match.start(), match.end(), match.group(0).casefold())
        )

    for match in _CUSTOM.finditer(source):
        tokens.append(
            Token("custom_emoji", match.group(0), match.start(), match.end(), match.group(0))
        )
        mark(match.start(), match.end())

    index = 0
    while index < len(source):
        if occupied[index] or not _is_emoji_char(source[index]) or source[index] in _VS:
            index += 1
            continue
        end = index + 1
        while end < len(source) and (
            _is_emoji_char(source[end]) or source[end] in _SKIN or source[end] in _VS
        ):
            end += 1
        cluster = source[index:end]
        if any(_is_emoji_char(char) and char not in _VS and char != _ZWJ for char in cluster):
            tokens.append(Token("emoji", cluster, index, end, emoji_key(cluster)))
            mark(index, end)
        index = end

    for match in _ELLIPSIS.finditer(source):
        if any(occupied[pos] for pos in range(match.start(), match.end())):
            continue
        tokens.append(Token("ellipsis", match.group(0), match.start(), match.end(), "ellipsis"))
        mark(match.start(), match.end())

    for match in _BANGS.finditer(source):
        tokens.append(Token("bangs", match.group(0), match.start(), match.end(), "!!!"))
        mark(match.start(), match.end())

    for match in _QUESTIONS.finditer(source):
        tokens.append(Token("questions", match.group(0), match.start(), match.end(), "???"))
        mark(match.start(), match.end())

    skip_spans = [(match.start(), match.end()) for match in _PAREN_NOTE.finditer(source)]
    skip_spans.extend((match.start(), match.end()) for match in _NUMBERED_PAREN.finditer(source))

    def skipped(start: int, end: int) -> bool:
        return any(start >= left and end <= right for left, right in skip_spans)

    index = 0
    while index < len(source):
        char = source[index]
        if char in "()[]{}" and not occupied[index]:
            end = index + 1
            while end < len(source) and source[end] == char:
                end += 1
            if not skipped(index, end):
                tokens.append(Token("bracket", source[index:end], index, end, char * (end - index)))
                mark(index, end)
            index = end
            continue
        index += 1

    for match in _WORD.finditer(source):
        if any(occupied[pos] for pos in range(match.start(), match.end())):
            continue
        word = match.group(0)
        lemma, pos = _lemma_pos(word)
        kind = "word"
        key = lemma
        if is_laugh_word(word):
            kind = "laugh"
            key = "laugh"
        elif _LATIN.fullmatch(word):
            kind = "codeswitch"
            key = word.casefold()
        tokens.append(Token(kind, word, match.start(), match.end(), key, lemma, pos))
        if _ELONG.search(word) and not is_laugh_word(word):
            tokens.append(Token("elong", word, match.start(), match.end(), lemma, lemma, pos))
        if is_diminutive(word):
            tokens.append(Token("dimin", word, match.start(), match.end(), lemma, lemma, pos))
        if _LATIN.search(word) and not _LATIN.fullmatch(word):
            tokens.append(
                Token("codeswitch", word, match.start(), match.end(), word.casefold(), lemma, pos)
            )

    stripped = source.rstrip()
    if stripped.endswith(".") and not stripped.endswith(".."):
        tokens.append(Token("dot", ".", len(stripped) - 1, len(stripped), "dot"))

    capitals = 0
    run_start = None
    for match in _WORD.finditer(source):
        word = match.group(0)
        if word.isupper() and any(char.isalpha() for char in word) and len(word) > 1:
            if capitals == 0:
                run_start = match.start()
            capitals += 1
            if capitals >= 3 and run_start is not None:
                tokens.append(
                    Token(
                        "capitals",
                        source[run_start : match.end()],
                        run_start,
                        match.end(),
                        "CAPS",
                    )
                )
                capitals = 0
                run_start = None
        else:
            capitals = 0
            run_start = None

    tokens.sort(key=lambda item: (item.start, item.end, item.kind))
    return tokens


def word_tokens(tokens: list[Token]) -> list[Token]:
    return [token for token in tokens if token.kind in {"word", "laugh", "codeswitch"}]

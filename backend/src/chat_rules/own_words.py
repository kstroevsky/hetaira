"""Which part of a message its sender wrote: no forwards, quotes, bare links or code."""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from typing import Any

from .questions import URL

# A named link ("text_link") keeps its visible words, because the sender wrote them.
NOT_OWN = frozenset({"blockquote", "expandable_blockquote", "link", "url", "code", "pre"})
FENCE = re.compile(r"```.*?(?:```|\Z)", re.DOTALL)
INLINE_CODE = re.compile(r"`[^`\n]+`")
QUOTED_LINE = re.compile(r"^[ \t]*>.*$", re.MULTILINE)


def _cut(text: str, spans: Iterable[Any]) -> str:
    ranges: list[tuple[int, int]] = []
    for span in spans:
        if not isinstance(span, Mapping) or span.get("kind") not in NOT_OWN:
            continue
        start, end = span.get("start"), span.get("end")
        if type(start) is int and type(end) is int and 0 <= start < end <= len(text):
            ranges.append((start, end))
    for start, end in sorted(ranges, reverse=True):
        text = text[:start] + " " * (end - start) + text[end:]
    return text


def own_text(text: str, *, forwarded: bool = False, spans: Iterable[Any] | None = ()) -> str:
    """Return the sender's own words. ``spans`` are marks counted in characters of ``text``."""
    if forwarded:
        return ""
    own = _cut(text, spans or ())
    for pattern in (FENCE, INLINE_CODE, QUOTED_LINE, URL):
        own = pattern.sub(" ", own)
    if own == text:
        return text.strip()
    lines = (re.sub(r"[ \t]{2,}", " ", line).strip() for line in own.split("\n"))
    return "\n".join(line for line in lines if line)

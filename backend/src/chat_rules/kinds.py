"""Kinds of a message used when comparing people with themselves."""

from __future__ import annotations

import re

from .messages import ChatMessage
from .questions import URL, is_question

THANKS = re.compile(r"\b(спасибо|благодар\w*|спс|пасиб\w*)\b", re.IGNORECASE)


def message_kinds(message: ChatMessage, answered: ChatMessage | None) -> frozenset[str]:
    """A message can have several kinds. ``answered`` is the message it replies to, if known."""
    words = len(URL.sub(" ", message.text).split())
    to_other = answered is not None and answered.sender != message.sender
    to_question = to_other and is_question(answered.text, forwarded=answered.forwarded)
    flags = {
        "long": words >= 30,
        "medium": 8 <= words < 30,
        "asks_question": is_question(message.text, forwarded=message.forwarded),
        "answers_question": to_question,
        "other_reply": to_other and not to_question,
        "thanks": bool(THANKS.search(message.text)),
        "link": bool(URL.search(message.text)),
        "media_only": words == 0 and message.media is not None,
    }
    return frozenset(kind for kind, present in flags.items() if present)

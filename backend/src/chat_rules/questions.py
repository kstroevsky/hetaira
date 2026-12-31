"""Which messages count as questions, and what happened to each of them."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable
from datetime import datetime, timedelta

from .messages import ChatMessage, order_key

URL = re.compile(r"https?://\S+|www\.\S+|t\.me/\S+")
HELP = re.compile(
    r"\b(подскаж\w*|посовет\w*|кто[- ]?(нибудь|то)?\s+(знает|пробовал|сталкивал\w*|в курсе)"
    r"|не знаете|порекоменд\w*|помогите)\b",
    re.IGNORECASE,
)
HOUR = timedelta(minutes=60)


def is_question(text: str, *, forwarded: bool = False) -> bool:
    if forwarded:
        return False
    text = URL.sub(" ", unicodedata.normalize("NFC", text))
    return len(re.findall(r"\w+", text)) >= 3 and ("?" in text or bool(HELP.search(text)))


def question_state(
    question: ChatMessage,
    replies: Iterable[ChatMessage],
    next_hour: Iterable[ChatMessage],
    now: datetime,
) -> str:
    """``replies``: Replies to the question at any time. ``next_hour``: the 60 minutes after it."""
    if any(message.sender is not None and message.sender != question.sender for message in replies):
        return "answered"
    if any(message.sender is None for message in replies):
        return "answer_unknown"
    others = False
    window = (
        message
        for message in next_hour
        if question.at <= message.at <= question.at + HOUR and message.id != question.id
    )
    for message in sorted(window, key=order_key):
        if message.sender != question.sender:
            others = True
        elif others:
            return "maybe_answered"
    return "waiting" if now - question.at < HOUR else "open"

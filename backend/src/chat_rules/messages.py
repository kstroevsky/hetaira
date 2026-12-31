"""One message type and the order used by every shared rule."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True, slots=True)
class ChatMessage:
    id: str
    sender: str | None
    at: datetime
    text: str = ""
    reply_to: str | None = None
    topic: str | None = None
    forwarded: bool = False
    media: str | None = None


def order_key(message: ChatMessage) -> tuple[datetime, int, int, str]:
    """``(at, numeric id)``; ids that are not plain ASCII digits sort after, as text."""
    plain = message.id.isascii() and message.id.isdigit()
    return (message.at, 0 if plain else 1, int(message.id) if plain else 0, message.id)

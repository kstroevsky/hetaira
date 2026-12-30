"""People who wrote recently and might still answer a question."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime, timedelta

from .messages import ChatMessage, order_key


def suggest_helpers(
    asker: str | None,
    messages: Iterable[ChatMessage],
    excluded: frozenset[str],
    asked_at: datetime,
    limit: int = 3,
) -> list[str]:
    """People who wrote most recently before the question, but not in its last 30 minutes."""
    latest: dict[str, ChatMessage] = {}
    for message in messages:
        if (
            message.sender
            and asked_at - timedelta(days=14) <= message.at <= asked_at
            and (
                message.sender not in latest
                or order_key(message) > order_key(latest[message.sender])
            )
        ):
            latest[message.sender] = message
    found = [
        person
        for person, message in latest.items()
        if person != asker
        and person not in excluded
        and message.at < asked_at - timedelta(minutes=30)
    ]
    return sorted(found, key=lambda person: order_key(latest[person]), reverse=True)[:limit]

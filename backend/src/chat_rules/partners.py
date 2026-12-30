"""People the owner has not replied to lately."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from datetime import datetime, timedelta

from .messages import ChatMessage


def rank_new_partners(
    messages: Iterable[ChatMessage],
    *,
    me: frozenset[str],
    ignored: frozenset[str],
    now: datetime,
    limit: int = 3,
) -> list[str]:
    """``messages``: at least the last 28 days, with the answered messages if they are known."""
    rows = list(messages)
    author = {message.id: message.sender for message in rows}
    window = [
        message
        for message in rows
        if now - timedelta(days=28) <= message.at <= now and message.sender
    ]
    partners: dict[str, set[str]] = defaultdict(set)
    linked: set[str] = set()
    for message in window:
        other = author.get(message.reply_to) if message.reply_to else None
        if other is None or other == message.sender:
            continue
        sender = message.sender
        assert sender is not None
        partners[sender].add(other)
        if sender in me:
            linked.add(other)
        if other in me:
            linked.add(sender)
    recent = {message.sender for message in window if message.at >= now - timedelta(days=14)}
    found = {person for person in recent if person} - me - ignored - linked
    if len(found) < 6:
        return []
    return sorted(found, key=lambda person: (-len(partners[person]), person))[:limit]

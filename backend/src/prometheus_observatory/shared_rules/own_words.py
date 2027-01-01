"""Own-words facade plus activity-day helpers. ``own_text`` is the live chat_rules body."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta

from chat_rules.own_words import own_text

__all__ = ["activity_day", "own_text", "quietest_hour"]


def _as_utc(moment: datetime) -> datetime:
    if moment.tzinfo is None:
        return moment.replace(tzinfo=UTC)
    return moment.astimezone(UTC)


def quietest_hour(hour_counts: Sequence[int]) -> int:
    """Return the UTC hour 0..23 with the fewest resolved-sender messages.

    ``hour_counts`` has length 24. Ties take the smallest hour index.
    Empty or all-zero counts return 0.
    """
    if len(hour_counts) != 24 or not any(hour_counts):
        return 0
    quietest = 0
    for hour, count in enumerate(hour_counts):
        if count < hour_counts[quietest]:
            quietest = hour
    return quietest


def activity_day(moment: datetime, h0: int) -> int:
    """Return the activity-day ordinal after shifting UTC time back by ``h0`` hours."""
    shifted = _as_utc(moment) - timedelta(hours=h0)
    return shifted.date().toordinal()

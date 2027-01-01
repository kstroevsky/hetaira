"""Shared person-rule helpers. Invented tokens only."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone

from chat_rules.talks import Talk as LiveTalk
from chat_rules.talks import group_talks as live_group_talks
from prometheus_observatory.person_rules.days import (
    OFTEN_FLOOR,
    RARE_FLOOR,
    USUAL_FLOOR,
    day_floor,
    permute_days,
    reliability,
)
from prometheus_observatory.person_rules.harmless import has_sensitive_word, is_harmless
from prometheus_observatory.shared_rules.own_words import activity_day, quietest_hour
from prometheus_observatory.shared_rules.talks import Talk, group_talks


def test_quietest_hour_ties_take_the_smallest_index() -> None:
    counts = [3] * 24
    counts[4] = 1
    counts[9] = 1
    assert quietest_hour(counts) == 4
    assert quietest_hour([0] * 24) == 0
    assert quietest_hour([]) == 0


def test_activity_day_uses_utc_and_the_quietest_hour() -> None:
    moment = datetime(2026, 1, 5, 2, 0, tzinfo=UTC)
    assert activity_day(moment, 0) == moment.date().toordinal()
    assert activity_day(moment, 3) == (moment.date() - timedelta(days=1)).toordinal()
    naive = datetime(2026, 1, 5, 2, 0)
    assert activity_day(naive, 3) == activity_day(moment, 3)
    plus_three = datetime(2026, 1, 5, 5, 0, tzinfo=timezone(timedelta(hours=3)))
    assert activity_day(plus_three, 3) == activity_day(moment, 3)


def test_talks_facade_is_the_live_grouper() -> None:
    assert group_talks is live_group_talks
    assert Talk is LiveTalk


def test_day_floors_and_reliability_gate() -> None:
    assert day_floor(0.25) == OFTEN_FLOOR
    assert day_floor(0.05) == USUAL_FLOOR
    assert day_floor(0.049) == RARE_FLOOR
    assert reliability(0, 0.5) == 0.0
    assert reliability(20, 0.2) == (20 * 0.2) / (1 + 19 * 0.2)


def test_permute_days_is_deterministic_and_seed_bound() -> None:
    days = [1, 2, 3, 4, 5, 6]
    seed = b"\x01" * 32
    first = permute_days(days, seed)
    assert first == permute_days(days, seed)
    assert sorted(first) == days
    assert permute_days(days, b"\x02" * 32) != first


def test_harmless_filter_uses_closed_lists_and_invented_tokens() -> None:
    assert is_harmless("обычные слова xyzzy-token")
    assert not is_harmless("слово сука рядом")
    assert has_sensitive_word("тема вич")
    assert not has_sensitive_word("тема вичтокен")
    assert is_harmless("всё ещё спокойно")
    assert not is_harmless("всё ещё спид")

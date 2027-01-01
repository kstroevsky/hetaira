"""Measurement gates M-3..M-10 for participant profiles."""

from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import numpy as np

from ..person_rules.days import day_floor, reliability

RULES_VERSION = "profile-f1-v1"

KIND_QUESTION = 1 << 0
KIND_REPLY = 1 << 1
KIND_THANKS = 1 << 2
KIND_LINK = 1 << 3
KIND_FORWARDED = 1 << 4
KIND_QUOTE = 1 << 5
KIND_CODE = 1 << 6
KIND_STARTED_TALK = 1 << 7
KIND_STORY = 1 << 8

STATES = frozenset({"shown", "little_data", "unstable", "no_group", "off"})
RELIABILITY_GATE = 0.70
NARROW_HALF_WIDTH = 0.10
NARROW_RATIO = 2.5
ICC_MIN_DAYS = 10
GROUP_MIN = 10
BOOTSTRAP_90 = 1000
BOOTSTRAP_99 = 2000

DayPair = tuple[float, float]


def _as_utc(moment: datetime) -> datetime:
    if moment.tzinfo is None:
        return moment.replace(tzinfo=UTC)
    return moment.astimezone(UTC)


def seed_bytes(run_id: str, person_id: str, measure: str) -> bytes:
    material = f"{run_id}\n{person_id}\n{measure}".encode()
    return hashlib.sha256(material).digest()


def _rng(seed: bytes) -> np.random.Generator:
    return np.random.Generator(np.random.PCG64(int.from_bytes(seed[:8], "big")))


def as_day_pairs(day_values: Sequence[float] | Sequence[DayPair]) -> tuple[np.ndarray, np.ndarray]:
    """Accept pooled (k, n) pairs or unit-denominator daily values."""
    ks: list[float] = []
    ns: list[float] = []
    for item in day_values:
        if isinstance(item, (tuple, list)) and len(item) == 2:
            ks.append(float(item[0]))
            ns.append(float(item[1]))
        else:
            ks.append(float(item))  # type: ignore[arg-type]
            ns.append(1.0)
    return np.asarray(ks, dtype=float), np.asarray(ns, dtype=float)


def pooled_ratio(ks: np.ndarray, ns: np.ndarray) -> float | None:
    total_n = float(np.sum(ns))
    if total_n <= 0.0:
        return None
    return float(np.sum(ks) / total_n)


def day_bootstrap_interval(
    day_values: Sequence[float] | Sequence[DayPair],
    *,
    seed: bytes,
    draws: int,
    middle: float,
) -> tuple[float | None, float | None, float | None]:
    """Resample activity days. Point and draws use pooled Σk / Σn. ``middle`` is 0.90 or 0.99."""
    ks, ns = as_day_pairs(day_values)
    if ks.size == 0:
        return None, None, None
    point = pooled_ratio(ks, ns)
    if point is None:
        return None, None, None
    if ks.size == 1:
        return point, point, point
    rng = _rng(seed)
    samples = np.empty(draws, dtype=float)
    n = ks.size
    for index in range(draws):
        picked = rng.integers(0, n, size=n)
        drawn = pooled_ratio(ks[picked], ns[picked])
        samples[index] = point if drawn is None else drawn
    tail = (1.0 - middle) / 2.0
    low = float(np.quantile(samples, tail, method="linear"))
    high = float(np.quantile(samples, 1.0 - tail, method="linear"))
    return point, low, high


def daily_rates(day_values: Sequence[float] | Sequence[DayPair]) -> list[float]:
    ks, ns = as_day_pairs(day_values)
    rates: list[float] = []
    for k, n in zip(ks, ns, strict=True):
        if n <= 0.0:
            continue
        rates.append(float(k / n))
    return rates


def chat_level_icc(person_day_values: Mapping[str, Sequence[float]]) -> float:
    """One-way random-effects ICC(1) of day-level values across people with >=10 days."""
    groups = [
        np.asarray(list(values), dtype=float)
        for values in person_day_values.values()
        if len(values) >= ICC_MIN_DAYS
    ]
    if len(groups) < 2:
        return 0.0
    sizes = np.asarray([group.size for group in groups], dtype=float)
    total_n = float(np.sum(sizes))
    people = float(len(groups))
    if total_n <= people:
        return 0.0
    grand = float(sum(float(np.sum(group)) for group in groups) / total_n)
    ss_between = float(
        sum(group.size * (float(np.mean(group)) - grand) ** 2 for group in groups)
    )
    ss_within = float(sum(float(np.sum((group - np.mean(group)) ** 2)) for group in groups))
    df_between = people - 1.0
    df_within = total_n - people
    ms_between = ss_between / df_between
    ms_within = ss_within / df_within if df_within > 0.0 else 0.0
    k0 = (total_n - float(np.sum(sizes**2)) / total_n) / df_between
    denom = ms_between + (k0 - 1.0) * ms_within
    if denom <= 0.0:
        return 0.0
    icc = (ms_between - ms_within) / denom
    if not np.isfinite(icc):
        return 0.0
    return max(0.0, min(0.999999, float(icc)))


def lag1_rho(day_values: Sequence[float]) -> float:
    """Kept for callers that still inspect within-person lag-1; M-4 uses chat ICC."""
    values = np.asarray(list(day_values), dtype=float)
    if values.size < 3:
        return 0.0
    left = values[:-1]
    right = values[1:]
    if float(np.std(left)) == 0.0 or float(np.std(right)) == 0.0:
        return 1.0 if np.allclose(left, right) else 0.0
    corr = float(np.corrcoef(left, right)[0, 1])
    if not np.isfinite(corr):
        return 0.0
    return max(0.0, min(0.999999, corr))


def range_is_narrow(low: float | None, high: float | None, value: float | None) -> bool:
    if low is None or high is None or value is None:
        return False
    half_width = (high - low) / 2.0
    if low > 0.0 and high > NARROW_RATIO * low:
        return False
    if 0.0 <= value <= 1.0 and low >= 0.0:
        return half_width <= NARROW_HALF_WIDTH
    scale = max(abs(value), 1.0)
    return half_width <= max(1.0, 0.25 * scale)


@dataclass(frozen=True, slots=True)
class GateResult:
    value: float | None
    low: float | None
    high: float | None
    low_99: float | None
    high_99: float | None
    days: int
    reliability: float
    floor: int
    share: float
    gate1: bool
    gate2: bool
    state: str


def evaluate_day_series(
    day_values: Sequence[float] | Sequence[DayPair],
    *,
    run_id: str,
    person_id: str,
    measure: str,
    share: float,
    extra_floor: int = 0,
    force_off: bool = False,
    floor_override: int | None = None,
    rho1: float = 0.0,
) -> GateResult:
    days = len(day_values)
    floor = floor_override if floor_override is not None else max(day_floor(share), extra_floor)
    seed = seed_bytes(run_id, person_id, measure)
    value, low, high = day_bootstrap_interval(
        day_values, seed=seed, draws=BOOTSTRAP_90, middle=0.90
    )
    _, low_99, high_99 = day_bootstrap_interval(
        day_values, seed=seed + b"|99", draws=BOOTSTRAP_99, middle=0.99
    )
    rel = reliability(days, max(0.0, min(0.999999, rho1)))
    gate1 = days >= floor and range_is_narrow(low, high, value)
    gate2 = rel >= RELIABILITY_GATE
    if force_off:
        state = "off"
    elif days < floor:
        state = "little_data"
    elif not gate1:
        state = "unstable"
    else:
        state = "shown"
    return GateResult(
        value=value,
        low=low,
        high=high,
        low_99=low_99,
        high_99=high_99,
        days=days,
        reliability=rel,
        floor=floor,
        share=share,
        gate1=gate1,
        gate2=gate2,
        state=state,
    )


@dataclass(frozen=True, slots=True)
class PersonActivity:
    participant_id: str
    messages: int
    months: frozenset[str]


def comparison_group(
    target: PersonActivity,
    others: Sequence[PersonActivity],
) -> tuple[tuple[str, ...], str]:
    """M-5. Returns (member ids, band) where band is primary, fallback, or no_group."""

    def _eligible(low: float, high: float) -> list[str]:
        chosen: list[str] = []
        target_months = target.months
        half = max(1, (len(target_months) + 1) // 2) if target_months else 1
        for person in others:
            if person.participant_id == target.participant_id:
                continue
            if target.messages <= 0:
                continue
            ratio = person.messages / target.messages
            if ratio < low or ratio > high:
                continue
            overlap = len(person.months & target_months)
            if target_months and overlap < half:
                continue
            chosen.append(person.participant_id)
        chosen.sort()
        return chosen

    primary = _eligible(0.5, 2.0)
    if len(primary) >= GROUP_MIN:
        return tuple(primary), "primary"
    fallback = _eligible(0.33, 3.0)
    if len(fallback) >= GROUP_MIN:
        return tuple(fallback), "fallback"
    return tuple(fallback), "no_group"


def quartile_summary(values: Sequence[float]) -> tuple[float, float, float] | None:
    if not values:
        return None
    arr = np.asarray(list(values), dtype=float)
    q1 = float(np.quantile(arr, 0.25, method="linear"))
    median = float(np.quantile(arr, 0.50, method="linear"))
    q3 = float(np.quantile(arr, 0.75, method="linear"))
    return median, q1, q3


def differs_from_group(
    *,
    gate2: bool,
    low_99: float | None,
    high_99: float | None,
    value: float | None,
    group_median: float | None,
    group_q1: float | None,
    group_q3: float | None,
) -> bool:
    """M-6. Whole 99% CI outside Q1..Q3 and at least 1.5× median ratio."""
    if not gate2 or value is None or low_99 is None or high_99 is None:
        return False
    if group_median is None or group_q1 is None or group_q3 is None:
        return False
    above = low_99 > group_q3
    below = high_99 < group_q1
    if not above and not below:
        return False
    if group_median == 0.0:
        return above and value > 0.0
    if above:
        return value >= 1.5 * group_median
    return value * 1.5 <= group_median


def benjamini_hochberg(p_values: Sequence[float], fdr: float = 0.10) -> list[bool]:
    """M-7. Return a reject mask aligned with ``p_values``."""
    n = len(p_values)
    if n == 0:
        return []
    order = sorted(range(n), key=lambda i: (p_values[i], i))
    cutoff = -1
    for rank, index in enumerate(order, start=1):
        if p_values[index] <= fdr * rank / n:
            cutoff = rank
    rejected = [False] * n
    if cutoff < 0:
        return rejected
    for rank, index in enumerate(order, start=1):
        if rank <= cutoff:
            rejected[index] = True
    return rejected


@dataclass(frozen=True, slots=True)
class EvidenceRef:
    message_id: str
    revision_id: str
    day: int
    sent_at: datetime
    fits: bool
    length: int = 0
    situation: str = ""


def _median_length(refs: Sequence[EvidenceRef]) -> float:
    lengths = sorted(item.length for item in refs)
    if not lengths:
        return 0.0
    mid = len(lengths) // 2
    if len(lengths) % 2:
        return float(lengths[mid])
    return (lengths[mid - 1] + lengths[mid]) / 2.0


def select_counterexamples(
    refs: Sequence[EvidenceRef],
) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    """M-8. Three usual-length fitting messages from three days plus 1–2 same-situation misses."""
    fitting = [item for item in refs if item.fits]
    against = [item for item in refs if not item.fits]
    usual = _median_length(fitting)
    fitting_sorted = sorted(
        fitting,
        key=lambda item: (
            abs(item.length - usual),
            item.day,
            _as_utc(item.sent_at),
            item.message_id,
        ),
    )
    evidence: list[dict[str, str]] = []
    chosen_fitting: list[EvidenceRef] = []
    seen_days: set[int] = set()
    for item in fitting_sorted:
        if item.day in seen_days:
            continue
        evidence.append({"message_id": item.message_id, "revision_id": item.revision_id})
        chosen_fitting.append(item)
        seen_days.add(item.day)
        if len(evidence) == 3:
            break
    situations = [item.situation for item in chosen_fitting if item.situation]
    dominant = ""
    if situations:
        counts: dict[str, int] = {}
        for situation in situations:
            counts[situation] = counts.get(situation, 0) + 1
        dominant = sorted(counts.items(), key=lambda pair: (-pair[1], pair[0]))[0][0]
    against_sorted = sorted(
        against,
        key=lambda item: (
            0 if dominant and item.situation == dominant else 1,
            abs(item.length - usual),
            item.day,
            _as_utc(item.sent_at),
            item.message_id,
        ),
    )
    counter: list[dict[str, str]] = []
    seen_counter_days: set[int] = set()
    for item in against_sorted:
        if item.day in seen_counter_days and len(counter) >= 1:
            continue
        counter.append({"message_id": item.message_id, "revision_id": item.revision_id})
        seen_counter_days.add(item.day)
        if len(counter) == 2:
            break
    return evidence, counter


def default_person_measures(
    measures_by_person: Mapping[str, Sequence[Mapping[str, Any]]],
    requested_ids: Sequence[str],
) -> list[Mapping[str, Any]]:
    """M-10. Default reads never sort people and never return more than two."""
    unique: list[str] = []
    for person_id in requested_ids:
        if person_id not in unique:
            unique.append(person_id)
    if len(unique) > 2:
        raise ValueError("default_routes_return_at_most_two_people")
    payload: list[Mapping[str, Any]] = []
    for person_id in unique:
        payload.extend(measures_by_person.get(person_id, ()))
    return payload

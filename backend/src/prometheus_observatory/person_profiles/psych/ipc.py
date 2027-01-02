"""Interpersonal Circumplex person axes, wedges, and pair complementarity."""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass
from typing import Any

import numpy as np
from sqlalchemy import delete
from sqlalchemy.orm import Session

from ...models import PsychIpcPair, PsychIpcPerson, new_id, now_utc
from ..gate import BOOTSTRAP_90, seed_bytes
from .observables import CodedTurn, SnapshotCoding

OCTANTS = ("PA", "BC", "DE", "FG", "HI", "JK", "LM", "NO")
IPC_POP_MIN = 8
IPC_DAY_FLOOR = 20
PAIR_DAY_FLOOR = 30
AGENCY_POS = ("initiates", "directs", "disagrees_with_reason")
AGENCY_NEG = ("asks_permission", "yields")
COMMUNION_POS = ("thanks", "repairs", "answers_help")
COMMUNION_NEG = ("ignores_direct_address", "targeted_ridicule")
_ADDITIVE_FLAG_KEYS = (
    "initiates",
    "directs",
    "disagrees_with_reason",
    "asks_permission",
    "yields",
    "thanks",
    "repairs",
    "targeted_ridicule",
)
_RATE_KEYS = AGENCY_POS + AGENCY_NEG + COMMUNION_POS + COMMUNION_NEG


def _wrap_pi(angle: float) -> float:
    return (angle + math.pi) % (2.0 * math.pi) - math.pi


def _replies_to(coding: SnapshotCoding) -> dict[str, list[CodedTurn]]:
    by_external = {(turn.conversation_id, turn.external_id): turn for turn in coding.turns}
    found: dict[str, list[CodedTurn]] = defaultdict(list)
    for turn in coding.turns:
        if not turn.reply_to_external_id:
            continue
        parent = by_external.get((turn.conversation_id, turn.reply_to_external_id))
        if parent is not None:
            found[parent.message_id].append(turn)
    return found


def _ignore_rate(
    coding: SnapshotCoding,
    person_id: str,
    *,
    partner_id: str | None = None,
    replies: dict[str, list[CodedTurn]] | None = None,
) -> float | None:
    by_external = {(turn.conversation_id, turn.external_id): turn for turn in coding.turns}
    reply_index = replies if replies is not None else _replies_to(coding)
    addressed = 0
    ignored = 0
    for turn in coding.turns:
        if turn.participant_id == person_id:
            continue
        if partner_id is not None and turn.participant_id != partner_id:
            continue
        parent = None
        if turn.reply_to_external_id:
            parent = by_external.get((turn.conversation_id, turn.reply_to_external_id))
        if parent is None or parent.participant_id != person_id:
            continue
        addressed += 1
        answered = any(
            reply.participant_id == person_id for reply in reply_index.get(turn.message_id, [])
        )
        if not answered:
            ignored += 1
    if addressed == 0:
        return None
    return ignored / addressed


def _turn_flags(turn: CodedTurn, parent: CodedTurn | None) -> dict[str, int]:
    flags = {
        "initiates": 1 if turn.reply_to_external_id is None else 0,
        "directs": 1 if "direct" in turn.acts else 0,
        "disagrees_with_reason": 1
        if "cold_reply" in turn.acts and turn.word_count >= 8
        else 0,
        "asks_permission": 1 if "hedge" in turn.acts and turn.is_question else 0,
        "yields": 1 if "withdraw" in turn.acts else 0,
        "thanks": 1 if "thanks" in turn.acts else 0,
        "repairs": 1 if "repair" in turn.acts else 0,
        "answers_help": 1
        if parent is not None and "help_question" in parent.acts
        else 0,
        "targeted_ridicule": 1 if "humour_aggressive" in turn.acts else 0,
    }
    return flags


def _rates_from_turns(
    coding: SnapshotCoding,
    person_id: str,
    turns: list[CodedTurn],
    *,
    partner_id: str | None = None,
    replies: dict[str, list[CodedTurn]] | None = None,
) -> dict[str, float | None]:
    by_external = {(turn.conversation_id, turn.external_id): turn for turn in coding.turns}
    totals = {key: 0.0 for key in AGENCY_POS + AGENCY_NEG + COMMUNION_POS + COMMUNION_NEG}
    n = max(len(turns), 1)
    for turn in turns:
        parent = None
        if turn.reply_to_external_id:
            parent = by_external.get((turn.conversation_id, turn.reply_to_external_id))
        flags = _turn_flags(turn, parent)
        for key, value in flags.items():
            totals[key] += value
    rates: dict[str, float | None] = {
        key: totals[key] / n for key in totals if key != "ignores_direct_address"
    }
    rates["ignores_direct_address"] = _ignore_rate(
        coding, person_id, partner_id=partner_id, replies=replies
    )
    rates["days"] = float(len({turn.day for turn in turns}))
    rates["messages"] = float(len(turns))
    return rates


def _all_ignore_rates(
    coding: SnapshotCoding,
    *,
    replies: dict[str, list[CodedTurn]] | None = None,
    by_external: dict[tuple[str, str], CodedTurn] | None = None,
) -> dict[str, float | None]:
    reply_index = replies if replies is not None else _replies_to(coding)
    parents = (
        by_external
        if by_external is not None
        else {(turn.conversation_id, turn.external_id): turn for turn in coding.turns}
    )
    addressed = {pid: 0 for pid in coding.by_person}
    ignored = {pid: 0 for pid in coding.by_person}
    for turn in coding.turns:
        parent = None
        if turn.reply_to_external_id:
            parent = parents.get((turn.conversation_id, turn.reply_to_external_id))
        if parent is None:
            continue
        addressee = parent.participant_id
        if turn.participant_id == addressee or addressee not in addressed:
            continue
        addressed[addressee] += 1
        answered = any(
            reply.participant_id == addressee for reply in reply_index.get(turn.message_id, [])
        )
        if not answered:
            ignored[addressee] += 1
    return {
        pid: None if addressed[pid] == 0 else ignored[pid] / addressed[pid]
        for pid in addressed
    }


def _person_raw(coding: SnapshotCoding) -> dict[str, dict[str, float | None]]:
    replies = _replies_to(coding)
    by_external = {(turn.conversation_id, turn.external_id): turn for turn in coding.turns}
    ignore = _all_ignore_rates(coding, replies=replies, by_external=by_external)
    raw: dict[str, dict[str, float | None]] = {}
    for person_id, turns in coding.by_person.items():
        totals = {key: 0.0 for key in AGENCY_POS + AGENCY_NEG + COMMUNION_POS + COMMUNION_NEG}
        n = max(len(turns), 1)
        for turn in turns:
            parent = None
            if turn.reply_to_external_id:
                parent = by_external.get((turn.conversation_id, turn.reply_to_external_id))
            flags = _turn_flags(turn, parent)
            for key, value in flags.items():
                totals[key] += value
        rates: dict[str, float | None] = {
            key: totals[key] / n for key in totals if key != "ignores_direct_address"
        }
        rates["ignores_direct_address"] = ignore.get(person_id)
        rates["days"] = float(len({turn.day for turn in turns}))
        rates["messages"] = float(len(turns))
        raw[person_id] = rates
    return raw


def _z_scalar(value: float, series: dict[str, float], population: list[str]) -> float:
    sample = [series[pid] for pid in population if pid in series]
    if len(sample) < IPC_POP_MIN:
        return 0.0
    arr = np.asarray(sample, dtype=float)
    var = float(np.var(arr, ddof=1)) if arr.size > 1 else 0.0
    if var <= 0.0:
        return 0.0
    mean = float(np.mean(arr))
    return (value - mean) / math.sqrt(var)


def _rate_value(blob: dict[str, float | None], key: str) -> float:
    value = blob.get(key)
    return 0.0 if value is None else float(value)


def _axes_from_rates(
    rates: dict[str, float | None],
    raw: dict[str, dict[str, float | None]],
    population: list[str],
) -> tuple[float, float]:
    agency = 0.0
    communion = 0.0
    for key in AGENCY_POS:
        series = {pid: _rate_value(raw[pid], key) for pid in raw}
        agency += _z_scalar(_rate_value(rates, key), series, population)
    for key in AGENCY_NEG:
        series = {pid: _rate_value(raw[pid], key) for pid in raw}
        agency -= _z_scalar(_rate_value(rates, key), series, population)
    for key in COMMUNION_POS:
        series = {pid: _rate_value(raw[pid], key) for pid in raw}
        communion += _z_scalar(_rate_value(rates, key), series, population)
    for key in COMMUNION_NEG:
        if key == "ignores_direct_address":
            value = rates.get(key)
            if value is None:
                continue
            series = {
                pid: float(raw[pid][key])
                for pid in raw
                if raw[pid].get(key) is not None
            }
            if not series:
                continue
            communion -= _z_scalar(float(value), series, population)
            continue
        series = {pid: _rate_value(raw[pid], key) for pid in raw}
        communion -= _z_scalar(_rate_value(rates, key), series, population)
    return agency, communion


def _axes(
    raw: dict[str, dict[str, float | None]], person_id: str, population: list[str]
) -> tuple[float, float]:
    return _axes_from_rates(raw[person_id], raw, population)


def octant_of(theta: float) -> str:
    wrapped = theta % (2 * math.pi)
    index = int(((wrapped + math.pi / 8) % (2 * math.pi)) / (math.pi / 4)) % 8
    return OCTANTS[index]


def wedge_octants(theta_low: float, theta_high: float) -> list[str]:
    start = theta_low % (2 * math.pi)
    end = theta_high % (2 * math.pi)
    span = (end - start) % (2 * math.pi)
    if span <= 1e-12:
        return [octant_of(theta_low)]
    if span >= 2 * math.pi - 1e-9:
        return list(OCTANTS)
    found: list[str] = []
    steps = max(8, int(span / (math.pi / 16)) + 1)
    for i in range(steps + 1):
        theta = start + (span * i / steps)
        name = octant_of(theta)
        if name not in found:
            found.append(name)
    return found


def circular_mean(samples: np.ndarray) -> float:
    if samples.size == 0:
        return 0.0
    return math.atan2(float(np.mean(np.sin(samples))), float(np.mean(np.cos(samples))))


def circular_wedge(samples: np.ndarray, center: float) -> tuple[float, float]:
    if samples.size == 0:
        return center, center
    deviations = np.asarray([_wrap_pi(float(sample) - center) for sample in samples], dtype=float)
    low_dev = float(np.quantile(deviations, 0.05, method="linear"))
    high_dev = float(np.quantile(deviations, 0.95, method="linear"))
    return _wrap_pi(center + low_dev), _wrap_pi(center + high_dev)


def ipc_population(raw: dict[str, dict[str, float | None]]) -> list[str]:
    return sorted(
        pid for pid, blob in raw.items() if float(blob["days"] or 0.0) >= IPC_DAY_FLOOR
    )


def coding_with_resampled_person(
    coding: SnapshotCoding, person_id: str, fake_turns: list[CodedTurn]
) -> SnapshotCoding:
    """Rebuild snapshot turns so this person's resampled days drive ignore-rate."""
    kept = tuple(turn for turn in coding.turns if turn.participant_id != person_id)
    return SnapshotCoding(
        corpus_id=coding.corpus_id,
        snapshot_id=coding.snapshot_id,
        h0=coding.h0,
        turns=kept + tuple(fake_turns),
        unresolved=coding.unresolved,
        by_person={**coding.by_person, person_id: fake_turns},
        first_day=coding.first_day,
    )


@dataclass(frozen=True, slots=True)
class _HelpAnswerRow:
    speaker: str
    child_day: int
    parent_speaker: str | None
    parent_day: int | None
    parent_is_help: bool


@dataclass(frozen=True, slots=True)
class _IgnoreEvent:
    addressee: str
    addresser: str
    parent_day: int
    addresser_day: int
    reply_days: frozenset[int]


@dataclass(slots=True)
class _IpcBootstrapStats:
    people: tuple[str, ...]
    n_by_person_day: dict[str, dict[int, int]]
    flags_by_person_day: dict[str, dict[int, dict[str, int]]]
    n_by_person: dict[str, int]
    flags_by_person: dict[str, dict[str, int]]
    answers_help_by_person: dict[str, int]
    help_rows_by_speaker: dict[str, list[_HelpAnswerRow]]
    help_rows_by_parent: dict[str, list[_HelpAnswerRow]]
    ignore_by_addressee: dict[str, list[_IgnoreEvent]]


def _parent_present_on_draw(
    parent_speaker: str | None,
    parent_day: int | None,
    resampled_person: str,
    presence: set[int],
) -> bool:
    if parent_speaker is None:
        return False
    if parent_speaker == resampled_person:
        return parent_day in presence
    return True


def _ipc_bootstrap_stats(coding: SnapshotCoding) -> _IpcBootstrapStats:
    by_external = {(turn.conversation_id, turn.external_id): turn for turn in coding.turns}
    people = tuple(coding.by_person)
    n_by_person_day: dict[str, dict[int, int]] = {pid: defaultdict(int) for pid in people}
    flags_by_person_day: dict[str, dict[int, dict[str, int]]] = {
        pid: defaultdict(lambda: {key: 0 for key in _ADDITIVE_FLAG_KEYS}) for pid in people
    }
    n_by_person = {pid: 0 for pid in people}
    flags_by_person = {pid: {key: 0 for key in _ADDITIVE_FLAG_KEYS} for pid in people}
    answers_help_by_person = {pid: 0 for pid in people}
    help_rows_by_speaker: dict[str, list[_HelpAnswerRow]] = {pid: [] for pid in people}
    help_rows_by_parent: dict[str, list[_HelpAnswerRow]] = defaultdict(list)
    replies_by_parent_message: dict[str, list[CodedTurn]] = defaultdict(list)

    for turn in coding.turns:
        parent = None
        if turn.reply_to_external_id:
            parent = by_external.get((turn.conversation_id, turn.reply_to_external_id))
        if parent is not None:
            replies_by_parent_message[parent.message_id].append(turn)
        flags = _turn_flags(turn, parent)
        speaker = turn.participant_id
        if speaker in n_by_person:
            n_by_person[speaker] += 1
            n_by_person_day[speaker][turn.day] += 1
            day_flags = flags_by_person_day[speaker][turn.day]
            person_flags = flags_by_person[speaker]
            for key in _ADDITIVE_FLAG_KEYS:
                value = flags[key]
                day_flags[key] += value
                person_flags[key] += value
            answers_help_by_person[speaker] += flags["answers_help"]
        parent_speaker = parent.participant_id if parent is not None else None
        parent_day = parent.day if parent is not None else None
        parent_is_help = parent is not None and "help_question" in parent.acts
        row = _HelpAnswerRow(
            speaker=speaker,
            child_day=turn.day,
            parent_speaker=parent_speaker,
            parent_day=parent_day,
            parent_is_help=parent_is_help,
        )
        if speaker in help_rows_by_speaker:
            help_rows_by_speaker[speaker].append(row)
        if parent_speaker is not None:
            help_rows_by_parent[parent_speaker].append(row)

    ignore_by_addressee: dict[str, list[_IgnoreEvent]] = {pid: [] for pid in people}
    for turn in coding.turns:
        parent = None
        if turn.reply_to_external_id:
            parent = by_external.get((turn.conversation_id, turn.reply_to_external_id))
        if parent is None:
            continue
        addressee = parent.participant_id
        if turn.participant_id == addressee:
            continue
        if addressee not in ignore_by_addressee:
            continue
        reply_days = frozenset(
            reply.day
            for reply in replies_by_parent_message.get(turn.message_id, [])
            if reply.participant_id == addressee
        )
        ignore_by_addressee[addressee].append(
            _IgnoreEvent(
                addressee=addressee,
                addresser=turn.participant_id,
                parent_day=parent.day,
                addresser_day=turn.day,
                reply_days=reply_days,
            )
        )

    return _IpcBootstrapStats(
        people=people,
        n_by_person_day={pid: dict(days) for pid, days in n_by_person_day.items()},
        flags_by_person_day={
            pid: {day: dict(flags) for day, flags in days.items()}
            for pid, days in flags_by_person_day.items()
        },
        n_by_person=n_by_person,
        flags_by_person=flags_by_person,
        answers_help_by_person=answers_help_by_person,
        help_rows_by_speaker=help_rows_by_speaker,
        help_rows_by_parent=dict(help_rows_by_parent),
        ignore_by_addressee=ignore_by_addressee,
    )


def _answers_help_count_on_draw(
    stats: _IpcBootstrapStats,
    person_id: str,
    resampled_person: str,
    presence: set[int],
    multiplicity: dict[int, int],
) -> int:
    total = 0
    if person_id == resampled_person:
        for row in stats.help_rows_by_speaker.get(person_id, []):
            weight = multiplicity.get(row.child_day, 0)
            if weight == 0 or not row.parent_is_help:
                continue
            if _parent_present_on_draw(
                row.parent_speaker, row.parent_day, resampled_person, presence
            ):
                total += weight
        return total
    total = stats.answers_help_by_person.get(person_id, 0)
    for row in stats.help_rows_by_parent.get(resampled_person, []):
        if row.speaker != person_id or not row.parent_is_help:
            continue
        if not _parent_present_on_draw(
            row.parent_speaker, row.parent_day, resampled_person, presence
        ):
            total -= 1
    return total


def _ignore_rate_on_draw(
    stats: _IpcBootstrapStats,
    person_id: str,
    resampled_person: str,
    presence: set[int],
    multiplicity: dict[int, int],
) -> float | None:
    addressed = 0
    ignored = 0
    for event in stats.ignore_by_addressee.get(person_id, []):
        if person_id == resampled_person:
            if event.parent_day not in presence:
                continue
            weight = 1
            answered = any(day in presence for day in event.reply_days)
        else:
            if event.addresser == resampled_person:
                weight = multiplicity.get(event.addresser_day, 0)
                if weight == 0:
                    continue
            else:
                weight = 1
            answered = bool(event.reply_days)
        addressed += weight
        if not answered:
            ignored += weight
    if addressed == 0:
        return None
    return ignored / addressed


def _rates_on_draw(
    stats: _IpcBootstrapStats,
    person_id: str,
    resampled_person: str,
    presence: set[int],
    multiplicity: dict[int, int],
) -> dict[str, float | None]:
    totals = {key: 0.0 for key in _RATE_KEYS}
    if person_id == resampled_person:
        n = 0
        day_counts = stats.n_by_person_day.get(person_id, {})
        day_flags = stats.flags_by_person_day.get(person_id, {})
        for day, weight in multiplicity.items():
            n += day_counts.get(day, 0) * weight
            flags = day_flags.get(day)
            if flags is None:
                continue
            for key in _ADDITIVE_FLAG_KEYS:
                totals[key] += flags[key] * weight
        totals["answers_help"] = float(
            _answers_help_count_on_draw(
                stats, person_id, resampled_person, presence, multiplicity
            )
        )
    else:
        n = stats.n_by_person.get(person_id, 0)
        flags = stats.flags_by_person.get(person_id, {})
        for key in _ADDITIVE_FLAG_KEYS:
            totals[key] = float(flags.get(key, 0))
        totals["answers_help"] = float(
            _answers_help_count_on_draw(
                stats, person_id, resampled_person, presence, multiplicity
            )
        )
    denom = float(max(n, 1))
    rates: dict[str, float | None] = {
        key: totals[key] / denom for key in totals if key != "ignores_direct_address"
    }
    rates["ignores_direct_address"] = _ignore_rate_on_draw(
        stats, person_id, resampled_person, presence, multiplicity
    )
    return rates


def _raw_on_draw(
    stats: _IpcBootstrapStats,
    resampled_person: str,
    presence: set[int],
    multiplicity: dict[int, int],
) -> dict[str, dict[str, float | None]]:
    return {
        person_id: _rates_on_draw(
            stats, person_id, resampled_person, presence, multiplicity
        )
        for person_id in stats.people
    }


def _day_draw_matrices(
    rng: np.random.Generator, n_days: int, n_draws: int
) -> tuple[np.ndarray, np.ndarray]:
    """PCG64 day-index draws with the same stream as ``B`` successive ``size=D`` calls."""
    draws = rng.integers(0, n_days, size=(n_draws, n_days))
    flat = draws + (np.arange(n_draws, dtype=np.int64)[:, None] * n_days)
    counts = np.bincount(flat.ravel(), minlength=n_draws * n_days).reshape(n_draws, n_days)
    return counts.astype(np.int32, copy=False), counts > 0


def _z_rows(
    sample: np.ndarray,
    target: np.ndarray,
    *,
    valid: np.ndarray | None = None,
) -> np.ndarray:
    """Population z-scores for each bootstrap row. ``sample`` is ``(B, P_pop)``.

    Each row uses the same 1-D ``np.mean`` / ``np.var(..., ddof=1)`` path as
    ``_z_scalar``. Axis-wise 2-D variance can leave a tiny positive residue on
    constant rows and must not be used.
    """
    n_draws = sample.shape[0]
    out = np.zeros(n_draws, dtype=float)
    if sample.size == 0:
        return out
    for draw in range(n_draws):
        value = float(target[draw])
        if not math.isfinite(value):
            continue
        row = sample[draw] if valid is None else sample[draw, valid[draw]]
        if row.size < IPC_POP_MIN:
            continue
        arr = np.asarray(row, dtype=float)
        var = float(np.var(arr, ddof=1)) if arr.size > 1 else 0.0
        if var <= 0.0:
            continue
        mean = float(np.mean(arr))
        out[draw] = (value - mean) / math.sqrt(var)
    return out


def _vectorized_draw_axes(
    stats: _IpcBootstrapStats,
    person_id: str,
    population: list[str],
    days: list[int],
    rng: np.random.Generator,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    people = list(stats.people)
    index_of = {pid: i for i, pid in enumerate(people)}
    n_people = len(people)
    n_days = len(days)
    n_draws = BOOTSTRAP_90
    day_index = {day: i for i, day in enumerate(days)}
    counts, presence = _day_draw_matrices(rng, n_days, n_draws)
    p_idx = index_of[person_id]
    n_keys = len(_ADDITIVE_FLAG_KEYS)

    n_mat = np.zeros((n_draws, n_people), dtype=float)
    flag_mat = np.zeros((n_draws, n_people, n_keys), dtype=float)
    help_mat = np.zeros((n_draws, n_people), dtype=float)
    ignore_mat = np.full((n_draws, n_people), np.nan, dtype=float)

    n_day = np.zeros(n_days, dtype=float)
    flag_day = np.zeros((n_days, n_keys), dtype=float)
    person_day_n = stats.n_by_person_day.get(person_id, {})
    person_day_flags = stats.flags_by_person_day.get(person_id, {})
    for day, idx in day_index.items():
        n_day[idx] = float(person_day_n.get(day, 0))
        flags = person_day_flags.get(day)
        if flags is None:
            continue
        for key_i, key in enumerate(_ADDITIVE_FLAG_KEYS):
            flag_day[idx, key_i] = float(flags.get(key, 0))
    n_mat[:, p_idx] = counts @ n_day
    flag_mat[:, p_idx, :] = counts @ flag_day

    help_p = np.zeros(n_draws, dtype=float)
    for row in stats.help_rows_by_speaker.get(person_id, []):
        if not row.parent_is_help:
            continue
        child_idx = day_index.get(row.child_day)
        if child_idx is None:
            continue
        weight = counts[:, child_idx].astype(float)
        if row.parent_speaker is None:
            continue
        if row.parent_speaker == person_id:
            parent_idx = day_index.get(row.parent_day) if row.parent_day is not None else None
            if parent_idx is None:
                continue
            help_p += weight * presence[:, parent_idx]
        else:
            help_p += weight
    help_mat[:, p_idx] = help_p

    addressed = np.zeros(n_draws, dtype=float)
    ignored = np.zeros(n_draws, dtype=float)
    for event in stats.ignore_by_addressee.get(person_id, []):
        parent_idx = day_index.get(event.parent_day)
        if parent_idx is None:
            continue
        active = presence[:, parent_idx]
        answered = np.zeros(n_draws, dtype=bool)
        for reply_day in event.reply_days:
            reply_idx = day_index.get(reply_day)
            if reply_idx is not None:
                answered |= presence[:, reply_idx]
        addressed += active
        ignored += active & ~answered
    ignore_mat[:, p_idx] = np.where(addressed > 0.0, ignored / np.maximum(addressed, 1.0), np.nan)

    parent_rows = stats.help_rows_by_parent.get(person_id, [])
    for q_idx, other_id in enumerate(people):
        if other_id == person_id:
            continue
        n_mat[:, q_idx] = float(stats.n_by_person.get(other_id, 0))
        flags = stats.flags_by_person.get(other_id, {})
        for key_i, key in enumerate(_ADDITIVE_FLAG_KEYS):
            flag_mat[:, q_idx, key_i] = float(flags.get(key, 0))
        help_q = float(stats.answers_help_by_person.get(other_id, 0))
        lost = np.zeros(n_draws, dtype=float)
        for row in parent_rows:
            if row.speaker != other_id or not row.parent_is_help:
                continue
            parent_idx = (
                day_index.get(row.parent_day) if row.parent_day is not None else None
            )
            present = (
                presence[:, parent_idx]
                if parent_idx is not None
                else np.zeros(n_draws, dtype=bool)
            )
            lost += ~present
        help_mat[:, q_idx] = help_q - lost

        const_addr = 0.0
        const_ign = 0.0
        var_events: list[tuple[int, bool]] = []
        for event in stats.ignore_by_addressee.get(other_id, []):
            answered = bool(event.reply_days)
            if event.addresser == person_id:
                addr_idx = day_index.get(event.addresser_day)
                if addr_idx is not None:
                    var_events.append((addr_idx, answered))
                continue
            const_addr += 1.0
            if not answered:
                const_ign += 1.0
        addr_q = np.full(n_draws, const_addr, dtype=float)
        ign_q = np.full(n_draws, const_ign, dtype=float)
        for addr_idx, answered in var_events:
            weight = counts[:, addr_idx].astype(float)
            addr_q += weight
            if not answered:
                ign_q += weight
        ignore_mat[:, q_idx] = np.where(addr_q > 0.0, ign_q / np.maximum(addr_q, 1.0), np.nan)

    denom = np.maximum(n_mat, 1.0)
    additive_rates = flag_mat / denom[:, :, None]
    help_rates = help_mat / denom

    pop_indices = [index_of[pid] for pid in population if pid in index_of]
    agency = np.zeros(n_draws, dtype=float)
    communion = np.zeros(n_draws, dtype=float)
    key_index = {key: i for i, key in enumerate(_ADDITIVE_FLAG_KEYS)}
    for key in AGENCY_POS:
        series = additive_rates[:, :, key_index[key]]
        agency += _z_rows(series[:, pop_indices], series[:, p_idx])
    for key in AGENCY_NEG:
        series = additive_rates[:, :, key_index[key]]
        agency -= _z_rows(series[:, pop_indices], series[:, p_idx])
    for key in COMMUNION_POS:
        series = (
            help_rates if key == "answers_help" else additive_rates[:, :, key_index[key]]
        )
        communion += _z_rows(series[:, pop_indices], series[:, p_idx])
    for key in COMMUNION_NEG:
        if key == "ignores_direct_address":
            sample = ignore_mat[:, pop_indices]
            communion -= _z_rows(
                sample,
                ignore_mat[:, p_idx],
                valid=~np.isnan(sample),
            )
            continue
        series = additive_rates[:, :, key_index[key]]
        communion -= _z_rows(series[:, pop_indices], series[:, p_idx])
    theta = np.arctan2(communion, agency)
    return agency, communion, theta


def _bootstrap_axes(
    coding: SnapshotCoding,
    person_id: str,
    population: list[str],
    run_id: str,
    stats: _IpcBootstrapStats | None = None,
    raw: dict[str, dict[str, float | None]] | None = None,
) -> tuple[float, float, float, float, float, float, float, float, float]:
    turns = coding.by_person.get(person_id, [])
    days = sorted({turn.day for turn in turns})
    point_raw = raw if raw is not None else _person_raw(coding)
    agency, communion = _axes(point_raw, person_id, population)
    theta = math.atan2(communion, agency)
    if len(days) < 2:
        return agency, agency, agency, communion, communion, communion, theta, theta, theta
    rng = np.random.Generator(
        np.random.PCG64(int.from_bytes(seed_bytes(run_id, person_id, "ipc")[:8], "big"))
    )
    draw_stats = stats if stats is not None else _ipc_bootstrap_stats(coding)
    samples_a, samples_c, samples_t = _vectorized_draw_axes(
        draw_stats, person_id, population, days, rng
    )
    a_low = float(np.quantile(samples_a, 0.05, method="linear"))
    a_high = float(np.quantile(samples_a, 0.95, method="linear"))
    c_low = float(np.quantile(samples_c, 0.05, method="linear"))
    c_high = float(np.quantile(samples_c, 0.95, method="linear"))
    t_low, t_high = circular_wedge(samples_t, circular_mean(samples_t))
    return agency, a_low, a_high, communion, c_low, c_high, theta, t_low, t_high


def compute_ipc_person_rows(coding: SnapshotCoding, *, run_id: str) -> list[dict[str, Any]]:
    raw = _person_raw(coding)
    population = ipc_population(raw)
    little_pop = len(population) < IPC_POP_MIN
    stats = _ipc_bootstrap_stats(coding)
    speakers = {turn.participant_id for turn in coding.turns}
    rows: list[dict[str, Any]] = []
    for person_id in sorted(coding.by_person):
        days = int(raw[person_id]["days"] or 0)
        partners = speakers - {person_id}
        agency, a_low, a_high, communion, c_low, c_high, theta, t_low, t_high = _bootstrap_axes(
            coding,
            person_id,
            population if not little_pop else [],
            run_id,
            stats=stats,
            raw=raw,
        )
        wedge = wedge_octants(t_low, t_high)
        octant = octant_of(theta) if len(wedge) <= 2 else None
        state = "little_data" if little_pop or days < IPC_DAY_FLOOR else "shown"
        rows.append(
            {
                "participant_id": person_id,
                "agency": agency,
                "communion": communion,
                "agency_low": a_low,
                "agency_high": a_high,
                "communion_low": c_low,
                "communion_high": c_high,
                "theta": theta,
                "theta_low": t_low,
                "theta_high": t_high,
                "octant": octant,
                "wedge_octants": wedge,
                "days": days,
                "partners": len(partners),
                "state": state,
            }
        )
    return rows


def _pair_days(coding: SnapshotCoding, person_id: str, partner_id: str) -> set[int]:
    by_external = {(turn.conversation_id, turn.external_id): turn for turn in coding.turns}
    days: set[int] = set()
    for turn in coding.by_person.get(person_id, []):
        if not turn.reply_to_external_id:
            continue
        parent = by_external.get((turn.conversation_id, turn.reply_to_external_id))
        if parent is not None and parent.participant_id == partner_id:
            days.add(turn.day)
    return days


def _pair_turns(coding: SnapshotCoding, person_id: str, partner_id: str) -> list[CodedTurn]:
    by_external = {(turn.conversation_id, turn.external_id): turn for turn in coding.turns}
    turns: list[CodedTurn] = []
    for turn in coding.by_person.get(person_id, []):
        parent = None
        if turn.reply_to_external_id:
            parent = by_external.get((turn.conversation_id, turn.reply_to_external_id))
        if parent is not None and parent.participant_id == partner_id:
            turns.append(turn)
    return turns


def _pair_axes(
    coding: SnapshotCoding,
    person_id: str,
    partner_id: str,
    *,
    raw: dict[str, dict[str, float | None]],
    population: list[str],
    replies: dict[str, list[CodedTurn]],
) -> tuple[float, float]:
    turns = _pair_turns(coding, person_id, partner_id)
    if not turns:
        return 0.0, 0.0
    rates = _rates_from_turns(
        coding, person_id, turns, partner_id=partner_id, replies=replies
    )
    return _axes_from_rates(rates, raw, population)


@dataclass(slots=True)
class _PairIndex:
    by_external: dict[tuple[str, str], CodedTurn]
    replies: dict[str, list[CodedTurn]]
    turns: dict[tuple[str, str], list[CodedTurn]]
    days: dict[tuple[str, str], set[int]]
    ignore: dict[tuple[str, str], float | None]


def _build_pair_index(coding: SnapshotCoding) -> _PairIndex:
    by_external = {(turn.conversation_id, turn.external_id): turn for turn in coding.turns}
    replies = _replies_to(coding)
    turns: dict[tuple[str, str], list[CodedTurn]] = defaultdict(list)
    days: dict[tuple[str, str], set[int]] = defaultdict(set)
    addressed: dict[tuple[str, str], int] = defaultdict(int)
    ignored: dict[tuple[str, str], int] = defaultdict(int)
    for turn in coding.turns:
        parent = None
        if turn.reply_to_external_id:
            parent = by_external.get((turn.conversation_id, turn.reply_to_external_id))
        if parent is None:
            continue
        speaker = turn.participant_id
        partner = parent.participant_id
        if speaker in coding.by_person:
            turns[(speaker, partner)].append(turn)
            days[(speaker, partner)].add(turn.day)
        if speaker == partner:
            continue
        if partner not in coding.by_person:
            continue
        addressed[(partner, speaker)] += 1
        answered = any(
            reply.participant_id == partner for reply in replies.get(turn.message_id, [])
        )
        if not answered:
            ignored[(partner, speaker)] += 1
    ignore: dict[tuple[str, str], float | None] = {}
    for key, count in addressed.items():
        ignore[key] = None if count == 0 else ignored[key] / count
    return _PairIndex(
        by_external=by_external,
        replies=replies,
        turns=dict(turns),
        days=dict(days),
        ignore=ignore,
    )


def _rates_from_pair_turns(
    person_id: str,
    partner_id: str,
    turns: list[CodedTurn],
    index: _PairIndex,
) -> dict[str, float | None]:
    totals = {key: 0.0 for key in AGENCY_POS + AGENCY_NEG + COMMUNION_POS + COMMUNION_NEG}
    n = max(len(turns), 1)
    for turn in turns:
        parent = None
        if turn.reply_to_external_id:
            parent = index.by_external.get((turn.conversation_id, turn.reply_to_external_id))
        flags = _turn_flags(turn, parent)
        for key, value in flags.items():
            totals[key] += value
    rates: dict[str, float | None] = {
        key: totals[key] / n for key in totals if key != "ignores_direct_address"
    }
    rates["ignores_direct_address"] = index.ignore.get((person_id, partner_id))
    rates["days"] = float(len({turn.day for turn in turns}))
    rates["messages"] = float(len(turns))
    return rates


def compute_ipc_pair_rows(coding: SnapshotCoding) -> list[dict[str, Any]]:
    people = sorted(coding.by_person)
    raw = _person_raw(coding)
    population = ipc_population(raw)
    index = _build_pair_index(coding)
    rows: list[dict[str, Any]] = []
    cache: dict[tuple[str, str], tuple[float, float, int]] = {}
    for person_id in people:
        for partner_id in people:
            if person_id == partner_id:
                continue
            days = index.days.get((person_id, partner_id), set()) | index.days.get(
                (partner_id, person_id), set()
            )
            pair_turns = index.turns.get((person_id, partner_id), [])
            if not pair_turns:
                agency, communion = 0.0, 0.0
            else:
                rates = _rates_from_pair_turns(person_id, partner_id, pair_turns, index)
                agency, communion = _axes_from_rates(rates, raw, population)
            cache[(person_id, partner_id)] = (agency, communion, len(days))
    for person_id in people:
        for partner_id in people:
            if person_id == partner_id:
                continue
            agency, communion, days = cache[(person_id, partner_id)]
            other_a, other_c, _ = cache[(partner_id, person_id)]
            if days < PAIR_DAY_FLOOR:
                state = "little_data"
                complementarity = None
            else:
                state = "shown"
                comp_c = 1.0 - abs(communion - other_c) / 2.0
                comp_a = 1.0 - abs(agency + other_a) / 2.0
                complementarity = (comp_c + comp_a) / 2.0
            rows.append(
                {
                    "participant_id": person_id,
                    "partner_id": partner_id,
                    "agency": agency,
                    "communion": communion,
                    "complementarity": complementarity,
                    "days": days,
                    "state": state,
                }
            )
    return rows


def replace_ipc(
    session: Session,
    *,
    corpus_id: str,
    snapshot_id: str,
    run_id: str,
    person_rows: list[dict[str, Any]],
    pair_rows: list[dict[str, Any]],
) -> tuple[int, int]:
    session.execute(
        delete(PsychIpcPerson).where(
            PsychIpcPerson.corpus_id == corpus_id, PsychIpcPerson.run_id == run_id
        )
    )
    session.execute(
        delete(PsychIpcPair).where(
            PsychIpcPair.corpus_id == corpus_id, PsychIpcPair.run_id == run_id
        )
    )
    stamp = now_utc()
    for row in person_rows:
        session.add(
            PsychIpcPerson(
                id=new_id(),
                corpus_id=corpus_id,
                created_at=stamp,
                run_id=run_id,
                snapshot_id=snapshot_id,
                **row,
            )
        )
    for row in pair_rows:
        session.add(
            PsychIpcPair(
                id=new_id(),
                corpus_id=corpus_id,
                created_at=stamp,
                run_id=run_id,
                snapshot_id=snapshot_id,
                **row,
            )
        )
    session.flush()
    return len(person_rows), len(pair_rows)

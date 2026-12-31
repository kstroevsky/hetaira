"""Interpersonal Circumplex person axes, wedges, and pair complementarity."""

from __future__ import annotations

import math
from collections import defaultdict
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


def _person_raw(coding: SnapshotCoding) -> dict[str, dict[str, float | None]]:
    replies = _replies_to(coding)
    raw: dict[str, dict[str, float | None]] = {}
    for person_id, turns in coding.by_person.items():
        raw[person_id] = _rates_from_turns(coding, person_id, turns, replies=replies)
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


def _bootstrap_axes(
    coding: SnapshotCoding,
    person_id: str,
    population: list[str],
    run_id: str,
) -> tuple[float, float, float, float, float, float, float, float, float]:
    turns = coding.by_person.get(person_id, [])
    days = sorted({turn.day for turn in turns})
    raw = _person_raw(coding)
    agency, communion = _axes(raw, person_id, population)
    theta = math.atan2(communion, agency)
    if len(days) < 2:
        return agency, agency, agency, communion, communion, communion, theta, theta, theta
    rng = np.random.Generator(
        np.random.PCG64(int.from_bytes(seed_bytes(run_id, person_id, "ipc")[:8], "big"))
    )
    samples_a = np.empty(BOOTSTRAP_90, dtype=float)
    samples_c = np.empty(BOOTSTRAP_90, dtype=float)
    samples_t = np.empty(BOOTSTRAP_90, dtype=float)
    by_day: dict[int, list[CodedTurn]] = defaultdict(list)
    for turn in turns:
        by_day[turn.day].append(turn)
    for draw in range(BOOTSTRAP_90):
        picked = [days[int(i)] for i in rng.integers(0, len(days), size=len(days))]
        fake_turns = [turn for day in picked for turn in by_day[day]]
        fake = coding_with_resampled_person(coding, person_id, fake_turns)
        fake_raw = _person_raw(fake)
        a, c = _axes(fake_raw, person_id, population)
        samples_a[draw] = a
        samples_c[draw] = c
        samples_t[draw] = math.atan2(c, a)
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
    rows: list[dict[str, Any]] = []
    for person_id in sorted(coding.by_person):
        days = int(raw[person_id]["days"] or 0)
        partners = {
            turn.participant_id
            for turn in coding.turns
            if turn.participant_id != person_id
        }
        agency, a_low, a_high, communion, c_low, c_high, theta, t_low, t_high = _bootstrap_axes(
            coding, person_id, population if not little_pop else [], run_id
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


def compute_ipc_pair_rows(coding: SnapshotCoding) -> list[dict[str, Any]]:
    people = sorted(coding.by_person)
    raw = _person_raw(coding)
    population = ipc_population(raw)
    replies = _replies_to(coding)
    rows: list[dict[str, Any]] = []
    cache: dict[tuple[str, str], tuple[float, float, int]] = {}
    for person_id in people:
        for partner_id in people:
            if person_id == partner_id:
                continue
            days = _pair_days(coding, person_id, partner_id) | _pair_days(
                coding, partner_id, person_id
            )
            agency, communion = _pair_axes(
                coding,
                person_id,
                partner_id,
                raw=raw,
                population=population,
                replies=replies,
            )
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

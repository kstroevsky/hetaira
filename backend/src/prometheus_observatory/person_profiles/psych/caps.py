"""CAPS if–then signatures using the P-12 statistic and day-label permutation."""

from __future__ import annotations

import hashlib
import math
from collections import defaultdict
from typing import Any

import numpy as np
from sqlalchemy import delete
from sqlalchemy.orm import Session

from ...models import PsychCapsSignature, new_id, now_utc
from ..gate import EvidenceRef, benjamini_hochberg, select_counterexamples
from .observables import CodedTurn, SnapshotCoding

CAPS_ACTS = (
    "warm_reply",
    "cold_reply",
    "humour_affiliative",
    "humour_aggressive",
    "hedge",
    "certain",
    "repair",
    "escalate",
    "disclose",
    "withdraw",
)
CAPS_SITUATIONS = ("conflict", "contradicted", "question", "partner")
CLAMP = 1e-4
DAYS_IN_FLOOR = 30
DAYS_OUT_FLOOR = 60
PERM_FAST = 600
PERM_SLOW = 20_000
EFFECT_RATIO = 1.5


def _clamp(value: float) -> float:
    return min(max(value, CLAMP), 1.0 - CLAMP)


def _logit(value: float) -> float:
    p = _clamp(value)
    return math.log(p / (1.0 - p))


def _expit(value: float) -> float:
    if value >= 0:
        z = math.exp(-value)
        return 1.0 / (1.0 + z)
    z = math.exp(value)
    return z / (1.0 + z)


def _day_rate(turns: list[CodedTurn], act_id: str) -> float | None:
    if not turns:
        return None
    hits = sum(1 for turn in turns if act_id in turn.acts)
    return hits / len(turns)


def _mean(values: list[float]) -> float | None:
    if not values:
        return None
    return float(sum(values) / len(values))


def _var(values: list[float]) -> float:
    if len(values) < 2:
        return 0.0
    return float(np.var(np.asarray(values, dtype=float), ddof=1))


def _in_situation(
    situation_kind: str,
    situation_key: str,
    turn: CodedTurn,
    parent: CodedTurn | None,
) -> bool:
    checks = {
        "conflict": "conflict" in turn.acts
        or (parent is not None and "conflict" in parent.acts),
        "contradicted": parent is not None and "cold_reply" in parent.acts,
        "question": parent is not None and parent.is_question,
        "partner": parent is not None and parent.participant_id == situation_key,
    }
    return bool(checks.get(situation_kind, False))


def _situation_days(
    coding: SnapshotCoding, person_id: str, situation_kind: str, situation_key: str
) -> tuple[set[int], set[int]]:
    person_turns = coding.by_person.get(person_id, [])
    by_external = {(turn.conversation_id, turn.external_id): turn for turn in coding.turns}
    in_days: set[int] = set()
    all_days = {turn.day for turn in person_turns}
    for turn in person_turns:
        parent = None
        if turn.reply_to_external_id:
            parent = by_external.get((turn.conversation_id, turn.reply_to_external_id))
        if _in_situation(situation_kind, situation_key, turn, parent):
            in_days.add(turn.day)
    return in_days, all_days - in_days


def _person_p(
    coding: SnapshotCoding, person_id: str, act_id: str, days: set[int]
) -> tuple[float | None, list[float]]:
    by_day: dict[int, list[CodedTurn]] = defaultdict(list)
    for turn in coding.by_person.get(person_id, []):
        if turn.day in days:
            by_day[turn.day].append(turn)
    rates = []
    for day in sorted(by_day):
        rate = _day_rate(by_day[day], act_id)
        if rate is not None:
            rates.append(rate)
    return _mean(rates), rates


def _theta_others(
    coding: SnapshotCoding,
    person_id: str,
    act_id: str,
    situation_kind: str,
    situation_key: str,
) -> tuple[float, float]:
    diffs: list[float] = []
    for other in sorted(coding.by_person):
        if other == person_id:
            continue
        in_days, out_days = _situation_days(coding, other, situation_kind, situation_key)
        p1, _ = _person_p(coding, other, act_id, in_days)
        p0, _ = _person_p(coding, other, act_id, out_days)
        if p1 is None or p0 is None:
            continue
        diffs.append(_logit(p1) - _logit(p0))
    if not diffs:
        return 0.0, 0.0
    arr = np.asarray(diffs, dtype=float)
    theta = float(np.median(arr))
    se = float(np.std(arr, ddof=1) / math.sqrt(len(arr))) if len(arr) > 1 else 0.0
    return theta, se


def _half_agree(rates_in: list[float], rates_out: list[float], direction: float) -> bool:
    if len(rates_in) < 2 or len(rates_out) < 2:
        return False
    mid_in = len(rates_in) // 2
    mid_out = len(rates_out) // 2
    first = (_mean(rates_in[:mid_in]) or 0.0) - (_mean(rates_out[:mid_out]) or 0.0)
    second = (_mean(rates_in[mid_in:]) or 0.0) - (_mean(rates_out[mid_out:]) or 0.0)
    if direction == 0.0:
        return first == 0.0 and second == 0.0
    return (first > 0 and second > 0) or (first < 0 and second < 0)


def _effect_ratio_ok(p1: float | None, p0: float | None, expected: float | None) -> bool:
    if p1 is None or p0 is None:
        return False
    observed = abs(p1 - p0)
    baseline = abs(expected) if expected is not None else 0.0
    if baseline <= 1e-12:
        return observed > 1e-12
    return observed + 1e-12 >= EFFECT_RATIO * baseline


def _perm_hits(
    values: np.ndarray,
    n_in: int,
    observed: float,
    draws: int,
    rng: np.random.Generator,
) -> int:
    hits = 0
    n = int(values.size)
    target = abs(observed)
    for _draw in range(draws):
        chosen = rng.permutation(n)[:n_in]
        mask = np.zeros(n, dtype=bool)
        mask[chosen] = True
        p1 = float(values[mask].mean()) if n_in else 0.0
        p0 = float(values[~mask].mean()) if n_in < n else 0.0
        if abs(p1 - p0) >= target:
            hits += 1
    return hits


def _perm_p(
    rates_by_day: dict[int, float],
    in_days: set[int],
    observed: float,
    seed: bytes,
) -> float:
    days = sorted(rates_by_day)
    if len(days) < 4 or not in_days:
        return 1.0
    n_in = min(len(in_days), len(days) - 1)
    if n_in < 1:
        return 1.0
    values = np.asarray([rates_by_day[day] for day in days], dtype=float)
    rng = np.random.Generator(np.random.PCG64(int.from_bytes(seed[:8], "big")))
    p_fast = (_perm_hits(values, n_in, observed, PERM_FAST, rng) + 1) / (PERM_FAST + 1)
    if p_fast >= 0.02:
        return p_fast
    slow_seed = hashlib.sha256(seed + b"|slow").digest()
    slow_rng = np.random.Generator(np.random.PCG64(int.from_bytes(slow_seed[:8], "big")))
    return (_perm_hits(values, n_in, observed, PERM_SLOW, slow_rng) + 1) / (PERM_SLOW + 1)


def compute_caps_rows(coding: SnapshotCoding, *, run_id: str) -> list[dict[str, Any]]:
    partners_of: dict[str, list[str]] = defaultdict(list)
    by_external = {(turn.conversation_id, turn.external_id): turn for turn in coding.turns}
    for person_id, turns in coding.by_person.items():
        seen: set[str] = set()
        for turn in turns:
            if not turn.reply_to_external_id:
                continue
            parent = by_external.get((turn.conversation_id, turn.reply_to_external_id))
            if parent is None or parent.participant_id == person_id:
                continue
            if parent.participant_id not in seen:
                seen.add(parent.participant_id)
                partners_of[person_id].append(parent.participant_id)
        partners_of[person_id] = sorted(partners_of[person_id])[:5]

    raw: list[dict[str, Any]] = []
    for person_id in sorted(coding.by_person):
        situations: list[tuple[str, str]] = [
            ("conflict", "conflict"),
            ("contradicted", "contradicted"),
            ("question", "question"),
        ]
        for partner_id in partners_of.get(person_id, []):
            situations.append(("partner", partner_id))
        rates_by_day_act: dict[str, dict[int, float]] = {}
        by_day: dict[int, list[CodedTurn]] = defaultdict(list)
        for turn in coding.by_person[person_id]:
            by_day[turn.day].append(turn)
        for act_id in CAPS_ACTS:
            rates_by_day_act[act_id] = {}
            for day, turns in by_day.items():
                rate = _day_rate(turns, act_id)
                if rate is not None:
                    rates_by_day_act[act_id][day] = rate
        for act_id in CAPS_ACTS:
            for situation_kind, situation_key in situations:
                in_days, out_days = _situation_days(
                    coding, person_id, situation_kind, situation_key
                )
                p1, rates_in = _person_p(coding, person_id, act_id, in_days)
                p0, rates_out = _person_p(coding, person_id, act_id, out_days)
                theta, se = _theta_others(
                    coding, person_id, act_id, situation_kind, situation_key
                )
                e = None
                t_stat = None
                if p0 is not None:
                    e = _expit(_logit(p0) + theta) - p0
                if p1 is not None and p0 is not None and e is not None:
                    d1 = max(len(rates_in), 1)
                    d0 = max(len(rates_out), 1)
                    denom = math.sqrt(_var(rates_in) / d1 + _var(rates_out) / d0 + se * se)
                    t_stat = 0.0 if denom == 0.0 else (p1 - p0 - e) / denom
                observed = 0.0 if p1 is None or p0 is None else (p1 - p0)
                seed = hashlib.sha256(
                    f"{run_id}\n{person_id}\n{act_id}\n{situation_kind}\n{situation_key}".encode()
                ).digest()
                p_value = _perm_p(rates_by_day_act[act_id], in_days, observed, seed)
                half = _half_agree(rates_in, rates_out, observed)
                refs: list[EvidenceRef] = []
                for turn in coding.by_person[person_id]:
                    if turn.day not in in_days:
                        continue
                    refs.append(
                        EvidenceRef(
                            turn.message_id,
                            turn.revision_id,
                            turn.day,
                            turn.sent_at,
                            act_id in turn.acts,
                            length=turn.word_count,
                            situation=situation_kind,
                        )
                    )
                evidence, counter = select_counterexamples(refs)
                raw.append(
                    {
                        "participant_id": person_id,
                        "act_id": act_id,
                        "situation_kind": situation_kind,
                        "situation_key": situation_key[:120],
                        "p1": p1,
                        "p0": p0,
                        "e": e,
                        "T": t_stat,
                        "p_value": p_value,
                        "days_in": len(in_days),
                        "days_out": len(out_days),
                        "half_agree": half,
                        "state": "little_data",
                        "evidence": evidence,
                        "counter": counter,
                    }
                )

    p_values = [float(row["p_value"] or 1.0) for row in raw]
    rejected = benjamini_hochberg(p_values, fdr=0.10)
    for row, keep in zip(raw, rejected, strict=True):
        days_in = int(row["days_in"] or 0)
        days_out = int(row["days_out"] or 0)
        partner_more_only = row["situation_kind"] == "partner"
        direction_ok = True
        if partner_more_only and row["p1"] is not None and row["p0"] is not None:
            direction_ok = float(row["p1"]) > float(row["p0"])
        effect_ok = _effect_ratio_ok(row["p1"], row["p0"], row["e"])
        if days_in < DAYS_IN_FLOOR or days_out < DAYS_OUT_FLOOR:
            row["state"] = "little_data"
        elif keep and row["half_agree"] and direction_ok and effect_ok:
            row["state"] = "shown"
        else:
            row["state"] = "unstable"
    raw.sort(
        key=lambda item: (
            item["participant_id"],
            item["act_id"],
            item["situation_kind"],
            item["situation_key"],
        )
    )
    return raw


def replace_caps_signatures(
    session: Session,
    *,
    corpus_id: str,
    snapshot_id: str,
    run_id: str,
    rows: list[dict[str, Any]],
) -> int:
    session.execute(
        delete(PsychCapsSignature).where(
            PsychCapsSignature.corpus_id == corpus_id,
            PsychCapsSignature.run_id == run_id,
        )
    )
    stamp = now_utc()
    for row in rows:
        session.add(
            PsychCapsSignature(
                id=new_id(),
                corpus_id=corpus_id,
                created_at=stamp,
                run_id=run_id,
                snapshot_id=snapshot_id,
                participant_id=row["participant_id"],
                act_id=row["act_id"],
                situation_kind=row["situation_kind"],
                situation_key=row["situation_key"],
                p1=row["p1"],
                p0=row["p0"],
                e=row["e"],
                T=row["T"],
                p_value=row["p_value"],
                days_in=row["days_in"],
                days_out=row["days_out"],
                half_agree=row["half_agree"],
                state=row["state"],
                evidence=row["evidence"],
                counter=row["counter"],
            )
        )
    session.flush()
    return len(rows)

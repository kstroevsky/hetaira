"""Relational pair measures. Numbers describe this chat; they are not attachment types."""

from __future__ import annotations

import re
from collections import defaultdict
from typing import Any

import numpy as np
from sqlalchemy import delete
from sqlalchemy.orm import Session

from ...models import PsychPairMeasure, new_id, now_utc
from ..gate import BOOTSTRAP_90, seed_bytes
from .observables import CodedTurn, SnapshotCoding, lemmas_of, nfc

PAIR_MEASURES = (
    "lsm",
    "latency_asym",
    "volume_asym",
    "reassurance",
    "withdraw",
    "disclose_recip",
)
PAIR_DAY_FLOOR = 30
RELATIONAL_CAVEAT = (
    "Эти числа описывают переписку в этом чате. Они не являются типом привязанности."
)
FUNCTION_LEMMAS = frozenset(
    {
        "и",
        "в",
        "не",
        "на",
        "я",
        "что",
        "он",
        "с",
        "это",
        "а",
        "как",
        "по",
        "но",
        "к",
        "у",
        "же",
        "за",
        "бы",
        "то",
        "все",
        "она",
        "так",
        "его",
        "от",
        "мы",
        "вы",
        "они",
        "ты",
    }
)
_REASSURE = re.compile(r"\b(ответь|почему молчишь|ты тут|я рядом|всё хорошо)\b", re.IGNORECASE)
FORBIDDEN_ATTACHMENT = (
    "secure",
    "anxious",
    "avoidant",
    "тревожный тип",
    "избегающий тип",
    "надежный тип",
)


def _pair_turns(
    coding: SnapshotCoding, person_id: str, partner_id: str
) -> tuple[list[CodedTurn], list[CodedTurn], set[int]]:
    by_external = {(turn.conversation_id, turn.external_id): turn for turn in coding.turns}
    mine: list[CodedTurn] = []
    theirs: list[CodedTurn] = []
    days: set[int] = set()
    for turn in coding.turns:
        parent = None
        if turn.reply_to_external_id:
            parent = by_external.get((turn.conversation_id, turn.reply_to_external_id))
        if parent is None:
            continue
        if turn.participant_id == person_id and parent.participant_id == partner_id:
            mine.append(turn)
            days.add(turn.day)
        elif turn.participant_id == partner_id and parent.participant_id == person_id:
            theirs.append(turn)
            days.add(turn.day)
    return mine, theirs, days


def _lsm(left: list[CodedTurn], right: list[CodedTurn]) -> float | None:
    def shares(turns: list[CodedTurn]) -> dict[str, float]:
        counts: dict[str, int] = defaultdict(int)
        total = 0
        for turn in turns:
            for lemma in lemmas_of(turn.own):
                if lemma in FUNCTION_LEMMAS:
                    counts[lemma] += 1
                    total += 1
        if total == 0:
            return {lemma: 0.0 for lemma in FUNCTION_LEMMAS}
        return {lemma: counts.get(lemma, 0) / total for lemma in FUNCTION_LEMMAS}

    if not left or not right:
        return None
    p_i = shares(left)
    p_j = shares(right)
    scores = []
    for lemma in sorted(FUNCTION_LEMMAS):
        a = p_i[lemma]
        b = p_j[lemma]
        scores.append(1.0 - abs(a - b) / (a + b + 1e-4))
    return float(sum(scores) / len(scores))


def _latency_asym(
    mine: list[CodedTurn], theirs: list[CodedTurn], coding: SnapshotCoding
) -> float | None:
    by_external = {(turn.conversation_id, turn.external_id): turn for turn in coding.turns}

    def median_latency(turns: list[CodedTurn]) -> float | None:
        values: list[float] = []
        for turn in turns:
            if not turn.reply_to_external_id:
                continue
            parent = by_external.get((turn.conversation_id, turn.reply_to_external_id))
            if parent is None:
                continue
            delta = (turn.sent_at - parent.sent_at).total_seconds()
            if delta >= 0:
                values.append(delta)
        if not values:
            return None
        return float(np.median(np.asarray(values, dtype=float)))

    left = median_latency(mine)
    right = median_latency(theirs)
    if left is None or right is None:
        return None
    denom = left + right + 1e-4
    return (left - right) / denom


def _volume_asym(mine: list[CodedTurn], theirs: list[CodedTurn]) -> float | None:
    a = float(sum(turn.word_count for turn in mine))
    b = float(sum(turn.word_count for turn in theirs))
    if a + b <= 0:
        return None
    return (a - b) / (a + b)


def _rate(turns: list[CodedTurn], pred) -> float | None:
    if not turns:
        return None
    return sum(1 for turn in turns if pred(turn)) / len(turns)


def _bootstrap_pair(
    values: list[float], seed: bytes
) -> tuple[float | None, float | None, float | None]:
    if not values:
        return None, None, None
    point = float(np.mean(values))
    if len(values) == 1:
        return point, point, point
    rng = np.random.Generator(np.random.PCG64(int.from_bytes(seed[:8], "big")))
    samples = np.empty(BOOTSTRAP_90, dtype=float)
    arr = np.asarray(values, dtype=float)
    for draw in range(BOOTSTRAP_90):
        picked = arr[rng.integers(0, arr.size, size=arr.size)]
        samples[draw] = float(np.mean(picked))
    low = float(np.quantile(samples, 0.05, method="linear"))
    high = float(np.quantile(samples, 0.95, method="linear"))
    return point, low, high


def compute_pair_measure_rows(coding: SnapshotCoding, *, run_id: str) -> list[dict[str, Any]]:
    people = sorted(coding.by_person)
    rows: list[dict[str, Any]] = []
    for person_id in people:
        for partner_id in people:
            if person_id == partner_id:
                continue
            mine, theirs, days = _pair_turns(coding, person_id, partner_id)
            day_count = len(days)
            by_day_mine: dict[int, list[CodedTurn]] = defaultdict(list)
            by_day_theirs: dict[int, list[CodedTurn]] = defaultdict(list)
            for turn in mine:
                by_day_mine[turn.day].append(turn)
            for turn in theirs:
                by_day_theirs[turn.day].append(turn)
            series: dict[str, list[float]] = {name: [] for name in PAIR_MEASURES}
            evidence: list[dict[str, str]] = []
            for day in sorted(days):
                left = by_day_mine.get(day, [])
                right = by_day_theirs.get(day, [])
                lsm = _lsm(left, right)
                if lsm is not None:
                    series["lsm"].append(lsm)
                latency = _latency_asym(left, right, coding)
                if latency is not None:
                    series["latency_asym"].append(latency)
                volume = _volume_asym(left, right)
                if volume is not None:
                    series["volume_asym"].append(volume)
                reass = _rate(left, lambda turn: bool(_REASSURE.search(nfc(turn.own))))
                if reass is not None:
                    series["reassurance"].append(reass)
                partner_conflict = any("conflict" in other.acts for other in right)
                withdraw = _rate(
                    left,
                    lambda turn, conflict=partner_conflict: "withdraw" in turn.acts
                    and conflict,
                )
                if withdraw is not None:
                    series["withdraw"].append(withdraw)
                recip_n = sum(1 for turn in right if "disclose" in turn.acts)
                recip_k = sum(
                    1
                    for turn in left
                    if "disclose" in turn.acts
                    and any("disclose" in other.acts for other in right)
                )
                if recip_n:
                    series["disclose_recip"].append(recip_k / recip_n)
                for turn in left[:1]:
                    evidence.append(
                        {"message_id": turn.message_id, "revision_id": turn.revision_id}
                    )
            for measure in PAIR_MEASURES:
                seed = seed_bytes(run_id, person_id, f"pair:{partner_id}:{measure}")
                value, low, high = _bootstrap_pair(series[measure], seed)
                ready = day_count >= PAIR_DAY_FLOOR and value is not None
                state = "shown" if ready else "little_data"
                payload_blob = f"{measure}:{value}:{RELATIONAL_CAVEAT}"
                for banned in FORBIDDEN_ATTACHMENT:
                    if banned in payload_blob.lower():
                        raise RuntimeError("attachment_type_forbidden")
                rows.append(
                    {
                        "participant_id": person_id,
                        "partner_id": partner_id,
                        "measure": measure,
                        "value": value,
                        "low": low,
                        "high": high,
                        "days": day_count,
                        "state": state,
                        "evidence": evidence[:3],
                    }
                )
    rows.sort(key=lambda item: (item["participant_id"], item["partner_id"], item["measure"]))
    return rows


def replace_pair_measures(
    session: Session,
    *,
    corpus_id: str,
    snapshot_id: str,
    run_id: str,
    rows: list[dict[str, Any]],
) -> int:
    session.execute(
        delete(PsychPairMeasure).where(
            PsychPairMeasure.corpus_id == corpus_id, PsychPairMeasure.run_id == run_id
        )
    )
    stamp = now_utc()
    for row in rows:
        session.add(
            PsychPairMeasure(
                id=new_id(),
                corpus_id=corpus_id,
                created_at=stamp,
                run_id=run_id,
                snapshot_id=snapshot_id,
                participant_id=row["participant_id"],
                partner_id=row["partner_id"],
                measure=row["measure"],
                value=row["value"],
                low=row["low"],
                high=row["high"],
                days=row["days"],
                state=row["state"],
                evidence=row["evidence"],
            )
        )
    session.flush()
    return len(rows)

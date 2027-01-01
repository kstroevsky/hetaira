"""E4 opt-in comparative boards with explicit denominators and overlapping rank CIs."""

from __future__ import annotations

import re
from collections import defaultdict
from typing import Any

import numpy as np
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ..models import Participant
from ..models_profiles import LabMessageFact, LabRankEstimate
from ..models_profiles import new_id as profile_new_id
from .facts import lemma_of, nfc, scan_lab_rows, tokenize
from .gate import (
    E4_ROLE_CAVEAT,
    finite_or_none,
    rng_from_seed,
    sanitize_lab_payload,
    seed_bytes,
    suppressed_participant_ids,
)

MIN_DAYS = 20
BOOTSTRAP_DRAWS = 1000
ARCHETYPE_KEYS = (
    "bridge_broker",
    "catalyst_seeder",
    "peacemaker_repairer",
    "deep_explainer",
    "lexical_innovator",
    "consistency_anchor",
    "humor_spark",
    "constructive_challenger",
)
REPAIR_CUES = re.compile(
    r"\b(?:извини|прости|понимаю|согласен|согласна|давай спокойно|мирно)\b",
    re.IGNORECASE,
)
HUMOR_CUES = re.compile(
    r"(?:хаха|ахах|хехе|лол|смешно|шутк|\)\)+)",
    re.IGNORECASE,
)
CHALLENGE_CUES = re.compile(
    r"\b(?:однако|не согласен|не согласна|почему|разве|спорно|возраж)\b",
    re.IGNORECASE,
)


def _eligible_ids(session: Session, corpus_id: str, snapshot_id: str) -> set[str]:
    suppressed = suppressed_participant_ids(session, corpus_id, snapshot_id)
    people = session.execute(
        select(Participant.id).where(Participant.corpus_id == corpus_id)
    ).scalars()
    return {pid for pid in people if pid not in suppressed}


def _empty_day() -> dict[str, Any]:
    return {
        "messages": 0.0,
        "own_words": 0.0,
        "longform": 0.0,
        "bridge": 0.0,
        "seeded": 0.0,
        "repair": 0.0,
        "humor": 0.0,
        "challenge": 0.0,
        "lemmas": set(),
    }


def _person_day_stats(
    session: Session, corpus_id: str, snapshot_id: str, eligible: set[str]
) -> dict[str, dict[int, dict[str, Any]]]:
    facts = {
        row.message_id: row
        for row in session.execute(
            select(LabMessageFact).where(
                LabMessageFact.corpus_id == corpus_id,
                LabMessageFact.snapshot_id == snapshot_id,
            )
        ).scalars()
    }
    scan = [
        row
        for row in scan_lab_rows(session, corpus_id, snapshot_id)
        if row.sender_id is not None and row.sender_id in eligible and not row.forwarded
    ]
    by_ext: dict[tuple[str, str], str] = {}
    for row in scan:
        by_ext[(row.conversation_id, row.external_id)] = row.sender_id or ""
    replied_to: set[tuple[str, str]] = set()
    for row in scan:
        if not row.reply_to_external_id:
            continue
        parent_sender = by_ext.get((row.conversation_id, row.reply_to_external_id))
        if parent_sender and parent_sender != row.sender_id:
            replied_to.add((row.conversation_id, row.reply_to_external_id))
    stats: dict[str, dict[int, dict[str, Any]]] = defaultdict(dict)
    for row in scan:
        fact = facts.get(row.message_id)
        if fact is None or row.sender_id is None:
            continue
        day = int(fact.activity_day)
        bucket = stats[row.sender_id].setdefault(day, _empty_day())
        bucket["messages"] += 1.0
        bucket["own_words"] += float(fact.own_words)
        if fact.own_words >= 40:
            bucket["longform"] += 1.0
        own = nfc(row.own)
        if REPAIR_CUES.search(own):
            bucket["repair"] += 1.0
        if HUMOR_CUES.search(own):
            bucket["humor"] += 1.0
        if CHALLENGE_CUES.search(own) or "?" in own:
            bucket["challenge"] += 1.0
        if row.reply_to_external_id:
            parent_sender = by_ext.get((row.conversation_id, row.reply_to_external_id))
            if parent_sender and parent_sender != row.sender_id:
                bucket["bridge"] += 1.0
        if (row.conversation_id, row.external_id) in replied_to:
            bucket["seeded"] += 1.0
        for token in tokenize(own):
            bucket["lemmas"].add(lemma_of(token.casefold()))
    return stats


def _aggregate_days(
    day_map: dict[int, dict[str, Any]], sampled_days: list[int]
) -> dict[str, Any]:
    totals = _empty_day()
    for day in sampled_days:
        bucket = day_map[day]
        totals["messages"] += bucket["messages"]
        totals["own_words"] += bucket["own_words"]
        totals["longform"] += bucket["longform"]
        totals["bridge"] += bucket["bridge"]
        totals["seeded"] += bucket["seeded"]
        totals["repair"] += bucket["repair"]
        totals["humor"] += bucket["humor"]
        totals["challenge"] += bucket["challenge"]
        totals["lemmas"].update(bucket["lemmas"])
    totals["days"] = float(len(sampled_days))
    return totals


def _raw_rate(stats: dict[str, Any], archetype: str) -> float | None:
    days = float(stats["days"])
    messages = float(stats["messages"])
    if days <= 0 or messages <= 0:
        return None
    if archetype == "consistency_anchor":
        return min(1.0, messages / max(days * 4.0, 1.0))
    if archetype == "deep_explainer":
        return float(stats["longform"]) / messages
    if archetype == "lexical_innovator":
        words = float(stats["own_words"])
        if words <= 0:
            return None
        return min(1.0, len(stats["lemmas"]) / words)
    if archetype == "bridge_broker":
        return float(stats["bridge"]) / messages
    if archetype == "catalyst_seeder":
        return float(stats["seeded"]) / messages
    if archetype == "peacemaker_repairer":
        return float(stats["repair"]) / messages
    if archetype == "humor_spark":
        return float(stats["humor"]) / messages
    if archetype == "constructive_challenger":
        return float(stats["challenge"]) / messages
    return None


def _empirical_bayes(
    rates: dict[str, float], days: dict[str, int]
) -> dict[str, tuple[float, float]]:
    if not rates:
        return {}
    values = np.asarray(list(rates.values()), dtype=float)
    mu = float(np.mean(values))
    tau2 = float(np.var(values, ddof=1)) if values.size > 1 else 0.0
    out: dict[str, tuple[float, float]] = {}
    for person_id, rate in rates.items():
        n_u = max(days[person_id], 1)
        sigma2 = rate * (1.0 - rate) / n_u if 0.0 <= rate <= 1.0 else (1.0 / n_u)
        if tau2 <= 0.0:
            out[person_id] = (mu, 0.0)
            continue
        weight = tau2 / (tau2 + sigma2)
        theta = weight * rate + (1.0 - weight) * mu
        out[person_id] = (theta, weight)
    return out


def _rankogram(
    day_stats: dict[str, dict[int, dict[str, Any]]],
    ranked_days: dict[str, int],
    archetype: str,
    *,
    seed: bytes,
    draws: int = BOOTSTRAP_DRAWS,
) -> dict[str, dict[str, Any]]:
    people = sorted(ranked_days)
    k = len(people)
    if k == 0:
        return {}
    rng = rng_from_seed(seed)
    counts = {person_id: np.zeros(k, dtype=float) for person_id in people}
    day_ids = {person_id: sorted(day_stats[person_id]) for person_id in people}
    for _ in range(draws):
        rates: dict[str, float] = {}
        for person_id in people:
            ids = day_ids[person_id]
            sampled = [ids[int(rng.integers(0, len(ids)))] for _ in ids]
            aggregated = _aggregate_days(day_stats[person_id], sampled)
            rate = _raw_rate(aggregated, archetype)
            rates[person_id] = 0.0 if rate is None else float(rate)
        shrunk = _empirical_bayes(rates, ranked_days)
        sampled_theta = np.asarray(
            [shrunk[person_id][0] for person_id in people], dtype=float
        )
        order = np.argsort(-sampled_theta, kind="mergesort")
        ranks = np.empty(k, dtype=int)
        ranks[order] = np.arange(1, k + 1)
        for index, person_id in enumerate(people):
            counts[person_id][ranks[index] - 1] += 1.0
    result: dict[str, dict[str, Any]] = {}
    for person_id in people:
        probs = counts[person_id] / draws
        rankogram = {str(rank): float(probs[rank - 1]) for rank in range(1, k + 1)}
        sucra = (
            1.0
            if k == 1
            else float(sum(float(np.sum(probs[:rank])) for rank in range(1, k)) / (k - 1))
        )
        cdf = np.cumsum(probs)
        low_rank = int(np.searchsorted(cdf, 0.05) + 1)
        high_rank = int(np.searchsorted(cdf, 0.95) + 1)
        p_top3 = float(np.sum(probs[: min(3, k)]))
        result[person_id] = {
            "rankogram": rankogram,
            "sucra": sucra,
            "rank_ci_low": float(low_rank),
            "rank_ci_high": float(min(high_rank, k)),
            "p_top3": p_top3,
        }
    return result


def _assign_tiers(board: dict[str, dict[str, Any]]) -> dict[str, str]:
    people = sorted(board)
    tiers: dict[str, str] = {}
    for person_id in people:
        low = board[person_id]["rank_ci_low"]
        high = board[person_id]["rank_ci_high"]
        overlap = False
        for other in people:
            if other == person_id:
                continue
            other_low = board[other]["rank_ci_low"]
            other_high = board[other]["rank_ci_high"]
            if not (high < other_low or other_high < low):
                overlap = True
                break
        if overlap:
            tiers[person_id] = "overlap"
        elif high <= 3:
            tiers[person_id] = "A"
        elif low >= max(1, len(people) - 2):
            tiers[person_id] = "C"
        else:
            tiers[person_id] = "B"
    return tiers


def compute_rank_estimates(
    session: Session, corpus_id: str, snapshot_id: str, run_id: str
) -> int:
    session.execute(
        delete(LabRankEstimate).where(
            LabRankEstimate.corpus_id == corpus_id,
            LabRankEstimate.snapshot_id == snapshot_id,
            LabRankEstimate.run_id == run_id,
        )
    )
    eligible = _eligible_ids(session, corpus_id, snapshot_id)
    day_stats = _person_day_stats(session, corpus_id, snapshot_id, eligible)
    written = 0
    for archetype in ARCHETYPE_KEYS:
        ranked_rates: dict[str, float] = {}
        ranked_days: dict[str, int] = {}
        little: list[str] = []
        observed: dict[str, dict[str, Any]] = {}
        for person_id in sorted(day_stats):
            day_ids = sorted(day_stats[person_id])
            n_days = len(day_ids)
            aggregated = _aggregate_days(day_stats[person_id], day_ids)
            observed[person_id] = aggregated
            rate = _raw_rate(aggregated, archetype)
            if n_days < MIN_DAYS or rate is None:
                little.append(person_id)
                continue
            ranked_rates[person_id] = float(rate)
            ranked_days[person_id] = n_days
        shrunk = _empirical_bayes(ranked_rates, ranked_days)
        board = _rankogram(
            day_stats,
            ranked_days,
            archetype,
            seed=seed_bytes(run_id, archetype, "rankogram"),
        )
        tiers = _assign_tiers(board) if board else {}
        for person_id in little:
            session.add(
                LabRankEstimate(
                    id=profile_new_id(),
                    corpus_id=corpus_id,
                    run_id=run_id,
                    snapshot_id=snapshot_id,
                    participant_id=person_id,
                    archetype_key=archetype,
                    n_days=len(day_stats[person_id]),
                    raw_rate=finite_or_none(_raw_rate(observed[person_id], archetype)),
                    shrunk_theta=None,
                    shrink_weight=None,
                    sucra=None,
                    rank_ci_low=None,
                    rank_ci_high=None,
                    tier=None,
                    p_top3=None,
                    rankogram=None,
                    state="little_data",
                    evidence={
                        "caveat": E4_ROLE_CAVEAT,
                        "denominator": "active_days",
                        "label": "мало данных",
                        "bootstrap": "day",
                        "draws": BOOTSTRAP_DRAWS,
                    },
                )
            )
            written += 1
        for person_id in sorted(ranked_rates):
            theta, weight = shrunk[person_id]
            info = board[person_id]
            session.add(
                LabRankEstimate(
                    id=profile_new_id(),
                    corpus_id=corpus_id,
                    run_id=run_id,
                    snapshot_id=snapshot_id,
                    participant_id=person_id,
                    archetype_key=archetype,
                    n_days=ranked_days[person_id],
                    raw_rate=finite_or_none(ranked_rates[person_id]),
                    shrunk_theta=finite_or_none(theta),
                    shrink_weight=finite_or_none(weight),
                    sucra=finite_or_none(info["sucra"]),
                    rank_ci_low=finite_or_none(info["rank_ci_low"]),
                    rank_ci_high=finite_or_none(info["rank_ci_high"]),
                    tier=tiers.get(person_id),
                    p_top3=finite_or_none(info["p_top3"]),
                    rankogram=info["rankogram"],
                    state="shown",
                    evidence={
                        "caveat": E4_ROLE_CAVEAT,
                        "denominator": "active_days",
                        "n_days": ranked_days[person_id],
                        "bootstrap": "day",
                        "draws": BOOTSTRAP_DRAWS,
                    },
                )
            )
            written += 1
    session.flush()
    return written


def read_rank_board(
    session: Session, corpus_id: str, snapshot_id: str, run_id: str, archetype_key: str
) -> list[dict[str, Any]]:
    suppressed = suppressed_participant_ids(session, corpus_id, snapshot_id)
    rows = session.execute(
        select(LabRankEstimate)
        .where(
            LabRankEstimate.corpus_id == corpus_id,
            LabRankEstimate.snapshot_id == snapshot_id,
            LabRankEstimate.run_id == run_id,
            LabRankEstimate.archetype_key == archetype_key,
        )
        .order_by(LabRankEstimate.participant_id.asc())
    ).scalars()
    payload = []
    for row in rows:
        if row.participant_id in suppressed:
            continue
        item = {
            "id": row.id,
            "participant_id": row.participant_id,
            "archetype_key": row.archetype_key,
            "n_days": row.n_days,
            "raw_rate": row.raw_rate,
            "shrunk_theta": row.shrunk_theta,
            "shrink_weight": row.shrink_weight,
            "sucra": row.sucra,
            "rank_ci_low": row.rank_ci_low,
            "rank_ci_high": row.rank_ci_high,
            "tier": row.tier,
            "p_top3": row.p_top3,
            "rankogram": row.rankogram,
            "state": row.state,
            "evidence": row.evidence or {"caveat": E4_ROLE_CAVEAT},
        }
        payload.append(sanitize_lab_payload(item))
    return payload

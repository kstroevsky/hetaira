"""Bradley–Terry reply-uptake board. Archive engagement, never power or worth."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from typing import Any

import numpy as np
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from chat_rules.messages import ChatMessage

from ..models import Participant
from ..models_profiles import LabBtScore, LabMessageFact
from ..models_profiles import new_id as profile_new_id
from ..shared_rules.talks import group_talks
from .facts import scan_lab_rows
from .gate import (
    finite_or_none,
    intervals_overlap,
    require_snapshot,
    require_submodule,
    rng_from_seed,
    sanitize_lab_payload,
    seed_bytes,
    suppressed_participant_ids,
)

MIN_DAYS = 20
BOARD_KEY = "uptake"
L2_REG = 0.05
MM_ITERS = 80
BOOTSTRAP_DRAWS = 1000
BT_ALGORITHM = "newman_2023_directed_ridge_once"
BT_DELTA_TOL = 1e-12
BT_LOGLIK_TOL = 1e-10
_QUOTE_MARKS = ("«", "»", '"')
BT_CAVEAT = (
    "Это доска ответного подхвата реплик в этом архиве, не власть, не влияние "
    "и не оценка человека."
)


def _eligible_ids(session: Session, corpus_id: str, snapshot_id: str) -> set[str]:
    suppressed = suppressed_participant_ids(session, corpus_id, snapshot_id)
    people = session.execute(
        select(Participant.id).where(Participant.corpus_id == corpus_id)
    ).scalars()
    return {pid for pid in people if pid not in suppressed}


def _person_days(
    session: Session, corpus_id: str, snapshot_id: str, eligible: set[str]
) -> dict[str, set[int]]:
    facts = {
        row.message_id: row
        for row in session.execute(
            select(LabMessageFact).where(
                LabMessageFact.corpus_id == corpus_id,
                LabMessageFact.snapshot_id == snapshot_id,
            )
        ).scalars()
    }
    days: dict[str, set[int]] = defaultdict(set)
    for row in scan_lab_rows(session, corpus_id, snapshot_id):
        if row.sender_id is None or row.sender_id not in eligible:
            continue
        fact = facts.get(row.message_id)
        if fact is None:
            continue
        days[row.sender_id].add(int(fact.activity_day))
    return days


def _talk_continuation_targets(rows: list[Any]) -> dict[str, str]:
    """Map a later distinct sender to the prior speaker in the same talk."""
    by_conv: dict[str, list[Any]] = defaultdict(list)
    for row in rows:
        by_conv[row.conversation_id].append(row)
    targets: dict[str, str] = {}
    for conv_rows in by_conv.values():
        by_external = {row.external_id: row for row in conv_rows}
        messages = [
            ChatMessage(
                id=row.external_id,
                sender=row.sender_id,
                at=row.sent_at,
                text=row.own or row.text,
                reply_to=row.reply_to_external_id,
            )
            for row in conv_rows
        ]
        for talk in group_talks(messages):
            seen: list[str] = []
            for external_id in talk.message_ids:
                row = by_external.get(external_id)
                if row is None or row.sender_id is None:
                    continue
                prior_distinct = next(
                    (sender for sender in reversed(seen) if sender != row.sender_id),
                    None,
                )
                if prior_distinct is not None:
                    targets[row.message_id] = prior_distinct
                seen.append(row.sender_id)
    return targets


def collect_uptake_comparisons(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    eligible: set[str],
    days: dict[str, set[int]] | None = None,
) -> tuple[list[tuple[str, str]], dict[str, int]]:
    """Return (winner, loser) pairs from co-active reply/quote/topic uptake."""
    facts = {
        row.message_id: row
        for row in session.execute(
            select(LabMessageFact).where(
                LabMessageFact.corpus_id == corpus_id,
                LabMessageFact.snapshot_id == snapshot_id,
            )
        ).scalars()
    }
    if days is None:
        days = _person_days(session, corpus_id, snapshot_id, eligible)
    rows = [
        row
        for row in scan_lab_rows(session, corpus_id, snapshot_id)
        if row.sender_id is not None and row.sender_id in eligible
    ]
    by_external = {(row.conversation_id, row.external_id): row for row in rows}
    talk_prior = _talk_continuation_targets(rows)
    replies: dict[tuple[str, str], int] = defaultdict(int)
    previous_by_conv: dict[str, Any] = {}
    for row in rows:
        fact = facts.get(row.message_id)
        prior = previous_by_conv.get(row.conversation_id)
        previous_by_conv[row.conversation_id] = row
        if fact is None or row.sender_id is None:
            continue
        day = int(fact.activity_day)
        target_id: str | None = None
        if row.reply_to_external_id:
            target = by_external.get((row.conversation_id, row.reply_to_external_id))
            if target is not None:
                target_id = target.sender_id
        elif (
            prior is not None
            and prior.sender_id
            and any(mark in row.text for mark in _QUOTE_MARKS)
        ):
            target_id = prior.sender_id
        else:
            target_id = talk_prior.get(row.message_id)
        if target_id is None or target_id == row.sender_id or target_id not in eligible:
            continue
        if day not in days.get(row.sender_id, set()) or day not in days.get(target_id, set()):
            continue
        replies[(row.sender_id, target_id)] += 1
    people = sorted(eligible)
    comparisons: list[tuple[str, str]] = []
    n_comp: dict[str, int] = defaultdict(int)
    for i, left in enumerate(people):
        for right in people[i + 1 :]:
            if not (days.get(left, set()) & days.get(right, set())):
                continue
            left_got = replies.get((right, left), 0)
            right_got = replies.get((left, right), 0)
            total = left_got + right_got
            if total <= 0:
                continue
            n_comp[left] += total
            n_comp[right] += total
            if left_got > right_got:
                comparisons.extend([(left, right)] * (left_got - right_got))
            elif right_got > left_got:
                comparisons.extend([(right, left)] * (right_got - left_got))
    return comparisons, dict(n_comp)


@dataclass(frozen=True, slots=True)
class BradleyTerryFit:
    scores: dict[str, float]
    iterations: int
    max_abs_delta: float
    loglik: float
    converged: bool
    algorithm: str
    identified: bool
    identification: str


def _directed_wins(
    people: list[str],
    comparisons: list[tuple[str, str]],
) -> tuple[list[str], dict[str, int], np.ndarray]:
    ids = list(people)
    index = {pid: i for i, pid in enumerate(ids)}
    n = len(ids)
    wins = np.zeros((n, n), dtype=float)
    for winner, loser in comparisons:
        if winner not in index or loser not in index or winner == loser:
            continue
        wins[index[winner], index[loser]] += 1.0
    return ids, index, wins


def _ridge_once(observed: np.ndarray, l2: float) -> np.ndarray:
    n = int(observed.shape[0])
    wins = observed.copy()
    if n <= 1 or l2 == 0.0:
        return wins
    ridge = l2 / 2.0
    for i in range(n):
        for j in range(n):
            if i != j:
                wins[i, j] += ridge
    return wins


def _strongly_connected(wins: np.ndarray) -> bool:
    n = int(wins.shape[0])
    if n <= 1:
        return True
    graph = wins > 0.0
    np.fill_diagonal(graph, False)

    def _reachable(start: int, adjacency: np.ndarray) -> set[int]:
        seen = {start}
        stack = [start]
        while stack:
            node = stack.pop()
            for nxt in range(n):
                if adjacency[node, nxt] and nxt not in seen:
                    seen.add(nxt)
                    stack.append(nxt)
        return seen

    if len(_reachable(0, graph)) != n:
        return False
    return len(_reachable(0, graph.T)) == n


def _bt_loglik(wins: np.ndarray, pi: np.ndarray) -> float:
    safe = np.maximum(pi, 1e-300)
    pair = safe[:, None] + safe[None, :]
    with np.errstate(divide="ignore", invalid="ignore"):
        terms = wins * (np.log(safe)[:, None] - np.log(pair))
    np.fill_diagonal(terms, 0.0)
    return float(np.nansum(terms))


def _l1_normalize(pi: np.ndarray) -> np.ndarray:
    total = float(np.sum(pi))
    if total <= 0.0:
        n = int(pi.shape[0])
        return np.full(n, 1.0 / max(n, 1), dtype=float)
    return pi / total


def fit_bradley_terry_fit(
    people: list[str],
    comparisons: list[tuple[str, str]],
    *,
    l2: float = L2_REG,
    iters: int = MM_ITERS,
) -> BradleyTerryFit:
    ids, index, observed = _directed_wins(people, comparisons)
    n = len(ids)
    if n == 0:
        return BradleyTerryFit(
            scores={},
            iterations=0,
            max_abs_delta=0.0,
            loglik=0.0,
            converged=True,
            algorithm=BT_ALGORITHM,
            identified=True,
            identification="empty",
        )
    if n == 1:
        return BradleyTerryFit(
            scores={ids[0]: 1.0},
            iterations=0,
            max_abs_delta=0.0,
            loglik=0.0,
            converged=True,
            algorithm=BT_ALGORITHM,
            identified=True,
            identification="singleton",
        )
    observed_connected = _strongly_connected(observed)
    wins = _ridge_once(observed, l2)
    pi = np.full(n, 1.0 / n, dtype=float)
    last_loglik = _bt_loglik(wins, pi)
    max_abs_delta = 0.0
    converged = False
    used = 0
    for step in range(max(iters, 0)):
        nxt = pi.copy()
        for i in range(n):
            pair = nxt[i] + nxt
            pair[i] = 1.0
            numer = float(np.sum(wins[i, :] * nxt / pair))
            denom = float(np.sum(wins[:, i] / pair))
            nxt[i] = numer / denom if denom > 0.0 else nxt[i]
        nxt = _l1_normalize(nxt)
        max_abs_delta = float(np.max(np.abs(nxt - pi)))
        loglik = _bt_loglik(wins, nxt)
        used = step + 1
        pi = nxt
        delta_ll = abs(loglik - last_loglik)
        last_loglik = loglik
        if max_abs_delta < BT_DELTA_TOL or delta_ll < BT_LOGLIK_TOL:
            converged = True
            break
    identification = "identified" if observed_connected else "regularized_disconnected"
    return BradleyTerryFit(
        scores={pid: float(pi[index[pid]]) for pid in ids},
        iterations=used,
        max_abs_delta=max_abs_delta,
        loglik=float(last_loglik),
        converged=converged,
        algorithm=BT_ALGORITHM,
        identified=observed_connected,
        identification=identification,
    )


def fit_bradley_terry(
    people: list[str],
    comparisons: list[tuple[str, str]],
    *,
    l2: float = L2_REG,
    iters: int = MM_ITERS,
) -> dict[str, float]:
    return fit_bradley_terry_fit(people, comparisons, l2=l2, iters=iters).scores


def _rank_map(scores: dict[str, float]) -> dict[str, int]:
    ordered = sorted(scores, key=lambda pid: (-scores[pid], pid))
    return {pid: rank for rank, pid in enumerate(ordered, start=1)}


def bootstrap_bt(
    people: list[str],
    comparisons: list[tuple[str, str]],
    *,
    seed: bytes,
    draws: int = BOOTSTRAP_DRAWS,
) -> dict[str, dict[str, float | None]]:
    point = fit_bradley_terry(people, comparisons)
    ranks = _rank_map(point)
    if not comparisons:
        return {
            pid: {
                "pi": finite_or_none(point.get(pid)),
                "pi_low": finite_or_none(point.get(pid)),
                "pi_high": finite_or_none(point.get(pid)),
                "rank_low": float(ranks[pid]),
                "rank_high": float(ranks[pid]),
            }
            for pid in people
        }
    rng = rng_from_seed(seed)
    pi_draws: dict[str, list[float]] = {pid: [] for pid in people}
    rank_draws: dict[str, list[float]] = {pid: [] for pid in people}
    n = len(comparisons)
    array = list(comparisons)
    for _ in range(draws):
        picked = [array[int(rng.integers(0, n))] for _ in range(n)]
        fitted = fit_bradley_terry(people, picked)
        drawn_ranks = _rank_map(fitted)
        for pid in people:
            pi_draws[pid].append(float(fitted[pid]))
            rank_draws[pid].append(float(drawn_ranks[pid]))
    out: dict[str, dict[str, float | None]] = {}
    for pid in people:
        pi_arr = np.asarray(pi_draws[pid], dtype=float)
        rank_arr = np.asarray(rank_draws[pid], dtype=float)
        out[pid] = {
            "pi": finite_or_none(point[pid]),
            "pi_low": finite_or_none(float(np.quantile(pi_arr, 0.05, method="linear"))),
            "pi_high": finite_or_none(float(np.quantile(pi_arr, 0.95, method="linear"))),
            "rank_low": finite_or_none(float(np.quantile(rank_arr, 0.05, method="linear"))),
            "rank_high": finite_or_none(float(np.quantile(rank_arr, 0.95, method="linear"))),
        }
    parent = {pid: pid for pid in people}

    def _find(pid: str) -> str:
        while parent[pid] != pid:
            parent[pid] = parent[parent[pid]]
            pid = parent[pid]
        return pid

    def _union(left: str, right: str) -> None:
        root_left, root_right = _find(left), _find(right)
        if root_left != root_right:
            parent[root_right] = root_left

    for index, left in enumerate(people):
        for right in people[index + 1 :]:
            if intervals_overlap(
                out[left]["pi_low"],
                out[left]["pi_high"],
                out[right]["pi_low"],
                out[right]["pi_high"],
            ):
                _union(left, right)
    groups: dict[str, list[str]] = defaultdict(list)
    for pid in people:
        groups[_find(pid)].append(pid)
    for members in groups.values():
        lows = [out[pid]["rank_low"] for pid in members if out[pid]["rank_low"] is not None]
        highs = [out[pid]["rank_high"] for pid in members if out[pid]["rank_high"] is not None]
        if not lows or not highs:
            continue
        band_low = min(lows)
        band_high = max(highs)
        for pid in members:
            out[pid]["rank_low"] = band_low
            out[pid]["rank_high"] = band_high
    return out


def compute_bt_scores(
    session: Session, corpus_id: str, snapshot_id: str, run_id: str
) -> int:
    require_submodule(session, corpus_id, "bradley_terry")
    require_snapshot(session, corpus_id, snapshot_id)
    session.execute(
        delete(LabBtScore).where(
            LabBtScore.corpus_id == corpus_id,
            LabBtScore.snapshot_id == snapshot_id,
            LabBtScore.run_id == run_id,
        )
    )
    eligible = _eligible_ids(session, corpus_id, snapshot_id)
    days = _person_days(session, corpus_id, snapshot_id, eligible)
    ranked = sorted(pid for pid in eligible if len(days.get(pid, ())) >= MIN_DAYS)
    little = sorted(pid for pid in eligible if pid not in set(ranked) and days.get(pid))
    comparisons, n_comp = collect_uptake_comparisons(
        session, corpus_id, snapshot_id, set(ranked), days
    )
    fitted = (
        bootstrap_bt(
            ranked,
            comparisons,
            seed=seed_bytes(run_id, corpus_id, snapshot_id, BOARD_KEY),
        )
        if ranked
        else {}
    )
    written = 0
    for pid in little:
        session.add(
            LabBtScore(
                id=profile_new_id(),
                corpus_id=corpus_id,
                run_id=run_id,
                snapshot_id=snapshot_id,
                participant_id=pid,
                board_key=BOARD_KEY,
                pi=None,
                rank_low=None,
                rank_high=None,
                n_comparisons=0,
                state="little_data",
            )
        )
        written += 1
    for pid in ranked:
        info = fitted[pid]
        session.add(
            LabBtScore(
                id=profile_new_id(),
                corpus_id=corpus_id,
                run_id=run_id,
                snapshot_id=snapshot_id,
                participant_id=pid,
                board_key=BOARD_KEY,
                pi=info["pi"],
                rank_low=info["rank_low"],
                rank_high=info["rank_high"],
                n_comparisons=int(n_comp.get(pid, 0)),
                state="shown",
            )
        )
        written += 1
    session.flush()
    return written


def read_bt_board(
    session: Session, corpus_id: str, snapshot_id: str, run_id: str
) -> list[dict[str, Any]]:
    require_submodule(session, corpus_id, "bradley_terry")
    suppressed = suppressed_participant_ids(session, corpus_id, snapshot_id)
    rows = session.execute(
        select(LabBtScore)
        .where(
            LabBtScore.corpus_id == corpus_id,
            LabBtScore.snapshot_id == snapshot_id,
            LabBtScore.run_id == run_id,
            LabBtScore.board_key == BOARD_KEY,
        )
        .order_by(LabBtScore.participant_id.asc())
    ).scalars()
    payload = []
    for row in rows:
        if row.participant_id in suppressed:
            continue
        item = {
            "id": row.id,
            "participant_id": row.participant_id,
            "board_key": row.board_key,
            "pi": row.pi,
            "pi_note": "reply_uptake",
            "rank_low": row.rank_low,
            "rank_high": row.rank_high,
            "n_comparisons": row.n_comparisons,
            "state": row.state,
            "caveat": BT_CAVEAT,
            "algorithm": BT_ALGORITHM,
        }
        payload.append(sanitize_lab_payload(item))
    payload.sort(
        key=lambda item: (
            0 if item["state"] == "shown" else 1,
            -(item["pi"] or 0.0),
            item["participant_id"],
        )
    )
    return payload

"""Cutler–Breiman archetypal analysis. Soft archive corners, never type labels."""

from __future__ import annotations

from collections import defaultdict
from typing import Any

import numpy as np
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ..models import Participant
from ..models_profiles import LabArchetype, LabArchetypeWeight, LabMessageFact
from ..models_profiles import new_id as profile_new_id
from .facts import scan_lab_rows, tokenize
from .frontier_csd import HEDGE_FORMS
from .gate import (
    finite_or_none,
    require_snapshot,
    require_submodule,
    rng_from_seed,
    sanitize_lab_payload,
    seed_bytes,
    suppressed_participant_ids,
)

MIN_DAYS = 20
MIN_PEOPLE = 3
MAX_K = 5
AA_ITERS = 40
PG_STEPS = 60
STABILITY_DRAWS = 24
STABILITY_FLOOR = 0.55
FEATURE_KEYS = (
    "activity",
    "own_words",
    "late_night",
    "reply_share",
    "hedge_rate",
    "i_talk_rate",
)
FEATURE_LABELS_RU = {
    "activity": "больше сообщений в день",
    "own_words": "длиннее свои реплики",
    "late_night": "больше поздних реплик",
    "reply_share": "чаще отвечает в нити",
    "hedge_rate": "чаще смягчает формулировку",
    "i_talk_rate": "чаще говорит от первого лица",
}
AA_CAVEAT = (
    "Это мягкая смесь углов этого архива, не тип личности и не ярлык характера."
)
LATE_NIGHT_HOURS = frozenset(range(0, 6))


def _eligible_ids(session: Session, corpus_id: str, snapshot_id: str) -> set[str]:
    suppressed = suppressed_participant_ids(session, corpus_id, snapshot_id)
    people = session.execute(
        select(Participant.id).where(Participant.corpus_id == corpus_id)
    ).scalars()
    return {pid for pid in people if pid not in suppressed}


def project_simplex(vector: np.ndarray) -> np.ndarray:
    values = np.asarray(vector, dtype=float)
    n = int(values.size)
    if n == 0:
        return values
    ordered = np.sort(values)[::-1]
    cssv = np.cumsum(ordered)
    rho_candidates = np.nonzero(ordered * np.arange(1, n + 1) > (cssv - 1.0))[0]
    if rho_candidates.size == 0:
        out = np.zeros(n, dtype=float)
        out[int(np.argmax(values))] = 1.0
        return out
    rho = int(rho_candidates[-1])
    theta = (cssv[rho] - 1.0) / float(rho + 1)
    projected = np.maximum(values - theta, 0.0)
    total = float(np.sum(projected))
    if total <= 0:
        out = np.zeros(n, dtype=float)
        out[0] = 1.0
        return out
    return projected / total


def simplex_lstsq(archetypes: np.ndarray, point: np.ndarray) -> np.ndarray:
    """Solve min ||Z s - x|| with s on the simplex. archetypes is p × k."""
    z = np.asarray(archetypes, dtype=float)
    x = np.asarray(point, dtype=float)
    k = int(z.shape[1])
    weights = np.full(k, 1.0 / k, dtype=float)
    gram = z.T @ z
    rhs = z.T @ x
    lip = float(np.linalg.norm(gram, ord=2)) + 1e-9
    for _ in range(PG_STEPS):
        grad = gram @ weights - rhs
        weights = project_simplex(weights - grad / lip)
    return weights


def _init_coefficients(matrix: np.ndarray, k: int, rng: np.random.Generator) -> np.ndarray:
    n = int(matrix.shape[0])
    centre = np.mean(matrix, axis=0)
    first = int(np.argmax(np.linalg.norm(matrix - centre, axis=1)))
    chosen = [first]
    while len(chosen) < k:
        best_i = 0
        best_d = -1.0
        for i in range(n):
            if i in chosen:
                continue
            dist = min(float(np.linalg.norm(matrix[i] - matrix[j])) for j in chosen)
            # Tiny deterministic jitter so ties do not depend on hash order.
            dist += float(rng.random()) * 1e-12
            if dist > best_d:
                best_d = dist
                best_i = i
        chosen.append(best_i)
    coeff = np.zeros((n, k), dtype=float)
    for col, row in enumerate(chosen):
        coeff[row, col] = 1.0
    return coeff


def fit_archetypes(
    matrix: np.ndarray, k: int, *, seed: bytes
) -> tuple[np.ndarray, np.ndarray, np.ndarray, float]:
    """Return Z (p × k), S (k × n), C (n × k), RSS. X is n × p."""
    x = np.asarray(matrix, dtype=float)
    n, _p = x.shape
    rng = rng_from_seed(seed)
    coeff = _init_coefficients(x, k, rng)
    weights = np.full((k, n), 1.0 / k, dtype=float)
    archetypes = x.T @ coeff
    for _ in range(AA_ITERS):
        archetypes = x.T @ coeff
        for i in range(n):
            weights[:, i] = simplex_lstsq(archetypes, x[i])
        for col in range(k):
            mass = weights[col]
            total = float(np.sum(mass))
            if total <= 0:
                coeff[:, col] = 0.0
                coeff[int(np.argmax(np.linalg.norm(x - np.mean(x, axis=0), axis=1))), col] = 1.0
            else:
                coeff[:, col] = mass / total
        archetypes = x.T @ coeff
    recon = (archetypes @ weights).T
    rss = float(np.sum((x - recon) ** 2))
    return archetypes, weights, coeff, rss


def _standardize(matrix: np.ndarray) -> np.ndarray:
    centre = np.mean(matrix, axis=0)
    scale = np.std(matrix, axis=0)
    scale = np.where(scale < 1e-9, 1.0, scale)
    return (matrix - centre) / scale


def _match_stability(base: np.ndarray, other: np.ndarray) -> float:
    k = int(base.shape[1])
    used: set[int] = set()
    scores: list[float] = []
    for col in range(k):
        best = -1.0
        best_j = 0
        left = base[:, col]
        left_n = float(np.linalg.norm(left)) + 1e-12
        for j in range(k):
            if j in used:
                continue
            right = other[:, j]
            right_n = float(np.linalg.norm(right)) + 1e-12
            sim = float(np.dot(left, right) / (left_n * right_n))
            if sim > best:
                best = sim
                best_j = j
        used.add(best_j)
        scores.append(best)
    return float(np.mean(scores)) if scores else 0.0


def choose_k(
    matrix: np.ndarray, *, seed: bytes
) -> tuple[int, dict[int, float], dict[int, float], str]:
    n = int(matrix.shape[0])
    max_k = min(MAX_K, n - 1)
    rss_by_k: dict[int, float] = {}
    stab_by_k: dict[int, float] = {}
    if max_k < 2:
        return 0, rss_by_k, stab_by_k, "little_data"
    rng = rng_from_seed(seed)
    chosen = 2
    state = "unstable"
    for k in range(2, max_k + 1):
        _z, _s, _c, rss = fit_archetypes(matrix, k, seed=seed_bytes(seed.hex(), str(k)))
        rss_by_k[k] = rss
        fits: list[float] = []
        base_z, _, _, _ = fit_archetypes(matrix, k, seed=seed_bytes(seed.hex(), str(k), "base"))
        for draw in range(STABILITY_DRAWS):
            idx = rng.integers(0, n, size=n)
            sample = matrix[idx]
            other_z, _, _, _ = fit_archetypes(
                sample, k, seed=seed_bytes(seed.hex(), str(k), str(draw))
            )
            fits.append(_match_stability(base_z, other_z))
        stability = float(np.mean(fits)) if fits else 0.0
        stab_by_k[k] = stability
        if stability >= STABILITY_FLOOR:
            chosen = k
            state = "shown"
    if state != "shown":
        return 0, rss_by_k, stab_by_k, "unstable"
    return chosen, rss_by_k, stab_by_k, state


def _label_ru(loadings: dict[str, float]) -> str:
    ordered = sorted(loadings, key=lambda key: (-abs(loadings[key]), key))
    top = ordered[0]
    phrase = FEATURE_LABELS_RU.get(top, top)
    return f"угол архива: {phrase}"[:120]


def person_feature_matrix(
    session: Session, corpus_id: str, snapshot_id: str, eligible: set[str]
) -> tuple[list[str], np.ndarray, dict[str, int]]:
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
    totals: dict[str, dict[str, float]] = defaultdict(
        lambda: {
            "messages": 0.0,
            "own_words": 0.0,
            "late_night": 0.0,
            "replies": 0.0,
            "hedge": 0.0,
            "i_talk": 0.0,
        }
    )
    for row in scan_lab_rows(session, corpus_id, snapshot_id):
        if row.sender_id is None or row.sender_id not in eligible or row.forwarded:
            continue
        fact = facts.get(row.message_id)
        if fact is None:
            continue
        days[row.sender_id].add(int(fact.activity_day))
        bucket = totals[row.sender_id]
        bucket["messages"] += 1.0
        bucket["own_words"] += float(fact.own_words)
        bucket["i_talk"] += float(fact.i_talk_hits)
        if fact.hour_local is not None and fact.hour_local in LATE_NIGHT_HOURS:
            bucket["late_night"] += 1.0
        if row.reply_to_external_id:
            bucket["replies"] += 1.0
        tokens = [token.casefold() for token in tokenize(row.own)]
        bucket["hedge"] += float(sum(1 for token in tokens if token in HEDGE_FORMS))
    people = sorted(pid for pid in eligible if len(days.get(pid, ())) >= MIN_DAYS)
    rows = []
    day_counts = {pid: len(days[pid]) for pid in people}
    for pid in people:
        bucket = totals[pid]
        n_days = max(len(days[pid]), 1)
        messages = max(bucket["messages"], 1.0)
        words = max(bucket["own_words"], 1.0)
        rows.append(
            [
                bucket["messages"] / n_days,
                bucket["own_words"] / n_days,
                bucket["late_night"] / messages,
                bucket["replies"] / messages,
                bucket["hedge"] / words,
                bucket["i_talk"] / words,
            ]
        )
    matrix = np.asarray(rows, dtype=float) if rows else np.zeros((0, len(FEATURE_KEYS)))
    return people, matrix, day_counts


def compute_archetypes(
    session: Session, corpus_id: str, snapshot_id: str, run_id: str
) -> int:
    require_submodule(session, corpus_id, "cutler_breiman")
    require_snapshot(session, corpus_id, snapshot_id)
    session.execute(
        delete(LabArchetypeWeight).where(
            LabArchetypeWeight.corpus_id == corpus_id,
            LabArchetypeWeight.snapshot_id == snapshot_id,
            LabArchetypeWeight.run_id == run_id,
        )
    )
    session.execute(
        delete(LabArchetype).where(
            LabArchetype.corpus_id == corpus_id,
            LabArchetype.snapshot_id == snapshot_id,
            LabArchetype.run_id == run_id,
        )
    )
    eligible = _eligible_ids(session, corpus_id, snapshot_id)
    people, raw, _days = person_feature_matrix(session, corpus_id, snapshot_id, eligible)
    written = 0
    if len(people) < MIN_PEOPLE or raw.shape[0] < MIN_PEOPLE:
        session.add(
            LabArchetype(
                id=profile_new_id(),
                corpus_id=corpus_id,
                run_id=run_id,
                snapshot_id=snapshot_id,
                archetype_index=0,
                label_ru="мало данных для углов архива",
                feature_loadings={"caveat": AA_CAVEAT, "features": list(FEATURE_KEYS)},
                stability=None,
                state="little_data",
            )
        )
        session.flush()
        return 1
    matrix = _standardize(raw)
    seed = seed_bytes(run_id, corpus_id, snapshot_id, "aa")
    k, rss_by_k, stab_by_k, state = choose_k(matrix, seed=seed)
    if state != "shown" or k < 2:
        dropped = "unstable" if state == "unstable" else "little_data"
        session.add(
            LabArchetype(
                id=profile_new_id(),
                corpus_id=corpus_id,
                run_id=run_id,
                snapshot_id=snapshot_id,
                archetype_index=0,
                label_ru=(
                    "неустойчивые углы архива отброшены"
                    if dropped == "unstable"
                    else "мало данных для углов архива"
                ),
                feature_loadings=sanitize_lab_payload(
                    {
                        "caveat": AA_CAVEAT,
                        "k_dropped": True,
                        "rss_by_k": {
                            str(key): finite_or_none(val) for key, val in rss_by_k.items()
                        },
                        "stability_by_k": {
                            str(key): finite_or_none(val) for key, val in stab_by_k.items()
                        },
                    }
                ),
                stability=None,
                state=dropped,
            )
        )
        session.flush()
        return 1
    archetypes, weights, _coeff, rss = fit_archetypes(matrix, k, seed=seed)
    for col in range(k):
        loadings = {
            FEATURE_KEYS[i]: float(archetypes[i, col]) for i in range(len(FEATURE_KEYS))
        }
        payload = sanitize_lab_payload(
            {
                "features": loadings,
                "rss": finite_or_none(rss),
                "rss_by_k": {str(key): finite_or_none(val) for key, val in rss_by_k.items()},
                "stability_by_k": {
                    str(key): finite_or_none(val) for key, val in stab_by_k.items()
                },
                "caveat": AA_CAVEAT,
                "k": k,
            }
        )
        session.add(
            LabArchetype(
                id=profile_new_id(),
                corpus_id=corpus_id,
                run_id=run_id,
                snapshot_id=snapshot_id,
                archetype_index=col,
                label_ru=_label_ru(loadings),
                feature_loadings=payload,
                stability=finite_or_none(stab_by_k.get(k)),
                state=state,
            )
        )
        written += 1
    for i, pid in enumerate(people):
        column = weights[:, i]
        column = project_simplex(column)
        for col in range(k):
            session.add(
                LabArchetypeWeight(
                    id=profile_new_id(),
                    corpus_id=corpus_id,
                    run_id=run_id,
                    snapshot_id=snapshot_id,
                    participant_id=pid,
                    archetype_index=col,
                    weight=float(column[col]),
                )
            )
    session.flush()
    return written


def read_archetypes(
    session: Session, corpus_id: str, snapshot_id: str, run_id: str
) -> dict[str, Any]:
    require_submodule(session, corpus_id, "cutler_breiman")
    suppressed = suppressed_participant_ids(session, corpus_id, snapshot_id)
    archetypes = list(
        session.execute(
            select(LabArchetype)
            .where(
                LabArchetype.corpus_id == corpus_id,
                LabArchetype.snapshot_id == snapshot_id,
                LabArchetype.run_id == run_id,
            )
            .order_by(LabArchetype.archetype_index.asc())
        ).scalars()
    )
    weights = list(
        session.execute(
            select(LabArchetypeWeight)
            .where(
                LabArchetypeWeight.corpus_id == corpus_id,
                LabArchetypeWeight.snapshot_id == snapshot_id,
                LabArchetypeWeight.run_id == run_id,
            )
            .order_by(
                LabArchetypeWeight.participant_id.asc(),
                LabArchetypeWeight.archetype_index.asc(),
            )
        ).scalars()
    )
    corners = []
    for row in archetypes:
        corners.append(
            sanitize_lab_payload(
                {
                    "archetype_index": row.archetype_index,
                    "label_ru": row.label_ru,
                    "feature_loadings": row.feature_loadings,
                    "stability": row.stability,
                    "state": row.state,
                    "caveat": AA_CAVEAT,
                }
            )
        )
    mixtures: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in weights:
        if row.participant_id in suppressed:
            continue
        mixtures[row.participant_id].append(
            {"archetype_index": row.archetype_index, "weight": row.weight}
        )
    people = []
    for pid in sorted(mixtures):
        items = mixtures[pid]
        people.append(
            sanitize_lab_payload(
                {
                    "participant_id": pid,
                    "weights": items,
                    "weight_sum": float(sum(item["weight"] for item in items)),
                    "caveat": AA_CAVEAT,
                }
            )
        )
    return sanitize_lab_payload({"corners": corners, "people": people, "caveat": AA_CAVEAT})

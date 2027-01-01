"""Signed-triad balance from owner-verified hard stance only. Cue-only signs stay out."""

from __future__ import annotations

from collections import defaultdict
from itertools import combinations
from typing import Any

import numpy as np
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ..models import Participant
from ..models_profiles import LabMessageFact, SignedTriadDiagnostic
from ..models_profiles import new_id as profile_new_id
from ..tone.stance import (
    HARD_NEG,
    HARD_POS,
    StanceSnapshotContext,
    build_stance_snapshot_context,
    pair_signs,
)
from ..tone.voice import load_rows, owner_readings
from .gate import (
    finite_or_none,
    require_snapshot,
    require_submodule,
    rng_from_seed,
    sanitize_lab_payload,
    seed_bytes,
    suppressed_participant_ids,
)

PERMUTATIONS = 1000
BOOTSTRAP_DRAWS = 1000
TRIANGLE_FLOOR = 30
BALANCE_CAVEAT = (
    "Баланс считается только по проверенным жёстким знакам переписи. "
    "Слабые речевые намёки в треугольники не входят."
)


def _eligible_ids(session: Session, corpus_id: str, snapshot_id: str) -> list[str]:
    suppressed = suppressed_participant_ids(session, corpus_id, snapshot_id)
    people = session.execute(
        select(Participant.id)
        .where(Participant.corpus_id == corpus_id)
        .order_by(Participant.id.asc())
    ).scalars()
    return [pid for pid in people if pid not in suppressed]


def hard_pair_sign(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    src_id: str,
    dst_id: str,
    *,
    context: StanceSnapshotContext | None = None,
) -> tuple[int | None, dict[str, Any]]:
    """Consume pair_signs and keep only hard_pos / hard_neg. Weak cues never sign."""
    forward = pair_signs(session, corpus_id, snapshot_id, src_id, dst_id, context=context)
    backward = pair_signs(session, corpus_id, snapshot_id, dst_id, src_id, context=context)
    hard_pos = int(forward.get("hard_pos", 0)) + int(backward.get("hard_pos", 0))
    hard_neg = int(forward.get("hard_neg", 0)) + int(backward.get("hard_neg", 0))
    payload = {
        "hard_pos": hard_pos,
        "hard_neg": hard_neg,
        "weak_pos": int(forward.get("weak_pos", 0)) + int(backward.get("weak_pos", 0)),
        "weak_neg": int(forward.get("weak_neg", 0)) + int(backward.get("weak_neg", 0)),
        "unresolved": int(forward.get("unresolved", 0)) + int(backward.get("unresolved", 0)),
    }
    if hard_pos + hard_neg <= 0:
        return None, payload
    if hard_pos > hard_neg:
        return 1, payload
    if hard_neg > hard_pos:
        return -1, payload
    return None, payload


def signed_graph(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    people: list[str],
    *,
    context: StanceSnapshotContext | None = None,
) -> tuple[dict[tuple[str, str], int], dict[tuple[str, str], dict[str, Any]], int]:
    edges: dict[tuple[str, str], int] = {}
    meta: dict[tuple[str, str], dict[str, Any]] = {}
    unresolved = 0
    stance_context = context or build_stance_snapshot_context(session, corpus_id, snapshot_id)
    for left, right in combinations(people, 2):
        sign, payload = hard_pair_sign(
            session, corpus_id, snapshot_id, left, right, context=stance_context
        )
        key = (left, right)
        meta[key] = payload
        if sign is None:
            unresolved += 1
            continue
        edges[key] = sign
    return edges, meta, unresolved


def _edge(edges: dict[tuple[str, str], int], a: str, b: str) -> int | None:
    if a == b:
        return None
    key = (a, b) if a < b else (b, a)
    return edges.get(key)


def count_triads(
    people: list[str], edges: dict[tuple[str, str], int]
) -> dict[str, int]:
    counts = {"t_ppp": 0, "t_ppm": 0, "t_pmm": 0, "t_mmm": 0, "hard_triangles": 0}
    for a, b, c in combinations(people, 3):
        s_ab = _edge(edges, a, b)
        s_bc = _edge(edges, b, c)
        s_ca = _edge(edges, c, a)
        if s_ab is None or s_bc is None or s_ca is None:
            continue
        signs = sorted((s_ab, s_bc, s_ca), reverse=True)
        counts["hard_triangles"] += 1
        if signs == [1, 1, 1]:
            counts["t_ppp"] += 1
        elif signs == [1, 1, -1]:
            counts["t_ppm"] += 1
        elif signs == [1, -1, -1]:
            counts["t_pmm"] += 1
        elif signs == [-1, -1, -1]:
            counts["t_mmm"] += 1
    return counts


def balance_rate(counts: dict[str, int]) -> float | None:
    total = counts["t_ppp"] + counts["t_ppm"] + counts["t_pmm"] + counts["t_mmm"]
    if total <= 0:
        return None
    return (counts["t_ppp"] + counts["t_pmm"]) / total


def frustration_index(counts: dict[str, int]) -> float | None:
    total = counts["t_ppp"] + counts["t_ppm"] + counts["t_pmm"] + counts["t_mmm"]
    if total <= 0:
        return None
    unbalanced = counts["t_ppm"] + counts["t_mmm"]
    return unbalanced / total


def _permute_signs(
    edges: dict[tuple[str, str], int], rng: np.random.Generator
) -> dict[tuple[str, str], int]:
    keys = sorted(edges)
    signs = [edges[key] for key in keys]
    shuffled = list(rng.permutation(np.asarray(signs, dtype=int)))
    return {key: int(sign) for key, sign in zip(keys, shuffled, strict=True)}


def permutation_null_p(
    people: list[str],
    edges: dict[tuple[str, str], int],
    observed: float | None,
    *,
    seed: bytes,
    draws: int = PERMUTATIONS,
) -> float | None:
    if observed is None or not edges:
        return None
    rng = rng_from_seed(seed)
    extreme = 0
    for _ in range(draws):
        shuffled = _permute_signs(edges, rng)
        rate = balance_rate(count_triads(people, shuffled))
        if rate is not None and rate >= observed - 1e-15:
            extreme += 1
    return (extreme + 1) / (draws + 1)


def _pair_key(left: str, right: str) -> tuple[str, str]:
    return (left, right) if left < right else (right, left)


def unresolved_l5_pairs(
    meta: dict[tuple[str, str], dict[str, Any]],
    edges: dict[tuple[str, str], int],
) -> list[tuple[str, str]]:
    found: list[tuple[str, str]] = []
    for key, payload in sorted(meta.items()):
        if key in edges:
            continue
        mass = (
            int(payload.get("hard_pos", 0))
            + int(payload.get("hard_neg", 0))
            + int(payload.get("weak_pos", 0))
            + int(payload.get("weak_neg", 0))
            + int(payload.get("unresolved", 0))
        )
        if mass > 0:
            found.append(key)
    return found


def unresolved_triangle_count(
    people: list[str],
    edges: dict[tuple[str, str], int],
    unresolved_pairs: list[tuple[str, str]],
) -> int:
    unresolved = set(unresolved_pairs)
    count = 0
    for a, b, c in combinations(people, 3):
        pairs = (_pair_key(a, b), _pair_key(b, c), _pair_key(c, a))
        missing = False
        unresolved_here = False
        for pair in pairs:
            if pair in edges:
                continue
            if pair in unresolved:
                unresolved_here = True
                continue
            missing = True
            break
        if not missing and unresolved_here:
            count += 1
    return count


def manski_interval(
    people: list[str],
    edges: dict[tuple[str, str], int],
    unresolved_pairs: list[tuple[str, str]],
) -> tuple[float | None, float | None]:
    """Treat unresolved L5 edges as sign in {+1, -1}; bound the balance rate."""
    counts = count_triads(people, edges)
    rate = balance_rate(counts)
    unresolved_tri = unresolved_triangle_count(people, edges, unresolved_pairs)
    hard_n = counts["hard_triangles"]
    if hard_n + unresolved_tri <= 0:
        return (0.0, 1.0) if unresolved_pairs else (rate, rate)
    balanced = counts["t_ppp"] + counts["t_pmm"]
    denom = hard_n + unresolved_tri
    return balanced / denom, (balanced + unresolved_tri) / denom


def _q3_label(value: dict[str, Any]) -> str:
    return str(
        value.get("label")
        or value.get("value")
        or value.get("stance")
        or value.get("evaluation")
        or ""
    )


def day_hard_pair_counts(
    session: Session, corpus_id: str, snapshot_id: str, people: list[str]
) -> dict[int, dict[tuple[str, str], tuple[int, int]]]:
    """Hard census signs by activity day. Weak cues never enter."""
    eligible = set(people)
    facts = {
        row.message_id: int(row.activity_day)
        for row in session.execute(
            select(LabMessageFact).where(
                LabMessageFact.corpus_id == corpus_id,
                LabMessageFact.snapshot_id == snapshot_id,
            )
        ).scalars()
    }
    rows = load_rows(session, corpus_id, snapshot_id)
    by_external = {(row.conversation_id, row.external_id): row for row in rows}
    readings = owner_readings(session, corpus_id, snapshot_id, "tone_of_thing")
    ordered = sorted(rows, key=lambda item: (item.conversation_id, item.sent_at, item.message_id))
    previous_by_conv: dict[str, Any] = {}
    by_day: dict[int, dict[tuple[str, str], list[int]]] = defaultdict(
        lambda: defaultdict(lambda: [0, 0])
    )
    for row in ordered:
        prior = previous_by_conv.get(row.conversation_id)
        previous_by_conv[row.conversation_id] = row
        if row.sender_id is None or row.sender_id not in eligible:
            continue
        day = facts.get(row.message_id)
        if day is None:
            continue
        destinations: set[str] = set()
        if row.reply_to:
            target = by_external.get((row.conversation_id, row.reply_to))
            if target is not None and target.sender_id:
                destinations.add(target.sender_id)
        if prior is not None and prior.sender_id:
            destinations.add(prior.sender_id)
        reading = readings.get(row.message_id)
        if not reading:
            continue
        label = _q3_label(reading)
        if label not in HARD_POS and label not in HARD_NEG:
            continue
        for dst_id in destinations:
            if dst_id not in eligible or dst_id == row.sender_id:
                continue
            key = _pair_key(row.sender_id, dst_id)
            if label in HARD_POS:
                by_day[day][key][0] += 1
            else:
                by_day[day][key][1] += 1
    return {
        day: {pair: (counts[0], counts[1]) for pair, counts in pairs.items()}
        for day, pairs in by_day.items()
    }


def _edges_from_day_counts(
    day_counts: dict[int, dict[tuple[str, str], tuple[int, int]]], days: list[int]
) -> dict[tuple[str, str], int]:
    totals: dict[tuple[str, str], list[int]] = defaultdict(lambda: [0, 0])
    for day in days:
        for pair, (hard_pos, hard_neg) in day_counts.get(day, {}).items():
            totals[pair][0] += hard_pos
            totals[pair][1] += hard_neg
    edges: dict[tuple[str, str], int] = {}
    for pair, (hard_pos, hard_neg) in totals.items():
        if hard_pos + hard_neg <= 0:
            continue
        if hard_pos > hard_neg:
            edges[pair] = 1
        elif hard_neg > hard_pos:
            edges[pair] = -1
    return edges


def day_bootstrap_balance_ci(
    people: list[str],
    day_counts: dict[int, dict[tuple[str, str], tuple[int, int]]],
    *,
    seed: bytes,
    draws: int = BOOTSTRAP_DRAWS,
) -> tuple[float | None, float | None]:
    days = sorted(day_counts)
    if not days:
        return None, None
    rng = rng_from_seed(seed)
    samples: list[float] = []
    n = len(days)
    for _ in range(draws):
        picked = [days[int(rng.integers(0, n))] for _ in range(n)]
        edges = _edges_from_day_counts(day_counts, picked)
        rate = balance_rate(count_triads(people, edges))
        if rate is not None:
            samples.append(rate)
    if not samples:
        return None, None
    array = np.asarray(samples, dtype=float)
    return (
        float(np.quantile(array, 0.05, method="linear")),
        float(np.quantile(array, 0.95, method="linear")),
    )


def directed_status_share(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    people: list[str],
    *,
    context: StanceSnapshotContext | None = None,
) -> float | None:
    directed: dict[tuple[str, str], int] = {}
    stance_context = context or build_stance_snapshot_context(session, corpus_id, snapshot_id)
    for src in people:
        for dst in people:
            if src == dst:
                continue
            payload = pair_signs(
                session, corpus_id, snapshot_id, src, dst, context=stance_context
            )
            hard_pos = int(payload.get("hard_pos", 0))
            hard_neg = int(payload.get("hard_neg", 0))
            if hard_pos + hard_neg <= 0:
                continue
            if hard_pos > hard_neg:
                directed[(src, dst)] = 1
            elif hard_neg > hard_pos:
                directed[(src, dst)] = -1
    consistent = 0
    total = 0
    for a, b, c in combinations(people, 3):
        pairs = [(a, b), (b, c), (c, a), (b, a), (c, b), (a, c)]
        signs = [directed.get(pair) for pair in pairs]
        if any(sign is None for sign in signs[:3]):
            continue
        total += 1
        product = 1
        for sign in signs[:3]:
            product *= int(sign)  # type: ignore[arg-type]
        if product > 0:
            consistent += 1
    if total <= 0:
        return None
    return consistent / total


def compute_signed_balance(
    session: Session, corpus_id: str, snapshot_id: str, run_id: str
) -> int:
    require_submodule(session, corpus_id, "signed_balance")
    require_snapshot(session, corpus_id, snapshot_id)
    session.execute(
        delete(SignedTriadDiagnostic).where(
            SignedTriadDiagnostic.corpus_id == corpus_id,
            SignedTriadDiagnostic.snapshot_id == snapshot_id,
            SignedTriadDiagnostic.run_id == run_id,
        )
    )
    people = _eligible_ids(session, corpus_id, snapshot_id)
    stance_context = build_stance_snapshot_context(session, corpus_id, snapshot_id)
    edges, meta, _unresolved_n = signed_graph(
        session, corpus_id, snapshot_id, people, context=stance_context
    )
    hard_mass = sum(item["hard_pos"] + item["hard_neg"] for item in meta.values())
    counts = count_triads(people, edges)
    rate = balance_rate(counts)
    unresolved_pairs = unresolved_l5_pairs(meta, edges)
    day_counts = day_hard_pair_counts(session, corpus_id, snapshot_id, people)
    if hard_mass <= 0 or not edges:
        state = "unavailable"
        rate = None
        low = None
        high = None
        null_p = None
        manski_low = None
        manski_high = None
        status_share = None
    else:
        state = "little_data" if counts["hard_triangles"] < TRIANGLE_FLOOR else "shown"
        low, high = day_bootstrap_balance_ci(
            people,
            day_counts,
            seed=seed_bytes(run_id, corpus_id, snapshot_id, "balance-boot"),
        )
        null_p = permutation_null_p(
            people,
            edges,
            rate,
            seed=seed_bytes(run_id, corpus_id, snapshot_id, "balance"),
            draws=PERMUTATIONS,
        )
        manski_low, manski_high = manski_interval(people, edges, unresolved_pairs)
        status_share = directed_status_share(
            session, corpus_id, snapshot_id, people, context=stance_context
        )
    session.add(
        SignedTriadDiagnostic(
            id=profile_new_id(),
            corpus_id=corpus_id,
            snapshot_id=snapshot_id,
            run_id=run_id,
            t_ppp=int(counts["t_ppp"]),
            t_ppm=int(counts["t_ppm"]),
            t_pmm=int(counts["t_pmm"]),
            t_mmm=int(counts["t_mmm"]),
            balance_rate=finite_or_none(rate),
            low=finite_or_none(low),
            high=finite_or_none(high),
            null_p=finite_or_none(null_p),
            directed_status_share=finite_or_none(status_share),
            manski_low=finite_or_none(manski_low),
            manski_high=finite_or_none(manski_high),
            state=state,
        )
    )
    session.flush()
    return 1


def read_signed_balance(
    session: Session, corpus_id: str, snapshot_id: str, run_id: str
) -> dict[str, Any]:
    require_submodule(session, corpus_id, "signed_balance")
    row = session.scalar(
        select(SignedTriadDiagnostic).where(
            SignedTriadDiagnostic.corpus_id == corpus_id,
            SignedTriadDiagnostic.snapshot_id == snapshot_id,
            SignedTriadDiagnostic.run_id == run_id,
        )
    )
    if row is None:
        return sanitize_lab_payload(
            {
                "state": "unavailable",
                "t_ppp": 0,
                "t_ppm": 0,
                "t_pmm": 0,
                "t_mmm": 0,
                "balance_rate": None,
                "caveat": BALANCE_CAVEAT,
            }
        )
    return sanitize_lab_payload(
        {
            "id": row.id,
            "t_ppp": row.t_ppp,
            "t_ppm": row.t_ppm,
            "t_pmm": row.t_pmm,
            "t_mmm": row.t_mmm,
            "balance_rate": row.balance_rate,
            "low": row.low,
            "high": row.high,
            "null_p": row.null_p,
            "directed_status_share": row.directed_status_share,
            "manski_low": row.manski_low,
            "manski_high": row.manski_high,
            "frustration_index": finite_or_none(
                frustration_index(
                    {
                        "t_ppp": row.t_ppp,
                        "t_ppm": row.t_ppm,
                        "t_pmm": row.t_pmm,
                        "t_mmm": row.t_mmm,
                    }
                )
            ),
            "state": row.state,
            "caveat": BALANCE_CAVEAT,
        }
    )

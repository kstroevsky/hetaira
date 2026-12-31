"""FORM-25 lemma semantic shift controls.

Neural encoder APD/PRT stay unavailable without a local model. T0 co-occurrence
JSD may be diagnosed internally, but it is never written into ``apd`` / ``prt``.
NFC keeps Russian ``е`` and ``ё`` distinct. No raw vectors are stored.
"""

from __future__ import annotations

import hashlib
import math
from collections import defaultdict
from typing import Any

import numpy as np
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ..models import CorpusSnapshot
from ..models_tone import SnapshotLemmaShift
from ..shared_rules.own_words import activity_day, quietest_hour
from .tokens import nfc, split_tokens, word_tokens
from .voice import load_rows

SUPPORT_FLOOR = 40
SHUFFLES = 1_000
BOOTSTRAP = 2_000
WINDOW = 2


def encoder_available() -> bool:
    """FORM-25 product encoder stays off until OWN-07/OWN-08 and a local model."""
    return False


def _snapshot_ok(session: Session, corpus_id: str, snapshot_id: str) -> bool:
    snapshot = session.get(CorpusSnapshot, snapshot_id)
    return snapshot is not None and snapshot.corpus_id == corpus_id


def lemma_key(word: str) -> str:
    """Lemmatize NFC text. ``е`` and ``ё`` stay distinct after casefold of the surface."""
    from .tokens import _lemma_pos

    surface = nfc(word)
    folded = surface.casefold()
    lemma, _pos = _lemma_pos(folded)
    lemma = nfc(lemma)
    if "ё" in folded and "ё" not in lemma:
        lemma = lemma.replace("е", "ё")
    if "ё" not in folded and "ё" in lemma:
        lemma = lemma.replace("ё", "е")
    return lemma


def period_key(moment) -> str:
    half = "H1" if moment.month <= 6 else "H2"
    return f"{moment.year}{half}"


def _content_lemmas(own: str) -> list[str]:
    lemmas: list[str] = []
    for token in word_tokens(split_tokens(nfc(own))):
        lemmas.append(lemma_key(token.text))
    return lemmas


def _jsd(left: dict[str, float], right: dict[str, float]) -> float:
    keys = sorted(set(left) | set(right))
    if not keys:
        return 0.0
    p = np.array([left.get(key, 0.0) for key in keys], dtype=float)
    q = np.array([right.get(key, 0.0) for key in keys], dtype=float)
    if p.sum() <= 0 or q.sum() <= 0:
        return 0.0
    p = p / p.sum()
    q = q / q.sum()
    m = 0.5 * (p + q)

    def _kl(a: np.ndarray, b: np.ndarray) -> float:
        mask = a > 0
        return float(np.sum(a[mask] * np.log(a[mask] / b[mask])))

    return 0.5 * _kl(p, m) + 0.5 * _kl(q, m)


def _normalize(counts: dict[str, int]) -> dict[str, float]:
    total = float(sum(counts.values()))
    if total <= 0:
        return {}
    return {key: value / total for key, value in counts.items()}


def _collect(
    rows: list[Any],
) -> dict[str, dict[str, list[tuple[int, dict[str, int]]]]]:
    hour_counts = [0] * 24
    for row in rows:
        if row.sender_id is not None:
            hour_counts[row.sent_at.hour] += 1
    h0 = quietest_hour(hour_counts)
    by_period: dict[str, dict[str, list[tuple[int, dict[str, int]]]]] = defaultdict(
        lambda: defaultdict(list)
    )
    for row in rows:
        if row.sender_id is None or row.forwarded:
            continue
        lemmas = _content_lemmas(row.own)
        period = period_key(row.sent_at)
        day = activity_day(row.sent_at, h0)
        for index, lemma in enumerate(lemmas):
            window = lemmas[max(0, index - WINDOW) : index] + lemmas[index + 1 : index + 1 + WINDOW]
            bag: dict[str, int] = defaultdict(int)
            for neighbor in window:
                if neighbor != lemma:
                    bag[neighbor] += 1
            by_period[period][lemma].append((day, dict(bag)))
    return by_period


def _mean_bag(bags: list[dict[str, int]]) -> dict[str, float]:
    counts: dict[str, int] = defaultdict(int)
    for bag in bags:
        for key, value in bag.items():
            counts[key] += value
    return _normalize(counts)


def _day_shuffle_p(
    left: list[tuple[int, dict[str, int]]],
    right: list[tuple[int, dict[str, int]]],
    observed: float,
    seed: str,
) -> float:
    by_day: dict[int, list[dict[str, int]]] = defaultdict(list)
    day_period: dict[int, str] = {}
    for day, bag in left:
        by_day[day].append(bag)
        day_period[day] = "a"
    for day, bag in right:
        by_day[day].append(bag)
        day_period.setdefault(day, "b")
    days = sorted(by_day)
    if len(days) < 2:
        return 1.0
    rng = np.random.default_rng(int(hashlib.sha256(seed.encode()).hexdigest()[:16], 16) % (2**32))
    labels = [day_period[day] for day in days]
    hits = 0
    for _ in range(SHUFFLES):
        shuffled = list(labels)
        rng.shuffle(shuffled)
        left_bags: list[dict[str, int]] = []
        right_bags: list[dict[str, int]] = []
        for day, label in zip(days, shuffled, strict=True):
            if label == "a":
                left_bags.extend(by_day[day])
            else:
                right_bags.extend(by_day[day])
        if not left_bags or not right_bags:
            hits += 1
            continue
        score = _jsd(_mean_bag(left_bags), _mean_bag(right_bags))
        if score >= observed:
            hits += 1
    return (hits + 1) / (SHUFFLES + 1)


def _bootstrap_residual_interval(
    left: list[tuple[int, dict[str, int]]],
    right: list[tuple[int, dict[str, int]]],
    seed: str,
) -> tuple[float, float, float]:
    """Day-block bootstrap of the T0 JSD residual after log-frequency control."""
    observed = _jsd(
        _mean_bag([bag for _day, bag in left]),
        _mean_bag([bag for _day, bag in right]),
    )
    freq = math.log(len(left) + len(right))
    residual = observed / max(freq, 1e-9)
    by_day: dict[int, list[tuple[str, dict[str, int]]]] = defaultdict(list)
    for day, bag in left:
        by_day[day].append(("a", bag))
    for day, bag in right:
        by_day[day].append(("b", bag))
    days = sorted(by_day)
    if len(days) < 2:
        return residual, residual, residual
    rng = np.random.default_rng(int(hashlib.sha256(seed.encode()).hexdigest()[:16], 16) % (2**32))
    draws: list[float] = []
    for _ in range(BOOTSTRAP):
        chosen = [days[int(index)] for index in rng.integers(0, len(days), size=len(days))]
        left_bags: list[dict[str, int]] = []
        right_bags: list[dict[str, int]] = []
        for day in chosen:
            for label, bag in by_day[day]:
                if label == "a":
                    left_bags.append(bag)
                else:
                    right_bags.append(bag)
        if not left_bags or not right_bags:
            draws.append(0.0)
            continue
        score = _jsd(_mean_bag(left_bags), _mean_bag(right_bags))
        draws.append(score / max(math.log(len(left_bags) + len(right_bags)), 1e-9))
    low, high = np.percentile(draws, [2.5, 97.5])
    return residual, float(low), float(high)


def snapshot_lemma_shift(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    *,
    period_a: str | None = None,
    period_b: str | None = None,
) -> int:
    if not _snapshot_ok(session, corpus_id, snapshot_id):
        return 0
    rows = load_rows(session, corpus_id, snapshot_id)
    collected = _collect(rows)
    periods = sorted(collected)
    if period_a is None or period_b is None:
        if len(periods) < 2:
            session.execute(
                delete(SnapshotLemmaShift).where(
                    SnapshotLemmaShift.snapshot_id == snapshot_id,
                    SnapshotLemmaShift.corpus_id == corpus_id,
                )
            )
            session.flush()
            return 0
        period_a, period_b = periods[0], periods[-1]
    session.execute(
        delete(SnapshotLemmaShift).where(
            SnapshotLemmaShift.snapshot_id == snapshot_id,
            SnapshotLemmaShift.corpus_id == corpus_id,
        )
    )
    lemmas = sorted(set(collected.get(period_a, {})) | set(collected.get(period_b, {})))
    written = 0
    use_encoder = encoder_available()
    for lemma in lemmas:
        left = collected.get(period_a, {}).get(lemma, [])
        right = collected.get(period_b, {}).get(lemma, [])
        n_a, n_b = len(left), len(right)
        apd = prt = shuffle_p = freq_residual = None
        if n_a >= SUPPORT_FLOOR and n_b >= SUPPORT_FLOOR:
            mean_left = _mean_bag([bag for _day, bag in left])
            mean_right = _mean_bag([bag for _day, bag in right])
            observed = _jsd(mean_left, mean_right)
            shuffle_p = _day_shuffle_p(
                left,
                right,
                observed,
                seed=f"{snapshot_id}:{lemma}:{period_a}:{period_b}",
            )
            residual, low, high = _bootstrap_residual_interval(
                left, right, seed=f"boot:{snapshot_id}:{lemma}:{period_a}:{period_b}"
            )
            if use_encoder and shuffle_p <= 0.05 and not (low <= 0.0 <= high):
                # Encoder vectors are not installed; keep APD/PRT unset.
                apd = None
                prt = None
            if shuffle_p <= 0.05 and not (low <= 0.0 <= high):
                freq_residual = residual
        session.add(
            SnapshotLemmaShift(
                snapshot_id=snapshot_id,
                lemma=lemma[:120],
                period_a=period_a,
                period_b=period_b,
                corpus_id=corpus_id,
                n_a=n_a,
                n_b=n_b,
                apd=apd,
                prt=prt,
                shuffle_p=shuffle_p,
                freq_residual=freq_residual,
            )
        )
        written += 1
    session.flush()
    return written


def lemma_shifts(
    session: Session, corpus_id: str, snapshot_id: str
) -> list[dict[str, Any]]:
    if not _snapshot_ok(session, corpus_id, snapshot_id):
        return []
    stored = list(
        session.scalars(
            select(SnapshotLemmaShift).where(
                SnapshotLemmaShift.snapshot_id == snapshot_id,
                SnapshotLemmaShift.corpus_id == corpus_id,
            )
        )
    )
    if not stored:
        snapshot_lemma_shift(session, corpus_id, snapshot_id)
        stored = list(
            session.scalars(
                select(SnapshotLemmaShift).where(
                    SnapshotLemmaShift.snapshot_id == snapshot_id,
                    SnapshotLemmaShift.corpus_id == corpus_id,
                )
            )
        )
    items = [
        {
            "lemma": row.lemma,
            "period_a": row.period_a,
            "period_b": row.period_b,
            "n_a": row.n_a,
            "n_b": row.n_b,
            "apd": row.apd,
            "prt": row.prt,
            "shuffle_p": row.shuffle_p,
            "freq_residual": row.freq_residual,
            "encoder_state": "unavailable" if not encoder_available() else "ok",
        }
        for row in stored
    ]
    items.sort(key=lambda item: (item["lemma"], item["period_a"], item["period_b"]))
    return items

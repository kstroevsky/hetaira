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

from ..models import (
    Conversation,
    CorpusSnapshot,
    Message,
    MessageRevision,
    SnapshotMessageRevision,
    SnapshotTurnEmbedding,
)
from ..models_tone import SnapshotLemmaShift
from ..shared_rules.own_words import activity_day, quietest_hour
from .tokens import nfc, split_tokens, word_tokens
from .voice import load_rows

SUPPORT_FLOOR = 40
SHUFFLES = 1_000
BOOTSTRAP = 2_000
WINDOW = 2


def _decode_embedding_blob(blob: bytes, dims: int) -> np.ndarray | None:
    if not blob or dims <= 0:
        return None
    arr = np.frombuffer(blob, dtype="<f4", count=dims)
    if arr.size != dims or not np.all(np.isfinite(arr)):
        return None
    return arr.astype(float, copy=False)


def stored_turn_embeddings(
    session: Session, corpus_id: str, snapshot_id: str
) -> dict[str, np.ndarray]:
    """LOCAL_ONLY stored SnapshotTurnEmbedding vectors. Zero external calls."""
    if not _snapshot_ok(session, corpus_id, snapshot_id):
        return {}
    rows = session.execute(
        select(
            SnapshotTurnEmbedding.message_id,
            SnapshotTurnEmbedding.revision_id,
            SnapshotTurnEmbedding.dimensions,
            SnapshotTurnEmbedding.embedding_blob,
        )
        .join(
            SnapshotMessageRevision,
            (SnapshotMessageRevision.snapshot_id == SnapshotTurnEmbedding.snapshot_id)
            & (SnapshotMessageRevision.message_id == SnapshotTurnEmbedding.message_id)
            & (SnapshotMessageRevision.revision_id == SnapshotTurnEmbedding.revision_id),
        )
        .join(Message, Message.id == SnapshotTurnEmbedding.message_id)
        .join(Conversation, Conversation.id == Message.conversation_id)
        .join(MessageRevision, MessageRevision.id == SnapshotTurnEmbedding.revision_id)
        .join(CorpusSnapshot, CorpusSnapshot.id == SnapshotTurnEmbedding.snapshot_id)
        .where(
            SnapshotTurnEmbedding.corpus_id == corpus_id,
            SnapshotTurnEmbedding.snapshot_id == snapshot_id,
            CorpusSnapshot.corpus_id == corpus_id,
            Conversation.corpus_id == corpus_id,
            MessageRevision.message_id == Message.id,
        )
        .order_by(SnapshotTurnEmbedding.message_id, SnapshotTurnEmbedding.id)
    )
    found: dict[str, np.ndarray] = {}
    for message_id, _revision_id, dims, blob in rows:
        vector = _decode_embedding_blob(blob or b"", int(dims or 0))
        if vector is None:
            continue
        found[str(message_id)] = vector
    return found


def encoder_available(
    session: Session | None = None,
    corpus_id: str | None = None,
    snapshot_id: str | None = None,
    enabled: bool = False,
) -> bool:
    """FORM-25 encoder is on only with explicit opt-in and stored local vectors."""
    if not enabled or session is None or not corpus_id or not snapshot_id:
        return False
    return bool(stored_turn_embeddings(session, corpus_id, snapshot_id))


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


def _collect_message_ids(rows: list[Any]) -> dict[str, dict[str, list[str]]]:
    by_period: dict[str, dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))
    for row in rows:
        if row.sender_id is None or row.forwarded:
            continue
        period = period_key(row.sent_at)
        for lemma in _content_lemmas(row.own):
            by_period[period][lemma].append(row.message_id)
    return by_period


def _cosine(left: np.ndarray, right: np.ndarray) -> float:
    denom = float(np.linalg.norm(left) * np.linalg.norm(right))
    if denom <= 0:
        return 0.0
    return float(np.dot(left, right) / denom)


def form25_apd_prt(
    left_ids: list[str],
    right_ids: list[str],
    vectors: dict[str, np.ndarray],
) -> tuple[float | None, float | None]:
    left = [vectors[item] for item in left_ids if item in vectors]
    right = [vectors[item] for item in right_ids if item in vectors]
    if len(left) < SUPPORT_FLOOR or len(right) < SUPPORT_FLOOR:
        return None, None
    distances = [
        1.0 - _cosine(a, b)
        for a in left
        for b in right
    ]
    apd = float(sum(distances) / len(distances)) if distances else None
    mu_left = np.mean(np.stack(left), axis=0)
    mu_right = np.mean(np.stack(right), axis=0)
    prt = 1.0 - _cosine(mu_left, mu_right)
    return apd, float(prt)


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
    encoder_enabled: bool = False,
) -> int:
    if not _snapshot_ok(session, corpus_id, snapshot_id):
        return 0
    rows = load_rows(session, corpus_id, snapshot_id)
    collected = _collect(rows)
    message_ids = _collect_message_ids(rows)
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
    use_encoder = encoder_available(
        session, corpus_id, snapshot_id, enabled=encoder_enabled
    )
    vectors = stored_turn_embeddings(session, corpus_id, snapshot_id) if use_encoder else {}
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
                apd, prt = form25_apd_prt(
                    message_ids.get(period_a, {}).get(lemma, []),
                    message_ids.get(period_b, {}).get(lemma, []),
                    vectors,
                )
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
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    *,
    encoder_enabled: bool = False,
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
    use_encoder = encoder_available(
        session, corpus_id, snapshot_id, enabled=encoder_enabled
    )
    needs_overlay = (
        use_encoder
        and stored
        and all(row.apd is None and row.prt is None for row in stored)
    )
    if not stored or needs_overlay:
        snapshot_lemma_shift(
            session, corpus_id, snapshot_id, encoder_enabled=encoder_enabled
        )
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
            "apd": row.apd if use_encoder else None,
            "prt": row.prt if use_encoder else None,
            "shuffle_p": row.shuffle_p,
            "freq_residual": row.freq_residual,
            "encoder_state": "ok" if use_encoder else "unavailable",
        }
        for row in stored
    ]
    items.sort(key=lambda item: (item["lemma"], item["period_a"], item["period_b"]))
    return items

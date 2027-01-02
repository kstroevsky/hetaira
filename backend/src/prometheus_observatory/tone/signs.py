"""Sign cards, FORM-04 expected share, owner glosses, and person seam reads."""

from __future__ import annotations

import hashlib
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime
from math import lgamma
from typing import Any

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..excluded_people import excluded_participants
from ..models import Conversation, CorpusSnapshot, Message, Participant, new_id
from ..models_profiles import PersonProfileSettings
from ..models_tone import ChatDictionaryEntry, SnapshotSignUse, SnapshotToneFact
from ..person_rules.harmless import is_harmless
from .cues import has_cue

KAPPA_GRID = (5, 10, 20, 40)
MIN_USES = 20
MIN_TALKS = 10
MIN_DAYS = 10
FORM04_DRAWS = 2_000
FORM04_L = 0.95
FORM04_DELTA = 0.10
FORM05_REPEATS = 200
FORM06_SHUFFLES = 1_000
SENSITIVE_KINDS = frozenset({"swear", "echo", "word"})
OUTCOME_KEYS = (
    "смех",
    "тепло",
    "спор",
    "переспрос",
    "обычный ответ",
    "никто не ответил",
)


def _profile_off(session: Session, corpus_id: str, participant_id: str) -> bool:
    if participant_id in excluded_participants(session, corpus_id):
        return True
    row = session.scalar(
        select(PersonProfileSettings).where(
            PersonProfileSettings.corpus_id == corpus_id,
            PersonProfileSettings.participant_id == participant_id,
        )
    )
    return bool(row is not None and row.profile_off)


def _isolated_uses(session: Session, corpus_id: str, snapshot_id: str):
    return session.execute(
        select(
            SnapshotSignUse,
            SnapshotToneFact,
            Participant.id,
        )
        .join(
            SnapshotToneFact,
            (SnapshotToneFact.snapshot_id == SnapshotSignUse.snapshot_id)
            & (SnapshotToneFact.message_id == SnapshotSignUse.message_id),
        )
        .join(Message, Message.id == SnapshotSignUse.message_id)
        .join(Conversation, Conversation.id == Message.conversation_id)
        .join(CorpusSnapshot, CorpusSnapshot.id == SnapshotSignUse.snapshot_id)
        .outerjoin(
            Participant,
            (Participant.id == Message.sender_id) & (Participant.corpus_id == corpus_id),
        )
        .where(
            SnapshotSignUse.snapshot_id == snapshot_id,
            SnapshotSignUse.corpus_id == corpus_id,
            SnapshotToneFact.corpus_id == corpus_id,
            CorpusSnapshot.corpus_id == corpus_id,
            Conversation.corpus_id == corpus_id,
        )
        .order_by(
            Message.sent_at,
            SnapshotSignUse.message_id,
            SnapshotSignUse.sign_key,
            SnapshotSignUse.ordinal,
        )
    )


@dataclass(frozen=True, slots=True)
class SignUseRecord:
    corpus_id: str
    snapshot_id: str
    sender_id: str | None
    message_id: str
    sign_key: str
    sign_kind: str
    after_class: str
    talk_id: str
    activity_day: int
    sent_at: datetime
    ordinal: int
    start_codepoint: int
    end_codepoint: int


@dataclass(frozen=True, slots=True)
class SignSnapshotAggregates:
    first_message_rows_by_person: dict[str, tuple[SignUseRecord, ...]]
    sign_uses_by_sign_person: dict[str, dict[str, tuple[SignUseRecord, ...]]]
    person_order: tuple[str, ...]
    chat_all_counts: dict[str, int]
    chat_sign_counts: dict[str, dict[str, int]]
    person_sign_after: dict[str, dict[str, dict[str, int]]]
    grouped_by_person: dict[str, dict[tuple[str, str], tuple[SignUseRecord, ...]]]
    person_rows: dict[str, tuple[SignUseRecord, ...]]
    form04_sign_caps: dict[str, dict[str, tuple[float, tuple[float, ...]]]]
    form04_all_caps: dict[str, tuple[float, tuple[float, ...]]]
    form04_person_base: dict[str, tuple[float, ...]]
    expected_share_cache: dict[tuple[str, str], dict[str, float]]
    kappa_by_sign: dict[str, int]


@dataclass(frozen=True, slots=True)
class SignSnapshotIndex:
    corpus_id: str
    snapshot_id: str
    rows: tuple[SignUseRecord, ...]
    participant_ids: frozenset[str]
    hidden_ids: frozenset[str]
    aggregates: SignSnapshotAggregates | None = None


SIGN_ROW_SCAN_PASSES = 0


def _build_sign_aggregates(rows: tuple[SignUseRecord, ...]) -> SignSnapshotAggregates:
    global SIGN_ROW_SCAN_PASSES
    SIGN_ROW_SCAN_PASSES += 1
    first_message_rows_by_person: dict[str, list[SignUseRecord]] = defaultdict(list)
    seen_person_messages: dict[str, set[str]] = defaultdict(set)
    sign_uses_by_sign_person: dict[str, dict[str, list[SignUseRecord]]] = defaultdict(
        lambda: defaultdict(list)
    )
    person_order: list[str] = []
    seen_people: set[str] = set()
    chat_all_counts: dict[str, int] = defaultdict(int)
    chat_sign_counts: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    seen_chat: set[str] = set()
    person_sign_after: dict[str, dict[str, dict[str, int]]] = defaultdict(
        lambda: defaultdict(lambda: defaultdict(int))
    )
    grouped_by_person: dict[str, dict[tuple[str, str], list[SignUseRecord]]] = defaultdict(
        lambda: defaultdict(list)
    )
    person_rows: dict[str, list[SignUseRecord]] = defaultdict(list)
    for row in rows:
        sender_id = row.sender_id
        if sender_id is None:
            continue
        if sender_id not in seen_people:
            seen_people.add(sender_id)
            person_order.append(sender_id)
        if row.message_id not in seen_person_messages[sender_id]:
            first_message_rows_by_person[sender_id].append(row)
            seen_person_messages[sender_id].add(row.message_id)
        sign_uses_by_sign_person[row.sign_key][sender_id].append(row)
        if row.message_id not in seen_chat:
            chat_all_counts[row.after_class] += 1
            seen_chat.add(row.message_id)
        chat_sign_counts[row.sign_key][row.after_class] += 1
        person_sign_after[row.sign_key][sender_id][row.after_class] += 1
        grouped_by_person[sender_id][(row.sign_key, row.sign_kind)].append(row)
        person_rows[sender_id].append(row)
    aggregates = SignSnapshotAggregates(
        first_message_rows_by_person={
            person: tuple(items) for person, items in first_message_rows_by_person.items()
        },
        sign_uses_by_sign_person={
            sign: {person: tuple(items) for person, items in people.items()}
            for sign, people in sign_uses_by_sign_person.items()
        },
        person_order=tuple(person_order),
        chat_all_counts=dict(chat_all_counts),
        chat_sign_counts={sign: dict(counts) for sign, counts in chat_sign_counts.items()},
        person_sign_after={
            sign: {person: dict(counts) for person, counts in people.items()}
            for sign, people in person_sign_after.items()
        },
        grouped_by_person={
            person: {key: tuple(items) for key, items in groups.items()}
            for person, groups in grouped_by_person.items()
        },
        person_rows={person: tuple(items) for person, items in person_rows.items()},
        form04_sign_caps={},
        form04_all_caps={},
        form04_person_base={},
        expected_share_cache={},
        kappa_by_sign={},
    )
    _fill_form04_stats(aggregates)
    return aggregates


def _cap_stats(
    facts: tuple[SignUseRecord, ...], cap: int, keys: list[str]
) -> tuple[float, tuple[float, ...]] | None:
    length = len(facts)
    if length <= 0:
        return None
    prefix = facts[:cap] if length > cap else facts
    weight = min(1.0, cap / length)
    share = _normalize(_outcome_table(prefix), keys)
    return weight, tuple(share[key] for key in keys)


def _fill_form04_stats(aggregates: SignSnapshotAggregates) -> None:
    keys = list(OUTCOME_KEYS)
    for sign_key, people in aggregates.sign_uses_by_sign_person.items():
        caps: dict[str, tuple[float, tuple[float, ...]]] = {}
        for person, items in people.items():
            stats = _cap_stats(items, 50, keys)
            if stats is not None:
                caps[person] = stats
        aggregates.form04_sign_caps[sign_key] = caps
    for person, items in aggregates.first_message_rows_by_person.items():
        stats = _cap_stats(items, 500, keys)
        if stats is not None:
            aggregates.form04_all_caps[person] = stats
        base = _normalize(_outcome_table(items), keys)
        aggregates.form04_person_base[person] = tuple(base[key] for key in keys)


def _pooled_excluding(
    person_stats: dict[str, tuple[float, tuple[float, ...]]],
    person_order: tuple[str, ...],
    exclude: str,
    keys: list[str],
) -> dict[str, float]:
    pooled = [0.0] * len(keys)
    weight_sum = 0.0
    for person in person_order:
        if person == exclude:
            continue
        stats = person_stats.get(person)
        if stats is None:
            continue
        weight, share = stats
        for index, value in enumerate(share):
            pooled[index] += weight * value
        weight_sum += weight
    if weight_sum <= 0:
        return {key: 0.0 for key in keys}
    return {key: pooled[index] / weight_sum for index, key in enumerate(keys)}


def _aggregates_for(index: SignSnapshotIndex) -> SignSnapshotAggregates:
    if index.aggregates is not None:
        aggregates = index.aggregates
        if aggregates.person_order and not aggregates.form04_all_caps:
            _fill_form04_stats(aggregates)
        return aggregates
    return _build_sign_aggregates(index.rows)


def _profile_off_ids(session: Session, corpus_id: str) -> frozenset[str]:
    rows = session.execute(
        select(PersonProfileSettings.participant_id).where(
            PersonProfileSettings.corpus_id == corpus_id,
            PersonProfileSettings.profile_off.is_(True),
        )
    ).all()
    return frozenset(row[0] for row in rows)


def build_sign_snapshot_index(
    session: Session, corpus_id: str, snapshot_id: str
) -> SignSnapshotIndex:
    """Load snapshot sign uses once as scalar tuples in FORM-04 order."""
    rows = tuple(
        SignUseRecord(
            corpus_id=corpus_id,
            snapshot_id=snapshot_id,
            sender_id=sender_id,
            message_id=message_id,
            sign_key=sign_key,
            sign_kind=sign_kind,
            after_class=after_class,
            talk_id=talk_id,
            activity_day=int(activity_day),
            sent_at=sent_at,
            ordinal=int(ordinal),
            start_codepoint=int(start_codepoint),
            end_codepoint=int(end_codepoint),
        )
        for (
            sign_key,
            message_id,
            ordinal,
            sender_id,
            after_class,
            sent_at,
            sign_kind,
            talk_id,
            activity_day,
            start_codepoint,
            end_codepoint,
        ) in session.execute(
            select(
                SnapshotSignUse.sign_key,
                SnapshotSignUse.message_id,
                SnapshotSignUse.ordinal,
                Participant.id,
                SnapshotToneFact.after_class,
                Message.sent_at,
                SnapshotSignUse.sign_kind,
                SnapshotToneFact.talk_id,
                SnapshotToneFact.activity_day,
                SnapshotSignUse.start_codepoint,
                SnapshotSignUse.end_codepoint,
            )
            .join(
                SnapshotToneFact,
                (SnapshotToneFact.snapshot_id == SnapshotSignUse.snapshot_id)
                & (SnapshotToneFact.message_id == SnapshotSignUse.message_id),
            )
            .join(Message, Message.id == SnapshotSignUse.message_id)
            .join(Conversation, Conversation.id == Message.conversation_id)
            .join(CorpusSnapshot, CorpusSnapshot.id == SnapshotSignUse.snapshot_id)
            .outerjoin(
                Participant,
                (Participant.id == Message.sender_id)
                & (Participant.corpus_id == corpus_id),
            )
            .where(
                SnapshotSignUse.snapshot_id == snapshot_id,
                SnapshotSignUse.corpus_id == corpus_id,
                SnapshotToneFact.corpus_id == corpus_id,
                CorpusSnapshot.corpus_id == corpus_id,
                Conversation.corpus_id == corpus_id,
            )
            .order_by(
                Message.sent_at,
                SnapshotSignUse.message_id,
                SnapshotSignUse.sign_key,
                SnapshotSignUse.ordinal,
            )
        )
    )
    participant_ids = frozenset(
        session.scalars(select(Participant.id).where(Participant.corpus_id == corpus_id))
    )
    hidden_ids = frozenset(excluded_participants(session, corpus_id)) | _profile_off_ids(
        session, corpus_id
    )
    return SignSnapshotIndex(
        corpus_id=corpus_id,
        snapshot_id=snapshot_id,
        rows=rows,
        participant_ids=participant_ids,
        hidden_ids=hidden_ids,
        aggregates=_build_sign_aggregates(rows),
    )


def _bound_sign_index(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    index: SignSnapshotIndex | None,
) -> SignSnapshotIndex:
    if index is None:
        return build_sign_snapshot_index(session, corpus_id, snapshot_id)
    if index.corpus_id != corpus_id or index.snapshot_id != snapshot_id:
        raise ValueError("sign snapshot index does not match corpus/snapshot")
    return index


def _person_uses(
    session: Session, corpus_id: str, snapshot_id: str, participant_id: str
) -> list[tuple[SnapshotSignUse, SnapshotToneFact]]:
    participant = session.get(Participant, participant_id)
    if participant is None or participant.corpus_id != corpus_id:
        return []
    rows = []
    for use, fact, sender_id in _isolated_uses(session, corpus_id, snapshot_id):
        if sender_id is None or sender_id != participant_id:
            continue
        rows.append((use, fact))
    return rows


def _outcome_table(
    facts: list[SnapshotToneFact] | list[SignUseRecord] | tuple[SignUseRecord, ...],
) -> dict[str, int]:
    counts: dict[str, int] = defaultdict(int)
    for fact in facts:
        counts[fact.after_class] += 1
    return dict(counts)


def _normalize(counts: dict[str, int], keys: list[str]) -> dict[str, float]:
    total = sum(counts.get(key, 0) for key in keys)
    if total <= 0:
        return {key: 0.0 for key in keys}
    return {key: counts.get(key, 0) / total for key in keys}


def _nonzero_share(share: dict[str, float], keys: list[str]) -> bool:
    return sum(share.get(key, 0.0) for key in keys) > 0


def expected_share_e(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    participant_id: str,
    sign_key: str,
    *,
    index: SignSnapshotIndex | None = None,
) -> dict[str, float]:
    """FORM-04 expected share ``e``. ``chat_share`` on the seam is this value."""
    bound = _bound_sign_index(session, corpus_id, snapshot_id, index)
    keys = list(OUTCOME_KEYS)
    aggregates = _aggregates_for(bound)
    cache_key = (participant_id, sign_key)
    cached = aggregates.expected_share_cache.get(cache_key)
    if cached is not None:
        return dict(cached)
    m_k = _pooled_excluding(
        aggregates.form04_sign_caps.get(sign_key, {}),
        aggregates.person_order,
        participant_id,
        keys,
    )
    o_k = _pooled_excluding(
        aggregates.form04_all_caps,
        aggregates.person_order,
        participant_id,
        keys,
    )
    base = aggregates.form04_person_base.get(participant_id)
    if base is None:
        b_k = {key: 0.0 for key in keys}
    else:
        b_k = {key: base[offset] for offset, key in enumerate(keys)}
    raw = {}
    for key in keys:
        denom = o_k[key] if o_k[key] > 0 else 1e-9
        raw[key] = (m_k[key] / denom) * b_k[key]
    total = sum(raw.values())
    if total > 0:
        result = {key: raw[key] / total for key in keys}
        aggregates.expected_share_cache[cache_key] = result
        return dict(result)
    chat_sign = dict(aggregates.chat_sign_counts.get(sign_key, {}))
    chat_all = dict(aggregates.chat_all_counts)
    for candidate in (
        m_k,
        _normalize(chat_sign, keys),
        b_k,
        _normalize(chat_all, keys),
    ):
        if _nonzero_share(candidate, keys):
            mass = sum(candidate.get(key, 0.0) for key in keys)
            result = {key: candidate.get(key, 0.0) / mass for key in keys}
            aggregates.expected_share_cache[cache_key] = result
            return dict(result)
    result = {key: 1.0 / len(keys) for key in keys}
    aggregates.expected_share_cache[cache_key] = result
    return dict(result)


def _dirichlet_multinomial_loglik(counts: list[int], alpha: list[float]) -> float:
    total = sum(counts)
    alpha_sum = sum(alpha)
    score = lgamma(alpha_sum) - lgamma(total + alpha_sum)
    for count, prior in zip(counts, alpha, strict=True):
        safe = max(prior, 1e-12)
        score += lgamma(count + safe) - lgamma(safe)
    return score


def choose_kappa(
    person_counts: dict[str, dict[str, int]],
    expected: dict[str, dict[str, float]],
) -> int:
    """Pick κ ∈ {5,10,20,40} by Dirichlet-multinomial likelihood over people."""
    keys = list(next(iter(expected.values())).keys()) if expected else list(OUTCOME_KEYS)
    best_kappa = KAPPA_GRID[0]
    best_score = float("-inf")
    for kappa in KAPPA_GRID:
        score = 0.0
        for person, counts in person_counts.items():
            e = expected.get(person) or {}
            total = sum(counts.values())
            if total <= 0:
                continue
            observed = [int(counts.get(key, 0)) for key in keys]
            alpha = [kappa * float(e.get(key, 0.0)) for key in keys]
            if sum(alpha) <= 0:
                alpha = [kappa / len(keys)] * len(keys)
            score += _dirichlet_multinomial_loglik(observed, alpha)
        if score > best_score:
            best_score = score
            best_kappa = kappa
    return best_kappa


def form04_otherwise(
    counts: dict[str, int],
    expected: dict[str, float],
    kappa: int,
    *,
    seed: str,
    draws: int = FORM04_DRAWS,
    threshold: float = FORM04_L,
) -> dict[str, Any]:
    """FORM-04 «иначе»: P(p_k − e_k ≥ 0.10) from Dirichlet(x + κ·e)."""
    keys = list(expected) or list(OUTCOME_KEYS)
    observed = np.array([float(counts.get(key, 0)) for key in keys], dtype=float)
    prior = np.array([kappa * float(expected.get(key, 0.0)) for key in keys], dtype=float)
    alpha = observed + prior
    if float(alpha.sum()) <= 0:
        return {"passes": False, "outcome": None, "probability": 0.0, "kappa": kappa}
    material = int(hashlib.sha256(seed.encode()).hexdigest()[:16], 16)
    rng = np.random.default_rng(material)
    samples = rng.dirichlet(alpha, size=draws)
    expected_vec = np.array([float(expected.get(key, 0.0)) for key in keys], dtype=float)
    probabilities = np.mean(samples - expected_vec >= FORM04_DELTA, axis=0)
    best_index = int(np.argmax(probabilities))
    best_prob = float(probabilities[best_index])
    best_key = keys[best_index] if best_prob > 0.0 else None
    return {
        "passes": best_prob >= threshold,
        "outcome": best_key,
        "probability": best_prob,
        "kappa": kappa,
        "threshold": threshold,
    }


def _js_distance(left: dict[str, int], right: dict[str, int], keys: tuple[str, ...]) -> float:
    left_total = sum(left.get(key, 0) for key in keys) or 1
    right_total = sum(right.get(key, 0) for key in keys) or 1
    p = np.array([left.get(key, 0) / left_total for key in keys], dtype=float)
    q = np.array([right.get(key, 0) / right_total for key in keys], dtype=float)
    mix = 0.5 * (p + q)

    def _kl(a: np.ndarray, b: np.ndarray) -> float:
        mask = a > 0
        return float(np.sum(a[mask] * np.log(a[mask] / np.clip(b[mask], 1e-12, None))))

    return float(np.sqrt(0.5 * _kl(p, mix) + 0.5 * _kl(q, mix)))


def form05_personal_sign(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    sign_key: str,
    *,
    repeats: int = FORM05_REPEATS,
    seed: str = "form05",
) -> dict[str, Any]:
    """FORM-05 day-split gain: is the sign personal at all?"""
    uses: list[tuple[str, int, str]] = []
    for use, fact, sender_id in _isolated_uses(session, corpus_id, snapshot_id):
        if use.sign_key != sign_key or sender_id is None:
            continue
        uses.append((sender_id, int(fact.activity_day), fact.after_class))
    days = sorted({day for _person, day, _outcome in uses})
    if len(uses) < MIN_USES or len(days) < 4:
        return {"personal": False, "gain": 0.0, "p_value": 1.0, "reason": "too_few_uses"}
    material = int(hashlib.sha256(f"{seed}:{sign_key}".encode()).hexdigest()[:16], 16)
    rng = np.random.default_rng(material)
    gains: list[float] = []
    for _repeat in range(max(repeats, 1)):
        shuffled = list(days)
        rng.shuffle(shuffled)
        cut = max(1, len(shuffled) // 2)
        first = set(shuffled[:cut])
        second_uses = [row for row in uses if row[1] not in first]
        first_uses = [row for row in uses if row[1] in first]
        if not second_uses or not first_uses:
            continue
        chat_counts: dict[str, int] = defaultdict(int)
        person_counts: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
        for person, _day, outcome in first_uses:
            chat_counts[outcome] += 1
            person_counts[person][outcome] += 1
        chat_total = sum(chat_counts.values()) or 1
        expected = {key: chat_counts.get(key, 0) / chat_total for key in OUTCOME_KEYS}
        log_e = 0.0
        log_p = 0.0
        for person, _day, outcome in second_uses:
            e_k = max(expected.get(outcome, 0.0), 1e-9)
            counts = person_counts.get(person) or {}
            total = sum(counts.values())
            pulled = (counts.get(outcome, 0) + 20 * e_k) / (total + 20)
            log_e += float(np.log(e_k))
            log_p += float(np.log(max(pulled, 1e-9)))
        gains.append((log_p - log_e) / len(second_uses))
    if not gains:
        return {"personal": False, "gain": 0.0, "p_value": 1.0, "reason": "too_few_uses"}
    gain = float(np.mean(gains))
    p_value = (1 + sum(item <= 0 for item in gains)) / (1 + len(gains))
    personal = gain > 0 and p_value <= 0.05
    return {
        "personal": personal,
        "gain": gain,
        "p_value": p_value,
        "reason": None if personal else "not_personal",
        "label": "личный знак" if personal else "личных различий не видно",
    }


def form06_surroundings_change(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    sign_key: str,
    *,
    shuffles: int = FORM06_SHUFFLES,
    seed: str = "form06",
) -> dict[str, Any]:
    """FORM-06: Jensen-Shannon surroundings change with activity-day shuffles."""
    by_day: dict[int, list[str]] = defaultdict(list)
    for use, fact, sender_id in _isolated_uses(session, corpus_id, snapshot_id):
        if use.sign_key != sign_key or sender_id is None:
            continue
        by_day[int(fact.activity_day)].append(fact.after_class)
    days = sorted(by_day)
    if len(days) < 2:
        return {"changed": False, "reason": "too_few_uses", "distance": 0.0, "p_value": 1.0}
    mid = days[len(days) // 2]
    early: dict[str, int] = defaultdict(int)
    late: dict[str, int] = defaultdict(int)
    for day, outcomes in by_day.items():
        bucket = early if day < mid else late
        for outcome in outcomes:
            bucket[outcome] += 1
    if sum(early.values()) < 40 or sum(late.values()) < 40:
        return {"changed": False, "reason": "too_few_uses", "distance": 0.0, "p_value": 1.0}
    observed = _js_distance(early, late, OUTCOME_KEYS)
    material = int(hashlib.sha256(f"{seed}:{sign_key}".encode()).hexdigest()[:16], 16)
    rng = np.random.default_rng(material)
    exceed = 0
    day_list = list(days)
    for _ in range(max(shuffles, 1)):
        rng.shuffle(day_list)
        cut = max(1, len(day_list) // 2)
        left_days = set(day_list[:cut])
        left: dict[str, int] = defaultdict(int)
        right: dict[str, int] = defaultdict(int)
        for day, outcomes in by_day.items():
            bucket = left if day in left_days else right
            for outcome in outcomes:
                bucket[outcome] += 1
        if _js_distance(left, right, OUTCOME_KEYS) >= observed:
            exceed += 1
    p_value = (1 + exceed) / (1 + max(shuffles, 1))
    changed = p_value <= 0.10
    return {
        "changed": changed,
        "distance": observed,
        "p_value": p_value,
        "reason": None if changed else "no_change",
    }


def list_glosses(
    session: Session, corpus_id: str, sign_key: str | None = None
) -> list[dict[str, Any]]:
    query = select(ChatDictionaryEntry).where(ChatDictionaryEntry.corpus_id == corpus_id)
    if sign_key is not None:
        query = query.where(ChatDictionaryEntry.sign_key == sign_key)
    rows = list(
        session.scalars(
            query.order_by(ChatDictionaryEntry.sign_key, ChatDictionaryEntry.id)
        )
    )
    return [
        {
            "id": row.id,
            "sign_key": row.sign_key,
            "gloss": row.gloss,
            "participant_id": row.participant_id,
            "evidence": row.evidence,
            "supersedes_id": row.supersedes_id,
            "status": row.status,
        }
        for row in rows
    ]


def put_gloss(
    session: Session,
    corpus_id: str,
    sign_key: str,
    gloss: str,
    evidence: list[dict[str, Any]],
    *,
    participant_id: str | None = None,
) -> ChatDictionaryEntry:
    if len(evidence) > 10:
        raise ValueError("dictionary evidence holds at most 10 spans")
    if participant_id is not None:
        participant = session.get(Participant, participant_id)
        if participant is None or participant.corpus_id != corpus_id:
            raise LookupError("participant not found")
    current = session.scalar(
        select(ChatDictionaryEntry).where(
            ChatDictionaryEntry.corpus_id == corpus_id,
            ChatDictionaryEntry.sign_key == sign_key,
            ChatDictionaryEntry.status == "active",
            ChatDictionaryEntry.participant_id == participant_id
            if participant_id is not None
            else ChatDictionaryEntry.participant_id.is_(None),
        )
    )
    supersedes = None
    if current is not None:
        current.status = "superseded"
        supersedes = current.id
    entry = ChatDictionaryEntry(
        id=new_id(),
        corpus_id=corpus_id,
        sign_key=sign_key,
        gloss=gloss,
        valid_from=datetime.now(UTC),
        valid_to=None,
        participant_id=participant_id,
        evidence=evidence,
        supersedes_id=supersedes,
        status="active",
    )
    session.add(entry)
    session.flush()
    return entry


def sign_card(
    session: Session, corpus_id: str, snapshot_id: str, sign_key: str
) -> dict[str, Any]:
    uses = 0
    people: set[str] = set()
    talks: set[str] = set()
    days: set[int] = set()
    after: dict[str, int] = defaultdict(int)
    for use, fact, sender_id in _isolated_uses(session, corpus_id, snapshot_id):
        if use.sign_key != sign_key:
            continue
        uses += 1
        after[fact.after_class] += 1
        talks.add(fact.talk_id)
        days.add(fact.activity_day)
        if sender_id is not None:
            people.add(sender_id)
    return {
        "sign_key": sign_key,
        "uses": uses,
        "people": len(people),
        "talks": len(talks),
        "days": len(days),
        "after_class": dict(after),
        "glosses": list_glosses(session, corpus_id, sign_key),
        "form05": form05_personal_sign(session, corpus_id, snapshot_id, sign_key, repeats=40),
        "form06": form06_surroundings_change(
            session, corpus_id, snapshot_id, sign_key, shuffles=80
        ),
    }


def person_expression(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    participant_id: str,
    limit: int = 5,
    *,
    index: SignSnapshotIndex | None = None,
) -> dict[str, Any]:
    if index is None:
        if _profile_off(session, corpus_id, participant_id):
            return {"items": [], "reason": "profile_off"}
        participant = session.get(Participant, participant_id)
        if participant is None or participant.corpus_id != corpus_id:
            return {"items": [], "reason": "not_found"}
        bound = build_sign_snapshot_index(session, corpus_id, snapshot_id)
    else:
        bound = _bound_sign_index(session, corpus_id, snapshot_id, index)
        if participant_id in bound.hidden_ids:
            return {"items": [], "reason": "profile_off"}
        if participant_id not in bound.participant_ids:
            return {"items": [], "reason": "not_found"}
    aggregates = _aggregates_for(bound)
    grouped = aggregates.grouped_by_person.get(participant_id, {})
    person_rows = aggregates.person_rows.get(participant_id, ())
    items: list[dict[str, Any]] = []
    saw_floor = False
    for (sign_key, sign_kind), rows in grouped.items():
        uses = len(rows)
        talks = {row.talk_id for row in rows}
        days = {row.activity_day for row in rows}
        if uses < MIN_USES or len(talks) < MIN_TALKS or len(days) < MIN_DAYS:
            continue
        saw_floor = True
        if sign_kind in SENSITIVE_KINDS and not is_harmless(sign_key):
            continue
        expected = expected_share_e(
            session, corpus_id, snapshot_id, participant_id, sign_key, index=bound
        )
        kappa = aggregates.kappa_by_sign.get(sign_key)
        if kappa is None:
            raw_counts = aggregates.person_sign_after.get(sign_key, {})
            person_counts: dict[str, dict[str, int]] = {
                person: dict(counts) for person, counts in raw_counts.items()
            }
            expected_by_person = {
                person: expected_share_e(
                    session, corpus_id, snapshot_id, person, sign_key, index=bound
                )
                for person in person_counts
            }
            kappa = choose_kappa(person_counts, expected_by_person)
            aggregates.kappa_by_sign[sign_key] = kappa
        raw_counts = aggregates.person_sign_after.get(sign_key, {})
        person_counts = {
            person: dict(counts) for person, counts in raw_counts.items()
        }
        counts = dict(person_counts.get(participant_id) or _outcome_table(rows))
        gate = form04_otherwise(
            counts,
            expected,
            kappa,
            seed=f"{corpus_id}:{snapshot_id}:{participant_id}:{sign_key}",
        )
        if not gate["passes"]:
            continue
        person_share = uses / max(len(person_rows), 1)
        items.append(
            {
                "sign_key": sign_key,
                "sign_kind": sign_kind,
                "statement": "иначе",
                "person_share": person_share,
                "chat_share": expected,
                "uses": uses,
                "talks": len(talks),
                "days": len(days),
                "kappa": kappa,
                "otherwise": gate,
                "certainty": "estimated",
                "evidence": [
                    {
                        "message_id": row.message_id,
                        "start": row.start_codepoint,
                        "end": row.end_codepoint,
                    }
                    for row in rows[:5]
                ],
            }
        )
    items.sort(key=lambda item: (-item["uses"], item["sign_key"]))
    if not items:
        return {"items": [], "reason": "no_personal_difference" if saw_floor else "too_few_uses"}
    return {"items": items[:limit], "reason": None}


def person_acts(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    participant_id: str,
) -> dict[str, Any]:
    if _profile_off(session, corpus_id, participant_id):
        return {
            "thanks": 0,
            "apology": 0,
            "support": 0,
            "welcome": 0,
            "echo": 0,
            "evidence": [],
            "reason": "profile_off",
        }
    participant = session.get(Participant, participant_id)
    if participant is None or participant.corpus_id != corpus_id:
        return {
            "thanks": 0,
            "apology": 0,
            "support": 0,
            "welcome": 0,
            "echo": 0,
            "evidence": [],
            "reason": "not_found",
        }
    counts = {"thanks": 0, "apology": 0, "support": 0, "welcome": 0, "echo": 0}
    evidence: list[dict[str, str]] = []
    rows = session.execute(
        select(SnapshotToneFact, Participant.id)
        .join(Message, Message.id == SnapshotToneFact.message_id)
        .join(Conversation, Conversation.id == Message.conversation_id)
        .join(CorpusSnapshot, CorpusSnapshot.id == SnapshotToneFact.snapshot_id)
        .outerjoin(
            Participant,
            (Participant.id == Message.sender_id) & (Participant.corpus_id == corpus_id),
        )
        .where(
            SnapshotToneFact.snapshot_id == snapshot_id,
            SnapshotToneFact.corpus_id == corpus_id,
            CorpusSnapshot.corpus_id == corpus_id,
            Conversation.corpus_id == corpus_id,
            Participant.id == participant_id,
        )
    )
    for fact, sender_id in rows:
        if sender_id is None:
            continue
        mapping = {
            "thanks": "thanks",
            "sorry": "apology",
            "support": "support",
            "welcome": "welcome",
            "echo": "echo",
        }
        hit = False
        for cue, field in mapping.items():
            if has_cue(int(fact.cues), cue):
                counts[field] += 1
                hit = True
        if hit and len(evidence) < 10:
            evidence.append({"message_id": fact.message_id})
    return {**counts, "evidence": evidence, "reason": None}

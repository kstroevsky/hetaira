"""Barnum specificity, split-half stability, and deterministic base rates."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import (
    Conversation,
    CorpusSnapshot,
    Message,
    MessageRevision,
    Participant,
    SnapshotMessageRevision,
)
from ..models_profiles import PersonProfileSettings, PortraitTrial
from ..text import normalize_text

BARNUM_SHARE_THRESHOLD = 0.50
BARNUM_SPECIFICITY_THRESHOLD = 0.35
SPLIT_HALF_STABLE = 0.70
RELIABILITY_GATE = 0.70
EPSILON = 1e-9


def as_utc(moment: datetime) -> datetime:
    if moment.tzinfo is None:
        return moment.replace(tzinfo=UTC)
    return moment.astimezone(UTC)


def _median(values: Sequence[float]) -> float | None:
    if not values:
        return None
    ordered = sorted(float(item) for item in values)
    mid = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[mid]
    return (ordered[mid - 1] + ordered[mid]) / 2.0


def _quantile(values: Sequence[float], q: float) -> float | None:
    if not values:
        return None
    ordered = sorted(float(item) for item in values)
    if len(ordered) == 1:
        return ordered[0]
    pos = (len(ordered) - 1) * q
    low = int(pos)
    high = min(low + 1, len(ordered) - 1)
    frac = pos - low
    return ordered[low] * (1.0 - frac) + ordered[high] * frac


def iqr(values: Sequence[float]) -> float:
    q1 = _quantile(values, 0.25)
    q3 = _quantile(values, 0.75)
    if q1 is None or q3 is None:
        return 0.0
    return max(0.0, q3 - q1)


@dataclass(frozen=True, slots=True)
class SnapshotTurn:
    message_id: str
    revision_id: str
    sender_id: str | None
    sent_at: datetime
    text: str
    day: str


def require_snapshot(session: Session, corpus_id: str, snapshot_id: str) -> CorpusSnapshot:
    snapshot = session.get(CorpusSnapshot, snapshot_id)
    if snapshot is None or snapshot.corpus_id != corpus_id:
        raise ValueError("snapshot_not_found")
    return snapshot


def profile_off_ids(session: Session, corpus_id: str) -> set[str]:
    rows = session.execute(
        select(PersonProfileSettings.participant_id).where(
            PersonProfileSettings.corpus_id == corpus_id,
            PersonProfileSettings.profile_off.is_(True),
        )
    ).all()
    return {row[0] for row in rows}


def reserved_ids(session: Session, corpus_id: str, snapshot_id: str) -> set[str]:
    rows = session.execute(
        select(PortraitTrial.participant_id).where(
            PortraitTrial.corpus_id == corpus_id,
            PortraitTrial.snapshot_id == snapshot_id,
            PortraitTrial.state == "reserved",
        )
    ).all()
    return {row[0] for row in rows}


def load_snapshot_turns(
    session: Session, corpus_id: str, snapshot_id: str
) -> tuple[SnapshotTurn, ...]:
    require_snapshot(session, corpus_id, snapshot_id)
    rows = session.execute(
        select(
            Message.id,
            SnapshotMessageRevision.revision_id,
            Message.sender_id,
            Message.resolved_timestamp,
            MessageRevision.text,
            Participant.corpus_id,
        )
        .join(
            SnapshotMessageRevision,
            (SnapshotMessageRevision.message_id == Message.id)
            & (SnapshotMessageRevision.snapshot_id == snapshot_id),
        )
        .join(
            MessageRevision,
            (MessageRevision.id == SnapshotMessageRevision.revision_id)
            & (MessageRevision.message_id == Message.id),
        )
        .join(Conversation, Conversation.id == Message.conversation_id)
        .join(CorpusSnapshot, CorpusSnapshot.id == SnapshotMessageRevision.snapshot_id)
        .outerjoin(
            Participant,
            (Participant.id == Message.sender_id) & (Participant.corpus_id == corpus_id),
        )
        .where(
            SnapshotMessageRevision.snapshot_id == snapshot_id,
            CorpusSnapshot.corpus_id == corpus_id,
            Conversation.corpus_id == corpus_id,
        )
        .order_by(Message.resolved_timestamp, Message.id)
    ).all()
    turns: list[SnapshotTurn] = []
    for message_id, revision_id, sender_id, sent_at, text, participant_corpus in rows:
        resolved_sender = sender_id if participant_corpus == corpus_id else None
        stamp = as_utc(sent_at)
        turns.append(
            SnapshotTurn(
                message_id=message_id,
                revision_id=revision_id,
                sender_id=resolved_sender,
                sent_at=stamp,
                text=normalize_text(text or ""),
                day=stamp.date().isoformat(),
            )
        )
    return tuple(turns)


def active_member_ids(
    turns: Sequence[SnapshotTurn],
    *,
    excluded_ids: set[str],
) -> tuple[str, ...]:
    seen: set[str] = set()
    for turn in turns:
        if turn.sender_id is None:
            continue
        if turn.sender_id in excluded_ids:
            continue
        seen.add(turn.sender_id)
    return tuple(sorted(seen))


def member_token_hits(
    turns: Sequence[SnapshotTurn],
    token: str,
    *,
    excluded_ids: set[str],
) -> dict[str, int]:
    needle = normalize_text(token).casefold()
    hits: dict[str, int] = {}
    if not needle:
        return hits
    for turn in turns:
        if turn.sender_id is None or turn.sender_id in excluded_ids:
            continue
        if needle in turn.text.casefold():
            hits[turn.sender_id] = hits.get(turn.sender_id, 0) + 1
    return hits


def compute_base_rate(
    *,
    turns: Sequence[SnapshotTurn],
    token: str | None,
    excluded_ids: set[str],
    fitting_ids: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Share of active members who fit. Null senders, profile_off, reserved stay out."""
    active = active_member_ids(turns, excluded_ids=excluded_ids)
    if fitting_ids is None:
        hits = member_token_hits(turns, token or "", excluded_ids=excluded_ids)
        fit = tuple(sorted(pid for pid in hits if pid in set(active)))
    else:
        allowed = set(active)
        fit = tuple(sorted(pid for pid in fitting_ids if pid in allowed))
    n_active = len(active)
    n_fit = len(fit)
    rate = (n_fit / n_active) if n_active else 0.0
    return {
        "rate": rate,
        "n_fit": n_fit,
        "n_active": n_active,
        "fit_share": rate,
        "fitting_ids": list(fit),
        "excluded_null_sender": True,
        "excluded_profile_off": True,
        "is_barnum_generic": bool(n_active > 0 and rate > BARNUM_SHARE_THRESHOLD),
    }


def barnum_specificity(
    *,
    claim_value: float,
    community_values: Sequence[float],
    reliability: float | None,
    search_ran: bool,
    fit_share: float,
) -> dict[str, Any]:
    median = _median(community_values)
    spread = iqr(community_values)
    reliability_ok = (
        1.0 if reliability is not None and reliability >= RELIABILITY_GATE else 0.0
    )
    search_ok = 1.0 if search_ran else 0.0
    if median is None:
        score = 0.0
    else:
        delta = abs(float(claim_value) - median) / max(spread, EPSILON)
        score = delta * reliability_ok * search_ok
    generic = bool(
        fit_share > BARNUM_SHARE_THRESHOLD or score < BARNUM_SPECIFICITY_THRESHOLD
    )
    return {
        "score": float(score),
        "is_barnum_generic": generic,
        "claim_value": float(claim_value),
        "community_median": median,
        "community_iqr": spread,
        "reliability_gate": reliability_ok,
        "search_ran": search_ok,
        "fit_share": float(fit_share),
        "threshold": BARNUM_SPECIFICITY_THRESHOLD,
    }


def split_half_score(
    turns: Sequence[SnapshotTurn],
    *,
    token: str | None,
    participant_id: str | None,
    excluded_ids: set[str],
) -> dict[str, Any]:
    eligible = [
        turn
        for turn in turns
        if turn.sender_id is not None and turn.sender_id not in excluded_ids
    ]
    if participant_id is not None:
        eligible = [turn for turn in eligible if turn.sender_id == participant_id]
    if not eligible:
        return {
            "score": 0.0,
            "early": 0.0,
            "late": 0.0,
            "n_early": 0,
            "n_late": 0,
            "stable": False,
        }
    mid = len(eligible) // 2
    early = eligible[:mid] or eligible[:1]
    late = eligible[mid:] or eligible[-1:]
    needle = normalize_text(token).casefold() if token else ""

    def _rate(chunk: Sequence[SnapshotTurn]) -> float:
        if not chunk:
            return 0.0
        if not needle:
            return 1.0
        hits = sum(1 for turn in chunk if needle in turn.text.casefold())
        return hits / len(chunk)

    early_rate = _rate(early)
    late_rate = _rate(late)
    denom = max(early_rate, late_rate, EPSILON)
    score = 1.0 - abs(early_rate - late_rate) / denom
    return {
        "score": float(score),
        "early": float(early_rate),
        "late": float(late_rate),
        "n_early": len(early),
        "n_late": len(late),
        "stable": bool(score >= SPLIT_HALF_STABLE),
    }

"""Cognitive-forcing review gates for claim challenge packets."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import ClaimChallengePacket, ClaimChallengeReview, new_id
from .barnum import require_snapshot
from .packets import get_packet

REVIEW_ACTIONS = frozenset(
    {"accept", "downgrade", "reject", "needs_more_evidence", "defer"}
)
ACTION_ALIASES = {
    "keep": "accept",
    "narrow": "downgrade",
    "needs_more_reading": "needs_more_evidence",
}


class CognitiveForcingError(ValueError):
    """Premature accept without viewing contradictions or competing explanations. HTTP 422."""


def _normalize_action(action: str) -> str:
    key = (action or "").strip()
    mapped = ACTION_ALIASES.get(key, key)
    if mapped not in REVIEW_ACTIONS:
        raise ValueError("review_action_invalid")
    return mapped


def _contradict_nonempty(packet: ClaimChallengePacket) -> bool:
    raw = packet.contradict
    if isinstance(raw, dict):
        spans = raw.get("spans") or []
        return bool(spans) or raw.get("status") == "found"
    if isinstance(raw, list):
        return bool(raw)
    return False


def _barnum_generic(packet: ClaimChallengePacket) -> bool:
    if packet.state == "barnum_warning":
        return True
    if isinstance(packet.base_rate, dict) and packet.base_rate.get("is_barnum_generic"):
        return True
    score = packet.barnum_specificity
    return bool(score is not None and float(score) < 0.35)


def record_review(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    packet_id: str,
    action: str,
    *,
    contradictions_viewed: bool = False,
    competing_considered: bool = False,
    rationale: str | None = None,
    actor: str | None = None,
) -> ClaimChallengeReview:
    packet = get_packet(session, corpus_id, snapshot_id, packet_id)
    normalized = _normalize_action(action)
    note = (rationale or "").strip()
    if normalized == "accept":
        if not contradictions_viewed or not competing_considered:
            raise CognitiveForcingError("cognitive_forcing_required")
        needs_rationale = _barnum_generic(packet) or _contradict_nonempty(packet)
        if needs_rationale and not note:
            raise CognitiveForcingError("rationale_required")
        if packet.state == "suppressed":
            raise CognitiveForcingError("packet_suppressed")
    payload = {
        "rationale": note,
        "contradictions_viewed": bool(contradictions_viewed),
        "competing_considered": bool(competing_considered),
        "action": normalized,
    }
    row = ClaimChallengeReview(
        id=new_id(),
        corpus_id=corpus_id,
        snapshot_id=snapshot_id,
        packet_id=packet.id,
        action=normalized,
        note=_encode_note(payload),
        actor=actor,
        decided_at=datetime.now(UTC),
    )
    session.add(row)
    session.flush()
    return row


def _encode_note(payload: dict[str, Any]) -> str:
    rationale = str(payload.get("rationale") or "")
    viewed = "1" if payload.get("contradictions_viewed") else "0"
    considered = "1" if payload.get("competing_considered") else "0"
    return f"v={viewed};c={considered};r={rationale}"


def review_history(
    session: Session, corpus_id: str, snapshot_id: str, packet_id: str
) -> list[dict[str, Any]]:
    get_packet(session, corpus_id, snapshot_id, packet_id)
    rows = session.scalars(
        select(ClaimChallengeReview)
        .where(
            ClaimChallengeReview.corpus_id == corpus_id,
            ClaimChallengeReview.snapshot_id == snapshot_id,
            ClaimChallengeReview.packet_id == packet_id,
        )
        .order_by(ClaimChallengeReview.decided_at, ClaimChallengeReview.id)
    ).all()
    history: list[dict[str, Any]] = []
    for row in rows:
        history.append(
            {
                "id": row.id,
                "action": row.action,
                "note": row.note,
                "actor": row.actor,
                "decided_at": row.decided_at.isoformat() if row.decided_at else None,
            }
        )
    return history


def latest_review_status(
    session: Session, corpus_id: str, snapshot_id: str, packet_id: str
) -> dict[str, Any]:
    history = review_history(session, corpus_id, snapshot_id, packet_id)
    if not history:
        return {"action": None, "review_id": None, "n_reviews": 0}
    latest = history[-1]
    return {
        "action": latest["action"],
        "review_id": latest["id"],
        "n_reviews": len(history),
        "actor": latest["actor"],
    }


def calibration_summary(
    session: Session, corpus_id: str, snapshot_id: str
) -> dict[str, Any]:
    require_snapshot(session, corpus_id, snapshot_id)
    packets = session.scalars(
        select(ClaimChallengePacket).where(
            ClaimChallengePacket.corpus_id == corpus_id,
            ClaimChallengePacket.snapshot_id == snapshot_id,
        )
    ).all()
    n_packets = len(packets)
    n_barnum = sum(1 for packet in packets if _barnum_generic(packet))
    reviews = session.scalars(
        select(ClaimChallengeReview).where(
            ClaimChallengeReview.corpus_id == corpus_id,
            ClaimChallengeReview.snapshot_id == snapshot_id,
        )
    ).all()
    latest_by_packet: dict[str, ClaimChallengeReview] = {}
    for row in sorted(reviews, key=lambda item: (item.decided_at, item.id)):
        latest_by_packet[row.packet_id] = row
    n_reviewed = len(latest_by_packet)
    n_accept = sum(1 for row in latest_by_packet.values() if row.action == "accept")
    return {
        "n_packets": n_packets,
        "n_barnum_warning": n_barnum,
        "barnum_warning_rate": (n_barnum / n_packets) if n_packets else 0.0,
        "n_reviewed": n_reviewed,
        "n_accept": n_accept,
        "acceptance_rate": (n_accept / n_reviewed) if n_reviewed else 0.0,
    }

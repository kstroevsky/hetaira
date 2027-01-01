"""Reconciliation links and fact reviews. Never fabricates a third claim text."""

from __future__ import annotations

from collections import defaultdict
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import (
    CorpusSnapshot,
    ProfileFactReconciliationLink,
    ProfileFactReview,
    ProfilePeerFactClaim,
    ProfileSelfFactClaim,
    new_id,
    now_utc,
)

LIVE_SKIP = frozenset({"vetoed_play", "rejected", "expired", "superseded"})
TEASE_WINDOW = timedelta(days=7)


def _as_utc(moment: datetime) -> datetime:
    if moment.tzinfo is None:
        return moment.replace(tzinfo=UTC)
    return moment.astimezone(UTC)
REVIEW_ACTIONS = frozenset({"confirm", "reject", "expire", "supersede", "note"})
CLAIM_TABLES = frozenset({"self", "peer"})


class FactReviewError(ValueError):
    """Invalid review action, claim table, or scoped claim."""


def _require_snapshot(session: Session, corpus_id: str, snapshot_id: str) -> CorpusSnapshot:
    snapshot = session.get(CorpusSnapshot, snapshot_id)
    if snapshot is None or snapshot.corpus_id != corpus_id:
        raise LookupError("snapshot_not_found")
    return snapshot


def _live_self(
    session: Session, corpus_id: str, snapshot_id: str, run_id: str
) -> list[ProfileSelfFactClaim]:
    rows = list(
        session.scalars(
            select(ProfileSelfFactClaim).where(
                ProfileSelfFactClaim.corpus_id == corpus_id,
                ProfileSelfFactClaim.snapshot_id == snapshot_id,
                ProfileSelfFactClaim.run_id == run_id,
            )
        )
    )
    return [row for row in rows if row.state not in LIVE_SKIP]


def _live_peer(
    session: Session, corpus_id: str, snapshot_id: str, run_id: str
) -> list[ProfilePeerFactClaim]:
    rows = list(
        session.scalars(
            select(ProfilePeerFactClaim).where(
                ProfilePeerFactClaim.corpus_id == corpus_id,
                ProfilePeerFactClaim.snapshot_id == snapshot_id,
                ProfilePeerFactClaim.run_id == run_id,
            )
        )
    )
    return [row for row in rows if row.state not in LIVE_SKIP]


def _key(target_id: str, domain: str, slot: str, thing_norm: str) -> tuple[str, str, str, str]:
    return (target_id, domain, slot, thing_norm)


def reconcile_run(
    session: Session, corpus_id: str, snapshot_id: str, run_id: str
) -> list[ProfileFactReconciliationLink]:
    """Write D-F4 links for one fact run. Does not invent claim text."""
    _require_snapshot(session, corpus_id, snapshot_id)
    existing = list(
        session.scalars(
            select(ProfileFactReconciliationLink).where(
                ProfileFactReconciliationLink.corpus_id == corpus_id,
                ProfileFactReconciliationLink.snapshot_id == snapshot_id,
                ProfileFactReconciliationLink.run_id == run_id,
            )
        )
    )
    for row in existing:
        session.delete(row)
    session.flush()

    self_rows = _live_self(session, corpus_id, snapshot_id, run_id)
    peer_rows = _live_peer(session, corpus_id, snapshot_id, run_id)
    tease_self = [
        row
        for row in session.scalars(
            select(ProfileSelfFactClaim).where(
                ProfileSelfFactClaim.corpus_id == corpus_id,
                ProfileSelfFactClaim.snapshot_id == snapshot_id,
                ProfileSelfFactClaim.run_id == run_id,
            )
        )
        if row.state == "vetoed_play" or row.modality == "ironic_or_teasing"
    ]
    tease_peer = [
        row
        for row in session.scalars(
            select(ProfilePeerFactClaim).where(
                ProfilePeerFactClaim.corpus_id == corpus_id,
                ProfilePeerFactClaim.snapshot_id == snapshot_id,
                ProfilePeerFactClaim.run_id == run_id,
            )
        )
        if row.state == "vetoed_play" or row.modality == "ironic_or_teasing"
    ]
    tease_keys = {
        _key(row.target_id, row.domain, row.slot, row.thing_norm)
        for row in (*tease_self, *tease_peer)
    }

    self_by: dict[tuple[str, str, str, str], list[ProfileSelfFactClaim]] = defaultdict(list)
    peer_by: dict[tuple[str, str, str, str], list[ProfilePeerFactClaim]] = defaultdict(list)
    self_slots: dict[tuple[str, str, str], list[ProfileSelfFactClaim]] = defaultdict(list)
    peer_slots: dict[tuple[str, str, str], list[ProfilePeerFactClaim]] = defaultdict(list)

    for row in self_rows:
        self_by[_key(row.target_id, row.domain, row.slot, row.thing_norm)].append(row)
        self_slots[(row.target_id, row.domain, row.slot)].append(row)
    for row in peer_rows:
        peer_by[_key(row.target_id, row.domain, row.slot, row.thing_norm)].append(row)
        peer_slots[(row.target_id, row.domain, row.slot)].append(row)

    written: list[ProfileFactReconciliationLink] = []
    keys = set(self_by) | set(peer_by) | tease_keys

    def add(
        target_id: str,
        domain: str,
        slot: str,
        thing_norm: str,
        state: str,
        self_ids: list[str],
        peer_ids: list[str],
        sources: int,
    ) -> None:
        link = ProfileFactReconciliationLink(
            id=new_id(),
            corpus_id=corpus_id,
            run_id=run_id,
            snapshot_id=snapshot_id,
            target_id=target_id,
            domain=domain,
            slot=slot,
            thing_norm=thing_norm,
            state=state,
            self_claim_ids=sorted(self_ids),
            peer_claim_ids=sorted(peer_ids),
            independent_peer_sources=sources,
        )
        session.add(link)
        written.append(link)

    contradicted_slots: set[tuple[str, str, str]] = set()
    for slot_key, self_claims in self_slots.items():
        peer_claims = peer_slots.get(slot_key, [])
        if not self_claims or not peer_claims:
            continue
        self_things = {(row.thing_norm, row.polarity) for row in self_claims}
        peer_things = {(row.thing_norm, row.polarity) for row in peer_claims}
        incompatible = False
        for self_thing, self_pol in self_things:
            for peer_thing, peer_pol in peer_things:
                if self_thing != peer_thing or self_pol != peer_pol:
                    incompatible = True
        if incompatible and self_things != peer_things:
            target_id, domain, slot = slot_key
            self_ids = [row.id for row in self_claims]
            peer_ids = [row.id for row in peer_claims]
            sources = len({row.speaker_id for row in peer_claims})
            add(
                target_id,
                domain,
                slot,
                self_claims[0].thing_norm,
                "self_peer_tension",
                self_ids,
                peer_ids,
                sources,
            )
            contradicted_slots.add(slot_key)

    for key in sorted(keys):
        target_id, domain, slot, thing_norm = key
        self_claims = self_by.get(key, [])
        peer_claims = peer_by.get(key, [])
        sources = len({row.speaker_id for row in peer_claims})
        self_ids = [row.id for row in self_claims]
        peer_ids = [row.id for row in peer_claims]
        later_self = [
            row
            for row in self_slots.get((target_id, domain, slot), [])
            if row.thing_norm != thing_norm
            and self_claims
            and row.observed_at > max(item.observed_at for item in self_claims)
        ]
        tease = key in tease_keys or any(
            row.modality == "ironic_or_teasing" for row in (*self_claims, *peer_claims)
        )
        if not tease and self_claims and peer_claims:
            for self_row in self_slots.get((target_id, domain, slot), []):
                for peer_row in peer_slots.get((target_id, domain, slot), []):
                    incompatible = (
                        self_row.thing_norm != peer_row.thing_norm
                        or self_row.polarity != peer_row.polarity
                    )
                    if not incompatible:
                        continue
                    delta = abs(
                        (
                            _as_utc(self_row.observed_at) - _as_utc(peer_row.observed_at)
                        ).total_seconds()
                    )
                    if delta <= TEASE_WINDOW.total_seconds():
                        tease = True
        if later_self:
            add(
                target_id,
                domain,
                slot,
                thing_norm,
                "superseded_temporal",
                self_ids,
                peer_ids,
                sources,
            )
            continue
        if tease:
            add(
                target_id,
                domain,
                slot,
                thing_norm,
                "ironic_or_teasing_suspected",
                self_ids,
                peer_ids,
                sources,
            )
            continue
        if (target_id, domain, slot) in contradicted_slots:
            continue
        if self_claims and peer_claims:
            add(
                target_id,
                domain,
                slot,
                thing_norm,
                "self_and_peer_aligned",
                self_ids,
                peer_ids,
                sources,
            )
        elif self_claims:
            add(target_id, domain, slot, thing_norm, "self_only", self_ids, [], 0)
        elif sources >= 2:
            add(
                target_id,
                domain,
                slot,
                thing_norm,
                "peer_corroborated_multi",
                [],
                peer_ids,
                sources,
            )
        elif sources == 1:
            add(target_id, domain, slot, thing_norm, "peer_only_single", [], peer_ids, 1)

    session.flush()
    return written


def record_fact_review(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    *,
    claim_table: str,
    claim_id: str,
    action: str,
    note: str | None = None,
    decided_at: datetime | None = None,
) -> ProfileFactReview:
    _require_snapshot(session, corpus_id, snapshot_id)
    if claim_table not in CLAIM_TABLES:
        raise FactReviewError("claim_table_invalid")
    if action not in REVIEW_ACTIONS:
        raise FactReviewError("action_invalid")
    if note is not None and len(note) > 500:
        raise FactReviewError("note_too_long")
    model = ProfileSelfFactClaim if claim_table == "self" else ProfilePeerFactClaim
    claim = session.get(model, claim_id)
    if (
        claim is None
        or claim.corpus_id != corpus_id
        or claim.snapshot_id != snapshot_id
    ):
        raise FactReviewError("claim_not_found")
    review = ProfileFactReview(
        id=new_id(),
        corpus_id=corpus_id,
        snapshot_id=snapshot_id,
        claim_table=claim_table,
        claim_id=claim_id,
        action=action,
        note=note,
        decided_at=decided_at or now_utc(),
    )
    session.add(review)
    session.flush()
    return review


def latest_reviews(
    session: Session, corpus_id: str, snapshot_id: str
) -> dict[tuple[str, str], ProfileFactReview]:
    rows = list(
        session.scalars(
            select(ProfileFactReview)
            .where(
                ProfileFactReview.corpus_id == corpus_id,
                ProfileFactReview.snapshot_id == snapshot_id,
            )
            .order_by(ProfileFactReview.decided_at, ProfileFactReview.id)
        )
    )
    latest: dict[tuple[str, str], ProfileFactReview] = {}
    for row in rows:
        latest[(row.claim_table, row.claim_id)] = row
    return latest


def apply_review_state(claim_state: str, review: ProfileFactReview | None) -> str:
    if review is None:
        return claim_state
    mapping = {
        "confirm": "confirmed",
        "reject": "rejected",
        "expire": "expired",
        "supersede": "superseded",
        "note": claim_state,
    }
    return mapping.get(review.action, claim_state)


def reviewed_claim_payload(
    claim: ProfileSelfFactClaim | ProfilePeerFactClaim,
    *,
    provenance: str,
    review: ProfileFactReview | None,
) -> dict[str, Any]:
    state = apply_review_state(claim.state, review)
    payload = {
        "id": claim.id,
        "provenance": provenance,
        "speaker_id": claim.speaker_id,
        "target_id": claim.target_id,
        "message_id": claim.message_id,
        "revision_id": claim.revision_id,
        "span_start": claim.span_start,
        "span_end": claim.span_end,
        "domain": claim.domain,
        "slot": claim.slot,
        "thing_norm": claim.thing_norm,
        "modality": claim.modality,
        "polarity": claim.polarity,
        "speech_act": claim.speech_act,
        "state": state,
        "rule": claim.rule,
    }
    if review is not None:
        payload["review_action"] = review.action
        payload["review_note"] = review.note
    return payload


__all__ = [
    "FactReviewError",
    "apply_review_state",
    "latest_reviews",
    "reconcile_run",
    "record_fact_review",
    "reviewed_claim_payload",
]

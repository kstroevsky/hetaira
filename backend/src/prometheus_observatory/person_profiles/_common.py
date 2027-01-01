"""Shared person-profile helpers: canonical clusters, profile_off, fact joins."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..identity import CONFIRMED_LINKS, active_linked_clusters
from ..models import PersonMessageFact, PersonProfileSettings
from .scan import ArchiveScan, ScanRow, as_utc


def canonical_map(session: Session, corpus_id: str) -> dict[str, str]:
    """Map every linked participant id to the minimum confirmed-cluster member."""
    clusters = active_linked_clusters(session, corpus_id, kinds=CONFIRMED_LINKS)
    return {participant_id: min(members) for participant_id, members in clusters.items()}


def profile_off_ids(session: Session, corpus_id: str) -> set[str]:
    """Participant ids with ``PersonProfileSettings.profile_off`` in this corpus."""
    rows = session.scalars(
        select(PersonProfileSettings.participant_id).where(
            PersonProfileSettings.corpus_id == corpus_id,
            PersonProfileSettings.profile_off.is_(True),
        )
    )
    return set(rows)


def join_facts(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    scan: ArchiveScan,
) -> list[tuple[PersonMessageFact, ScanRow]]:
    """Join snapshot-scoped message facts to scan rows, ordered by UTC time."""
    facts = {
        fact.message_id: fact
        for fact in session.execute(
            select(PersonMessageFact).where(
                PersonMessageFact.corpus_id == corpus_id,
                PersonMessageFact.snapshot_id == snapshot_id,
            )
        ).scalars()
    }
    joined: list[tuple[PersonMessageFact, ScanRow]] = []
    for row in scan.rows:
        fact = facts.get(row.message_id)
        if fact is None:
            continue
        joined.append((fact, row))
    joined.sort(key=lambda item: (as_utc(item[1].sent_at), item[1].message_id))
    return joined

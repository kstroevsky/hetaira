"""Take a person's traces out of every archive that still holds them."""

from __future__ import annotations

from collections.abc import Collection

from sqlalchemy import delete, or_, select, union
from sqlalchemy.orm import Session

from .models import (
    CorpusReadEpoch,
    CorpusSnapshot,
    Message,
    ParticipantIdentity,
    SnapshotMessageReactor,
    SnapshotReadCache,
)


def purge_person(session: Session, external_ids: Collection[str]) -> None:
    """Delete what is derived and names these people. The caller commits."""
    # The commit changes these counters, for all archives in this order. Holding them from now on
    # stops a background write of an answer that was computed earlier (`_l2_insert`).
    session.execute(
        select(CorpusReadEpoch.corpus_id).order_by(CorpusReadEpoch.corpus_id).with_for_update()
    ).all()
    ids = sorted(external_ids)
    reacted = SnapshotMessageReactor.reactor_external_id.in_(ids)
    # Somebody can stand in an archive only through reactions, without a message of their own.
    archives = union(
        select(ParticipantIdentity.corpus_id).where(ParticipantIdentity.external_id.in_(ids)),
        select(CorpusSnapshot.corpus_id)
        .join(SnapshotMessageReactor, SnapshotMessageReactor.snapshot_id == CorpusSnapshot.id)
        .where(reacted),
    )
    session.execute(
        delete(SnapshotReadCache)
        .where(SnapshotReadCache.corpus_id.in_(archives))
        .execution_options(synchronize_session=False)
    )
    own_messages = (
        select(Message.id)
        .join(ParticipantIdentity, ParticipantIdentity.participant_id == Message.sender_id)
        .where(ParticipantIdentity.external_id.in_(ids))
    )
    affected_snapshots = list(
        session.scalars(
            select(SnapshotMessageReactor.snapshot_id)
            .where(or_(reacted, SnapshotMessageReactor.message_id.in_(own_messages)))
            .distinct()
            .order_by(SnapshotMessageReactor.snapshot_id)
        )
    )
    session.execute(
        delete(SnapshotMessageReactor)
        .where(or_(reacted, SnapshotMessageReactor.message_id.in_(own_messages)))
        .execution_options(synchronize_session=False)
    )
    from .snapshot_reactors import refresh_reactor_counts

    for snapshot_id in affected_snapshots:
        refresh_reactor_counts(session, snapshot_id)

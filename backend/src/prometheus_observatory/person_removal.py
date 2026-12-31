"""Take a person's traces out of every archive that still holds them."""

from __future__ import annotations

from collections.abc import Collection

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from .models import CorpusReadEpoch, ParticipantIdentity, SnapshotReadCache


def purge_person(session: Session, external_ids: Collection[str]) -> None:
    """Delete what is derived and names these people. The caller commits."""
    # The commit changes these counters, for all archives in this order. Holding them from now on
    # stops a background write of an answer that was computed earlier (`_l2_insert`).
    session.execute(
        select(CorpusReadEpoch.corpus_id).order_by(CorpusReadEpoch.corpus_id).with_for_update()
    ).all()
    archives = select(ParticipantIdentity.corpus_id).where(
        ParticipantIdentity.external_id.in_(sorted(external_ids))
    )
    session.execute(
        delete(SnapshotReadCache)
        .where(SnapshotReadCache.corpus_id.in_(archives))
        .execution_options(synchronize_session=False)
    )

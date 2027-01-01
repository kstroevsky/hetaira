"""Plan adapter: corpus-scoped participant ids onto the live global purge."""

from __future__ import annotations

from collections.abc import Collection

from sqlalchemy import select
from sqlalchemy.orm import Session

from prometheus_observatory.models import Participant, ParticipantIdentity
from prometheus_observatory.person_removal import purge_person as purge_person_by_external_ids


def purge_person(session: Session, corpus_id: str, participant_ids: Collection[str]) -> None:
    """Resolve participant ids in this corpus, then call the live exclusion purge.

    Ids that do not belong to ``corpus_id`` are ignored. Exclusion stays global:
    the live purge walks every archive holding those external ids.
    """
    wanted = sorted({item for item in participant_ids if item})
    if not wanted:
        return
    external_ids = list(
        session.scalars(
            select(ParticipantIdentity.external_id)
            .join(Participant, Participant.id == ParticipantIdentity.participant_id)
            .where(
                Participant.corpus_id == corpus_id,
                ParticipantIdentity.corpus_id == corpus_id,
                Participant.id.in_(wanted),
            )
            .order_by(ParticipantIdentity.external_id)
        )
    )
    if external_ids:
        purge_person_by_external_ids(session, external_ids)

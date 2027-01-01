"""Corpus-scoped purge adapter keeps the live exclusion signature."""

from __future__ import annotations

import inspect

from sqlalchemy.orm import Session

from prometheus_observatory.models import Corpus, Participant, ParticipantIdentity
from prometheus_observatory.person_removal import purge_person as live_purge_person
from prometheus_observatory.person_rules.removal import purge_person


def test_live_purge_signature_stays_session_and_external_ids() -> None:
    params = list(inspect.signature(live_purge_person).parameters)
    assert params == ["session", "external_ids"]


def test_plan_purge_ignores_participants_from_another_corpus(db_session: Session) -> None:
    first = Corpus(name="Первый", language="ru")
    second = Corpus(name="Второй", language="ru")
    db_session.add_all([first, second])
    db_session.flush()
    keep = Participant(corpus_id=first.id, display_name="А", pseudonym="p-a")
    other = Participant(corpus_id=second.id, display_name="Б", pseudonym="p-b")
    db_session.add_all([keep, other])
    db_session.flush()
    db_session.add_all(
        [
            ParticipantIdentity(
                corpus_id=first.id,
                participant_id=keep.id,
                platform="telegram",
                source_namespace="telegram",
                external_id="user-keep",
                display_name="А",
            ),
            ParticipantIdentity(
                corpus_id=second.id,
                participant_id=other.id,
                platform="telegram",
                source_namespace="telegram",
                external_id="user-other",
                display_name="Б",
            ),
        ]
    )
    db_session.commit()
    purge_person(db_session, first.id, [other.id, "missing"])
    db_session.commit()
    remaining = {
        row.external_id for row in db_session.query(ParticipantIdentity).all()
    }
    assert remaining == {"user-keep", "user-other"}

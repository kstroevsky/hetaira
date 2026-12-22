from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from prometheus_observatory.availability import (
    KNOWN,
    UNKNOWN,
    retrospective_fit_scope,
    revision_availability,
    snapshot_as_of,
    snapshot_availability,
)
from prometheus_observatory.importers import ImportService
from prometheus_observatory.models import Corpus, CorpusSnapshot, MessageRevision
from prometheus_observatory.object_store import ContentAddressedStore


def import_source(
    session: Session,
    tmp_path: Path,
    corpus: Corpus,
    source_path: Path,
    platform: str,
) -> None:
    with source_path.open("rb") as source:
        stored = ContentAddressedStore(tmp_path / "objects").put_stream(source)
    ImportService(session).import_object(
        corpus,
        stored,
        source_path.name,
        "application/json" if platform == "telegram" else "text/plain",
        platform,
    )


def test_telegram_edit_timestamp_controls_revision_availability(
    db_session: Session, tmp_path: Path
) -> None:
    corpus = Corpus(name="Edited Telegram", language="ru", privacy_policy="LOCAL_ONLY")
    db_session.add(corpus)
    db_session.commit()
    source_path = tmp_path / "edited.json"
    source_path.write_text(
        json.dumps(
            {
                "id": "edited-chat",
                "name": "Edited chat",
                "messages": [
                    {
                        "id": 1,
                        "type": "message",
                        "date": "2026-01-01T10:00:00+00:00",
                        "edited": "2026-01-02T12:00:00+00:00",
                        "from": "Анна",
                        "from_id": "anna",
                        "text": "Исправленный текст",
                    }
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    import_source(db_session, tmp_path, corpus, source_path, "telegram")
    revision = db_session.scalar(select(MessageRevision))
    assert revision is not None

    availability = revision_availability(db_session, revision.id)

    assert availability.status == KNOWN
    assert availability.event_at.isoformat().startswith("2026-01-01T10:00:00")
    assert availability.evidence_available_at is not None
    assert availability.evidence_available_at.isoformat().startswith("2026-01-02T12:00:00")
    assert availability.basis == "source_native_edit_timestamp"


def test_source_without_edit_evidence_does_not_backdate_exported_text(
    db_session: Session, tmp_path: Path
) -> None:
    corpus = Corpus(name="WhatsApp", language="ru", privacy_policy="LOCAL_ONLY")
    db_session.add(corpus)
    db_session.commit()
    source_path = tmp_path / "whatsapp.txt"
    source_path.write_text(
        "[01/01/2026, 10:00] Anna: Текст из экспорта\n",
        encoding="utf-8",
    )
    import_source(db_session, tmp_path, corpus, source_path, "whatsapp")
    revision = db_session.scalar(select(MessageRevision))
    assert revision is not None

    availability = revision_availability(db_session, revision.id)

    assert availability.status == UNKNOWN
    assert availability.evidence_available_at is None
    assert availability.lower_bound_at == availability.event_at
    assert availability.upper_bound_at is not None
    assert availability.basis == "source_revision_time_not_observable"

    snapshot = db_session.scalar(
        select(CorpusSnapshot).where(CorpusSnapshot.corpus_id == corpus.id)
    )
    assert snapshot is not None
    snapshot_source = snapshot_availability(db_session, snapshot.id)
    scope = retrospective_fit_scope(
        snapshot_source,
        computed_at=datetime(2026, 2, 1, tzinfo=UTC),
    )

    assert snapshot_source.input_availability_status == UNKNOWN
    assert snapshot_source.max_input_available_at is None
    assert snapshot_source.retrospective_observed_by is not None
    assert snapshot_source.unknown_revision_ids == [revision.id]
    assert scope["input_availability_status"] == UNKNOWN
    assert scope["fit_availability_status"] == UNKNOWN
    assert scope["retrospective_observed_by"] is not None
    assert scope["predictive_eligible"] is False


def test_as_of_snapshot_uses_captured_prior_revision_instead_of_later_edit(
    db_session: Session, tmp_path: Path
) -> None:
    corpus = Corpus(name="Revision history", language="ru", privacy_policy="LOCAL_ONLY")
    db_session.add(corpus)
    db_session.commit()

    original_path = tmp_path / "original.json"
    original_path.write_text(
        json.dumps(
            {
                "id": "revision-history",
                "name": "Revision history",
                "messages": [
                    {
                        "id": 1,
                        "type": "message",
                        "date": "2026-01-01T10:00:00+00:00",
                        "from": "Анна",
                        "from_id": "anna",
                        "text": "Исходный текст",
                    }
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    import_source(db_session, tmp_path, corpus, original_path, "telegram")

    edited_path = tmp_path / "edited-later.json"
    edited_path.write_text(
        json.dumps(
            {
                "id": "revision-history",
                "name": "Revision history",
                "messages": [
                    {
                        "id": 1,
                        "type": "message",
                        "date": "2026-01-01T10:00:00+00:00",
                        "edited": "2026-01-02T12:00:00+00:00",
                        "from": "Анна",
                        "from_id": "anna",
                        "text": "Исправленный текст",
                    }
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    with edited_path.open("rb") as source:
        stored = ContentAddressedStore(tmp_path / "objects").put_stream(source)
    second = ImportService(db_session).import_object(
        corpus, stored, edited_path.name, "application/json", "telegram"
    )

    before_edit = snapshot_as_of(
        db_session,
        second.snapshot_id,
        datetime(2026, 1, 1, 12, tzinfo=UTC),
    )
    after_edit = snapshot_as_of(
        db_session,
        second.snapshot_id,
        datetime(2026, 1, 3, 12, tzinfo=UTC),
    )

    assert before_edit.rows[0][1].text == "Исходный текст"
    assert after_edit.rows[0][1].text == "Исправленный текст"
    assert before_edit.rows[0][1].id != after_edit.rows[0][1].id

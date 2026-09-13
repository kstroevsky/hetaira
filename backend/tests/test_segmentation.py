from __future__ import annotations

import json
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from prometheus_observatory.importers import ImportService
from prometheus_observatory.models import (
    Corpus,
    Message,
    SegmentationMembership,
    SegmentationRun,
    SegmentationSession,
    SnapshotMessageRevision,
)
from prometheus_observatory.object_store import ContentAddressedStore
from prometheus_observatory.segmentation import SnapshotSegmentationService


def import_messages(
    session: Session,
    tmp_path: Path,
    corpus: Corpus,
    name: str,
    messages: list[dict],
):
    path = tmp_path / name
    path.write_text(
        json.dumps(
            {"id": "segmentation-chat", "name": "Segmentation", "messages": messages},
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    with path.open("rb") as source:
        stored = ContentAddressedStore(tmp_path / "objects").put_stream(source)
    return ImportService(session).import_object(
        corpus, stored, path.name, "application/json", "telegram"
    )


def message(external_id: int, timestamp: str, text: str | None = None) -> dict:
    return {
        "id": external_id,
        "type": "message",
        "date": timestamp,
        "from": "Анна" if external_id % 2 else "Борис",
        "from_id": "anna" if external_id % 2 else "boris",
        "text": text or f"Сообщение {external_id}",
    }


def segmentation_run(session: Session, snapshot_id: str) -> SegmentationRun:
    run = session.scalar(
        select(SegmentationRun).where(SegmentationRun.snapshot_id == snapshot_id)
    )
    assert run is not None
    return run


def test_import_builds_exact_revision_segmentation_and_replays_it(
    db_session: Session, tmp_path: Path
) -> None:
    corpus = Corpus(name="Segments", language="ru", privacy_policy="LOCAL_ONLY")
    db_session.add(corpus)
    db_session.commit()
    result = import_messages(
        db_session,
        tmp_path,
        corpus,
        "initial.json",
        [
            message(1, "2026-01-01T10:00:00+00:00"),
            message(2, "2026-01-01T10:05:00+00:00"),
        ],
    )
    run = segmentation_run(db_session, result.snapshot_id)
    replayed = SnapshotSegmentationService(db_session).build(result.snapshot_id)
    expected = set(
        db_session.scalars(
            select(SnapshotMessageRevision.revision_id).where(
                SnapshotMessageRevision.snapshot_id == result.snapshot_id
            )
        )
    )
    actual = set(
        db_session.scalars(
            select(SegmentationMembership.revision_id).where(
                SegmentationMembership.segmentation_run_id == run.id
            )
        )
    )

    assert replayed.id == run.id
    assert actual == expected
    assert run.configuration["tie_breaker"] == "message_id"
    assert SnapshotSegmentationService(db_session).payload(run.id)["membership_count"] == 2


def test_append_creates_new_run_without_extending_old_membership_or_end_time(
    db_session: Session, tmp_path: Path
) -> None:
    corpus = Corpus(name="Append", language="ru", privacy_policy="LOCAL_ONLY")
    db_session.add(corpus)
    db_session.commit()
    initial_messages = [
        message(1, "2026-01-01T10:00:00+00:00"),
        message(2, "2026-01-01T10:05:00+00:00"),
    ]
    first = import_messages(db_session, tmp_path, corpus, "first.json", initial_messages)
    first_run = segmentation_run(db_session, first.snapshot_id)
    first_session = db_session.scalar(
        select(SegmentationSession).where(
            SegmentationSession.segmentation_run_id == first_run.id
        )
    )
    assert first_session is not None
    old_end = first_session.end_at
    old_memberships = list(
        db_session.scalars(
            select(SegmentationMembership.id).where(
                SegmentationMembership.segmentation_run_id == first_run.id
            )
        )
    )

    second = import_messages(
        db_session,
        tmp_path,
        corpus,
        "second.json",
        [*initial_messages, message(3, "2026-01-01T10:10:00+00:00")],
    )
    second_run = segmentation_run(db_session, second.snapshot_id)
    db_session.refresh(first_session)

    assert second_run.id != first_run.id
    assert first_session.end_at == old_end
    assert len(old_memberships) == 2
    assert set(
        db_session.scalars(
            select(SegmentationMembership.id).where(
                SegmentationMembership.segmentation_run_id == first_run.id
            )
        )
    ) == set(old_memberships)
    assert len(
        list(
            db_session.scalars(
                select(SegmentationMembership).where(
                    SegmentationMembership.segmentation_run_id == second_run.id
                )
            )
        )
    ) == 3


def test_late_arrival_preserves_legacy_rows_and_builds_new_snapshot_run(
    db_session: Session, tmp_path: Path
) -> None:
    corpus = Corpus(name="Backfill", language="ru", privacy_policy="LOCAL_ONLY")
    db_session.add(corpus)
    db_session.commit()
    initial = [
        message(2, "2026-01-01T10:00:00+00:00"),
        message(3, "2026-01-01T11:00:00+00:00"),
    ]
    first = import_messages(db_session, tmp_path, corpus, "before.json", initial)
    first_run = segmentation_run(db_session, first.snapshot_id)
    second = import_messages(
        db_session,
        tmp_path,
        corpus,
        "after.json",
        [message(1, "2026-01-01T09:00:00+00:00"), *initial],
    )
    second_run = segmentation_run(db_session, second.snapshot_id)

    assert "legacy_segmentation_not_extended_due_to_backfill" in second.warnings
    assert first_run.id != second_run.id
    assert len(
        list(
            db_session.scalars(
                select(SegmentationMembership).where(
                    SegmentationMembership.segmentation_run_id == second_run.id
                )
            )
        )
    ) == 3


def test_equal_timestamps_use_stable_message_identity_order(
    db_session: Session, tmp_path: Path
) -> None:
    corpus = Corpus(name="Ties", language="ru", privacy_policy="LOCAL_ONLY")
    db_session.add(corpus)
    db_session.commit()
    result = import_messages(
        db_session,
        tmp_path,
        corpus,
        "ties.json",
        [
            message(2, "2026-01-01T10:00:00+00:00"),
            message(1, "2026-01-01T10:00:00+00:00"),
        ],
    )
    run = segmentation_run(db_session, result.snapshot_id)
    memberships = list(
        db_session.execute(
            select(SegmentationMembership, Message)
            .join(Message, Message.id == SegmentationMembership.message_id)
            .where(SegmentationMembership.segmentation_run_id == run.id)
            .order_by(SegmentationMembership.ordinal)
        )
    )

    ordered_ids = [message_row.id for _membership, message_row in memberships]
    assert ordered_ids == sorted(ordered_ids)


def test_edit_creates_new_revision_membership_without_rewriting_old_run(
    db_session: Session, tmp_path: Path
) -> None:
    corpus = Corpus(name="Edits", language="ru", privacy_policy="LOCAL_ONLY")
    db_session.add(corpus)
    db_session.commit()
    first = import_messages(
        db_session,
        tmp_path,
        corpus,
        "edit-before.json",
        [message(1, "2026-01-01T10:00:00+00:00", "Первая версия")],
    )
    first_run = segmentation_run(db_session, first.snapshot_id)
    first_revision = db_session.scalar(
        select(SegmentationMembership.revision_id).where(
            SegmentationMembership.segmentation_run_id == first_run.id
        )
    )
    second = import_messages(
        db_session,
        tmp_path,
        corpus,
        "edit-after.json",
        [message(1, "2026-01-01T10:00:00+00:00", "Исправленная версия")],
    )
    second_run = segmentation_run(db_session, second.snapshot_id)
    second_revision = db_session.scalar(
        select(SegmentationMembership.revision_id).where(
            SegmentationMembership.segmentation_run_id == second_run.id
        )
    )

    assert second_run.id != first_run.id
    assert second_revision != first_revision
    assert db_session.scalar(
        select(SegmentationMembership.revision_id).where(
            SegmentationMembership.segmentation_run_id == first_run.id
        )
    ) == first_revision


def test_segmentation_rows_are_immutable(db_session: Session, tmp_path: Path) -> None:
    corpus = Corpus(name="Immutable", language="ru", privacy_policy="LOCAL_ONLY")
    db_session.add(corpus)
    db_session.commit()
    result = import_messages(
        db_session,
        tmp_path,
        corpus,
        "immutable.json",
        [message(1, "2026-01-01T10:00:00+00:00")],
    )
    run = segmentation_run(db_session, result.snapshot_id)
    run.status = "invalidated"

    with pytest.raises(ValueError, match="SegmentationRun is immutable"):
        db_session.commit()
    db_session.rollback()

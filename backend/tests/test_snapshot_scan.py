from __future__ import annotations

from datetime import UTC, datetime

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from prometheus_observatory.models import (
    Conversation,
    Corpus,
    CorpusSnapshot,
    Message,
    MessageRevision,
    SnapshotMessageRevision,
)
from prometheus_observatory.snapshot_scan import (
    SnapshotCursor,
    restore_snapshot_scan,
    snapshot_message_rows_statement,
    snapshot_scan_checkpoint,
)


def test_snapshot_scan_checkpoint_binds_manifest_and_full_cursor() -> None:
    snapshot = CorpusSnapshot(
        id="snapshot",
        corpus_id="corpus",
        source_hash="a" * 64,
        manifest_hash="b" * 64,
        message_count=2,
        label="test",
    )
    cursor = SnapshotCursor.from_values(
        conversation_id="conversation",
        resolved_timestamp=datetime(2026, 1, 1, 10, tzinfo=UTC),
        message_id="message-2",
    )
    checkpoint = snapshot_scan_checkpoint(snapshot, cursor=cursor, processed=2)

    restored = restore_snapshot_scan(snapshot, checkpoint)

    assert restored == restore_snapshot_scan(snapshot, checkpoint)
    assert restored.cursor == cursor
    assert restored.processed == 2
    assert checkpoint["scan"] == {
        "snapshot_id": "snapshot",
        "manifest_hash": "b" * 64,
        "cursor": {
            "conversation_id": "conversation",
            "resolved_timestamp": "2026-01-01T10:00:00+00:00",
            "message_id": "message-2",
        },
        "processed": 2,
    }


def test_snapshot_scan_rejects_manifest_drift_and_legacy_offset() -> None:
    snapshot = CorpusSnapshot(
        id="snapshot",
        corpus_id="corpus",
        source_hash="a" * 64,
        manifest_hash="b" * 64,
        message_count=1,
        label="test",
    )
    checkpoint = snapshot_scan_checkpoint(snapshot, cursor=None, processed=0)
    snapshot.manifest_hash = "c" * 64

    with pytest.raises(ValueError, match="snapshot manifest changed"):
        restore_snapshot_scan(snapshot, checkpoint)
    with pytest.raises(ValueError, match="legacy OFFSET pagination"):
        restore_snapshot_scan(snapshot, {"offset": 1})


def test_snapshot_scan_uses_keyset_order_index_without_sqlite_temp_sort(
    db_session: Session,
) -> None:
    corpus = Corpus(id="corpus", name="scan", language="ru", privacy_policy="LOCAL_ONLY")
    conversation = Conversation(
        id="conversation",
        corpus_id=corpus.id,
        platform="synthetic",
        source_namespace="scan-test",
        external_id="conversation",
        title="scan",
    )
    snapshot = CorpusSnapshot(
        id="snapshot",
        corpus_id=corpus.id,
        source_hash="a" * 64,
        manifest_hash="b" * 64,
        message_count=2,
        label="test",
    )
    db_session.add(corpus)
    db_session.commit()
    db_session.add_all([conversation, snapshot])
    db_session.commit()
    for index in range(2):
        message = Message(
            id=f"message-{index}",
            conversation_id=conversation.id,
            external_id=str(index),
            sender_id=None,
            sent_at=datetime(2026, 1, 1, 10, index, tzinfo=UTC),
            source_local_timestamp=f"2026-01-01T10:0{index}:00+00:00",
            source_timezone_assumption="UTC",
            resolved_timestamp=datetime(2026, 1, 1, 10, index, tzinfo=UTC),
            resolution_confidence=1,
            reply_to_external_id=None,
            message_type="message",
            source_tombstone=False,
            raw_metadata={},
        )
        revision = MessageRevision(
            id=f"revision-{index}",
            message_id=message.id,
            revision_number=1,
            text="тест",
            text_hash=str(index) * 64,
            language="ru",
            edited_at=None,
            revision_kind="original",
        )
        db_session.add(message)
        db_session.commit()
        db_session.add(revision)
        db_session.commit()
        db_session.add(
            SnapshotMessageRevision(
                id=f"membership-{index}",
                snapshot_id=snapshot.id,
                message_id=message.id,
                revision_id=revision.id,
            )
        )
        db_session.commit()

    statement = snapshot_message_rows_statement(snapshot.id, None).limit(1)
    compiled = statement.compile(
        dialect=db_session.bind.dialect,
        compile_kwargs={"literal_binds": True},
    )
    plan = [
        str(row[-1])
        for row in db_session.execute(text(f"EXPLAIN QUERY PLAN {compiled}"))
    ]

    assert any("ix_messages_conversation_resolved_id" in row for row in plan)
    assert all("TEMP B-TREE" not in row for row in plan)

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from prometheus_observatory.models import CorpusSnapshot
from prometheus_observatory.snapshot_scan import (
    SnapshotCursor,
    restore_snapshot_scan,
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

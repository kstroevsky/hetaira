from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import Select, and_, or_, select
from sqlalchemy.sql.elements import ColumnElement

from .availability import utc
from .models import CorpusSnapshot, Message, MessageRevision, SnapshotMessageRevision


@dataclass(frozen=True, slots=True)
class SnapshotCursor:
    conversation_id: str
    resolved_timestamp: datetime
    message_id: str

    @classmethod
    def from_message(cls, message: Message) -> SnapshotCursor:
        resolved_timestamp = utc(message.resolved_timestamp)
        if resolved_timestamp is None:
            raise ValueError(f"message {message.id} is missing resolved_timestamp")
        return cls(
            conversation_id=message.conversation_id,
            resolved_timestamp=resolved_timestamp,
            message_id=message.id,
        )

    @classmethod
    def from_values(
        cls, *, conversation_id: str, resolved_timestamp: datetime, message_id: str
    ) -> SnapshotCursor:
        normalized = utc(resolved_timestamp)
        if normalized is None:
            raise ValueError("snapshot cursor is missing resolved_timestamp")
        return cls(
            conversation_id=conversation_id,
            resolved_timestamp=normalized,
            message_id=message_id,
        )

    @classmethod
    def from_checkpoint(cls, value: dict[str, Any]) -> SnapshotCursor:
        return cls.from_values(
            conversation_id=str(value["conversation_id"]),
            resolved_timestamp=datetime.fromisoformat(str(value["resolved_timestamp"])),
            message_id=str(value["message_id"]),
        )

    def checkpoint(self) -> dict[str, str]:
        return {
            "conversation_id": self.conversation_id,
            "resolved_timestamp": self.resolved_timestamp.isoformat(),
            "message_id": self.message_id,
        }


@dataclass(frozen=True, slots=True)
class SnapshotScanState:
    cursor: SnapshotCursor | None
    processed: int


def snapshot_scan_checkpoint(
    snapshot: CorpusSnapshot, *, cursor: SnapshotCursor | None, processed: int
) -> dict[str, Any]:
    return {
        "scan": {
            "snapshot_id": snapshot.id,
            "manifest_hash": snapshot.manifest_hash,
            "cursor": cursor.checkpoint() if cursor is not None else None,
            "processed": processed,
        }
    }


def restore_snapshot_scan(
    snapshot: CorpusSnapshot, checkpoint: dict[str, Any] | None
) -> SnapshotScanState:
    checkpoint = checkpoint or {}
    scan = checkpoint.get("scan")
    if scan is None:
        if "offset" in checkpoint:
            raise ValueError(
                "analysis checkpoint uses legacy OFFSET pagination; create a new analysis run"
            )
        return SnapshotScanState(cursor=None, processed=0)
    if scan.get("snapshot_id") != snapshot.id:
        raise ValueError("analysis checkpoint snapshot changed; create a new analysis run")
    if scan.get("manifest_hash") != snapshot.manifest_hash:
        raise ValueError("analysis checkpoint snapshot manifest changed; create a new analysis run")
    processed = int(scan.get("processed", 0))
    if processed < 0:
        raise ValueError("analysis checkpoint processed count cannot be negative")
    cursor_value = scan.get("cursor")
    cursor = SnapshotCursor.from_checkpoint(cursor_value) if cursor_value is not None else None
    if (cursor is None) != (processed == 0):
        raise ValueError("analysis checkpoint cursor and processed count are inconsistent")
    return SnapshotScanState(cursor=cursor, processed=processed)


def after_snapshot_cursor(cursor: SnapshotCursor) -> ColumnElement[bool]:
    return or_(
        Message.conversation_id > cursor.conversation_id,
        and_(
            Message.conversation_id == cursor.conversation_id,
            Message.resolved_timestamp > cursor.resolved_timestamp,
        ),
        and_(
            Message.conversation_id == cursor.conversation_id,
            Message.resolved_timestamp == cursor.resolved_timestamp,
            Message.id > cursor.message_id,
        ),
    )


def snapshot_message_rows_statement(
    snapshot_id: str, cursor: SnapshotCursor | None
) -> Select[tuple[Message, MessageRevision]]:
    """Build an ordered frozen-membership scan that can use the message keyset index.

    Joining from ``snapshot_message_revisions`` makes SQLite sort each page because the
    ordering columns live on ``messages``. Correlating the frozen revision lookup from an
    ordered ``messages`` scan lets the database seek directly into
    ``ix_messages_conversation_resolved_id`` while still requiring snapshot membership.
    """

    frozen_revision_id = (
        select(SnapshotMessageRevision.revision_id)
        .where(
            SnapshotMessageRevision.snapshot_id == snapshot_id,
            SnapshotMessageRevision.message_id == Message.id,
        )
        .correlate(Message)
        .scalar_subquery()
    )
    statement = select(Message, MessageRevision).join(
        MessageRevision,
        MessageRevision.id == frozen_revision_id,
    )
    if cursor is not None:
        statement = statement.where(after_snapshot_cursor(cursor))
    return statement.order_by(
        Message.conversation_id,
        Message.resolved_timestamp,
        Message.id,
    )

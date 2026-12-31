"""Scalar-tuple snapshot scanner for profile F-1.

Reads snapshot_message_facts plus SQLite/PostgreSQL-compatible JSON path extracts.
Does not hydrate Message.raw_metadata blobs. Enforces INV-SCOPE on every join.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import and_, select
from sqlalchemy.orm import Session

from ..models import (
    Conversation,
    CorpusSnapshot,
    ImportRun,
    Message,
    MessageRevision,
    Participant,
    SnapshotMessageFact,
    SnapshotMessageRevision,
    SourceArtifact,
)
from ..snapshot_facts import OWN_WORDS_COLUMNS, ensure_snapshot_facts

SCAN_YIELD = 1000


def as_utc(moment: datetime) -> datetime:
    if moment.tzinfo is None:
        return moment.replace(tzinfo=UTC)
    return moment.astimezone(UTC)


@dataclass(frozen=True, slots=True)
class ScanRow:
    message_id: str
    conversation_id: str
    external_id: str
    revision_id: str
    sender_id: str | None
    sent_at: datetime
    reply_to_external_id: str | None
    message_type: str
    text: str
    forwarded_from: str | None
    forwarded_from_id: str | None
    spans: Any
    spans_of: str | None
    is_forwarded: bool
    is_question: bool
    own_char_count: int
    char_count: int


@dataclass(frozen=True, slots=True)
class ArchiveScan:
    corpus_id: str
    snapshot_id: str
    html_without_spans: bool
    merged_archive: bool
    fact_tracks_off: bool
    rows: tuple[ScanRow, ...]


class ScanScopeError(LookupError):
    """Corpus or snapshot is missing, or the snapshot does not belong to the corpus."""


def require_snapshot(session: Session, corpus_id: str, snapshot_id: str) -> CorpusSnapshot:
    snapshot = session.get(CorpusSnapshot, snapshot_id)
    if snapshot is None or snapshot.corpus_id != corpus_id:
        raise ScanScopeError("snapshot_not_found")
    return snapshot


def detect_html_without_spans(session: Session, corpus_id: str, snapshot_id: str) -> bool:
    """HTML archives currently store no quote/code spans, so fact tracks stay off (M-1)."""
    html_conversation = session.execute(
        select(Conversation.id)
        .where(
            Conversation.corpus_id == corpus_id,
            Conversation.platform == "telegram_html",
        )
        .limit(1)
    ).first()
    if html_conversation is not None:
        return True
    html_import = session.execute(
        select(ImportRun.id)
        .where(
            ImportRun.corpus_id == corpus_id,
            ImportRun.snapshot_id == snapshot_id,
            ImportRun.platform == "telegram_html",
        )
        .limit(1)
    ).first()
    if html_import is not None:
        return True
    html_artifact = session.execute(
        select(SourceArtifact.id)
        .where(
            SourceArtifact.snapshot_id == snapshot_id,
            SourceArtifact.original_name.ilike("%.html"),
        )
        .limit(1)
    ).first()
    return html_artifact is not None


def detect_merged_archive(session: Session, corpus_id: str, snapshot_id: str) -> bool:
    """Classify merged JSON from import checkpoint metadata, not artifact counts."""
    runs = session.execute(
        select(ImportRun.checkpoint).where(
            ImportRun.corpus_id == corpus_id,
            ImportRun.snapshot_id == snapshot_id,
        )
    ).all()
    for (checkpoint,) in runs:
        payload = checkpoint or {}
        if payload.get("import_mode") == "merged_export" or "merge_manifest" in payload:
            return True
    return False


def _resolved_sender(
    sender_id: str | None, participant_id: str | None
) -> str | None:
    if sender_id is None or participant_id is None:
        return None
    return participant_id


def iter_scan_rows(
    session: Session, corpus_id: str, snapshot: CorpusSnapshot
) -> Iterator[ScanRow]:
    ensure_snapshot_facts(session, corpus_id, snapshot, allow_backfill=True)
    forwarded_from, forwarded_from_id, spans, spans_of = OWN_WORDS_COLUMNS
    stmt = (
        select(
            SnapshotMessageFact.message_id,
            SnapshotMessageFact.conversation_id,
            SnapshotMessageFact.external_id,
            SnapshotMessageFact.revision_id,
            Message.sender_id,
            Participant.id,
            SnapshotMessageFact.sent_at,
            SnapshotMessageFact.reply_to_external_id,
            SnapshotMessageFact.message_type,
            MessageRevision.text,
            forwarded_from,
            forwarded_from_id,
            spans,
            spans_of,
            SnapshotMessageFact.is_forwarded,
            SnapshotMessageFact.is_question,
            SnapshotMessageFact.own_char_count,
            SnapshotMessageFact.char_count,
        )
        .select_from(SnapshotMessageFact)
        .join(Message, Message.id == SnapshotMessageFact.message_id)
        .join(Conversation, Conversation.id == SnapshotMessageFact.conversation_id)
        .join(
            SnapshotMessageRevision,
            and_(
                SnapshotMessageRevision.snapshot_id == SnapshotMessageFact.snapshot_id,
                SnapshotMessageRevision.message_id == SnapshotMessageFact.message_id,
                SnapshotMessageRevision.revision_id == SnapshotMessageFact.revision_id,
            ),
        )
        .join(
            MessageRevision,
            and_(
                MessageRevision.id == SnapshotMessageFact.revision_id,
                MessageRevision.message_id == Message.id,
            ),
        )
        .outerjoin(
            Participant,
            and_(
                Participant.id == Message.sender_id,
                Participant.corpus_id == corpus_id,
            ),
        )
        .where(
            SnapshotMessageFact.snapshot_id == snapshot.id,
            SnapshotMessageRevision.snapshot_id == snapshot.id,
            Conversation.corpus_id == corpus_id,
            Message.conversation_id == SnapshotMessageFact.conversation_id,
            MessageRevision.message_id == Message.id,
        )
        .order_by(SnapshotMessageFact.sent_at.asc(), SnapshotMessageFact.message_id.asc())
        .execution_options(yield_per=SCAN_YIELD)
    )
    for row in session.execute(stmt):
        (
            message_id,
            conversation_id,
            external_id,
            revision_id,
            sender_id,
            participant_id,
            sent_at,
            reply_to_external_id,
            message_type,
            text,
            fwd_from,
            fwd_from_id,
            span_marks,
            span_hash,
            is_forwarded,
            is_question,
            own_char_count,
            char_count,
        ) = row
        if message_type == "service":
            continue
        yield ScanRow(
            message_id=message_id,
            conversation_id=conversation_id,
            external_id=external_id,
            revision_id=revision_id,
            sender_id=_resolved_sender(sender_id, participant_id),
            sent_at=as_utc(sent_at),
            reply_to_external_id=reply_to_external_id,
            message_type=message_type or "message",
            text=text or "",
            forwarded_from=fwd_from,
            forwarded_from_id=fwd_from_id,
            spans=span_marks,
            spans_of=span_hash,
            is_forwarded=bool(is_forwarded or fwd_from or fwd_from_id),
            is_question=bool(is_question),
            own_char_count=int(own_char_count or 0),
            char_count=int(char_count or 0),
        )


def scan_snapshot(session: Session, corpus_id: str, snapshot_id: str) -> ArchiveScan:
    snapshot = require_snapshot(session, corpus_id, snapshot_id)
    html_without_spans = detect_html_without_spans(session, corpus_id, snapshot_id)
    merged_archive = detect_merged_archive(session, corpus_id, snapshot_id)
    rows = tuple(iter_scan_rows(session, corpus_id, snapshot))
    return ArchiveScan(
        corpus_id=corpus_id,
        snapshot_id=snapshot_id,
        html_without_spans=html_without_spans,
        merged_archive=merged_archive,
        fact_tracks_off=html_without_spans,
        rows=rows,
    )

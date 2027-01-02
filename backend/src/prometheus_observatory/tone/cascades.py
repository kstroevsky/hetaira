"""FORM-32 reaction cascades. Counts only; never labels the target message."""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import delete, insert, select
from sqlalchemy.orm import Session

from ..models import (
    Conversation,
    CorpusSnapshot,
    Message,
    MessageRevision,
    Participant,
    SnapshotMessageObservation,
    SnapshotMessageReactor,
    SnapshotMessageRevision,
)
from ..models_tone import SnapshotReactionCascade
from ..snapshot_facts import _as_utc
from .voice import load_rows

CASCADE_WINDOW = timedelta(minutes=10)
TEXT_WINDOW = timedelta(minutes=5)
CASCADE_NAMED = 3
_BULK_INSERT_BATCH = 1000
_SQL_IN_CHUNK = 5_000


def _bulk_insert(session: Session, rows: list[dict[str, Any]]) -> None:
    if not rows:
        return
    table = SnapshotReactionCascade.__table__
    for start in range(0, len(rows), _BULK_INSERT_BATCH):
        session.execute(insert(table).values(rows[start : start + _BULK_INSERT_BATCH]))


def _snapshot_ok(session: Session, corpus_id: str, snapshot_id: str) -> bool:
    snapshot = session.get(CorpusSnapshot, snapshot_id)
    return snapshot is not None and snapshot.corpus_id == corpus_id


def _named_reactors(
    session: Session, corpus_id: str, snapshot_id: str
) -> dict[str, list[tuple[datetime, str | None]]]:
    resolved = set(
        session.scalars(select(Participant.id).where(Participant.corpus_id == corpus_id))
    )
    found: dict[str, list[tuple[datetime, str | None]]] = defaultdict(list)
    rows = session.execute(
        select(
            SnapshotMessageReactor.message_id,
            SnapshotMessageReactor.participant_id,
            SnapshotMessageReactor.reacted_at,
            SnapshotMessageReactor.reaction_key,
        )
        .join(Message, Message.id == SnapshotMessageReactor.message_id)
        .join(Conversation, Conversation.id == Message.conversation_id)
        .join(CorpusSnapshot, CorpusSnapshot.id == SnapshotMessageReactor.snapshot_id)
        .where(
            SnapshotMessageReactor.snapshot_id == snapshot_id,
            SnapshotMessageReactor.corpus_id == corpus_id,
            CorpusSnapshot.corpus_id == corpus_id,
            Conversation.corpus_id == corpus_id,
        )
        .order_by(
            SnapshotMessageReactor.message_id,
            SnapshotMessageReactor.reacted_at,
            SnapshotMessageReactor.reactor_external_id,
        )
    )
    for message_id, participant_id, reacted_at, _key in rows:
        stamp = _as_utc(reacted_at) if reacted_at is not None else None
        person = participant_id if participant_id in resolved else None
        found[message_id].append((stamp, person))
    return found


def _observation_named_counts(
    session: Session, corpus_id: str, snapshot_id: str
) -> dict[str, int]:
    counts: dict[str, int] = defaultdict(int)
    rows = session.execute(
        select(SnapshotMessageObservation.message_id, SnapshotMessageObservation.reactions)
        .join(Message, Message.id == SnapshotMessageObservation.message_id)
        .join(Conversation, Conversation.id == Message.conversation_id)
        .join(CorpusSnapshot, CorpusSnapshot.id == SnapshotMessageObservation.snapshot_id)
        .where(
            SnapshotMessageObservation.snapshot_id == snapshot_id,
            CorpusSnapshot.corpus_id == corpus_id,
            Conversation.corpus_id == corpus_id,
        )
    )
    for message_id, reactions in rows:
        if not isinstance(reactions, list):
            continue
        named = 0
        for item in reactions:
            if not isinstance(item, dict):
                continue
            recent = item.get("recent")
            if isinstance(recent, list) and recent:
                named += len(recent)
            elif item.get("count"):
                named += 0
        counts[message_id] = named
    return counts


def _pinned_revisions(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    message_ids: list[str],
) -> dict[str, MessageRevision]:
    """Batch-load snapshot-pinned revisions for reacted messages."""
    found: dict[str, MessageRevision] = {}
    if not message_ids:
        return found
    ordered = list(dict.fromkeys(message_ids))
    for start in range(0, len(ordered), _SQL_IN_CHUNK):
        chunk = tuple(ordered[start : start + _SQL_IN_CHUNK])
        rows = session.execute(
            select(MessageRevision)
            .join(
                SnapshotMessageRevision,
                SnapshotMessageRevision.revision_id == MessageRevision.id,
            )
            .join(Message, Message.id == SnapshotMessageRevision.message_id)
            .join(Conversation, Conversation.id == Message.conversation_id)
            .join(CorpusSnapshot, CorpusSnapshot.id == SnapshotMessageRevision.snapshot_id)
            .where(
                SnapshotMessageRevision.snapshot_id == snapshot_id,
                SnapshotMessageRevision.message_id.in_(chunk),
                MessageRevision.message_id == Message.id,
                Conversation.corpus_id == corpus_id,
                CorpusSnapshot.corpus_id == corpus_id,
            )
        ).scalars()
        for revision in rows:
            found[revision.message_id] = revision
    return found


def _edited_after(pinned: MessageRevision | None, after) -> bool:
    """True only when the snapshot-pinned revision is an edit after the reaction."""
    if pinned is None:
        return False
    if int(pinned.revision_number or 1) <= 1 and (pinned.revision_kind or "original") == "original":
        return False
    edited = pinned.edited_at or pinned.created_at
    if edited is None:
        return True
    if after is None:
        return True
    return _as_utc(edited) >= _as_utc(after)


def _records(
    session: Session, corpus_id: str, snapshot_id: str
) -> dict[str, dict[str, Any]]:
    rows = load_rows(session, corpus_id, snapshot_id)
    reactors = _named_reactors(session, corpus_id, snapshot_id)
    observed = _observation_named_counts(session, corpus_id, snapshot_id)
    reacted_ids = [
        row.message_id
        for row in rows
        if reactors.get(row.message_id) or int(observed.get(row.message_id, 0))
    ]
    pinned_of = _pinned_revisions(session, corpus_id, snapshot_id, reacted_ids)
    by_conv: dict[str, list[Any]] = defaultdict(list)
    for row in rows:
        by_conv[row.conversation_id].append(row)
    records: dict[str, dict[str, Any]] = {}
    for conv_rows in by_conv.values():
        ordered = sorted(conv_rows, key=lambda item: (item.sent_at, item.message_id))
        index_of = {row.message_id: index for index, row in enumerate(ordered)}
        for row in ordered:
            named_rows = reactors.get(row.message_id, [])
            named = len(named_rows) if named_rows else int(observed.get(row.message_id, 0))
            stamps = [
                stamp
                for stamp, person in named_rows
                if stamp is not None and person is not None
            ]
            cascade = False
            if len(stamps) >= CASCADE_NAMED:
                stamps_sorted = sorted(stamps)
                cascade = (stamps_sorted[CASCADE_NAMED - 1] - stamps_sorted[0]) <= CASCADE_WINDOW
            reaction_then_text = False
            reaction_then_self_reply = False
            first_react = min(stamps) if stamps else row.sent_at
            later_index = index_of[row.message_id] + 1
            if later_index < len(ordered):
                nxt = ordered[later_index]
                delta = _as_utc(nxt.sent_at) - _as_utc(first_react)
                if named and timedelta(0) <= delta <= TEXT_WINDOW and nxt.own.strip():
                    if nxt.sender_id is not None and nxt.sender_id != row.sender_id:
                        reaction_then_text = True
                    if nxt.sender_id is not None and nxt.sender_id == row.sender_id:
                        reaction_then_self_reply = True
            reaction_then_edit = bool(named) and _edited_after(
                pinned_of.get(row.message_id), first_react if stamps else None
            )
            records[row.message_id] = {
                "named_reactions": named,
                "cascade": cascade,
                "reaction_then_text": reaction_then_text,
                "reaction_then_edit": reaction_then_edit,
                "reaction_then_self_reply": reaction_then_self_reply,
                "state": "ok",
                "revision_id": row.revision_id,
            }
    return records


def snapshot_reaction_cascades(session: Session, corpus_id: str, snapshot_id: str) -> int:
    if not _snapshot_ok(session, corpus_id, snapshot_id):
        return 0
    records = _records(session, corpus_id, snapshot_id)
    session.execute(
        delete(SnapshotReactionCascade).where(
            SnapshotReactionCascade.snapshot_id == snapshot_id,
            SnapshotReactionCascade.corpus_id == corpus_id,
        )
    )
    cascade_rows = [
        {
            "snapshot_id": snapshot_id,
            "message_id": message_id,
            "corpus_id": corpus_id,
            "revision_id": payload["revision_id"],
            "named_reactions": payload["named_reactions"],
            "cascade": payload["cascade"],
            "reaction_then_text": payload["reaction_then_text"],
            "reaction_then_edit": payload["reaction_then_edit"],
            "reaction_then_self_reply": payload["reaction_then_self_reply"],
            "state": payload["state"],
        }
        for message_id, payload in records.items()
    ]
    _bulk_insert(session, cascade_rows)
    session.flush()
    return len(records)


def cascades(
    session: Session, corpus_id: str, snapshot_id: str, message_ids: list[str]
) -> dict[str, dict[str, Any]]:
    if not _snapshot_ok(session, corpus_id, snapshot_id):
        return {}
    wanted = [item for item in message_ids if isinstance(item, str)]
    stored = {
        row.message_id: row
        for row in session.scalars(
            select(SnapshotReactionCascade).where(
                SnapshotReactionCascade.snapshot_id == snapshot_id,
                SnapshotReactionCascade.corpus_id == corpus_id,
                SnapshotReactionCascade.message_id.in_(wanted or [""]),
            )
        )
    }
    if len(stored) < len(set(wanted)):
        records = _records(session, corpus_id, snapshot_id)
    else:
        records = {
            message_id: {
                "named_reactions": row.named_reactions,
                "cascade": bool(row.cascade),
                "reaction_then_text": bool(row.reaction_then_text),
                "reaction_then_edit": bool(row.reaction_then_edit),
                "state": row.state,
            }
            for message_id, row in stored.items()
        }
    result: dict[str, dict[str, Any]] = {}
    for message_id in wanted:
        payload = records.get(message_id)
        if payload is None:
            continue
        result[message_id] = {
            "named_reactions": payload["named_reactions"],
            "cascade": payload["cascade"],
            "reaction_then_text": payload["reaction_then_text"],
            "reaction_then_edit": payload["reaction_then_edit"],
            "state": payload["state"],
        }
    return result


def message_cascades(
    session: Session, corpus_id: str, snapshot_id: str, message_ids: list[str]
) -> dict[str, dict[str, Any]]:
    """Non-contract alias. Profiles must not call this."""
    return cascades(session, corpus_id, snapshot_id, message_ids)

"""Immutable compact per-message scalar facts (`snapshot_message_facts`) builder & lazy backfill.

Computes `day_utc`, `char_count`, `length_stratum`, and `is_question` once per immutable
`(snapshot_id, message_id, revision_id)` so snapshot-wide portraits and slice comparisons never
need to fetch or retain `MessageRevision.text` blobs in Python memory.
"""

from __future__ import annotations

import contextlib
import threading
from datetime import UTC, datetime
from typing import Any
from weakref import WeakKeyDictionary

from sqlalchemy import DateTime, bindparam, func, inspect, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from .database import is_memory_sqlite_engine
from .models import (
    Conversation,
    CorpusSnapshot,
    Message,
    MessageRevision,
    SnapshotMessageFact,
    SnapshotMessageRevision,
)

_FACT_TABLE_LOCK = threading.Lock()
_FACT_TABLE_CACHE: WeakKeyDictionary[Any, bool] = WeakKeyDictionary()
_BACKFILL_LOCKS_GUARD = threading.Lock()
_BACKFILL_LOCKS: dict[tuple[int, str], threading.Lock] = {}


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def compute_message_fact_fields(sent_at: datetime, body_text: str) -> tuple[str, int, str, bool]:
    """Compute exact scalar metrics matching `portraits.py` invariants."""
    day_utc = _as_utc(sent_at).date().isoformat()
    char_count = len(body_text.strip())
    if char_count < 50:
        length_stratum = "short_lt50"
    elif char_count < 200:
        length_stratum = "medium_50_199"
    else:
        length_stratum = "long_ge200"
    is_question = "?" in body_text
    return day_utc, char_count, length_stratum, is_question


def has_snapshot_facts_table(session: Session) -> bool:
    bind = session.get_bind()
    engine = getattr(bind, "engine", bind)
    with _FACT_TABLE_LOCK:
        if _FACT_TABLE_CACHE.get(engine) is True:
            return True
    exists = bool(inspect(session.connection()).has_table("snapshot_message_facts"))
    if exists:
        with _FACT_TABLE_LOCK:
            _FACT_TABLE_CACHE[engine] = True
    return exists


def populate_snapshot_facts_in_session(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    *,
    batch_size: int = 1000,
) -> int:
    """Populate `snapshot_message_facts` inside an active write session (idempotent)."""
    if not has_snapshot_facts_table(session):
        return 0
    rows = session.execute(
        select(
            Message.id,
            MessageRevision.id,
            Message.conversation_id,
            Message.sent_at,
            Message.message_type,
            Message.external_id,
            Message.reply_to_external_id,
            MessageRevision.text,
        )
        .select_from(SnapshotMessageRevision)
        .join(Message, Message.id == SnapshotMessageRevision.message_id)
        .join(Conversation, Conversation.id == Message.conversation_id)
        .join(MessageRevision, MessageRevision.id == SnapshotMessageRevision.revision_id)
        .where(
            SnapshotMessageRevision.snapshot_id == snapshot_id,
            Conversation.corpus_id == corpus_id,
            MessageRevision.message_id == Message.id,
        )
        .execution_options(yield_per=batch_size)
    )
    insert_sql = text(
        "INSERT INTO snapshot_message_facts "
        "(snapshot_id, message_id, revision_id, conversation_id, sent_at, day_utc, "
        "char_count, length_stratum, is_question, message_type, external_id, reply_to_external_id) "
        "VALUES (:snapshot_id, :message_id, :revision_id, :conversation_id, :sent_at, :day_utc, "
        ":char_count, :length_stratum, :is_question, :message_type, :external_id, "
        ":reply_to_external_id) "
        "ON CONFLICT (snapshot_id, message_id) DO NOTHING"
    ).bindparams(bindparam("sent_at", type_=DateTime(timezone=True)))
    conn = session.connection()
    batch: list[dict[str, Any]] = []
    inserted = 0
    for (
        msg_id,
        rev_id,
        conv_id,
        sent_at,
        msg_type,
        ext_id,
        reply_to_ext,
        rev_text,
    ) in rows:
        day_utc, char_count, length_stratum, is_question = compute_message_fact_fields(
            sent_at, rev_text or ""
        )
        batch.append(
            {
                "snapshot_id": snapshot_id,
                "message_id": msg_id,
                "revision_id": rev_id,
                "conversation_id": conv_id,
                "sent_at": sent_at,
                "day_utc": day_utc,
                "char_count": char_count,
                "length_stratum": length_stratum,
                "is_question": is_question,
                "message_type": msg_type,
                "external_id": ext_id,
                "reply_to_external_id": reply_to_ext,
            }
        )
        if len(batch) >= batch_size:
            conn.execute(insert_sql, batch)
            inserted += len(batch)
            batch.clear()
    if batch:
        conn.execute(insert_sql, batch)
        inserted += len(batch)
    return inserted


def ensure_snapshot_facts(
    session: Session,
    corpus_id: str,
    snapshot: CorpusSnapshot,
    *,
    allow_backfill: bool = True,
) -> bool:
    """Return True if `snapshot_message_facts` covers all snapshot messages (backfilling if needed).

    Backfills run in an isolated short-lived write session (never committing the caller's read
    session) and only on persistent engines when `allow_backfill=True`.
    """
    if not has_snapshot_facts_table(session):
        return False

    smr_count = int(
        session.scalar(
            select(func.count())
            .select_from(SnapshotMessageRevision)
            .join(Message, Message.id == SnapshotMessageRevision.message_id)
            .join(Conversation, Conversation.id == Message.conversation_id)
            .join(MessageRevision, MessageRevision.id == SnapshotMessageRevision.revision_id)
            .where(
                SnapshotMessageRevision.snapshot_id == snapshot.id,
                Conversation.corpus_id == corpus_id,
                MessageRevision.message_id == Message.id,
            )
        )
        or 0
    )
    if smr_count == 0:
        return True

    fact_count = int(
        session.scalar(
            select(func.count())
            .select_from(SnapshotMessageFact)
            .join(Conversation, Conversation.id == SnapshotMessageFact.conversation_id)
            .where(
                SnapshotMessageFact.snapshot_id == snapshot.id,
                Conversation.corpus_id == corpus_id,
            )
        )
        or 0
    )
    if fact_count >= smr_count:
        return True

    if not allow_backfill:
        return False

    bind = session.get_bind()
    engine = getattr(bind, "engine", bind)
    if is_memory_sqlite_engine(engine):
        return False

    lock_key = (id(engine), snapshot.id)
    with _BACKFILL_LOCKS_GUARD:
        lock = _BACKFILL_LOCKS.setdefault(lock_key, threading.Lock())
    with lock:
        is_sqlite = engine.dialect.name == "sqlite"
        try:
            with engine.connect() as raw_conn:
                dbapi_conn = raw_conn.connection.dbapi_connection if is_sqlite else None
                if dbapi_conn is not None:
                    dbapi_conn.execute("PRAGMA busy_timeout = 50")
                try:
                    with (
                        raw_conn.begin(),
                        Session(
                            bind=raw_conn, autoflush=False, expire_on_commit=False
                        ) as write_session,
                    ):
                        populate_snapshot_facts_in_session(
                            write_session, corpus_id, snapshot.id
                        )
                finally:
                    if dbapi_conn is not None:
                        with contextlib.suppress(Exception):
                            dbapi_conn.execute("PRAGMA busy_timeout = 5000")
        except (SQLAlchemyError, OSError):
            # Never fail a read request on lock contention; caller uses the text fallback path.
            return False

    # Verify visibility inside the caller's own transaction/snapshot (protects strict snapshot
    # isolation engines where an already-open read transaction cannot see a separate connection's
    # commit until the next transaction).
    visible_count = int(
        session.scalar(
            select(func.count())
            .select_from(SnapshotMessageFact)
            .join(Conversation, Conversation.id == SnapshotMessageFact.conversation_id)
            .where(
                SnapshotMessageFact.snapshot_id == snapshot.id,
                Conversation.corpus_id == corpus_id,
            )
        )
        or 0
    )
    return visible_count >= smr_count

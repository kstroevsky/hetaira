"""Immutable compact per-message scalar facts (`snapshot_message_facts`) builder & lazy backfill.

Computes the length, the forward mark, the length of the sender's own words and the question mark
once per immutable `(snapshot_id, message_id, revision_id)` so snapshot-wide portraits and slice
comparisons never need to fetch or retain `MessageRevision.text` blobs in Python memory.
"""

from __future__ import annotations

import contextlib
import sqlite3
import threading
from collections import OrderedDict
from datetime import UTC, datetime
from typing import Any, NamedTuple
from weakref import WeakKeyDictionary

from sqlalchemy import DateTime, bindparam, func, inspect, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from chat_rules import is_question, own_text

from .database import is_memory_sqlite_engine
from .models import (
    Conversation,
    CorpusSnapshot,
    Message,
    MessageRevision,
    SnapshotMessageFact,
    SnapshotMessageRevision,
)
from .read_cache import _engine_uid, has_uncommitted_writes
from .text import text_hash

_FACT_TABLE_LOCK = threading.Lock()
_FACT_TABLE_CACHE: WeakKeyDictionary[Any, bool] = WeakKeyDictionary()
_BACKFILL_LOCKS_GUARD = threading.Lock()
_BACKFILL_LOCKS: OrderedDict[tuple[int, str], threading.Lock] = OrderedDict()
_BACKFILL_LOCKS_MAX = 256


def reset_fact_table_cache(engine: Any | None = None) -> None:
    with _FACT_TABLE_LOCK:
        if engine is None:
            _FACT_TABLE_CACHE.clear()
        else:
            _FACT_TABLE_CACHE.pop(engine, None)


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


class MessageFacts(NamedTuple):
    day_utc: str
    char_count: int  # the text as shown, forwards and quotes included
    length_stratum: str
    is_question: bool
    is_forwarded: bool
    own_char_count: int  # the sender's own words only


# What the import noted about a message, in the order `compute_message_facts` takes it.
OWN_WORDS_COLUMNS = (
    Message.raw_metadata["forwarded_from"].as_string(),
    Message.raw_metadata[("source", "forwarded_from_id")].as_string(),
    Message.raw_metadata["spans"],
    Message.raw_metadata["spans_of"].as_string(),
)


def compute_message_facts(
    sent_at: datetime,
    body_text: str,
    forwarded_from: str | None = None,
    forwarded_from_id: str | None = None,
    spans: Any = None,
    spans_of: str | None = None,
) -> MessageFacts:
    char_count = len(body_text.strip())
    if char_count < 50:
        length_stratum = "short_lt50"
    elif char_count < 200:
        length_stratum = "medium_50_199"
    else:
        length_stratum = "long_ge200"
    # The import keeps only the number of the first sender when that account was deleted.
    forwarded = bool(forwarded_from or forwarded_from_id)
    if not isinstance(spans, list) or spans_of != text_hash(body_text):
        spans = ()  # no marks, or the marks of the text before an edit
    own = own_text(body_text, forwarded=forwarded, spans=spans)
    return MessageFacts(
        day_utc=_as_utc(sent_at).date().isoformat(),
        char_count=char_count,
        length_stratum=length_stratum,
        is_question=is_question(own),
        is_forwarded=forwarded,
        own_char_count=len(own),
    )


def has_snapshot_facts_table(session: Session) -> bool:
    bind = session.get_bind()
    engine = getattr(bind, "engine", bind)
    if is_memory_sqlite_engine(engine):
        return bool(inspect(session.connection()).has_table("snapshot_message_facts"))
    with _FACT_TABLE_LOCK:
        if _FACT_TABLE_CACHE.get(engine) is True:
            return True
    exists = bool(inspect(session.connection()).has_table("snapshot_message_facts"))
    if exists:
        with _FACT_TABLE_LOCK:
            _FACT_TABLE_CACHE[engine] = True
    return exists


def _get_backfill_lock(engine: Any, snapshot_id: str) -> threading.Lock:
    lock_key = (_engine_uid(engine), snapshot_id)
    with _BACKFILL_LOCKS_GUARD:
        lock = _BACKFILL_LOCKS.get(lock_key)
        if lock is not None:
            _BACKFILL_LOCKS.move_to_end(lock_key)
            return lock
        lock = threading.Lock()
        _BACKFILL_LOCKS[lock_key] = lock
        while len(_BACKFILL_LOCKS) > _BACKFILL_LOCKS_MAX:
            oldest_key, oldest_lock = next(iter(_BACKFILL_LOCKS.items()))
            if oldest_lock.locked():
                break
            _BACKFILL_LOCKS.pop(oldest_key, None)
        return lock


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
            *OWN_WORDS_COLUMNS,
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
        "char_count, length_stratum, is_question, is_forwarded, own_char_count, message_type, "
        "external_id, reply_to_external_id) "
        "VALUES (:snapshot_id, :message_id, :revision_id, :conversation_id, :sent_at, :day_utc, "
        ":char_count, :length_stratum, :is_question, :is_forwarded, :own_char_count, "
        ":message_type, :external_id, :reply_to_external_id) "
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
        *own_words,
    ) in rows:
        batch.append(
            {
                "snapshot_id": snapshot_id,
                "message_id": msg_id,
                "revision_id": rev_id,
                "conversation_id": conv_id,
                "sent_at": sent_at,
                **compute_message_facts(sent_at, rev_text or "", *own_words)._asdict(),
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

    Uses fast 1-table index-only counts on the common already-populated path instead of scanning
    a 4-table join on every cold load. Backfills run in an isolated short-lived write session
    (never committing the caller's read session) and only on persistent engines.
    """
    if not has_snapshot_facts_table(session):
        return False

    try:
        # Fast index-only 1-table counts first (both hit narrow snapshot_id B-tree indexes).
        smr_total = int(
            session.scalar(
                select(func.count())
                .select_from(SnapshotMessageRevision)
                .where(SnapshotMessageRevision.snapshot_id == snapshot.id)
            )
            or 0
        )
        if smr_total == 0:
            return True

        fact_total = int(
            session.scalar(
                select(func.count())
                .select_from(SnapshotMessageFact)
                .where(SnapshotMessageFact.snapshot_id == snapshot.id)
            )
            or 0
        )
        if fact_total >= smr_total:
            return True
        if not allow_backfill and fact_total == 0:
            return False

        # Only when 1-table counts disagree (e.g. partial/cross-corpus anomaly or unbackfilled
        # pre-Phase-2 snapshot) compute the exact corpus-scoped SMR count.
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
        if smr_count == 0 or fact_total >= smr_count:
            return True
    except (SQLAlchemyError, sqlite3.Error):
        bind = session.get_bind()
        reset_fact_table_cache(getattr(bind, "engine", bind))
        if not has_uncommitted_writes(session):
            with contextlib.suppress(Exception):
                session.rollback()
        return False

    if not allow_backfill:
        return False

    bind = session.get_bind()
    engine = getattr(bind, "engine", bind)
    if is_memory_sqlite_engine(engine):
        return False

    lock = _get_backfill_lock(engine, snapshot.id)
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
        except (SQLAlchemyError, sqlite3.Error, OSError):
            # Never fail a read request on lock contention; caller uses the text fallback path.
            return False

    # On SQLite WAL, an already-open read transaction holds an older WAL read-mark that cannot
    # see the separate connection's commit until the read transaction ends. Refresh clean
    # read-only sessions so we avoid a double full-snapshot fallback scan on the first cold load.
    if not has_uncommitted_writes(session):
        with contextlib.suppress(Exception):
            session.rollback()

    visible_count = int(
        session.scalar(
            select(func.count())
            .select_from(SnapshotMessageFact)
            .where(SnapshotMessageFact.snapshot_id == snapshot.id)
        )
        or 0
    )
    return visible_count >= smr_count

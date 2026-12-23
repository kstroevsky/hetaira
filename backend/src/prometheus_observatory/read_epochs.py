"""Automatic monotonic per-corpus read-model epoch tracking.

Replaces expensive multi-table epoch digest scans on cache hits and HTTP 304 checks with a
single primary-key lookup into `corpus_read_epochs`.

Every write transaction touching any watched source/overlay table accumulates affected epoch
lanes in `session.info` and atomically upserts/increments `corpus_read_epochs` in `before_commit`
(inside the exact same database transaction, in sorted `corpus_id` order to avoid deadlocks).
"""

from __future__ import annotations

import threading
from dataclasses import dataclass
from typing import Any
from weakref import WeakKeyDictionary

from sqlalchemy import DateTime, bindparam, event, inspect, select, text
from sqlalchemy.orm import ORMExecuteState, Session
from sqlalchemy.sql.elements import TextClause

from .models import (
    ContinuingThread,
    Conversation,
    Corpus,
    CorpusReadEpoch,
    CorpusSnapshot,
    Message,
    now_utc,
)

# Tables whose mutations invalidate each read-model epoch lane.
_BASE_TABLES = frozenset(
    {
        "corpus_snapshots",
        "conversations",
        "participants",
        "participant_identities",
        "participant_account_links",
        "messages",
        "message_revisions",
        "snapshot_message_revisions",
        "response_relations",
        "continuing_threads",
        "continuing_thread_memberships",
        "continuing_thread_links",
        "dependency_invalidations",
    }
)
_DISCOURSE_TABLES = frozenset({"analysis_runs", "discourse_relations"})
_CLAIMS_TABLES = frozenset(
    {
        "corpus_snapshots",
        "interpretation_placements",
        "interpretation_revisions",
        "interpretation_challenges",
        "evidence_sets",
        "comparison_artifacts",
        "saved_investigations",
        "dependency_invalidations",
    }
)
_FACETS_TABLES = frozenset(
    {
        "corpus_snapshots",
        "conversations",
        "participants",
        "messages",
        "dependency_invalidations",
    }
)
_ALL_WATCHED_TABLES = _BASE_TABLES | _DISCOURSE_TABLES | _CLAIMS_TABLES | _FACETS_TABLES
_RAW_DML_PREFIXES = ("insert", "update", "delete", "replace", "merge")

_TABLE_EXISTS_LOCK = threading.Lock()
_TABLE_EXISTS_CACHE: WeakKeyDictionary[Any, bool] = WeakKeyDictionary()


@dataclass(frozen=True, slots=True)
class CorpusEpochSnapshot:
    base_seq: int
    discourse_seq: int
    claims_seq: int
    facets_seq: int


def _lanes_for_table(table_name: str) -> set[str]:
    lanes: set[str] = set()
    if table_name in _BASE_TABLES:
        lanes.add("base")
    if table_name in _DISCOURSE_TABLES:
        lanes.add("discourse")
    if table_name in _CLAIMS_TABLES:
        lanes.add("claims")
    if table_name in _FACETS_TABLES:
        lanes.add("facets")
    return lanes


def _has_epochs_table(conn: Any, engine: Any) -> bool:
    with _TABLE_EXISTS_LOCK:
        cached = _TABLE_EXISTS_CACHE.get(engine)
        if cached is True:
            return True
    exists = bool(inspect(conn).has_table("corpus_read_epochs"))
    if exists:
        with _TABLE_EXISTS_LOCK:
            _TABLE_EXISTS_CACHE[engine] = True
    return exists


def _pending_bumps(session: Session) -> dict[str, Any]:
    pending = session.info.get("_hetaira_epoch_bumps")
    if pending is None:
        pending = {
            "corpus_lanes": {},  # dict[str, set[str]]
            "snapshot_lanes": {},  # dict[str, set[str]]
            "conversation_lanes": {},  # dict[str, set[str]]
            "thread_lanes": {},  # dict[str, set[str]]
            "message_lanes": {},  # dict[str, set[str]]
            "all_lanes": set(),  # set[str]
        }
        session.info["_hetaira_epoch_bumps"] = pending
    return pending


def _record_object_mutation(session: Session, obj: Any) -> None:
    table = getattr(obj, "__table__", None)
    if table is None:
        return
    table_name = table.name
    if table_name not in _ALL_WATCHED_TABLES:
        return
    lanes = _lanes_for_table(table_name)
    if not lanes:
        return
    pending = _pending_bumps(session)
    corpus_id = getattr(obj, "corpus_id", None)
    if isinstance(corpus_id, str) and corpus_id:
        pending["corpus_lanes"].setdefault(corpus_id, set()).update(lanes)
        return
    snapshot_id = getattr(obj, "snapshot_id", None)
    if isinstance(snapshot_id, str) and snapshot_id:
        pending["snapshot_lanes"].setdefault(snapshot_id, set()).update(lanes)
        return
    conversation_id = getattr(obj, "conversation_id", None)
    if isinstance(conversation_id, str) and conversation_id:
        pending["conversation_lanes"].setdefault(conversation_id, set()).update(lanes)
        return
    thread_id = getattr(obj, "thread_id", None)
    if isinstance(thread_id, str) and thread_id:
        pending["thread_lanes"].setdefault(thread_id, set()).update(lanes)
        return
    message_id = getattr(obj, "message_id", None)
    if isinstance(message_id, str) and message_id:
        pending["message_lanes"].setdefault(message_id, set()).update(lanes)
        return
    source_message_id = getattr(obj, "source_message_id", None)
    target_message_id = getattr(obj, "target_message_id", None)
    matched_msg = False
    if isinstance(source_message_id, str) and source_message_id:
        pending["message_lanes"].setdefault(source_message_id, set()).update(lanes)
        matched_msg = True
    if isinstance(target_message_id, str) and target_message_id:
        pending["message_lanes"].setdefault(target_message_id, set()).update(lanes)
        matched_msg = True
    if matched_msg:
        return
    # Last-resort fallback only if a watched model lacks any corpus/snapshot/conv/thread/msg link.
    pending["all_lanes"].update(lanes)


@event.listens_for(Session, "after_flush")
def _track_flushed_epoch_bumps(session: Session, _flush_context: Any) -> None:
    for obj in session.new:
        _record_object_mutation(session, obj)
    for obj in session.dirty:
        _record_object_mutation(session, obj)
    for obj in session.deleted:
        _record_object_mutation(session, obj)


@event.listens_for(Session, "do_orm_execute")
def _track_dml_epoch_bumps(orm_execute_state: ORMExecuteState) -> None:
    stmt = orm_execute_state.statement
    is_dml = (
        orm_execute_state.is_update
        or orm_execute_state.is_delete
        or bool(getattr(stmt, "is_dml", False))
    )
    if not is_dml and isinstance(stmt, TextClause):
        head = stmt.text.lstrip().split(None, 1)
        if head and head[0].lower() in _RAW_DML_PREFIXES:
            is_dml = True
    if not is_dml:
        return
    target_table = getattr(stmt, "table", None)
    table_name = getattr(target_table, "name", None)
    if table_name == "corpus_read_epochs" or table_name == "snapshot_read_cache":
        return
    pending = _pending_bumps(orm_execute_state.session)
    if isinstance(table_name, str):
        lanes = _lanes_for_table(table_name)
        if lanes:
            pending["all_lanes"].update(lanes)
    else:
        pending["all_lanes"].update(("base", "discourse", "claims", "facets"))


@event.listens_for(Session, "before_commit")
def _flush_pending_epoch_bumps(session: Session) -> None:
    if session.info.get("_hetaira_flushing_epochs"):
        return
    # Flush any remaining pending ORM mutations FIRST so after_flush captures every watched
    # object across the entire transaction, and we acquire corpus_read_epochs row locks ONLY
    # once, in sorted corpus_id order, immediately before COMMIT (never mid-transaction).
    if session.new or session.dirty or session.deleted:
        session.flush()
    pending = session.info.pop("_hetaira_epoch_bumps", None)
    if not pending:
        return
    corpus_lanes: dict[str, set[str]] = pending["corpus_lanes"]
    snapshot_lanes: dict[str, set[str]] = pending["snapshot_lanes"]
    conversation_lanes: dict[str, set[str]] = pending["conversation_lanes"]
    thread_lanes: dict[str, set[str]] = pending["thread_lanes"]
    message_lanes: dict[str, set[str]] = pending["message_lanes"]
    all_lanes: set[str] = pending["all_lanes"]
    if not (
        corpus_lanes
        or snapshot_lanes
        or conversation_lanes
        or thread_lanes
        or message_lanes
        or all_lanes
    ):
        return

    session.info["_hetaira_flushing_epochs"] = True
    try:
        conn = session.connection()
        bind = session.get_bind()
        engine = getattr(bind, "engine", bind)
        if not _has_epochs_table(conn, engine):
            return

        if snapshot_lanes:
            snap_ids = sorted(snapshot_lanes.keys())
            for start in range(0, len(snap_ids), 400):
                chunk = snap_ids[start : start + 400]
                rows = conn.execute(
                    select(CorpusSnapshot.id, CorpusSnapshot.corpus_id).where(
                        CorpusSnapshot.id.in_(chunk)
                    )
                ).all()
                found_snaps: set[str] = set()
                for sid, cid in rows:
                    found_snaps.add(sid)
                    corpus_lanes.setdefault(cid, set()).update(snapshot_lanes[sid])
                for missing_sid in set(chunk) - found_snaps:
                    all_lanes.update(snapshot_lanes[missing_sid])

        if conversation_lanes:
            conv_ids = sorted(conversation_lanes.keys())
            for start in range(0, len(conv_ids), 400):
                chunk = conv_ids[start : start + 400]
                rows = conn.execute(
                    select(Conversation.id, Conversation.corpus_id).where(
                        Conversation.id.in_(chunk)
                    )
                ).all()
                found_convs: set[str] = set()
                for cvid, cid in rows:
                    found_convs.add(cvid)
                    corpus_lanes.setdefault(cid, set()).update(conversation_lanes[cvid])
                for missing_cv in set(chunk) - found_convs:
                    all_lanes.update(conversation_lanes[missing_cv])

        if thread_lanes:
            th_ids = sorted(thread_lanes.keys())
            for start in range(0, len(th_ids), 400):
                chunk = th_ids[start : start + 400]
                rows = conn.execute(
                    select(ContinuingThread.id, ContinuingThread.corpus_id).where(
                        ContinuingThread.id.in_(chunk)
                    )
                ).all()
                found_ths: set[str] = set()
                for tid, cid in rows:
                    found_ths.add(tid)
                    corpus_lanes.setdefault(cid, set()).update(thread_lanes[tid])
                for missing_th in set(chunk) - found_ths:
                    all_lanes.update(thread_lanes[missing_th])

        if message_lanes:
            msg_ids = sorted(message_lanes.keys())
            for start in range(0, len(msg_ids), 400):
                chunk = msg_ids[start : start + 400]
                rows = conn.execute(
                    select(Message.id, Conversation.corpus_id)
                    .join(Conversation, Conversation.id == Message.conversation_id)
                    .where(Message.id.in_(chunk))
                ).all()
                found_msgs: set[str] = set()
                for mid, cid in rows:
                    found_msgs.add(mid)
                    corpus_lanes.setdefault(cid, set()).update(message_lanes[mid])
                for missing_mid in set(chunk) - found_msgs:
                    all_lanes.update(message_lanes[missing_mid])

        if all_lanes:
            all_corpus_ids = list(conn.execute(select(Corpus.id)).scalars())
            for cid in all_corpus_ids:
                corpus_lanes.setdefault(cid, set()).update(all_lanes)

        if not corpus_lanes:
            return

        candidate_ids = sorted(corpus_lanes.keys())
        existing_ids: set[str] = set()
        for start in range(0, len(candidate_ids), 400):
            chunk = candidate_ids[start : start + 400]
            existing_ids.update(
                conn.execute(select(Corpus.id).where(Corpus.id.in_(chunk))).scalars()
            )

        if not existing_ids:
            return

        now = now_utc()
        upsert_sql = text(
            "INSERT INTO corpus_read_epochs "
            "(corpus_id, base_seq, discourse_seq, claims_seq, facets_seq, updated_at) "
            "VALUES (:cid, :b, :d, :c, :f, :now) "
            "ON CONFLICT (corpus_id) DO UPDATE SET "
            "base_seq = corpus_read_epochs.base_seq + :b, "
            "discourse_seq = corpus_read_epochs.discourse_seq + :d, "
            "claims_seq = corpus_read_epochs.claims_seq + :c, "
            "facets_seq = corpus_read_epochs.facets_seq + :f, "
            "updated_at = :now"
        ).bindparams(bindparam("now", type_=DateTime(timezone=True)))
        params = [
            {
                "cid": cid,
                "b": 1 if "base" in corpus_lanes[cid] else 0,
                "d": 1 if "discourse" in corpus_lanes[cid] else 0,
                "c": 1 if "claims" in corpus_lanes[cid] else 0,
                "f": 1 if "facets" in corpus_lanes[cid] else 0,
                "now": now,
            }
            for cid in sorted(existing_ids)
        ]
        conn.execute(upsert_sql, params)
    finally:
        session.info.pop("_hetaira_flushing_epochs", None)


@event.listens_for(Session, "after_transaction_end")
def _clear_epoch_bumps_on_root_tx_end(session: Session, transaction: Any) -> None:
    if transaction.parent is None and not transaction.nested:
        session.info.pop("_hetaira_epoch_bumps", None)


def read_corpus_epochs(session: Session, corpus_id: str) -> CorpusEpochSnapshot | None:
    """Return monotonic epoch counters via 1 primary-key lookup (or None if table absent)."""
    bind = session.get_bind()
    engine = getattr(bind, "engine", bind)
    conn = session.connection()
    if not _has_epochs_table(conn, engine):
        return None
    row = session.execute(
        select(
            CorpusReadEpoch.base_seq,
            CorpusReadEpoch.discourse_seq,
            CorpusReadEpoch.claims_seq,
            CorpusReadEpoch.facets_seq,
        ).where(CorpusReadEpoch.corpus_id == corpus_id)
    ).one_or_none()
    if row is None:
        return CorpusEpochSnapshot(base_seq=0, discourse_seq=0, claims_seq=0, facets_seq=0)
    return CorpusEpochSnapshot(
        base_seq=int(row[0]),
        discourse_seq=int(row[1]),
        claims_seq=int(row[2]),
        facets_seq=int(row[3]),
    )

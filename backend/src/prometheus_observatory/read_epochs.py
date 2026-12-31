"""Automatic monotonic per-corpus read-model epoch tracking.

Replaces expensive multi-table epoch digest scans on cache hits and HTTP 304 checks with a
single primary-key lookup into `corpus_read_epochs`.

Every write transaction touching any watched source/overlay table accumulates affected epoch
lanes in per-transaction savepoint-aware frames on `session.info` and atomically upserts /
increments `corpus_read_epochs` ONLY on the outermost root `before_commit` (inside the exact
same database transaction, in sorted `corpus_id` order to prevent mid-transaction row locks
and cross-corpus deadlocks).
"""

from __future__ import annotations

import threading
from dataclasses import dataclass
from typing import Any
from weakref import WeakKeyDictionary

from sqlalchemy import DateTime, bindparam, event, inspect, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import ORMExecuteState, Session
from sqlalchemy.sql.elements import TextClause

from .database import _is_raw_dml_sql, is_memory_sqlite_engine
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
        "excluded_people",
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
        "message_revisions",
        "snapshot_message_revisions",
        "dependency_invalidations",
    }
)
_ALL_WATCHED_TABLES = _BASE_TABLES | _DISCOURSE_TABLES | _CLAIMS_TABLES | _FACETS_TABLES

_TABLE_EXISTS_LOCK = threading.Lock()
_TABLE_EXISTS_CACHE: WeakKeyDictionary[Any, bool] = WeakKeyDictionary()


@dataclass(frozen=True, slots=True)
class CorpusEpochSnapshot:
    base_seq: int
    discourse_seq: int
    claims_seq: int
    facets_seq: int


def reset_epoch_table_cache(engine: Any | None = None) -> None:
    with _TABLE_EXISTS_LOCK:
        if engine is None:
            _TABLE_EXISTS_CACHE.clear()
        else:
            _TABLE_EXISTS_CACHE.pop(engine, None)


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
    if is_memory_sqlite_engine(engine):
        return bool(inspect(conn).has_table("corpus_read_epochs"))
    with _TABLE_EXISTS_LOCK:
        if _TABLE_EXISTS_CACHE.get(engine) is True:
            return True
    exists = bool(inspect(conn).has_table("corpus_read_epochs"))
    if exists:
        with _TABLE_EXISTS_LOCK:
            _TABLE_EXISTS_CACHE[engine] = True
    return exists


def _new_bump_frame() -> dict[str, Any]:
    return {
        "corpus_lanes": {},  # dict[str, set[str]]
        "snapshot_lanes": {},  # dict[str, set[str]]
        "conversation_lanes": {},  # dict[str, set[str]]
        "thread_lanes": {},  # dict[str, set[str]]
        "message_lanes": {},  # dict[str, set[str]]
        "all_lanes": set(),  # set[str]
    }


def _merge_bump_frame(target: dict[str, Any], source: dict[str, Any]) -> None:
    for bucket in (
        "corpus_lanes",
        "snapshot_lanes",
        "conversation_lanes",
        "thread_lanes",
        "message_lanes",
    ):
        dst_map: dict[str, set[str]] = target[bucket]
        for key, lanes in source[bucket].items():
            dst_map.setdefault(key, set()).update(lanes)
    target["all_lanes"].update(source["all_lanes"])


def _active_owner_tx(session: Session) -> Any:
    return session.get_nested_transaction() or session.get_transaction()


def _enclosing_owner_tx(transaction: Any) -> Any:
    parent = getattr(transaction, "parent", None)
    while parent is not None and not parent.nested and parent.parent is not None:
        parent = parent.parent
    return parent


def _tx_frames(session: Session) -> dict[int, dict[str, Any]]:
    frames = session.info.get("_hetaira_epoch_tx_frames")
    if frames is None:
        frames = {}
        session.info["_hetaira_epoch_tx_frames"] = frames
    return frames


def _pending_bumps(session: Session) -> dict[str, Any]:
    tx = _active_owner_tx(session)
    tx_key = id(tx) if tx is not None else 0
    frames = _tx_frames(session)
    frame = frames.get(tx_key)
    if frame is None:
        frame = _new_bump_frame()
        frames[tx_key] = frame
    return frame


def _hint_maps(session: Session) -> dict[str, dict[str, str]]:
    hints = session.info.get("_hetaira_epoch_hints")
    if hints is None:
        hints = {
            "conv_to_corpus": {},
            "snap_to_corpus": {},
            "thread_to_corpus": {},
            "msg_to_corpus": {},
            "msg_to_conv": {},
        }
        session.info["_hetaira_epoch_hints"] = hints
    return hints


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
    hints = _hint_maps(session)

    # Capture in-transaction FK -> corpus_id hints so bulk imports of 100k+ MessageRevision /
    # ResponseRelation rows resolve corpus ownership in O(1) RAM instead of issuing hundreds of
    # SQL JOIN queries inside `before_commit`.
    if table_name == "conversations":
        cid = getattr(obj, "corpus_id", None)
        cvid = getattr(obj, "id", None)
        if isinstance(cvid, str) and cvid and isinstance(cid, str) and cid:
            hints["conv_to_corpus"][cvid] = cid
    elif table_name == "corpus_snapshots":
        cid = getattr(obj, "corpus_id", None)
        sid = getattr(obj, "id", None)
        if isinstance(sid, str) and sid and isinstance(cid, str) and cid:
            hints["snap_to_corpus"][sid] = cid
    elif table_name == "continuing_threads":
        cid = getattr(obj, "corpus_id", None)
        tid = getattr(obj, "id", None)
        if isinstance(tid, str) and tid and isinstance(cid, str) and cid:
            hints["thread_to_corpus"][tid] = cid
    elif table_name == "messages":
        mid = getattr(obj, "id", None)
        cvid = getattr(obj, "conversation_id", None)
        if isinstance(mid, str) and mid and isinstance(cvid, str) and cvid:
            cid = hints["conv_to_corpus"].get(cvid)
            if cid:
                hints["msg_to_corpus"][mid] = cid
            else:
                hints["msg_to_conv"][mid] = cvid

    corpus_id = getattr(obj, "corpus_id", None)
    if isinstance(corpus_id, str) and corpus_id:
        pending["corpus_lanes"].setdefault(corpus_id, set()).update(lanes)
        return
    snapshot_id = getattr(obj, "snapshot_id", None)
    if isinstance(snapshot_id, str) and snapshot_id:
        hinted_cid = hints["snap_to_corpus"].get(snapshot_id)
        if hinted_cid:
            pending["corpus_lanes"].setdefault(hinted_cid, set()).update(lanes)
        else:
            pending["snapshot_lanes"].setdefault(snapshot_id, set()).update(lanes)
        return
    conversation_id = getattr(obj, "conversation_id", None)
    if isinstance(conversation_id, str) and conversation_id:
        hinted_cid = hints["conv_to_corpus"].get(conversation_id)
        if hinted_cid:
            pending["corpus_lanes"].setdefault(hinted_cid, set()).update(lanes)
        else:
            pending["conversation_lanes"].setdefault(conversation_id, set()).update(lanes)
        return
    thread_id = getattr(obj, "thread_id", None)
    if isinstance(thread_id, str) and thread_id:
        hinted_cid = hints["thread_to_corpus"].get(thread_id)
        if hinted_cid:
            pending["corpus_lanes"].setdefault(hinted_cid, set()).update(lanes)
        else:
            pending["thread_lanes"].setdefault(thread_id, set()).update(lanes)
        return

    def _record_message_id(mid: str) -> None:
        hinted_cid = hints["msg_to_corpus"].get(mid)
        if hinted_cid:
            pending["corpus_lanes"].setdefault(hinted_cid, set()).update(lanes)
            return
        hinted_cvid = hints["msg_to_conv"].get(mid)
        if hinted_cvid:
            conv_cid = hints["conv_to_corpus"].get(hinted_cvid)
            if conv_cid:
                pending["corpus_lanes"].setdefault(conv_cid, set()).update(lanes)
            else:
                pending["conversation_lanes"].setdefault(hinted_cvid, set()).update(lanes)
            return
        pending["message_lanes"].setdefault(mid, set()).update(lanes)

    message_id = getattr(obj, "message_id", None)
    if isinstance(message_id, str) and message_id:
        _record_message_id(message_id)
        return
    source_message_id = getattr(obj, "source_message_id", None)
    target_message_id = getattr(obj, "target_message_id", None)
    matched_msg = False
    if isinstance(source_message_id, str) and source_message_id:
        _record_message_id(source_message_id)
        matched_msg = True
    if isinstance(target_message_id, str) and target_message_id:
        _record_message_id(target_message_id)
        matched_msg = True
    if matched_msg:
        return
    # Last-resort fallback only if a watched model lacks any corpus/snapshot/conv/thread/msg link.
    pending["all_lanes"].update(lanes)


@event.listens_for(Session, "after_flush")
def _track_flushed_epoch_bumps(session: Session, _flush_context: Any) -> None:
    # Process parent models before child models so in-transaction hint maps populate first.
    objects = [*session.new, *session.dirty, *session.deleted]
    if not objects:
        return
    # Fast two-pass: parents (conversations/snapshots/threads/messages) then children.
    deferred: list[Any] = []
    for obj in objects:
        table = getattr(obj, "__table__", None)
        tname = table.name if table is not None else ""
        if tname in ("conversations", "corpus_snapshots", "continuing_threads", "messages"):
            _record_object_mutation(session, obj)
        else:
            deferred.append(obj)
    for obj in deferred:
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
        is_dml = _is_raw_dml_sql(stmt.text)
    if not is_dml:
        return
    target_table = getattr(stmt, "table", None)
    table_name = getattr(target_table, "name", None)
    if table_name in ("corpus_read_epochs", "snapshot_read_cache", "snapshot_message_facts"):
        return
    session = orm_execute_state.session
    pending = _pending_bumps(session)
    lanes = (
        _lanes_for_table(table_name)
        if isinstance(table_name, str)
        else {"base", "discourse", "claims", "facets"}
    )
    if not lanes:
        return
    scoped_corpus_id = session.info.get("_hetaira_scoped_dml_corpus_id")
    if isinstance(scoped_corpus_id, str) and scoped_corpus_id:
        pending["corpus_lanes"].setdefault(scoped_corpus_id, set()).update(lanes)
    else:
        pending["all_lanes"].update(lanes)


@event.listens_for(Session, "before_commit")
def _flush_pending_epoch_bumps(session: Session) -> None:
    if session.info.get("_hetaira_flushing_epochs"):
        return
    # SQLAlchemy also fires `before_commit` on SAVEPOINT release (`begin_nested()`).
    # NEVER upsert/lock `corpus_read_epochs` mid-transaction during a nested savepoint:
    # flush pending ORM mutations into the savepoint's frame and wait for `after_commit` +
    # `after_transaction_end` to merge committed savepoint bumps upward into the parent.
    if session.in_nested_transaction():
        if session.new or session.dirty or session.deleted:
            session.flush()
        nested_tx = session.get_nested_transaction()
        if nested_tx is not None:
            session.info["_hetaira_pending_nested_commit"] = id(nested_tx)
        return

    # Root transaction commit: flush any remaining pending ORM mutations FIRST so after_flush
    # captures every watched object across the entire transaction, then acquire
    # `corpus_read_epochs` row locks ONCE in sorted `corpus_id` order immediately before COMMIT.
    if session.new or session.dirty or session.deleted:
        session.flush()

    frames = session.info.pop("_hetaira_epoch_tx_frames", None)
    session.info.pop("_hetaira_epoch_hints", None)
    session.info.pop("_hetaira_pending_nested_commit", None)
    session.info.pop("_hetaira_confirmed_nested_commits", None)
    if not frames:
        return

    root_tx = session.get_transaction()
    pending = _new_bump_frame()
    if root_tx is not None and id(root_tx) in frames:
        _merge_bump_frame(pending, frames.pop(id(root_tx)))
    if 0 in frames:
        _merge_bump_frame(pending, frames.pop(0))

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


@event.listens_for(Session, "after_commit")
def _confirm_nested_savepoint_commit(session: Session) -> None:
    pending_id = session.info.pop("_hetaira_pending_nested_commit", None)
    if pending_id is not None:
        confirmed = session.info.setdefault("_hetaira_confirmed_nested_commits", set())
        confirmed.add(pending_id)


@event.listens_for(Session, "after_transaction_end")
def _reconcile_epoch_frames_on_tx_end(session: Session, transaction: Any) -> None:
    if transaction.nested:
        tx_id = id(transaction)
        frames = session.info.get("_hetaira_epoch_tx_frames")
        frame = frames.pop(tx_id, None) if frames is not None else None
        confirmed = session.info.get("_hetaira_confirmed_nested_commits")
        was_committed = bool(confirmed is not None and tx_id in confirmed)
        if confirmed is not None:
            confirmed.discard(tx_id)
        if session.info.get("_hetaira_pending_nested_commit") == tx_id:
            session.info.pop("_hetaira_pending_nested_commit", None)
        if was_committed and frame is not None:
            enclosing = _enclosing_owner_tx(transaction)
            parent_key = id(enclosing) if enclosing is not None else 0
            dst = _tx_frames(session).setdefault(parent_key, _new_bump_frame())
            _merge_bump_frame(dst, frame)
        return

    if transaction.parent is None and not transaction.nested:
        session.info.pop("_hetaira_epoch_tx_frames", None)
        session.info.pop("_hetaira_epoch_hints", None)
        session.info.pop("_hetaira_pending_nested_commit", None)
        session.info.pop("_hetaira_confirmed_nested_commits", None)


def read_corpus_epochs(session: Session, corpus_id: str) -> CorpusEpochSnapshot | None:
    """Return monotonic epoch counters via 1 primary-key lookup (or None if table absent)."""
    bind = session.get_bind()
    engine = getattr(bind, "engine", bind)
    conn = session.connection()
    if not _has_epochs_table(conn, engine):
        return None
    try:
        row = session.execute(
            select(
                CorpusReadEpoch.base_seq,
                CorpusReadEpoch.discourse_seq,
                CorpusReadEpoch.claims_seq,
                CorpusReadEpoch.facets_seq,
            ).where(CorpusReadEpoch.corpus_id == corpus_id)
        ).one_or_none()
    except SQLAlchemyError:
        reset_epoch_table_cache(engine)
        if not session.new and not session.dirty and not session.deleted:
            session.rollback()
        return None
    if row is None:
        return CorpusEpochSnapshot(base_seq=0, discourse_seq=0, claims_seq=0, facets_seq=0)
    return CorpusEpochSnapshot(
        base_seq=int(row[0]),
        discourse_seq=int(row[1]),
        claims_seq=int(row[2]),
        facets_seq=int(row[3]),
    )

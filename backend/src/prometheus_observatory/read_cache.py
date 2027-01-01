"""Bounded thread-safe L1 snapshot read-model cache with single-flight coalescing & HTTP ETag.

Strictly enforces composite corpus/snapshot ownership and zero stale reads by deriving cache
keys and strong ETags from lightweight database-verified epoch signatures (covering snapshot
manifest, participant identities, account links, invalidation events, threads, discourse runs,
and live interpretation placements/revisions/challenges).

No SQLAlchemy ORM instances are ever stored in the cache; only pure frozen dataclasses and
JSON-serializable projection payloads are cached.
"""

from __future__ import annotations

import contextlib
import gzip
import hashlib
import itertools
import json
import queue
import sqlite3
import threading
import time
import weakref
import zlib
from collections import OrderedDict
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from weakref import WeakKeyDictionary

from fastapi import Request, Response
from sqlalchemy import and_, case, func, inspect, literal, select, text, true
from sqlalchemy.dialects.postgresql import insert as postgresql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, aliased

from .database import is_memory_sqlite_engine, next_connection_uid
from .models import (
    AnalysisRun,
    ContinuingThread,
    ContinuingThreadLink,
    Conversation,
    CorpusReadEpoch,
    CorpusSnapshot,
    DependencyInvalidation,
    DiscourseRelation,
    ExcludedPerson,
    InterpretationChallenge,
    InterpretationPlacement,
    InterpretationRevision,
    Participant,
    ParticipantAccountLink,
    ResponseRelation,
    SnapshotMessageRevision,
    SnapshotReadCache,
    now_utc,
)
from .read_epochs import read_corpus_epochs

_ENGINE_UID_LOCK = threading.Lock()
_ENGINE_UID_COUNTER = itertools.count(1)
_ENGINE_UIDS: WeakKeyDictionary[Any, int] = WeakKeyDictionary()
_L2_TABLE_LOCK = threading.Lock()
_L2_TABLE_CACHE: WeakKeyDictionary[Any, bool] = WeakKeyDictionary()
_L2_MAX_ROWS_PER_CORPUS = 128
_L2_QUEUE_MAXSIZE = 64
_L2_PRUNE_EVERY = 16
_L2_GZIP_MIN_BYTES = 1000
_L2_STOP_SENTINEL = object()


@dataclass(frozen=True, slots=True)
class _CachedBytesEntry:
    """Immutable L1 response payload storing pre-compressed gzip bytes for >=1KB responses."""

    raw_bytes: bytes | None
    gzip_bytes: bytes | None
    raw_len: int

    def as_raw_bytes(self) -> bytes:
        if self.raw_bytes is not None:
            return self.raw_bytes
        assert self.gzip_bytes is not None
        return gzip.decompress(self.gzip_bytes)


@dataclass(frozen=True, slots=True)
class _L2WriteTask:
    engine_ref: weakref.ReferenceType[Any]
    cache_key: str
    corpus_id: str
    snapshot_id: str
    namespace: str
    etag: str
    gzip_bytes: bytes
    raw_len: int
    base_seq: int | None  # the archive's change counter; None in a database without counters


_L2_WRITE_QUEUE: queue.Queue[_L2WriteTask | object] = queue.Queue(maxsize=_L2_QUEUE_MAXSIZE)
_L2_WORKER_LOCK = threading.Lock()
_L2_WORKER_STARTED = False
_L2_WORKER_THREAD: threading.Thread | None = None
_L2_WRITE_COUNTERS: dict[str, int] = {}


def _engine_uid(engine: Any) -> int:
    with _ENGINE_UID_LOCK:
        uid = _ENGINE_UIDS.get(engine)
        if uid is None:
            uid = next(_ENGINE_UID_COUNTER)
            _ENGINE_UIDS[engine] = uid
        return uid


def _is_memory_sqlite_engine(engine: Any) -> bool:
    return is_memory_sqlite_engine(engine)


def _ts_token(value: datetime | None) -> str:
    if value is None:
        return ""
    normalized = value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
    return normalized.isoformat()


def db_cache_identity(session: Session) -> tuple[Any, ...]:
    bind = session.get_bind()
    engine = getattr(bind, "engine", bind)
    eng_uid = _engine_uid(engine)
    if _is_memory_sqlite_engine(engine):
        # Distinct connections on sqlite:///:memory: (e.g. per-thread SingletonThreadPool)
        # back independent databases and must never share process-wide cache slots.
        # SQLAlchemy 2 exposes connection_record.info directly on `conn.info`, so this
        # monotonic UID survives across sessions on the same pooled connection and never
        # reuses freed object addresses like `id(conn)`.
        conn = session.connection()
        conn_info = conn.info
        conn_uid = conn_info.get("hetaira_conn_uid")
        if conn_uid is None:
            conn_uid = next_connection_uid()
            conn_info["hetaira_conn_uid"] = conn_uid
        return ("sqlite-memory", eng_uid, conn_uid)
    return (eng_uid, str(getattr(engine, "url", "")))


def has_uncommitted_writes(session: Session) -> bool:
    if not session.in_transaction():
        session.info.pop("_hetaira_has_flushed_writes", None)
    return bool(
        session.new
        or session.dirty
        or session.deleted
        or session.info.get("_hetaira_has_flushed_writes")
    )


class _Flight:
    __slots__ = ("event", "value", "error", "aborted")

    def __init__(self) -> None:
        self.event = threading.Event()
        self.value: Any = None
        self.error: BaseException | None = None
        self.aborted: bool = False


class SingleFlightLRUCache:
    """Thread-safe bounded LRU cache with per-key single-flight request coalescing."""

    def __init__(self, *, maxsize: int) -> None:
        self._maxsize = max(1, maxsize)
        self._lock = threading.Lock()
        self._entries: OrderedDict[Any, Any] = OrderedDict()
        self._inflight: dict[Any, _Flight] = {}
        self.hits = 0
        self.misses = 0
        self.coalesced = 0

    def get(self, key: Any) -> tuple[bool, Any]:
        with self._lock:
            if key in self._entries:
                self._entries.move_to_end(key)
                self.hits += 1
                return True, self._entries[key]
        return False, None

    def get_or_compute[T](
        self,
        key: Any,
        producer: Callable[[], T],
        *,
        bypass: bool = False,
        verify_commit: Callable[[], bool] | None = None,
        before_wait: Callable[[], None] | None = None,
        evict_prefix_fn: Callable[[Any], bool] | None = None,
    ) -> T:
        if bypass:
            return producer()

        for _attempt in range(3):
            with self._lock:
                if key in self._entries:
                    self._entries.move_to_end(key)
                    self.hits += 1
                    return self._entries[key]
                existing_flight = self._inflight.get(key)
                if existing_flight is not None:
                    self.coalesced += 1
                    flight = None
                else:
                    flight = _Flight()
                    self._inflight[key] = flight
                    self.misses += 1

            if existing_flight is not None:
                if before_wait is not None:
                    before_wait()
                finished = existing_flight.event.wait(timeout=30.0)
                if not finished:
                    return producer()
                if existing_flight.error is not None:
                    # Re-run independently rather than propagating a stale failure across requests.
                    return producer()
                if existing_flight.aborted:
                    # Re-enter single-flight cleanly instead of unleashing a thundering herd.
                    continue
                return existing_flight.value

            assert flight is not None
            try:
                result = producer()
                can_commit = True if verify_commit is None else bool(verify_commit())
            except BaseException as exc:
                with self._lock:
                    flight.error = exc
                    self._inflight.pop(key, None)
                    flight.event.set()
                raise

            with self._lock:
                if can_commit:
                    if evict_prefix_fn is not None:
                        stale_keys = [k for k in self._entries if k != key and evict_prefix_fn(k)]
                        for sk in stale_keys:
                            self._entries.pop(sk, None)
                    self._entries[key] = result
                    self._entries.move_to_end(key)
                    while len(self._entries) > self._maxsize:
                        self._entries.popitem(last=False)
                    flight.value = result
                else:
                    flight.aborted = True
                self._inflight.pop(key, None)
                flight.event.set()
            return result

        return producer()

    def current_keys(self) -> frozenset[Any]:
        with self._lock:
            return frozenset(self._entries)

    def discard(self, keys: Iterable[Any]) -> None:
        with self._lock:
            for key in keys:
                self._entries.pop(key, None)

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()
            self.hits = 0
            self.misses = 0
            self.coalesced = 0


# Bounded caches: small slot cap for full-snapshot contexts, larger cap for lightweight responses.
SNAPSHOT_CONTEXT_CACHE = SingleFlightLRUCache(maxsize=12)
SNAPSHOT_DISCOURSE_CACHE = SingleFlightLRUCache(maxsize=24)
SNAPSHOT_COUNT_CACHE = SingleFlightLRUCache(maxsize=128)
READ_MODEL_RESPONSE_CACHE = SingleFlightLRUCache(maxsize=256)


def clear_all_read_caches() -> None:
    SNAPSHOT_CONTEXT_CACHE.clear()
    SNAPSHOT_DISCOURSE_CACHE.clear()
    SNAPSHOT_COUNT_CACHE.clear()
    READ_MODEL_RESPONSE_CACHE.clear()


def _hash_tokens(*parts: Any) -> str:
    encoded = json.dumps(parts, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class SnapshotEpochSet:
    """All four epoch lanes fetched in a single primary-key lookup."""

    base: str
    discourse: str
    claims: str
    facets: str


def _format_base_epoch(corpus_id: str, snapshot: CorpusSnapshot, base_seq: int) -> str:
    return (
        f"e2:base:{corpus_id}:{snapshot.id}:{snapshot.manifest_hash}:"
        f"{snapshot.message_count}:{base_seq}"
    )


def _format_discourse_epoch(corpus_id: str, snapshot_id: str, discourse_seq: int) -> str:
    return f"e2:disc:{corpus_id}:{snapshot_id}:{discourse_seq}"


def _format_claims_epoch(corpus_id: str, claims_seq: int) -> str:
    return f"e2:claims:{corpus_id}:{claims_seq}"


def _format_facets_epoch(corpus_id: str, snapshot: CorpusSnapshot, facets_seq: int) -> str:
    return (
        f"e2:facets:{corpus_id}:{snapshot.id}:{snapshot.manifest_hash}:"
        f"{snapshot.message_count}:{facets_seq}"
    )


def read_snapshot_epochs(
    session: Session,
    corpus_id: str,
    snapshot: CorpusSnapshot,
) -> SnapshotEpochSet:
    """Read all epoch lanes for `(corpus_id, snapshot)` via 1 PK lookup (with legacy fallback)."""
    epochs = read_corpus_epochs(session, corpus_id)
    if epochs is not None:
        return SnapshotEpochSet(
            base=_format_base_epoch(corpus_id, snapshot, epochs.base_seq),
            discourse=_format_discourse_epoch(corpus_id, snapshot.id, epochs.discourse_seq),
            claims=_format_claims_epoch(corpus_id, epochs.claims_seq),
            facets=_format_facets_epoch(corpus_id, snapshot, epochs.facets_seq),
        )
    return SnapshotEpochSet(
        base=_legacy_snapshot_base_epoch(session, corpus_id, snapshot),
        discourse=_legacy_snapshot_discourse_epoch(session, snapshot.id),
        claims=_legacy_corpus_claims_epoch(session, corpus_id),
        facets=_legacy_snapshot_facets_epoch(session, corpus_id, snapshot),
    )


def snapshot_facets_epoch(
    session: Session,
    corpus_id: str,
    snapshot: CorpusSnapshot,
) -> str:
    """DB-verified epoch for archive search facets (1 PK lookup when corpus_read_epochs exists)."""
    epochs = read_corpus_epochs(session, corpus_id)
    if epochs is not None:
        return _format_facets_epoch(corpus_id, snapshot, epochs.facets_seq)
    return _legacy_snapshot_facets_epoch(session, corpus_id, snapshot)


def _legacy_snapshot_facets_epoch(
    session: Session,
    corpus_id: str,
    snapshot: CorpusSnapshot,
) -> str:
    part_rows = session.execute(
        select(Participant.id, Participant.display_name)
        .where(Participant.corpus_id == corpus_id)
        .order_by(Participant.id.asc())
    ).all()
    conv_rows = session.execute(
        select(Conversation.id, Conversation.title)
        .where(Conversation.corpus_id == corpus_id)
        .order_by(Conversation.id.asc())
    ).all()
    inv_row = session.execute(
        select(
            func.count(DependencyInvalidation.id),
            func.max(DependencyInvalidation.created_at),
        ).where(DependencyInvalidation.corpus_id == corpus_id)
    ).one()
    return _hash_tokens(
        "facets-v2",
        corpus_id,
        snapshot.id,
        snapshot.manifest_hash,
        snapshot.message_count,
        [(pid, name) for pid, name in part_rows],
        [(cid, title) for cid, title in conv_rows],
        [int(inv_row[0] or 0), _ts_token(inv_row[1])],
    )


def snapshot_base_epoch(
    session: Session,
    corpus_id: str,
    snapshot: CorpusSnapshot,
) -> str:
    """Fast DB-verified epoch digest for snapshot messages, participants, links, and threads."""
    epochs = read_corpus_epochs(session, corpus_id)
    if epochs is not None:
        return _format_base_epoch(corpus_id, snapshot, epochs.base_seq)
    return _legacy_snapshot_base_epoch(session, corpus_id, snapshot)


def _legacy_snapshot_base_epoch(
    session: Session,
    corpus_id: str,
    snapshot: CorpusSnapshot,
) -> str:
    part_rows = session.execute(
        select(Participant.id, Participant.display_name)
        .where(Participant.corpus_id == corpus_id)
        .order_by(Participant.id.asc())
    ).all()
    conv_rows = session.execute(
        select(Conversation.id, Conversation.title)
        .where(Conversation.corpus_id == corpus_id)
        .order_by(Conversation.id.asc())
    ).all()
    link_rows = session.execute(
        select(
            ParticipantAccountLink.id,
            ParticipantAccountLink.participant_a_id,
            ParticipantAccountLink.participant_b_id,
            ParticipantAccountLink.relation_kind,
            ParticipantAccountLink.status,
            ParticipantAccountLink.revoked_at,
        )
        .where(ParticipantAccountLink.corpus_id == corpus_id)
        .order_by(ParticipantAccountLink.id.asc())
    ).all()
    inv_row = session.execute(
        select(
            func.count(DependencyInvalidation.id),
            func.max(DependencyInvalidation.created_at),
        ).where(DependencyInvalidation.corpus_id == corpus_id)
    ).one()
    src_smr = aliased(SnapshotMessageRevision)
    tgt_smr = aliased(SnapshotMessageRevision)
    rr_row = session.execute(
        select(
            func.count(ResponseRelation.id),
            func.max(ResponseRelation.created_at),
        )
        .join(
            src_smr,
            and_(
                src_smr.snapshot_id == snapshot.id,
                src_smr.message_id == ResponseRelation.source_message_id,
            ),
        )
        .join(
            tgt_smr,
            and_(
                tgt_smr.snapshot_id == snapshot.id,
                tgt_smr.message_id == ResponseRelation.target_message_id,
            ),
        )
        .where(ResponseRelation.explicit.is_(True))
    ).one()
    th_row = session.execute(
        select(
            func.count(ContinuingThread.id),
            func.max(ContinuingThread.created_at),
            func.max(ContinuingThread.version),
        ).where(
            ContinuingThread.corpus_id == corpus_id,
            ContinuingThread.snapshot_id == snapshot.id,
        )
    ).one()
    th_link_row = session.execute(
        select(
            func.count(ContinuingThreadLink.id),
            func.max(ContinuingThreadLink.reviewed_at),
        )
        .join(ContinuingThread, ContinuingThread.id == ContinuingThreadLink.thread_id)
        .where(
            ContinuingThread.corpus_id == corpus_id,
            ContinuingThread.snapshot_id == snapshot.id,
        )
    ).one()

    excluded = session.scalars(
        select(ExcludedPerson.external_id).order_by(ExcludedPerson.external_id)
    ).all()

    return _hash_tokens(
        "base-v3",
        corpus_id,
        snapshot.id,
        snapshot.manifest_hash,
        snapshot.message_count,
        [(pid, name) for pid, name in part_rows],
        [(cid, title) for cid, title in conv_rows],
        [
            (lid, pa, pb, rk, st, _ts_token(rev))
            for lid, pa, pb, rk, st, rev in link_rows
        ],
        [int(inv_row[0] or 0), _ts_token(inv_row[1])],
        [int(rr_row[0] or 0), _ts_token(rr_row[1])],
        [int(th_row[0] or 0), _ts_token(th_row[1]), int(th_row[2] or 0)],
        [int(th_link_row[0] or 0), _ts_token(th_link_row[1])],
        list(excluded),
    )


def snapshot_discourse_epoch(
    session: Session,
    snapshot_id: str,
    *,
    corpus_id: str | None = None,
) -> str:
    """Fast DB-verified epoch digest for completed conversation-graph / discourse relations."""
    resolved_corpus_id = corpus_id
    if resolved_corpus_id is None:
        resolved_corpus_id = session.scalar(
            select(CorpusSnapshot.corpus_id).where(CorpusSnapshot.id == snapshot_id)
        )
    if resolved_corpus_id is not None:
        epochs = read_corpus_epochs(session, resolved_corpus_id)
        if epochs is not None:
            return _format_discourse_epoch(resolved_corpus_id, snapshot_id, epochs.discourse_seq)
    return _legacy_snapshot_discourse_epoch(session, snapshot_id)


def _legacy_snapshot_discourse_epoch(session: Session, snapshot_id: str) -> str:
    run_row = session.execute(
        select(
            func.count(AnalysisRun.id),
            func.max(AnalysisRun.created_at),
            func.max(AnalysisRun.completed_at),
        ).where(
            AnalysisRun.snapshot_id == snapshot_id,
            AnalysisRun.status == "completed",
        )
    ).one()
    disc_row = session.execute(
        select(
            func.count(DiscourseRelation.id),
            func.sum(case((DiscourseRelation.status != "rejected", 1), else_=0)),
            func.max(DiscourseRelation.created_at),
        ).where(DiscourseRelation.snapshot_id == snapshot_id)
    ).one()
    return _hash_tokens(
        "disc-v1",
        snapshot_id,
        [int(run_row[0] or 0), _ts_token(run_row[1]), _ts_token(run_row[2])],
        [int(disc_row[0] or 0), int(disc_row[1] or 0), _ts_token(disc_row[2])],
    )


def corpus_claims_epoch(session: Session, corpus_id: str) -> str:
    """Fast DB-verified epoch digest for snapshots, live claims, revisions, and challenges."""
    epochs = read_corpus_epochs(session, corpus_id)
    if epochs is not None:
        return _format_claims_epoch(corpus_id, epochs.claims_seq)
    return _legacy_corpus_claims_epoch(session, corpus_id)


def _legacy_corpus_claims_epoch(session: Session, corpus_id: str) -> str:
    snap_row = session.execute(
        select(
            func.count(CorpusSnapshot.id),
            func.max(CorpusSnapshot.created_at),
        ).where(CorpusSnapshot.corpus_id == corpus_id)
    ).one()
    pl_row = session.execute(
        select(
            func.count(InterpretationPlacement.id),
            func.sum(case((InterpretationPlacement.live_status == "pending_review", 1), else_=0)),
            func.max(InterpretationPlacement.updated_at),
        ).where(InterpretationPlacement.corpus_id == corpus_id)
    ).one()
    rev_row = session.execute(
        select(
            func.count(InterpretationRevision.id),
            func.max(InterpretationRevision.created_at),
        ).where(InterpretationRevision.corpus_id == corpus_id)
    ).one()
    ch_row = session.execute(
        select(
            func.count(InterpretationChallenge.id),
            func.max(InterpretationChallenge.created_at),
        ).where(InterpretationChallenge.corpus_id == corpus_id)
    ).one()
    return _hash_tokens(
        "claims-v1",
        corpus_id,
        [int(snap_row[0] or 0), _ts_token(snap_row[1])],
        [int(pl_row[0] or 0), int(pl_row[1] or 0), _ts_token(pl_row[2])],
        [int(rev_row[0] or 0), _ts_token(rev_row[1])],
        [int(ch_row[0] or 0), _ts_token(ch_row[1])],
    )


def build_weak_etag(namespace: str, *parts: Any) -> str:
    """Build an RFC 9110 weak ETag valid across identity and gzip content codings."""
    digest = _hash_tokens(namespace, *parts)[:24]
    return f'W/"{digest}"'


def build_strong_etag(namespace: str, *parts: Any) -> str:
    """Deprecated alias kept for backwards compatibility; emits an RFC 9110 weak ETag."""
    return build_weak_etag(namespace, *parts)


def _etag_matches(if_none_match: str | None, etag: str) -> bool:
    if not if_none_match:
        return False
    target = etag.removeprefix("W/").strip()
    for raw_item in if_none_match.split(","):
        candidate = raw_item.strip()
        if candidate == "*":
            return True
        if candidate.removeprefix("W/").strip() == target:
            return True
    return False


def apply_etag_or_304[T](
    request: Request,
    response: Response,
    *,
    payload: T,
    namespace: str,
    etag_parts: tuple[Any, ...],
    cache_control: str = "private, max-age=0, must-revalidate",
) -> T | Response:
    """Attach weak ETag/Cache-Control headers and return 304 if If-None-Match matches."""
    etag = build_weak_etag(namespace, *etag_parts)
    if _etag_matches(request.headers.get("if-none-match"), etag):
        return Response(
            status_code=304,
            headers={
                "ETag": etag,
                "Cache-Control": cache_control,
                "Vary": "Accept-Encoding",
            },
        )
    response.headers["ETag"] = etag
    response.headers["Cache-Control"] = cache_control
    response.headers["Vary"] = "Accept-Encoding"
    return payload


def _has_l2_cache_table(session: Session) -> bool:
    bind = session.get_bind()
    engine = getattr(bind, "engine", bind)
    if _is_memory_sqlite_engine(engine):
        return False
    with _L2_TABLE_LOCK:
        if _L2_TABLE_CACHE.get(engine) is True:
            return True
    exists = bool(inspect(session.connection()).has_table("snapshot_read_cache"))
    if exists:
        with _L2_TABLE_LOCK:
            _L2_TABLE_CACHE[engine] = True
    return exists


def reset_l2_table_cache(engine: Any | None = None) -> None:
    with _L2_TABLE_LOCK:
        if engine is None:
            _L2_TABLE_CACHE.clear()
        else:
            _L2_TABLE_CACHE.pop(engine, None)


@dataclass(frozen=True, slots=True)
class CachedJsonSpec:
    """Descriptor for an epoch-validated JSON read-model projection.

    Separates ETag negotiation from payload computation so conditional GETs with a valid
    `If-None-Match` return `304 Not Modified` without executing `producer()`, while cache hits
    serve immutable pre-compressed UTF-8 JSON bytes with zero serialization/double-gzip overhead
    and zero shared-dict mutation risk. Optionally backed by persistent L2 gzip
    `snapshot_read_cache`.
    """

    cache_key: Any
    etag: str
    bypass_cache: bool
    producer: Callable[[], dict[str, Any]]
    verify_commit: Callable[[], bool] | None = None
    cache_control: str = "private, max-age=0, must-revalidate"
    l2_session: Session | None = None
    l2_corpus_id: str | None = None
    l2_snapshot_id: str | None = None
    l2_namespace: str | None = None
    l2_key_parts: tuple[Any, ...] | None = None
    read_session: Session | None = None


TONE_READ_CACHE_NAMESPACES: dict[str, str] = {
    "tone-census": "tone-census-v1",
    "tone-signs": "tone-signs-v1",
    "tone-phrases": "tone-phrases-v1",
    "tone-arcs": "tone-arcs-v1",
    "tone-follow-ups": "tone-follow-ups-v1",
    "tone-change": "tone-change-v1",
    "tone-reactions": "tone-reactions-v1",
    "tone-lsm": "tone-lsm-v1",
    "tone-lifecycle": "tone-lifecycle-v1",
    "tone-voices": "tone-voices-v1",
    "tone-frames": "tone-frames-v1",
    "tone-chills": "tone-chills-v1",
    "tone-shapes": "tone-shapes-v1",
    "tone-shifts": "tone-shifts-v1",
    "tone-stickers": "tone-stickers-v1",
    "tone-cascades": "tone-cascades-v1",
    "tone-foundation": "tone-foundation-v1",
}


def tone_read_cache_key_parts(
    *,
    corpus_id: str,
    snapshot_id: str,
    cue_version: str,
    sign_version: str,
    codebook_version: str,
    census_set_ids: tuple[str, ...] | list[str] = (),
    seed: str = "",
    exclusion_epoch: int = 0,
) -> tuple[Any, ...]:
    """Cache identity for tone reads: ownership, versions, census sets, seed, exclusion epoch."""
    return (
        corpus_id,
        snapshot_id,
        cue_version,
        sign_version,
        codebook_version,
        tuple(sorted(census_set_ids)),
        seed,
        exclusion_epoch,
    )


def tone_cached_json_spec(
    *,
    artifact_kind: str,
    corpus_id: str,
    snapshot_id: str,
    cue_version: str,
    sign_version: str,
    codebook_version: str,
    producer: Callable[[], dict[str, Any]],
    census_set_ids: tuple[str, ...] | list[str] = (),
    seed: str = "",
    exclusion_epoch: int = 0,
    session: Session | None = None,
    bypass_cache: bool = False,
) -> CachedJsonSpec:
    namespace = TONE_READ_CACHE_NAMESPACES.get(artifact_kind)
    if namespace is None:
        raise ValueError(f"unknown tone cache artifact kind: {artifact_kind}")
    key_parts = tone_read_cache_key_parts(
        corpus_id=corpus_id,
        snapshot_id=snapshot_id,
        cue_version=cue_version,
        sign_version=sign_version,
        codebook_version=codebook_version,
        census_set_ids=census_set_ids,
        seed=seed,
        exclusion_epoch=exclusion_epoch,
    )
    etag = build_weak_etag(namespace, *key_parts)
    return CachedJsonSpec(
        cache_key=(namespace, *key_parts),
        etag=etag,
        bypass_cache=bypass_cache,
        producer=producer,
        l2_session=session,
        l2_corpus_id=corpus_id,
        l2_snapshot_id=snapshot_id,
        l2_namespace=namespace,
        l2_key_parts=key_parts,
        read_session=session,
    )


def encode_json_bytes(payload: Any) -> bytes:
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def _build_cached_entry_from_raw(raw_bytes: bytes) -> _CachedBytesEntry:
    raw_len = len(raw_bytes)
    if raw_len >= _L2_GZIP_MIN_BYTES:
        return _CachedBytesEntry(
            raw_bytes=None,
            gzip_bytes=gzip.compress(raw_bytes, compresslevel=5),
            raw_len=raw_len,
        )
    return _CachedBytesEntry(raw_bytes=raw_bytes, gzip_bytes=None, raw_len=raw_len)


def _l2_cache_key(spec: CachedJsonSpec) -> str | None:
    if (
        spec.l2_session is None
        or not spec.l2_corpus_id
        or not spec.l2_snapshot_id
        or not spec.l2_namespace
        or spec.l2_key_parts is None
    ):
        return None
    return _hash_tokens("l2-v1", spec.l2_namespace, *spec.l2_key_parts)


def _read_l2_cached_entry(spec: CachedJsonSpec, l2_key: str) -> _CachedBytesEntry | None:
    session = spec.l2_session
    if session is None or not _has_l2_cache_table(session):
        return None
    try:
        row = session.execute(
            select(SnapshotReadCache.payload_gzip, SnapshotReadCache.payload_size).where(
                SnapshotReadCache.cache_key == l2_key,
                SnapshotReadCache.corpus_id == spec.l2_corpus_id,
                SnapshotReadCache.snapshot_id == spec.l2_snapshot_id,
            )
        ).one_or_none()
        if row is None or row[0] is None:
            return None
        payload_gzip = bytes(row[0])
        if not payload_gzip:
            return None
        # Validate gzip integrity before serving or caching in L1 so a truncated/corrupt/empty
        # L2 blob degrades cleanly to recomputation instead of returning HTTP 500 or corrupt bytes.
        raw_bytes = gzip.decompress(payload_gzip)
        raw_len = len(raw_bytes)
        if raw_len == 0:
            return None
        if raw_len >= _L2_GZIP_MIN_BYTES:
            return _CachedBytesEntry(raw_bytes=None, gzip_bytes=payload_gzip, raw_len=raw_len)
        return _CachedBytesEntry(raw_bytes=raw_bytes, gzip_bytes=None, raw_len=raw_len)
    except (
        SQLAlchemyError,
        sqlite3.Error,
        OSError,
        zlib.error,
        EOFError,
        UnicodeDecodeError,
    ) as exc:
        if isinstance(exc, SQLAlchemyError):
            bind = session.get_bind()
            reset_l2_table_cache(getattr(bind, "engine", bind))
            # On PG18, a failed query aborts the active tx (`InFailedSqlTransaction`).
            # Roll back clean read-only sessions so fallback `spec.producer()` succeeds cleanly.
            if not has_uncommitted_writes(session):
                with contextlib.suppress(Exception):
                    session.rollback()
        return None


def _l2_insert(task: _L2WriteTask, dialect_insert: Callable[[Any], Any]) -> Any:
    """Store an answer only while its archive is unchanged.

    The answer waited in a queue. Meanwhile a person may have been excluded, and what is stored
    about them deleted: `purge_person` locks the same counter, so one of the two sees the other.
    """
    table = SnapshotReadCache.__table__
    row = {
        "cache_key": task.cache_key,
        "corpus_id": task.corpus_id,
        "snapshot_id": task.snapshot_id,
        "namespace": task.namespace,
        "etag": task.etag,
        "payload_gzip": task.gzip_bytes,
        "payload_size": task.raw_len,
        "created_at": now_utc(),
    }
    values = select(*(literal(value, table.c[name].type) for name, value in row.items()))
    if task.base_seq is None:
        unchanged = true()
    else:
        current = (
            select(CorpusReadEpoch.base_seq)
            .where(CorpusReadEpoch.corpus_id == task.corpus_id)
            .with_for_update(read=True)
            .scalar_subquery()
        )
        unchanged = func.coalesce(current, 0) == task.base_seq
    insert = dialect_insert(table).from_select(
        list(row), values.where(unchanged), include_defaults=False
    )
    return insert.on_conflict_do_update(
        index_elements=[table.c.cache_key],
        set_={
            name: insert.excluded[name]
            for name in ("payload_gzip", "payload_size", "etag", "created_at")
        },
    )


def _execute_l2_write_task(task: _L2WriteTask) -> None:
    engine = task.engine_ref()
    if engine is None or _is_memory_sqlite_engine(engine):
        return
    is_sqlite = engine.dialect.name == "sqlite"
    try:
        prune_sql = text(
            "DELETE FROM snapshot_read_cache "
            "WHERE corpus_id = :corpus_id "
            "AND cache_key NOT IN ("
            "  SELECT cache_key FROM snapshot_read_cache "
            "  WHERE corpus_id = :corpus_id "
            "  ORDER BY created_at DESC, cache_key DESC "
            "  LIMIT :limit"
            ")"
        )
        write_count = _L2_WRITE_COUNTERS.get(task.corpus_id, 0) + 1
        _L2_WRITE_COUNTERS[task.corpus_id] = write_count
        should_prune = write_count % _L2_PRUNE_EVERY == 0
        with engine.connect() as raw_conn:
            dbapi_conn = raw_conn.connection.dbapi_connection if is_sqlite else None
            if dbapi_conn is not None:
                dbapi_conn.execute("PRAGMA busy_timeout = 200")
            try:
                with raw_conn.begin():
                    if not is_sqlite:
                        raw_conn.exec_driver_sql("SET LOCAL lock_timeout = '500ms'")
                    raw_conn.execute(
                        _l2_insert(task, sqlite_insert if is_sqlite else postgresql_insert)
                    )
                    if should_prune:
                        raw_conn.execute(
                            prune_sql,
                            {
                                "corpus_id": task.corpus_id,
                                "limit": _L2_MAX_ROWS_PER_CORPUS,
                            },
                        )
            finally:
                if dbapi_conn is not None:
                    with contextlib.suppress(Exception):
                        dbapi_conn.execute("PRAGMA busy_timeout = 5000")
    except (SQLAlchemyError, sqlite3.Error, OSError, RuntimeError, zlib.error):
        # L2 persistence is strictly best-effort; never fail reads or kill the worker thread.
        return


def _l2_writer_loop() -> None:
    global _L2_WORKER_STARTED, _L2_WORKER_THREAD
    try:
        while True:
            task = _L2_WRITE_QUEUE.get()
            try:
                if task is _L2_STOP_SENTINEL:
                    return
                assert isinstance(task, _L2WriteTask)
                _execute_l2_write_task(task)
            finally:
                _L2_WRITE_QUEUE.task_done()
    finally:
        # Ensure any unexpected exit (including BaseException such as MemoryError) resets state
        # so the next enqueue automatically spawns a healthy replacement worker thread.
        with _L2_WORKER_LOCK:
            _L2_WORKER_STARTED = False
            _L2_WORKER_THREAD = None


def _ensure_l2_worker_started() -> None:
    global _L2_WORKER_STARTED, _L2_WORKER_THREAD
    with _L2_WORKER_LOCK:
        if _L2_WORKER_STARTED and _L2_WORKER_THREAD is not None and _L2_WORKER_THREAD.is_alive():
            return
        thread = threading.Thread(
            target=_l2_writer_loop,
            name="hetaira-l2-cache-writer",
            daemon=True,
        )
        _L2_WORKER_THREAD = thread
        _L2_WORKER_STARTED = True
        thread.start()


def flush_pending_l2_writes(timeout: float = 5.0) -> bool:
    """Wait until queued background L2 writes finish (used by tests & benchmarks)."""
    deadline = time.monotonic() + max(0.0, timeout)
    with _L2_WRITE_QUEUE.all_tasks_done:
        while _L2_WRITE_QUEUE.unfinished_tasks > 0:
            with _L2_WORKER_LOCK:
                worker_alive = _L2_WORKER_THREAD is not None and _L2_WORKER_THREAD.is_alive()
            if not worker_alive and _L2_WRITE_QUEUE.empty():
                return True
            if not worker_alive:
                _ensure_l2_worker_started()
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            _L2_WRITE_QUEUE.all_tasks_done.wait(timeout=min(remaining, 0.1))
    return True


def shutdown_l2_writer(timeout: float = 2.0) -> None:
    """Drain queued L2 writes and stop the background worker cleanly during app shutdown."""
    flush_pending_l2_writes(timeout=timeout)
    with _L2_WORKER_LOCK:
        thread = _L2_WORKER_THREAD
        alive = thread is not None and thread.is_alive()
    if alive and thread is not None:
        with contextlib.suppress(queue.Full):
            _L2_WRITE_QUEUE.put_nowait(_L2_STOP_SENTINEL)
        thread.join(timeout=timeout)


def _write_l2_entry(spec: CachedJsonSpec, l2_key: str, entry: _CachedBytesEntry) -> None:
    session = spec.l2_session
    if (
        session is None
        or not spec.l2_corpus_id
        or not spec.l2_snapshot_id
        or not spec.l2_namespace
        or not _has_l2_cache_table(session)
    ):
        return
    bind = session.get_bind()
    engine = getattr(bind, "engine", bind)
    if _is_memory_sqlite_engine(engine):
        return
    # First the counter, then the check: a change between the two makes the check fail.
    epochs = read_corpus_epochs(session, spec.l2_corpus_id)
    if spec.verify_commit is not None and not spec.verify_commit():
        return
    gzip_bytes = (
        entry.gzip_bytes
        if entry.gzip_bytes is not None
        else gzip.compress(entry.as_raw_bytes(), compresslevel=5)
    )
    _ensure_l2_worker_started()
    with contextlib.suppress(queue.Full):
        _L2_WRITE_QUEUE.put_nowait(
            _L2WriteTask(
                engine_ref=weakref.ref(engine),
                cache_key=l2_key,
                corpus_id=spec.l2_corpus_id,
                snapshot_id=spec.l2_snapshot_id,
                namespace=spec.l2_namespace,
                etag=spec.etag,
                gzip_bytes=gzip_bytes,
                raw_len=entry.raw_len,
                base_seq=None if epochs is None else epochs.base_seq,
            )
        )


def _release_clean_read_session(session: Session | None) -> None:
    if session is not None and not has_uncommitted_writes(session):
        with contextlib.suppress(Exception):
            session.rollback()


def _resolve_cached_entry(spec: CachedJsonSpec) -> _CachedBytesEntry:
    l2_key = None if spec.bypass_cache else _l2_cache_key(spec)
    from_l2 = False
    active_session = spec.read_session or spec.l2_session

    def _before_wait() -> None:
        # Release our checked-out DB connection back to the pool before blocking on a leader
        # flight, eliminating connection-pool starvation deadlocks under concurrent cold bursts.
        _release_clean_read_session(active_session)

    def _produce() -> _CachedBytesEntry:
        nonlocal from_l2
        from_l2 = False
        if l2_key is not None:
            cached_l2 = _read_l2_cached_entry(spec, l2_key)
            if cached_l2 is not None:
                from_l2 = True
                return cached_l2
        return _build_cached_entry_from_raw(encode_json_bytes(spec.producer()))

    def _verify_and_persist() -> bool:
        return True if spec.verify_commit is None else bool(spec.verify_commit())

    if l2_key is None:
        return READ_MODEL_RESPONSE_CACHE.get_or_compute(
            spec.cache_key,
            _produce,
            bypass=spec.bypass_cache,
            verify_commit=_verify_and_persist,
            before_wait=_before_wait,
        )

    produced_for_l2: list[_CachedBytesEntry] = []

    def _produce_and_capture() -> _CachedBytesEntry:
        entry = _produce()
        if not from_l2:
            produced_for_l2.append(entry)
        return entry

    def _verify_commit_and_write_l2() -> bool:
        ok = _verify_and_persist()
        if ok and produced_for_l2:
            _write_l2_entry(spec, l2_key, produced_for_l2[0])
        return ok

    return READ_MODEL_RESPONSE_CACHE.get_or_compute(
        spec.cache_key,
        _produce_and_capture,
        bypass=spec.bypass_cache,
        verify_commit=_verify_commit_and_write_l2,
        before_wait=_before_wait,
    )


def resolve_cached_json_bytes(spec: CachedJsonSpec) -> bytes:
    return _resolve_cached_entry(spec).as_raw_bytes()


def resolve_cached_json_dict(spec: CachedJsonSpec) -> dict[str, Any]:
    """Resolve a fresh dict copy from the immutable pre-serialized JSON bytes cache."""
    return json.loads(resolve_cached_json_bytes(spec))


def _accepts_gzip(request: Request) -> bool:
    accept_encoding = request.headers.get("accept-encoding", "")
    return "gzip" in accept_encoding.lower()


def serve_conditional_json(request: Request, spec: CachedJsonSpec) -> Response:
    """Negotiate HTTP 304 BEFORE running `spec.producer`, otherwise serve pre-encoded/gzip JSON."""
    if not spec.bypass_cache and _etag_matches(request.headers.get("if-none-match"), spec.etag):
        return Response(
            status_code=304,
            headers={
                "ETag": spec.etag,
                "Cache-Control": spec.cache_control,
                "Vary": "Accept-Encoding",
            },
        )
    entry = _resolve_cached_entry(spec)
    headers = {
        "ETag": spec.etag,
        "Cache-Control": spec.cache_control,
        "Vary": "Accept-Encoding",
    }
    if entry.gzip_bytes is not None and _accepts_gzip(request):
        headers["Content-Encoding"] = "gzip"
        return Response(
            content=entry.gzip_bytes,
            media_type="application/json",
            headers=headers,
        )
    return Response(
        content=entry.as_raw_bytes(),
        media_type="application/json",
        headers=headers,
    )


def serve_conditional_cached[T](
    request: Request,
    response: Response,
    *,
    cache_key: Any,
    etag: str,
    cache_control: str = "private, max-age=0, must-revalidate",
    bypass_cache: bool = False,
    verify_commit: Callable[[], bool] | None = None,
    producer: Callable[[], T],
) -> T | Response:
    """Handle HTTP ETag/304 negotiation backed by the L1 single-flight LRU cache."""
    if not bypass_cache and _etag_matches(request.headers.get("if-none-match"), etag):
        return Response(
            status_code=304,
            headers={
                "ETag": etag,
                "Cache-Control": cache_control,
                "Vary": "Accept-Encoding",
            },
        )

    payload = READ_MODEL_RESPONSE_CACHE.get_or_compute(
        cache_key,
        producer,
        bypass=bypass_cache,
        verify_commit=verify_commit,
    )
    response.headers["ETag"] = etag
    response.headers["Cache-Control"] = cache_control
    response.headers["Vary"] = "Accept-Encoding"
    return payload

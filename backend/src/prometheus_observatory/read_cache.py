"""Bounded thread-safe L1 snapshot read-model cache with single-flight coalescing & HTTP ETag.

Strictly enforces composite corpus/snapshot ownership and zero stale reads by deriving cache
keys and strong ETags from lightweight database-verified epoch signatures (covering snapshot
manifest, participant identities, account links, invalidation events, threads, discourse runs,
and live interpretation placements/revisions/challenges).

No SQLAlchemy ORM instances are ever stored in the cache; only pure frozen dataclasses and
JSON-serializable projection payloads are cached.
"""

from __future__ import annotations

import hashlib
import itertools
import json
import threading
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from weakref import WeakKeyDictionary

from fastapi import Request, Response
from sqlalchemy import and_, case, func, select
from sqlalchemy.orm import Session, aliased

from .database import is_memory_sqlite_engine, next_connection_uid
from .models import (
    AnalysisRun,
    ContinuingThread,
    ContinuingThreadLink,
    Conversation,
    CorpusSnapshot,
    DependencyInvalidation,
    DiscourseRelation,
    InterpretationChallenge,
    InterpretationPlacement,
    InterpretationRevision,
    Participant,
    ParticipantAccountLink,
    ResponseRelation,
    SnapshotMessageRevision,
)

_ENGINE_UID_LOCK = threading.Lock()
_ENGINE_UID_COUNTER = itertools.count(1)
_ENGINE_UIDS: WeakKeyDictionary[Any, int] = WeakKeyDictionary()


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
    ) -> T:
        if bypass:
            return producer()

        with self._lock:
            if key in self._entries:
                self._entries.move_to_end(key)
                self.hits += 1
                return self._entries[key]
            existing_flight = self._inflight.get(key)
            if existing_flight is not None:
                self.coalesced += 1
            else:
                flight = _Flight()
                self._inflight[key] = flight
                self.misses += 1

        if existing_flight is not None:
            existing_flight.event.wait()
            if existing_flight.error is not None or existing_flight.aborted:
                # Re-run independently rather than caching or propagating a stale/failed flight.
                return producer()
            return existing_flight.value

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

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()
            self.hits = 0
            self.misses = 0
            self.coalesced = 0


# Bounded caches: small slot cap for full-snapshot contexts, larger cap for lightweight responses.
SNAPSHOT_CONTEXT_CACHE = SingleFlightLRUCache(maxsize=12)
SNAPSHOT_DISCOURSE_CACHE = SingleFlightLRUCache(maxsize=24)
READ_MODEL_RESPONSE_CACHE = SingleFlightLRUCache(maxsize=256)


def clear_all_read_caches() -> None:
    SNAPSHOT_CONTEXT_CACHE.clear()
    SNAPSHOT_DISCOURSE_CACHE.clear()
    READ_MODEL_RESPONSE_CACHE.clear()


def _hash_tokens(*parts: Any) -> str:
    encoded = json.dumps(parts, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def snapshot_facets_epoch(
    session: Session,
    corpus_id: str,
    snapshot: CorpusSnapshot,
) -> str:
    """DB-verified epoch for archive search facets (snapshot, participants, convs, invs)."""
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

    return _hash_tokens(
        "base-v2",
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
    )


def snapshot_discourse_epoch(session: Session, snapshot_id: str) -> str:
    """Fast DB-verified epoch digest for completed conversation-graph / discourse relations."""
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


@dataclass(frozen=True, slots=True)
class CachedJsonSpec:
    """Descriptor for an epoch-validated JSON read-model projection.

    Separates ETag negotiation from payload computation so conditional GETs with a valid
    `If-None-Match` return `304 Not Modified` without executing `producer()`, while cache hits
    serve immutable pre-encoded UTF-8 JSON bytes with zero serialization overhead and zero
    shared-dict mutation risk.
    """

    cache_key: Any
    etag: str
    bypass_cache: bool
    producer: Callable[[], dict[str, Any]]
    verify_commit: Callable[[], bool] | None = None
    cache_control: str = "private, max-age=0, must-revalidate"


def encode_json_bytes(payload: Any) -> bytes:
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def resolve_cached_json_bytes(spec: CachedJsonSpec) -> bytes:
    return READ_MODEL_RESPONSE_CACHE.get_or_compute(
        spec.cache_key,
        lambda: encode_json_bytes(spec.producer()),
        bypass=spec.bypass_cache,
        verify_commit=spec.verify_commit,
    )


def resolve_cached_json_dict(spec: CachedJsonSpec) -> dict[str, Any]:
    """Resolve a fresh dict copy from the immutable pre-serialized JSON bytes cache."""
    return json.loads(resolve_cached_json_bytes(spec))


def serve_conditional_json(request: Request, spec: CachedJsonSpec) -> Response:
    """Negotiate HTTP 304 BEFORE running `spec.producer`, otherwise serve pre-encoded JSON."""
    if not spec.bypass_cache and _etag_matches(request.headers.get("if-none-match"), spec.etag):
        return Response(
            status_code=304,
            headers={
                "ETag": spec.etag,
                "Cache-Control": spec.cache_control,
                "Vary": "Accept-Encoding",
            },
        )
    json_bytes = resolve_cached_json_bytes(spec)
    return Response(
        content=json_bytes,
        media_type="application/json",
        headers={
            "ETag": spec.etag,
            "Cache-Control": spec.cache_control,
            "Vary": "Accept-Encoding",
        },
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

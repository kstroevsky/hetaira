"""Optional LOCAL_ONLY dense embeddings for Hetaira MCP Observatory.

Provides:
- LocalLoopbackEmbeddingClient: strict literal-loopback HTTP client (127.0.0.1 / [::1],
  follow_redirects=False, trust_env=False) speaking either OpenAI-compatible /v1/embeddings
  (Ollama /v1, llama.cpp, vLLM, TEI) or native Ollama /api/embed.
- SnapshotEmbeddingIndexService: explicit, idempotent, append-only indexer storing
  L2-normalized contextualized turn embeddings in snapshot_turn_embeddings
  (native pgvector on PostgreSQL 18 + float32 BLOB parity on SQLite).
- PersistentLocalDenseScorer: strictly READ-ONLY LocalDenseScorer using native pgvector
  cosine distance (<=>) on PostgreSQL 18 and vectorized float32 dot product on SQLite,
  with composite corpus/snapshot ownership enforced on every query.
"""

from __future__ import annotations

import hashlib
import math
import re
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol
from urllib.parse import urlparse

import httpx
import numpy as np
from sqlalchemy import Float, and_, bindparam, cast, func, literal_column, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..models import (
    Conversation,
    EmbeddingIndexJob,
    Message,
    MessageRevision,
    Participant,
    SnapshotMessageRevision,
    SnapshotTurnEmbedding,
    _PgVectorType,
)
from ..selectors import resolve_corpus_snapshot
from .grounding import as_utc
from .routed_retrieval import (
    _base_scoped_select,
    _in_date_window,
    _row_from_tuple,
    _TurnRow,
    format_contextual_turn_text,
)

CONTEXTUAL_TURN_VERSION = "ctx-turn-v1"
DEFAULT_LOCAL_EMBEDDING_MODEL = "bge-m3"
DEFAULT_LOCAL_EMBEDDING_REVISION = "local"
_PGVECTOR_HALFVEC_INDEXED_DIMS = frozenset({384, 768, 1024})
_DEFAULT_PGVECTOR_HNSW_MIN_ROWS = 2_000
# A live job reports after every batch, and one batch waits at most 120 s for the local model.
STALE_EMBEDDING_JOB_AFTER = timedelta(minutes=5)
JOB_INTERRUPTED = "приложение было остановлено"
_ACTIVE_JOB_STATUSES = ("queued", "running")


class LocalEmbeddingClientProtocol(Protocol):
    model: str
    model_revision: str

    def embed_texts(
        self, texts: Sequence[str], *, batch_size: int = 32
    ) -> list[np.ndarray]: ...


@dataclass(frozen=True, slots=True)
class EmbeddingIndexStats:
    corpus_id: str
    snapshot_id: str
    model: str
    model_revision: str
    context_version: str
    backend: str
    total_turns: int
    indexed_new: int
    already_present: int
    dimensions: int
    elapsed_ms: float

    def as_dict(self) -> dict[str, Any]:
        return {
            "corpus_id": self.corpus_id,
            "snapshot_id": self.snapshot_id,
            "model": self.model,
            "model_revision": self.model_revision,
            "context_version": self.context_version,
            "backend": self.backend,
            "total_turns": self.total_turns,
            "indexed_new": self.indexed_new,
            "already_present": self.already_present,
            "dimensions": self.dimensions,
            "elapsed_ms": self.elapsed_ms,
        }


def _normalize_float32(vec: Sequence[float]) -> np.ndarray:
    arr = np.asarray(vec, dtype=np.float32)
    if arr.ndim != 1 or arr.size == 0:
        raise ValueError("Embedding vector must be a non-empty 1-D float array")
    if not bool(np.all(np.isfinite(arr))):
        raise ValueError("Embedding vector contains NaN or infinite values")
    norm = float(np.linalg.norm(arr))
    if norm > 0.0:
        arr = arr / np.float32(norm)
    return arr


def _encode_blob(arr: np.ndarray) -> bytes:
    return arr.astype("<f4", copy=False).tobytes()


def _decode_blob(blob: bytes, dims: int) -> np.ndarray:
    arr = np.frombuffer(blob, dtype="<f4", count=dims)
    if arr.size != dims:
        raise ValueError("Corrupted embedding_blob length")
    return arr


def _format_pgvector_literal(arr: np.ndarray) -> str:
    return "[" + ",".join(f"{float(x):.8g}" for x in arr.tolist()) + "]"


def embedding_input_prefixes(model: str) -> tuple[str, str]:
    """Return the (query, passage) prefixes that the model was trained with.

    E5 models rank noticeably worse without them; bge-m3 and most others take plain text.
    The instruction-tuned E5 variants use another format, so they are left alone.
    """
    name = model.casefold().rsplit("/", 1)[-1]
    if re.search(r"(^|[-_])e5([-_:]|$)", name) and "instruct" not in name:
        return "query: ", "passage: "
    return "", ""


def _hash_context_text(ctx_text: str) -> str:
    return hashlib.sha256(ctx_text.encode("utf-8")).hexdigest()


def _validate_loopback_http_url(base_url: str) -> tuple[str, str]:
    parsed = urlparse((base_url or "").strip())
    if parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "::1"}:
        raise ValueError(
            "Local embedding URL must use http and literal loopback 127.0.0.1 or [::1]"
        )
    if parsed.username or parsed.password:
        raise ValueError("Credentials are not permitted in local embedding URLs")
    clean = base_url.strip().rstrip("/")
    path_lower = (parsed.path or "").rstrip("/").lower()
    if path_lower.endswith("/api/embed"):
        return clean, "ollama_native"
    if path_lower.endswith("/embeddings"):
        return clean, "openai"
    if path_lower.endswith("/v1"):
        return f"{clean}/embeddings", "openai"
    # Bare loopback Ollama URL like http://127.0.0.1:11434 -> use OpenAI-compatible /v1/embeddings
    # unless caller explicitly pointed at /api
    if path_lower.endswith("/api"):
        return f"{clean}/embed", "ollama_native"
    return f"{clean}/v1/embeddings", "openai"


@dataclass(slots=True)
class LocalLoopbackEmbeddingClient:
    """Strictly LOCAL_ONLY loopback HTTP embedding client (Ollama / OpenAI-compatible)."""

    base_url: str
    model: str = DEFAULT_LOCAL_EMBEDDING_MODEL
    model_revision: str = DEFAULT_LOCAL_EMBEDDING_REVISION
    timeout_seconds: float = 120.0
    _endpoint_url: str = ""
    _wire_format: str = "openai"

    def __post_init__(self) -> None:
        if not self.model or not self.model.strip():
            raise ValueError("Local embedding model name must be non-empty")
        if not self.model_revision or not self.model_revision.strip():
            raise ValueError("Local embedding model_revision must be non-empty")
        endpoint, wire = _validate_loopback_http_url(self.base_url)
        self._endpoint_url = endpoint
        self._wire_format = wire

    def embed_texts(
        self, texts: Sequence[str], *, batch_size: int = 32
    ) -> list[np.ndarray]:
        items = list(texts)
        if not items:
            return []
        step = max(1, min(int(batch_size), 256))
        vectors: list[np.ndarray] = []
        expected_dim: int | None = None

        with httpx.Client(
            timeout=self.timeout_seconds,
            follow_redirects=False,
            trust_env=False,
        ) as client:
            for start in range(0, len(items), step):
                chunk = items[start : start + step]
                response = client.post(
                    self._endpoint_url,
                    headers={"Content-Type": "application/json"},
                    json={"model": self.model, "input": chunk},
                )
                if response.is_redirect:
                    raise PermissionError("Local embedding endpoint redirects are forbidden")
                response.raise_for_status()
                payload = response.json()
                raw_vecs = self._parse_response_vectors(payload, len(chunk))
                for raw_vec in raw_vecs:
                    normed = _normalize_float32(raw_vec)
                    if expected_dim is None:
                        expected_dim = int(normed.size)
                    elif int(normed.size) != expected_dim:
                        raise ValueError(
                            f"Inconsistent embedding dimension: got {normed.size}, "
                            f"expected {expected_dim}"
                        )
                    vectors.append(normed)
        return vectors

    def _parse_response_vectors(
        self, payload: Any, expected_count: int
    ) -> list[Sequence[float]]:
        if not isinstance(payload, dict):
            raise ValueError("Local embedding endpoint returned non-object JSON payload")
        if self._wire_format == "ollama_native" or (
            "embeddings" in payload and "data" not in payload
        ):
            embs = payload.get("embeddings")
            if not isinstance(embs, list) or len(embs) != expected_count:
                raise ValueError("Ollama /api/embed response count mismatch")
            if any(not isinstance(v, list) for v in embs):
                raise ValueError("Ollama /api/embed returned non-list vector")
            return embs

        data = payload.get("data")
        if not isinstance(data, list) or len(data) != expected_count:
            raise ValueError("OpenAI-compatible /embeddings response count mismatch")
        rows = sorted(data, key=lambda row: int(row.get("index", 0)))
        embs = [row.get("embedding") for row in rows]
        if any(not isinstance(v, list) for v in embs):
            raise ValueError("OpenAI-compatible /embeddings returned non-list vector")
        return embs


class SnapshotEmbeddingIndexService:
    """Explicit, append-only contextual turn indexer (PG18 pgvector + SQLite float32)."""

    def __init__(
        self,
        session: Session,
        client: LocalEmbeddingClientProtocol,
        *,
        context_version: str = CONTEXTUAL_TURN_VERSION,
    ) -> None:
        self.session = session
        self.client = client
        self.context_version = context_version

    def _is_postgres(self) -> bool:
        return self.session.bind is not None and self.session.bind.dialect.name == "postgresql"

    def coverage_stats(
        self, corpus_id: str, snapshot_id: str | None = None
    ) -> dict[str, Any]:
        """Read-only coverage check of persisted contextual turn embeddings for one snapshot."""
        corpus, snapshot = resolve_corpus_snapshot(self.session, corpus_id, snapshot_id)
        total_turns = (
            self.session.scalar(
                select(func.count(SnapshotMessageRevision.message_id))
                .join(Message, Message.id == SnapshotMessageRevision.message_id)
                .join(Conversation, Conversation.id == Message.conversation_id)
                .where(
                    SnapshotMessageRevision.snapshot_id == snapshot.id,
                    Conversation.corpus_id == corpus.id,
                    Message.message_type == "message",
                )
            )
            or 0
        )
        indexed_turns = (
            self.session.scalar(
                select(func.count(SnapshotTurnEmbedding.id))
                .join(
                    SnapshotMessageRevision,
                    and_(
                        SnapshotMessageRevision.snapshot_id == SnapshotTurnEmbedding.snapshot_id,
                        SnapshotMessageRevision.message_id == SnapshotTurnEmbedding.message_id,
                        SnapshotMessageRevision.revision_id == SnapshotTurnEmbedding.revision_id,
                    ),
                )
                .join(Message, Message.id == SnapshotMessageRevision.message_id)
                .join(Conversation, Conversation.id == Message.conversation_id)
                .where(
                    SnapshotTurnEmbedding.corpus_id == corpus.id,
                    SnapshotTurnEmbedding.snapshot_id == snapshot.id,
                    Conversation.corpus_id == corpus.id,
                    Message.message_type == "message",
                    SnapshotTurnEmbedding.model == self.client.model,
                    SnapshotTurnEmbedding.model_revision == self.client.model_revision,
                    SnapshotTurnEmbedding.context_version == self.context_version,
                )
            )
            or 0
        )
        return {
            "corpus_id": corpus.id,
            "snapshot_id": snapshot.id,
            "model": self.client.model,
            "model_revision": self.client.model_revision,
            "context_version": self.context_version,
            "backend": "pgvector" if self._is_postgres() else "sqlite_float32",
            "indexed_turns": int(indexed_turns),
            "total_turns": int(total_turns),
            "complete": int(total_turns) == 0 or int(indexed_turns) >= int(total_turns),
        }

    def index_snapshot(
        self,
        corpus_id: str,
        snapshot_id: str | None = None,
        *,
        batch_size: int = 32,
        commit_per_batch: bool = True,
        on_batch_progress: Callable[[int, int, int, str | None], None] | None = None,
    ) -> EmbeddingIndexStats:
        """Index all missing contextual turns for one immutable snapshot (resumable/idempotent)."""
        t0 = time.perf_counter()
        corpus, snapshot = resolve_corpus_snapshot(self.session, corpus_id, snapshot_id)
        is_pg = self._is_postgres()

        stmt = _base_scoped_select(corpus.id, snapshot.id).order_by(
            Message.sent_at.asc(), Message.id.asc()
        )
        rows: list[_TurnRow] = [
            _row_from_tuple(raw)
            for raw in self.session.execute(
                stmt.execution_options(stream_results=True, yield_per=2000)
            )
        ]

        by_id = {r.message_id: r for r in rows}
        by_conv_ext = {
            (r.conversation_id, r.external_id): r.message_id
            for r in rows
            if r.external_id
        }

        existing_rows = self.session.execute(
            select(
                SnapshotTurnEmbedding.message_id,
                SnapshotTurnEmbedding.revision_id,
                SnapshotTurnEmbedding.dimensions,
            ).where(
                SnapshotTurnEmbedding.corpus_id == corpus.id,
                SnapshotTurnEmbedding.snapshot_id == snapshot.id,
                SnapshotTurnEmbedding.model == self.client.model,
                SnapshotTurnEmbedding.model_revision == self.client.model_revision,
                SnapshotTurnEmbedding.context_version == self.context_version,
            )
        ).all()
        existing_keys = {(mid, rev_id) for mid, rev_id, _ in existing_rows}
        dims = int(existing_rows[0][2]) if existing_rows else 0
        already_present = len(existing_keys)

        pending: list[tuple[_TurnRow, str, str]] = []
        for r in rows:
            if (r.message_id, r.revision_id) in existing_keys:
                continue
            parent_id = (
                by_conv_ext.get((r.conversation_id, r.reply_to_external_id))
                if r.reply_to_external_id
                else None
            )
            p_row = by_id.get(parent_id) if parent_id and parent_id != r.message_id else None
            ctx_text = format_contextual_turn_text(
                conversation_title=r.conversation_title,
                sent_at=r.sent_at,
                sender_name=r.sender_name,
                text=r.text,
                parent_sender_name=p_row.sender_name if p_row is not None else None,
                parent_text=p_row.text if p_row is not None else None,
            )
            pending.append((r, ctx_text, _hash_context_text(ctx_text)))

        if on_batch_progress is not None:
            on_batch_progress(already_present, len(rows), 0, None)

        step = max(1, min(int(batch_size), 256))
        passage_prefix = embedding_input_prefixes(self.client.model)[1]
        indexed_new = 0
        last_msg_id: str | None = None
        for start in range(0, len(pending), step):
            chunk = pending[start : start + step]
            vecs = self.client.embed_texts(
                [passage_prefix + c[1] for c in chunk], batch_size=step
            )
            if len(vecs) != len(chunk):
                raise RuntimeError("Local embedding client returned mismatched batch length")
            for (row, _ctx_text, ctx_hash), vec in zip(chunk, vecs, strict=True):
                if dims == 0:
                    dims = int(vec.size)
                elif int(vec.size) != dims:
                    raise ValueError(
                        f"Embedding dimension mismatch within snapshot: "
                        f"got {vec.size}, expected {dims}"
                    )
                self.session.add(
                    SnapshotTurnEmbedding(
                        corpus_id=corpus.id,
                        snapshot_id=snapshot.id,
                        message_id=row.message_id,
                        revision_id=row.revision_id,
                        model=self.client.model,
                        model_revision=self.client.model_revision,
                        context_version=self.context_version,
                        context_hash=ctx_hash,
                        dimensions=int(vec.size),
                        embedding_blob=_encode_blob(vec),
                        embedding_vec=_format_pgvector_literal(vec) if is_pg else None,
                    )
                )
                indexed_new += 1
                last_msg_id = row.message_id
            self.session.flush()
            if commit_per_batch:
                self.session.commit()
            if on_batch_progress is not None:
                on_batch_progress(
                    already_present + indexed_new, len(rows), indexed_new, last_msg_id
                )
        if indexed_new > 0 and not commit_per_batch:
            self.session.commit()

        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        return EmbeddingIndexStats(
            corpus_id=corpus.id,
            snapshot_id=snapshot.id,
            model=self.client.model,
            model_revision=self.client.model_revision,
            context_version=self.context_version,
            backend="pgvector" if is_pg else "sqlite_float32",
            total_turns=len(rows),
            indexed_new=indexed_new,
            already_present=len(rows) - indexed_new,
            dimensions=dims,
            elapsed_ms=elapsed_ms,
        )


class PersistentLocalDenseScorer:
    """Strictly READ-ONLY dense scorer backed by PG18 pgvector / SQLite float32 BLOBs."""

    def __init__(
        self,
        client: LocalEmbeddingClientProtocol,
        *,
        context_version: str = CONTEXTUAL_TURN_VERSION,
        query_cache_size: int = 64,
        doc_cache_size: int = 2,
        hnsw_min_rows: int = _DEFAULT_PGVECTOR_HNSW_MIN_ROWS,
        hnsw_max_scan_tuples: int = 40_000,
    ) -> None:
        self.client = client
        self.model = client.model
        self.model_revision = client.model_revision
        self.context_version = context_version
        self._query_prefix, self._passage_prefix = embedding_input_prefixes(client.model)
        self._query_cache_size = max(0, int(query_cache_size))
        self._doc_cache_size = max(0, int(doc_cache_size))
        self.hnsw_min_rows = max(1, int(hnsw_min_rows))
        self.hnsw_max_scan_tuples = max(1_000, int(hnsw_max_scan_tuples))
        self._query_cache: OrderedDict[str, np.ndarray] = OrderedDict()
        self._doc_cache: OrderedDict[tuple[str, ...], np.ndarray] = OrderedDict()

    def _embed_query(self, query: str) -> np.ndarray:
        cached = self._query_cache.get(query)
        if cached is not None:
            self._query_cache.move_to_end(query)
            return cached
        vecs = self.client.embed_texts([self._query_prefix + query], batch_size=1)
        if len(vecs) != 1:
            raise RuntimeError("Expected exactly one query embedding vector")
        vec = vecs[0]
        if self._query_cache_size > 0:
            self._query_cache[query] = vec
            self._query_cache.move_to_end(query)
            while len(self._query_cache) > self._query_cache_size:
                self._query_cache.popitem(last=False)
        return vec

    def score_documents(self, query: str, documents: list[str]) -> list[float]:
        """Read-only in-memory fallback when snapshot_turn_embeddings is not yet populated."""
        if not documents:
            return []
        doc_key = tuple(documents)
        doc_mat = self._doc_cache.get(doc_key)
        if doc_mat is not None:
            self._doc_cache.move_to_end(doc_key)
        else:
            vecs = self.client.embed_texts(
                [self._passage_prefix + doc for doc in documents], batch_size=32
            )
            if len(vecs) != len(documents):
                raise RuntimeError("Embedding client returned mismatched document count")
            doc_mat = np.vstack(vecs).astype(np.float32, copy=False)
            if self._doc_cache_size > 0:
                self._doc_cache[doc_key] = doc_mat
                self._doc_cache.move_to_end(doc_key)
                while len(self._doc_cache) > self._doc_cache_size:
                    self._doc_cache.popitem(last=False)
        q_vec = self._embed_query(query)
        if doc_mat.shape[1] != q_vec.size:
            raise ValueError("Query and document embedding dimensions do not match")
        sims = doc_mat @ q_vec
        return [float(s) for s in sims]

    def score_snapshot(
        self,
        session: Session,
        corpus_id: str,
        snapshot_id: str,
        query: str,
        *,
        participant_id: str | None = None,
        conversation_id: str | None = None,
        date_from: datetime | None = None,
        date_to_exclusive: datetime | None = None,
        top_k: int = 40,
    ) -> tuple[dict[str, int], list[_TurnRow], dict[str, Any]] | None:
        """Strictly READ-ONLY snapshot-wide dense retrieval (PG18 pgvector / SQLite float32).

        Returns None when zero persisted vectors exist for (corpus_id, snapshot_id, model,
        model_revision, context_version), allowing RoutedRetrievalEngine to fall back cleanly
        to read-only in-memory score_documents without writing to the database.
        """
        persisted_count = (
            session.scalar(
                select(func.count(SnapshotTurnEmbedding.id)).where(
                    SnapshotTurnEmbedding.corpus_id == corpus_id,
                    SnapshotTurnEmbedding.snapshot_id == snapshot_id,
                    SnapshotTurnEmbedding.model == self.model,
                    SnapshotTurnEmbedding.model_revision == self.model_revision,
                    SnapshotTurnEmbedding.context_version == self.context_version,
                )
            )
            or 0
        )
        if persisted_count == 0:
            return None

        total_snapshot_turns = (
            session.scalar(
                select(func.count(SnapshotMessageRevision.message_id))
                .join(Message, Message.id == SnapshotMessageRevision.message_id)
                .join(Conversation, Conversation.id == Message.conversation_id)
                .where(
                    SnapshotMessageRevision.snapshot_id == snapshot_id,
                    Conversation.corpus_id == corpus_id,
                    Message.message_type == "message",
                )
            )
            or 0
        )
        coverage_ratio = round(
            min(1.0, float(persisted_count) / max(int(total_snapshot_turns), 1)), 4
        )
        partial_index = bool(
            int(total_snapshot_turns) > 0 and int(persisted_count) < int(total_snapshot_turns)
        )

        q_vec = self._embed_query(query)
        q_dim = int(q_vec.size)
        df_utc = as_utc(date_from)
        dt_utc = as_utc(date_to_exclusive)
        is_pg = session.bind is not None and session.bind.dialect.name == "postgresql"

        if is_pg:
            use_halfvec_hnsw = (
                q_dim in _PGVECTOR_HALFVEC_INDEXED_DIMS
                and int(persisted_count) >= self.hnsw_min_rows
            )
            q_literal = _format_pgvector_literal(q_vec)
            if use_halfvec_hnsw:
                # Enable pgvector 0.8+/1.0 iterative scan locally so metadata-filtered HNSW
                # queries (corpus_id, snapshot_id, participant_id, date window) never under-return!
                session.execute(text("SET LOCAL hnsw.iterative_scan = relaxed_order"))
                session.execute(
                    text(f"SET LOCAL hnsw.max_scan_tuples = {int(self.hnsw_max_scan_tuples)}")
                )
                lhs_expr = literal_column(
                    f"(snapshot_turn_embeddings.embedding_vec::halfvec({q_dim}))"
                )
                rhs_expr = text(f"CAST(:qvec AS halfvec({q_dim}))").bindparams(
                    bindparam("qvec", value=q_literal)
                )
                dist_expr = lhs_expr.op("<=>", return_type=Float())(rhs_expr)
                pg_backend_name = f"pgvector_halfvec_hnsw_{q_dim}"
            else:
                q_param = cast(
                    bindparam("qvec", value=q_literal),
                    _PgVectorType(),
                )
                dist_expr = SnapshotTurnEmbedding.embedding_vec.op(
                    "<=>", return_type=Float()
                )(q_param)
                pg_backend_name = "pgvector"
            stmt = (
                select(
                    Message.id,
                    MessageRevision.id,
                    Message.conversation_id,
                    Conversation.title,
                    Message.external_id,
                    Message.reply_to_external_id,
                    Message.sender_id,
                    Participant.display_name,
                    Message.message_type,
                    Message.sent_at,
                    MessageRevision.text,
                    MessageRevision.text_hash,
                    dist_expr.label("cosine_dist"),
                )
                .select_from(SnapshotTurnEmbedding)
                .join(
                    SnapshotMessageRevision,
                    and_(
                        SnapshotMessageRevision.snapshot_id == SnapshotTurnEmbedding.snapshot_id,
                        SnapshotMessageRevision.message_id == SnapshotTurnEmbedding.message_id,
                        SnapshotMessageRevision.revision_id == SnapshotTurnEmbedding.revision_id,
                    ),
                )
                .join(Message, Message.id == SnapshotMessageRevision.message_id)
                .join(Conversation, Conversation.id == Message.conversation_id)
                .join(
                    MessageRevision,
                    and_(
                        MessageRevision.id == SnapshotMessageRevision.revision_id,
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
                    SnapshotTurnEmbedding.corpus_id == corpus_id,
                    SnapshotTurnEmbedding.snapshot_id == snapshot_id,
                    SnapshotTurnEmbedding.model == self.model,
                    SnapshotTurnEmbedding.model_revision == self.model_revision,
                    SnapshotTurnEmbedding.context_version == self.context_version,
                    SnapshotTurnEmbedding.dimensions == q_dim,
                    SnapshotTurnEmbedding.embedding_vec.is_not(None),
                    Conversation.corpus_id == corpus_id,
                    Message.message_type == "message",
                )
            )
            if participant_id is not None:
                stmt = stmt.where(Message.sender_id == participant_id)
            if conversation_id is not None:
                stmt = stmt.where(Message.conversation_id == conversation_id)
            if df_utc is not None:
                stmt = stmt.where(Message.sent_at >= df_utc)
            if dt_utc is not None:
                stmt = stmt.where(Message.sent_at < dt_utc)

            stmt = stmt.order_by(dist_expr.asc(), Message.sent_at.asc(), Message.id.asc()).limit(
                max(1, int(top_k))
            )
            pg_rows = session.execute(stmt).all()
            ranks: dict[str, int] = {}
            raw_scores: dict[str, float] = {}
            turn_rows: list[_TurnRow] = []
            for raw in pg_rows:
                sim = 1.0 - float(raw[12])
                if not math.isfinite(sim) or sim <= 0.0:
                    continue
                trow = _row_from_tuple(raw[:12])
                ranks[trow.message_id] = len(ranks) + 1
                raw_scores[trow.message_id] = sim
                turn_rows.append(trow)
            return (
                ranks,
                turn_rows,
                {
                    "dense_index_mode": "persisted",
                    "dense_backend": pg_backend_name,
                    "persisted_vectors": int(persisted_count),
                    "total_snapshot_turns": int(total_snapshot_turns),
                    "coverage_ratio": coverage_ratio,
                    "partial_index": partial_index,
                    "dimensions": q_dim,
                    "raw_scores": raw_scores,
                },
            )

        # SQLite (or non-PG) exact parity path using L2-normalized float32 BLOBs
        stmt = (
            select(
                Message.id,
                MessageRevision.id,
                Message.conversation_id,
                Conversation.title,
                Message.external_id,
                Message.reply_to_external_id,
                Message.sender_id,
                Participant.display_name,
                Message.message_type,
                Message.sent_at,
                MessageRevision.text,
                MessageRevision.text_hash,
                SnapshotTurnEmbedding.embedding_blob,
            )
            .select_from(SnapshotTurnEmbedding)
            .join(
                SnapshotMessageRevision,
                and_(
                    SnapshotMessageRevision.snapshot_id == SnapshotTurnEmbedding.snapshot_id,
                    SnapshotMessageRevision.message_id == SnapshotTurnEmbedding.message_id,
                    SnapshotMessageRevision.revision_id == SnapshotTurnEmbedding.revision_id,
                ),
            )
            .join(Message, Message.id == SnapshotMessageRevision.message_id)
            .join(Conversation, Conversation.id == Message.conversation_id)
            .join(
                MessageRevision,
                and_(
                    MessageRevision.id == SnapshotMessageRevision.revision_id,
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
                SnapshotTurnEmbedding.corpus_id == corpus_id,
                SnapshotTurnEmbedding.snapshot_id == snapshot_id,
                SnapshotTurnEmbedding.model == self.model,
                SnapshotTurnEmbedding.model_revision == self.model_revision,
                SnapshotTurnEmbedding.context_version == self.context_version,
                SnapshotTurnEmbedding.dimensions == q_dim,
                Conversation.corpus_id == corpus_id,
                Message.message_type == "message",
            )
        )
        if participant_id is not None:
            stmt = stmt.where(Message.sender_id == participant_id)
        if conversation_id is not None:
            stmt = stmt.where(Message.conversation_id == conversation_id)

        candidates: list[tuple[float, _TurnRow]] = []
        for raw in session.execute(stmt.execution_options(stream_results=True, yield_per=2000)):
            sent_utc = as_utc(raw[9])
            assert sent_utc is not None
            if not _in_date_window(sent_utc, df_utc, dt_utc):
                continue
            vec = _decode_blob(raw[12], q_dim)
            sim = float(np.dot(vec, q_vec))
            if not math.isfinite(sim) or sim <= 0.0:
                continue
            candidates.append((sim, _row_from_tuple(raw[:12])))

        candidates.sort(key=lambda item: (-item[0], item[1].sent_at, item[1].message_id))
        top_slice = candidates[: max(1, int(top_k))]
        ranks = {row.message_id: rank for rank, (_sim, row) in enumerate(top_slice, start=1)}
        raw_scores = {row.message_id: sim for sim, row in top_slice}
        turn_rows = [row for _sim, row in top_slice]
        return (
            ranks,
            turn_rows,
            {
                "dense_index_mode": "persisted",
                "dense_backend": "sqlite_float32",
                "persisted_vectors": int(persisted_count),
                "total_snapshot_turns": int(total_snapshot_turns),
                "coverage_ratio": coverage_ratio,
                "partial_index": partial_index,
                "dimensions": q_dim,
                "raw_scores": raw_scores,
            },
        )


class EmbeddingJobConflictError(RuntimeError):
    """Raised when a matching embedding indexing job is already queued or running."""


class _EmbeddingJobStopped(RuntimeError):
    """Raised inside a worker when the application stops or the job was given up."""


def describe_local_model_error(exc: Exception) -> str:
    """Explain a failure without quoting it: database errors carry message text."""
    if isinstance(exc, _EmbeddingJobStopped):
        return JOB_INTERRUPTED
    if isinstance(exc, httpx.TimeoutException):
        return "локальная модель не ответила вовремя"
    if isinstance(exc, httpx.HTTPStatusError):
        return f"локальная модель ответила ошибкой {exc.response.status_code}"
    if isinstance(exc, httpx.HTTPError):
        return "локальная модель недоступна"
    if isinstance(exc, PermissionError):
        return "локальная модель перенаправляет на другой адрес, это запрещено"
    return f"внутренняя ошибка ({type(exc).__name__})"


_WORKERS_LOCK = threading.Lock()
_WORKERS: dict[threading.Thread, threading.Event] = {}


def stop_embedding_jobs(timeout: float) -> bool:
    """Ask background jobs to stop after the current batch; finished batches are kept."""
    with _WORKERS_LOCK:
        workers = dict(_WORKERS)
    for stop in workers.values():
        stop.set()
    deadline = time.monotonic() + timeout
    for thread in workers:
        thread.join(max(0.0, deadline - time.monotonic()))
    return not any(thread.is_alive() for thread in workers)


def _is_abandoned(job: EmbeddingIndexJob, now: datetime | None = None) -> bool:
    """True for an active job that has been silent longer than any live job can be."""
    if job.status not in _ACTIVE_JOB_STATUSES:
        return False
    last_sign = as_utc(job.updated_at)
    assert last_sign is not None
    return (now or datetime.now(UTC)) - last_sign > STALE_EMBEDDING_JOB_AFTER


def serialize_embedding_job(job: EmbeddingIndexJob) -> dict[str, Any]:
    abandoned = _is_abandoned(job)
    return {
        "id": job.id,
        "corpus_id": job.corpus_id,
        "snapshot_id": job.snapshot_id,
        "model": job.model,
        "model_revision": job.model_revision,
        "context_version": job.context_version,
        "status": "failed" if abandoned else job.status,
        "backend": job.backend,
        "total_turns": int(job.total_turns),
        "processed_turns": int(job.processed_turns),
        "indexed_new": int(job.indexed_new),
        "already_present": int(job.already_present),
        "dimensions": int(job.dimensions),
        "last_message_id": job.last_message_id,
        "error": JOB_INTERRUPTED if abandoned else job.error,
        "created_at": as_utc(job.created_at).isoformat() if job.created_at else None,
        "updated_at": as_utc(job.updated_at).isoformat() if job.updated_at else None,
        "completed_at": as_utc(job.completed_at).isoformat() if job.completed_at else None,
    }


class EmbeddingJobService:
    """Resumable synchronous or background job runner for SnapshotEmbeddingIndexService."""

    def __init__(
        self,
        session: Session,
        client: LocalEmbeddingClientProtocol,
        *,
        context_version: str = CONTEXTUAL_TURN_VERSION,
    ) -> None:
        self.session = session
        self.client = client
        self.context_version = context_version

    def _backend_label(self) -> str:
        is_pg = self.session.bind is not None and self.session.bind.dialect.name == "postgresql"
        return "pgvector" if is_pg else "sqlite_float32"

    def latest_job(
        self, corpus_id: str, snapshot_id: str
    ) -> EmbeddingIndexJob | None:
        return self.session.scalar(
            select(EmbeddingIndexJob)
            .where(
                EmbeddingIndexJob.corpus_id == corpus_id,
                EmbeddingIndexJob.snapshot_id == snapshot_id,
                EmbeddingIndexJob.model == self.client.model,
                EmbeddingIndexJob.model_revision == self.client.model_revision,
                EmbeddingIndexJob.context_version == self.context_version,
            )
            .order_by(EmbeddingIndexJob.created_at.desc(), EmbeddingIndexJob.id.desc())
            .limit(1)
        )

    def get_job(self, corpus_id: str, job_id: str) -> EmbeddingIndexJob:
        job = self.session.scalar(
            select(EmbeddingIndexJob).where(
                EmbeddingIndexJob.id == job_id,
                EmbeddingIndexJob.corpus_id == corpus_id,
            )
        )
        if job is None:
            raise LookupError("embedding index job not found in corpus")
        return job

    def start_job(
        self,
        corpus_id: str,
        *,
        snapshot_id: str | None = None,
        batch_size: int = 32,
        sync: bool = False,
    ) -> EmbeddingIndexJob:
        corpus, snapshot = resolve_corpus_snapshot(self.session, corpus_id, snapshot_id)
        active = self.session.scalar(
            select(EmbeddingIndexJob)
            .where(
                EmbeddingIndexJob.corpus_id == corpus.id,
                EmbeddingIndexJob.snapshot_id == snapshot.id,
                EmbeddingIndexJob.model == self.client.model,
                EmbeddingIndexJob.model_revision == self.client.model_revision,
                EmbeddingIndexJob.context_version == self.context_version,
                EmbeddingIndexJob.status.in_(_ACTIVE_JOB_STATUSES),
            )
            .limit(1)
        )
        now = datetime.now(UTC)
        if active is not None:
            if not _is_abandoned(active, now):
                raise EmbeddingJobConflictError(
                    f"Индексация эмбеддингов для снимка уже выполняется (job {active.id[:8]})."
                )
            active.status = "failed"
            active.error = JOB_INTERRUPTED
            active.completed_at = now
            self.session.flush()

        job = EmbeddingIndexJob(
            corpus_id=corpus.id,
            snapshot_id=snapshot.id,
            model=self.client.model,
            model_revision=self.client.model_revision,
            context_version=self.context_version,
            status="running" if sync else "queued",
            backend=self._backend_label(),
            created_at=now,
            updated_at=now,
        )
        self.session.add(job)
        try:
            self.session.commit()
        except IntegrityError as error:
            # uq_emb_job_active: another request started the same job a moment earlier.
            self.session.rollback()
            raise EmbeddingJobConflictError(
                "Индексация эмбеддингов для снимка уже выполняется."
            ) from error

        if sync:
            self._execute_job_in_session(self.session, job.id, batch_size=batch_size)
            self.session.refresh(job)
            return job

        bind = self.session.get_bind()
        job_id = job.id
        client = self.client
        ctx_ver = self.context_version
        stop = threading.Event()

        def _bg_worker() -> None:
            try:
                with Session(bind, expire_on_commit=False) as bg_session:
                    svc = EmbeddingJobService(bg_session, client, context_version=ctx_ver)
                    svc._execute_job_in_session(
                        bg_session, job_id, batch_size=batch_size, stop=stop
                    )
            finally:
                with _WORKERS_LOCK:
                    _WORKERS.pop(threading.current_thread(), None)

        thread = threading.Thread(
            target=_bg_worker,
            name=f"hetaira-emb-job-{job.id[:8]}",
            daemon=True,
        )
        with _WORKERS_LOCK:
            _WORKERS[thread] = stop
        try:
            thread.start()
        except RuntimeError:
            with _WORKERS_LOCK:
                _WORKERS.pop(thread, None)
            job.status = "failed"
            job.error = "не удалось запустить фоновую задачу"
            job.completed_at = datetime.now(UTC)
            self.session.commit()
        return job

    def _execute_job_in_session(
        self,
        session: Session,
        job_id: str,
        *,
        batch_size: int = 32,
        stop: threading.Event | None = None,
    ) -> None:
        job = session.get(EmbeddingIndexJob, job_id)
        if job is None:
            return
        job.status = "running"
        job.updated_at = datetime.now(UTC)
        session.commit()

        def _on_progress(
            processed: int, total: int, indexed_new: int, last_msg_id: str | None
        ) -> None:
            live = session.get(EmbeddingIndexJob, job_id, populate_existing=True)
            # Gone with its corpus, or given up as abandoned while the computer slept.
            if live is None or live.status != "running":
                raise _EmbeddingJobStopped
            live.total_turns = total
            live.processed_turns = processed
            live.indexed_new = indexed_new
            live.already_present = max(0, processed - indexed_new)
            if last_msg_id is not None:
                live.last_message_id = last_msg_id
            live.updated_at = datetime.now(UTC)
            session.commit()
            if stop is not None and stop.is_set():
                raise _EmbeddingJobStopped

        try:
            indexer = SnapshotEmbeddingIndexService(
                session, self.client, context_version=self.context_version
            )
            stats = indexer.index_snapshot(
                job.corpus_id,
                snapshot_id=job.snapshot_id,
                batch_size=batch_size,
                commit_per_batch=True,
                on_batch_progress=_on_progress,
            )
            done = session.get(EmbeddingIndexJob, job_id)
            if done is not None:
                done.status = "completed"
                done.backend = stats.backend
                done.total_turns = stats.total_turns
                done.processed_turns = stats.total_turns
                done.indexed_new = stats.indexed_new
                done.already_present = stats.already_present
                done.dimensions = stats.dimensions
                done.error = None
                now_done = datetime.now(UTC)
                done.updated_at = now_done
                done.completed_at = now_done
                session.commit()
        except Exception as exc:
            session.rollback()
            failed = session.get(EmbeddingIndexJob, job_id, populate_existing=True)
            if failed is not None and failed.status == "running":
                failed.status = "failed"
                failed.error = describe_local_model_error(exc)
                now_fail = datetime.now(UTC)
                failed.updated_at = now_fail
                failed.completed_at = now_fail
                session.commit()

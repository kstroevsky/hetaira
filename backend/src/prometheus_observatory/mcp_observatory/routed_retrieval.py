"""4-Channel Routed Retrieval Engine + igraph Bi-Temporal PPR + Temporal Evidence Forests.

Channels (all strictly READ-ONLY, LOCAL_ONLY, immutable-snapshot-pinned, SQLite + PG18 parity):
  1. Exact & Morphological Lexical (pure SELECT SQL — zero writes to retrieval_traces,
     no session.commit(), full-snapshot scan with PG18 Russian FTS + exact NFC е/ё spans).
  2. Contextualized Turn + Episode Russian Semantic (deterministically prepends
     [Conversation | Date | Speaker -> ReplyTo] before pymorphy3 TF-IDF/LSA scoring,
     with clean pluggable seams for local EmbeddingAdapter / CrossEncoderReranker).
  3. Bi-Temporal igraph Personalized PageRank (HippoRAG 2 + post-graph-rag) over
     Message <-> Reply <-> Episode <-> ResolvedParticipant <-> ContentLemma <-> Thread,
     producing chronologically grounded Temporal Evidence Forests.
  4. Deterministic Quantitative Rollups (delegated in tools.py to Portrait/Atlas services).

Fusion uses Reciprocal Rank Fusion (k=60) + diversity capping + mandatory counterexample slot.
"""

from __future__ import annotations

import math
import re
import unicodedata
from collections import ChainMap, Counter, OrderedDict, defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Generic, Protocol, TypeVar

import igraph as ig
import numpy as np
from sklearn.decomposition import TruncatedSVD
from sklearn.feature_extraction.text import TfidfVectorizer
from sqlalchemy import and_, func, literal_column, or_, select, text
from sqlalchemy.orm import Session

from ..archive_search import (
    TOKEN_PATTERN,
    ArchiveSearchMatchSpan,
    _normalized_token,
    find_literal_match_spans,
)
from ..local_semantic import RUSSIAN_STOPWORDS, _lemmatize_text
from ..models import (
    ContinuingThread,
    ContinuingThreadMembership,
    Conversation,
    Message,
    MessageRevision,
    Participant,
    SnapshotMessageRevision,
)
from ..selectors import resolve_corpus_snapshot
from .grounding import _get_morph, as_utc

_MAX_INDEX_ROWS = 15_000
_EPISODE_GAP_SECONDS = 4 * 3600
_RRF_K = 60
_DEFAULT_TURN_CACHE_SIZE = 8
_DEFAULT_INDEX_CACHE_SIZE = 16

_K = TypeVar("_K")
_V = TypeVar("_V")


class _LRUCache(Generic[_K, _V]):
    """Small bounded in-memory LRU cache with hit/miss counters (instance-scoped)."""

    def __init__(self, maxsize: int) -> None:
        self._maxsize = max(0, int(maxsize))
        self._data: OrderedDict[_K, _V] = OrderedDict()
        self.hits = 0
        self.misses = 0

    def get(self, key: _K) -> _V | None:
        if self._maxsize <= 0:
            self.misses += 1
            return None
        val = self._data.get(key)
        if val is None:
            self.misses += 1
            return None
        self._data.move_to_end(key)
        self.hits += 1
        return val

    def put(self, key: _K, value: _V) -> None:
        if self._maxsize <= 0:
            return
        self._data[key] = value
        self._data.move_to_end(key)
        while len(self._data) > self._maxsize:
            self._data.popitem(last=False)

    def clear(self) -> None:
        self._data.clear()
        self.hits = 0
        self.misses = 0

    def stats(self) -> dict[str, int]:
        return {
            "entries": len(self._data),
            "hits": self.hits,
            "misses": self.misses,
        }


@dataclass(frozen=True, slots=True)
class _SnapshotTurnIndex:
    """Immutable snapshot-scoped turns, episodes, contextual docs, and pymorphy3 lemmas."""

    rows: tuple[_TurnRow, ...]
    truncated: bool
    total_eligible: int
    by_id: dict[str, _TurnRow]
    by_conv_ext: dict[tuple[str, str], str]
    allowed_msg_rev: dict[str, str]
    parent_by_msg: dict[str, str]
    unresolved_reply_children: dict[tuple[str, str], tuple[str, ...]]
    ep_by_msg: dict[str, str]
    earliest_conv_ep: dict[str, tuple[datetime, str]]
    contextual_docs: dict[str, str]
    turn_lemmas: dict[str, tuple[str, ...]]
    lemma_df: Counter[str]


@dataclass(frozen=True, slots=True)
class _SemanticMatrixIndex:
    """Cached word/char TF-IDF matrices and TruncatedSVD projection for a snapshot slice."""

    eligible_rows: tuple[_TurnRow, ...]
    non_empty_idx: tuple[int, ...]
    word_vec: TfidfVectorizer
    char_vec: TfidfVectorizer
    word_mat: Any
    char_mat: Any
    svd: TruncatedSVD | None
    doc_lsa: np.ndarray | None
    doc_norms: np.ndarray | None


@dataclass(frozen=True, slots=True)
class _BitemporalGraphIndex:
    """Cached base bi-temporal igraph and lemma-to-vertex lookup for fast PPR."""

    graph: ig.Graph
    node_index: dict[str, int]
    msg_vid: dict[str, int]
    weights: tuple[float, ...]
    base_bridge_lemmas: frozenset[str]
    lemma_df: Counter[str]
    lemma_to_msg_vids: dict[str, tuple[int, ...]]
    n_msgs: int

_OBJECTION_OR_QUAL_RE = re.compile(
    r"\b(но|однако|не\s+соглас\w*|против|возража\w*|исключени\w*|оговорк\w*|"
    r"уточн\w*|точнее|зависит\s+от|только\s+если|при\s+условии|не\s+всегда|"
    r"не\s+так|спорн\w*|сомнева\w*)\b",
    re.I | re.U,
)


class LocalDenseScorer(Protocol):
    """Optional LOCAL_ONLY dense embedding scorer seam (strictly pinned, no silent fallback)."""

    model: str
    model_revision: str

    def score_documents(self, query: str, documents: list[str]) -> list[float]: ...


class LocalCrossEncoderReranker(Protocol):
    """Optional LOCAL_ONLY cross-encoder reranker seam (e.g., RuModernBERT-base-reranker-ru)."""

    model: str
    model_revision: str

    def rerank(self, query: str, candidates: list[str]) -> list[float]: ...


@dataclass(frozen=True, slots=True)
class _TurnRow:
    message_id: str
    revision_id: str
    conversation_id: str
    conversation_title: str
    external_id: str
    reply_to_external_id: str | None
    sender_id: str | None
    sender_name: str
    sender_identity_status: str
    sent_at: datetime
    text: str
    text_hash: str


@dataclass(frozen=True, slots=True)
class RoutedHit:
    message_id: str
    revision_id: str
    conversation_id: str
    conversation_title: str
    sender_id: str | None
    sender_name: str
    sender_identity_status: str
    sent_at: datetime
    text: str
    text_hash: str
    episode_key: str
    reply_to_message_id: str | None
    reply_to_sender_name: str | None
    reply_to_excerpt: str | None
    fused_score: float
    channels: tuple[str, ...]
    exact_match: bool
    is_counterexample: bool
    role_tag: str
    match_spans: tuple[dict[str, Any], ...] = ()


@dataclass(frozen=True, slots=True)
class TemporalEvidenceTree:
    tree_id: str
    conversation_title: str
    start_iso: str
    end_iso: str
    turns: tuple[RoutedHit, ...]


@dataclass(frozen=True, slots=True)
class RoutedRetrievalResult:
    corpus_id: str
    snapshot_id: str
    snapshot_manifest_hash: str
    query: str
    effective_mode: str
    active_channels: tuple[str, ...]
    provenance: dict[str, Any]
    total_candidates: int
    hits: tuple[RoutedHit, ...]
    temporal_forest: tuple[TemporalEvidenceTree, ...] = ()
    truncated_index: bool = False
    total_snapshot_messages: int = 0
    channel_counts: dict[str, int] = field(default_factory=dict)


def _clip(text: str, max_chars: int = 120) -> str:
    compact = " ".join((text or "").split())
    if len(compact) <= max_chars:
        return compact
    return f"{compact[: max_chars - 1].rstrip()}…"


def _row_from_tuple(raw: tuple[Any, ...]) -> _TurnRow:
    (
        msg_id,
        rev_id,
        conv_id,
        conv_title,
        ext_id,
        reply_ext,
        sender_id,
        part_name,
        msg_type,
        sent_at,
        rev_text,
        rev_hash,
    ) = raw
    sent_utc = as_utc(sent_at)
    assert sent_utc is not None
    resolved_sender_id = sender_id if part_name is not None else None
    if part_name is not None:
        sender_name = part_name
        identity_status = "resolved"
    elif msg_type == "service":
        sender_name = "Система"
        identity_status = "service"
    else:
        sender_name = "Неизвестный отправитель"
        identity_status = "unresolved"
    return _TurnRow(
        message_id=msg_id,
        revision_id=rev_id,
        conversation_id=conv_id,
        conversation_title=conv_title or "",
        external_id=ext_id or "",
        reply_to_external_id=reply_ext,
        sender_id=resolved_sender_id,
        sender_name=sender_name,
        sender_identity_status=identity_status,
        sent_at=sent_utc,
        text=unicodedata.normalize("NFC", rev_text or ""),
        text_hash=rev_hash or "",
    )


def _base_scoped_select(corpus_id: str, snapshot_id: str) -> Any:
    return (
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
        )
        .select_from(SnapshotMessageRevision)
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
            SnapshotMessageRevision.snapshot_id == snapshot_id,
            Conversation.corpus_id == corpus_id,
            Message.message_type == "message",
        )
    )


def _in_date_window(
    sent_utc: datetime,
    df_utc: datetime | None,
    dt_utc: datetime | None,
) -> bool:
    if df_utc is not None and sent_utc < df_utc:
        return False
    return not (dt_utc is not None and sent_utc >= dt_utc)


def _load_scoped_turns(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    *,
    date_from: datetime | None = None,
    date_to_exclusive: datetime | None = None,
    conversation_id: str | None = None,
    max_rows: int | None = None,
) -> tuple[list[_TurnRow], bool, int]:
    """Load snapshot-scoped scalar tuples (keeping MOST RECENT max_rows when truncated)."""
    cap = _MAX_INDEX_ROWS if max_rows is None else max_rows
    stmt = _base_scoped_select(corpus_id, snapshot_id).order_by(
        Message.sent_at.desc(), Message.id.desc()
    )
    if conversation_id is not None:
        stmt = stmt.where(Message.conversation_id == conversation_id)

    df_utc = as_utc(date_from)
    dt_utc = as_utc(date_to_exclusive)

    rows: list[_TurnRow] = []
    total_eligible = 0
    truncated = False

    for raw in session.execute(stmt.execution_options(stream_results=True, yield_per=2000)):
        sent_utc = as_utc(raw[9])
        assert sent_utc is not None
        if not _in_date_window(sent_utc, df_utc, dt_utc):
            continue
        total_eligible += 1
        if len(rows) < cap:
            rows.append(_row_from_tuple(raw))
        else:
            truncated = True

    rows.reverse()  # Restore strict chronological order (sent_at asc, message_id asc)
    return rows, truncated, total_eligible


_TSQUERY_SAFE_TOKEN_RE = re.compile(r"^[0-9a-zа-яё]+$", re.U)
_LEXICAL_STOPWORDS = RUSSIAN_STOPWORDS | frozenset(
    {
        "а",
        "в",
        "и",
        "к",
        "о",
        "с",
        "у",
        "я",
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "for",
        "from",
        "in",
        "is",
        "it",
        "of",
        "on",
        "or",
        "that",
        "the",
        "to",
        "with",
    }
)


def _escape_like(term: str) -> str:
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _expand_pg_lexical_candidates(
    raw_terms: list[str], query_lemmas: list[str]
) -> tuple[list[str], list[str]]:
    """Expand Russian query terms via pymorphy3 lexemes into PG tsquery OR-tokens and ILIKE terms.

    Guarantees PG18 Snowball FTS pre-filtering never drops fleeting-vowel ('выборка'/'выборок'),
    suppletive ('человек'/'людьми'), or stopword-allomorph ('в'/'во') matches that SQLite finds.
    """
    ts_tokens: set[str] = set()
    ilike_terms: list[str] = []
    seen_ilike: set[str] = set()

    def _add_ilike(val: str) -> None:
        cf = val.casefold()
        if cf and cf not in seen_ilike:
            seen_ilike.add(cf)
            ilike_terms.append(val)

    morph = _get_morph()
    for term in [*raw_terms, *query_lemmas]:
        cf = term.casefold()
        if not cf:
            continue
        _add_ilike(term)
        if _TSQUERY_SAFE_TOKEN_RE.match(cf):
            ts_tokens.add(cf)
        if re.search(r"[а-яё]", cf):
            parses = morph.parse(cf)
            if parses:
                for form in parses[0].lexeme:
                    w = form.word.casefold()
                    if _TSQUERY_SAFE_TOKEN_RE.match(w):
                        ts_tokens.add(w)
                        # Cover short Russian stopword allomorphs ('в'/'во', 'с'/'со')
                        if len(w) <= 3:
                            _add_ilike(w)
    return sorted(ts_tokens), ilike_terms


def _sqlite_has_fts5_table(session: Session) -> bool:
    if session.bind is None or session.bind.dialect.name != "sqlite":
        return False
    found = session.execute(
        text(
            "SELECT 1 FROM sqlite_master "
            "WHERE type = 'table' AND name = 'message_revisions_fts' LIMIT 1"
        )
    ).scalar()
    return found is not None


def _build_sqlite_fts5_match_expr(
    raw_terms: list[str], query_lemmas: list[str]
) -> str | None:
    """Expand Russian query terms into a safe SQLite FTS5 unicode61 OR-expression."""
    tokens: set[str] = set()
    morph = _get_morph()
    for term in [*raw_terms, *query_lemmas]:
        cf = term.casefold()
        if not cf:
            continue
        sub_parts = re.findall(r"[0-9a-zа-яё]+", cf, re.UNICODE)
        for part in sub_parts:
            tokens.add(part)
            if "ё" in part:
                tokens.add(part.replace("ё", "е"))
            if re.search(r"[а-яё]", part):
                parses = morph.parse(part)
                if parses:
                    for form in parses[0].lexeme:
                        w = form.word.casefold()
                        if _TSQUERY_SAFE_TOKEN_RE.match(w):
                            tokens.add(w)
                            if "ё" in w:
                                tokens.add(w.replace("ё", "е"))
    if not tokens or len(tokens) > 512:
        return None
    return " OR ".join(f'"{tok}"' for tok in sorted(tokens))


def _readonly_sql_search(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    query: str,
    *,
    mode: str,
    participant_id: str | None = None,
    conversation_id: str | None = None,
    date_from: datetime | None = None,
    date_to_exclusive: datetime | None = None,
    limit: int = 40,
) -> list[tuple[_TurnRow, float, bool, tuple[dict[str, Any], ...]]]:
    """Strictly READ-ONLY full-snapshot lexical/exact search (SQLite + PG18 parity).

    Never writes to retrieval_traces or calls session.commit(). Scans the ENTIRE snapshot
    regardless of _MAX_INDEX_ROWS so newest/oldest exact matches are never silently dropped.
    """
    clean_q = unicodedata.normalize("NFC", query or "").strip()
    if not clean_q or "\x00" in clean_q:
        return []

    stmt = _base_scoped_select(corpus_id, snapshot_id)
    if participant_id is not None:
        stmt = stmt.where(Message.sender_id == participant_id)
    if conversation_id is not None:
        stmt = stmt.where(Message.conversation_id == conversation_id)

    df_utc = as_utc(date_from)
    dt_utc = as_utc(date_to_exclusive)
    raw_terms = [m.group(0) for m in TOKEN_PATTERN.finditer(clean_q)]
    raw_lemmas = [_normalized_token(t) for t in raw_terms]
    content_pairs = [
        (raw_t, lem)
        for raw_t, lem in zip(raw_terms, raw_lemmas, strict=True)
        if lem not in _LEXICAL_STOPWORDS and len(lem) >= 2
    ]
    if content_pairs:
        eff_raw_terms = [rt for rt, _ in content_pairs]
        eff_lemmas = [lem for _, lem in content_pairs]
    else:
        eff_raw_terms = raw_terms
        eff_lemmas = raw_lemmas
    query_lemma_set = set(eff_lemmas)
    is_pg = session.bind is not None and session.bind.dialect.name == "postgresql"

    if mode == "exact":
        # Push down lightweight pre-filter on PG/SQLite where safe while enforcing exact NFC
        # casefold (preserving literal Russian е vs ё!) via find_literal_match_spans.
        stmt = stmt.order_by(Message.sent_at.asc(), Message.id.asc())
        candidates: list[tuple[_TurnRow, float, bool, tuple[dict[str, Any], ...]]] = []
        for raw in session.execute(stmt.execution_options(stream_results=True, yield_per=2000)):
            sent_utc = as_utc(raw[9])
            assert sent_utc is not None
            if not _in_date_window(sent_utc, df_utc, dt_utc):
                continue
            text_nfc = unicodedata.normalize("NFC", raw[10] or "")
            spans = _spans_from_word_start(text_nfc, clean_q)
            if not spans:
                continue
            row = _row_from_tuple(raw)
            candidates.append(
                (row, float(len(spans)) + 3.0, True, tuple(sp.as_dict() for sp in spans))
            )
        candidates.sort(key=lambda item: (-item[1], item[0].sent_at, item[0].message_id))
        return candidates[:limit]

    # Lexical mode: PG uses single GIN-friendly Russian FTS OR-query expanded across pymorphy3
    # lexemes (preserving fleeting vowels like 'выборка'/'выборок' & suppletives like
    # 'человек'/'людьми' for 100% SQLite parity!) + escaped ILIKE fallback for stopwords/codes.
    if is_pg and eff_raw_terms:
        ts_tokens, ilike_terms = _expand_pg_lexical_candidates(eff_raw_terms, eff_lemmas)
        if (ts_tokens or ilike_terms) and len(ts_tokens) <= 512 and len(ilike_terms) <= 48:
            clauses = []
            if ts_tokens:
                ts_vec = func.to_tsvector("russian", MessageRevision.text)
                ts_q = func.to_tsquery("russian", " | ".join(ts_tokens))
                clauses.append(ts_vec.op("@@")(ts_q))
            for t in ilike_terms:
                clauses.append(MessageRevision.text.ilike(f"%{_escape_like(t)}%", escape="\\"))
            pg_stmt = stmt.where(or_(*clauses)).order_by(Message.sent_at.asc(), Message.id.asc())
            stream = session.execute(pg_stmt.execution_options(stream_results=True, yield_per=2000))
        else:
            stream = session.execute(
                stmt.order_by(Message.sent_at.asc(), Message.id.asc()).execution_options(
                    stream_results=True, yield_per=2000
                )
            )
    elif eff_raw_terms and _sqlite_has_fts5_table(session):
        fts_expr = _build_sqlite_fts5_match_expr(eff_raw_terms, eff_lemmas)
        if fts_expr:
            fts_subq = (
                select(literal_column("rowid"))
                .select_from(text("message_revisions_fts"))
                .where(text("message_revisions_fts MATCH :fts_q"))
                .params(fts_q=fts_expr)
            )
            sq_stmt = stmt.where(
                literal_column("message_revisions.rowid").in_(fts_subq)
            ).order_by(Message.sent_at.asc(), Message.id.asc())
            stream = session.execute(sq_stmt.execution_options(stream_results=True, yield_per=2000))
        else:
            stream = session.execute(
                stmt.order_by(Message.sent_at.asc(), Message.id.asc()).execution_options(
                    stream_results=True, yield_per=2000
                )
            )
    else:
        stream = session.execute(
            stmt.order_by(Message.sent_at.asc(), Message.id.asc()).execution_options(
                stream_results=True, yield_per=2000
            )
        )

    matched_rows: list[tuple[_TurnRow, Counter[str], list[dict[str, Any]]]] = []
    doc_freq: Counter[str] = Counter()
    for raw in stream:
        sent_utc = as_utc(raw[9])
        assert sent_utc is not None
        if not _in_date_window(sent_utc, df_utc, dt_utc):
            continue
        text_nfc = unicodedata.normalize("NFC", raw[10] or "")
        spans = _spans_from_word_start(text_nfc, clean_q)
        if not query_lemma_set and not spans:
            continue
        doc_tokens = [_normalized_token(t) for t in TOKEN_PATTERN.findall(text_nfc)]
        tf = Counter(doc_tokens)
        overlap = query_lemma_set & set(tf.keys())
        if not overlap and not spans:
            continue
        row = _row_from_tuple(raw)
        doc_freq.update(overlap)
        matched_rows.append((row, tf, [sp.as_dict() for sp in spans]))

    total_docs = max(len(matched_rows), 1)
    scored: list[tuple[_TurnRow, float, bool, tuple[dict[str, Any], ...]]] = []
    for row, tf, span_dicts in matched_rows:
        score = 0.0
        for lem in query_lemma_set:
            if tf[lem]:
                idf = math.log(1.0 + total_docs / (1.0 + doc_freq[lem]))
                score += (1.0 + math.log(tf[lem])) * idf
        exact = bool(span_dicts)
        if exact:
            score += 3.0
        if score > 0.0:
            scored.append((row, score, exact, tuple(span_dicts)))
    scored.sort(key=lambda item: (-item[1], item[0].sent_at, item[0].message_id))
    return scored[:limit]


def _spans_from_word_start(text: str, query: str) -> list[ArchiveSearchMatchSpan]:
    """Literal matches that begin a word: «зал» is not in «урезали», «калибр» is in «калибровка»."""
    found = find_literal_match_spans(text, query, max_spans=50)
    if not query[:1].isalnum():
        return found[:5]
    return [sp for sp in found if not text[: sp.start_codepoint][-1:].isalnum()][:5]


def _names_whole_words(text: str, query: str) -> bool:
    return any(
        not query[-1:].isalnum() or not text[sp.end_codepoint :][:1].isalnum()
        for sp in _spans_from_word_start(text, query)
    )


def _assign_episodes(
    rows: Sequence[_TurnRow], *, prefix: str = "ep_"
) -> dict[str, str]:
    """Deterministically group chronologically ordered turns into conversation episodes."""
    by_conv: dict[str, list[_TurnRow]] = defaultdict(list)
    for row in rows:
        by_conv[row.conversation_id].append(row)

    ep_by_msg: dict[str, str] = {}
    ep_counter = 0
    for conv_id in sorted(by_conv):
        conv_rows = by_conv[conv_id]
        prev_dt: datetime | None = None
        current_ep = ""
        for row in conv_rows:
            if prev_dt is None or (row.sent_at - prev_dt).total_seconds() > _EPISODE_GAP_SECONDS:
                ep_counter += 1
                current_ep = f"{prefix}{ep_counter:04d}"
            ep_by_msg[row.message_id] = current_ep
            prev_dt = row.sent_at
    return ep_by_msg


def _load_thread_memberships(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    allowed_msg_rev: Mapping[str, str],
) -> dict[str, list[str]]:
    """Return message_id -> [thread_id, ...] strictly for snapshot-pinned revisions."""
    if not allowed_msg_rev:
        return {}
    rows = session.execute(
        select(
            ContinuingThreadMembership.thread_id,
            ContinuingThreadMembership.message_id,
            ContinuingThreadMembership.revision_id,
        )
        .join(ContinuingThread, ContinuingThread.id == ContinuingThreadMembership.thread_id)
        .where(
            ContinuingThread.corpus_id == corpus_id,
            ContinuingThread.snapshot_id == snapshot_id,
        )
    ).all()
    out: dict[str, list[str]] = defaultdict(list)
    for thread_id, msg_id, rev_id in rows:
        if allowed_msg_rev.get(msg_id) == rev_id:
            out[msg_id].append(thread_id)
    return out


def format_contextual_turn_text(
    *,
    conversation_title: str,
    sent_at: datetime,
    sender_name: str,
    text: str,
    parent_sender_name: str | None = None,
    parent_text: str | None = None,
) -> str:
    """Canonical contextualized turn text shared by retrieval and dense embedding indexing."""
    parent_ctx = ""
    if parent_sender_name is not None and parent_text is not None:
        parent_ctx = f" -> {parent_sender_name}: {_clip(parent_text, 120)}"
    header = (
        f"[{conversation_title} | {sent_at.date().isoformat()} | "
        f"{sender_name}{parent_ctx}] "
    )
    return header + text


def _build_contextual_turn_data(
    rows: Sequence[_TurnRow],
    by_id: Mapping[str, _TurnRow],
    parent_by_msg: Mapping[str, str],
    *,
    reuse_docs: Mapping[str, str] | None = None,
    reuse_lemmas: Mapping[str, tuple[str, ...]] | None = None,
    reuse_parents: Mapping[str, str] | None = None,
) -> tuple[dict[str, str], dict[str, tuple[str, ...]]]:
    """Deterministically build contextualized turn texts and pymorphy3 lemmas."""
    contextual_docs: dict[str, str] = {}
    turn_lemmas: dict[str, tuple[str, ...]] = {}
    for r in rows:
        mid = r.message_id
        parent_id = parent_by_msg.get(mid)
        if (
            reuse_docs is not None
            and reuse_lemmas is not None
            and reuse_parents is not None
            and mid in reuse_docs
            and mid in reuse_lemmas
            and reuse_parents.get(mid) == parent_id
        ):
            contextual_docs[mid] = reuse_docs[mid]
            turn_lemmas[mid] = reuse_lemmas[mid]
            continue
        p_row = by_id.get(parent_id) if parent_id else None
        ctx_text = format_contextual_turn_text(
            conversation_title=r.conversation_title,
            sent_at=r.sent_at,
            sender_name=r.sender_name,
            text=r.text,
            parent_sender_name=p_row.sender_name if p_row is not None else None,
            parent_text=p_row.text if p_row is not None else None,
        )
        contextual_docs[mid] = ctx_text
        turn_lemmas[mid] = tuple(_lemmatize_text(ctx_text))
    return contextual_docs, turn_lemmas


def _fit_semantic_matrix_index(
    eligible_tuple: tuple[_TurnRow, ...],
    turn_lemmas: Mapping[str, tuple[str, ...]],
) -> _SemanticMatrixIndex | None:
    """Fit word/char TF-IDF + optional TruncatedSVD on eligible rows."""
    if not eligible_tuple:
        return None

    lemma_docs = [" ".join(turn_lemmas.get(r.message_id, ())) for r in eligible_tuple]
    non_empty_idx = tuple(i for i, doc in enumerate(lemma_docs) if doc.strip())
    if not non_empty_idx:
        return None

    active_docs = [lemma_docs[i] for i in non_empty_idx]
    word_vec = TfidfVectorizer(
        ngram_range=(1, 2),
        max_features=20_000,
        sublinear_tf=True,
        token_pattern=r"(?u)\b\w+\b",
    )
    char_vec = TfidfVectorizer(
        analyzer="char_wb",
        ngram_range=(3, 5),
        max_features=20_000,
        sublinear_tf=True,
    )
    word_mat = word_vec.fit_transform(active_docs)
    char_mat = char_vec.fit_transform(active_docs)

    svd: TruncatedSVD | None = None
    doc_lsa: np.ndarray | None = None
    doc_norms: np.ndarray | None = None
    n_docs, n_feats = word_mat.shape
    if n_docs >= 40 and n_feats >= 12:
        n_comp = min(48, n_docs - 1, n_feats - 1)
        if n_comp >= 4:
            svd = TruncatedSVD(n_components=n_comp, random_state=42)
            doc_lsa = svd.fit_transform(word_mat)
            doc_norms = np.linalg.norm(doc_lsa, axis=1) + 1e-9

    return _SemanticMatrixIndex(
        eligible_rows=eligible_tuple,
        non_empty_idx=non_empty_idx,
        word_vec=word_vec,
        char_vec=char_vec,
        word_mat=word_mat,
        char_mat=char_mat,
        svd=svd,
        doc_lsa=doc_lsa,
        doc_norms=doc_norms,
    )


def _normalize_rerank_scores(raw_scores: Sequence[float]) -> list[float]:
    """Normalize cross-encoder scores into [0, 1] (logistic sigmoid for raw logits)."""
    cleaned = [float(s) if math.isfinite(float(s)) else 0.0 for s in raw_scores]
    if not cleaned:
        return []
    if any(s < 0.0 or s > 1.0 for s in cleaned):
        return [1.0 / (1.0 + math.exp(-max(-40.0, min(40.0, s)))) for s in cleaned]
    return cleaned


class RoutedRetrievalEngine:
    """Deterministic, read-only 4-channel routed retriever with igraph bi-temporal PPR."""

    def __init__(
        self,
        session: Session,
        *,
        dense_scorer: LocalDenseScorer | None = None,
        reranker: LocalCrossEncoderReranker | None = None,
        turn_cache_size: int = _DEFAULT_TURN_CACHE_SIZE,
        index_cache_size: int = _DEFAULT_INDEX_CACHE_SIZE,
    ) -> None:
        self.session = session
        self.dense_scorer = dense_scorer
        self.reranker = reranker
        self._turn_cache: _LRUCache[tuple[Any, ...], _SnapshotTurnIndex] = _LRUCache(
            turn_cache_size
        )
        self._semantic_cache: _LRUCache[tuple[Any, ...], _SemanticMatrixIndex] = _LRUCache(
            index_cache_size
        )
        self._graph_cache: _LRUCache[tuple[Any, ...], _BitemporalGraphIndex] = _LRUCache(
            index_cache_size
        )

    def clear_cache(self) -> None:
        """Clear all in-memory snapshot-scoped retrieval caches."""
        self._turn_cache.clear()
        self._semantic_cache.clear()
        self._graph_cache.clear()

    def cache_stats(self) -> dict[str, dict[str, int]]:
        """Return hit/miss/entry counters for the snapshot-scoped LRU caches."""
        return {
            "turns": self._turn_cache.stats(),
            "semantic": self._semantic_cache.stats(),
            "graph": self._graph_cache.stats(),
        }

    def _get_or_build_turn_index(
        self,
        *,
        corpus_id: str,
        snapshot_id: str,
        snapshot_manifest_hash: str,
        date_from: datetime | None,
        date_to_exclusive: datetime | None,
        conversation_id: str | None,
    ) -> tuple[_SnapshotTurnIndex, tuple[Any, ...], bool]:
        df_utc = as_utc(date_from)
        dt_utc = as_utc(date_to_exclusive)
        cap = _MAX_INDEX_ROWS
        turn_key = (
            corpus_id,
            snapshot_id,
            snapshot_manifest_hash,
            conversation_id,
            df_utc.isoformat() if df_utc is not None else None,
            dt_utc.isoformat() if dt_utc is not None else None,
            cap,
        )
        cached = self._turn_cache.get(turn_key)
        if cached is not None:
            return cached, turn_key, True

        loaded_rows, truncated, total_eligible = _load_scoped_turns(
            self.session,
            corpus_id,
            snapshot_id,
            date_from=date_from,
            date_to_exclusive=date_to_exclusive,
            conversation_id=conversation_id,
            max_rows=cap,
        )
        rows_tuple = tuple(loaded_rows)
        by_id: dict[str, _TurnRow] = {r.message_id: r for r in rows_tuple}
        allowed_msg_rev: dict[str, str] = {r.message_id: r.revision_id for r in rows_tuple}
        by_conv_ext: dict[tuple[str, str], str] = {
            (r.conversation_id, r.external_id): r.message_id
            for r in rows_tuple
            if r.external_id
        }
        parent_by_msg: dict[str, str] = {}
        unresolved_mut: dict[tuple[str, str], list[str]] = defaultdict(list)
        for r in rows_tuple:
            if r.reply_to_external_id:
                parent_id = by_conv_ext.get((r.conversation_id, r.reply_to_external_id))
                if parent_id and parent_id != r.message_id:
                    parent_by_msg[r.message_id] = parent_id
                elif parent_id is None:
                    unresolved_mut[(r.conversation_id, r.reply_to_external_id)].append(
                        r.message_id
                    )
        ep_by_msg = _assign_episodes(loaded_rows)
        earliest_conv_ep: dict[str, tuple[datetime, str]] = {}
        for r in rows_tuple:
            if r.conversation_id not in earliest_conv_ep:
                earliest_conv_ep[r.conversation_id] = (r.sent_at, ep_by_msg[r.message_id])
        contextual_docs, turn_lemmas = _build_contextual_turn_data(
            rows_tuple, by_id, parent_by_msg
        )
        lemma_df: Counter[str] = Counter()
        for r in rows_tuple:
            lemma_df.update(set(turn_lemmas.get(r.message_id, ())))

        entry = _SnapshotTurnIndex(
            rows=rows_tuple,
            truncated=truncated,
            total_eligible=total_eligible,
            by_id=by_id,
            by_conv_ext=by_conv_ext,
            allowed_msg_rev=allowed_msg_rev,
            parent_by_msg=parent_by_msg,
            unresolved_reply_children={
                k: tuple(v) for k, v in unresolved_mut.items()
            },
            ep_by_msg=ep_by_msg,
            earliest_conv_ep=earliest_conv_ep,
            contextual_docs=contextual_docs,
            turn_lemmas=turn_lemmas,
            lemma_df=lemma_df,
        )
        self._turn_cache.put(turn_key, entry)
        return entry, turn_key, False

    def search(
        self,
        corpus_id: str,
        query: str,
        *,
        snapshot_id: str | None = None,
        mode: str = "auto",
        participant_id: str | None = None,
        conversation_id: str | None = None,
        date_from: datetime | None = None,
        date_to_exclusive: datetime | None = None,
        limit: int = 8,
    ) -> RoutedRetrievalResult:
        if not isinstance(query, str):
            raise ValueError("Поисковый запрос должен быть строкой.")
        clean_query = unicodedata.normalize("NFC", query).strip()
        if not clean_query or "\x00" in clean_query:
            raise ValueError("Поисковый запрос не может быть пустым или содержать NUL-символы.")
        bounded_limit = max(1, min(int(limit), 40))

        normalized_mode = (mode or "auto").strip().lower()
        if normalized_mode not in {"auto", "exact", "semantic", "multi_hop"}:
            raise ValueError(
                f"Unsupported retrieval mode '{mode}'. "
                "Expected: auto, exact, semantic, multi_hop"
            )

        _, snapshot = resolve_corpus_snapshot(self.session, corpus_id, snapshot_id)
        if participant_id is not None:
            part = self.session.scalar(
                select(Participant.id).where(
                    Participant.id == participant_id,
                    Participant.corpus_id == corpus_id,
                )
            )
            if part is None:
                raise LookupError("participant not found in corpus")

        # ---- Channel 1: Full-Snapshot Strictly Read-Only Exact / Lexical SQL ----
        active_channels: list[str] = []
        channel_ranks: dict[str, dict[str, int]] = {}
        exact_match_ids: set[str] = set()
        match_spans_by_msg: dict[str, tuple[dict[str, Any], ...]] = {}
        ch1_rows: dict[str, _TurnRow] = {}

        ch1_mode = "exact" if normalized_mode == "exact" else "lexical"
        ch1_hits = _readonly_sql_search(
            self.session,
            corpus_id,
            snapshot.id,
            clean_query,
            mode=ch1_mode,
            participant_id=participant_id,
            conversation_id=conversation_id,
            date_from=date_from,
            date_to_exclusive=date_to_exclusive,
            limit=min(60, max(bounded_limit * 4, 25)),
        )
        if ch1_hits:
            ch1_key = "archive_exact" if ch1_mode == "exact" else "archive_lexical"
            ch1_ranks: dict[str, int] = {}
            for rank, (row, _sc, is_ex, spans) in enumerate(ch1_hits, start=1):
                ch1_rows[row.message_id] = row
                ch1_ranks[row.message_id] = rank
                if is_ex:
                    exact_match_ids.add(row.message_id)
                if spans:
                    match_spans_by_msg[row.message_id] = spans
            channel_ranks[ch1_key] = ch1_ranks
            active_channels.append(ch1_key)

        if normalized_mode == "auto":
            exact_hits = _readonly_sql_search(
                self.session,
                corpus_id,
                snapshot.id,
                clean_query,
                mode="exact",
                participant_id=participant_id,
                conversation_id=conversation_id,
                date_from=date_from,
                date_to_exclusive=date_to_exclusive,
                limit=min(30, max(bounded_limit * 2, 15)),
            )
            if exact_hits:
                ex_ranks: dict[str, int] = {}
                for rank, (row, _sc, _is_ex, spans) in enumerate(exact_hits, start=1):
                    ch1_rows[row.message_id] = row
                    ex_ranks[row.message_id] = rank
                    exact_match_ids.add(row.message_id)
                    if spans:
                        match_spans_by_msg[row.message_id] = spans
                channel_ranks["archive_exact"] = ex_ranks
                active_channels.append("archive_exact")

        # Load bounded recent snapshot rows (cached per immutable snapshot+window) for
        # contextual semantic & igraph PPR channels, always merging full-snapshot Channel 1
        # matches so exact hits are NEVER dropped without busting the base snapshot caches!
        turn_cache_hit = False
        semantic_cache_hit = False
        graph_cache_hit = False
        turn_key: tuple[Any, ...] | None = None
        base_index: _SnapshotTurnIndex | None = None
        base_rows: tuple[_TurnRow, ...] = ()
        extra_rows: tuple[_TurnRow, ...] = ()
        recomputed_base_ids: tuple[str, ...] = ()
        extra_parent_links: dict[str, str] = {}
        contextual_docs: Mapping[str, str] = {}
        turn_lemmas: Mapping[str, tuple[str, ...]] = {}
        precomputed_dense_ranks: dict[str, int] | None = None
        dense_rel_weights: dict[str, float] = {}
        dense_meta: dict[str, Any] | None = None

        if normalized_mode == "exact":
            exact_rows = tuple(
                sorted(ch1_rows.values(), key=lambda r: (r.sent_at, r.message_id))
            )
            base_rows = exact_rows
            truncated = False
            total_eligible = len(exact_rows)
            by_id: Mapping[str, _TurnRow] = {r.message_id: r for r in exact_rows}
            by_conv_ext: dict[tuple[str, str], str] = {
                (r.conversation_id, r.external_id): r.message_id
                for r in exact_rows
                if r.external_id
            }
            exact_parents: dict[str, str] = {}
            for r in exact_rows:
                if r.reply_to_external_id:
                    parent_id = by_conv_ext.get((r.conversation_id, r.reply_to_external_id))
                    if parent_id and parent_id != r.message_id:
                        exact_parents[r.message_id] = parent_id
            parent_by_msg: Mapping[str, str] = exact_parents
            ep_by_msg: Mapping[str, str] = _assign_episodes(exact_rows)
        else:
            base_index, turn_key, turn_cache_hit = self._get_or_build_turn_index(
                corpus_id=corpus_id,
                snapshot_id=snapshot.id,
                snapshot_manifest_hash=snapshot.manifest_hash,
                date_from=date_from,
                date_to_exclusive=date_to_exclusive,
                conversation_id=conversation_id,
            )
            extra_pool: dict[str, _TurnRow] = {
                mid: r for mid, r in ch1_rows.items() if mid not in base_index.by_id
            }
            # Optional snapshot-backed persistent dense scorer (e.g., PG18 pgvector or
            # SQLite float32 BLOB) searches the ENTIRE snapshot without 15k truncation!
            score_snapshot_fn = (
                getattr(self.dense_scorer, "score_snapshot", None)
                if self.dense_scorer is not None
                else None
            )
            if callable(score_snapshot_fn):
                snap_res = score_snapshot_fn(
                    self.session,
                    corpus_id,
                    snapshot.id,
                    clean_query,
                    participant_id=participant_id,
                    conversation_id=conversation_id,
                    date_from=date_from,
                    date_to_exclusive=date_to_exclusive,
                    top_k=max(bounded_limit * 5, 30),
                )
                if snap_res is not None:
                    precomputed_dense_ranks, dense_extra_rows, dense_meta = snap_res
                    raw_scores = (dense_meta or {}).get("raw_scores")
                    if dense_meta is not None and "raw_scores" in dense_meta:
                        dense_meta = {k: v for k, v in dense_meta.items() if k != "raw_scores"}
                    if isinstance(raw_scores, dict) and raw_scores:
                        max_sc = max(float(v) for v in raw_scores.values())
                        if max_sc > 0.0:
                            floor_sc = max(0.25, max_sc * 0.55)
                            filtered = [
                                (mid, rank)
                                for mid, rank in sorted(
                                    precomputed_dense_ranks.items(), key=lambda kv: kv[1]
                                )
                                if float(raw_scores.get(mid, 0.0)) >= floor_sc
                            ]
                            precomputed_dense_ranks = {
                                mid: new_rank
                                for new_rank, (mid, _) in enumerate(filtered, start=1)
                            }
                            dense_rel_weights = {
                                mid: (float(raw_scores[mid]) / max_sc) ** 3
                                for mid in precomputed_dense_ranks
                            }
                    for dr in dense_extra_rows:
                        if dr.message_id not in base_index.by_id:
                            extra_pool[dr.message_id] = dr
            extra_ch1 = list(extra_pool.values())
            truncated = base_index.truncated
            total_eligible = base_index.total_eligible
            base_rows = base_index.rows
            if not extra_ch1:
                by_id = base_index.by_id
                parent_by_msg = base_index.parent_by_msg
                ep_by_msg = base_index.ep_by_msg
                contextual_docs = base_index.contextual_docs
                turn_lemmas = base_index.turn_lemmas
            else:
                extra_rows = tuple(
                    sorted(extra_ch1, key=lambda r: (r.sent_at, r.message_id))
                )
                extra_by_id = {r.message_id: r for r in extra_rows}
                by_id = ChainMap(extra_by_id, base_index.by_id)
                extra_by_conv_ext = {
                    (r.conversation_id, r.external_id): r.message_id
                    for r in extra_rows
                    if r.external_id
                }
                extra_parents: dict[str, str] = {}
                recomputed_list: list[str] = []
                for r in extra_rows:
                    if r.reply_to_external_id:
                        reply_key = (r.conversation_id, r.reply_to_external_id)
                        pid = extra_by_conv_ext.get(reply_key) or base_index.by_conv_ext.get(
                            reply_key
                        )
                        if pid and pid != r.message_id:
                            extra_parents[r.message_id] = pid
                    if r.external_id:
                        for child_mid in base_index.unresolved_reply_children.get(
                            (r.conversation_id, r.external_id), ()
                        ):
                            if child_mid != r.message_id:
                                extra_parents[child_mid] = r.message_id
                                extra_parent_links[child_mid] = r.message_id
                                recomputed_list.append(child_mid)
                recomputed_base_ids = tuple(recomputed_list)
                parent_by_msg = ChainMap(extra_parents, base_index.parent_by_msg)

                extra_ep = _assign_episodes(extra_rows, prefix="ep_extra_")
                last_extra_by_conv: dict[str, _TurnRow] = {}
                for r in extra_rows:
                    last_extra_by_conv[r.conversation_id] = r
                ep_remap: dict[str, str] = {}
                for conv_id, last_er in last_extra_by_conv.items():
                    earliest_base = base_index.earliest_conv_ep.get(conv_id)
                    if (
                        earliest_base is not None
                        and 0.0
                        <= (earliest_base[0] - last_er.sent_at).total_seconds()
                        <= _EPISODE_GAP_SECONDS
                    ):
                        ep_remap[extra_ep[last_er.message_id]] = earliest_base[1]
                if ep_remap:
                    extra_ep = {
                        mid: ep_remap.get(ep, ep) for mid, ep in extra_ep.items()
                    }
                ep_by_msg = ChainMap(extra_ep, base_index.ep_by_msg)

                overlay_rows = list(extra_rows) + [
                    base_index.by_id[mid] for mid in recomputed_base_ids
                ]
                extra_docs, extra_lemmas = _build_contextual_turn_data(
                    overlay_rows, by_id, parent_by_msg
                )
                contextual_docs = ChainMap(extra_docs, base_index.contextual_docs)
                turn_lemmas = ChainMap(extra_lemmas, base_index.turn_lemmas)

        indexed_count = len(base_rows) + len(extra_rows)

        # ---- Channel 2: Contextualized Turn + Episode Russian Semantic ----
        query_lemmas = _lemmatize_text(clean_query)
        if normalized_mode != "exact" and indexed_count > 0:
            assert base_index is not None
            if precomputed_dense_ranks is not None:
                ch2_ranks = precomputed_dense_ranks
                semantic_cache_hit = True
            else:
                ch2_ranks, semantic_cache_hit = self._contextual_semantic_ranks(
                    base_rows=base_rows,
                    extra_rows=extra_rows,
                    recomputed_base_ids=recomputed_base_ids,
                    contextual_docs=contextual_docs,
                    base_turn_lemmas=base_index.turn_lemmas,
                    turn_lemmas=turn_lemmas,
                    ep_by_msg=ep_by_msg,
                    query=clean_query,
                    query_lemmas=query_lemmas,
                    participant_id=participant_id,
                    top_k=max(bounded_limit * 5, 30),
                    cache_key=(turn_key, participant_id) if turn_key is not None else None,
                    dense_rel_out=dense_rel_weights,
                )
                if self.dense_scorer is not None and dense_meta is None:
                    dense_meta = {"dense_index_mode": "ephemeral_in_memory"}
            if ch2_ranks:
                ch2_name = (
                    f"contextual_dense:{self.dense_scorer.model}"
                    if self.dense_scorer is not None
                    else "contextual_tfidf_lsa"
                )
                channel_ranks[ch2_name] = ch2_ranks
                active_channels.append(ch2_name)

        # ---- Channel 3: Bi-Temporal igraph Personalized PageRank ----
        if normalized_mode in {"auto", "multi_hop"} and indexed_count >= 2:
            assert base_index is not None
            seed_ids: dict[str, float] = {}
            dense_active = self.dense_scorer is not None
            for ch_name, ch_map in channel_ranks.items():
                if dense_active:
                    if ch_name == "archive_lexical":
                        ch_seed_mult = 0.45
                    elif ch_name == "archive_exact" or ch_name.startswith("contextual_dense:"):
                        ch_seed_mult = 1.6
                    else:
                        ch_seed_mult = 1.0
                else:
                    ch_seed_mult = 1.0
                for mid, rank in list(ch_map.items())[:12]:
                    seed_ids[mid] = seed_ids.get(mid, 0.0) + ch_seed_mult / (5.0 + rank)
            ch3_ranks, graph_cache_hit = self._igraph_bitemporal_ppr_ranks(
                corpus_id=corpus_id,
                snapshot_id=snapshot.id,
                base_index=base_index,
                extra_rows=extra_rows,
                extra_parent_links=extra_parent_links,
                parent_by_msg=parent_by_msg,
                ep_by_msg=ep_by_msg,
                turn_lemmas=turn_lemmas,
                query_lemmas=query_lemmas,
                seed_msg_weights=seed_ids,
                participant_id=participant_id,
                top_k=max(bounded_limit * 5, 30),
                turn_key=turn_key,
            )
            if ch3_ranks:
                channel_ranks["igraph_bitemporal_ppr"] = ch3_ranks
                active_channels.append("igraph_bitemporal_ppr")

        # ---- Reciprocal Rank Fusion (k=60) ----
        channel_weights: dict[str, float] = {}
        dense_active = self.dense_scorer is not None
        for ch in channel_ranks:
            if ch == "archive_exact":
                channel_weights[ch] = 2.0 if dense_active else 1.6
            elif ch == "archive_lexical":
                if dense_active:
                    channel_weights[ch] = 0.65 if normalized_mode == "semantic" else 0.8
                else:
                    channel_weights[ch] = 1.2
            elif ch == "igraph_bitemporal_ppr":
                if dense_active:
                    channel_weights[ch] = 1.35 if normalized_mode == "multi_hop" else 0.7
                else:
                    channel_weights[ch] = 1.5 if normalized_mode == "multi_hop" else 0.9
            elif ch.startswith("contextual_dense:"):
                if normalized_mode == "semantic":
                    channel_weights[ch] = 2.5
                elif normalized_mode == "multi_hop":
                    channel_weights[ch] = 1.9
                else:
                    channel_weights[ch] = 2.3
            else:
                channel_weights[ch] = 1.3 if normalized_mode == "semantic" else 1.1

        fused_scores: dict[str, float] = defaultdict(float)
        channels_by_msg: dict[str, list[str]] = defaultdict(list)
        rrf_k = 12 if dense_active else _RRF_K
        for ch_name, ranks in channel_ranks.items():
            w = channel_weights.get(ch_name, 1.0)
            is_dense_ch = ch_name.startswith("contextual_dense:")
            for mid, rank in ranks.items():
                if mid not in by_id:
                    continue
                if participant_id is not None and by_id[mid].sender_id != participant_id:
                    continue
                rel_mult = dense_rel_weights.get(mid, 1.0) if is_dense_ch else 1.0
                fused_scores[mid] += (w * rel_mult) / (rrf_k + rank)
                channels_by_msg[mid].append(ch_name)

        ordered_pool = sorted(
            fused_scores.keys(),
            key=lambda mid: (-fused_scores[mid], by_id[mid].sent_at, mid),
        )
        reranker_provenance = "deterministic_rrf_k60"
        if self.reranker is not None and ordered_pool:
            top_rerank = ordered_pool[:50]
            rerank_texts = [contextual_docs.get(mid, by_id[mid].text) for mid in top_rerank]
            rr_scores = self.reranker.rerank(clean_query, rerank_texts)
            if len(rr_scores) == len(top_rerank):
                # Scale-safe convex combination (Bruch et al., TOIS 2023): normalize both
                # first-stage RRF and cross-encoder scores to [0, 1] and keep reranked top-50
                # strictly above the un-reranked tail so negative logits never drop below #51+.
                norm_rr = _normalize_rerank_scores(rr_scores)
                base_vals = [fused_scores[mid] for mid in top_rerank]
                b_min = min(base_vals)
                b_max = max(base_vals)
                b_span = b_max - b_min
                tail_floor = (
                    max(fused_scores[mid] for mid in ordered_pool[50:])
                    if len(ordered_pool) > 50
                    else 0.0
                )
                for mid, rr_norm in zip(top_rerank, norm_rr, strict=True):
                    base_norm = (
                        (fused_scores[mid] - b_min) / b_span if b_span > 1e-12 else 1.0
                    )
                    fused_scores[mid] = tail_floor + 1e-4 + (0.30 * base_norm + 0.70 * rr_norm)
                ordered_pool = sorted(
                    ordered_pool,
                    key=lambda mid: (-fused_scores[mid], by_id[mid].sent_at, mid),
                )
                reranker_provenance = (
                    f"{self.reranker.model}@{self.reranker.model_revision}"
                )

        selected_ids, counter_ids = self._select_diverse_with_counterexample(
            ordered_pool=ordered_pool,
            by_id=by_id,
            ep_by_msg=ep_by_msg,
            limit=bounded_limit,
        )

        hits: list[RoutedHit] = []
        for mid in selected_ids:
            r = by_id[mid]
            p_id = parent_by_msg.get(mid)
            p_row = by_id.get(p_id) if p_id else None
            is_counter = mid in counter_ids
            if is_counter:
                role = (
                    "objection_or_qualification"
                    if _OBJECTION_OR_QUAL_RE.search(r.text)
                    else "contrasting_voice_or_period"
                )
            elif mid in exact_match_ids:
                role = "exact_match"
            elif (
                "igraph_bitemporal_ppr" in channels_by_msg[mid]
                and len(channels_by_msg[mid]) == 1
            ):
                role = "graph_connected_context"
            else:
                role = "routed_match"
            hits.append(
                RoutedHit(
                    message_id=r.message_id,
                    revision_id=r.revision_id,
                    conversation_id=r.conversation_id,
                    conversation_title=r.conversation_title,
                    sender_id=r.sender_id,
                    sender_name=r.sender_name,
                    sender_identity_status=r.sender_identity_status,
                    sent_at=r.sent_at,
                    text=r.text,
                    text_hash=r.text_hash,
                    episode_key=ep_by_msg.get(mid, "ep_0000"),
                    reply_to_message_id=p_id,
                    reply_to_sender_name=p_row.sender_name if p_row else None,
                    reply_to_excerpt=_clip(p_row.text, 90) if p_row else None,
                    fused_score=round(fused_scores[mid], 5),
                    channels=tuple(sorted(channels_by_msg[mid])),
                    exact_match=mid in exact_match_ids,
                    is_counterexample=is_counter,
                    role_tag=role,
                    match_spans=match_spans_by_msg.get(mid, ()),
                )
            )

        forest = self._build_temporal_evidence_forest(hits)
        return RoutedRetrievalResult(
            corpus_id=corpus_id,
            snapshot_id=snapshot.id,
            snapshot_manifest_hash=snapshot.manifest_hash,
            query=clean_query,
            effective_mode=normalized_mode,
            active_channels=tuple(active_channels),
            provenance={
                "privacy_mode": "LOCAL_ONLY",
                "read_only": True,
                "semantic_backend": (
                    f"{self.dense_scorer.model}@{self.dense_scorer.model_revision}"
                    if self.dense_scorer is not None
                    else "local_contextual_pymorphy3_tfidf_lsa_v1"
                ),
                **({"dense_provenance": dense_meta} if dense_meta is not None else {}),
                "reranker": reranker_provenance,
                "rrf_k": _RRF_K,
                "indexed_messages": indexed_count,
                "total_eligible_messages": total_eligible,
                "truncated_index": truncated,
                "cache_hits": {
                    "turns": turn_cache_hit,
                    "semantic": semantic_cache_hit,
                    "graph": graph_cache_hit,
                },
            },
            total_candidates=len(ordered_pool),
            hits=tuple(hits),
            temporal_forest=forest,
            truncated_index=truncated,
            total_snapshot_messages=total_eligible,
            channel_counts={k: len(v) for k, v in channel_ranks.items()},
        )

    def _contextual_semantic_ranks(
        self,
        *,
        base_rows: Sequence[_TurnRow],
        extra_rows: Sequence[_TurnRow] = (),
        recomputed_base_ids: Sequence[str] = (),
        contextual_docs: Mapping[str, str],
        base_turn_lemmas: Mapping[str, tuple[str, ...]],
        turn_lemmas: Mapping[str, tuple[str, ...]],
        ep_by_msg: Mapping[str, str],
        query: str,
        query_lemmas: list[str],
        participant_id: str | None,
        top_k: int,
        cache_key: tuple[Any, ...] | None = None,
        dense_rel_out: dict[str, float] | None = None,
    ) -> tuple[dict[str, int], bool]:
        if self.dense_scorer is not None:
            eligible_rows = [
                r
                for r in (*base_rows, *extra_rows)
                if participant_id is None or r.sender_id == participant_id
            ]
            if not eligible_rows:
                return {}, False
            docs = [contextual_docs[r.message_id] for r in eligible_rows]
            scores = self.dense_scorer.score_documents(query, docs)
            if len(scores) != len(eligible_rows):
                raise RuntimeError("LocalDenseScorer returned mismatched score vector length")
            ranked = sorted(
                zip(eligible_rows, scores, strict=True),
                key=lambda item: (-float(item[1]), item[0].sent_at, item[0].message_id),
            )
            max_sc = float(ranked[0][1]) if ranked else 0.0
            if max_sc <= 0.0:
                return {}, False
            floor_sc = max(0.25, max_sc * 0.55)
            ranks_out: dict[str, int] = {}
            for row, score in ranked[:top_k]:
                sc = float(score)
                if sc < floor_sc:
                    break
                ranks_out[row.message_id] = len(ranks_out) + 1
                if dense_rel_out is not None:
                    dense_rel_out[row.message_id] = (sc / max_sc) ** 3
            return ranks_out, False

        sem_index: _SemanticMatrixIndex | None = None
        cache_hit = False
        if cache_key is not None:
            sem_index = self._semantic_cache.get(cache_key)
            cache_hit = sem_index is not None

        if sem_index is None:
            base_eligible = tuple(
                r for r in base_rows if participant_id is None or r.sender_id == participant_id
            )
            sem_index = _fit_semantic_matrix_index(base_eligible, base_turn_lemmas)
            if sem_index is not None and cache_key is not None:
                self._semantic_cache.put(cache_key, sem_index)

        extra_eligible = tuple(
            r for r in extra_rows if participant_id is None or r.sender_id == participant_id
        )
        if sem_index is None:
            if not extra_eligible:
                return {}, False
            sem_index = _fit_semantic_matrix_index(extra_eligible, turn_lemmas)
            if sem_index is None:
                return {}, False
            extra_eligible = ()
            recomputed_base_ids = ()

        q_doc = " ".join(query_lemmas) if query_lemmas else query.casefold()
        q_word = sem_index.word_vec.transform([q_doc])
        q_char = sem_index.char_vec.transform([q_doc])

        word_scores = (sem_index.word_mat @ q_word.T).toarray().ravel()
        char_scores = (sem_index.char_mat @ q_char.T).toarray().ravel()
        combined = 0.65 * word_scores + 0.35 * char_scores

        q_lsa: np.ndarray | None = None
        q_norm = 0.0
        if (
            sem_index.svd is not None
            and sem_index.doc_lsa is not None
            and sem_index.doc_norms is not None
        ):
            q_lsa = sem_index.svd.transform(q_word)
            q_norm = float(np.linalg.norm(q_lsa)) + 1e-9
            lsa_scores = np.clip(
                (sem_index.doc_lsa @ q_lsa.ravel()) / (sem_index.doc_norms * q_norm),
                0.0,
                1.0,
            )
            combined = 0.72 * combined + 0.28 * lsa_scores

        turn_score: dict[str, float] = {}
        for local_pos, row_idx in enumerate(sem_index.non_empty_idx):
            mid = sem_index.eligible_rows[row_idx].message_id
            turn_score[mid] = float(combined[local_pos])

        # Score extra_ch1 rows (and any base child whose contextual doc linked to an
        # extra parent) via .transform() on the cached vectorizer/SVD without refitting!
        transform_rows: list[_TurnRow] = list(extra_eligible)
        if recomputed_base_ids:
            recomputed_set = set(recomputed_base_ids)
            for row in sem_index.eligible_rows:
                if row.message_id in recomputed_set:
                    transform_rows.append(row)
        if transform_rows:
            tr_docs = [" ".join(turn_lemmas.get(r.message_id, ())) for r in transform_rows]
            tr_non_empty = [i for i, doc in enumerate(tr_docs) if doc.strip()]
            if tr_non_empty:
                tr_active = [tr_docs[i] for i in tr_non_empty]
                tr_word = sem_index.word_vec.transform(tr_active)
                tr_char = sem_index.char_vec.transform(tr_active)
                tr_combined = (
                    0.65 * (tr_word @ q_word.T).toarray().ravel()
                    + 0.35 * (tr_char @ q_char.T).toarray().ravel()
                )
                if sem_index.svd is not None and q_lsa is not None:
                    tr_lsa = sem_index.svd.transform(tr_word)
                    tr_norms = np.linalg.norm(tr_lsa, axis=1) + 1e-9
                    tr_lsa_scores = np.clip(
                        (tr_lsa @ q_lsa.ravel()) / (tr_norms * q_norm),
                        0.0,
                        1.0,
                    )
                    tr_combined = 0.72 * tr_combined + 0.28 * tr_lsa_scores
                for local_pos, row_idx in enumerate(tr_non_empty):
                    turn_score[transform_rows[row_idx].message_id] = float(
                        tr_combined[local_pos]
                    )

        ep_max_score: dict[str, float] = defaultdict(float)
        for mid, sc in turn_score.items():
            ep = ep_by_msg.get(mid, "")
            if sc > ep_max_score[ep]:
                ep_max_score[ep] = sc

        scored_rows: list[tuple[float, _TurnRow]] = []
        for row in (*sem_index.eligible_rows, *extra_eligible):
            base_sc = turn_score.get(row.message_id, 0.0)
            ep_sc = ep_max_score.get(ep_by_msg.get(row.message_id, ""), 0.0)
            final_sc = 0.82 * base_sc + 0.18 * ep_sc
            if final_sc >= 0.05:
                scored_rows.append((final_sc, row))

        scored_rows.sort(key=lambda item: (-item[0], item[1].sent_at, item[1].message_id))
        return (
            {
                row.message_id: rank
                for rank, (_sc, row) in enumerate(scored_rows[:top_k], start=1)
            },
            cache_hit,
        )

    def _get_or_build_bitemporal_graph(
        self,
        *,
        base_index: _SnapshotTurnIndex,
        base_threads_by_msg: Mapping[str, list[str]],
        turn_key: tuple[Any, ...] | None,
    ) -> tuple[_BitemporalGraphIndex, bool]:
        thread_fp = tuple(
            (mid, tuple(sorted(set(tids))))
            for mid, tids in sorted(base_threads_by_msg.items())
        )
        graph_key = (turn_key, thread_fp) if turn_key is not None else None
        if graph_key is not None:
            cached_graph = self._graph_cache.get(graph_key)
            if cached_graph is not None:
                return cached_graph, True

        rows = base_index.rows
        parent_by_msg = base_index.parent_by_msg
        ep_by_msg = base_index.ep_by_msg
        turn_lemmas = base_index.turn_lemmas
        lemma_df = base_index.lemma_df

        n_msgs = len(rows)
        max_df = max(3, int(n_msgs * 0.45))
        base_bridge_lemmas = frozenset(
            lem for lem, df in lemma_df.items() if 2 <= df <= max_df
        )

        node_index: dict[str, int] = {}

        def _vid(node_key: str) -> int:
            idx = node_index.get(node_key)
            if idx is None:
                idx = len(node_index)
                node_index[node_key] = idx
            return idx

        edges: list[tuple[int, int]] = []
        weights: list[float] = []
        msg_vid: dict[str, int] = {}
        for r in rows:
            msg_vid[r.message_id] = _vid(f"m:{r.message_id}")

        lemma_to_mvs_mut: dict[str, list[int]] = defaultdict(list)
        for r in rows:
            mv = msg_vid[r.message_id]
            parent_id = parent_by_msg.get(r.message_id)
            if parent_id and parent_id in msg_vid:
                edges.append((mv, msg_vid[parent_id]))
                weights.append(3.0)
            ep_key = ep_by_msg.get(r.message_id)
            if ep_key:
                edges.append((mv, _vid(f"e:{ep_key}")))
                weights.append(1.4)
            # Resolved participants ONLY (unresolved senders NEVER become graph hubs!)
            if r.sender_id is not None:
                edges.append((mv, _vid(f"p:{r.sender_id}")))
                weights.append(0.9)
            unique_lemmas = sorted(set(turn_lemmas.get(r.message_id, ())))
            for lem in unique_lemmas:
                if lem in base_bridge_lemmas:
                    idf = math.log(1.0 + n_msgs / (1.0 + lemma_df[lem]))
                    edges.append((mv, _vid(f"l:{lem}")))
                    weights.append(max(0.35, min(2.2, idf)))
                else:
                    lemma_to_mvs_mut[lem].append(mv)
            for tid in sorted(set(base_threads_by_msg.get(r.message_id, []))):
                edges.append((mv, _vid(f"t:{tid}")))
                weights.append(2.5)

        g = ig.Graph(n=len(node_index), edges=edges, directed=False)
        entry = _BitemporalGraphIndex(
            graph=g,
            node_index=node_index,
            msg_vid=msg_vid,
            weights=tuple(weights),
            base_bridge_lemmas=base_bridge_lemmas,
            lemma_df=lemma_df,
            lemma_to_msg_vids={lem: tuple(vids) for lem, vids in lemma_to_mvs_mut.items()},
            n_msgs=n_msgs,
        )
        if graph_key is not None:
            self._graph_cache.put(graph_key, entry)
        return entry, False

    def _igraph_bitemporal_ppr_ranks(
        self,
        *,
        corpus_id: str,
        snapshot_id: str,
        base_index: _SnapshotTurnIndex,
        extra_rows: Sequence[_TurnRow] = (),
        extra_parent_links: Mapping[str, str] | None = None,
        parent_by_msg: Mapping[str, str],
        ep_by_msg: Mapping[str, str],
        turn_lemmas: Mapping[str, tuple[str, ...]],
        query_lemmas: list[str],
        seed_msg_weights: dict[str, float],
        participant_id: str | None,
        top_k: int,
        turn_key: tuple[Any, ...] | None = None,
    ) -> tuple[dict[str, int], bool]:
        """Run Personalized PageRank over the cached heterogeneous bi-temporal igraph."""
        if not base_index.rows and not extra_rows:
            return {}, False

        if extra_rows:
            extra_allowed = {r.message_id: r.revision_id for r in extra_rows}
            all_allowed: Mapping[str, str] = ChainMap(
                extra_allowed, base_index.allowed_msg_rev
            )
            all_threads = _load_thread_memberships(
                self.session, corpus_id, snapshot_id, all_allowed
            )
            base_threads_by_msg: dict[str, list[str]] = {}
            extra_threads_by_msg: dict[str, list[str]] = {}
            for mid, tids in all_threads.items():
                if mid in base_index.by_id:
                    base_threads_by_msg[mid] = tids
                else:
                    extra_threads_by_msg[mid] = tids
        else:
            base_threads_by_msg = _load_thread_memberships(
                self.session, corpus_id, snapshot_id, base_index.allowed_msg_rev
            )
            extra_threads_by_msg = {}

        g_idx, cache_hit = self._get_or_build_bitemporal_graph(
            base_index=base_index,
            base_threads_by_msg=base_threads_by_msg,
            turn_key=turn_key,
        )
        query_lemma_set = set(query_lemmas)
        extra_q_lemmas = sorted(
            lem
            for lem in query_lemma_set
            if lem not in g_idx.base_bridge_lemmas and lem in g_idx.lemma_to_msg_vids
        )

        if not extra_q_lemmas and not extra_rows and not extra_parent_links:
            if g_idx.graph.ecount() == 0:
                return {}, cache_hit
            g = g_idx.graph
            node_index = g_idx.node_index
            msg_vid = g_idx.msg_vid
            weights: list[float] = list(g_idx.weights)
        else:
            g = g_idx.graph.copy()
            node_index = dict(g_idx.node_index)
            msg_vid = dict(g_idx.msg_vid)
            extra_edges: list[tuple[int, int]] = []
            extra_weights: list[float] = []
            base_vcount = g.vcount()
            new_vertex_count = 0

            def _ensure_vid(node_key: str) -> int:
                nonlocal new_vertex_count
                idx = node_index.get(node_key)
                if idx is None:
                    idx = base_vcount + new_vertex_count
                    node_index[node_key] = idx
                    new_vertex_count += 1
                return idx

            extra_df_delta: Counter[str] = Counter()
            for r in extra_rows:
                msg_vid[r.message_id] = _ensure_vid(f"m:{r.message_id}")
                extra_df_delta.update(set(turn_lemmas.get(r.message_id, ())))

            total_msgs = g_idx.n_msgs + len(extra_rows)
            max_df = max(3, int(total_msgs * 0.45))

            def _combined_df(lem: str) -> int:
                return g_idx.lemma_df.get(lem, 0) + extra_df_delta.get(lem, 0)

            attached_base_lemmas: set[str] = set()
            for lem in extra_q_lemmas:
                lvid = _ensure_vid(f"l:{lem}")
                idf = math.log(1.0 + total_msgs / (1.0 + _combined_df(lem)))
                w = max(0.35, min(2.2, idf))
                for mv in g_idx.lemma_to_msg_vids[lem]:
                    extra_edges.append((mv, lvid))
                    extra_weights.append(w)
                attached_base_lemmas.add(lem)

            for child_mid, parent_mid in (extra_parent_links or {}).items():
                if child_mid in msg_vid and parent_mid in msg_vid:
                    extra_edges.append((msg_vid[child_mid], msg_vid[parent_mid]))
                    extra_weights.append(3.0)

            for r in extra_rows:
                mv = msg_vid[r.message_id]
                parent_id = parent_by_msg.get(r.message_id)
                if parent_id and parent_id in msg_vid:
                    extra_edges.append((mv, msg_vid[parent_id]))
                    extra_weights.append(3.0)
                ep_key = ep_by_msg.get(r.message_id)
                if ep_key:
                    extra_edges.append((mv, _ensure_vid(f"e:{ep_key}")))
                    extra_weights.append(1.4)
                # Resolved participants ONLY (unresolved senders NEVER become graph hubs!)
                if r.sender_id is not None:
                    extra_edges.append((mv, _ensure_vid(f"p:{r.sender_id}")))
                    extra_weights.append(0.9)
                for lem in sorted(set(turn_lemmas.get(r.message_id, ()))):
                    c_df = _combined_df(lem)
                    is_bridge = (
                        lem in g_idx.base_bridge_lemmas
                        or lem in query_lemma_set
                        or (2 <= c_df <= max_df)
                    )
                    if not is_bridge:
                        continue
                    lvid = _ensure_vid(f"l:{lem}")
                    idf = math.log(1.0 + total_msgs / (1.0 + c_df))
                    w = max(0.35, min(2.2, idf))
                    if (
                        lem not in g_idx.base_bridge_lemmas
                        and lem not in attached_base_lemmas
                        and lem in g_idx.lemma_to_msg_vids
                    ):
                        for bmv in g_idx.lemma_to_msg_vids[lem]:
                            extra_edges.append((bmv, lvid))
                            extra_weights.append(w)
                        attached_base_lemmas.add(lem)
                    extra_edges.append((mv, lvid))
                    extra_weights.append(w)
                for tid in sorted(set(extra_threads_by_msg.get(r.message_id, []))):
                    extra_edges.append((mv, _ensure_vid(f"t:{tid}")))
                    extra_weights.append(2.5)

            if new_vertex_count > 0:
                g.add_vertices(new_vertex_count)
            if extra_edges:
                g.add_edges(extra_edges)
            weights = [*g_idx.weights, *extra_weights]
            if g.ecount() == 0:
                return {}, cache_hit

        reset = [0.0] * g.vcount()

        for mid, w in seed_msg_weights.items():
            if mid in msg_vid:
                reset[msg_vid[mid]] += float(w)
        for lem in query_lemma_set:
            key = f"l:{lem}"
            if key in node_index:
                reset[node_index[key]] += 1.5
        if participant_id is not None and f"p:{participant_id}" in node_index:
            reset[node_index[f"p:{participant_id}"]] += 1.0

        total_reset = sum(reset)
        if total_reset <= 0.0:
            return {}, cache_hit
        reset = [val / total_reset for val in reset]

        ppr_scores = g.personalized_pagerank(
            damping=0.85,
            reset=reset,
            weights=weights,
        )

        scored: list[tuple[float, _TurnRow]] = []
        for r in (*base_index.rows, *extra_rows):
            if participant_id is not None and r.sender_id != participant_id:
                continue
            sc = float(ppr_scores[msg_vid[r.message_id]])
            if sc > 0.0:
                scored.append((sc, r))

        scored.sort(key=lambda item: (-item[0], item[1].sent_at, item[1].message_id))
        return (
            {
                row.message_id: rank
                for rank, (_sc, row) in enumerate(scored[:top_k], start=1)
            },
            cache_hit,
        )

    def _select_diverse_with_counterexample(
        self,
        *,
        ordered_pool: list[str],
        by_id: Mapping[str, _TurnRow],
        ep_by_msg: Mapping[str, str],
        limit: int,
    ) -> tuple[list[str], set[str]]:
        if not ordered_pool:
            return [], set()

        selected: list[str] = []
        counter_ids: set[str] = set()

        chosen_counter: str | None = None
        if len(ordered_pool) >= 2 and limit >= 2:
            top_row = by_id[ordered_pool[0]]
            top_ep = ep_by_msg.get(top_row.message_id)
            for mid in ordered_pool[1:]:
                r = by_id[mid]
                if _OBJECTION_OR_QUAL_RE.search(r.text):
                    chosen_counter = mid
                    break
            if chosen_counter is None:
                for mid in ordered_pool[1:]:
                    r = by_id[mid]
                    if r.sender_id != top_row.sender_id and ep_by_msg.get(mid) != top_ep:
                        chosen_counter = mid
                        break
            if chosen_counter is None:
                for mid in ordered_pool[1:]:
                    r = by_id[mid]
                    if r.sender_id != top_row.sender_id:
                        chosen_counter = mid
                        break

        normal_cap = limit - 1 if chosen_counter is not None else limit
        per_speaker_cap = max(1, math.ceil(limit * 0.5))
        distinct_speakers = {
            by_id[mid].sender_id for mid in ordered_pool if by_id[mid].sender_id is not None
        }
        enforce_speaker_cap = len(distinct_speakers) >= 2 and limit >= 3
        speaker_counts: Counter[str] = Counter()

        deferred: list[str] = []
        for mid in ordered_pool:
            if mid == chosen_counter:
                continue
            if len(selected) >= normal_cap:
                break
            sid = by_id[mid].sender_id
            if enforce_speaker_cap and sid is not None and speaker_counts[sid] >= per_speaker_cap:
                deferred.append(mid)
                continue
            selected.append(mid)
            if sid is not None:
                speaker_counts[sid] += 1

        for mid in deferred:
            if len(selected) >= normal_cap:
                break
            selected.append(mid)

        if chosen_counter is not None:
            selected.append(chosen_counter)
            counter_ids.add(chosen_counter)

        return selected, counter_ids

    def _build_temporal_evidence_forest(
        self, hits: list[RoutedHit]
    ) -> tuple[TemporalEvidenceTree, ...]:
        by_ep: dict[str, list[RoutedHit]] = defaultdict(list)
        for hit in hits:
            by_ep[hit.episode_key].append(hit)

        trees: list[TemporalEvidenceTree] = []
        ordered_eps = sorted(
            by_ep.items(),
            key=lambda kv: (min(h.sent_at for h in kv[1]), kv[0]),
        )
        for idx, (_ep, ep_hits) in enumerate(ordered_eps, start=1):
            chrono = tuple(sorted(ep_hits, key=lambda h: (h.sent_at, h.message_id)))
            trees.append(
                TemporalEvidenceTree(
                    tree_id=f"T{idx}",
                    conversation_title=chrono[0].conversation_title,
                    start_iso=chrono[0].sent_at.date().isoformat(),
                    end_iso=chrono[-1].sent_at.date().isoformat(),
                    turns=chrono,
                )
            )
        return tuple(trees)

    def trace_term_evolution(
        self,
        corpus_id: str,
        query: str,
        *,
        snapshot_id: str | None = None,
        limit: int = 12,
    ) -> dict[str, Any]:
        """Trace TRUE earliest/latest snapshot-wide occurrences + qualifications/retellings.

        Unlike ranked top-k retrieval, earliest_turn and latest_turn are determined from a
        full-snapshot lexical/exact match scan so diversity caps or high mention counts
        never fabricate a wrong "first mention" date or author.
        """
        _, snapshot = resolve_corpus_snapshot(self.session, corpus_id, snapshot_id)
        clean_q = unicodedata.normalize("NFC", query or "").strip()
        if not clean_q or "\x00" in clean_q:
            raise ValueError("Запрос для трассировки не может быть пустым.")

        # 1. Full-snapshot content-lemma / phrase scan (SQLite + PG18 identical semantics!)
        #    Never matches single stopwords like "в" for multi-word queries like "взносы в клубе"
        #    and catches irregular Russian lemmas (человек/люди) identically on both backends.
        content_lemmas = _lemmatize_text(clean_q)
        if not content_lemmas:
            content_lemmas = [
                _normalized_token(t)
                for t in TOKEN_PATTERN.findall(clean_q)
                if len(t) >= 2
            ]
        content_lemma_set = set(content_lemmas)
        min_required = (
            len(content_lemma_set)
            if len(content_lemma_set) <= 4
            else max(2, math.ceil(0.75 * len(content_lemma_set)))
        )

        match_rows: list[_TurnRow] = []
        # Words that only begin with the query; they count when nothing matches it as a word.
        prefix_rows: list[_TurnRow] = []
        stmt = _base_scoped_select(corpus_id, snapshot.id).order_by(
            Message.sent_at.asc(), Message.id.asc()
        )
        for raw in self.session.execute(
            stmt.execution_options(stream_results=True, yield_per=2000)
        ):
            text_nfc = unicodedata.normalize("NFC", raw[10] or "")
            if _names_whole_words(text_nfc, clean_q):
                match_rows.append(_row_from_tuple(raw))
                continue
            if content_lemma_set:
                doc_lemmas = set(_lemmatize_text(text_nfc))
                if not doc_lemmas:
                    doc_lemmas = {
                        _normalized_token(t) for t in TOKEN_PATTERN.findall(text_nfc)
                    }
                if len(content_lemma_set & doc_lemmas) >= min_required:
                    match_rows.append(_row_from_tuple(raw))
                    continue
            if _spans_from_word_start(text_nfc, clean_q):
                prefix_rows.append(_row_from_tuple(raw))

        match_rows = match_rows or prefix_rows
        ep_map = _assign_episodes(match_rows)

        def _row_to_hit(r: _TurnRow, *, role: str, is_ce: bool) -> RoutedHit:
            return RoutedHit(
                message_id=r.message_id,
                revision_id=r.revision_id,
                conversation_id=r.conversation_id,
                conversation_title=r.conversation_title,
                sender_id=r.sender_id,
                sender_name=r.sender_name,
                sender_identity_status=r.sender_identity_status,
                sent_at=r.sent_at,
                text=r.text,
                text_hash=r.text_hash,
                episode_key=ep_map.get(r.message_id, "ep_0000"),
                reply_to_message_id=None,
                reply_to_sender_name=None,
                reply_to_excerpt=None,
                fused_score=1.0,
                channels=("full_snapshot_lexical",),
                exact_match=bool(_spans_from_word_start(r.text, clean_q)),
                is_counterexample=is_ce,
                role_tag=role,
            )

        earliest = (
            _row_to_hit(match_rows[0], role="earliest_observed", is_ce=False)
            if match_rows
            else None
        )
        latest = (
            _row_to_hit(match_rows[-1], role="later_retelling", is_ce=False)
            if len(match_rows) >= 2
            else None
        )
        qual_hits = [
            _row_to_hit(r, role="qualification_or_objection", is_ce=True)
            for r in match_rows
            if _OBJECTION_OR_QUAL_RE.search(r.text)
        ]

        # 2. Routed retrieval (with contextual semantic + igraph PPR + optional reranker)
        #    for contextual replies/neighbors (e.g. a reply with "оговоркой" lacking the term)
        res = self.search(
            corpus_id,
            clean_q,
            snapshot_id=snapshot.id,
            mode="auto",
            limit=max(limit, 12),
        )
        seen_q_ids = {h.message_id for h in qual_hits}
        for h in res.hits:
            if h.message_id not in seen_q_ids and _OBJECTION_OR_QUAL_RE.search(h.text):
                qual_hits.append(h)
                seen_q_ids.add(h.message_id)
        qual_hits.sort(key=lambda h: (h.sent_at, h.message_id))

        # Combine true chronological term occurrences with contextual routed hits
        chrono_all = [
            _row_to_hit(r, role="term_occurrence", is_ce=False)
            for r in match_rows[: max(limit, 12)]
        ]
        if not chrono_all:
            chrono_all = sorted(res.hits, key=lambda h: (h.sent_at, h.message_id))

        return {
            "retrieval": res,
            "total_direct_matches": len(match_rows),
            "chronological_hits": tuple(chrono_all),
            "earliest_turn": earliest,
            "latest_turn": latest,
            "qualification_or_objection_turns": tuple(qual_hits),
            "distinct_episodes": len({ep_map[r.message_id] for r in match_rows})
            if match_rows
            else len({h.episode_key for h in res.hits}),
            "distinct_resolved_speakers": len(
                {r.sender_id for r in match_rows if r.sender_id is not None}
            )
            if match_rows
            else len({h.sender_id for h in res.hits if h.sender_id is not None}),
        }

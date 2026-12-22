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
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol

import igraph as ig
import numpy as np
from sklearn.decomposition import TruncatedSVD
from sklearn.feature_extraction.text import TfidfVectorizer
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from ..archive_search import TOKEN_PATTERN, _normalized_token, find_literal_match_spans
from ..local_semantic import _lemmatize_text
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
    query_lemmas = [_normalized_token(t) for t in raw_terms]
    query_lemma_set = set(query_lemmas)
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
            spans = find_literal_match_spans(text_nfc, clean_q)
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
    if is_pg and raw_terms:
        ts_tokens, ilike_terms = _expand_pg_lexical_candidates(raw_terms, query_lemmas)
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
        spans = find_literal_match_spans(text_nfc, clean_q)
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


def _assign_episodes(rows: list[_TurnRow]) -> dict[str, str]:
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
                current_ep = f"ep_{ep_counter:04d}"
            ep_by_msg[row.message_id] = current_ep
            prev_dt = row.sent_at
    return ep_by_msg


def _load_thread_memberships(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    allowed_msg_rev: dict[str, str],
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


class RoutedRetrievalEngine:
    """Deterministic, read-only 4-channel routed retriever with igraph bi-temporal PPR."""

    def __init__(
        self,
        session: Session,
        *,
        dense_scorer: LocalDenseScorer | None = None,
        reranker: LocalCrossEncoderReranker | None = None,
    ) -> None:
        self.session = session
        self.dense_scorer = dense_scorer
        self.reranker = reranker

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

        # Load bounded recent snapshot rows for contextual semantic & igraph PPR channels,
        # always merging full-snapshot Channel 1 matches so exact hits are NEVER dropped!
        if normalized_mode == "exact":
            rows = sorted(ch1_rows.values(), key=lambda r: (r.sent_at, r.message_id))
            truncated = False
            total_eligible = len(rows)
        else:
            rows, truncated, total_eligible = _load_scoped_turns(
                self.session,
                corpus_id,
                snapshot.id,
                date_from=date_from,
                date_to_exclusive=date_to_exclusive,
                conversation_id=conversation_id,
            )
            existing_ids = {r.message_id for r in rows}
            extra_ch1 = [r for mid, r in ch1_rows.items() if mid not in existing_ids]
            if extra_ch1:
                rows.extend(extra_ch1)
                rows.sort(key=lambda r: (r.sent_at, r.message_id))

        by_id: dict[str, _TurnRow] = {r.message_id: r for r in rows}
        by_conv_ext: dict[tuple[str, str], str] = {
            (r.conversation_id, r.external_id): r.message_id for r in rows if r.external_id
        }
        parent_by_msg: dict[str, str] = {}
        for r in rows:
            if r.reply_to_external_id:
                parent_id = by_conv_ext.get((r.conversation_id, r.reply_to_external_id))
                if parent_id and parent_id != r.message_id:
                    parent_by_msg[r.message_id] = parent_id
        ep_by_msg = _assign_episodes(rows)

        # ---- Channel 2: Contextualized Turn + Episode Russian Semantic ----
        query_lemmas = _lemmatize_text(clean_query)
        contextual_docs: dict[str, str] = {}
        turn_lemmas: dict[str, list[str]] = {}
        if normalized_mode != "exact" and rows:
            for r in rows:
                parent_id = parent_by_msg.get(r.message_id)
                parent_ctx = ""
                if parent_id and parent_id in by_id:
                    p_row = by_id[parent_id]
                    parent_ctx = f" -> {p_row.sender_name}: {_clip(p_row.text, 120)}"
                header = (
                    f"[{r.conversation_title} | {r.sent_at.date().isoformat()} | "
                    f"{r.sender_name}{parent_ctx}] "
                )
                ctx_text = header + r.text
                contextual_docs[r.message_id] = ctx_text
                turn_lemmas[r.message_id] = _lemmatize_text(ctx_text)

            ch2_ranks = self._contextual_semantic_ranks(
                rows=rows,
                contextual_docs=contextual_docs,
                turn_lemmas=turn_lemmas,
                ep_by_msg=ep_by_msg,
                query=clean_query,
                query_lemmas=query_lemmas,
                participant_id=participant_id,
                top_k=max(bounded_limit * 5, 30),
            )
            if ch2_ranks:
                ch2_name = (
                    f"contextual_dense:{self.dense_scorer.model}"
                    if self.dense_scorer is not None
                    else "contextual_tfidf_lsa"
                )
                channel_ranks[ch2_name] = ch2_ranks
                active_channels.append(ch2_name)

        # ---- Channel 3: Bi-Temporal igraph Personalized PageRank ----
        if normalized_mode in {"auto", "multi_hop"} and len(rows) >= 2:
            seed_ids: dict[str, float] = {}
            for ch_map in channel_ranks.values():
                for mid, rank in list(ch_map.items())[:12]:
                    seed_ids[mid] = seed_ids.get(mid, 0.0) + 1.0 / (5.0 + rank)
            ch3_ranks = self._igraph_bitemporal_ppr_ranks(
                corpus_id=corpus_id,
                snapshot_id=snapshot.id,
                rows=rows,
                parent_by_msg=parent_by_msg,
                ep_by_msg=ep_by_msg,
                turn_lemmas=turn_lemmas,
                query_lemmas=query_lemmas,
                seed_msg_weights=seed_ids,
                participant_id=participant_id,
                top_k=max(bounded_limit * 5, 30),
            )
            if ch3_ranks:
                channel_ranks["igraph_bitemporal_ppr"] = ch3_ranks
                active_channels.append("igraph_bitemporal_ppr")

        # ---- Reciprocal Rank Fusion (k=60) ----
        channel_weights: dict[str, float] = {}
        for ch in channel_ranks:
            if ch == "archive_exact":
                channel_weights[ch] = 1.6
            elif ch == "archive_lexical":
                channel_weights[ch] = 1.2
            elif ch == "igraph_bitemporal_ppr":
                channel_weights[ch] = 1.5 if normalized_mode == "multi_hop" else 0.9
            else:
                channel_weights[ch] = 1.3 if normalized_mode == "semantic" else 1.1

        fused_scores: dict[str, float] = defaultdict(float)
        channels_by_msg: dict[str, list[str]] = defaultdict(list)
        for ch_name, ranks in channel_ranks.items():
            w = channel_weights.get(ch_name, 1.0)
            for mid, rank in ranks.items():
                if mid not in by_id:
                    continue
                if participant_id is not None and by_id[mid].sender_id != participant_id:
                    continue
                fused_scores[mid] += w / (_RRF_K + rank)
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
                for mid, rr in zip(top_rerank, rr_scores, strict=True):
                    fused_scores[mid] = 0.35 * fused_scores[mid] + 0.65 * float(rr)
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
                "reranker": reranker_provenance,
                "rrf_k": _RRF_K,
                "indexed_messages": len(rows),
                "total_eligible_messages": total_eligible,
                "truncated_index": truncated,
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
        rows: list[_TurnRow],
        contextual_docs: dict[str, str],
        turn_lemmas: dict[str, list[str]],
        ep_by_msg: dict[str, str],
        query: str,
        query_lemmas: list[str],
        participant_id: str | None,
        top_k: int,
    ) -> dict[str, int]:
        eligible_rows = [
            r for r in rows if participant_id is None or r.sender_id == participant_id
        ]
        if not eligible_rows:
            return {}

        if self.dense_scorer is not None:
            docs = [contextual_docs[r.message_id] for r in eligible_rows]
            scores = self.dense_scorer.score_documents(query, docs)
            if len(scores) != len(eligible_rows):
                raise RuntimeError("LocalDenseScorer returned mismatched score vector length")
            ranked = sorted(
                zip(eligible_rows, scores, strict=True),
                key=lambda item: (-float(item[1]), item[0].sent_at, item[0].message_id),
            )
            return {
                row.message_id: rank
                for rank, (row, score) in enumerate(ranked[:top_k], start=1)
                if float(score) > 0.0
            }

        lemma_docs = [" ".join(turn_lemmas.get(r.message_id, [])) for r in eligible_rows]
        non_empty_idx = [i for i, doc in enumerate(lemma_docs) if doc.strip()]
        if not non_empty_idx:
            return {}

        q_doc = " ".join(query_lemmas) if query_lemmas else query.casefold()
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
        q_word = word_vec.transform([q_doc])
        q_char = char_vec.transform([q_doc])

        word_scores = (word_mat @ q_word.T).toarray().ravel()
        char_scores = (char_mat @ q_char.T).toarray().ravel()
        combined = 0.65 * word_scores + 0.35 * char_scores

        n_docs, n_feats = word_mat.shape
        if n_docs >= 40 and n_feats >= 12:
            n_comp = min(48, n_docs - 1, n_feats - 1)
            if n_comp >= 4:
                svd = TruncatedSVD(n_components=n_comp, random_state=42)
                doc_lsa = svd.fit_transform(word_mat)
                q_lsa = svd.transform(q_word)
                doc_norms = np.linalg.norm(doc_lsa, axis=1) + 1e-9
                q_norm = float(np.linalg.norm(q_lsa)) + 1e-9
                lsa_scores = np.clip((doc_lsa @ q_lsa.ravel()) / (doc_norms * q_norm), 0.0, 1.0)
                combined = 0.72 * combined + 0.28 * lsa_scores

        ep_max_score: dict[str, float] = defaultdict(float)
        turn_score: dict[str, float] = {}
        for local_pos, row_idx in enumerate(non_empty_idx):
            mid = eligible_rows[row_idx].message_id
            sc = float(combined[local_pos])
            turn_score[mid] = sc
            ep = ep_by_msg.get(mid, "")
            if sc > ep_max_score[ep]:
                ep_max_score[ep] = sc

        scored_rows: list[tuple[float, _TurnRow]] = []
        for row in eligible_rows:
            base_sc = turn_score.get(row.message_id, 0.0)
            ep_sc = ep_max_score.get(ep_by_msg.get(row.message_id, ""), 0.0)
            final_sc = 0.82 * base_sc + 0.18 * ep_sc
            if final_sc >= 0.05:
                scored_rows.append((final_sc, row))

        scored_rows.sort(key=lambda item: (-item[0], item[1].sent_at, item[1].message_id))
        return {
            row.message_id: rank
            for rank, (_sc, row) in enumerate(scored_rows[:top_k], start=1)
        }

    def _igraph_bitemporal_ppr_ranks(
        self,
        *,
        corpus_id: str,
        snapshot_id: str,
        rows: list[_TurnRow],
        parent_by_msg: dict[str, str],
        ep_by_msg: dict[str, str],
        turn_lemmas: dict[str, list[str]],
        query_lemmas: list[str],
        seed_msg_weights: dict[str, float],
        participant_id: str | None,
        top_k: int,
    ) -> dict[str, int]:
        """Run Personalized PageRank over the heterogeneous bi-temporal igraph."""
        if not rows:
            return {}

        lemma_df: Counter[str] = Counter()
        for r in rows:
            lemmas = turn_lemmas.get(r.message_id)
            if lemmas is None:
                lemmas = _lemmatize_text(r.text)
                turn_lemmas[r.message_id] = lemmas
            lemma_df.update(set(lemmas))

        n_msgs = len(rows)
        max_df = max(3, int(n_msgs * 0.45))
        query_lemma_set = set(query_lemmas)
        bridge_lemmas = {
            lem
            for lem, df in lemma_df.items()
            if (2 <= df <= max_df) or (lem in query_lemma_set and df >= 1)
        }

        allowed_msg_rev = {r.message_id: r.revision_id for r in rows}
        threads_by_msg = _load_thread_memberships(
            self.session, corpus_id, snapshot_id, allowed_msg_rev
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
            for lem in sorted(set(turn_lemmas.get(r.message_id, [])) & bridge_lemmas):
                idf = math.log(1.0 + n_msgs / (1.0 + lemma_df[lem]))
                edges.append((mv, _vid(f"l:{lem}")))
                weights.append(max(0.35, min(2.2, idf)))
            for tid in sorted(set(threads_by_msg.get(r.message_id, []))):
                edges.append((mv, _vid(f"t:{tid}")))
                weights.append(2.5)

        if not edges:
            return {}

        g = ig.Graph(n=len(node_index), edges=edges, directed=False)
        reset = [0.0] * len(node_index)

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
            return {}
        reset = [val / total_reset for val in reset]

        ppr_scores = g.personalized_pagerank(
            damping=0.85,
            reset=reset,
            weights=weights,
        )

        scored: list[tuple[float, _TurnRow]] = []
        for r in rows:
            if participant_id is not None and r.sender_id != participant_id:
                continue
            sc = float(ppr_scores[msg_vid[r.message_id]])
            if sc > 0.0:
                scored.append((sc, r))

        scored.sort(key=lambda item: (-item[0], item[1].sent_at, item[1].message_id))
        return {
            row.message_id: rank
            for rank, (_sc, row) in enumerate(scored[:top_k], start=1)
        }

    def _select_diverse_with_counterexample(
        self,
        *,
        ordered_pool: list[str],
        by_id: dict[str, _TurnRow],
        ep_by_msg: dict[str, str],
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
        stmt = _base_scoped_select(corpus_id, snapshot.id).order_by(
            Message.sent_at.asc(), Message.id.asc()
        )
        for raw in self.session.execute(
            stmt.execution_options(stream_results=True, yield_per=2000)
        ):
            text_nfc = unicodedata.normalize("NFC", raw[10] or "")
            if find_literal_match_spans(text_nfc, clean_q):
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
                exact_match=bool(find_literal_match_spans(r.text, clean_q)),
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

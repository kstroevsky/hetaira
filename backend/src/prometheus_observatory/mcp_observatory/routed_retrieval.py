"""4-Channel Routed Retrieval Engine + igraph Bi-Temporal PPR + Temporal Evidence Forests.

Channels (all strictly LOCAL_ONLY, immutable-snapshot-pinned, SQLite + PG18 parity):
  1. Exact & Morphological Lexical (delegates to ArchiveSearchService).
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
from sqlalchemy import and_, select
from sqlalchemy.orm import Session

from ..archive_search import ArchiveSearchService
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
from .grounding import as_utc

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
    channel_counts: dict[str, int] = field(default_factory=dict)


def _clip(text: str, max_chars: int = 120) -> str:
    compact = " ".join((text or "").split())
    if len(compact) <= max_chars:
        return compact
    return f"{compact[: max_chars - 1].rstrip()}…"


def _load_scoped_turns(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    *,
    date_from: datetime | None = None,
    date_to_exclusive: datetime | None = None,
    conversation_id: str | None = None,
    max_rows: int = _MAX_INDEX_ROWS,
) -> tuple[list[_TurnRow], bool]:
    """Load snapshot-scoped scalar tuples with strict composite ownership."""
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
        .order_by(Message.sent_at.asc(), Message.id.asc())
    )
    if conversation_id is not None:
        stmt = stmt.where(Message.conversation_id == conversation_id)

    rows: list[_TurnRow] = []
    truncated = False
    df_utc = as_utc(date_from)
    dt_utc = as_utc(date_to_exclusive)

    for raw in session.execute(stmt.execution_options(stream_results=True, yield_per=2000)):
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
        if df_utc is not None and sent_utc < df_utc:
            continue
        if dt_utc is not None and sent_utc >= dt_utc:
            continue
        if len(rows) >= max_rows:
            truncated = True
            break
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
        rows.append(
            _TurnRow(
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
        )
    return rows, truncated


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
    """Deterministic 4-channel routed retriever with igraph bi-temporal PPR."""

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
        clean_query = unicodedata.normalize("NFC", query or "").strip()
        if not clean_query:
            raise ValueError("Поисковый запрос не может быть пустым.")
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

        # Load snapshot-scoped rows once (for contextualization, graph, reply chains, spans)
        rows, truncated = _load_scoped_turns(
            self.session,
            corpus_id,
            snapshot.id,
            date_from=date_from,
            date_to_exclusive=date_to_exclusive,
            conversation_id=conversation_id,
        )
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

        # ---- Channel 1: Exact / Morphological ArchiveSearchService ----
        active_channels: list[str] = []
        channel_ranks: dict[str, dict[str, int]] = {}
        exact_match_ids: set[str] = set()
        match_spans_by_msg: dict[str, tuple[dict[str, Any], ...]] = {}

        arch = ArchiveSearchService(self.session)
        ch1_mode = "phrase" if normalized_mode == "exact" else "lexical"
        try:
            page = arch.search_page(
                corpus_id,
                clean_query,
                mode=ch1_mode,
                limit=min(40, max(bounded_limit * 4, 20)),
                participant_id=participant_id,
                conversation_id=conversation_id,
                date_from=date_from,
                date_to_exclusive=date_to_exclusive,
                snapshot_id=snapshot.id,
            )
            ch1_ranks: dict[str, int] = {}
            for rank, hit in enumerate(page.hits, start=1):
                if hit.message_id in by_id:
                    ch1_ranks[hit.message_id] = rank
                    if hit.exact_match or ch1_mode == "phrase":
                        exact_match_ids.add(hit.message_id)
                    if hit.match_spans:
                        match_spans_by_msg[hit.message_id] = tuple(
                            sp.as_dict() for sp in hit.match_spans
                        )
            if ch1_ranks:
                ch1_key = "archive_exact" if ch1_mode == "phrase" else "archive_lexical"
                channel_ranks[ch1_key] = ch1_ranks
                active_channels.append(ch1_key)
        except ValueError:
            pass

        # Also run literal phrase check in "auto" mode so exact Cyrillic е/ё phrases get full spans
        if normalized_mode == "auto":
            try:
                exact_page = arch.search_page(
                    corpus_id,
                    clean_query,
                    mode="phrase",
                    limit=min(20, max(bounded_limit * 2, 10)),
                    participant_id=participant_id,
                    conversation_id=conversation_id,
                    date_from=date_from,
                    date_to_exclusive=date_to_exclusive,
                    snapshot_id=snapshot.id,
                )
                ex_ranks: dict[str, int] = {}
                for rank, hit in enumerate(exact_page.hits, start=1):
                    if hit.message_id in by_id:
                        ex_ranks[hit.message_id] = rank
                        exact_match_ids.add(hit.message_id)
                        if hit.match_spans:
                            match_spans_by_msg[hit.message_id] = tuple(
                                sp.as_dict() for sp in hit.match_spans
                            )
                if ex_ranks:
                    channel_ranks["archive_exact"] = ex_ranks
                    active_channels.append("archive_exact")
            except ValueError:
                pass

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
                if participant_id is not None and by_id[mid].sender_id != participant_id:
                    continue
                fused_scores[mid] += w / (_RRF_K + rank)
                channels_by_msg[mid].append(ch_name)

        # Optional local cross-encoder reranker over top-50 RRF pool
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

        # ---- Diversity Capping & Mandatory Counterexample Reservation ----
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
            elif "igraph_bitemporal_ppr" in channels_by_msg[mid] and len(channels_by_msg[mid]) == 1:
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
                "semantic_backend": (
                    f"{self.dense_scorer.model}@{self.dense_scorer.model_revision}"
                    if self.dense_scorer is not None
                    else "local_contextual_pymorphy3_tfidf_lsa_v1"
                ),
                "reranker": reranker_provenance,
                "rrf_k": _RRF_K,
                "indexed_messages": len(rows),
                "truncated_index": truncated,
            },
            total_candidates=len(ordered_pool),
            hits=tuple(hits),
            temporal_forest=forest,
            truncated_index=truncated,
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

        # Optional pinned local dense scorer (no silent fallback)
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

        # Two-stage Episode boost (PageIndex / contextual episode coherence)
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

        # Compute lemma document frequency to select informative concept bridge nodes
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

        # Create message nodes first in deterministic order
        msg_vid: dict[str, int] = {}
        for r in rows:
            msg_vid[r.message_id] = _vid(f"m:{r.message_id}")

        for r in rows:
            mv = msg_vid[r.message_id]
            # 1. Reply edge (strongest structural bond)
            parent_id = parent_by_msg.get(r.message_id)
            if parent_id and parent_id in msg_vid:
                edges.append((mv, msg_vid[parent_id]))
                weights.append(3.0)
            # 2. Episode containment edge
            ep_key = ep_by_msg.get(r.message_id)
            if ep_key:
                edges.append((mv, _vid(f"e:{ep_key}")))
                weights.append(1.4)
            # 3. Resolved participant edge ONLY (unresolved senders NEVER become graph hubs!)
            if r.sender_id is not None:
                edges.append((mv, _vid(f"p:{r.sender_id}")))
                weights.append(0.9)
            # 4. Shared concept lemma edges (IDF-weighted)
            for lem in sorted(set(turn_lemmas.get(r.message_id, [])) & bridge_lemmas):
                idf = math.log(1.0 + n_msgs / (1.0 + lemma_df[lem]))
                edges.append((mv, _vid(f"l:{lem}")))
                weights.append(max(0.35, min(2.2, idf)))
            # 5. ContinuingThread membership edges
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

        # Rank messages by PPR score (respecting optional participant filter)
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
        """Select up to `limit` hits with speaker diversity capping + reserved counterexample."""
        if not ordered_pool:
            return [], set()

        selected: list[str] = []
        counter_ids: set[str] = set()

        # Reserve 1 counterexample slot when pool >= 3 and limit >= 2:
        # Prefer objection/qualification cues, otherwise distinct speaker + distant episode.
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

        # Fill remaining normal slots from deferred if pool was speaker-concentrated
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
        """Group hits into chronologically grounded Temporal Evidence Trees by episode."""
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
        """Trace earliest occurrence, qualifications/objections, and later retellings of a term."""
        res = self.search(
            corpus_id,
            query,
            snapshot_id=snapshot_id,
            mode="auto",
            limit=max(limit, 12),
        )
        chrono = sorted(res.hits, key=lambda h: (h.sent_at, h.message_id))
        earliest = chrono[0] if chrono else None
        latest = chrono[-1] if len(chrono) >= 2 else None
        qualifications = [h for h in chrono if _OBJECTION_OR_QUAL_RE.search(h.text)]
        return {
            "retrieval": res,
            "chronological_hits": tuple(chrono),
            "earliest_turn": earliest,
            "latest_turn": latest,
            "qualification_or_objection_turns": tuple(qualifications),
            "distinct_episodes": len({h.episode_key for h in chrono}),
            "distinct_resolved_speakers": len(
                {h.sender_id for h in chrono if h.sender_id is not None}
            ),
        }

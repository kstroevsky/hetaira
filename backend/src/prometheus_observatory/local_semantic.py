"""Strictly LOCAL_ONLY Russian morphological semantic search and candidate thread suggestions.

Zero external API egress: uses local pymorphy3 Russian lemmatization + scikit-learn
TF-IDF + TruncatedSVD (LSA) with strictly bounded memory and composite corpus/snapshot
ownership. Candidate thread suggestions are strictly read-only proposals requiring
explicit human confirmation before creating ContinuingThread records.
"""

from __future__ import annotations

import hashlib
import math
import re
import unicodedata
from collections import Counter, defaultdict
from datetime import UTC, datetime
from functools import lru_cache
from typing import Any

import httpx
import numpy as np
import pymorphy3
from sklearn.decomposition import TruncatedSVD
from sklearn.feature_extraction.text import TfidfVectorizer
from sqlalchemy import and_, func, select
from sqlalchemy.orm import Session

from .config import get_settings
from .models import (
    ContinuingThread,
    ContinuingThreadMembership,
    Conversation,
    Message,
    MessageRevision,
    Participant,
    SnapshotMessageRevision,
)
from .selectors import resolve_corpus_snapshot
from .workspace import sender_display_name

TOKEN_RE = re.compile(r"[а-яёa-z0-9]{2,}", re.I)
MAX_SEMANTIC_INDEX_DOCS = 25_000
MIN_SUBSTANTIVE_CHARS = 18
MAX_SUGGESTION_MEMBER_REFS = 200
FUNCTION_WORD_POS = frozenset({"PREP", "CONJ", "PRCL", "INTJ", "NPRO", "PRED", "NUMR"})
TOPIC_PREFERRED_POS = frozenset({"NOUN", "ADJF", "ADJS"})

RUSSIAN_STOPWORDS = frozenset(
    {
        # Common 2-letter prepositions, particles, pronouns, conjunctions
        "не",
        "на",
        "по",
        "за",
        "до",
        "из",
        "от",
        "со",
        "во",
        "ко",
        "об",
        "мы",
        "вы",
        "ты",
        "он",
        "ей",
        "им",
        "ее",
        "да",
        "но",
        "же",
        "бы",
        "ли",
        "ни",
        "ну",
        "то",
        "ту",
        "та",
        "те",
        "ок",
        "ага",
        "угу",
        "ему",
        "ней",
        "ним",
        "тем",
        "той",
        "том",
        "тех",
        "тот",
        "эта",
        "эти",
        "эту",
        "что",
        "это",
        "как",
        "так",
        "вот",
        "для",
        "или",
        "при",
        "про",
        "без",
        "под",
        "над",
        "все",
        "всё",
        "весь",
        "они",
        "она",
        "оно",
        "его",
        "её",
        "их",
        "мой",
        "твой",
        "наш",
        "ваш",
        "там",
        "тут",
        "где",
        "кто",
        "чем",
        "уже",
        "еще",
        "ещё",
        "быть",
        "был",
        "была",
        "были",
        "есть",
        "нет",
        "если",
        "чтобы",
        "тоже",
        "только",
        "можно",
        "надо",
        "нужно",
        "очень",
        "просто",
        "даже",
        "когда",
        "потом",
        "сейчас",
        "здесь",
        "потому",
        "через",
        "после",
        "перед",
        "между",
        "такой",
        "такая",
        "такие",
        "этот",
        "этого",
        "этом",
        "этой",
        "этих",
        "который",
        "которая",
        "которые",
        "свой",
        "свои",
        "себя",
        "меня",
        "тебя",
        "тебе",
        "мне",
        "вам",
        "нам",
        "вас",
        "нас",
        "него",
        "нее",
        "них",
        "будет",
        "будут",
        "может",
        "могут",
        "мочь",
        "самый",
        "один",
        "два",
        "три",
        "ведь",
        "раз",
        "куда",
        "откуда",
        "зачем",
        "почему",
        "либо",
        "пока",
        "хотя",
        "вроде",
        "будто",
        "именно",
        "вообще",
        "кстати",
        "значит",
        "иначе",
        "вместо",
        "более",
        "менее",
        "меж",
        # Conversational filler words that pollute topic titles
        "давать",
        "давайте",
        "хотеть",
        "сказать",
        "говорить",
        "делать",
        "сделать",
        "понять",
        "думать",
        "казаться",
        "иметь",
        "вид",
        "новый",
        "хороший",
        "хорошо",
        "отлично",
        "отличный",
        "привет",
        "спасибо",
        "пожалуйста",
        "коллега",
        "согласный",
        "согласен",
        "согласна",
        "поддерживать",
        "точно",
        "верно",
        "проверить",
        "посмотреть",
        "добавить",
        "оставить",
        "взять",
        "стать",
        "https",
        "http",
        "www",
        "com",
        "org",
    }
)

_MORPH: pymorphy3.MorphAnalyzer | None = None


def _get_morph() -> pymorphy3.MorphAnalyzer:
    global _MORPH
    if _MORPH is None:
        _MORPH = pymorphy3.MorphAnalyzer()
    return _MORPH


@lru_cache(maxsize=50_000)
def _lemmatize_token_with_pos(token: str) -> tuple[str, str | None]:
    low = unicodedata.normalize("NFC", token).lower()
    if len(low) < 2:
        return low, None
    if any("а" <= ch <= "я" or ch == "ё" for ch in low):
        parsed = _get_morph().parse(low)
        if parsed:
            return parsed[0].normal_form, parsed[0].tag.POS
    return low, None


def _lemmatize_token(token: str) -> str:
    lemma, _pos = _lemmatize_token_with_pos(token)
    return lemma


def _lemmatize_text(text: str, *, topic_only: bool = False) -> list[str]:
    out: list[str] = []
    min_len = 3 if topic_only else 2
    for match in TOKEN_RE.finditer(text):
        lemma, pos = _lemmatize_token_with_pos(match.group(0))
        if len(lemma) < min_len or lemma in RUSSIAN_STOPWORDS:
            continue
        if pos in FUNCTION_WORD_POS:
            continue
        if topic_only and lemma.isdigit():
            continue
        out.append(lemma)
    return out


def _topic_lemma_weights(texts: list[str]) -> Counter[str]:
    """Count content lemmas weighting nouns/adjectives higher for readable Russian topic titles."""
    weights: Counter[str] = Counter()
    for text in texts:
        for match in TOKEN_RE.finditer(text):
            lemma, pos = _lemmatize_token_with_pos(match.group(0))
            if len(lemma) < 3 or lemma in RUSSIAN_STOPWORDS or lemma.isdigit():
                continue
            if pos in FUNCTION_WORD_POS:
                continue
            boost = 2 if (pos in TOPIC_PREFERRED_POS and len(lemma) >= 4) else 1
            weights[lemma] += boost
    return weights


def distinctive_words(
    groups: list[list[str]], *, skip: frozenset[str] = frozenset(), limit: int = 2
) -> list[list[str]]:
    """Words that each group of texts uses more often than the others: a hint, not its topic.

    A word counts when it is a noun or not Russian, occurs at least twice in the group and makes
    up a larger share of the group's words than of all the words. `skip` holds lowercase words
    that must not appear, such as the names of the participants.
    """
    counted: list[Counter[str]] = []
    for texts in groups:
        counts: Counter[str] = Counter()
        for text in texts:
            for match in TOKEN_RE.finditer(text):
                lemma, pos = _lemmatize_token_with_pos(match.group(0))
                if len(lemma) < 3 or lemma.isdigit() or lemma in RUSSIAN_STOPWORDS:
                    continue
                if lemma in skip or match.group(0).lower() in skip:
                    continue
                if pos == "NOUN" or pos is None:
                    counts[lemma] += 1
        counted.append(counts)
    if len(groups) < 2:
        return [[] for _ in groups]
    overall = sum(counted, Counter())
    all_words = sum(overall.values())
    groups_with = Counter(lemma for counts in counted for lemma in counts)
    result: list[list[str]] = []
    for counts in counted:
        words = sum(counts.values())
        scored = [
            (count * math.log((len(groups) + 1) / groups_with[lemma]), lemma)
            for lemma, count in counts.items()
            if count >= 2 and count * all_words > overall[lemma] * words
        ]
        scored.sort(key=lambda item: (-item[0], item[1]))
        result.append([lemma for _score, lemma in scored[:limit]])
    return result


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _infer_category(texts: list[str]) -> str:
    joined = " ".join(texts).lower()
    if any(
        cue in joined
        for cue in ("что значит", "определение", "термин", "называ", "различать", "понятие")
    ):
        return "definition"
    if any(
        cue in joined
        for cue in ("стоит ли", "лучше", "плюс", "минус", "компромисс", "риск", "дозиров")
    ):
        return "practical_tradeoff"
    if any(cue in joined for cue in ("ценност", "этич", "смысл", "хорошо", "плохо", "важно")):
        return "value"
    return "fact"


def _infer_transition_kind(index: int, text: str) -> str:
    if index == 0:
        return "first_observed"
    low = text.lower()
    if any(cue in low for cue in ("не соглас", "но ", "однако", "против", "не так")):
        return "objection"
    if any(cue in low for cue in ("точнее", "имею в виду", "уточн", "зависит от")):
        return "qualification"
    if any(cue in low for cue in ("соглас", "поддержива", "верно", "точно")):
        return "endorsement"
    return "formulation"


class LocalSemanticService:
    """Offline Russian semantic search, optional local embeddings/reranker, and thread proposals."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def _is_postgres(self) -> bool:
        return self.session.bind is not None and self.session.bind.dialect.name == "postgresql"

    def _configured_embedding_client(self) -> Any | None:
        settings = get_settings()
        base_url = settings.local_embedding_base_url
        if not base_url:
            return None
        from .mcp_observatory.embeddings import (
            DEFAULT_LOCAL_EMBEDDING_MODEL,
            DEFAULT_LOCAL_EMBEDDING_REVISION,
            LocalLoopbackEmbeddingClient,
        )

        revision = (
            settings.local_embedding_revision
            if settings.local_embedding_revision
            and settings.local_embedding_revision != "unversioned"
            else DEFAULT_LOCAL_EMBEDDING_REVISION
        )
        return LocalLoopbackEmbeddingClient(
            base_url=base_url,
            model=settings.local_embedding_model or DEFAULT_LOCAL_EMBEDDING_MODEL,
            model_revision=revision,
        )

    def _configured_reranker_client(self) -> Any | None:
        settings = get_settings()
        base_url = settings.local_reranker_base_url
        if not base_url:
            return None
        from .mcp_observatory.reranker import (
            DEFAULT_LOCAL_RERANKER_MODEL,
            DEFAULT_LOCAL_RERANKER_REVISION,
            LocalLoopbackRerankerClient,
        )

        return LocalLoopbackRerankerClient(
            base_url=base_url,
            model=settings.local_reranker_model or DEFAULT_LOCAL_RERANKER_MODEL,
            model_revision=settings.local_reranker_revision or DEFAULT_LOCAL_RERANKER_REVISION,
        )

    def embedding_status(
        self, corpus_id: str, *, snapshot_id: str | None = None
    ) -> dict[str, Any]:
        """Return honest local embedding + reranker configuration, coverage, and latest job."""
        from .mcp_observatory.embeddings import (
            CONTEXTUAL_TURN_VERSION,
            EmbeddingJobService,
            SnapshotEmbeddingIndexService,
            serialize_embedding_job,
        )

        corpus, snapshot = resolve_corpus_snapshot(self.session, corpus_id, snapshot_id)
        embed_client = self._configured_embedding_client()
        reranker_client = self._configured_reranker_client()
        backend = "pgvector" if self._is_postgres() else "sqlite_float32"

        if embed_client is None:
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
            return {
                "corpus_id": corpus.id,
                "snapshot_id": snapshot.id,
                "configured": False,
                "privacy_mode": "LOCAL_ONLY",
                "backend": backend,
                "model": None,
                "model_revision": None,
                "context_version": CONTEXTUAL_TURN_VERSION,
                "indexed_turns": 0,
                "total_turns": int(total_turns),
                "complete": False,
                "reranker_configured": reranker_client is not None,
                "reranker_model": reranker_client.model if reranker_client is not None else None,
                "latest_job": None,
            }

        cov = SnapshotEmbeddingIndexService(self.session, embed_client).coverage_stats(
            corpus.id, snapshot_id=snapshot.id
        )
        latest = EmbeddingJobService(self.session, embed_client).latest_job(
            corpus.id, snapshot.id
        )
        return {
            "corpus_id": corpus.id,
            "snapshot_id": snapshot.id,
            "configured": True,
            "privacy_mode": "LOCAL_ONLY",
            "backend": cov["backend"],
            "model": cov["model"],
            "model_revision": cov["model_revision"],
            "context_version": cov["context_version"],
            "indexed_turns": cov["indexed_turns"],
            "total_turns": cov["total_turns"],
            "complete": cov["complete"],
            "reranker_configured": reranker_client is not None,
            "reranker_model": reranker_client.model if reranker_client is not None else None,
            "latest_job": serialize_embedding_job(latest) if latest is not None else None,
        }

    def trigger_embedding_index(
        self,
        corpus_id: str,
        *,
        snapshot_id: str | None = None,
        batch_size: int = 32,
        sync: bool = False,
    ) -> dict[str, Any]:
        """Start or run synchronously a resumable snapshot contextual-embedding job."""
        from .mcp_observatory.embeddings import (
            EmbeddingJobService,
            serialize_embedding_job,
        )

        embed_client = self._configured_embedding_client()
        if embed_client is None:
            raise ValueError(
                "Локальный сервер эмбеддингов не настроен "
                "(задайте PROMETHEUS_LOCAL_EMBEDDING_BASE_URL)."
            )
        job = EmbeddingJobService(self.session, embed_client).start_job(
            corpus_id,
            snapshot_id=snapshot_id,
            batch_size=batch_size,
            sync=sync,
        )
        return serialize_embedding_job(job)

    def get_embedding_job(self, corpus_id: str, job_id: str) -> dict[str, Any]:
        """Fetch one corpus-scoped embedding indexing job."""
        from .mcp_observatory.embeddings import serialize_embedding_job
        from .models import EmbeddingIndexJob

        job = self.session.scalar(
            select(EmbeddingIndexJob).where(
                EmbeddingIndexJob.id == job_id,
                EmbeddingIndexJob.corpus_id == corpus_id,
            )
        )
        if job is None:
            raise LookupError("embedding index job not found in corpus")
        return serialize_embedding_job(job)

    def _dense_semantic_search(
        self,
        corpus_id: str,
        snapshot_id: str,
        *,
        clean_query: str,
        query_lemmas: list[str],
        participant_id: str | None,
        bounded_limit: int,
        embed_client: Any,
        reranker_client: Any | None,
    ) -> dict[str, Any]:
        from .mcp_observatory.embeddings import PersistentLocalDenseScorer
        from .mcp_observatory.routed_retrieval import RoutedRetrievalEngine

        scorer = PersistentLocalDenseScorer(embed_client)
        engine = RoutedRetrievalEngine(
            self.session,
            dense_scorer=scorer,
            reranker=reranker_client,
        )
        result = engine.search(
            corpus_id,
            clean_query,
            snapshot_id=snapshot_id,
            mode="semantic",
            participant_id=participant_id,
            limit=min(bounded_limit, 40),
        )
        hit_ids = [h.message_id for h in result.hits]
        ext_map: dict[str, str] = {}
        if hit_ids:
            ext_map = {
                mid: ext or ""
                for mid, ext in self.session.execute(
                    select(Message.id, Message.external_id).where(Message.id.in_(hit_ids))
                ).all()
            }
        max_fused = max((h.fused_score for h in result.hits), default=1.0) or 1.0
        query_lemma_set = set(query_lemmas)
        hits: list[dict[str, Any]] = []
        for h in result.hits:
            shared = sorted(query_lemma_set & set(_lemmatize_text(h.text)))[:8]
            norm_score = round(min(max(h.fused_score / max_fused, 0.0), 1.0), 4)
            hits.append(
                {
                    "message_id": h.message_id,
                    "revision_id": h.revision_id,
                    "snapshot_id": snapshot_id,
                    "external_id": ext_map.get(h.message_id, ""),
                    "conversation_id": h.conversation_id,
                    "conversation_title": h.conversation_title,
                    "sender_id": h.sender_id,
                    "sender_name": h.sender_name,
                    "sender_identity_status": h.sender_identity_status,
                    "sent_at": _as_utc(h.sent_at).isoformat(),
                    "text": h.text,
                    "score": norm_score,
                    "matched_lemmas": shared,
                }
            )
        dense_prov = result.provenance.get("dense_provenance") or {}
        method = f"local_contextual_dense:{embed_client.model}"
        if reranker_client is not None:
            method += f"+rerank:{reranker_client.model}"
        return {
            "corpus_id": corpus_id,
            "snapshot_id": snapshot_id,
            "query": clean_query,
            "query_lemmas": query_lemmas,
            "method": method,
            "privacy_mode": "LOCAL_ONLY",
            "scanned_messages": int(
                dense_prov.get("total_snapshot_turns") or result.total_snapshot_messages
            ),
            "indexed_messages": int(
                dense_prov.get("persisted_vectors") or result.provenance.get("indexed_messages", 0)
            ),
            "truncated": bool(
                result.truncated_index and dense_prov.get("dense_index_mode") != "persisted"
            ),
            "dense_backend": dense_prov.get("dense_backend") or dense_prov.get("dense_index_mode"),
            "dense_coverage": dense_prov.get("coverage_ratio"),
            "partial_index": bool(dense_prov.get("partial_index", False)),
            "reranker_model": reranker_client.model if reranker_client is not None else None,
            "hits": hits,
        }

    def semantic_search(
        self,
        corpus_id: str,
        *,
        query: str,
        snapshot_id: str | None = None,
        participant_id: str | None = None,
        limit: int = 25,
        engine_mode: str = "auto",
    ) -> dict[str, Any]:
        clean_query = unicodedata.normalize("NFC", query).strip()
        if not clean_query or len(clean_query) > 500:
            raise ValueError("Запрос должен содержать от 1 до 500 символов.")
        normalized_engine = (engine_mode or "auto").strip().lower()
        if normalized_engine not in {"auto", "dense", "tfidf_lsa"}:
            raise ValueError("engine_mode должен быть одним из: auto, dense, tfidf_lsa.")
        bounded_limit = max(1, min(limit, 100))

        _, snapshot = resolve_corpus_snapshot(self.session, corpus_id, snapshot_id)
        if participant_id is not None:
            part = self.session.scalar(
                select(Participant).where(
                    Participant.id == participant_id,
                    Participant.corpus_id == corpus_id,
                )
            )
            if part is None:
                raise LookupError("participant not found in corpus")

        query_lemmas = _lemmatize_text(clean_query)
        fallback_reason: str | None = None

        if normalized_engine in {"auto", "dense"}:
            embed_client = self._configured_embedding_client()
            if normalized_engine == "dense" and embed_client is None:
                raise ValueError(
                    "Локальный сервер эмбеддингов не настроен "
                    "(задайте PROMETHEUS_LOCAL_EMBEDDING_BASE_URL)."
                )
            if embed_client is not None:
                from .mcp_observatory.embeddings import (
                    SnapshotEmbeddingIndexService,
                    describe_local_model_error,
                )

                cov = SnapshotEmbeddingIndexService(self.session, embed_client).coverage_stats(
                    corpus_id, snapshot_id=snapshot.id
                )
                if normalized_engine == "dense" and cov["indexed_turns"] == 0:
                    # Without stored vectors every turn would be embedded inside this request.
                    raise ValueError("Локальная модель ещё не прочитала этот снимок архива.")
                # A partial index would silently hide the turns the model has not read yet.
                if normalized_engine == "dense" or (cov["complete"] and cov["indexed_turns"] > 0):
                    try:
                        return self._dense_semantic_search(
                            corpus_id,
                            snapshot.id,
                            clean_query=clean_query,
                            query_lemmas=query_lemmas,
                            participant_id=participant_id,
                            bounded_limit=bounded_limit,
                            embed_client=embed_client,
                            reranker_client=self._configured_reranker_client(),
                        )
                    except httpx.HTTPError as error:
                        if normalized_engine == "dense":
                            raise
                        fallback_reason = describe_local_model_error(error)

        query_lemma_set = set(query_lemmas)
        query_doc = " ".join(query_lemmas) if query_lemmas else clean_query.lower()

        stmt = (
            select(
                Message.id,
                Message.external_id,
                Message.conversation_id,
                Message.sender_id,
                Message.sent_at,
                Message.message_type,
                Message.raw_metadata,
                MessageRevision.id,
                MessageRevision.text,
                Conversation.title,
                Participant.display_name,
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
                SnapshotMessageRevision.snapshot_id == snapshot.id,
                Conversation.corpus_id == corpus_id,
                Message.message_type == "message",
            )
            .order_by(Message.sent_at.desc(), Message.id.desc())
            .execution_options(stream_results=True, yield_per=2000)
        )
        if participant_id is not None:
            stmt = stmt.where(Message.sender_id == participant_id)

        records: list[dict[str, Any]] = []
        lemma_docs: list[str] = []
        lemma_sets: list[set[str]] = []
        scanned = 0
        truncated = False

        for row in self.session.execute(stmt):
            (
                msg_id,
                ext_id,
                conv_id,
                sender_id,
                sent_at,
                msg_type,
                raw_meta,
                rev_id,
                rev_text,
                conv_title,
                part_name,
            ) = row
            scanned += 1
            text_clean = (rev_text or "").strip()
            if len(text_clean) < 4:
                continue
            if len(records) >= MAX_SEMANTIC_INDEX_DOCS:
                truncated = True
                break
            lemmas = _lemmatize_text(text_clean)
            if not lemmas:
                continue
            if part_name:
                sender_name = part_name
                identity_status = "resolved"
            else:
                meta = raw_meta if isinstance(raw_meta, dict) else {}
                src_name = meta.get("source_sender_name")
                sender_name = (
                    str(src_name).strip()
                    if isinstance(src_name, str) and src_name.strip()
                    else ("Система" if msg_type == "service" else "Неизвестный отправитель")
                )
                identity_status = "service" if msg_type == "service" else "unresolved"

            lemma_docs.append(" ".join(lemmas))
            lemma_sets.append(set(lemmas))
            records.append(
                {
                    "message_id": msg_id,
                    "revision_id": rev_id,
                    "snapshot_id": snapshot.id,
                    "external_id": ext_id,
                    "conversation_id": conv_id,
                    "conversation_title": conv_title or "",
                    "sender_id": sender_id if part_name else None,
                    "sender_name": sender_name,
                    "sender_identity_status": identity_status,
                    "sent_at": _as_utc(sent_at).isoformat(),
                    "text": text_clean,
                }
            )

        if not records:
            return {
                "corpus_id": corpus_id,
                "snapshot_id": snapshot.id,
                "query": clean_query,
                "query_lemmas": query_lemmas,
                "method": "local_russian_pymorphy3_tfidf_lsa_v1",
                "fallback_reason": fallback_reason,
                "privacy_mode": "LOCAL_ONLY",
                "scanned_messages": scanned,
                "indexed_messages": 0,
                "truncated": truncated,
                "hits": [],
            }

        word_vec = TfidfVectorizer(
            ngram_range=(1, 2),
            max_features=30_000,
            sublinear_tf=True,
            token_pattern=r"(?u)\b\w+\b",
        )
        char_vec = TfidfVectorizer(
            analyzer="char_wb",
            ngram_range=(3, 5),
            max_features=30_000,
            sublinear_tf=True,
        )
        word_matrix = word_vec.fit_transform(lemma_docs)
        char_matrix = char_vec.fit_transform(lemma_docs)

        q_word = word_vec.transform([query_doc])
        q_char = char_vec.transform([query_doc])

        word_scores = (word_matrix @ q_word.T).toarray().ravel()
        char_scores = (char_matrix @ q_char.T).toarray().ravel()
        combined = 0.65 * word_scores + 0.35 * char_scores

        # Optional local LSA semantic projection for medium/large corpora
        n_docs, n_feats = word_matrix.shape
        if n_docs >= 40 and n_feats >= 12:
            n_comp = min(48, n_docs - 1, n_feats - 1)
            if n_comp >= 4:
                svd = TruncatedSVD(n_components=n_comp, random_state=42)
                doc_lsa = svd.fit_transform(word_matrix)
                q_lsa = svd.transform(q_word)
                doc_norms = np.linalg.norm(doc_lsa, axis=1) + 1e-9
                q_norm = float(np.linalg.norm(q_lsa)) + 1e-9
                lsa_scores = np.clip((doc_lsa @ q_lsa.ravel()) / (doc_norms * q_norm), 0.0, 1.0)
                combined = 0.70 * combined + 0.30 * lsa_scores

        top_indices = np.argsort(-combined)[: bounded_limit * 2]
        hits: list[dict[str, Any]] = []
        for idx in top_indices:
            score = float(combined[idx])
            if score < 0.06:
                continue
            shared = sorted(query_lemma_set & lemma_sets[idx])[:8]
            hits.append(
                {
                    **records[idx],
                    "score": round(min(max(score, 0.0), 1.0), 4),
                    "matched_lemmas": shared,
                }
            )
            if len(hits) >= bounded_limit:
                break

        return {
            "corpus_id": corpus_id,
            "snapshot_id": snapshot.id,
            "query": clean_query,
            "query_lemmas": query_lemmas,
            "method": "local_russian_pymorphy3_tfidf_lsa_v1",
            "fallback_reason": fallback_reason,
            "privacy_mode": "LOCAL_ONLY",
            "scanned_messages": scanned,
            "indexed_messages": len(records),
            "truncated": truncated,
            "hits": hits,
        }

    def suggest_continuing_threads(
        self,
        corpus_id: str,
        *,
        snapshot_id: str | None = None,
        max_suggestions: int = 8,
    ) -> dict[str, Any]:
        """Discover coherent multi-turn Russian reply chains as read-only thread proposals."""
        _, snapshot = resolve_corpus_snapshot(self.session, corpus_id, snapshot_id)
        bounded_max = max(1, min(max_suggestions, 20))

        # Collect existing ContinuingThread member message IDs so we don't duplicate them
        existing_member_sets: list[set[str]] = []
        existing_thread_ids = list(
            self.session.scalars(
                select(ContinuingThread.id).where(ContinuingThread.corpus_id == corpus_id)
            )
        )
        if existing_thread_ids:
            mems_by_th: dict[str, set[str]] = defaultdict(set)
            for th_id, msg_id in self.session.execute(
                select(
                    ContinuingThreadMembership.thread_id,
                    ContinuingThreadMembership.message_id,
                ).where(ContinuingThreadMembership.thread_id.in_(existing_thread_ids))
            ).all():
                mems_by_th[th_id].add(msg_id)
            existing_member_sets = list(mems_by_th.values())

        # Stream lightweight message headers + text for reply-tree clustering
        rows = self.session.execute(
            select(
                Message.id,
                Message.conversation_id,
                Message.external_id,
                Message.reply_to_external_id,
                Message.sender_id,
                Message.sent_at,
                MessageRevision.id,
                MessageRevision.text,
                Participant.display_name,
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
                SnapshotMessageRevision.snapshot_id == snapshot.id,
                Conversation.corpus_id == corpus_id,
                Message.message_type == "message",
            )
            .execution_options(stream_results=True, yield_per=2000)
        )

        # Union-Find over explicit reply edges within the same conversation
        parent: dict[str, str] = {}

        def find(x: str) -> str:
            while parent.get(x, x) != x:
                parent[x] = parent.get(parent[x], parent[x])
                x = parent[x]
            return x

        def union(a: str, b: str) -> None:
            ra, rb = find(a), find(b)
            if ra != rb:
                parent[rb] = ra

        by_conv_ext: dict[tuple[str, str], str] = {}
        msg_info: dict[str, tuple[datetime, str, str | None, str, str]] = {}
        pending_replies: list[tuple[str, str, str]] = []

        for (
            msg_id,
            conv_id,
            ext_id,
            reply_ext,
            sender_id,
            sent_at,
            rev_id,
            rev_text,
            part_name,
        ) in rows:
            by_conv_ext[(conv_id, ext_id)] = msg_id
            sender_lbl = part_name or "Неизвестный отправитель"
            msg_info[msg_id] = (
                _as_utc(sent_at),
                rev_id,
                sender_id if part_name else None,
                sender_lbl,
                (rev_text or "").strip(),
            )
            if reply_ext:
                pending_replies.append((msg_id, conv_id, reply_ext))

        for msg_id, conv_id, reply_ext in pending_replies:
            tgt = by_conv_ext.get((conv_id, reply_ext))
            if tgt and tgt != msg_id:
                union(tgt, msg_id)

        edge_nodes: set[str] = set()
        for msg_id, conv_id, reply_ext in pending_replies:
            tgt = by_conv_ext.get((conv_id, reply_ext))
            if tgt and tgt != msg_id:
                edge_nodes.add(msg_id)
                edge_nodes.add(tgt)

        components: dict[str, list[str]] = defaultdict(list)
        for msg_id in edge_nodes:
            components[find(msg_id)].append(msg_id)

        # Build initial reply-tree components and merge cross-episode continuations
        # when separate sessions share strong Russian content-lemma similarity.
        raw_components: list[list[str]] = []
        for comp_ids in components.values():
            if len(comp_ids) < 4:
                continue
            substantive = [
                mid for mid in comp_ids if len(msg_info[mid][4]) >= MIN_SUBSTANTIVE_CHARS
            ]
            if len(substantive) < 3:
                continue
            distinct_senders = {
                msg_info[mid][2] for mid in comp_ids if msg_info[mid][2] is not None
            }
            if len(distinct_senders) < 2:
                continue
            comp_ids.sort(key=lambda mid: (msg_info[mid][0], mid))
            raw_components.append(comp_ids)

        merged_components = raw_components
        if len(raw_components) >= 2:
            comp_docs = [
                " ".join(
                    _lemmatize_text(
                        " ".join(msg_info[mid][4] for mid in c[:80]),
                        topic_only=True,
                    )
                )
                for c in raw_components
            ]
            non_empty_indices = [idx for idx, doc in enumerate(comp_docs) if doc.strip()]
            if len(non_empty_indices) >= 2:
                c_vec = TfidfVectorizer(
                    max_features=10_000,
                    sublinear_tf=True,
                    token_pattern=r"(?u)\b\w+\b",
                )
                c_mat = c_vec.fit_transform([comp_docs[i] for i in non_empty_indices])
                sim_mat = (c_mat @ c_mat.T).toarray()
                c_parent = {i: i for i in range(len(raw_components))}

                def c_find(x: int) -> int:
                    while c_parent[x] != x:
                        c_parent[x] = c_parent[c_parent[x]]
                        x = c_parent[x]
                    return x

                c_sizes = {i: len(raw_components[i]) for i in range(len(raw_components))}
                pairs: list[tuple[float, int, int]] = []
                for pos_a in range(len(non_empty_indices)):
                    for pos_b in range(pos_a + 1, len(non_empty_indices)):
                        sim = float(sim_mat[pos_a, pos_b])
                        if sim >= 0.24:
                            idx_a = non_empty_indices[pos_a]
                            idx_b = non_empty_indices[pos_b]
                            # Only merge components separated in time (cross-episode continuations)
                            t_a_end = msg_info[raw_components[idx_a][-1]][0]
                            t_b_start = msg_info[raw_components[idx_b][0]][0]
                            t_b_end = msg_info[raw_components[idx_b][-1]][0]
                            t_a_start = msg_info[raw_components[idx_a][0]][0]
                            gap_h = max(
                                (t_b_start - t_a_end).total_seconds(),
                                (t_a_start - t_b_end).total_seconds(),
                            ) / 3600.0
                            if gap_h >= 4.0:
                                pairs.append((sim, idx_a, idx_b))
                pairs.sort(key=lambda item: -item[0])
                for _sim, idx_a, idx_b in pairs:
                    ra, rb = c_find(idx_a), c_find(idx_b)
                    if ra != rb and (c_sizes[ra] + c_sizes[rb]) <= 100:
                        c_parent[rb] = ra
                        c_sizes[ra] += c_sizes[rb]

                grouped: dict[int, list[str]] = defaultdict(list)
                for i, comp in enumerate(raw_components):
                    grouped[c_find(i)].extend(comp)
                merged_components = list(grouped.values())

        # Rank multi-person, substantive components
        scored_components: list[tuple[float, list[str], set[str], list[str]]] = []
        for comp_ids in merged_components:
            comp_set = set(comp_ids)
            # Skip if already mostly covered by an existing ContinuingThread
            if any(
                len(comp_set & existing) >= max(2, int(len(comp_set) * 0.5))
                for existing in existing_member_sets
            ):
                continue
            substantive = [
                mid for mid in comp_ids if len(msg_info[mid][4]) >= MIN_SUBSTANTIVE_CHARS
            ]
            if len(substantive) < 3:
                continue
            distinct_senders = {
                msg_info[mid][2] for mid in comp_ids if msg_info[mid][2] is not None
            }
            if len(distinct_senders) < 2:
                continue
            total_chars = sum(len(msg_info[mid][4]) for mid in substantive)
            first_dt_c = min(msg_info[mid][0] for mid in comp_ids)
            last_dt_c = max(msg_info[mid][0] for mid in comp_ids)
            cross_episode_bonus = 4.0 if (last_dt_c - first_dt_c).total_seconds() >= 14_400 else 0.0
            score = (
                len(distinct_senders) * 3.0
                + min(len(substantive), 40) * 1.2
                + min(total_chars / 400.0, 20.0)
                + cross_episode_bonus
            )
            scored_components.append((score, comp_ids, distinct_senders, substantive))

        scored_components.sort(key=lambda item: (-item[0], -len(item[1])))
        top_components = scored_components[:bounded_max]

        # Compute document frequency across top clusters so titles prefer distinctive topic terms
        cluster_weights: list[Counter[str]] = []
        cluster_df: Counter[str] = Counter()
        for _score, comp_ids, _distinct_senders, substantive in top_components:
            comp_ids.sort(key=lambda mid: (msg_info[mid][0], mid))
            sub_texts = [msg_info[mid][4] for mid in substantive[:120]]
            w = _topic_lemma_weights(sub_texts)
            cluster_weights.append(w)
            cluster_df.update(w.keys())

        n_clusters = max(1, len(top_components))
        suggestions: list[dict[str, Any]] = []
        for c_idx, (_score, comp_ids, distinct_senders, substantive) in enumerate(top_components):
            all_texts = [msg_info[mid][4] for mid in substantive[:120]]
            w = cluster_weights[c_idx]
            ranked_terms = sorted(
                w.items(),
                key=lambda kv: (
                    -(kv[1] * (1.0 + np.log((n_clusters + 1.0) / (cluster_df[kv[0]] + 0.5)))),
                    kv[0],
                ),
            )
            keywords = [word for word, _cnt in ranked_terms[:5]]
            first_dt = msg_info[comp_ids[0]][0]
            last_dt = msg_info[comp_ids[-1]][0]
            span_hours = round((last_dt - first_dt).total_seconds() / 3600.0, 1)

            # Build full chronological member_refs (bounded at MAX_SUGGESTION_MEMBER_REFS)
            # so promoting a suggested thread preserves all replies beyond the 6 previews.
            ordered_members = comp_ids
            members_truncated = len(ordered_members) > MAX_SUGGESTION_MEMBER_REFS
            kept_members = ordered_members[:MAX_SUGGESTION_MEMBER_REFS]
            member_refs = []
            for idx, mid in enumerate(kept_members):
                _dt, rev_id, _sid, _sender_lbl, txt = msg_info[mid]
                member_refs.append(
                    {
                        "message_id": mid,
                        "revision_id": rev_id,
                        "snapshot_id": snapshot.id,
                        "suggested_transition_kind": _infer_transition_kind(idx, txt),
                    }
                )

            # Pick up to 6 representative chronological substantive turns as preview excerpts
            substantive_sorted = sorted(substantive, key=lambda mid: (msg_info[mid][0], mid))
            if len(substantive_sorted) <= 6:
                picked = substantive_sorted
            else:
                step = (len(substantive_sorted) - 1) / 5.0
                picked = [substantive_sorted[round(i * step)] for i in range(6)]
                picked = list(dict.fromkeys(picked))

            sample_members = []
            for idx, mid in enumerate(picked):
                dt, rev_id, _sid, sender_lbl, txt = msg_info[mid]
                excerpt = " ".join(txt.split())
                if len(excerpt) > 200:
                    excerpt = f"{excerpt[:197]}…"
                sample_members.append(
                    {
                        "message_id": mid,
                        "revision_id": rev_id,
                        "snapshot_id": snapshot.id,
                        "sender_name": sender_lbl,
                        "sent_at": dt.isoformat(),
                        "excerpt": excerpt,
                        "suggested_transition_kind": _infer_transition_kind(idx, txt),
                    }
                )

            participant_names = list(
                dict.fromkeys(
                    msg_info[mid][3]
                    for mid in comp_ids
                    if msg_info[mid][2] is not None
                )
            )[:6]
            title_kw = ", ".join(keywords[:3]) if keywords else "цепочка обсуждения"
            suggested_title = f"Обсуждение: {title_kw}"
            sug_id = hashlib.sha256(
                f"{snapshot.id}:{comp_ids[0]}:{len(comp_ids)}".encode()
            ).hexdigest()[:16]

            suggestions.append(
                {
                    "suggestion_id": sug_id,
                    "suggested_title": suggested_title,
                    "suggested_category": _infer_category(all_texts),
                    "keywords": keywords,
                    "message_count": len(comp_ids),
                    "distinct_participants": len(distinct_senders),
                    "participant_names": participant_names,
                    "first_sent_at": first_dt.isoformat(),
                    "last_sent_at": last_dt.isoformat(),
                    "span_hours": span_hours,
                    "sample_members": sample_members,
                    "member_refs": member_refs,
                    "members_truncated": members_truncated,
                }
            )

        return {
            "corpus_id": corpus_id,
            "snapshot_id": snapshot.id,
            "method": "local_russian_reply_cluster_pymorphy3_v1",
            "privacy_mode": "LOCAL_ONLY",
            "requires_human_confirmation": True,
            "suggestions": suggestions,
        }


def sender_name_for_message(message: Message, participant: Participant | None) -> str:
    return sender_display_name(message, participant)

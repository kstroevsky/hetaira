"""Strictly LOCAL_ONLY Russian morphological semantic search and candidate thread suggestions.

Zero external API egress: uses local pymorphy3 Russian lemmatization + scikit-learn
TF-IDF + TruncatedSVD (LSA) with strictly bounded memory and composite corpus/snapshot
ownership. Candidate thread suggestions are strictly read-only proposals requiring
explicit human confirmation before creating ContinuingThread records.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from collections import Counter, defaultdict
from datetime import UTC, datetime
from functools import lru_cache
from typing import Any

import numpy as np
import pymorphy3
from sklearn.decomposition import TruncatedSVD
from sklearn.feature_extraction.text import TfidfVectorizer
from sqlalchemy import and_, select
from sqlalchemy.orm import Session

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

RUSSIAN_STOPWORDS = frozenset(
    {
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
def _lemmatize_token(token: str) -> str:
    low = unicodedata.normalize("NFC", token).lower()
    if len(low) < 2:
        return low
    if any("а" <= ch <= "я" or ch == "ё" for ch in low):
        parsed = _get_morph().parse(low)
        if parsed:
            return parsed[0].normal_form
    return low


def _lemmatize_text(text: str) -> list[str]:
    out: list[str] = []
    for match in TOKEN_RE.finditer(text):
        lemma = _lemmatize_token(match.group(0))
        if len(lemma) >= 2 and lemma not in RUSSIAN_STOPWORDS:
            out.append(lemma)
    return out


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
    """Offline Russian semantic search and read-only ContinuingThread candidate discovery."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def semantic_search(
        self,
        corpus_id: str,
        *,
        query: str,
        snapshot_id: str | None = None,
        participant_id: str | None = None,
        limit: int = 25,
    ) -> dict[str, Any]:
        clean_query = unicodedata.normalize("NFC", query).strip()
        if not clean_query or len(clean_query) > 500:
            raise ValueError("Запрос должен содержать от 1 до 500 символов.")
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

        # Rank multi-person, substantive components
        scored_components: list[tuple[float, list[str], set[str], list[str]]] = []
        for comp_ids in components.values():
            if len(comp_ids) < 4:
                continue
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
            # Favor rich multi-speaker discussions (avoiding giant mega-chains dominating alone)
            score = (
                len(distinct_senders) * 3.0
                + min(len(substantive), 40) * 1.2
                + min(total_chars / 400.0, 20.0)
            )
            scored_components.append((score, comp_ids, distinct_senders, substantive))

        scored_components.sort(key=lambda item: (-item[0], -len(item[1])))
        top_components = scored_components[:bounded_max]

        suggestions: list[dict[str, Any]] = []
        for _score, comp_ids, distinct_senders, substantive in top_components:
            comp_ids.sort(key=lambda mid: (msg_info[mid][0], mid))
            lemma_counts: Counter[str] = Counter()
            all_texts: list[str] = []
            for mid in substantive[:80]:
                txt = msg_info[mid][4]
                all_texts.append(txt)
                lemma_counts.update(_lemmatize_text(txt))

            keywords = [word for word, _cnt in lemma_counts.most_common(5)]
            first_dt = msg_info[comp_ids[0]][0]
            last_dt = msg_info[comp_ids[-1]][0]
            span_hours = round((last_dt - first_dt).total_seconds() / 3600.0, 1)

            # Pick up to 6 representative chronological substantive turns as starter members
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

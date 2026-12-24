from __future__ import annotations

import base64
import hashlib
import heapq
import json
import math
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, datetime
from functools import lru_cache
from typing import Any

from sqlalchemy import and_, func, literal, or_, select, text
from sqlalchemy.orm import Session

from .models import (
    Conversation,
    CorpusSnapshot,
    Message,
    MessageRevision,
    Participant,
    RetrievalTrace,
    SnapshotMessageRevision,
)
from .read_cache import (
    SNAPSHOT_COUNT_CACHE,
    CachedJsonSpec,
    build_weak_etag,
    db_cache_identity,
    has_uncommitted_writes,
    read_snapshot_epochs,
    resolve_cached_json_dict,
)
from .text import initials, normalize_text
from .workspace import sender_display_name

TOKEN_PATTERN = re.compile(r"[\wёЁ-]+", re.UNICODE)
SQLITE_SCAN_CAP = 250_000
PHRASE_CANDIDATE_CAP = 5_000
# A preview shows a handful of hits, so it does not collect thousands to choose them from.
PREVIEW_CANDIDATE_CAP = 100
SEARCH_POLICY_VERSION = "archive-search-v2"
NORMALIZATION_POLICY = "unicode-nfc-lf-casefold-preserve-yo-v1"
POSTGRES_INDEXED_NORMALIZATION_POLICY = "postgres-trgm-stored-nfc-simple-case-preserve-yo-v1"
SCAN_ORDER_POLICY = "sent_at_asc_message_id_asc"

_morph_analyzer: Any | None = None
_PG_TSQUERY_TOKEN_RE = re.compile(r"^[0-9a-zа-яё]+$", re.UNICODE)
_MAX_PG_TS_TOKENS = 512
_MAX_PG_ILIKE_TERMS = 24
_PG_RU_SHORT_STOPWORDS = frozenset(
    {
        "а", "без", "бы", "в", "во", "вот", "вы", "да", "до", "его", "ее", "её",
        "ей", "ему", "же", "за", "и", "из", "или", "им", "их", "к", "как", "ко",
        "кто", "ли", "мы", "на", "над", "не", "нет", "ни", "ним", "но", "ну",
        "о", "об", "он", "она", "они", "оно", "от", "по", "под", "при", "про",
        "с", "со", "так", "там", "те", "тем", "то", "тут", "ты", "у", "уж",
        "что", "эта", "эти", "это", "я",
    }
)


def _get_morph_analyzer() -> Any:
    global _morph_analyzer
    if _morph_analyzer is None:
        import pymorphy3

        _morph_analyzer = pymorphy3.MorphAnalyzer()
    return _morph_analyzer


@lru_cache(maxsize=100_000)
def _normalized_token(token: str) -> str:
    normalized = normalize_text(token).casefold()
    if not re.search(r"[а-яё]", normalized):
        return normalized
    return _get_morph_analyzer().parse(normalized)[0].normal_form


def _escape_like(term: str) -> str:
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _expand_pg_russian_lexemes(
    raw_terms: list[str],
    normalized_terms: list[str],
) -> tuple[list[str], list[str]]:
    """Expand Russian query terms via pymorphy3 lexemes into GIN-friendly PG tsquery OR-tokens
    and escaped ILIKE terms for punctuated/code/stopword-only queries.

    Closes PG18 Snowball FTS recall gaps on fleeting vowels ('выборка'/'выборок', 'лёд'/'льдом'),
    suppletives ('человек'/'людьми', 'ребёнок'/'детьми'), irregular verbs ('сжечь'/'сожгли'),
    and multi-word partial matching so PG18 matches SQLite lexical semantics.
    """
    ts_tokens: set[str] = set()
    base_ts_tokens: set[str] = set()
    ilike_terms: list[str] = []
    seen_ilike: set[str] = set()

    def _add_ilike(val: str) -> None:
        cf = val.casefold()
        if cf and cf not in seen_ilike:
            seen_ilike.add(cf)
            ilike_terms.append(val)

    morph = _get_morph_analyzer()
    all_inputs = [*raw_terms, *normalized_terms]
    for term in all_inputs:
        cf = normalize_text(term).casefold()
        if not cf:
            continue
        if _PG_TSQUERY_TOKEN_RE.match(cf):
            if cf not in _PG_RU_SHORT_STOPWORDS:
                ts_tokens.add(cf)
                base_ts_tokens.add(cf)
        else:
            # Punctuated / hyphenated / underscore tokens (ERR-4092, checksums_v3, офлайн-встрече)
            if len(cf) >= 3:
                _add_ilike(term)
            for part in re.findall(r"[0-9a-zа-яё]+", cf, re.UNICODE):
                if part not in _PG_RU_SHORT_STOPWORDS:
                    ts_tokens.add(part)
                    base_ts_tokens.add(part)
                    if re.search(r"[а-яё]", part):
                        parses = morph.parse(part)
                        if parses:
                            for form in parses[0].lexeme:
                                w = form.word.casefold()
                                if (
                                    _PG_TSQUERY_TOKEN_RE.match(w)
                                    and w not in _PG_RU_SHORT_STOPWORDS
                                ):
                                    ts_tokens.add(w)
            continue

        if re.search(r"[а-яё]", cf) and cf not in _PG_RU_SHORT_STOPWORDS:
            parses = morph.parse(cf)
            if parses:
                for form in parses[0].lexeme:
                    w = form.word.casefold()
                    if _PG_TSQUERY_TOKEN_RE.match(w) and w not in _PG_RU_SHORT_STOPWORDS:
                        ts_tokens.add(w)

    # If the query has only short stopwords/tokens stripped by Snowball (e.g. "ок", "да"),
    # fall back to escaped ILIKE terms so recall stays intact without flooding multi-word queries.
    if not ts_tokens and not ilike_terms:
        for term in all_inputs:
            if term.strip():
                _add_ilike(term)

    ordered_ts = sorted(ts_tokens)
    if len(ordered_ts) > _MAX_PG_TS_TOKENS:
        ordered_ts = sorted(base_ts_tokens)[:_MAX_PG_TS_TOKENS]
    return ordered_ts, ilike_terms[:_MAX_PG_ILIKE_TERMS]


def _tokens(value: str) -> list[str]:
    normalized = normalize_text(value)
    return [_normalized_token(token) for token in TOKEN_PATTERN.findall(normalized)]


def _utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    try:
        return value.astimezone(UTC)
    except OverflowError as error:
        raise ValueError("timestamp is out of supported UTC range") from error


def _timestamp(value: datetime) -> float:
    normalized = _utc(value)
    return normalized.timestamp() if normalized is not None else 0.0


def _canonical_hash(value: Any) -> str:
    encoded = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _encode_cursor(value: dict[str, Any]) -> str:
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True).encode("utf-8")
    return base64.urlsafe_b64encode(encoded).decode("ascii").rstrip("=")


_BASE64URL_RE = re.compile(r"^[A-Za-z0-9_-]+$")
_SHA256_HEX_RE = re.compile(r"^[0-9a-f]{64}$")


def _decode_cursor(value: str) -> dict[str, Any]:
    if not isinstance(value, str) or not value or not _BASE64URL_RE.fullmatch(value):
        raise ValueError("invalid search cursor")
    try:
        padded = value + ("=" * (-len(value) % 4))
        raw = base64.urlsafe_b64decode(padded.encode("ascii"))
        if base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=") != value:
            raise ValueError("invalid search cursor")
        decoded = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as error:
        raise ValueError("invalid search cursor") from error
    if not isinstance(decoded, dict) or decoded.get("version") != 2:
        raise ValueError("unsupported search cursor")
    required = (
        "snapshot_id",
        "request_hash",
        "context_hash",
        "after_message_id",
        "after_revision_id",
    )
    if any(not isinstance(decoded.get(key), str) or not decoded[key] for key in required):
        raise ValueError("invalid search cursor")
    if not _SHA256_HEX_RE.fullmatch(decoded["request_hash"]) or not _SHA256_HEX_RE.fullmatch(
        decoded["context_hash"]
    ):
        raise ValueError("invalid search cursor")
    return decoded


def _utf16_offset_map(value: str) -> list[int]:
    """Return cumulative UTF-16 code-unit offsets for each Python codepoint index."""
    offsets = [0] * (len(value) + 1)
    units = 0
    for idx, ch in enumerate(value):
        units += 2 if ord(ch) > 0xFFFF else 1
        offsets[idx + 1] = units
    return offsets


def _can_canonically_compose(prefix: str, next_ch: str) -> bool:
    if unicodedata.combining(next_ch) != 0:
        return True
    combined = unicodedata.normalize("NFC", prefix + next_ch)
    separate = unicodedata.normalize("NFC", prefix) + unicodedata.normalize("NFC", next_ch)
    return combined != separate


def _folded_with_origins(value: str) -> tuple[str, list[tuple[int, int]]]:
    """Normalize (LF + NFC) and casefold text while preserving original codepoint spans."""
    chunks: list[str] = []
    origins: list[tuple[int, int]] = []
    length = len(value)
    idx = 0
    while idx < length:
        start = idx
        ch = value[idx]
        if ch == "\r":
            if idx + 1 < length and value[idx + 1] == "\n":
                idx += 2
            else:
                idx += 1
            chunks.append("\n")
            origins.append((start, idx))
            continue
        idx += 1
        while idx < length and _can_canonically_compose(value[start:idx], value[idx]):
            idx += 1
        segment = value[start:idx]
        folded = unicodedata.normalize("NFC", segment).casefold()
        for out_ch in folded:
            chunks.append(out_ch)
            origins.append((start, idx))
    return "".join(chunks), origins


@dataclass(frozen=True, slots=True)
class ArchiveSearchMatchSpan:
    start_codepoint: int
    end_codepoint: int
    start_utf16: int
    end_utf16: int
    exact_text: str
    exact_text_hash: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "start_codepoint": self.start_codepoint,
            "end_codepoint": self.end_codepoint,
            "start_utf16": self.start_utf16,
            "end_utf16": self.end_utf16,
            "exact_text": self.exact_text,
            "exact_text_hash": self.exact_text_hash,
        }


def find_literal_match_spans(
    source_text: str,
    normalized_query: str,
    *,
    max_spans: int = 5,
) -> list[ArchiveSearchMatchSpan]:
    """Find case-insensitive NFC-canonical matches mapped back to source_text codepoints."""
    needle = normalize_text(normalized_query).casefold()
    if not needle or not source_text:
        return []
    # Exact C-speed fast-reject: when source_text is already NFC with no CR, Python's
    # str.casefold() is mathematically identical to _folded_with_origins(source_text)[0].
    if (
        "\r" not in source_text
        and unicodedata.is_normalized("NFC", source_text)
        and needle not in source_text.casefold()
    ):
        return []
    folded, origins = _folded_with_origins(source_text)
    if not folded:
        return []
    utf16_offsets = _utf16_offset_map(source_text)
    spans: list[ArchiveSearchMatchSpan] = []
    pos = 0
    needle_len = len(needle)
    total_origins = len(origins)
    while len(spans) < max_spans:
        found = folded.find(needle, pos)
        if found == -1:
            break
        end_idx = found + needle_len - 1
        # Reject partial-character matches inside multi-char casefold expansions (e.g. 's' in 'ß').
        starts_at_boundary = found == 0 or origins[found - 1] != origins[found]
        ends_at_boundary = (
            end_idx + 1 == total_origins or origins[end_idx + 1] != origins[end_idx]
        )
        if not (starts_at_boundary and ends_at_boundary):
            pos = found + 1
            continue
        orig_start = origins[found][0]
        orig_end = origins[end_idx][1]
        exact = source_text[orig_start:orig_end]
        spans.append(
            ArchiveSearchMatchSpan(
                start_codepoint=orig_start,
                end_codepoint=orig_end,
                start_utf16=utf16_offsets[orig_start],
                end_utf16=utf16_offsets[orig_end],
                exact_text=exact,
                exact_text_hash=hashlib.sha256(exact.encode("utf-8")).hexdigest(),
            )
        )
        pos = found + needle_len
    return spans


@dataclass(frozen=True, slots=True)
class _DescendingText:
    value: str

    def __lt__(self, other: _DescendingText) -> bool:
        return self.value > other.value

    def __le__(self, other: _DescendingText) -> bool:
        return self.value >= other.value

    def __gt__(self, other: _DescendingText) -> bool:
        return self.value < other.value

    def __ge__(self, other: _DescendingText) -> bool:
        return self.value <= other.value


def _sender_identity_status(message: Message, participant: Participant | None) -> str:
    if participant is not None:
        return "resolved"
    if message.message_type == "service":
        return "service"
    return "unresolved"


@dataclass(frozen=True, slots=True)
class ArchiveSearchHit:
    message_id: str
    revision_id: str
    conversation_id: str
    sender_id: str | None
    sender_name: str
    sender_initials: str
    sender_identity_status: str
    sent_at: datetime
    text: str
    lexical_score: float
    exact_match: bool
    match_spans: list[ArchiveSearchMatchSpan] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "message_id": self.message_id,
            "revision_id": self.revision_id,
            "conversation_id": self.conversation_id,
            "sender_id": self.sender_id,
            "sender_name": self.sender_name,
            "sender_initials": self.sender_initials,
            "sender_identity_status": self.sender_identity_status,
            "sent_at": self.sent_at.isoformat(),
            "text": self.text,
            "score": self.lexical_score,
            "exact_match": self.exact_match,
            "match_spans": [span.as_dict() for span in self.match_spans],
        }


@dataclass(frozen=True, slots=True)
class ArchiveSearchPage:
    trace: RetrievalTrace | None
    hits: list[ArchiveSearchHit]
    snapshot_id: str | None
    snapshot_manifest_hash: str | None
    status: str
    status_message: str | None
    effective_mode: str
    strategy: str
    policy_version: str
    normalization_policy: str
    index_status: str
    scan_order: str
    snapshot_message_count: int
    indexed_revision_count: int | None
    scanned_message_count: int | None
    scan_cap: int | None
    scan_complete: bool
    candidate_count: int
    candidate_cap: int
    phrase_cap: int
    lexical_candidate_count: int
    phrase_candidate_count: int
    candidate_set_complete: bool
    truncation_reasons: list[str]
    warnings: list[str]
    filters: dict[str, Any]
    has_more: bool
    next_cursor: str | None
    page_size: int


class ArchiveSearchRestartRequired(ValueError):
    """The candidate sequence changed after the previous page was issued."""


class ArchiveSearchService:
    def __init__(self, session: Session) -> None:
        self.session = session

    def facets(self, corpus_id: str, snapshot_id: str | None = None) -> dict[str, Any]:
        payload, _etag = self.facets_with_etag(corpus_id, snapshot_id=snapshot_id)
        return payload

    def facets_cache_spec(
        self, corpus_id: str, snapshot_id: str | None = None
    ) -> CachedJsonSpec:
        snapshot = self._snapshot(corpus_id, snapshot_id, explicit_required=snapshot_id is not None)
        if snapshot is None:
            raise LookupError("corpus has no imported snapshot")
        bypass = has_uncommitted_writes(self.session)
        epochs = read_snapshot_epochs(self.session, corpus_id, snapshot)
        etag_parts = (corpus_id, snapshot.id, epochs.facets)
        etag = build_weak_etag("archive-search-facets-v1", *etag_parts)
        cache_key = ("archive-search-facets-v1", db_cache_identity(self.session), etag_parts)
        return CachedJsonSpec(
            cache_key=cache_key,
            etag=etag,
            bypass_cache=bypass,
            producer=lambda: self._compute_facets(corpus_id, snapshot),
            verify_commit=lambda: (
                read_snapshot_epochs(self.session, corpus_id, snapshot).facets == epochs.facets
            ),
            l2_session=self.session,
            l2_corpus_id=corpus_id,
            l2_snapshot_id=snapshot.id,
            l2_namespace="archive-search-facets-v1",
            l2_key_parts=etag_parts,
        )

    def facets_with_etag(
        self, corpus_id: str, snapshot_id: str | None = None
    ) -> tuple[dict[str, Any], str]:
        spec = self.facets_cache_spec(corpus_id, snapshot_id=snapshot_id)
        return resolve_cached_json_dict(spec), spec.etag

    def _compute_facets(self, corpus_id: str, snapshot: CorpusSnapshot) -> dict[str, Any]:
        participants = self.session.execute(
            select(Participant.id, Participant.display_name)
            .join(Message, Message.sender_id == Participant.id)
            .join(Conversation, Conversation.id == Message.conversation_id)
            .join(SnapshotMessageRevision, SnapshotMessageRevision.message_id == Message.id)
            .join(MessageRevision, MessageRevision.id == SnapshotMessageRevision.revision_id)
            .where(
                SnapshotMessageRevision.snapshot_id == snapshot.id,
                Conversation.corpus_id == corpus_id,
                Participant.corpus_id == corpus_id,
                MessageRevision.message_id == Message.id,
            )
            .distinct()
            .order_by(Participant.display_name, Participant.id)
        ).all()
        conversations = self.session.execute(
            select(Conversation.id, Conversation.title, func.count(Message.id))
            .join(Message, Message.conversation_id == Conversation.id)
            .join(SnapshotMessageRevision, SnapshotMessageRevision.message_id == Message.id)
            .join(MessageRevision, MessageRevision.id == SnapshotMessageRevision.revision_id)
            .where(
                SnapshotMessageRevision.snapshot_id == snapshot.id,
                Conversation.corpus_id == corpus_id,
                MessageRevision.message_id == Message.id,
            )
            .group_by(Conversation.id, Conversation.title)
            .order_by(Conversation.title, Conversation.id)
        ).all()
        date_row = self.session.execute(
            select(func.min(Message.sent_at), func.max(Message.sent_at))
            .join(Conversation, Conversation.id == Message.conversation_id)
            .join(SnapshotMessageRevision, SnapshotMessageRevision.message_id == Message.id)
            .join(MessageRevision, MessageRevision.id == SnapshotMessageRevision.revision_id)
            .where(
                SnapshotMessageRevision.snapshot_id == snapshot.id,
                Conversation.corpus_id == corpus_id,
                MessageRevision.message_id == Message.id,
            )
        ).one()
        min_sent_at, max_sent_at = date_row
        return {
            "snapshot_id": snapshot.id,
            "snapshot_manifest_hash": snapshot.manifest_hash,
            "participants": [
                {"id": participant_id, "display_name": display_name}
                for participant_id, display_name in participants
            ],
            "conversations": [
                {"id": conversation_id, "title": title, "message_count": count}
                for conversation_id, title, count in conversations
            ],
            "date_bounds": {
                "min_sent_at": _utc(min_sent_at).isoformat() if min_sent_at else None,
                "max_sent_at": _utc(max_sent_at).isoformat() if max_sent_at else None,
            },
        }

    def search_page(
        self,
        corpus_id: str,
        query: str,
        *,
        mode: str = "lexical",
        limit: int = 20,
        candidate_cap: int = 2_000,
        participant_id: str | None = None,
        conversation_id: str | None = None,
        date_from: datetime | None = None,
        date_to_exclusive: datetime | None = None,
        snapshot_id: str | None = None,
        cursor: str | None = None,
        preview: bool = False,
    ) -> ArchiveSearchPage:
        """Return one page of hits; `preview` neither pages nor stores a `RetrievalTrace`."""
        if preview and cursor is not None:
            raise ValueError("a preview has no further pages")
        if mode not in {"lexical", "phrase"}:
            raise ValueError("mode must be lexical or phrase")
        if not 1 <= limit <= 100:
            raise ValueError("limit must be between 1 and 100")
        if not 1 <= candidate_cap <= 10_000:
            raise ValueError("candidate_cap must be between 1 and 10000")
        phrase_cap = PHRASE_CANDIDATE_CAP
        if preview:
            phrase_cap = PREVIEW_CANDIDATE_CAP
            candidate_cap = min(candidate_cap, PREVIEW_CANDIDATE_CAP)

        cursor_payload = _decode_cursor(cursor) if cursor is not None else None
        if cursor_payload is not None:
            if snapshot_id and snapshot_id != cursor_payload["snapshot_id"]:
                raise ArchiveSearchRestartRequired(
                    "the selected snapshot changed; restart the search"
                )
            snapshot_id = cursor_payload["snapshot_id"]

        self._validate_filters(
            corpus_id,
            participant_id=participant_id,
            conversation_id=conversation_id,
            date_from=date_from,
            date_to_exclusive=date_to_exclusive,
        )
        filters = {
            "participant_id": participant_id,
            "conversation_id": conversation_id,
            "date_from": _utc(date_from).isoformat() if date_from else None,
            "date_to_exclusive": (
                _utc(date_to_exclusive).isoformat() if date_to_exclusive else None
            ),
        }

        snapshot = self._snapshot(
            corpus_id,
            snapshot_id,
            explicit_required=snapshot_id is not None,
            from_cursor=cursor_payload is not None,
        )
        if snapshot is None:
            return self._unavailable_page(
                "No imported snapshot is available for this corpus.",
                mode=mode,
                candidate_cap=candidate_cap,
                limit=limit,
                filters=filters,
            )

        normalized_query = normalize_text(query).strip()
        snapshot_message_count = self._snapshot_message_count(corpus_id, snapshot)
        if not normalized_query:
            if cursor_payload is not None:
                raise ArchiveSearchRestartRequired(
                    "the search query changed; restart the search"
                )
            return ArchiveSearchPage(
                trace=None,
                hits=[],
                snapshot_id=snapshot.id,
                snapshot_manifest_hash=snapshot.manifest_hash,
                status="empty_query",
                status_message="Enter a search term.",
                effective_mode=mode,
                strategy="not_started",
                policy_version=SEARCH_POLICY_VERSION,
                normalization_policy=NORMALIZATION_POLICY,
                index_status="not_checked",
                scan_order=SCAN_ORDER_POLICY,
                snapshot_message_count=snapshot_message_count,
                indexed_revision_count=None,
                scanned_message_count=0,
                scan_cap=None,
                scan_complete=True,
                candidate_count=0,
                candidate_cap=candidate_cap,
                phrase_cap=phrase_cap,
                lexical_candidate_count=0,
                phrase_candidate_count=0,
                candidate_set_complete=True,
                truncation_reasons=[],
                warnings=[],
                filters=filters,
                has_more=False,
                next_cursor=None,
                page_size=limit,
            )

        base_statement = self._base_statement(
            corpus_id,
            snapshot.id,
            participant_id=participant_id,
            conversation_id=conversation_id,
            date_from=date_from,
            date_to_exclusive=date_to_exclusive,
        )
        dialect = self.session.get_bind().dialect.name
        query_terms = _tokens(normalized_query)
        effective_mode = (
            "phrase"
            if mode == "phrase"
            else ("substring_fallback" if not query_terms else "lexical")
        )
        requires_python_casefold = normalized_query.casefold() != normalized_query.lower()
        use_postgres_indexed_lexical = (
            dialect == "postgresql"
            and mode == "lexical"
            and bool(query_terms)
            and not requires_python_casefold
        )
        use_postgres_indexed_phrase = (
            dialect == "postgresql"
            and not use_postgres_indexed_lexical
            and len(normalized_query) >= 3
            and not requires_python_casefold
        )
        active_normalization_policy = (
            POSTGRES_INDEXED_NORMALIZATION_POLICY
            if (use_postgres_indexed_lexical or use_postgres_indexed_phrase)
            else NORMALIZATION_POLICY
        )
        request_hash = _canonical_hash(
            {
                "policy": SEARCH_POLICY_VERSION,
                "normalization": active_normalization_policy,
                "scan_order": SCAN_ORDER_POLICY,
                "corpus_id": corpus_id,
                "snapshot_id": snapshot.id,
                "snapshot_manifest_hash": snapshot.manifest_hash,
                "query": normalized_query,
                "mode": mode,
                "effective_mode": effective_mode,
                "filters": filters,
                "candidate_cap": candidate_cap,
                "phrase_cap": phrase_cap,
            }
        )
        if cursor_payload is not None and cursor_payload["request_hash"] != request_hash:
            raise ArchiveSearchRestartRequired(
                "the search parameters changed; restart the search"
            )

        if use_postgres_indexed_lexical:
            build = self._postgres_candidates(
                base_statement,
                corpus_id,
                snapshot,
                normalized_query,
                query_terms,
                candidate_cap=candidate_cap,
                phrase_cap=phrase_cap,
            )
        elif use_postgres_indexed_phrase:
            build = self._postgres_phrase_candidates(
                base_statement,
                corpus_id,
                snapshot,
                normalized_query,
                phrase_cap=phrase_cap,
            )
        else:
            build = self._bounded_scan_candidates(
                base_statement,
                normalized_query,
                query_terms,
                mode=mode,
                candidate_cap=candidate_cap,
                phrase_cap=phrase_cap,
                strategy_prefix="postgres" if dialect == "postgresql" else "sqlite",
            )

        if build["status"] == "unavailable":
            if cursor_payload is not None:
                raise ArchiveSearchRestartRequired(
                    "the search index availability changed; restart the search"
                )
            return self._unavailable_page(
                build["status_message"],
                mode=effective_mode,
                candidate_cap=candidate_cap,
                limit=limit,
                snapshot_id=snapshot.id,
                snapshot_manifest_hash=snapshot.manifest_hash,
                snapshot_message_count=snapshot_message_count,
                strategy=build["strategy"],
                index_status=build["index_status"],
                normalization_policy=active_normalization_policy,
                filters=filters,
            )

        candidates: list[ArchiveSearchHit] = build["hits"]
        candidate_set_hash = _canonical_hash(
            [
                [
                    hit.message_id,
                    hit.revision_id,
                    round(hit.lexical_score, 12),
                    _utc(hit.sent_at).isoformat() if _utc(hit.sent_at) else None,
                    hit.exact_match,
                ]
                for hit in candidates
            ]
        )
        context_hash = _canonical_hash(
            {
                "request_hash": request_hash,
                "strategy": build["strategy"],
                "index_status": build["index_status"],
                "candidate_set_hash": candidate_set_hash,
            }
        )

        start_index = 0
        if cursor_payload is not None:
            if cursor_payload["context_hash"] != context_hash:
                raise ArchiveSearchRestartRequired(
                    "the search candidate set changed; restart the search"
                )
            after = next(
                (
                    index
                    for index, hit in enumerate(candidates)
                    if hit.message_id == cursor_payload["after_message_id"]
                    and hit.revision_id == cursor_payload["after_revision_id"]
                ),
                None,
            )
            if after is None:
                raise ArchiveSearchRestartRequired(
                    "the previous result is no longer in the candidate set; restart the search"
                )
            start_index = after + 1

        page_hits = candidates[start_index : start_index + limit]
        has_more = start_index + len(page_hits) < len(candidates)
        next_cursor = None
        if has_more and page_hits and not preview:
            last_hit = page_hits[-1]
            next_cursor = _encode_cursor(
                {
                    "version": 2,
                    "snapshot_id": snapshot.id,
                    "request_hash": request_hash,
                    "context_hash": context_hash,
                    "after_message_id": last_hit.message_id,
                    "after_revision_id": last_hit.revision_id,
                }
            )

        truncation_reasons: list[str] = []
        if not build["scan_complete"]:
            truncation_reasons.append("scan_cap_reached")
        if build["lexical_truncated"]:
            truncation_reasons.append("lexical_candidate_cap_reached")
        if build["phrase_truncated"]:
            truncation_reasons.append("phrase_candidate_cap_reached")

        candidate_set_complete = not truncation_reasons
        status = "complete" if candidate_set_complete else "partial"

        warnings: list[str] = []
        status_parts: list[str] = []
        if not candidate_set_complete:
            warnings.extend(truncation_reasons)
            status_parts.append(
                "Results are bounded by the candidate or scan limit. "
                "Absence of hits does not prove absence in the archive; "
                "refine the query or filters to narrow the search."
            )
        if effective_mode == "substring_fallback":
            warnings.append("no_lexical_terms_substring_fallback")
            status_parts.append(
                "No lexical terms were found. The search used exact substring matching."
            )
        status_message = " ".join(status_parts) if status_parts else None

        trace = None if preview else RetrievalTrace(
            corpus_id=corpus_id,
            snapshot_id=snapshot.id,
            snapshot_identity_status="EXPLICIT",
            snapshot_identity_provenance={
                "basis": "selected_snapshot_at_query_time",
                "snapshot_id": snapshot.id,
                "snapshot_manifest_hash": snapshot.manifest_hash,
            },
            query=normalized_query,
            strategy=build["strategy"],
            language="ru",
            filters={
                **filters,
                "mode": mode,
                "effective_mode": effective_mode,
                "candidate_cap": candidate_cap,
                "phrase_cap": phrase_cap,
                "candidate_set_hash": candidate_set_hash,
                "search_policy": SEARCH_POLICY_VERSION,
                "normalization_policy": active_normalization_policy,
                "status": status,
                "truncation_reasons": truncation_reasons,
                "warnings": warnings,
            },
            candidate_count=len(candidates),
            returned_count=len(page_hits),
            coverage=1.0 if candidate_set_complete else 0.0,
            result_refs=[
                {
                    "object_type": "message",
                    "object_id": hit.message_id,
                    "revision_id": hit.revision_id,
                    "score": hit.lexical_score,
                }
                for hit in page_hits
            ],
        )
        if trace is not None:
            self.session.add(trace)
            self.session.commit()
        return ArchiveSearchPage(
            trace=trace,
            hits=page_hits,
            snapshot_id=snapshot.id,
            snapshot_manifest_hash=snapshot.manifest_hash,
            status=status,
            status_message=status_message,
            effective_mode=effective_mode,
            strategy=build["strategy"],
            policy_version=SEARCH_POLICY_VERSION,
            normalization_policy=active_normalization_policy,
            index_status=build["index_status"],
            scan_order=SCAN_ORDER_POLICY,
            snapshot_message_count=snapshot_message_count,
            indexed_revision_count=build["indexed_revision_count"],
            scanned_message_count=build["scanned_message_count"],
            scan_cap=build["scan_cap"],
            scan_complete=build["scan_complete"],
            candidate_count=len(candidates),
            candidate_cap=candidate_cap,
            phrase_cap=phrase_cap,
            lexical_candidate_count=build["lexical_candidate_count"],
            phrase_candidate_count=build["phrase_candidate_count"],
            candidate_set_complete=candidate_set_complete,
            truncation_reasons=truncation_reasons,
            warnings=warnings,
            filters=filters,
            has_more=has_more,
            next_cursor=next_cursor,
            page_size=limit,
        )

    def _snapshot(
        self,
        corpus_id: str,
        snapshot_id: str | None,
        *,
        explicit_required: bool = False,
        from_cursor: bool = False,
    ) -> CorpusSnapshot | None:
        snapshot = (
            self.session.get(CorpusSnapshot, snapshot_id)
            if snapshot_id
            else self.session.scalar(
                select(CorpusSnapshot)
                .where(CorpusSnapshot.corpus_id == corpus_id)
                .order_by(CorpusSnapshot.created_at.desc(), CorpusSnapshot.id.desc())
            )
        )
        if snapshot is None:
            if from_cursor:
                raise ArchiveSearchRestartRequired(
                    "the search snapshot is no longer available; restart the search"
                )
            if explicit_required:
                raise ValueError("snapshot not found")
            return None
        if snapshot.corpus_id != corpus_id:
            if from_cursor:
                raise ArchiveSearchRestartRequired(
                    "the search snapshot belongs to another corpus; restart the search"
                )
            raise ValueError("snapshot does not belong to corpus")
        return snapshot

    def _validate_filters(
        self,
        corpus_id: str,
        *,
        participant_id: str | None,
        conversation_id: str | None,
        date_from: datetime | None,
        date_to_exclusive: datetime | None,
    ) -> None:
        if participant_id:
            participant = self.session.get(Participant, participant_id)
            if participant is None or participant.corpus_id != corpus_id:
                raise ValueError("participant does not belong to corpus")
        if conversation_id:
            conversation = self.session.get(Conversation, conversation_id)
            if conversation is None or conversation.corpus_id != corpus_id:
                raise ValueError("conversation does not belong to corpus")
        start_utc = _utc(date_from)
        end_utc = _utc(date_to_exclusive)
        if date_from is not None and start_utc is None:
            raise ValueError("date_from is invalid")
        if date_to_exclusive is not None and end_utc is None:
            raise ValueError("date_to_exclusive is invalid")
        if start_utc is not None and end_utc is not None and start_utc >= end_utc:
            raise ValueError("date_to_exclusive must be later than date_from")

    def _base_statement(
        self,
        corpus_id: str,
        snapshot_id: str,
        *,
        participant_id: str | None,
        conversation_id: str | None,
        date_from: datetime | None,
        date_to_exclusive: datetime | None,
    ):
        statement = (
            select(Message, MessageRevision, Participant)
            .join(Conversation, Conversation.id == Message.conversation_id)
            .join(SnapshotMessageRevision, SnapshotMessageRevision.message_id == Message.id)
            .join(MessageRevision, MessageRevision.id == SnapshotMessageRevision.revision_id)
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
                MessageRevision.message_id == Message.id,
            )
        )
        if participant_id:
            statement = statement.where(Message.sender_id == participant_id)
        if conversation_id:
            statement = statement.where(Message.conversation_id == conversation_id)
        if date_from:
            statement = statement.where(Message.sent_at >= _utc(date_from))
        if date_to_exclusive:
            statement = statement.where(Message.sent_at < _utc(date_to_exclusive))
        return statement

    def _postgres_ready_indexes(self) -> set[str]:
        return set(
            self.session.execute(
                text(
                    "SELECT c.relname "
                    "FROM pg_index i "
                    "JOIN pg_class c ON c.oid = i.indexrelid "
                    "JOIN pg_class t ON t.oid = i.indrelid "
                    "JOIN pg_namespace n ON n.oid = t.relnamespace "
                    "WHERE n.nspname = current_schema() "
                    "AND t.relname = 'message_revisions' "
                    "AND i.indisvalid AND i.indisready"
                )
            ).scalars()
        )

    def _snapshot_message_count(self, corpus_id: str, snapshot: CorpusSnapshot) -> int:
        bypass = has_uncommitted_writes(self.session)
        base_epoch = read_snapshot_epochs(self.session, corpus_id, snapshot).base
        cache_key = ("snap-msg-count-v1", db_cache_identity(self.session), base_epoch)
        return int(
            SNAPSHOT_COUNT_CACHE.get_or_compute(
                cache_key,
                lambda: int(
                    self.session.scalar(
                        select(func.count())
                        .select_from(SnapshotMessageRevision)
                        .join(Message, Message.id == SnapshotMessageRevision.message_id)
                        .join(Conversation, Conversation.id == Message.conversation_id)
                        .join(
                            MessageRevision,
                            MessageRevision.id == SnapshotMessageRevision.revision_id,
                        )
                        .where(
                            SnapshotMessageRevision.snapshot_id == snapshot.id,
                            Conversation.corpus_id == corpus_id,
                            MessageRevision.message_id == Message.id,
                        )
                    )
                    or 0
                ),
                bypass=bypass,
                verify_commit=lambda: (
                    read_snapshot_epochs(self.session, corpus_id, snapshot).base == base_epoch
                ),
            )
        )

    def _snapshot_revision_count(
        self, corpus_id: str, snapshot: CorpusSnapshot | str
    ) -> int:
        snapshot_obj = (
            self.session.get(CorpusSnapshot, snapshot) if isinstance(snapshot, str) else snapshot
        )
        snapshot_id = snapshot if isinstance(snapshot, str) else snapshot.id
        if snapshot_obj is None:
            return 0
        bypass = has_uncommitted_writes(self.session)
        base_epoch = read_snapshot_epochs(self.session, corpus_id, snapshot_obj).base
        cache_key = ("snap-rev-count-v1", db_cache_identity(self.session), base_epoch)
        return int(
            SNAPSHOT_COUNT_CACHE.get_or_compute(
                cache_key,
                lambda: int(
                    self.session.scalar(
                        select(func.count(func.distinct(SnapshotMessageRevision.revision_id)))
                        .join(Message, Message.id == SnapshotMessageRevision.message_id)
                        .join(Conversation, Conversation.id == Message.conversation_id)
                        .join(
                            MessageRevision,
                            MessageRevision.id == SnapshotMessageRevision.revision_id,
                        )
                        .where(
                            SnapshotMessageRevision.snapshot_id == snapshot_id,
                            Conversation.corpus_id == corpus_id,
                            MessageRevision.message_id == Message.id,
                        )
                    )
                    or 0
                ),
                bypass=bypass,
                verify_commit=lambda: (
                    read_snapshot_epochs(self.session, corpus_id, snapshot_obj).base == base_epoch
                ),
            )
        )

    def _build_hit(
        self,
        message: Message,
        revision: MessageRevision,
        participant: Participant | None,
        *,
        score: float,
        match_spans: list[ArchiveSearchMatchSpan],
    ) -> ArchiveSearchHit:
        name = sender_display_name(message, participant)
        return ArchiveSearchHit(
            message_id=message.id,
            revision_id=revision.id,
            conversation_id=message.conversation_id,
            sender_id=participant.id if participant is not None else None,
            sender_name=name,
            sender_initials=initials(name),
            sender_identity_status=_sender_identity_status(message, participant),
            sent_at=message.sent_at,
            text=revision.text,
            lexical_score=score,
            exact_match=bool(match_spans),
            match_spans=match_spans,
        )

    def _postgres_candidates(
        self,
        base_statement,
        corpus_id: str,
        snapshot: CorpusSnapshot,
        query: str,
        query_terms: list[str],
        *,
        candidate_cap: int,
        phrase_cap: int = PHRASE_CANDIDATE_CAP,
    ) -> dict[str, Any]:
        required_indexes = {
            "ix_message_revisions_fts_ru",
            "ix_message_revisions_text_trgm",
        }
        if not required_indexes.issubset(self._postgres_ready_indexes()):
            return {
                "status": "unavailable",
                "status_message": (
                    "PostgreSQL search indexes are missing or not ready. "
                    "Apply database migrations."
                ),
                "strategy": "postgres-index-unavailable",
                "index_status": "missing_required_indexes",
            }

        raw_terms = [m.group(0) for m in TOKEN_PATTERN.finditer(normalize_text(query))]
        ts_tokens, ilike_terms = _expand_pg_russian_lexemes(raw_terms, query_terms)
        vector = func.to_tsvector("russian", MessageRevision.text)
        clauses = []
        if ts_tokens:
            query_expression = func.to_tsquery("russian", " | ".join(ts_tokens))
            rank = func.ts_rank_cd(vector, query_expression)
            clauses.append(vector.op("@@")(query_expression))
        else:
            rank = literal(0.0)
        for term in ilike_terms:
            clauses.append(MessageRevision.text.ilike(f"%{_escape_like(term)}%", escape="\\"))

        if clauses:
            lexical_rows = self.session.execute(
                base_statement.add_columns(rank)
                .where(or_(*clauses))
                .order_by(rank.desc(), Message.sent_at.asc(), Message.id.asc())
                .limit(candidate_cap + 1)
            ).all()
        else:
            query_expression = func.plainto_tsquery("russian", query)
            rank = func.ts_rank_cd(vector, query_expression)
            lexical_rows = self.session.execute(
                base_statement.add_columns(rank)
                .where(vector.op("@@")(query_expression))
                .order_by(rank.desc(), Message.sent_at.asc(), Message.id.asc())
                .limit(candidate_cap + 1)
            ).all()
        lexical_truncated = len(lexical_rows) > candidate_cap
        lexical_rows = lexical_rows[:candidate_cap]

        escaped_query = _escape_like(query)
        phrase_rows = self.session.execute(
            base_statement.where(MessageRevision.text.ilike(f"%{escaped_query}%", escape="\\"))
            .order_by(Message.sent_at.asc(), Message.id.asc())
            .limit(phrase_cap + 1)
        ).all()
        phrase_truncated = len(phrase_rows) > phrase_cap
        phrase_rows = phrase_rows[:phrase_cap]

        # Score GIN/trigram candidates with exact pymorphy3 TF-IDF + literal bonus matching
        # SQLite's _bounded_scan_candidates semantics while enforcing exact NFC spans.
        indexed_revision_count = self._snapshot_revision_count(corpus_id, snapshot)
        query_set = set(query_terms)
        candidate_records: dict[
            str,
            tuple[
                Message,
                MessageRevision,
                Participant | None,
                Counter[str],
                list[str],
                list[ArchiveSearchMatchSpan],
            ],
        ] = {}
        document_frequency: Counter[str] = Counter()

        for message, revision, participant, _rank_score in lexical_rows:
            spans = find_literal_match_spans(revision.text, query)
            frequencies = Counter(_tokens(revision.text)) if query_set else Counter()
            matched_terms = sorted(query_set.intersection(frequencies)) if query_set else []
            if not matched_terms and not spans:
                continue
            candidate_records[message.id] = (
                message,
                revision,
                participant,
                frequencies,
                matched_terms,
                spans,
            )
            for term in matched_terms:
                document_frequency[term] += 1

        for message, revision, participant in phrase_rows:
            if message.id in candidate_records:
                continue
            spans = find_literal_match_spans(revision.text, query)
            if not spans:
                continue
            frequencies = Counter(_tokens(revision.text)) if query_set else Counter()
            matched_terms = sorted(query_set.intersection(frequencies)) if query_set else []
            candidate_records[message.id] = (
                message,
                revision,
                participant,
                frequencies,
                matched_terms,
                spans,
            )
            for term in matched_terms:
                document_frequency[term] += 1

        total_documents = max(indexed_revision_count, len(candidate_records), 1)
        hits: list[ArchiveSearchHit] = []
        for (
            message,
            revision,
            participant,
            frequencies,
            matched_terms,
            spans,
        ) in candidate_records.values():
            score = sum(
                (1 + math.log(frequencies[term]))
                * math.log(1 + total_documents / (1 + document_frequency[term]))
                for term in matched_terms
            )
            if spans:
                score += 3.0
            hits.append(
                self._build_hit(
                    message,
                    revision,
                    participant,
                    score=score,
                    match_spans=spans,
                )
            )
        ordered = sorted(
            hits,
            key=lambda hit: (
                -hit.lexical_score,
                _utc(hit.sent_at) or datetime.min.replace(tzinfo=UTC),
                hit.message_id,
            ),
        )
        return {
            "status": "ready",
            "hits": ordered,
            "strategy": "postgres-fts-trigram-v2",
            "index_status": "gin_ready",
            "indexed_revision_count": indexed_revision_count,
            "scanned_message_count": None,
            "scan_cap": None,
            "scan_complete": True,
            "lexical_candidate_count": len(lexical_rows) + int(lexical_truncated),
            "phrase_candidate_count": len(phrase_rows) + int(phrase_truncated),
            "lexical_truncated": lexical_truncated,
            "phrase_truncated": phrase_truncated,
        }

    def _postgres_phrase_candidates(
        self,
        base_statement,
        corpus_id: str,
        snapshot: CorpusSnapshot,
        query: str,
        *,
        phrase_cap: int = PHRASE_CANDIDATE_CAP,
    ) -> dict[str, Any]:
        required_indexes = {"ix_message_revisions_text_trgm"}
        if not required_indexes.issubset(self._postgres_ready_indexes()):
            return {
                "status": "unavailable",
                "status_message": (
                    "PostgreSQL phrase-search index is missing or not ready. "
                    "Apply database migrations."
                ),
                "strategy": "postgres-index-unavailable",
                "index_status": "missing_required_indexes",
            }
        escaped_query = query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        rows = self.session.execute(
            base_statement.where(MessageRevision.text.ilike(f"%{escaped_query}%", escape="\\"))
            .order_by(Message.sent_at.asc(), Message.id.asc())
            .limit(phrase_cap + 1)
        ).all()
        truncated = len(rows) > phrase_cap
        rows = rows[:phrase_cap]
        hits = []
        for message, revision, participant in rows:
            spans = find_literal_match_spans(revision.text, query)
            if not spans:
                continue
            hits.append(
                self._build_hit(
                    message,
                    revision,
                    participant,
                    score=1.0,
                    match_spans=spans,
                )
            )
        return {
            "status": "ready",
            "hits": hits,
            "strategy": "postgres-trigram-phrase-v1",
            "index_status": "gin_ready",
            "indexed_revision_count": self._snapshot_revision_count(corpus_id, snapshot),
            "scanned_message_count": None,
            "scan_cap": None,
            "scan_complete": True,
            "lexical_candidate_count": 0,
            "phrase_candidate_count": len(rows) + int(truncated),
            "lexical_truncated": False,
            "phrase_truncated": truncated,
        }

    def _bounded_scan_candidates(
        self,
        base_statement,
        query: str,
        query_terms: list[str],
        *,
        mode: str,
        candidate_cap: int,
        phrase_cap: int = PHRASE_CANDIDATE_CAP,
        strategy_prefix: str,
    ) -> dict[str, Any]:
        ordered_base = base_statement.order_by(Message.sent_at.asc(), Message.id.asc())
        scan_statement = ordered_base.limit(SQLITE_SCAN_CAP + 1)
        query_set = set(query_terms)
        document_frequency: Counter[str] = Counter()
        phrase_rows: list[
            tuple[
                Message,
                MessageRevision,
                Participant | None,
                list[ArchiveSearchMatchSpan],
                dict[str, int],
            ]
        ] = []
        # Single-pass fast path keeps matched term counts in memory up to a bounded cap;
        # falls back to a second pass only if matched documents exceed single_pass_cap.
        single_pass_cap = max(candidate_cap * 4, 20_000)
        single_pass_matches: list[
            tuple[
                Message,
                MessageRevision,
                Participant | None,
                dict[str, int],
                list[ArchiveSearchMatchSpan],
            ]
        ] = []
        single_pass_overflow = False
        lexical_count = 0
        phrase_count = 0
        scanned_count = 0
        scan_complete = True
        total_documents = 0

        for row_index, row in enumerate(
            self.session.execute(scan_statement.execution_options(yield_per=1_000))
        ):
            if row_index >= SQLITE_SCAN_CAP:
                scan_complete = False
                break
            message, revision, participant = row
            scanned_count += 1
            total_documents += 1
            matched_term_counts: dict[str, int] = {}
            if mode == "lexical" and query_terms:
                frequencies = Counter(_tokens(revision.text))
                matched_terms = sorted(query_set.intersection(frequencies))
                if matched_terms:
                    lexical_count += 1
                    for term in matched_terms:
                        document_frequency[term] += 1
                        matched_term_counts[term] = frequencies[term]
            spans = find_literal_match_spans(revision.text, query)
            if matched_term_counts and not single_pass_overflow:
                if len(single_pass_matches) < single_pass_cap:
                    single_pass_matches.append(
                        (message, revision, participant, matched_term_counts, spans)
                    )
                else:
                    single_pass_overflow = True
                    single_pass_matches.clear()
            if spans:
                phrase_count += 1
                if phrase_count <= phrase_cap:
                    phrase_rows.append((message, revision, participant, spans, matched_term_counts))

        phrase_truncated = phrase_count > phrase_cap
        lexical_truncated = False
        lexical_hits: list[ArchiveSearchHit] = []
        if mode == "lexical" and query_terms:
            idf_by_term = {
                term: math.log(1 + total_documents / (1 + document_frequency[term]))
                for term in query_set
            }
            if not single_pass_overflow:

                def scored_hits():
                    for message, revision, participant, term_counts, spans in single_pass_matches:
                        score = sum(
                            (1 + math.log(count)) * idf_by_term[term]
                            for term, count in term_counts.items()
                        )
                        if spans:
                            score += 3.0
                        yield self._build_hit(
                            message,
                            revision,
                            participant,
                            score=score,
                            match_spans=spans,
                        )
            else:
                lexical_count = 0

                def scored_hits():
                    nonlocal lexical_count
                    second_pass = ordered_base.limit(scanned_count)
                    rows = self.session.execute(second_pass.execution_options(yield_per=1_000))
                    for message, revision, participant in rows:
                        frequencies = Counter(_tokens(revision.text))
                        matched_terms = sorted(query_set.intersection(frequencies))
                        if not matched_terms:
                            continue
                        lexical_count += 1
                        score = sum(
                            (1 + math.log(frequencies[term])) * idf_by_term[term]
                            for term in matched_terms
                        )
                        spans = find_literal_match_spans(revision.text, query)
                        if spans:
                            score += 3.0
                        yield self._build_hit(
                            message,
                            revision,
                            participant,
                            score=score,
                            match_spans=spans,
                        )

            lexical_hits = heapq.nlargest(
                candidate_cap,
                scored_hits(),
                key=lambda hit: (
                    hit.lexical_score,
                    -_timestamp(hit.sent_at),
                    _DescendingText(hit.message_id),
                ),
            )
            lexical_truncated = lexical_count > candidate_cap

        hits_by_message: dict[str, ArchiveSearchHit] = {
            hit.message_id: hit for hit in lexical_hits
        }
        for message, revision, participant, spans, matched_term_counts in phrase_rows:
            if mode == "phrase":
                score = 1.0
            else:
                score = (
                    sum(
                        (1 + math.log(count))
                        * math.log(1 + total_documents / (1 + document_frequency[term]))
                        for term, count in matched_term_counts.items()
                    )
                    + 3.0
                )
            hits_by_message[message.id] = self._build_hit(
                message,
                revision,
                participant,
                score=score,
                match_spans=spans,
            )

        ordered = sorted(
            hits_by_message.values(),
            key=(
                (
                    lambda hit: (
                        _utc(hit.sent_at) or datetime.min.replace(tzinfo=UTC),
                        hit.message_id,
                    )
                )
                if mode == "phrase"
                else (
                    lambda hit: (
                        -hit.lexical_score,
                        _utc(hit.sent_at) or datetime.min.replace(tzinfo=UTC),
                        hit.message_id,
                    )
                )
            ),
        )
        return {
            "status": "ready",
            "hits": ordered,
            "strategy": (
                f"{strategy_prefix}-bounded-phrase-v2"
                if mode == "phrase" or not query_terms
                else f"{strategy_prefix}-bounded-lexical-v2"
            ),
            "index_status": "bounded_scan",
            "indexed_revision_count": None,
            "scanned_message_count": scanned_count,
            "scan_cap": SQLITE_SCAN_CAP,
            "scan_complete": scan_complete,
            "lexical_candidate_count": lexical_count,
            "phrase_candidate_count": phrase_count,
            "lexical_truncated": lexical_truncated,
            "phrase_truncated": phrase_truncated,
        }

    def _unavailable_page(
        self,
        message: str,
        *,
        mode: str,
        candidate_cap: int,
        limit: int,
        snapshot_id: str | None = None,
        snapshot_manifest_hash: str | None = None,
        snapshot_message_count: int = 0,
        strategy: str = "unavailable",
        index_status: str = "unavailable",
        normalization_policy: str = NORMALIZATION_POLICY,
        filters: dict[str, Any] | None = None,
    ) -> ArchiveSearchPage:
        return ArchiveSearchPage(
            trace=None,
            hits=[],
            snapshot_id=snapshot_id,
            snapshot_manifest_hash=snapshot_manifest_hash,
            status="unavailable",
            status_message=message,
            effective_mode=mode,
            strategy=strategy,
            policy_version=SEARCH_POLICY_VERSION,
            normalization_policy=normalization_policy,
            index_status=index_status,
            scan_order=SCAN_ORDER_POLICY,
            snapshot_message_count=snapshot_message_count,
            indexed_revision_count=None,
            scanned_message_count=None,
            scan_cap=None,
            scan_complete=False,
            candidate_count=0,
            candidate_cap=candidate_cap,
            phrase_cap=PHRASE_CANDIDATE_CAP,
            lexical_candidate_count=0,
            phrase_candidate_count=0,
            candidate_set_complete=False,
            truncation_reasons=[],
            warnings=[],
            filters=filters
            or {
                "participant_id": None,
                "conversation_id": None,
                "date_from": None,
                "date_to_exclusive": None,
            },
            has_more=False,
            next_cursor=None,
            page_size=limit,
        )

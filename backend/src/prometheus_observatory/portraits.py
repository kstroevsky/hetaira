"""P1.1 Live Group Portrait and P1.2 Bidirectional Contextual Participant Portraits.

Snapshot-scoped, deterministic, read-only analytical projections over immutable archive revisions:
- Strict corpus/snapshot ownership and message-revision integrity
- Unresolved senders explicitly accounted for and excluded from person-level aggregates
- Kitagawa common-support decomposition & exact missingness bounds via `compute_comparison_result`
- Directed engagement strictly separated from expressed alignment (DiscourseRelation)
- Archive-bounded first-observed appearances, multi-person joint exchanges, and within-person
  contextual slice comparisons (`period`, `partner`, `topic`, `purpose`)
"""

from __future__ import annotations

import heapq
import math
import statistics
import sys
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import and_, desc, func, select
from sqlalchemy.orm import Session, aliased

from .atlas import (
    AGREEING_DISCOURSE,
    DISAGREEING_DISCOURSE,
    SUBSTANTIVE_MIN_CHARS,
    UNCERTAIN_OR_REPAIR_DISCOURSE,
    AtlasService,
    canonical_pair_key,
)
from .excluded_people import excluded_participants
from .identity import CONFIRMED_LINKS, active_linked_clusters
from .investigations import (
    VALID_LENSES,
    InvestigationNotFoundError,
    InvestigationService,
    InvestigationValidationError,
    StratumInput,
    compute_comparison_result,
)
from .local_semantic import distinctive_words
from .models import (
    AnalysisRun,
    ContinuingThread,
    ContinuingThreadMembership,
    Conversation,
    Corpus,
    CorpusSnapshot,
    DiscourseRelation,
    InterpretationPlacement,
    InterpretationRevision,
    Message,
    MessageRevision,
    Participant,
    ResponseRelation,
    SnapshotMessageFact,
    SnapshotMessageRevision,
)
from .read_cache import (
    SNAPSHOT_CONTEXT_CACHE,
    SNAPSHOT_DISCOURSE_CACHE,
    CachedJsonSpec,
    _release_clean_read_session,
    build_weak_etag,
    db_cache_identity,
    has_uncommitted_writes,
    read_snapshot_epochs,
    resolve_cached_json_dict,
    snapshot_base_epoch,
    snapshot_discourse_epoch,
)
from .snapshot_facts import OWN_WORDS_COLUMNS, compute_message_facts, ensure_snapshot_facts

VALID_COMPARE_DIMENSIONS = frozenset({"period", "partner", "topic", "purpose"})
SPARSE_SLICE_THRESHOLD = 5
MAX_CENSOR_WINDOW_HOURS = 720.0
# A person is compared with the median of at least this many others who wrote enough.
BASELINE_MIN_PEOPLE = 3
BASELINE_MIN_OWN_MESSAGES = 10

LENGTH_STRATA: tuple[tuple[str, str], ...] = (
    ("short_lt50", "Короткие (<50 симв.)"),
    ("medium_50_199", "Средние (50–199 симв.)"),
    ("long_ge200", "Развёрнутые (≥200 симв.)"),
)
LENGTH_STRATA_LABELS: dict[str, str] = dict(LENGTH_STRATA)


# Same bound as WorkspaceService.messages(): the by-message view joins these two lists.
REPLY_ACTIVITY_MESSAGE_DETAIL_LIMIT = 200
REPLY_ACTIVITY_TALK_GAP = timedelta(hours=8)
NEWCOMER_AFTER = timedelta(days=90)
NEWCOMER_REPLY_WINDOW = timedelta(hours=24)
NEWCOMER_FIRST_WEEK = timedelta(days=7)
NEWCOMERS_WITHOUT_REPLY_LIMIT = 10
_REPLY_ACTIVITY_STATE = {
    "confirmed": "answered",
    "negative": "unanswered",
    "unresolved": "outcome_unknown",
}


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _format_dt(value: datetime | None) -> str | None:
    if value is None:
        return None
    return _as_utc(value).isoformat()


def _parse_iso_utc(raw: str, *, field_name: str) -> datetime:
    text = raw.strip()
    if not text:
        raise InvestigationValidationError(f"{field_name} must not be empty.")
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError as exc:
        raise InvestigationValidationError(
            f"Invalid ISO-8601 date/datetime for {field_name}: '{raw}'."
        ) from exc
    try:
        if parsed.tzinfo is None:
            return parsed.replace(tzinfo=UTC)
        return parsed.astimezone(UTC)
    except OverflowError as exc:
        raise InvestigationValidationError(
            f"Timestamp out of supported UTC range for {field_name}: '{raw}'."
        ) from exc


def _validate_censor_window(censor_window_hours: float) -> float:
    if (
        isinstance(censor_window_hours, bool)
        or not isinstance(censor_window_hours, (int, float))
        or math.isnan(censor_window_hours)
        or math.isinf(censor_window_hours)
        or censor_window_hours < 0.0
        or censor_window_hours > MAX_CENSOR_WINDOW_HOURS
    ):
        raise InvestigationValidationError(
            f"censor_window_hours must be between 0 and {int(MAX_CENSOR_WINDOW_HOURS)}."
        )
    return float(censor_window_hours)


def _initials(name: str) -> str:
    parts = [p for p in name.strip().split() if p]
    if not parts:
        return "?"
    if len(parts) == 1:
        return parts[0][:2].upper()
    return (parts[0][0] + parts[1][0]).upper()


def _ratio(numerator: int, denominator: int) -> float | None:
    if denominator <= 0:
        return None
    return round(numerator / denominator, 4)


@dataclass(frozen=True, slots=True)
class _LightMsg:
    id: str
    conversation_id: str
    external_id: str
    sent_at: datetime
    day_utc: str
    reply_to_external_id: str | None
    message_type: str


@dataclass(frozen=True, slots=True)
class _LightRev:
    id: str
    char_count: int
    length_stratum: str
    is_question: bool
    is_forwarded: bool
    own_char_count: int


@dataclass(frozen=True, slots=True)
class _LightPart:
    id: str
    display_name: str


@dataclass(frozen=True, slots=True)
class _LightThread:
    id: str
    thread_key: str
    title: str
    version: int
    debate_category: str | None


@dataclass(frozen=True, slots=True)
class _LightDiscourse:
    source_message_id: str
    target_message_id: str
    relation_type: str


def _light_sender_name(msg: _LightMsg, part: _LightPart | None) -> str:
    if part is not None:
        return part.display_name
    return "Система" if msg.message_type == "service" else "Неизвестный отправитель"


def _make_turn_card(
    *,
    corpus_id: str,
    snapshot_id: str,
    msg: _LightMsg,
    rev: _LightRev,
    part: _LightPart | None,
    conversation_title: str,
    excerpt: str,
    role_note: str | None = None,
    reply_count: int = 0,
) -> dict[str, Any]:
    return {
        "message_id": msg.id,
        "revision_id": rev.id,
        "conversation_id": msg.conversation_id,
        "conversation_title": conversation_title,
        "sender_id": part.id if part is not None else None,
        "sender_name": _light_sender_name(msg, part),
        "sender_identity_status": "resolved" if part is not None else "unresolved",
        "sent_at": _format_dt(msg.sent_at),
        "char_count": rev.char_count,
        "is_question": rev.is_question,
        "reply_count": reply_count,
        "excerpt": excerpt[:260],
        "role_note": role_note,
        "source_anchor": {
            "corpus_id": corpus_id,
            "snapshot_id": snapshot_id,
            "message_id": msg.id,
            "revision_id": rev.id,
        },
    }


def _text_measures(revisions: Iterable[_LightRev]) -> dict[str, Any]:
    """Measures of what a person wrote. Forwarded messages are somebody else's words."""
    own = [rev for rev in revisions if not rev.is_forwarded]
    questions = sum(1 for rev in own if rev.is_question)
    substantive = sum(1 for rev in own if rev.own_char_count >= SUBSTANTIVE_MIN_CHARS)
    return {
        "own_messages": len(own),
        "questions_count": questions,
        "question_rate": _ratio(questions, len(own)),
        "substantive_count": substantive,
        "substantive_rate": _ratio(substantive, len(own)),
        "median_chars": (
            round(float(statistics.median(rev.own_char_count for rev in own)), 1) if own else None
        ),
    }


def _median_person(
    ctx: dict[str, Any], message_ids: list[str], linked_clusters: dict[str, set[str]]
) -> dict[str, Any]:
    """The middle value over people, so that nobody counts more for writing more."""
    msg_map = ctx["msg_map"]
    outcomes = ctx["reply_outcome_by_msg"]
    by_person: dict[str, list[str]] = defaultdict(list)
    for mid in message_ids:
        account = msg_map[mid][2].id
        by_person[min(linked_clusters.get(account, {account}))].append(mid)
    people: list[dict[str, Any]] = []
    for ids in by_person.values():
        measures = _text_measures(msg_map[mid][1] for mid in ids)
        if measures["own_messages"] < BASELINE_MIN_OWN_MESSAGES:
            continue
        states = Counter(outcomes.get(mid, ("negative", None))[0] for mid in ids)
        measures["reply_rate_confirmed"] = _ratio(states["confirmed"], len(ids))
        measures["reply_rate_upper_bound"] = _ratio(
            states["confirmed"] + states["unresolved"], len(ids)
        )
        people.append(measures)
    enough = len(people) >= BASELINE_MIN_PEOPLE
    return {
        "people": len(people) if enough else 0,
        **{
            key: round(float(statistics.median(person[key] for person in people)), digits)
            if enough
            else None
            for key, digits in (
                ("question_rate", 4),
                ("substantive_rate", 4),
                ("median_chars", 1),
                ("reply_rate_confirmed", 4),
                ("reply_rate_upper_bound", 4),
            )
        },
    }


# The score plots one page of turns, the latest first; its totals cover the whole snapshot. These
# limits keep the chart at about a hundred marks, the most that stay readable on one line.
SCORE_OWN_LIMIT = 16
SCORE_REPLIES_PER_TURN = 3

_SCORE_STATUS = {
    "confirmed": "answered",
    "negative": "unanswered",
}


def _score_status(outcome: tuple[str, str | None]) -> str:
    state, reason = outcome
    if state in _SCORE_STATUS:
        return _SCORE_STATUS[state]
    return "too_early" if reason == "right_censored_end_of_archive" else "unknown_author"


class PortraitService:
    """Deterministic P1.1 Group Portrait & P1.2 Bidirectional Participant Portrait service."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def _require_corpus(self, corpus_id: str) -> Corpus:
        corpus = self.session.get(Corpus, corpus_id)
        if corpus is None:
            raise InvestigationNotFoundError(f"Corpus '{corpus_id}' not found.")
        return corpus

    def _resolve_snapshot(self, corpus_id: str, snapshot_id: str | None) -> CorpusSnapshot:
        self._require_corpus(corpus_id)
        if snapshot_id:
            snap = self.session.get(CorpusSnapshot, snapshot_id)
            if snap is None or snap.corpus_id != corpus_id:
                raise InvestigationNotFoundError(
                    f"Snapshot '{snapshot_id}' not found for corpus '{corpus_id}'."
                )
            return snap
        snap = self.session.scalar(
            select(CorpusSnapshot)
            .where(CorpusSnapshot.corpus_id == corpus_id)
            .order_by(desc(CorpusSnapshot.created_at), desc(CorpusSnapshot.id))
            .limit(1)
        )
        if snap is None:
            raise InvestigationNotFoundError(f"Corpus '{corpus_id}' has no imported snapshots.")
        return snap

    def _require_participant_exists(self, corpus_id: str, participant_id: str) -> str:
        return self._require_participant(corpus_id, participant_id).id

    def _require_participant(self, corpus_id: str, participant_id: str) -> _LightPart:
        row = self.session.execute(
            select(Participant.id, Participant.display_name).where(
                Participant.id == participant_id,
                Participant.corpus_id == corpus_id,
            )
        ).one_or_none()
        if row is None or row[0] in excluded_participants(self.session, corpus_id):
            raise InvestigationNotFoundError(
                f"Participant '{participant_id}' not found in corpus '{corpus_id}'."
            )
        return _LightPart(id=row[0], display_name=row[1])

    def _linked_clusters(self, corpus_id: str) -> dict[str, set[str]]:
        """Accounts of one person: links the user confirmed, without excluded accounts."""
        hidden = excluded_participants(self.session, corpus_id)
        clusters = active_linked_clusters(self.session, corpus_id, kinds=CONFIRMED_LINKS)
        return {pid: accounts - hidden for pid, accounts in clusters.items() if pid not in hidden}

    def _load_revision_texts(self, revision_ids: set[str]) -> dict[str, str]:
        """Fetch MessageRevision.text ONLY for the small set of selected turn cards."""
        if not revision_ids:
            return {}
        ordered = sorted(revision_ids)
        texts: dict[str, str] = {}
        for start in range(0, len(ordered), 500):
            chunk = ordered[start : start + 500]
            rows = self.session.execute(
                select(MessageRevision.id, MessageRevision.text).where(
                    MessageRevision.id.in_(chunk)
                )
            ).all()
            for rev_id, body in rows:
                texts[rev_id] = body or ""
        return texts

    def _load_base_snapshot_context(
        self,
        corpus_id: str,
        snapshot: CorpusSnapshot,
        *,
        allow_facts_backfill: bool = True,
    ) -> dict[str, Any]:
        """Load session-independent, text-free, censor-independent snapshot metadata & threads."""
        part_rows = self.session.execute(
            select(Participant.id, Participant.display_name)
            .where(Participant.corpus_id == corpus_id)
            .order_by(Participant.display_name.asc(), Participant.id.asc())
        ).all()
        # A message of an excluded person stays as a message of somebody who is not named.
        hidden = excluded_participants(self.session, corpus_id)
        hidden_message_ids: set[str] = set()
        participants = [
            _LightPart(id=pid, display_name=name) for pid, name in part_rows if pid not in hidden
        ]
        part_by_id = {p.id: p for p in participants}

        conv_rows = self.session.execute(
            select(Conversation.id, Conversation.title).where(Conversation.corpus_id == corpus_id)
        ).all()
        conv_titles_all = {cid: title for cid, title in conv_rows}

        msg_map: dict[str, tuple[_LightMsg, _LightRev, _LightPart | None]] = {}
        ordered_ids: list[str] = []
        conv_titles: dict[str, str] = {}
        by_conv_ext: dict[tuple[str, str], str] = {}
        intern = sys.intern

        use_facts = ensure_snapshot_facts(
            self.session,
            corpus_id,
            snapshot,
            allow_backfill=allow_facts_backfill,
        )
        if use_facts:
            fact_rows = self.session.execute(
                select(
                    SnapshotMessageFact.message_id,
                    SnapshotMessageFact.conversation_id,
                    SnapshotMessageFact.external_id,
                    SnapshotMessageFact.sent_at,
                    SnapshotMessageFact.day_utc,
                    SnapshotMessageFact.reply_to_external_id,
                    SnapshotMessageFact.message_type,
                    Message.sender_id,
                    SnapshotMessageFact.revision_id,
                    SnapshotMessageFact.char_count,
                    SnapshotMessageFact.length_stratum,
                    SnapshotMessageFact.is_question,
                    SnapshotMessageFact.is_forwarded,
                    SnapshotMessageFact.own_char_count,
                )
                .select_from(SnapshotMessageFact)
                .join(Message, Message.id == SnapshotMessageFact.message_id)
                .join(Conversation, Conversation.id == SnapshotMessageFact.conversation_id)
                .join(
                    SnapshotMessageRevision,
                    and_(
                        SnapshotMessageRevision.snapshot_id == SnapshotMessageFact.snapshot_id,
                        SnapshotMessageRevision.message_id == SnapshotMessageFact.message_id,
                        SnapshotMessageRevision.revision_id == SnapshotMessageFact.revision_id,
                    ),
                )
                .where(
                    SnapshotMessageFact.snapshot_id == snapshot.id,
                    Conversation.corpus_id == corpus_id,
                    Message.conversation_id == SnapshotMessageFact.conversation_id,
                )
            ).all()
            for (
                msg_id,
                conv_id,
                ext_id,
                sent_at,
                day_utc,
                reply_to_ext,
                msg_type,
                sender_id,
                rev_id,
                char_count,
                length_stratum,
                is_question,
                is_forwarded,
                own_char_count,
            ) in fact_rows:
                if msg_type == "service":
                    continue
                part = part_by_id.get(sender_id) if sender_id is not None else None
                if sender_id in hidden:
                    hidden_message_ids.add(msg_id)
                conv_i = intern(conv_id)
                sent_utc = _as_utc(sent_at)
                msg_map[msg_id] = (
                    _LightMsg(
                        id=msg_id,
                        conversation_id=conv_i,
                        external_id=ext_id,
                        sent_at=sent_utc,
                        day_utc=intern(day_utc),
                        reply_to_external_id=reply_to_ext,
                        message_type=intern(msg_type),
                    ),
                    _LightRev(
                        id=rev_id,
                        char_count=int(char_count),
                        length_stratum=intern(length_stratum),
                        is_question=bool(is_question),
                        is_forwarded=bool(is_forwarded),
                        own_char_count=int(own_char_count),
                    ),
                    part,
                )
                ordered_ids.append(msg_id)
                if conv_i not in conv_titles:
                    conv_titles[conv_i] = conv_titles_all.get(conv_i, "")
                by_conv_ext[(conv_i, ext_id)] = msg_id
        else:
            rows = self.session.execute(
                select(
                    Message.id,
                    Message.conversation_id,
                    Message.external_id,
                    Message.sent_at,
                    Message.reply_to_external_id,
                    Message.message_type,
                    Message.sender_id,
                    MessageRevision.id,
                    MessageRevision.text,
                    *OWN_WORDS_COLUMNS,
                )
                .select_from(SnapshotMessageRevision)
                .join(Message, Message.id == SnapshotMessageRevision.message_id)
                .join(Conversation, Conversation.id == Message.conversation_id)
                .join(MessageRevision, MessageRevision.id == SnapshotMessageRevision.revision_id)
                .where(
                    SnapshotMessageRevision.snapshot_id == snapshot.id,
                    Conversation.corpus_id == corpus_id,
                    MessageRevision.message_id == Message.id,
                )
            ).all()
            for (
                msg_id,
                conv_id,
                ext_id,
                sent_at,
                reply_to_ext,
                msg_type,
                sender_id,
                rev_id,
                rev_text,
                *own_words,
            ) in rows:
                if msg_type == "service":
                    continue
                sent_utc = _as_utc(sent_at)
                facts = compute_message_facts(sent_utc, rev_text or "", *own_words)
                part = part_by_id.get(sender_id) if sender_id is not None else None
                if sender_id in hidden:
                    hidden_message_ids.add(msg_id)
                conv_i = intern(conv_id)
                msg_map[msg_id] = (
                    _LightMsg(
                        id=msg_id,
                        conversation_id=conv_i,
                        external_id=ext_id,
                        sent_at=sent_utc,
                        day_utc=intern(facts.day_utc),
                        reply_to_external_id=reply_to_ext,
                        message_type=intern(msg_type),
                    ),
                    _LightRev(
                        id=rev_id,
                        char_count=facts.char_count,
                        length_stratum=intern(facts.length_stratum),
                        is_question=facts.is_question,
                        is_forwarded=facts.is_forwarded,
                        own_char_count=facts.own_char_count,
                    ),
                    part,
                )
                ordered_ids.append(msg_id)
                if conv_i not in conv_titles:
                    conv_titles[conv_i] = conv_titles_all.get(conv_i, "")
                by_conv_ext[(conv_i, ext_id)] = msg_id
        # Sort in Python by normalized UTC timestamp so SQLite mixed-offset strings never diverge
        ordered_ids.sort(key=lambda mid: (msg_map[mid][0].sent_at, mid))

        # Explicit replies inside this exact snapshot (from ResponseRelation + native metadata)
        edges: set[tuple[str, str]] = set()
        if msg_map:
            src_smr = aliased(SnapshotMessageRevision)
            tgt_smr = aliased(SnapshotMessageRevision)
            rel_rows = self.session.execute(
                select(ResponseRelation.source_message_id, ResponseRelation.target_message_id)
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
            ).all()
            for src_id, tgt_id in rel_rows:
                if src_id != tgt_id and src_id in msg_map and tgt_id in msg_map:
                    edges.add((src_id, tgt_id))

        missing_reply_target_msg_ids: set[str] = set()
        outgoing_by_msg: dict[str, set[str]] = defaultdict(set)
        incoming_by_msg: dict[str, set[str]] = defaultdict(set)
        for src_id, tgt_id in edges:
            outgoing_by_msg[src_id].add(tgt_id)
            incoming_by_msg[tgt_id].add(src_id)

        for msg_id in ordered_ids:
            msg, _, _ = msg_map[msg_id]
            if msg.reply_to_external_id:
                tgt_id = by_conv_ext.get((msg.conversation_id, msg.reply_to_external_id))
                if tgt_id and tgt_id != msg.id:
                    edges.add((msg.id, tgt_id))
                    outgoing_by_msg[msg.id].add(tgt_id)
                    incoming_by_msg[tgt_id].add(msg.id)
                elif not outgoing_by_msg.get(msg.id):
                    missing_reply_target_msg_ids.add(msg.id)

        archive_min_dt: datetime | None = (
            msg_map[ordered_ids[0]][0].sent_at if ordered_ids else None
        )
        archive_max_dt: datetime | None = (
            msg_map[ordered_ids[-1]][0].sent_at if ordered_ids else None
        )

        # Precompute censor-independent reply flags once so changing `censor_window_hours`
        # never reloads or duplicates the snapshot context in RAM.
        resolved_ids_all: list[str] = []
        confirmed_reply_msg_ids: set[str] = set()
        unresolved_reply_msg_ids: set[str] = set()
        for msg_id in ordered_ids:
            _, _, part = msg_map[msg_id]
            if part is None:
                continue
            resolved_ids_all.append(msg_id)
            repliers = incoming_by_msg.get(msg_id)
            if not repliers:
                continue
            has_other_resolved_reply = False
            has_unresolved_reply = False
            for r_id in repliers:
                r_part = msg_map[r_id][2]
                if r_part is None:
                    has_unresolved_reply = True
                elif r_part.id != part.id:
                    has_other_resolved_reply = True
                    break
            if has_other_resolved_reply:
                confirmed_reply_msg_ids.add(msg_id)
            elif has_unresolved_reply:
                unresolved_reply_msg_ids.add(msg_id)

        # Latest continuing threads on this exact snapshot (stored as pure frozen dataclasses)
        all_thread_rows = self.session.execute(
            select(
                ContinuingThread.id,
                ContinuingThread.thread_key,
                ContinuingThread.title,
                ContinuingThread.version,
                ContinuingThread.debate_category,
            )
            .where(
                ContinuingThread.corpus_id == corpus_id,
                ContinuingThread.snapshot_id == snapshot.id,
            )
            .order_by(ContinuingThread.thread_key.asc(), desc(ContinuingThread.version))
        ).all()
        latest_threads_by_key: dict[str, _LightThread] = {}
        for tid, tkey, title, version, debate_category in all_thread_rows:
            if tkey not in latest_threads_by_key:
                latest_threads_by_key[tkey] = _LightThread(
                    id=tid,
                    thread_key=tkey,
                    title=title,
                    version=version,
                    debate_category=debate_category,
                )

        thread_members_by_key: dict[str, set[str]] = {}
        msg_threads: dict[str, set[str]] = defaultdict(set)
        if latest_threads_by_key:
            thread_id_to_key = {t.id: key for key, t in latest_threads_by_key.items()}
            thread_ids = list(thread_id_to_key.keys())
            membership_rows = []
            for start in range(0, len(thread_ids), 400):
                chunk = thread_ids[start : start + 400]
                membership_rows.extend(
                    self.session.execute(
                        select(
                            ContinuingThreadMembership.thread_id,
                            ContinuingThreadMembership.message_id,
                            ContinuingThreadMembership.revision_id,
                        ).where(ContinuingThreadMembership.thread_id.in_(chunk))
                    ).all()
                )
            for mem_tid, mem_mid, mem_rid in membership_rows:
                if mem_mid not in msg_map:
                    continue
                _, rev, _ = msg_map[mem_mid]
                if rev.id != mem_rid:
                    continue
                tkey = thread_id_to_key[mem_tid]
                thread_members_by_key.setdefault(tkey, set()).add(mem_mid)
                msg_threads[mem_mid].add(tkey)

        return {
            "msg_map": msg_map,
            "ordered_ids": ordered_ids,
            "resolved_ids_all": resolved_ids_all,
            "conv_titles": conv_titles,
            "participants": participants,
            "part_by_id": part_by_id,
            "hidden_message_ids": hidden_message_ids,
            "hidden_names": frozenset(name for pid, name in part_rows if pid in hidden),
            "edges": tuple(edges),
            "outgoing_by_msg": dict(outgoing_by_msg),
            "incoming_by_msg": dict(incoming_by_msg),
            "missing_reply_target_msg_ids": missing_reply_target_msg_ids,
            "archive_min_dt": archive_min_dt,
            "archive_max_dt": archive_max_dt,
            "confirmed_reply_msg_ids": confirmed_reply_msg_ids,
            "unresolved_reply_msg_ids": unresolved_reply_msg_ids,
            "latest_threads_by_key": latest_threads_by_key,
            "thread_members_by_key": thread_members_by_key,
            "msg_threads": dict(msg_threads),
        }

    @staticmethod
    def _materialize_censor_outcomes(
        base_ctx: dict[str, Any],
        censor_window_hours: float,
    ) -> tuple[datetime | None, int, dict[str, tuple[str, str | None]]]:
        """Compute right-censored reply outcomes for any censor window without copying ctx."""
        archive_max_dt: datetime | None = base_ctx["archive_max_dt"]
        censor_cutoff_dt: datetime | None = (
            archive_max_dt - timedelta(hours=censor_window_hours)
            if archive_max_dt is not None and censor_window_hours > 0.0
            else None
        )
        msg_map = base_ctx["msg_map"]
        confirmed_ids: set[str] = base_ctx["confirmed_reply_msg_ids"]
        unresolved_ids: set[str] = base_ctx["unresolved_reply_msg_ids"]
        reply_outcome_by_msg: dict[str, tuple[str, str | None]] = {}
        right_censored_count = 0
        for msg_id in base_ctx["resolved_ids_all"]:
            if msg_id in confirmed_ids:
                reply_outcome_by_msg[msg_id] = ("confirmed", None)
            elif msg_id in unresolved_ids:
                reply_outcome_by_msg[msg_id] = ("unresolved", "unresolved_sender_reply")
            elif censor_cutoff_dt is not None and msg_map[msg_id][0].sent_at > censor_cutoff_dt:
                reply_outcome_by_msg[msg_id] = ("unresolved", "right_censored_end_of_archive")
                right_censored_count += 1
            else:
                reply_outcome_by_msg[msg_id] = ("negative", None)
        return censor_cutoff_dt, right_censored_count, reply_outcome_by_msg

    def _load_discourse_context(
        self,
        snapshot: CorpusSnapshot,
        has_messages: bool,
    ) -> tuple[str | None, tuple[_LightDiscourse, ...]]:
        """Load session-independent latest completed ConversationGraph DiscourseRelation rows."""
        latest_cg_run_id = self.session.scalar(
            select(AnalysisRun.id)
            .where(
                AnalysisRun.snapshot_id == snapshot.id,
                AnalysisRun.run_type == "conversation-graph",
                AnalysisRun.status == "completed",
            )
            .order_by(desc(AnalysisRun.created_at), desc(AnalysisRun.id))
            .limit(1)
        )
        if latest_cg_run_id is None:
            latest_cg_run_id = self.session.scalar(
                select(AnalysisRun.id)
                .where(
                    AnalysisRun.snapshot_id == snapshot.id,
                    AnalysisRun.status == "completed",
                    AnalysisRun.id.in_(
                        select(DiscourseRelation.run_id).where(
                            DiscourseRelation.snapshot_id == snapshot.id
                        )
                    ),
                )
                .order_by(desc(AnalysisRun.created_at), desc(AnalysisRun.id))
                .limit(1)
            )
        if latest_cg_run_id is None or not has_messages:
            return latest_cg_run_id, ()
        src_smr = aliased(SnapshotMessageRevision)
        tgt_smr = aliased(SnapshotMessageRevision)
        disc_rows = self.session.execute(
            select(
                DiscourseRelation.source_message_id,
                DiscourseRelation.target_message_id,
                DiscourseRelation.relation_type,
            )
            .join(
                src_smr,
                and_(
                    src_smr.snapshot_id == snapshot.id,
                    src_smr.message_id == DiscourseRelation.source_message_id,
                    src_smr.revision_id == DiscourseRelation.source_revision_id,
                ),
            )
            .join(
                tgt_smr,
                and_(
                    tgt_smr.snapshot_id == snapshot.id,
                    tgt_smr.message_id == DiscourseRelation.target_message_id,
                    tgt_smr.revision_id == DiscourseRelation.target_revision_id,
                ),
            )
            .where(
                DiscourseRelation.snapshot_id == snapshot.id,
                DiscourseRelation.run_id == latest_cg_run_id,
                DiscourseRelation.status != "rejected",
            )
            .order_by(DiscourseRelation.created_at.asc(), DiscourseRelation.id.asc())
        ).all()
        return latest_cg_run_id, tuple(
            _LightDiscourse(
                source_message_id=src_id,
                target_message_id=tgt_id,
                relation_type=rel_type,
            )
            for src_id, tgt_id, rel_type in disc_rows
        )

    def _load_snapshot_context(
        self,
        corpus_id: str,
        snapshot: CorpusSnapshot,
        *,
        censor_window_hours: float,
        include_discourse: bool = True,
        base_epoch: str | None = None,
        discourse_epoch: str | None = None,
    ) -> dict[str, Any]:
        """Return epoch-cached snapshot context shared across group & participant portraits."""
        bypass = has_uncommitted_writes(self.session)
        db_id = db_cache_identity(self.session)
        resolved_base_epoch = (
            base_epoch
            if base_epoch is not None
            else snapshot_base_epoch(self.session, corpus_id, snapshot)
        )
        base_key = (
            "portrait-base-ctx-v5",
            db_id,
            corpus_id,
            snapshot.id,
            resolved_base_epoch,
        )
        base_ctx = SNAPSHOT_CONTEXT_CACHE.get_or_compute(
            base_key,
            lambda: self._load_base_snapshot_context(
                corpus_id,
                snapshot,
                allow_facts_backfill=not bypass,
            ),
            bypass=bypass,
            verify_commit=lambda: (
                snapshot_base_epoch(self.session, corpus_id, snapshot) == resolved_base_epoch
            ),
            before_wait=lambda: _release_clean_read_session(self.session),
            evict_prefix_fn=lambda k: (
                isinstance(k, tuple)
                and len(k) == 5
                and k[0] == "portrait-base-ctx-v5"
                and k[1] == db_id
                and k[2] == corpus_id
                and k[3] == snapshot.id
            ),
        )
        censor_cutoff_dt, right_censored_count, reply_outcome_by_msg = (
            self._materialize_censor_outcomes(base_ctx, censor_window_hours)
        )
        if not include_discourse:
            return {
                **base_ctx,
                "censor_cutoff_dt": censor_cutoff_dt,
                "censor_window_hours": censor_window_hours,
                "right_censored_count": right_censored_count,
                "reply_outcome_by_msg": reply_outcome_by_msg,
                "latest_cg_run_id": None,
                "discourse_rows": (),
            }
        resolved_disc_epoch = (
            discourse_epoch
            if discourse_epoch is not None
            else snapshot_discourse_epoch(self.session, snapshot.id, corpus_id=corpus_id)
        )
        has_messages = bool(base_ctx["msg_map"])
        disc_key = (
            "portrait-disc-ctx-v1",
            db_id,
            snapshot.id,
            has_messages,
            resolved_disc_epoch,
        )
        latest_cg_run_id, discourse_rows = SNAPSHOT_DISCOURSE_CACHE.get_or_compute(
            disc_key,
            lambda: self._load_discourse_context(snapshot, has_messages),
            bypass=bypass,
            verify_commit=lambda: (
                snapshot_discourse_epoch(self.session, snapshot.id, corpus_id=corpus_id)
                == resolved_disc_epoch
            ),
            before_wait=lambda: _release_clean_read_session(self.session),
            evict_prefix_fn=lambda k: (
                isinstance(k, tuple)
                and len(k) == 5
                and k[0] == "portrait-disc-ctx-v1"
                and k[1] == db_id
                and k[2] == snapshot.id
            ),
        )
        return {
            **base_ctx,
            "censor_cutoff_dt": censor_cutoff_dt,
            "censor_window_hours": censor_window_hours,
            "right_censored_count": right_censored_count,
            "reply_outcome_by_msg": reply_outcome_by_msg,
            "latest_cg_run_id": latest_cg_run_id,
            "discourse_rows": discourse_rows,
        }

    def _resolved_other_reply_count(
        self,
        msg_id: str,
        author_id: str | set[str] | None,
        ctx: dict[str, Any],
    ) -> int:
        """Count only explicit replies from OTHER resolved participants in this snapshot."""
        msg_map = ctx["msg_map"]
        excluded: set[str] = (
            author_id
            if isinstance(author_id, set)
            else ({author_id} if author_id is not None else set())
        )
        count = 0
        for rid in ctx["incoming_by_msg"].get(msg_id, set()):
            r_part = msg_map[rid][2]
            if r_part is not None and r_part.id not in excluded:
                count += 1
        return count

    def _allowed_snapshot_ids(self, corpus_id: str, snapshot: CorpusSnapshot) -> set[str]:
        """Return snapshot.id and its ancestor lineage within corpus_id (never future snapshots)."""
        snaps = list(
            self.session.scalars(
                select(CorpusSnapshot).where(CorpusSnapshot.corpus_id == corpus_id)
            )
        )
        by_id = {s.id: s for s in snaps}
        allowed: set[str] = set()
        curr_id: str | None = snapshot.id
        while curr_id and curr_id not in allowed and curr_id in by_id:
            allowed.add(curr_id)
            curr_id = by_id[curr_id].parent_snapshot_id
        # Also exclude any snapshot that has `snapshot.id` as an ancestor, and for independent
        # non-linked root snapshots (if any), allow only strictly older ones.
        descendants: set[str] = set()
        for s in snaps:
            walk = s.parent_snapshot_id
            seen_walk: set[str] = {s.id}
            while walk and walk not in seen_walk and walk in by_id:
                if walk == snapshot.id:
                    descendants.add(s.id)
                    break
                seen_walk.add(walk)
                walk = by_id[walk].parent_snapshot_id
        target_key = (_as_utc(snapshot.created_at), snapshot.id)
        for s in snaps:
            if s.id in allowed or s.id in descendants:
                continue
            if s.parent_snapshot_id is None and (_as_utc(s.created_at), s.id) < target_key:
                allowed.add(s.id)
        return allowed

    def _filter_live_claims_for_snapshot(
        self,
        corpus_id: str,
        snapshot: CorpusSnapshot,
        live_claims_all_lenses: dict[str, Any],
        *,
        lens: str | None = None,
        allowed_snaps: set[str] | None = None,
    ) -> dict[str, Any]:
        """Scope live claims uniformly to `snapshot` and its ancestor lineage (never future
        snapshots), compute `available_lenses` from placement lenses before lens filtering,
        and then apply optional `lens` filtering.
        """
        resolved_allowed = (
            allowed_snaps
            if allowed_snaps is not None
            else self._allowed_snapshot_ids(corpus_id, snapshot)
        )
        scoped_all = [
            item
            for item in live_claims_all_lenses.get("items", [])
            if item.get("revision", {}).get("snapshot_id") in resolved_allowed
        ]
        lens_counts: dict[str, int] = {}
        for item in scoped_all:
            item_lens = item.get("lens") or item.get("revision", {}).get("lens")
            if item_lens:
                lens_counts[item_lens] = lens_counts.get(item_lens, 0) + 1
        available_lenses = sorted(lens_counts.keys())
        if lens is not None:
            filtered_items = [
                item
                for item in scoped_all
                if (item.get("lens") or item.get("revision", {}).get("lens")) == lens
            ]
        else:
            filtered_items = scoped_all

        return {
            **live_claims_all_lenses,
            "lens": lens,
            "items": filtered_items,
            "available_lenses": available_lenses,
            "lens_counts": lens_counts,
        }

    def _split_chronological(
        self,
        msg_ids: list[str],
        msg_map: dict[str, tuple[_LightMsg, _LightRev, _LightPart | None]],
        *,
        split_at: str | None,
    ) -> tuple[list[str], list[str], str | None, str, str | None]:
        """Split message IDs into (before, after, split_at_iso, strategy, unavailable_reason).

        Always validates `split_at` before checking message count and never splits tied timestamps.
        """
        parsed_split_dt: datetime | None = None
        if split_at is not None:
            parsed_split_dt = _parse_iso_utc(split_at, field_name="split_at")

        if len(msg_ids) < 2:
            return (
                [],
                [],
                _format_dt(parsed_split_dt) if parsed_split_dt is not None else None,
                "explicit" if parsed_split_dt is not None else "unavailable",
                "Недостаточно сообщений для хронологического сравнения периодов.",
            )
        # Avoid O(N log N) re-sort when `msg_ids` is already chronologically ordered (common path).
        is_sorted = True
        prev_key: tuple[datetime, str] | None = None
        for mid in msg_ids:
            cur_key = (_as_utc(msg_map[mid][0].sent_at), mid)
            if prev_key is not None and cur_key < prev_key:
                is_sorted = False
                break
            prev_key = cur_key
        ordered = (
            msg_ids
            if is_sorted
            else sorted(msg_ids, key=lambda mid: (_as_utc(msg_map[mid][0].sent_at), mid))
        )

        if parsed_split_dt is not None:
            before = [mid for mid in ordered if _as_utc(msg_map[mid][0].sent_at) < parsed_split_dt]
            after = [mid for mid in ordered if _as_utc(msg_map[mid][0].sent_at) >= parsed_split_dt]
            if not before or not after:
                return (
                    before,
                    after,
                    _format_dt(parsed_split_dt),
                    "explicit",
                    "Выбранная дата разбиения оставляет один из периодов пустым.",
                )
            return before, after, _format_dt(parsed_split_dt), "explicit", None

        # Automatic midpoint split respecting strict timestamp boundaries (no tied-timestamp cuts)
        n = len(ordered)
        if n < 4:
            return (
                [],
                [],
                None,
                "unavailable",
                (
                    "Для автоматического сравнения раннего и позднего периодов "
                    "нужно минимум 4 сообщения."
                ),
            )
        timestamps = [_as_utc(msg_map[mid][0].sent_at) for mid in ordered]
        boundaries = [idx for idx in range(1, n) if timestamps[idx - 1] < timestamps[idx]]
        if not boundaries:
            return (
                [],
                [],
                None,
                "unavailable",
                (
                    "Все сообщения имеют одинаковую метку времени; "
                    "хронологическое разбиение невозможно."
                ),
            )
        target = n / 2.0
        best_idx = min(boundaries, key=lambda idx: (abs(idx - target), idx))
        before = ordered[:best_idx]
        after = ordered[best_idx:]
        return before, after, _format_dt(timestamps[best_idx]), "midpoint_messages", None

    def _build_length_strata(
        self,
        msg_ids: list[str],
        ctx: dict[str, Any],
    ) -> list[StratumInput]:
        msg_map = ctx["msg_map"]
        outcomes = ctx["reply_outcome_by_msg"]
        buckets: dict[str, dict[str, Any]] = {}
        for mid in msg_ids:
            _, rev, part = msg_map[mid]
            if part is None:
                continue
            key = rev.length_stratum
            label = LENGTH_STRATA_LABELS[key]
            slot = buckets.setdefault(
                key,
                {
                    "label": label,
                    "eligible": 0,
                    "confirmed": 0,
                    "unresolved": 0,
                    "unresolved_ids": [],
                },
            )
            slot["eligible"] += 1
            state, _ = outcomes.get(mid, ("negative", None))
            if state == "confirmed":
                slot["confirmed"] += 1
            elif state == "unresolved":
                slot["unresolved"] += 1
                if len(slot["unresolved_ids"]) < 10:
                    slot["unresolved_ids"].append(mid)
        result: list[StratumInput] = []
        for key, _label in LENGTH_STRATA:
            if key in buckets:
                b = buckets[key]
                result.append(
                    StratumInput(
                        stratum_key=key,
                        label=b["label"],
                        eligible=b["eligible"],
                        confirmed=b["confirmed"],
                        unresolved=b["unresolved"],
                        evidence_message_ids=tuple(b["unresolved_ids"]),
                    )
                )
        return result

    def _build_participant_score(
        self, ctx: dict[str, Any], person_ids: list[str], page: int = 0
    ) -> dict[str, Any]:
        """A page of the participant's turns, their reply links and the messages around them.

        Page 0 is the latest turns.

        Statuses come from the whole snapshot, so a turn is never drawn as unanswered only
        because its reply was not loaded.
        """
        msg_map = ctx["msg_map"]
        ordered_ids = ctx["ordered_ids"]
        outcomes = ctx["reply_outcome_by_msg"]
        statuses = {
            mid: _score_status(outcomes.get(mid, ("negative", None))) for mid in person_ids
        }

        offset = page * SCORE_OWN_LIMIT
        end = max(len(person_ids) - offset, 0)
        own = person_ids[max(end - SCORE_OWN_LIMIT, 0) : end]
        own_set = set(own)
        position = {mid: index for index, mid in enumerate(ordered_ids)}
        links: list[tuple[str, str]] = []  # (reply, the message it answers)
        replies_taken: dict[str, int] = defaultdict(int)
        for source_id, target_id in sorted(
            ctx["edges"], key=lambda edge: position.get(edge[0], 0)
        ):
            if target_id in own_set and replies_taken[target_id] < SCORE_REPLIES_PER_TURN:
                replies_taken[target_id] += 1
                links.append((source_id, target_id))
            elif source_id in own_set:
                links.append((source_id, target_id))

        included = set(own_set)
        for source_id, target_id in links:
            included.update((source_id, target_id))
        for mid in own:
            index = position[mid]
            included.update(ordered_ids[max(index - 1, 0) : index + 2])
        # The participant's turns from other pages would slip in as neighbours.
        included -= set(person_ids) - own_set
        links = [link for link in links if included.issuperset(link)]
        shown = sorted(included, key=position.__getitem__)

        # An excluded person's turn keeps its place on the chart, without their words.
        hidden = ctx["hidden_message_ids"]
        texts = self._load_revision_texts(
            {msg_map[mid][1].id for mid in shown if mid not in hidden}
        )
        messages = []
        for mid in shown:
            msg, rev, part = msg_map[mid]
            messages.append(
                {
                    "message_id": mid,
                    "revision_id": rev.id,
                    "external_id": msg.external_id,
                    "sender_id": part.id if part is not None else None,
                    "sender_name": _light_sender_name(msg, part),
                    "sent_at": _format_dt(msg.sent_at),
                    "excerpt": texts.get(rev.id, "")[:200],
                    "own": mid in statuses,
                    "status": statuses.get(mid),
                }
            )

        counts = Counter(statuses.values())
        return {
            "own_total": len(person_ids),
            "own_offset": offset,
            "own_shown": sum(1 for message in messages if message["own"]),
            "own_answered": counts["answered"],
            "own_unanswered": counts["unanswered"],
            "own_unknown": counts["unknown_author"] + counts["too_early"],
            "messages": messages,
            "replies": [
                {"source_id": source_id, "target_id": target_id}
                for source_id, target_id in links
            ],
        }

    def _build_reply_activity(self, ctx: dict[str, Any]) -> dict[str, Any]:
        """Reply outcomes per stored calendar day for the whole snapshot.

        Reuses `reply_outcome_by_msg`, so daily sums equal the period_comparison totals.
        Days without messages are omitted here; the client shows them as gaps.
        """
        ordered_ids = ctx["ordered_ids"]
        with_detail = len(ordered_ids) <= REPLY_ACTIVITY_MESSAGE_DETAIL_LIMIT
        days: dict[str, dict[str, Any]] = {}
        message_outcomes: list[dict[str, str]] = []
        for mid in ordered_ids:
            msg, _rev, part = ctx["msg_map"][mid]
            state = (
                "unresolved_sender"
                if part is None
                else _REPLY_ACTIVITY_STATE[ctx["reply_outcome_by_msg"][mid][0]]
            )
            day = msg.day_utc
            slot = days.setdefault(
                day,
                {
                    "date": day,
                    "answered": 0,
                    "unanswered": 0,
                    "outcome_unknown": 0,
                    "unresolved_sender": 0,
                    "first_message_id": mid,
                },
            )
            slot[state] += 1
            if with_detail:
                message_outcomes.append({"message_id": mid, "state": state})
        return {
            "day_basis": "stored_sent_at_utc",
            "days": list(days.values()),
            "message_outcomes": message_outcomes if with_detail else None,
            "talk_words": self._talk_words(ctx) if with_detail else None,
        }

    def _talk_words(self, ctx: dict[str, Any]) -> list[dict[str, Any]]:
        """Words that set each conversation of the by-message view apart from the others."""
        msg_map = ctx["msg_map"]
        talks: list[list[str]] = []
        previous_at = None
        for mid in ctx["ordered_ids"]:
            sent_at = msg_map[mid][0].sent_at
            if previous_at is None or sent_at - previous_at > REPLY_ACTIVITY_TALK_GAP:
                talks.append([])
            previous_at = sent_at
            talks[-1].append(mid)
        hidden = ctx["hidden_message_ids"]
        texts = self._load_revision_texts(
            {msg_map[mid][1].id for mid in ctx["ordered_ids"] if mid not in hidden}
        )
        names = {part.display_name for _msg, _rev, part in msg_map.values() if part is not None}
        names |= ctx["hidden_names"]
        words = distinctive_words(
            [[texts.get(msg_map[mid][1].id, "") for mid in talk] for talk in talks],
            skip=frozenset(word.strip("().,").lower() for name in names for word in name.split()),
        )
        return [
            {"first_message_id": talk[0], "words": own}
            for talk, own in zip(talks, words, strict=True)
        ]

    def _compute_alignment_summary(
        self,
        ctx: dict[str, Any],
        *,
        target_msg_ids: set[str],
        source_msg_ids: set[str] | None = None,
        allowed_sender_ids_by_target: dict[str, set[str]] | None = None,
    ) -> dict[str, Any]:
        """Compute expressed alignment strictly separately from reply volume."""
        if ctx["latest_cg_run_id"] is None:
            return {
                "available": False,
                "agreeing_count": 0,
                "disagreeing_count": 0,
                "uncertain_or_repair_count": 0,
                "total_classified": 0,
                "unavailable_reason": (
                    "Граф дискурсивных отношений для этого снимка ещё не построен; "
                    "число ответов не заменяет оценку согласия или несогласия."
                ),
            }
        msg_map = ctx["msg_map"]
        agreeing = 0
        disagreeing = 0
        uncertain = 0
        seen: set[tuple[str, str, str]] = set()
        for rel in ctx["discourse_rows"]:
            if rel.target_message_id not in target_msg_ids:
                continue
            if source_msg_ids is not None and rel.source_message_id not in source_msg_ids:
                continue
            if allowed_sender_ids_by_target is not None:
                src_tuple = msg_map.get(rel.source_message_id)
                src_part = src_tuple[2] if src_tuple is not None else None
                allowed_senders = allowed_sender_ids_by_target.get(rel.target_message_id, set())
                if src_part is None or src_part.id not in allowed_senders:
                    continue
            if rel.relation_type in AGREEING_DISCOURSE:
                bucket = "agreeing"
            elif rel.relation_type in DISAGREEING_DISCOURSE:
                bucket = "disagreeing"
            elif rel.relation_type in UNCERTAIN_OR_REPAIR_DISCOURSE:
                bucket = "uncertain"
            else:
                continue
            key = (rel.source_message_id, rel.target_message_id, bucket)
            if key in seen:
                continue
            seen.add(key)
            if bucket == "agreeing":
                agreeing += 1
            elif bucket == "disagreeing":
                disagreeing += 1
            else:
                uncertain += 1
        total = agreeing + disagreeing + uncertain
        return {
            "available": total > 0,
            "agreeing_count": agreeing,
            "disagreeing_count": disagreeing,
            "uncertain_or_repair_count": uncertain,
            "total_classified": total,
            "unavailable_reason": (
                None
                if total > 0
                else (
                    "В завершённом дискурсивном запуске нет размеченных оценок согласия/несогласия "
                    "для этой выборки."
                )
            ),
        }

    def list_participants_roster(
        self,
        corpus_id: str,
        *,
        snapshot_id: str | None = None,
    ) -> dict[str, Any]:
        spec = self.list_participants_roster_cache_spec(corpus_id, snapshot_id=snapshot_id)
        return resolve_cached_json_dict(spec)

    def list_participants_roster_cache_spec(
        self,
        corpus_id: str,
        *,
        snapshot_id: str | None = None,
    ) -> CachedJsonSpec:
        snapshot = self._resolve_snapshot(corpus_id, snapshot_id)
        bypass = has_uncommitted_writes(self.session)
        epochs = read_snapshot_epochs(self.session, corpus_id, snapshot)
        etag_parts = (corpus_id, snapshot.id, epochs.base, epochs.claims)
        etag = build_weak_etag("participants-roster-v4", *etag_parts)
        cache_key = ("participants-roster-v4", db_cache_identity(self.session), etag_parts)
        return CachedJsonSpec(
            cache_key=cache_key,
            etag=etag,
            bypass_cache=bypass,
            producer=lambda: self._compute_participants_roster(corpus_id, snapshot),
            verify_commit=lambda: (
                (after := read_snapshot_epochs(self.session, corpus_id, snapshot)).base
                == epochs.base
                and after.claims == epochs.claims
            ),
            l2_session=self.session,
            l2_corpus_id=corpus_id,
            l2_snapshot_id=snapshot.id,
            l2_namespace="participants-roster-v4",
            l2_key_parts=etag_parts,
        )

    def _compute_participants_roster(
        self,
        corpus_id: str,
        snapshot: CorpusSnapshot,
    ) -> dict[str, Any]:
        part_rows = self.session.execute(
            select(Participant.id, Participant.display_name)
            .where(Participant.corpus_id == corpus_id)
            .order_by(Participant.display_name.asc(), Participant.id.asc())
        ).all()
        hidden = excluded_participants(self.session, corpus_id)
        msg_counts: dict[str, int] = {}
        use_facts = ensure_snapshot_facts(
            self.session,
            corpus_id,
            snapshot,
            allow_backfill=not has_uncommitted_writes(self.session),
        )
        if use_facts:
            count_rows = self.session.execute(
                select(Message.sender_id, func.count())
                .select_from(SnapshotMessageFact)
                .join(Message, Message.id == SnapshotMessageFact.message_id)
                .join(Conversation, Conversation.id == SnapshotMessageFact.conversation_id)
                .where(
                    SnapshotMessageFact.snapshot_id == snapshot.id,
                    Conversation.corpus_id == corpus_id,
                    Message.conversation_id == SnapshotMessageFact.conversation_id,
                    Message.sender_id.is_not(None),
                    SnapshotMessageFact.message_type != "service",
                )
                .group_by(Message.sender_id)
            ).all()
        else:
            count_rows = self.session.execute(
                select(Message.sender_id, func.count())
                .select_from(SnapshotMessageRevision)
                .join(Message, Message.id == SnapshotMessageRevision.message_id)
                .join(Conversation, Conversation.id == Message.conversation_id)
                .join(MessageRevision, MessageRevision.id == SnapshotMessageRevision.revision_id)
                .where(
                    SnapshotMessageRevision.snapshot_id == snapshot.id,
                    Conversation.corpus_id == corpus_id,
                    MessageRevision.message_id == Message.id,
                    Message.sender_id.is_not(None),
                    Message.message_type != "service",
                )
                .group_by(Message.sender_id)
            ).all()
        for sender_id, cnt in count_rows:
            if sender_id is not None:
                msg_counts[sender_id] = int(cnt)

        # Scope live participant claim counts strictly to `snapshot` and its ancestor lineage
        # (never leaking future-snapshot claims into historical snapshot rosters).
        allowed_snaps = self._allowed_snapshot_ids(corpus_id, snapshot)
        claim_counts: dict[str, int] = {}
        if allowed_snaps:
            claim_rows = self.session.execute(
                select(InterpretationPlacement.subject_id, func.count())
                .join(
                    InterpretationRevision,
                    InterpretationRevision.id == InterpretationPlacement.active_revision_id,
                )
                .where(
                    InterpretationPlacement.corpus_id == corpus_id,
                    InterpretationPlacement.view_type == "participant",
                    InterpretationPlacement.subject_id.is_not(None),
                    InterpretationRevision.corpus_id == corpus_id,
                    InterpretationRevision.snapshot_id.in_(allowed_snaps),
                )
                .group_by(InterpretationPlacement.subject_id)
            ).all()
            for subj_id, cnt in claim_rows:
                if subj_id:
                    claim_counts[subj_id] = int(cnt)

        linked_clusters = self._linked_clusters(corpus_id)
        return {
            "corpus_id": corpus_id,
            "snapshot_id": snapshot.id,
            "participants": [
                {
                    "id": pid,
                    "display_name": name,
                    "initials": _initials(name),
                    "snapshot_message_count": msg_counts.get(pid, 0),
                    "linked_accounts_count": max(len(linked_clusters.get(pid, {pid})) - 1, 0),
                    "live_claim_count": claim_counts.get(pid, 0),
                }
                for pid, name in part_rows
                if pid not in hidden
            ],
        }

    # ------------------------------------------------------------------
    # P1.1 · Live Group Portrait
    # ------------------------------------------------------------------

    def get_group_portrait(
        self,
        corpus_id: str,
        *,
        snapshot_id: str | None = None,
        split_at: str | None = None,
        lens: str | None = None,
        censor_window_hours: float = 24.0,
    ) -> dict[str, Any]:
        payload, _etag = self.get_group_portrait_with_etag(
            corpus_id,
            snapshot_id=snapshot_id,
            split_at=split_at,
            lens=lens,
            censor_window_hours=censor_window_hours,
        )
        return payload

    def get_group_portrait_cache_spec(
        self,
        corpus_id: str,
        *,
        snapshot_id: str | None = None,
        split_at: str | None = None,
        lens: str | None = None,
        censor_window_hours: float = 24.0,
    ) -> CachedJsonSpec:
        censor_hours = _validate_censor_window(censor_window_hours)
        if lens is not None and lens not in VALID_LENSES:
            raise InvestigationValidationError(f"Unsupported lens '{lens}'.")
        # Validate explicit split_at BEFORE cache lookup so invalid inputs (including "")
        # never alias split_at=None in the warm cache.
        normalized_split_at: str | None = None
        if split_at is not None:
            normalized_split_at = _format_dt(_parse_iso_utc(split_at, field_name="split_at"))
        snapshot = self._resolve_snapshot(corpus_id, snapshot_id)
        bypass = has_uncommitted_writes(self.session)
        epochs = read_snapshot_epochs(self.session, corpus_id, snapshot)
        etag_parts = (
            corpus_id,
            snapshot.id,
            epochs.base,
            epochs.claims,
            normalized_split_at,
            lens,
            censor_hours,
        )
        etag = build_weak_etag("group-portrait-v3", *etag_parts)
        cache_key = ("group-portrait-v3", db_cache_identity(self.session), etag_parts)
        return CachedJsonSpec(
            cache_key=cache_key,
            etag=etag,
            bypass_cache=bypass,
            producer=lambda: self._compute_group_portrait(
                corpus_id,
                snapshot,
                split_at=split_at,
                lens=lens,
                censor_hours=censor_hours,
                base_epoch=epochs.base,
            ),
            verify_commit=lambda: (
                (after := read_snapshot_epochs(self.session, corpus_id, snapshot)).base
                == epochs.base
                and after.claims == epochs.claims
            ),
            l2_session=self.session,
            l2_corpus_id=corpus_id,
            l2_snapshot_id=snapshot.id,
            l2_namespace="group-portrait-v3",
            l2_key_parts=etag_parts,
        )

    def get_group_portrait_with_etag(
        self,
        corpus_id: str,
        *,
        snapshot_id: str | None = None,
        split_at: str | None = None,
        lens: str | None = None,
        censor_window_hours: float = 24.0,
    ) -> tuple[dict[str, Any], str]:
        spec = self.get_group_portrait_cache_spec(
            corpus_id,
            snapshot_id=snapshot_id,
            split_at=split_at,
            lens=lens,
            censor_window_hours=censor_window_hours,
        )
        return resolve_cached_json_dict(spec), spec.etag

    def _compute_group_portrait(
        self,
        corpus_id: str,
        snapshot: CorpusSnapshot,
        *,
        split_at: str | None,
        lens: str | None,
        censor_hours: float,
        base_epoch: str,
    ) -> dict[str, Any]:
        ctx = self._load_snapshot_context(
            corpus_id,
            snapshot,
            censor_window_hours=censor_hours,
            include_discourse=False,
            base_epoch=base_epoch,
        )
        msg_map = ctx["msg_map"]
        ordered_ids = ctx["ordered_ids"]
        conv_titles = ctx["conv_titles"]
        incoming_by_msg = ctx["incoming_by_msg"]
        outcomes = ctx["reply_outcome_by_msg"]

        resolved_ids = [mid for mid in ordered_ids if msg_map[mid][2] is not None]
        unresolved_count = len(ordered_ids) - len(resolved_ids)
        question_count = sum(1 for mid in ordered_ids if msg_map[mid][1].is_question)

        # 1. Period Comparison: All resolved participants + Continuing-member cohort
        before_ids, after_ids, resolved_split_at, split_strategy, split_reason = (
            self._split_chronological(resolved_ids, msg_map, split_at=split_at)
        )
        reversals_or_notes: list[str] = []
        if split_reason is not None:
            period_comparison: dict[str, Any] = {
                "available": False,
                "unavailable_reason": split_reason,
                "split_at": resolved_split_at,
                "split_strategy": split_strategy,
                "outcome_definition": "received_explicit_reply_from_other_resolved_participant",
                "all_participants": None,
                "continuing_participants": None,
                "continuing_participants_count": 0,
                "before_only_participants_count": 0,
                "after_only_participants_count": 0,
                "reversals_or_notes": [],
            }
        else:
            all_before_strata = self._build_length_strata(before_ids, ctx)
            all_after_strata = self._build_length_strata(after_ids, ctx)
            all_comp, all_limits = compute_comparison_result(all_before_strata, all_after_strata)
            all_comp_payload = {"result": all_comp, "limitations": all_limits}

            before_senders = {msg_map[mid][2].id for mid in before_ids if msg_map[mid][2]}
            after_senders = {msg_map[mid][2].id for mid in after_ids if msg_map[mid][2]}
            continuing_senders = before_senders & after_senders
            before_only = before_senders - after_senders
            after_only = after_senders - before_senders

            cont_before_ids = [
                mid
                for mid in before_ids
                if msg_map[mid][2] and msg_map[mid][2].id in continuing_senders
            ]
            cont_after_ids = [
                mid
                for mid in after_ids
                if msg_map[mid][2] and msg_map[mid][2].id in continuing_senders
            ]
            if cont_before_ids and cont_after_ids:
                cont_comp, cont_limits = compute_comparison_result(
                    self._build_length_strata(cont_before_ids, ctx),
                    self._build_length_strata(cont_after_ids, ctx),
                )
                continuing_payload: dict[str, Any] = {
                    "available": True,
                    "unavailable_reason": None,
                    "result": cont_comp,
                    "limitations": cont_limits,
                }
            else:
                continuing_payload = {
                    "available": False,
                    "unavailable_reason": (
                        "Нет участников с сообщениями в обоих периодах; "
                        "сравнение постоянной когорты недоступно."
                    ),
                    "result": None,
                    "limitations": [],
                }

            # Honest diagnostic notes for Kitagawa reversal, missingness ambiguity, cohort shift
            kit = all_comp.get("kitagawa_decomposition") or {}
            if kit.get("direction_reversal"):
                reversals_or_notes.append(
                    "Обнаружен сдвиг состава (парадокс Симпсона): направление общего изменения "
                    "противоположно изменению внутри сопоставимых по длине сообщений."
                )
            bounds = all_comp.get("missingness_bounds") or {}
            if bounds.get("direction_ambiguous"):
                low_pp = bounds.get("diff_lower_pp")
                high_pp = bounds.get("diff_upper_pp")
                reversals_or_notes.append(
                    "С учётом неразрешённых/цензурированных случаев интервал сдвига пересекает 0 "
                    f"({low_pp:+.1f} .. {high_pp:+.1f} п.п.): "
                    "направление изменения остаётся открытым."
                )
            cont_delta = (
                continuing_payload["result"].get("total_change_pp")
                if continuing_payload["available"]
                else None
            )
            if (
                all_comp.get("total_change_pp") is not None
                and cont_delta is not None
                and (all_comp["total_change_pp"] * cont_delta) < 0
            ):
                reversals_or_notes.append(
                    "Смена состава участников меняет знак тренда: у постоянных участников "
                    f"сдвиг {continuing_payload['result']['total_change_pp']:+.1f} п.п., "
                    f"а по всем участникам {all_comp['total_change_pp']:+.1f} п.п."
                )

            period_comparison = {
                "available": True,
                "unavailable_reason": None,
                "split_at": resolved_split_at,
                "split_strategy": split_strategy,
                "outcome_definition": "received_explicit_reply_from_other_resolved_participant",
                "all_participants": all_comp_payload,
                "continuing_participants": continuing_payload,
                "continuing_participants_count": len(continuing_senders),
                "before_only_participants_count": len(before_only),
                "after_only_participants_count": len(after_only),
                "reversals_or_notes": reversals_or_notes,
            }

        # 2. Descriptive Participation & Attention Table (resolved only; no value scores)
        p_stats: dict[str, dict[str, Any]] = {}
        for p in ctx["participants"]:
            p_stats[p.id] = {
                "participant_id": p.id,
                "display_name": p.display_name,
                "initials": _initials(p.display_name),
                "messages_sent": 0,
                "questions_asked": 0,
                "replies_sent": 0,
                "replies_received": 0,
                "messages_with_reply": 0,
                "unresolved_outcome_messages": 0,
                "partners": set(),
                "threads": set(),
            }

        for mid in resolved_ids:
            msg, rev, part = msg_map[mid]
            if part is None or part.id not in p_stats:
                continue
            st = p_stats[part.id]
            st["messages_sent"] += 1
            if rev.is_question:
                st["questions_asked"] += 1
            st["threads"].update(ctx["msg_threads"].get(mid, set()))
            outcome_state, _ = outcomes.get(mid, ("negative", None))
            if outcome_state == "confirmed":
                st["messages_with_reply"] += 1
            elif outcome_state == "unresolved":
                st["unresolved_outcome_messages"] += 1

        for src_id, tgt_id in ctx["edges"]:
            _, _, src_part = msg_map[src_id]
            _, _, tgt_part = msg_map[tgt_id]
            if src_part is None or tgt_part is None or src_part.id == tgt_part.id:
                continue
            if src_part.id in p_stats:
                p_stats[src_part.id]["replies_sent"] += 1
                p_stats[src_part.id]["partners"].add(tgt_part.id)
            if tgt_part.id in p_stats:
                p_stats[tgt_part.id]["replies_received"] += 1
                p_stats[tgt_part.id]["partners"].add(src_part.id)

        linked_clusters = self._linked_clusters(corpus_id)
        participant_rows: list[dict[str, Any]] = []
        for st in p_stats.values():
            if st["messages_sent"] == 0 and st["replies_received"] == 0:
                continue
            pid = st["participant_id"]
            linked_count = max(len(linked_clusters.get(pid, {pid})) - 1, 0)
            participant_rows.append(
                {
                    "participant_id": pid,
                    "display_name": st["display_name"],
                    "initials": st["initials"],
                    "linked_accounts_count": linked_count,
                    "messages_sent": st["messages_sent"],
                    "questions_asked": st["questions_asked"],
                    "replies_sent": st["replies_sent"],
                    "replies_received": st["replies_received"],
                    "distinct_partners": len(st["partners"]),
                    "threads_participated_in": len(st["threads"]),
                    "incoming_reply_rate_confirmed": _ratio(
                        st["messages_with_reply"], st["messages_sent"]
                    ),
                    "incoming_reply_rate_upper_bound": _ratio(
                        st["messages_with_reply"] + st["unresolved_outcome_messages"],
                        st["messages_sent"],
                    ),
                    "messages_with_reply": st["messages_with_reply"],
                    "unresolved_outcome_messages": st["unresolved_outcome_messages"],
                }
            )
        participant_rows.sort(
            key=lambda r: (
                -r["messages_sent"],
                -r["replies_received"],
                r["display_name"],
                r["participant_id"],
            )
        )

        # 3. Cultural & Social Entries (non-debate requirement of P1.1)
        # 3a) First-observed appearances receiving explicit replies (archive-bounded!)
        first_msg_by_participant: dict[str, tuple[int, str]] = {}
        for idx, mid in enumerate(resolved_ids):
            part = msg_map[mid][2]
            if part is not None and part.id not in first_msg_by_participant:
                first_msg_by_participant[part.id] = (idx, mid)

        welcome_candidates: list[
            tuple[
                int,
                str,
                str,
                _LightPart,
                _LightMsg,
                _LightRev,
                _LightMsg,
                _LightRev,
                _LightPart | None,
            ]
        ] = []
        for pid, (idx, first_mid) in sorted(
            first_msg_by_participant.items(), key=lambda item: item[1][0]
        ):
            if idx == 0:
                continue
            first_msg, first_rev, first_part = msg_map[first_mid]
            if first_part is None:
                continue
            other_replies = sorted(
                (
                    rid
                    for rid in incoming_by_msg.get(first_mid, set())
                    if msg_map[rid][2] is not None and msg_map[rid][2].id != pid
                ),
                key=lambda rid: (_as_utc(msg_map[rid][0].sent_at), rid),
            )
            if not other_replies:
                continue
            reply_msg, reply_rev, reply_part = msg_map[other_replies[0]]
            welcome_candidates.append(
                (
                    len(other_replies),
                    _format_dt(first_msg.sent_at) or "",
                    first_part.id,
                    first_part,
                    first_msg,
                    first_rev,
                    reply_msg,
                    reply_rev,
                    reply_part,
                )
            )
        welcome_candidates.sort(key=lambda w: (-w[0], w[1], w[2]))
        top_welcomes = welcome_candidates[:5]

        # 3a') Newcomers whose first message got no reply from another person within a day
        newcomers_total = 0
        newcomers_answered = 0
        newcomers_unknown = 0
        silent_newcomers: list[str] = []
        archive_start: datetime | None = ctx["archive_min_dt"]
        archive_end: datetime | None = ctx["archive_max_dt"]
        if archive_start is not None and archive_end is not None:
            for pid, (_idx, first_mid) in first_msg_by_participant.items():
                first_at = msg_map[first_mid][0].sent_at
                if first_at <= archive_start + NEWCOMER_AFTER:
                    continue
                newcomers_total += 1
                answered = any(
                    (replier := msg_map[rid][2]) is not None
                    and replier.id != pid
                    and msg_map[rid][0].sent_at <= first_at + NEWCOMER_REPLY_WINDOW
                    for rid in incoming_by_msg.get(first_mid, ())
                )
                if answered:
                    newcomers_answered += 1
                elif first_at > archive_end - NEWCOMER_REPLY_WINDOW:
                    newcomers_unknown += 1
                else:
                    silent_newcomers.append(first_mid)
        silent_newcomers.sort(key=lambda mid: (msg_map[mid][0].sent_at, mid), reverse=True)
        top_silent_newcomers = silent_newcomers[:NEWCOMERS_WITHOUT_REPLY_LIMIT]
        first_week_end = {
            msg_map[mid][2].id: msg_map[mid][0].sent_at + NEWCOMER_FIRST_WEEK
            for mid in top_silent_newcomers
        }
        first_week_counts: dict[str, int] = defaultdict(int)
        if first_week_end:
            for mid in resolved_ids:
                msg, _rev, part = msg_map[mid]
                week_end = first_week_end.get(part.id)
                if week_end is not None and msg.sent_at <= week_end:
                    first_week_counts[part.id] += 1

        # 3b) Joint multi-person exchanges (>=3 distinct resolved participants in one component)
        adj: dict[str, set[str]] = defaultdict(set)
        for src_id, tgt_id in ctx["edges"]:
            if msg_map[src_id][2] is not None and msg_map[tgt_id][2] is not None:
                adj[src_id].add(tgt_id)
                adj[tgt_id].add(src_id)
        visited: set[str] = set()
        joint_candidates: list[
            tuple[int, int, str, str, _LightMsg, _LightRev, dict[str, str], _LightMsg]
        ] = []
        for mid in sorted(adj.keys()):
            if mid in visited:
                continue
            comp: list[str] = []
            stack = [mid]
            visited.add(mid)
            while stack:
                curr = stack.pop()
                comp.append(curr)
                for nxt in adj[curr]:
                    if nxt not in visited:
                        visited.add(nxt)
                        stack.append(nxt)
            comp.sort(key=lambda x: (_as_utc(msg_map[x][0].sent_at), x))
            comp_parts: dict[str, str] = {}
            for cid in comp:
                p = msg_map[cid][2]
                if p is not None:
                    comp_parts[p.id] = p.display_name
            if len(comp_parts) < 3:
                continue
            first_msg, first_rev, _first_part = msg_map[comp[0]]
            last_msg = msg_map[comp[-1]][0]
            joint_candidates.append(
                (
                    len(comp_parts),
                    len(comp),
                    _format_dt(first_msg.sent_at) or "",
                    first_msg.id,
                    first_msg,
                    first_rev,
                    comp_parts,
                    last_msg,
                )
            )
        joint_candidates.sort(key=lambda ep: (-ep[0], -ep[1], ep[2], ep[3]))
        top_joints = joint_candidates[:5]

        # 3c) Unanswered questions (observable non-censored questions with 0 explicit replies)
        unanswered_candidates: list[tuple[int, datetime, str]] = []
        for mid in resolved_ids:
            msg, rev, part = msg_map[mid]
            if part is None or not rev.is_question:
                continue
            state, _ = outcomes.get(mid, ("negative", None))
            if state == "negative":
                unanswered_candidates.append((-rev.char_count, _as_utc(msg.sent_at), msg.id))
        top_unanswered = heapq.nsmallest(5, unanswered_candidates)

        # Fetch revision texts ONLY for the selected top-5 turn cards (<=20 rows total).
        needed_rev_ids: set[str] = set()
        for w in top_welcomes:
            needed_rev_ids.add(w[5].id)
            needed_rev_ids.add(w[7].id)
        for ep in top_joints:
            needed_rev_ids.add(ep[5].id)
        for _neg_len, _sent_iso, mid in top_unanswered:
            needed_rev_ids.add(msg_map[mid][1].id)
        for mid in top_silent_newcomers:
            needed_rev_ids.add(msg_map[mid][1].id)
        rev_texts = self._load_revision_texts(needed_rev_ids)

        newcomers_without_reply: list[dict[str, Any]] = []
        for mid in top_silent_newcomers:
            msg, rev, part = msg_map[mid]
            newcomers_without_reply.append(
                {
                    "participant_id": part.id,
                    "participant_name": part.display_name,
                    "first_message_at": _format_dt(msg.sent_at),
                    "messages_in_first_7_days": first_week_counts[part.id],
                    "opening_turn": _make_turn_card(
                        corpus_id=corpus_id,
                        snapshot_id=snapshot.id,
                        msg=msg,
                        rev=rev,
                        part=part,
                        conversation_title=conv_titles.get(msg.conversation_id, ""),
                        excerpt=rev_texts.get(rev.id, ""),
                        role_note="Первое наблюдаемое сообщение участника в этом снимке",
                        reply_count=self._resolved_other_reply_count(msg.id, part.id, ctx),
                    ),
                }
            )

        first_observed_welcomes: list[dict[str, Any]] = [
            {
                "participant_id": first_part.id,
                "participant_name": first_part.display_name,
                "archive_bounded_first_observed": True,
                "replies_count": replies_cnt,
                "opening_turn": _make_turn_card(
                    corpus_id=corpus_id,
                    snapshot_id=snapshot.id,
                    msg=first_msg,
                    rev=first_rev,
                    part=first_part,
                    conversation_title=conv_titles.get(first_msg.conversation_id, ""),
                    excerpt=rev_texts.get(first_rev.id, ""),
                    role_note="Первое наблюдаемое сообщение участника в этом снимке",
                    reply_count=replies_cnt,
                ),
                "first_reply_turn": _make_turn_card(
                    corpus_id=corpus_id,
                    snapshot_id=snapshot.id,
                    msg=reply_msg,
                    rev=reply_rev,
                    part=reply_part,
                    conversation_title=conv_titles.get(reply_msg.conversation_id, ""),
                    excerpt=rev_texts.get(reply_rev.id, ""),
                    role_note="Первый наблюдаемый ответ",
                    reply_count=self._resolved_other_reply_count(
                        reply_msg.id,
                        reply_part.id if reply_part is not None else None,
                        ctx,
                    ),
                ),
            }
            for (
                replies_cnt,
                _sent_iso,
                _pid,
                first_part,
                first_msg,
                first_rev,
                reply_msg,
                reply_rev,
                reply_part,
            ) in top_welcomes
        ]

        joint_exchanges: list[dict[str, Any]] = [
            {
                "anchor_message_id": first_msg.id,
                "anchor_revision_id": first_rev.id,
                "conversation_id": first_msg.conversation_id,
                "conversation_title": conv_titles.get(first_msg.conversation_id, ""),
                "distinct_participants_count": n_parts,
                "participant_names": [comp_parts[pid] for pid in sorted(comp_parts)],
                "turn_count": n_turns,
                "started_at": _format_dt(first_msg.sent_at),
                "ended_at": _format_dt(last_msg.sent_at),
                "excerpt": rev_texts.get(first_rev.id, "")[:240],
                "counted_as_single_joint_event": True,
                "source_anchor": {
                    "corpus_id": corpus_id,
                    "snapshot_id": snapshot.id,
                    "message_id": first_msg.id,
                    "revision_id": first_rev.id,
                },
            }
            for (
                n_parts,
                n_turns,
                _started,
                _anchor_mid,
                first_msg,
                first_rev,
                comp_parts,
                last_msg,
            ) in top_joints
        ]

        unanswered_questions: list[dict[str, Any]] = []
        for _neg_len, _sent_iso, mid in top_unanswered:
            msg, rev, part = msg_map[mid]
            unanswered_questions.append(
                _make_turn_card(
                    corpus_id=corpus_id,
                    snapshot_id=snapshot.id,
                    msg=msg,
                    rev=rev,
                    part=part,
                    conversation_title=conv_titles.get(msg.conversation_id, ""),
                    excerpt=rev_texts.get(rev.id, ""),
                    role_note=(
                        "Вопрос без наблюдаемого явного ответа в снимке "
                        "(молчание не трактуется как отказ или несогласие)"
                    ),
                    reply_count=0,
                )
            )

        # 4. Previews from AtlasService & Snapshot-Safe Live Group Claims
        if ctx["latest_threads_by_key"]:
            atlas = AtlasService(self.session)
            threads_preview = atlas.list_threads(corpus_id, snapshot_id=snapshot.id)[:5]
        else:
            threads_preview = []

        # Filter live claims strictly for snapshot scope (never leak S2 claims into S1)
        inv_service = InvestigationService(self.session)
        allowed_snaps = self._allowed_snapshot_ids(corpus_id, snapshot)
        raw_group_claims = inv_service.list_live_claims(
            corpus_id,
            view_type="group",
            lens=None,
            preloaded_participants=ctx["participants"],
        )
        live_claims = self._filter_live_claims_for_snapshot(
            corpus_id,
            snapshot,
            raw_group_claims,
            lens=lens,
            allowed_snaps=allowed_snaps,
        )

        # Build snapshot-scoped pairs preview (only pairs with replies on THIS snapshot OR
        # live pair claims valid on THIS snapshot — never leaking future-snapshot zero-reply pairs)
        raw_pair_claims = inv_service.list_live_claims(
            corpus_id,
            view_type="pair",
            lens=None,
            preloaded_participants=ctx["participants"],
        )
        scoped_pair_claims = self._filter_live_claims_for_snapshot(
            corpus_id,
            snapshot,
            raw_pair_claims,
            lens=None,
            allowed_snaps=allowed_snaps,
        )
        scoped_pair_claim_counts: dict[str, int] = defaultdict(int)
        for item in scoped_pair_claims["items"]:
            if item.get("subject_id"):
                scoped_pair_claim_counts[item["subject_id"]] += 1

        # Compute snapshot-scoped pairs preview directly from already-loaded ctx["edges"]
        # (eliminating a duplicate full-snapshot scan through AtlasService.list_pairs!).
        part_by_id = ctx["part_by_id"]
        pair_counts: dict[str, dict[str, int]] = defaultdict(
            lambda: {"a_to_b": 0, "b_to_a": 0, "total": 0}
        )
        for src_id, tgt_id in ctx["edges"]:
            src_part = msg_map[src_id][2]
            tgt_part = msg_map[tgt_id][2]
            if src_part is None or tgt_part is None or src_part.id == tgt_part.id:
                continue
            pkey = canonical_pair_key(src_part.id, tgt_part.id)
            a_id, _ = pkey.split(":")
            if src_part.id == a_id:
                pair_counts[pkey]["a_to_b"] += 1
            else:
                pair_counts[pkey]["b_to_a"] += 1
            pair_counts[pkey]["total"] += 1

        for pkey, cnt in scoped_pair_claim_counts.items():
            if cnt > 0:
                pair_counts.setdefault(pkey, {"a_to_b": 0, "b_to_a": 0, "total": 0})

        ordered_pair_keys = sorted(
            pair_counts.keys(),
            key=lambda k: (-pair_counts[k]["total"], -scoped_pair_claim_counts.get(k, 0), k),
        )
        pairs_preview: list[dict[str, Any]] = []
        for pkey in ordered_pair_keys:
            counts = pair_counts[pkey]
            scoped_claims_cnt = scoped_pair_claim_counts.get(pkey, 0)
            if counts["total"] == 0 and scoped_claims_cnt == 0:
                continue
            parts = pkey.split(":")
            if len(parts) != 2:
                continue
            a_id, b_id = parts
            pa = part_by_id.get(a_id)
            pb = part_by_id.get(b_id)
            if pa is None or pb is None:
                continue
            pairs_preview.append(
                {
                    "pair_key": pkey,
                    "participant_a": {
                        "id": pa.id,
                        "display_name": pa.display_name,
                        "initials": _initials(pa.display_name),
                    },
                    "participant_b": {
                        "id": pb.id,
                        "display_name": pb.display_name,
                        "initials": _initials(pb.display_name),
                    },
                    "a_to_b_replies": counts["a_to_b"],
                    "b_to_a_replies": counts["b_to_a"],
                    "total_directed_replies": counts["total"],
                    "live_claim_count": scoped_claims_cnt,
                }
            )
            if len(pairs_preview) >= 5:
                break

        # 5. Deterministic Archive-Grounded Discovery Leads (never invented!)
        discovery_leads: list[dict[str, Any]] = []
        if period_comparison["available"]:
            all_res = period_comparison["all_participants"]["result"]
            kit = all_res.get("kitagawa_decomposition") or {}
            bounds = all_res.get("missingness_bounds") or {}
            if kit.get("direction_reversal"):
                common_change = kit["total_common_change_pp"]
                dropped_any = bool(
                    kit.get("dropped_before_strata") or kit.get("dropped_after_strata")
                )
                pooled_note = (
                    f" (с учётом несопоставимых страт общий сдвиг: "
                    f"{all_res['total_change_pp']:+.1f} п.п.)"
                    if dropped_any and all_res.get("total_change_pp") is not None
                    else ""
                )
                discovery_leads.append(
                    {
                        "lead_id": "lead-kitagawa-reversal",
                        "lens": "historical",
                        "title": (
                            "Общий сдвиг откликов расходится с динамикой внутри "
                            "сопоставимых сообщений"
                        ),
                        "summary": (
                            f"На общей области сравнения сдвиг составил {common_change:+.1f} п.п., "
                            f"тогда как внутри сопоставимых контекстов: "
                            f"{kit['within_context_change_pp']:+.1f} п.п. "
                            f"(вклад состава: {kit['composition_change_pp']:+.1f} п.п.)"
                            f"{pooled_note}."
                        ),
                        "why_worth_checking": (
                            "Показывает, изменилось ли поведение участников или сместился "
                            "состав тем и длины реплик."
                        ),
                        "target_view": "group",
                        "target_subject_id": None,
                        "source_anchor": None,
                    }
                )
            elif bounds.get("direction_ambiguous"):
                discovery_leads.append(
                    {
                        "lead_id": "lead-missingness-ambiguity",
                        "lens": "historical",
                        "title": "Границы неопределённости пересекают ноль в сравнении периодов",
                        "summary": (
                            f"Возможный диапазон сдвига от {bounds['diff_lower_pp']:+.1f} до "
                            f"{bounds['diff_upper_pp']:+.1f} п.п. из-за "
                            f"{bounds['decisive_unresolved_count']} "
                            "неразрешённых/цензурированных случаев."
                        ),
                        "why_worth_checking": (
                            "Проверьте решающую страту до того, как делать вывод "
                            "об улучшении или ухудшении."
                        ),
                        "target_view": "group",
                        "target_subject_id": None,
                        "source_anchor": None,
                    }
                )

        # Participant with strongest outgoing-vs-incoming contrast (minimum 3 messages)
        eligible_people = [r for r in participant_rows if r["messages_sent"] >= 3]
        if eligible_people:
            standout = max(
                eligible_people,
                key=lambda r: (
                    abs(r["replies_received"] - r["replies_sent"]),
                    r["messages_sent"],
                    r["participant_id"],
                ),
            )
            discovery_leads.append(
                {
                    "lead_id": f"lead-person-{standout['participant_id']}",
                    "lens": "personal",
                    "title": f"Двусторонний профиль: {standout['display_name']}",
                    "summary": (
                        f"{standout['messages_sent']} сообщений, {standout['replies_sent']} "
                        f"исходящих ответов и {standout['replies_received']} входящих откликов "
                        f"с {standout['distinct_partners']} собеседниками."
                    ),
                    "why_worth_checking": (
                        "Сравните, меняется ли стиль и отклик участника по собеседникам, "
                        "темам и периодам."
                    ),
                    "target_view": "participant",
                    "target_subject_id": standout["participant_id"],
                    "source_anchor": None,
                }
            )

        active_reply_pairs = [p for p in pairs_preview if p["total_directed_replies"] > 0]
        if active_reply_pairs:
            top_pair = active_reply_pairs[0]
            discovery_leads.append(
                {
                    "lead_id": f"lead-pair-{top_pair['pair_key']}",
                    "lens": "relational",
                    "title": (
                        f"Активная пара: {top_pair['participant_a']['display_name']} ↔ "
                        f"{top_pair['participant_b']['display_name']}"
                    ),
                    "summary": (
                        f"{top_pair['total_directed_replies']} явных направленных ответов "
                        f"({top_pair['a_to_b_replies']} / {top_pair['b_to_a_replies']})."
                    ),
                    "why_worth_checking": (
                        "Отделите плотность вовлечённости от выраженного "
                        "согласия/несогласия и проверьте триады."
                    ),
                    "target_view": "pair",
                    "target_subject_id": top_pair["pair_key"],
                    "source_anchor": None,
                }
            )

        if threads_preview:
            long_gap = next(
                (t for t in threads_preview if t.get("has_long_gap")),
                threads_preview[0],
            )
            discovery_leads.append(
                {
                    "lead_id": f"lead-idea-{long_gap['thread_key']}",
                    "lens": "intellectual",
                    "title": f"Возвращающаяся ветка: {long_gap['title']}",
                    "summary": (
                        f"{long_gap['turn_count']} реплик, v{long_gap['version']}"
                        + (
                            f", максимальный разрыв {long_gap['max_gap_hours']} ч."
                            if long_gap.get("has_long_gap")
                            else "."
                        )
                    ),
                    "why_worth_checking": (
                        "Проследите, какие оговорки появились или потерялись при возвращении темы."
                    ),
                    "target_view": "idea",
                    "target_subject_id": long_gap["thread_key"],
                    "source_anchor": None,
                }
            )

        if first_observed_welcomes:
            w = first_observed_welcomes[0]
            discovery_leads.append(
                {
                    "lead_id": f"lead-welcome-{w['participant_id']}",
                    "lens": "cultural",
                    "title": f"Первое наблюдаемое появление: {w['participant_name']}",
                    "summary": (
                        f"Первая наблюдаемая реплика участника получила {w['replies_count']} "
                        "явных ответов в снимке."
                    ),
                    "why_worth_checking": (
                        "Показывает наблюдаемую реакцию группы на дебютную реплику "
                        "без домысливания даты вступления."
                    ),
                    "target_view": "source",
                    "target_subject_id": w["participant_id"],
                    "source_anchor": w["opening_turn"]["source_anchor"],
                }
            )
        elif joint_exchanges:
            je = joint_exchanges[0]
            discovery_leads.append(
                {
                    "lead_id": f"lead-joint-{je['anchor_message_id']}",
                    "lens": "social",
                    "title": (
                        "Совместный обмен с участием "
                        f"{je['distinct_participants_count']} собеседников"
                    ),
                    "summary": (
                        f"Цепочка из {je['turn_count']} реплик "
                        f"({', '.join(je['participant_names'][:4])})."
                    ),
                    "why_worth_checking": (
                        "Учитывается как единое многостороннее событие, а не сумма несвязанных пар."
                    ),
                    "target_view": "source",
                    "target_subject_id": None,
                    "source_anchor": je["source_anchor"],
                }
            )

        lead_lens_counts: dict[str, int] = {}
        for lead in discovery_leads:
            lead_lens = lead.get("lens")
            if lead_lens:
                lead_lens_counts[lead_lens] = lead_lens_counts.get(lead_lens, 0) + 1
        if lens is not None:
            discovery_leads = [lead for lead in discovery_leads if lead["lens"] == lens]

        return {
            "corpus_id": corpus_id,
            "snapshot_id": snapshot.id,
            "snapshot_manifest_hash": snapshot.manifest_hash,
            "archive_min_sent_at": _format_dt(ctx["archive_min_dt"]),
            "archive_max_sent_at": _format_dt(ctx["archive_max_dt"]),
            "coverage": {
                "total_messages": len(ordered_ids),
                "resolved_sender_messages": len(resolved_ids),
                "unresolved_sender_messages": unresolved_count,
                "resolved_participants_count": len(
                    {msg_map[mid][2].id for mid in resolved_ids if msg_map[mid][2] is not None}
                ),
                "total_corpus_participants_count": len(ctx["participants"]),
                "conversations_count": len(conv_titles),
                "explicit_replies_in_snapshot": len(ctx["edges"]),
                "missing_reply_targets_count": len(ctx["missing_reply_target_msg_ids"]),
                "question_messages_count": question_count,
                "right_censored_messages_count": ctx["right_censored_count"],
                "censor_window_hours": censor_hours,
                "continuing_threads_count": len(ctx["latest_threads_by_key"]),
                "live_group_claims_count": len(live_claims["items"]),
                "archive_bounded_note": (
                    "Все наблюдения ограничены этим снимком архива: первые появления, "
                    "число ответов и отсутствие откликов не отражают внешнее общение "
                    "или сообщения, удалённые до экспорта."
                ),
                "unresolved_excluded_note": (
                    f"Сообщений с неразрешённым отправителем: {unresolved_count} "
                    "(исключены из персональных агрегатов и парных счётчиков, "
                    "но доступны в исходном контексте)."
                ),
            },
            "period_comparison": period_comparison,
            "reply_activity": self._build_reply_activity(ctx),
            "attention_and_roles": {
                "participants": participant_rows[:20],
                "total_active_resolved_participants": len(participant_rows),
                "unresolved_sender_messages_excluded": unresolved_count,
            },
            "cultural_and_social_entries": {
                "first_observed_welcomes": first_observed_welcomes,
                "newcomers_without_reply": newcomers_without_reply,
                "newcomers_total": newcomers_total,
                "newcomers_answered_within_24h": newcomers_answered,
                "newcomers_outcome_unknown": newcomers_unknown,
                "joint_multi_person_exchanges": joint_exchanges,
                "unanswered_questions": unanswered_questions,
            },
            "continuing_threads_preview": threads_preview,
            "active_pairs_preview": pairs_preview,
            "discovery_leads": discovery_leads[:6],
            "lead_lens_counts": lead_lens_counts,
            "live_claims": live_claims,
        }

    # ------------------------------------------------------------------
    # P1.2 · Bidirectional Contextual Participant Portrait
    # ------------------------------------------------------------------

    def get_participant_portrait(
        self,
        corpus_id: str,
        participant_id: str,
        *,
        snapshot_id: str | None = None,
        lens: str | None = None,
        censor_window_hours: float = 24.0,
        include_linked_accounts: bool = False,
    ) -> dict[str, Any]:
        payload, _etag = self.get_participant_portrait_with_etag(
            corpus_id,
            participant_id,
            snapshot_id=snapshot_id,
            lens=lens,
            censor_window_hours=censor_window_hours,
            include_linked_accounts=include_linked_accounts,
        )
        return payload

    def get_participant_score(
        self,
        corpus_id: str,
        participant_id: str,
        *,
        snapshot_id: str | None = None,
        page: int = 0,
        censor_window_hours: float = 24.0,
        include_linked_accounts: bool = False,
    ) -> dict[str, Any]:
        """One page of the score; the portrait itself already carries page 0."""
        censor_hours = _validate_censor_window(censor_window_hours)
        snapshot = self._resolve_snapshot(corpus_id, snapshot_id)
        verified_id = self._require_participant_exists(corpus_id, participant_id)
        ctx = self._load_snapshot_context(
            corpus_id, snapshot, censor_window_hours=censor_hours, include_discourse=False
        )
        accounts = {verified_id}
        if include_linked_accounts:
            accounts = self._linked_clusters(corpus_id).get(verified_id, accounts)
        msg_map = ctx["msg_map"]
        person_ids = [
            mid
            for mid in ctx["ordered_ids"]
            if (part := msg_map[mid][2]) is not None and part.id in accounts
        ]
        return self._build_participant_score(ctx, person_ids, page)

    def get_participant_portrait_cache_spec(
        self,
        corpus_id: str,
        participant_id: str,
        *,
        snapshot_id: str | None = None,
        lens: str | None = None,
        censor_window_hours: float = 24.0,
        include_linked_accounts: bool = False,
    ) -> CachedJsonSpec:
        censor_hours = _validate_censor_window(censor_window_hours)
        if lens is not None and lens not in VALID_LENSES:
            raise InvestigationValidationError(f"Unsupported lens '{lens}'.")
        snapshot = self._resolve_snapshot(corpus_id, snapshot_id)
        verified_participant_id = self._require_participant_exists(corpus_id, participant_id)
        bypass = has_uncommitted_writes(self.session)
        epochs = read_snapshot_epochs(self.session, corpus_id, snapshot)
        etag_parts = (
            corpus_id,
            snapshot.id,
            verified_participant_id,
            epochs.base,
            epochs.discourse,
            epochs.claims,
            lens or "",
            censor_hours,
            bool(include_linked_accounts),
        )
        etag = build_weak_etag("participant-portrait-v4", *etag_parts)
        cache_key = ("participant-portrait-v4", db_cache_identity(self.session), etag_parts)
        return CachedJsonSpec(
            cache_key=cache_key,
            etag=etag,
            bypass_cache=bypass,
            producer=lambda: self._compute_participant_portrait(
                corpus_id,
                snapshot,
                verified_participant_id,
                lens=lens,
                censor_hours=censor_hours,
                include_linked_accounts=include_linked_accounts,
                base_epoch=epochs.base,
                discourse_epoch=epochs.discourse,
            ),
            verify_commit=lambda: (
                (after := read_snapshot_epochs(self.session, corpus_id, snapshot)).base
                == epochs.base
                and after.discourse == epochs.discourse
                and after.claims == epochs.claims
            ),
            l2_session=self.session,
            l2_corpus_id=corpus_id,
            l2_snapshot_id=snapshot.id,
            l2_namespace="participant-portrait-v4",
            l2_key_parts=etag_parts,
        )

    def get_participant_portrait_with_etag(
        self,
        corpus_id: str,
        participant_id: str,
        *,
        snapshot_id: str | None = None,
        lens: str | None = None,
        censor_window_hours: float = 24.0,
        include_linked_accounts: bool = False,
    ) -> tuple[dict[str, Any], str]:
        spec = self.get_participant_portrait_cache_spec(
            corpus_id,
            participant_id,
            snapshot_id=snapshot_id,
            lens=lens,
            censor_window_hours=censor_window_hours,
            include_linked_accounts=include_linked_accounts,
        )
        return resolve_cached_json_dict(spec), spec.etag

    def _compute_participant_portrait(
        self,
        corpus_id: str,
        snapshot: CorpusSnapshot,
        participant_id: str,
        *,
        lens: str | None,
        censor_hours: float,
        include_linked_accounts: bool,
        base_epoch: str,
        discourse_epoch: str,
    ) -> dict[str, Any]:
        ctx = self._load_snapshot_context(
            corpus_id,
            snapshot,
            censor_window_hours=censor_hours,
            include_discourse=True,
            base_epoch=base_epoch,
            discourse_epoch=discourse_epoch,
        )
        participant = ctx["part_by_id"].get(participant_id) or self._require_participant(
            corpus_id, participant_id
        )
        msg_map = ctx["msg_map"]
        ordered_ids = ctx["ordered_ids"]
        conv_titles = ctx["conv_titles"]
        outgoing_by_msg = ctx["outgoing_by_msg"]
        outcomes = ctx["reply_outcome_by_msg"]

        linked_clusters = self._linked_clusters(corpus_id)
        cluster_ids = linked_clusters.get(participant.id, {participant.id})
        linked_accounts_count = max(len(cluster_ids) - 1, 0)
        using_cluster = bool(include_linked_accounts and linked_accounts_count > 0)
        target_ids = cluster_ids if using_cluster else {participant.id}
        part_by_id = ctx["part_by_id"]
        included_accounts = [
            {
                "id": pid,
                "display_name": (
                    part_by_id[pid].display_name if pid in part_by_id else participant.display_name
                ),
            }
            for pid in sorted(
                target_ids,
                key=lambda x: (
                    x != participant.id,
                    (part_by_id[x].display_name if x in part_by_id else "").casefold(),
                ),
            )
        ]

        resolved_ids = [mid for mid in ordered_ids if msg_map[mid][2] is not None]
        unresolved_count = len(ordered_ids) - len(resolved_ids)
        person_ids = [mid for mid in resolved_ids if msg_map[mid][2].id in target_ids]
        person_set = set(person_ids)
        # The person's other confirmed accounts are not "other people", joined view or not.
        others_ids = [mid for mid in resolved_ids if msg_map[mid][2].id not in cluster_ids]

        # Direction 1: Outgoing contributions
        own_ids = [mid for mid in person_ids if not msg_map[mid][1].is_forwarded]
        own_measures = _text_measures(msg_map[mid][1] for mid in own_ids)
        p_questions = [mid for mid in own_ids if msg_map[mid][1].is_question]
        p_opening = [
            mid
            for mid in person_ids
            if not outgoing_by_msg.get(mid) and not msg_map[mid][0].reply_to_external_id
        ]

        # Directional partner accounting
        partner_stats: dict[str, dict[str, int]] = defaultdict(
            lambda: {
                "sent_to_partner": 0,
                "received_from_partner": 0,
                "questions_to_partner": 0,
                "questions_from_partner": 0,
            }
        )
        replies_sent_to_others = 0
        replies_received_from_others = 0
        questions_received_from_others = 0
        unresolved_replies_received = 0
        incoming_reply_pairs: list[tuple[str, str]] = []  # (person_msg_id, reply_msg_id)

        for src_id, tgt_id in ctx["edges"]:
            _, src_rev, src_part = msg_map[src_id]
            _, _, tgt_part = msg_map[tgt_id]
            if src_id in person_set and tgt_part is not None and tgt_part.id not in target_ids:
                replies_sent_to_others += 1
                partner_stats[tgt_part.id]["sent_to_partner"] += 1
                if src_rev.is_question:
                    partner_stats[tgt_part.id]["questions_to_partner"] += 1
            elif tgt_id in person_set:
                if src_part is None:
                    unresolved_replies_received += 1
                elif src_part.id not in target_ids:
                    replies_received_from_others += 1
                    partner_stats[src_part.id]["received_from_partner"] += 1
                    incoming_reply_pairs.append((tgt_id, src_id))
                    if src_rev.is_question:
                        questions_received_from_others += 1
                        partner_stats[src_part.id]["questions_from_partner"] += 1

        baseline = _median_person(ctx, others_ids, linked_clusters)

        # Incoming reception stats on participant's own messages
        confirmed_replied = 0
        unresolved_outcome = 0
        right_censored_p = 0
        for mid in person_ids:
            state, reason = outcomes.get(mid, ("negative", None))
            if state == "confirmed":
                confirmed_replied += 1
            elif state == "unresolved":
                unresolved_outcome += 1
                if reason == "right_censored_end_of_archive":
                    right_censored_p += 1

        # Representative & atypical outgoing turns: own words only, resolved other replies only.
        used_rep_ids: set[str] = set()
        rep_specs: list[tuple[str, str, int]] = []
        if own_ids:
            top_substantive = max(
                own_ids,
                key=lambda mid: (
                    self._resolved_other_reply_count(mid, target_ids, ctx),
                    msg_map[mid][1].own_char_count,
                    mid,
                ),
            )
            used_rep_ids.add(top_substantive)
            rep_specs.append(
                (
                    top_substantive,
                    "Показательная содержательная / обсуждаемая реплика",
                    self._resolved_other_reply_count(top_substantive, target_ids, ctx),
                )
            )
            q_candidates = [mid for mid in p_questions if mid not in used_rep_ids]
            if q_candidates:
                best_q = max(
                    q_candidates,
                    key=lambda mid: (
                        self._resolved_other_reply_count(mid, target_ids, ctx),
                        msg_map[mid][1].own_char_count,
                        mid,
                    ),
                )
                used_rep_ids.add(best_q)
                rep_specs.append(
                    (
                        best_q,
                        "Показательный вопрос участника",
                        self._resolved_other_reply_count(best_q, target_ids, ctx),
                    )
                )
            open_candidates = [
                mid
                for mid in p_opening
                if mid not in used_rep_ids and not msg_map[mid][1].is_forwarded
            ]
            if open_candidates:
                best_open = max(
                    open_candidates,
                    key=lambda mid: (msg_map[mid][1].own_char_count, mid),
                )
                used_rep_ids.add(best_open)
                rep_specs.append(
                    (
                        best_open,
                        "Инициирующая (не ответная) реплика",
                        self._resolved_other_reply_count(best_open, target_ids, ctx),
                    )
                )

        atypical_specs: list[tuple[str, str, int]] = []
        if len(own_ids) >= 2:
            unanswered_p = [
                mid
                for mid in own_ids
                if mid not in used_rep_ids
                and outcomes.get(mid, ("negative", None))[0] == "negative"
            ]
            if unanswered_p:
                pick = max(
                    unanswered_p,
                    key=lambda mid: (
                        msg_map[mid][1].is_question,
                        msg_map[mid][1].own_char_count,
                        mid,
                    ),
                )
                used_rep_ids.add(pick)
                atypical_specs.append(
                    (pick, "Реплика без наблюдаемого явного ответа в снимке", 0)
                )
            remaining = [mid for mid in own_ids if mid not in used_rep_ids]
            non_empty_remaining = [mid for mid in remaining if msg_map[mid][1].own_char_count > 0]
            brief_candidates = non_empty_remaining or remaining
            if brief_candidates:
                shortest = min(
                    brief_candidates,
                    key=lambda mid: (msg_map[mid][1].own_char_count, mid),
                )
                atypical_specs.append(
                    (
                        shortest,
                        "Контрастная краткая реплика",
                        self._resolved_other_reply_count(shortest, target_ids, ctx),
                    )
                )

        # Incoming examples (what others ask or return to this participant)
        incoming_reply_pairs.sort(
            key=lambda pair: (
                not msg_map[pair[1]][1].is_question,
                -msg_map[pair[1]][1].own_char_count,
                _as_utc(msg_map[pair[1]][0].sent_at),
                pair[1],
            )
        )
        selected_incoming_pairs: list[tuple[str, str]] = []
        seen_in_replies: set[str] = set()
        for target_mid, reply_mid in incoming_reply_pairs:
            if reply_mid in seen_in_replies:
                continue
            seen_in_replies.add(reply_mid)
            selected_incoming_pairs.append((target_mid, reply_mid))
            if len(selected_incoming_pairs) >= 3:
                break

        unack_candidates: list[tuple[bool, int, str]] = []
        for mid in own_ids:
            if outcomes.get(mid, ("negative", None))[0] == "negative":
                _, r, _ = msg_map[mid]
                unack_candidates.append((not r.is_question, -r.own_char_count, mid))
        top_unack_ids = [mid for _not_q, _neg_len, mid in heapq.nsmallest(2, unack_candidates)]

        # Batch-load revision texts ONLY for the selected ~13 turn cards.
        needed_rev_ids: set[str] = set()
        for mid, _note, _rc in rep_specs:
            needed_rev_ids.add(msg_map[mid][1].id)
        for mid, _note, _rc in atypical_specs:
            needed_rev_ids.add(msg_map[mid][1].id)
        for target_mid, reply_mid in selected_incoming_pairs:
            needed_rev_ids.add(msg_map[target_mid][1].id)
            needed_rev_ids.add(msg_map[reply_mid][1].id)
        for mid in top_unack_ids:
            needed_rev_ids.add(msg_map[mid][1].id)
        rev_texts = self._load_revision_texts(needed_rev_ids)

        representative_turns: list[dict[str, Any]] = []
        for mid, role_note, rc in rep_specs:
            m, r, p = msg_map[mid]
            representative_turns.append(
                _make_turn_card(
                    corpus_id=corpus_id,
                    snapshot_id=snapshot.id,
                    msg=m,
                    rev=r,
                    part=p,
                    conversation_title=conv_titles.get(m.conversation_id, ""),
                    excerpt=rev_texts.get(r.id, ""),
                    role_note=role_note,
                    reply_count=rc,
                )
            )

        atypical_turns: list[dict[str, Any]] = []
        for mid, role_note, rc in atypical_specs:
            m, r, p = msg_map[mid]
            atypical_turns.append(
                _make_turn_card(
                    corpus_id=corpus_id,
                    snapshot_id=snapshot.id,
                    msg=m,
                    rev=r,
                    part=p,
                    conversation_title=conv_titles.get(m.conversation_id, ""),
                    excerpt=rev_texts.get(r.id, ""),
                    role_note=role_note,
                    reply_count=rc,
                )
            )

        incoming_examples: list[dict[str, Any]] = []
        for target_mid, reply_mid in selected_incoming_pairs:
            tm, tr, tp = msg_map[target_mid]
            rm, rr, rp = msg_map[reply_mid]
            incoming_examples.append(
                {
                    "is_incoming_question": rr.is_question,
                    "target_turn": _make_turn_card(
                        corpus_id=corpus_id,
                        snapshot_id=snapshot.id,
                        msg=tm,
                        rev=tr,
                        part=tp,
                        conversation_title=conv_titles.get(tm.conversation_id, ""),
                        excerpt=rev_texts.get(tr.id, ""),
                        role_note="Реплика участника, на которую откликнулись",
                        reply_count=self._resolved_other_reply_count(
                            tm.id,
                            tp.id if tp is not None else None,
                            ctx,
                        ),
                    ),
                    "incoming_turn": _make_turn_card(
                        corpus_id=corpus_id,
                        snapshot_id=snapshot.id,
                        msg=rm,
                        rev=rr,
                        part=rp,
                        conversation_title=conv_titles.get(rm.conversation_id, ""),
                        excerpt=rev_texts.get(rr.id, ""),
                        role_note=(
                            "Входящий вопрос к участнику"
                            if rr.is_question
                            else "Входящий содержательный ответ участнику"
                        ),
                        reply_count=self._resolved_other_reply_count(
                            rm.id,
                            rp.id if rp is not None else None,
                            ctx,
                        ),
                    ),
                }
            )

        unacknowledged_examples: list[dict[str, Any]] = []
        for mid in top_unack_ids:
            m, r, p = msg_map[mid]
            unacknowledged_examples.append(
                _make_turn_card(
                    corpus_id=corpus_id,
                    snapshot_id=snapshot.id,
                    msg=m,
                    rev=r,
                    part=p,
                    conversation_title=conv_titles.get(m.conversation_id, ""),
                    excerpt=rev_texts.get(r.id, ""),
                    role_note="Без наблюдаемого явного ответа (вне цензурированного хвоста)",
                    reply_count=0,
                )
            )

        # Expressed alignment received on this participant's messages (SEPARATE from reply volume!)
        alignment_received = self._compute_alignment_summary(
            ctx,
            target_msg_ids=person_set,
            source_msg_ids={
                mid for mid in resolved_ids if msg_map[mid][2].id not in target_ids
            },
        )

        # Partners list (with canonical pair_key for one-click jump to Relationships Atlas)
        part_by_id = ctx["part_by_id"]
        partners_list: list[dict[str, Any]] = []
        for other_id, st in partner_stats.items():
            other = part_by_id.get(other_id)
            if other is None:
                continue
            total = st["sent_to_partner"] + st["received_from_partner"]
            partners_list.append(
                {
                    "participant_id": other.id,
                    "display_name": other.display_name,
                    "initials": _initials(other.display_name),
                    "pair_key": canonical_pair_key(participant.id, other.id),
                    "sent_to_partner": st["sent_to_partner"],
                    "received_from_partner": st["received_from_partner"],
                    "questions_to_partner": st["questions_to_partner"],
                    "questions_from_partner": st["questions_from_partner"],
                    "total_replies": total,
                }
            )
        partners_list.sort(
            key=lambda row: (-row["total_replies"], row["display_name"], row["participant_id"])
        )

        # Conversations & Continuing threads this participant appears in
        conv_counts: dict[str, int] = defaultdict(int)
        for mid in person_ids:
            conv_counts[msg_map[mid][0].conversation_id] += 1
        available_conversations = [
            {
                "conversation_id": cid,
                "title": conv_titles.get(cid, cid),
                "message_count": cnt,
            }
            for cid, cnt in sorted(conv_counts.items(), key=lambda item: (-item[1], item[0]))
        ]

        available_threads: list[dict[str, Any]] = []
        for tkey, thread in sorted(ctx["latest_threads_by_key"].items()):
            members = ctx["thread_members_by_key"].get(tkey, set())
            overlap = len(members & person_set)
            if overlap > 0:
                available_threads.append(
                    {
                        "thread_key": tkey,
                        "thread_id": thread.id,
                        "title": thread.title,
                        "version": thread.version,
                        "debate_category": thread.debate_category,
                        "participant_message_count": overlap,
                        "total_thread_messages": len(members),
                    }
                )
        available_threads.sort(
            key=lambda t: (-t["participant_message_count"], t["thread_key"])
        )

        raw_person_claims = InvestigationService(self.session).list_live_claims(
            corpus_id,
            view_type="participant",
            subject_id=participant.id,
            lens=None,
            preloaded_participants=ctx["participants"],
        )
        live_claims = self._filter_live_claims_for_snapshot(
            corpus_id,
            snapshot,
            raw_person_claims,
            lens=lens,
        )

        return {
            "corpus_id": corpus_id,
            "snapshot_id": snapshot.id,
            "snapshot_manifest_hash": snapshot.manifest_hash,
            "scope_mode": "linked_cluster" if using_cluster else "single_account",
            "linked_accounts_count": linked_accounts_count,
            "included_accounts": included_accounts,
            "archive_min_sent_at": _format_dt(ctx["archive_min_dt"]),
            "archive_max_sent_at": _format_dt(ctx["archive_max_dt"]),
            "participant": {
                "id": participant.id,
                "display_name": participant.display_name,
                "initials": _initials(participant.display_name),
            },
            "coverage": {
                "snapshot_total_messages": len(ordered_ids),
                "snapshot_resolved_messages": len(resolved_ids),
                "snapshot_unresolved_sender_messages": unresolved_count,
                "participant_messages_count": len(person_ids),
                "first_observed_at": (
                    _format_dt(msg_map[person_ids[0]][0].sent_at) if person_ids else None
                ),
                "last_observed_at": (
                    _format_dt(msg_map[person_ids[-1]][0].sent_at) if person_ids else None
                ),
                "censor_window_hours": censor_hours,
                "archive_bounded_note": (
                    "Портрет отражает только наблюдаемое поведение в этом снимке архива. "
                    f"Сообщений с неразрешённым отправителем ({unresolved_count}) не приписаны "
                    "ни одному участнику."
                ),
                "available_conversations": available_conversations,
                "available_threads": available_threads,
                "available_partners": partners_list,
            },
            "outgoing_contributions": {
                "messages_sent": len(person_ids),
                "share_of_resolved_messages": _ratio(len(person_ids), len(resolved_ids)),
                "forwarded_messages": len(person_ids) - len(own_ids),
                "own_messages": len(own_ids),
                "questions_asked": len(p_questions),
                "question_rate": own_measures["question_rate"],
                "explicit_replies_sent": replies_sent_to_others,
                "unsolicited_or_opening_messages": len(p_opening),
                "substantive_messages_count": own_measures["substantive_count"],
                "substantive_rate": own_measures["substantive_rate"],
                "median_message_chars": own_measures["median_chars"],
                "distinct_partners_addressed": sum(
                    1 for st in partner_stats.values() if st["sent_to_partner"] > 0
                ),
                "conversations_active_in": len(conv_counts),
                "group_baseline": {
                    "available": baseline["people"] > 0,
                    "people": baseline["people"],
                    "min_own_messages": BASELINE_MIN_OWN_MESSAGES,
                    "question_rate": baseline["question_rate"],
                    "substantive_rate": baseline["substantive_rate"],
                    "median_message_chars": baseline["median_chars"],
                },
                "representative_turns": representative_turns,
                "atypical_or_exception_turns": atypical_turns,
            },
            "incoming_reception": {
                "explicit_replies_received": replies_received_from_others,
                "questions_received_from_others": questions_received_from_others,
                "distinct_partners_replying": sum(
                    1 for st in partner_stats.values() if st["received_from_partner"] > 0
                ),
                "messages_with_at_least_one_reply": confirmed_replied,
                "eligible_messages_for_reply_rate": len(person_ids),
                "right_censored_messages": right_censored_p,
                "unresolved_outcome_messages": unresolved_outcome,
                "unresolved_sender_replies_received": unresolved_replies_received,
                "incoming_reply_rate_confirmed": _ratio(confirmed_replied, len(person_ids)),
                "incoming_reply_rate_lower_bound": _ratio(confirmed_replied, len(person_ids)),
                "incoming_reply_rate_upper_bound": _ratio(
                    confirmed_replied + unresolved_outcome, len(person_ids)
                ),
                "group_baseline_reply_rate_confirmed": baseline["reply_rate_confirmed"],
                "group_baseline_reply_rate_upper_bound": baseline["reply_rate_upper_bound"],
                "expressed_alignment_received": alignment_received,
                "incoming_examples": incoming_examples,
                "unacknowledged_examples": unacknowledged_examples,
            },
            "top_partners": partners_list[:8],
            "score": self._build_participant_score(ctx, person_ids),
            "top_threads": available_threads[:8],
            "live_claims": live_claims,
        }

    # ------------------------------------------------------------------
    # P1.2 · Within-Person Contextual Slice Comparison
    # ------------------------------------------------------------------

    def compare_participant_slices(
        self,
        corpus_id: str,
        participant_id: str,
        *,
        dimension: str,
        snapshot_id: str | None = None,
        slice_a: str | None = None,
        slice_b: str | None = None,
        censor_window_hours: float = 24.0,
        include_linked_accounts: bool = False,
    ) -> dict[str, Any]:
        payload, _etag = self.compare_participant_slices_with_etag(
            corpus_id,
            participant_id,
            dimension=dimension,
            snapshot_id=snapshot_id,
            slice_a=slice_a,
            slice_b=slice_b,
            censor_window_hours=censor_window_hours,
            include_linked_accounts=include_linked_accounts,
        )
        return payload

    def compare_participant_slices_cache_spec(
        self,
        corpus_id: str,
        participant_id: str,
        *,
        dimension: str,
        snapshot_id: str | None = None,
        slice_a: str | None = None,
        slice_b: str | None = None,
        censor_window_hours: float = 24.0,
        include_linked_accounts: bool = False,
    ) -> CachedJsonSpec:
        dim = dimension.strip().lower()
        if dim not in VALID_COMPARE_DIMENSIONS:
            raise InvestigationValidationError(
                f"Unsupported comparison dimension '{dimension}'. "
                f"Expected one of: {', '.join(sorted(VALID_COMPARE_DIMENSIONS))}."
            )
        censor_hours = _validate_censor_window(censor_window_hours)
        if slice_a is not None and not slice_a.strip():
            raise InvestigationValidationError("slice_a must not be empty or whitespace.")
        if slice_b is not None and not slice_b.strip():
            raise InvestigationValidationError("slice_b must not be empty or whitespace.")
        slice_a_clean = slice_a.strip() if slice_a is not None else None
        slice_b_clean = slice_b.strip() if slice_b is not None else None

        snapshot = self._resolve_snapshot(corpus_id, snapshot_id)
        verified_participant_id = self._require_participant_exists(corpus_id, participant_id)

        # Validate dimension-specific slice inputs BEFORE 304 negotiation so invalid slices
        # always return 404/422 even when the client sends `If-None-Match: *`.
        if dim == "period" and slice_a_clean is not None:
            _parse_iso_utc(slice_a_clean, field_name="slice_a")
        elif dim == "partner":
            if slice_a_clean is None:
                raise InvestigationValidationError(
                    "partner comparison requires slice_a (target partner participant_id)."
                )
            partner_subject_ids = (
                set(
                    self._linked_clusters(corpus_id).get(
                        verified_participant_id, {verified_participant_id}
                    )
                )
                if include_linked_accounts
                else {verified_participant_id}
            )
            if slice_a_clean in partner_subject_ids:
                raise InvestigationValidationError(
                    "partner comparison slice_a must be a different participant."
                )
            self._require_participant_exists(corpus_id, slice_a_clean)
            if slice_b_clean is not None:
                if slice_b_clean in partner_subject_ids or slice_b_clean == slice_a_clean:
                    raise InvestigationValidationError(
                        "partner comparison slice_b must differ from subject and slice_a."
                    )
                self._require_participant_exists(corpus_id, slice_b_clean)
        elif dim == "topic":
            if slice_a_clean is None:
                raise InvestigationValidationError(
                    "topic comparison requires slice_a (continuing thread_key)."
                )
            if (
                self.session.scalar(
                    select(ContinuingThread.id)
                    .where(
                        ContinuingThread.corpus_id == corpus_id,
                        ContinuingThread.snapshot_id == snapshot.id,
                        ContinuingThread.thread_key == slice_a_clean,
                    )
                    .limit(1)
                )
                is None
            ):
                raise InvestigationNotFoundError(
                    f"Continuing thread '{slice_a_clean}' not found on snapshot '{snapshot.id}'."
                )
            if slice_b_clean is not None:
                if slice_b_clean == slice_a_clean:
                    raise InvestigationValidationError(
                        "topic comparison slice_b must differ from slice_a."
                    )
                if (
                    self.session.scalar(
                        select(ContinuingThread.id)
                        .where(
                            ContinuingThread.corpus_id == corpus_id,
                            ContinuingThread.snapshot_id == snapshot.id,
                            ContinuingThread.thread_key == slice_b_clean,
                        )
                        .limit(1)
                    )
                    is None
                ):
                    raise InvestigationNotFoundError(
                        f"Continuing thread '{slice_b_clean}' not found on snapshot "
                        f"'{snapshot.id}'."
                    )

        bypass = has_uncommitted_writes(self.session)
        epochs = read_snapshot_epochs(self.session, corpus_id, snapshot)
        etag_parts = (
            corpus_id,
            snapshot.id,
            verified_participant_id,
            epochs.base,
            epochs.discourse,
            dim,
            slice_a_clean,
            slice_b_clean,
            censor_hours,
            bool(include_linked_accounts),
        )
        etag = build_weak_etag("participant-compare-v4", *etag_parts)
        cache_key = ("participant-compare-v4", db_cache_identity(self.session), etag_parts)
        return CachedJsonSpec(
            cache_key=cache_key,
            etag=etag,
            bypass_cache=bypass,
            producer=lambda: self._compute_participant_slice_compare(
                corpus_id,
                snapshot,
                verified_participant_id,
                dim=dim,
                slice_a_clean=slice_a_clean,
                slice_b_clean=slice_b_clean,
                censor_hours=censor_hours,
                base_epoch=epochs.base,
                discourse_epoch=epochs.discourse,
                include_linked_accounts=bool(include_linked_accounts),
            ),
            verify_commit=lambda: (
                (after := read_snapshot_epochs(self.session, corpus_id, snapshot)).base
                == epochs.base
                and after.discourse == epochs.discourse
            ),
            l2_session=self.session,
            l2_corpus_id=corpus_id,
            l2_snapshot_id=snapshot.id,
            l2_namespace="participant-compare-v4",
            l2_key_parts=etag_parts,
        )

    def compare_participant_slices_with_etag(
        self,
        corpus_id: str,
        participant_id: str,
        *,
        dimension: str,
        snapshot_id: str | None = None,
        slice_a: str | None = None,
        slice_b: str | None = None,
        censor_window_hours: float = 24.0,
        include_linked_accounts: bool = False,
    ) -> tuple[dict[str, Any], str]:
        spec = self.compare_participant_slices_cache_spec(
            corpus_id,
            participant_id,
            dimension=dimension,
            snapshot_id=snapshot_id,
            slice_a=slice_a,
            slice_b=slice_b,
            censor_window_hours=censor_window_hours,
            include_linked_accounts=include_linked_accounts,
        )
        return resolve_cached_json_dict(spec), spec.etag

    def _compute_participant_slice_compare(
        self,
        corpus_id: str,
        snapshot: CorpusSnapshot,
        participant_id: str,
        *,
        dim: str,
        slice_a_clean: str | None,
        slice_b_clean: str | None,
        censor_hours: float,
        base_epoch: str,
        discourse_epoch: str,
        include_linked_accounts: bool = False,
    ) -> dict[str, Any]:
        ctx = self._load_snapshot_context(
            corpus_id,
            snapshot,
            censor_window_hours=censor_hours,
            include_discourse=True,
            base_epoch=base_epoch,
            discourse_epoch=discourse_epoch,
        )
        participant = ctx["part_by_id"].get(participant_id) or self._require_participant(
            corpus_id, participant_id
        )
        linked_clusters = self._linked_clusters(corpus_id)
        subject_ids: set[str] = (
            set(linked_clusters.get(participant.id, {participant.id}))
            if include_linked_accounts
            else {participant.id}
        )
        msg_map = ctx["msg_map"]
        ordered_ids = ctx["ordered_ids"]
        conv_titles = ctx["conv_titles"]
        outgoing_by_msg = ctx["outgoing_by_msg"]
        incoming_by_msg = ctx["incoming_by_msg"]
        outcomes = ctx["reply_outcome_by_msg"]
        censor_cutoff_dt = ctx["censor_cutoff_dt"]

        resolved_ids = [mid for mid in ordered_ids if msg_map[mid][2] is not None]
        person_ids = [mid for mid in resolved_ids if msg_map[mid][2].id in subject_ids]
        other_resolved_set = {
            mid for mid in resolved_ids if msg_map[mid][2].id not in subject_ids
        }

        slice_a_ids: list[str] = []
        slice_b_ids: list[str] = []
        label_a = ""
        label_b = ""
        split_at_used: str | None = None
        selection_unavailable_reason: str | None = None
        # Optional per-message partner responder map (for dimension == "partner") so both slice_a
        # and slice_b (including default slice_b=None) check ONLY each turn's addressed partner(s)
        responders_by_msg_a: dict[str, set[str]] | None = None
        responders_by_msg_b: dict[str, set[str]] | None = None
        outcome_definition = "received_explicit_reply_from_other_resolved_participant"

        if dim == "period":
            before_ids, after_ids, resolved_split, _strategy, reason = self._split_chronological(
                person_ids, msg_map, split_at=slice_a_clean
            )
            split_at_used = resolved_split
            slice_a_ids = before_ids
            slice_b_ids = after_ids
            label_a = (
                f"Ранний период (до {resolved_split[:10]})" if resolved_split else "Ранний период"
            )
            label_b = (
                f"Поздний период (с {resolved_split[:10]})" if resolved_split else "Поздний период"
            )
            selection_unavailable_reason = reason

        elif dim == "partner":
            if slice_a_clean is None:
                raise InvestigationValidationError(
                    "partner comparison requires slice_a (target partner participant_id)."
                )
            partner_a_id = slice_a_clean
            if partner_a_id == participant.id:
                raise InvestigationValidationError(
                    "partner comparison slice_a must be a different participant."
                )
            partner_a = self._require_participant(corpus_id, partner_a_id)

            partner_b: _LightPart | None = None
            if slice_b_clean is not None:
                partner_b_id = slice_b_clean
                if partner_b_id in {participant.id, partner_a.id}:
                    raise InvestigationValidationError(
                        "partner comparison slice_b must differ from subject and slice_a."
                    )
                partner_b = self._require_participant(corpus_id, partner_b_id)

            # Define partner slice strictly PRE-OUTCOME by whom the subject addressed (outgoing)!
            # Never condition slice membership on `incoming_by_msg` (which would tautologically
            # inflate reply rates for opening turns).
            def _addressed_partners(mid: str) -> set[str]:
                partners: set[str] = set()
                for tgt_id in outgoing_by_msg.get(mid, set()):
                    tp = msg_map[tgt_id][2]
                    if tp is not None and tp.id not in subject_ids:
                        partners.add(tp.id)
                return partners

            outcome_definition = "received_explicit_reply_from_addressed_slice_partner"
            responders_by_msg_a = {}
            responders_by_msg_b = {}
            label_a = f"Адресовано собеседнику: {partner_a.display_name}"
            if partner_b is not None:
                label_b = f"Адресовано собеседнику: {partner_b.display_name}"
                for mid in person_ids:
                    ps = _addressed_partners(mid)
                    in_a = partner_a.id in ps
                    in_b = partner_b.id in ps
                    if in_a and not in_b:
                        slice_a_ids.append(mid)
                        responders_by_msg_a[mid] = {partner_a.id}
                    elif in_b and not in_a:
                        slice_b_ids.append(mid)
                        responders_by_msg_b[mid] = {partner_b.id}
            else:
                label_b = f"Адресовано остальным собеседникам (кроме {partner_a.display_name})"
                for mid in person_ids:
                    ps = _addressed_partners(mid)
                    if partner_a.id in ps:
                        slice_a_ids.append(mid)
                        responders_by_msg_a[mid] = {partner_a.id}
                    elif ps:
                        slice_b_ids.append(mid)
                        responders_by_msg_b[mid] = ps - {partner_a.id}

        elif dim == "topic":
            if slice_a_clean is None:
                raise InvestigationValidationError(
                    "topic comparison requires slice_a (continuing thread_key)."
                )
            key_a = slice_a_clean
            thread_a = ctx["latest_threads_by_key"].get(key_a)
            if thread_a is None:
                raise InvestigationNotFoundError(
                    f"Continuing thread '{key_a}' not found on snapshot '{snapshot.id}'."
                )
            members_a = ctx["thread_members_by_key"].get(key_a, set())
            label_a = f"Тема: {thread_a.title}"

            if slice_b_clean is not None:
                key_b = slice_b_clean
                if key_b == key_a:
                    raise InvestigationValidationError(
                        "topic comparison slice_b must differ from slice_a."
                    )
                thread_b = ctx["latest_threads_by_key"].get(key_b)
                if thread_b is None:
                    raise InvestigationNotFoundError(
                        f"Continuing thread '{key_b}' not found on snapshot '{snapshot.id}'."
                    )
                members_b = ctx["thread_members_by_key"].get(key_b, set())
                label_b = f"Тема: {thread_b.title}"
                for mid in person_ids:
                    in_a = mid in members_a
                    in_b = mid in members_b
                    if in_a and not in_b:
                        slice_a_ids.append(mid)
                    elif in_b and not in_a:
                        slice_b_ids.append(mid)
            else:
                label_b = f"Вне темы «{thread_a.title}»"
                for mid in person_ids:
                    if mid in members_a:
                        slice_a_ids.append(mid)
                    else:
                        slice_b_ids.append(mid)

        else:  # purpose
            label_a = "Вопросы и просьбы о совете"
            label_b = "Остальные реплики"
            for mid in person_ids:
                if msg_map[mid][1].is_question:
                    slice_a_ids.append(mid)
                else:
                    slice_b_ids.append(mid)

        def _slice_outcome(
            mid: str, responders_by_msg: dict[str, set[str]] | None
        ) -> tuple[str, str | None]:
            if responders_by_msg is None:
                if len(subject_ids) == 1:
                    return outcomes.get(mid, ("negative", None))
                repliers = incoming_by_msg.get(mid, set())
                has_other = False
                has_unresolved = False
                for r_id in repliers:
                    r_part = msg_map[r_id][2]
                    if r_part is None:
                        has_unresolved = True
                    elif r_part.id not in subject_ids:
                        has_other = True
                        break
                if has_other:
                    return ("confirmed", None)
                if has_unresolved:
                    return ("unresolved", "unresolved_sender_reply")
                if (
                    censor_cutoff_dt is not None
                    and _as_utc(msg_map[mid][0].sent_at) > censor_cutoff_dt
                ):
                    return ("unresolved", "right_censored_end_of_archive")
                return ("negative", None)
            allowed_responders = responders_by_msg.get(mid, set())
            repliers = incoming_by_msg.get(mid, set())
            has_partner_reply = False
            has_unresolved_reply = False
            for r_id in repliers:
                r_part = msg_map[r_id][2]
                if r_part is None:
                    has_unresolved_reply = True
                elif r_part.id in allowed_responders:
                    has_partner_reply = True
            if has_partner_reply:
                return ("confirmed", None)
            if has_unresolved_reply:
                return ("unresolved", "unresolved_sender_reply")
            if censor_cutoff_dt is not None and _as_utc(msg_map[mid][0].sent_at) > censor_cutoff_dt:
                return ("unresolved", "right_censored_end_of_archive")
            return ("negative", None)

        def _slice_reply_count(
            mid: str, responders_by_msg: dict[str, set[str]] | None
        ) -> int:
            if responders_by_msg is None:
                return self._resolved_other_reply_count(mid, subject_ids, ctx)
            allowed_responders = responders_by_msg.get(mid, set())
            count = 0
            for r_id in incoming_by_msg.get(mid, set()):
                r_part = msg_map[r_id][2]
                if r_part is not None and r_part.id in allowed_responders:
                    count += 1
            return count

        def _build_slice_strata(
            ids: list[str], responders_by_msg: dict[str, set[str]] | None
        ) -> list[StratumInput]:
            buckets: dict[str, dict[str, Any]] = {}
            for mid in ids:
                _, rev, part = msg_map[mid]
                if part is None:
                    continue
                key = rev.length_stratum
                label = LENGTH_STRATA_LABELS[key]
                slot = buckets.setdefault(
                    key,
                    {
                        "label": label,
                        "eligible": 0,
                        "confirmed": 0,
                        "unresolved": 0,
                        "unresolved_ids": [],
                    },
                )
                slot["eligible"] += 1
                state, _ = _slice_outcome(mid, responders_by_msg)
                if state == "confirmed":
                    slot["confirmed"] += 1
                elif state == "unresolved":
                    slot["unresolved"] += 1
                    if len(slot["unresolved_ids"]) < 10:
                        slot["unresolved_ids"].append(mid)
            return [
                StratumInput(
                    stratum_key=key,
                    label=buckets[key]["label"],
                    eligible=buckets[key]["eligible"],
                    confirmed=buckets[key]["confirmed"],
                    unresolved=buckets[key]["unresolved"],
                    evidence_message_ids=tuple(buckets[key]["unresolved_ids"]),
                )
                for key, _lbl in LENGTH_STRATA
                if key in buckets
            ]

        def _pick_slice_examples(
            ids: list[str], responders_by_msg: dict[str, set[str]] | None
        ) -> tuple[list[str], list[str]]:
            ids = [mid for mid in ids if not msg_map[mid][1].is_forwarded]
            if not ids:
                return [], []
            by_engagement = sorted(
                ids,
                key=lambda mid: (
                    -_slice_reply_count(mid, responders_by_msg),
                    -msg_map[mid][1].own_char_count,
                    mid,
                ),
            )
            rep_ids = by_engagement[:2]
            used = set(rep_ids)
            contrasting = [
                mid
                for mid in ids
                if mid not in used and _slice_outcome(mid, responders_by_msg)[0] == "negative"
            ]
            if not contrasting:
                contrasting = [mid for mid in reversed(by_engagement) if mid not in used]
            return rep_ids, contrasting[:2]

        rep_ids_a, comp_ids_a = _pick_slice_examples(slice_a_ids, responders_by_msg_a)
        rep_ids_b, comp_ids_b = _pick_slice_examples(slice_b_ids, responders_by_msg_b)
        slice_rev_texts = self._load_revision_texts(
            {msg_map[mid][1].id for mid in (*rep_ids_a, *comp_ids_a, *rep_ids_b, *comp_ids_b)}
        )

        def _summarize_slice(
            ids: list[str],
            label: str,
            responders_by_msg: dict[str, set[str]] | None,
            rep_ids: list[str],
            comp_ids: list[str],
        ) -> dict[str, Any]:
            n = len(ids)
            own = _text_measures(msg_map[mid][1] for mid in ids)
            replies_sent_cnt = sum(
                1
                for mid in ids
                if any(
                    msg_map[t][2] is not None and msg_map[t][2].id not in subject_ids
                    for t in outgoing_by_msg.get(mid, set())
                )
            )
            confirmed_cnt = sum(
                1 for mid in ids if _slice_outcome(mid, responders_by_msg)[0] == "confirmed"
            )
            unresolved_cnt = sum(
                1 for mid in ids if _slice_outcome(mid, responders_by_msg)[0] == "unresolved"
            )

            rep_cards: list[dict[str, Any]] = []
            for mid in rep_ids:
                m, r, p = msg_map[mid]
                rep_cards.append(
                    _make_turn_card(
                        corpus_id=corpus_id,
                        snapshot_id=snapshot.id,
                        msg=m,
                        rev=r,
                        part=p,
                        conversation_title=conv_titles.get(m.conversation_id, ""),
                        excerpt=slice_rev_texts.get(r.id, ""),
                        role_note="Показательный пример в этом срезе",
                        reply_count=_slice_reply_count(mid, responders_by_msg),
                    )
                )
            comp_cards: list[dict[str, Any]] = []
            for mid in comp_ids:
                m, r, p = msg_map[mid]
                comp_cards.append(
                    _make_turn_card(
                        corpus_id=corpus_id,
                        snapshot_id=snapshot.id,
                        msg=m,
                        rev=r,
                        part=p,
                        conversation_title=conv_titles.get(m.conversation_id, ""),
                        excerpt=slice_rev_texts.get(r.id, ""),
                        role_note="Осложняющий / контрастный пример в этом срезе",
                        reply_count=_slice_reply_count(mid, responders_by_msg),
                    )
                )

            alignment = self._compute_alignment_summary(
                ctx,
                target_msg_ids=set(ids),
                source_msg_ids=other_resolved_set if responders_by_msg is None else None,
                allowed_sender_ids_by_target=responders_by_msg,
            )

            return {
                "label": label,
                "eligible_messages": n,
                "sparse_warning": n < SPARSE_SLICE_THRESHOLD,
                **own,
                "replies_sent_count": replies_sent_cnt,
                "confirmed_replied_to": confirmed_cnt,
                "unresolved_replied_to": unresolved_cnt,
                "reply_rate_confirmed": _ratio(confirmed_cnt, n),
                "reply_rate_lower_bound": _ratio(confirmed_cnt, n),
                "reply_rate_upper_bound": _ratio(confirmed_cnt + unresolved_cnt, n),
                "expressed_alignment": alignment,
                "representative_turns": rep_cards,
                "complicating_turns": comp_cards,
            }

        summary_a = _summarize_slice(
            slice_a_ids, label_a, responders_by_msg_a, rep_ids_a, comp_ids_a
        )
        summary_b = _summarize_slice(
            slice_b_ids, label_b, responders_by_msg_b, rep_ids_b, comp_ids_b
        )

        caveats: list[str] = []
        if summary_a["sparse_warning"] or summary_b["sparse_warning"]:
            caveats.append(
                f"Разреженный срез (< {SPARSE_SLICE_THRESHOLD} сообщений в одном из контекстов): "
                "используйте результат как повод открыть исходные реплики, "
                "а не как устойчивую закономерность."
            )

        if selection_unavailable_reason is not None:
            comp_available = False
            comp_unavailable_reason = selection_unavailable_reason
            comp_payload = None
        elif not slice_a_ids or not slice_b_ids:
            comp_available = False
            comp_unavailable_reason = (
                "Один из сравниваемых срезов пуст (0 сообщений): "
                "расчёт разницы и разложения Китагавы недоступен и не перенормируется."
            )
            comp_payload = None
        else:
            strata_a = _build_slice_strata(slice_a_ids, responders_by_msg_a)
            strata_b = _build_slice_strata(slice_b_ids, responders_by_msg_b)
            comp_res, comp_limits = compute_comparison_result(strata_a, strata_b)
            comp_available = True
            comp_unavailable_reason = None
            comp_payload = {"result": comp_res, "limitations": comp_limits}
            caveats.extend(comp_limits)

        caveats.append(
            "Сравнение ограничено этим снимком архива и не учитывает сообщения "
            "с неразрешённым отправителем."
        )

        return {
            "corpus_id": corpus_id,
            "snapshot_id": snapshot.id,
            "participant": {
                "id": participant.id,
                "display_name": participant.display_name,
                "initials": _initials(participant.display_name),
            },
            "dimension": dim,
            "slice_a_param": slice_a_clean,
            "slice_b_param": slice_b_clean,
            "split_at": split_at_used,
            "outcome_definition": outcome_definition,
            "slice_a": summary_a,
            "slice_b": summary_b,
            "comparison_available": comp_available,
            "comparison_unavailable_reason": comp_unavailable_reason,
            "reply_rate_comparison": comp_payload,
            "caveats": caveats,
        }

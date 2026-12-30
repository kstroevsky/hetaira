"""Read-only report for the owner: position, pattern of the chat and signs of the community."""

from __future__ import annotations

import hashlib
import json
import math
from bisect import bisect_right
from collections import Counter, defaultdict
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np
from sqlalchemy import and_, func, select
from sqlalchemy.orm import Session, aliased

from chat_rules import (
    ChatMessage,
    Talk,
    group_talks,
    is_question,
    message_kinds,
    order_key,
    rank_new_partners,
)

from .config import get_settings
from .excluded_people import as_utc, list_excluded_ids
from .identity import active_linked_clusters
from .models import (
    AttachmentRef,
    Conversation,
    Corpus,
    CorpusSnapshot,
    Message,
    MessageRevision,
    OwnerProfile,
    OwnerStep,
    Participant,
    ParticipantAccountLink,
    ParticipantIdentity,
    ResponseRelation,
    SnapshotMessageObservation,
    SnapshotMessageRevision,
    now_utc,
)
from .read_cache import (
    CachedJsonSpec,
    build_weak_etag,
    db_cache_identity,
    has_uncommitted_writes,
    read_snapshot_epochs,
    resolve_cached_json_dict,
)
from .selectors import resolve_corpus_snapshot

DAY = timedelta(days=1)
WINDOW = timedelta(days=28)
CORE_HISTORY = timedelta(days=180)
NEWCOMER_AFTER = timedelta(days=90)
STALE_AFTER = timedelta(days=14)
TOO_OLD_FOR_NAMES = timedelta(days=28)
ACTIVE_MESSAGES = 5
MIN_CASES = 10
MIN_GROUP = 10
CORE_SIZE = 10
UNKNOWN_SHARE_LIMIT = 0.10
CONFIRMED_LINKS = frozenset({"same_person_confirmed"})
REPLAY_KEYS = ("coverage", "new_partner", "habit", "pattern")

STALE_WARNING = "Архиву больше двух недель, цифры могли измениться"
REPLAY_MISSING = "Проверка на прошлых данных для этого архива ещё не запускалась"
COVERAGE_WARNING = (
    "Больше чем у 10% сообщений неизвестен автор. Такие сообщения не вошли в подсчёт."
)
TOO_FEW_PEOPLE = "слишком мало людей для сравнения"
QUESTION_NOTE = (
    "Вопросом считается сообщение от трёх слов со знаком «?» или просьбой о совете. "
    "Сюда попадают и риторические вопросы."
)
ATTENTION_NOTE = "Ответы и реакции показывают внимание, а не уважение."
COMMUNITY_GOAL = "Цель для сообщества: новые люди в активном ядре."

MEASURES: tuple[tuple[str, str], ...] = (
    ("messages", "Сообщения"),
    ("people_i_replied_to", "Разным людям ответили кнопкой «Ответить»"),
    ("people_who_replied_to_me", "Разные люди ответили вам кнопкой «Ответить»"),
    ("reply_share", "Доля сообщений с ответом в течение суток"),
    ("replies_i_left_open", "Ответы вам, на которые вы не ответили в течение суток"),
    ("questions_asked", "Заданные вопросы"),
    ("questions_answered_first", "Чужие вопросы, на которые вы ответили первым"),
    ("talks_continued", "Начатые вами разговоры, к которым присоединились хотя бы двое"),
    ("reactions_per_message", "Реакций на одно сообщение"),
)
SHARE_MEASURES = frozenset({"reply_share", "reactions_per_message"})


class _OwnerAssistantError(Exception):
    def __init__(self, code: str, message: str | None = None, **extra: Any) -> None:
        super().__init__(message or code)
        self.code = code
        self.message = message or code
        self.extra = extra


class OwnerAssistantNotFound(_OwnerAssistantError, LookupError):
    pass


class OwnerAssistantConflict(_OwnerAssistantError, RuntimeError):
    pass


class OwnerAssistantInvalid(_OwnerAssistantError, ValueError):
    pass


def profile_missing() -> OwnerAssistantConflict:
    return OwnerAssistantConflict(
        "assistant_profile_missing", "Сначала отметьте, кто вы в этом чате."
    )


def excluded_participants(session: Session, corpus_id: str) -> frozenset[str]:
    excluded = list_excluded_ids(session)
    if not excluded:
        return frozenset()
    return frozenset(
        session.scalars(
            select(ParticipantIdentity.participant_id).where(
                ParticipantIdentity.corpus_id == corpus_id,
                ParticipantIdentity.external_id.in_(sorted(excluded)),
            )
        )
    )


def valid_id(value: str) -> bool:
    return 0 < len(value) <= 36 and "\x00" not in value


def require_corpus(session: Session, corpus_id: str) -> Corpus:
    corpus = session.get(Corpus, corpus_id) if valid_id(corpus_id) else None
    if corpus is None:
        raise OwnerAssistantNotFound("corpus_not_found", "Архив не найден.")
    return corpus


def require_snapshot(session: Session, corpus_id: str, snapshot_id: str | None) -> CorpusSnapshot:
    try:
        if snapshot_id is not None and not valid_id(snapshot_id):
            raise LookupError(snapshot_id)
        return resolve_corpus_snapshot(session, corpus_id, snapshot_id)[1]
    except (LookupError, ValueError) as error:
        raise OwnerAssistantNotFound(
            "assistant_snapshot_not_found", "Снимок архива не найден."
        ) from error


def require_profile(session: Session, corpus_id: str) -> OwnerProfile:
    require_corpus(session, corpus_id)
    profile = session.scalar(select(OwnerProfile).where(OwnerProfile.corpus_id == corpus_id))
    if profile is None:
        raise profile_missing()
    return profile


@dataclass(frozen=True, slots=True)
class OwnerScope:
    corpus_id: str
    me: str
    accounts: frozenset[str]
    ignored: frozenset[str]
    excluded: frozenset[str]

    def person(self, sender: str | None) -> str | None:
        if sender is None or sender in self.excluded or sender in self.ignored:
            return None
        return self.me if sender in self.accounts else sender


def owner_scope(session: Session, profile: OwnerProfile) -> OwnerScope:
    excluded = excluded_participants(session, profile.corpus_id)
    if profile.participant_id in excluded:
        raise OwnerAssistantConflict(
            "assistant_participant_excluded", "Выбранный участник исключён из архивов."
        )
    accounts = {profile.participant_id}
    if profile.include_linked_accounts:
        clusters = active_linked_clusters(session, profile.corpus_id, kinds=CONFIRMED_LINKS)
        linked = clusters.get(profile.participant_id, set())
        if linked:
            accounts |= set(
                session.scalars(
                    select(Participant.id).where(
                        Participant.corpus_id == profile.corpus_id,
                        Participant.id.in_(sorted(linked)),
                    )
                )
            )
    ignored = frozenset(profile.ignored_participant_ids or ()) - accounts
    return OwnerScope(
        profile.corpus_id,
        profile.participant_id,
        frozenset(accounts) - excluded,
        ignored,
        excluded,
    )


# Replay results


@dataclass(frozen=True, slots=True)
class Replay:
    created_at: str
    digest: str
    checks: dict[str, dict[str, Any]]

    def check(self, key: str) -> dict[str, Any]:
        return self.checks.get(key, {})

    def passed(self, key: str) -> bool:
        return self.check(key).get("passed") is True


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value) if math.isfinite(value) else None


def _range(value: Any) -> tuple[float, float] | None:
    if not isinstance(value, list) or len(value) != 2:
        return None
    low, high = _number(value[0]), _number(value[1])
    if low is None or high is None or low > high:
        return None
    return low, high


def read_replay(
    corpus_id: str,
    path: Path | None = None,
    *,
    snapshot_id: str,
) -> Replay | None:
    """The replay results of this corpus snapshot, or ``None`` when none can be used."""
    source = Path(path) if path is not None else get_settings().assistant_replay_path
    try:
        raw = source.read_bytes()
        payload = json.loads(raw.decode("utf-8"))
    except (OSError, UnicodeDecodeError, ValueError):
        return None
    if not isinstance(payload, dict) or payload.get("corpus_id") != corpus_id:
        return None
    if payload.get("snapshot_id") != snapshot_id:
        return None
    if payload.get("schema_version") != 1 or not isinstance(payload.get("created_at"), str):
        return None
    checks: dict[str, dict[str, Any]] = {}
    for key in REPLAY_KEYS:
        entry = payload.get(key)
        if not isinstance(entry, dict) or not isinstance(entry.get("passed"), bool):
            return None
        checks[key] = entry
    return Replay(payload["created_at"], hashlib.sha256(raw).hexdigest(), checks)


# Archive


@dataclass(frozen=True, slots=True)
class _Row:
    message_id: str
    chat_id: str
    sender: str | None
    at: datetime
    reply_to: str | None


def reaction_count(raw: Any) -> int:
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return 0
    if not isinstance(raw, list):
        return 0
    total = 0
    for item in raw:
        if isinstance(item, dict):
            count = item.get("count", 1)
            try:
                total += max(int(count), 0)
            except (TypeError, ValueError, OverflowError):
                continue
    return total


def _snapshot_query(corpus_id: str, snapshot_id: str, *columns: Any):
    return (
        select(*columns)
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
        .where(
            SnapshotMessageRevision.snapshot_id == snapshot_id,
            Conversation.corpus_id == corpus_id,
            Message.message_type != "service",
            Message.source_tombstone.is_(False),
        )
    )


def _explicit_replies(session: Session, snapshot_id: str) -> dict[str, str]:
    source = aliased(SnapshotMessageRevision)
    target = aliased(SnapshotMessageRevision)
    rows = session.execute(
        select(ResponseRelation.source_message_id, ResponseRelation.target_message_id)
        .join(
            source,
            and_(
                source.snapshot_id == snapshot_id,
                source.message_id == ResponseRelation.source_message_id,
            ),
        )
        .join(
            target,
            and_(
                target.snapshot_id == snapshot_id,
                target.message_id == ResponseRelation.target_message_id,
            ),
        )
        .where(
            ResponseRelation.explicit.is_(True),
            ResponseRelation.relation_type == "REPLIES_TO",
        )
    )
    return {src: tgt for src, tgt in rows if src != tgt}


@dataclass(slots=True)
class Archive:
    scope: OwnerScope
    snapshot_id: str
    rows: list[_Row]
    total: int
    unknown: int
    now: datetime | None
    start: datetime | None
    messages: list[ChatMessage] = field(default_factory=list)
    reactions: dict[str, int] = field(default_factory=dict)
    has_reactions: bool = False
    by_id: dict[str, ChatMessage] = field(default_factory=dict)
    replies: dict[str, list[ChatMessage]] = field(default_factory=dict)
    times: list[datetime] = field(default_factory=list)
    talks: list[Talk] = field(default_factory=list)

    def window(self, start: datetime, end: datetime) -> list[ChatMessage]:
        return self.messages[bisect_right(self.times, start) : bisect_right(self.times, end)]

    def target(self, message: ChatMessage) -> ChatMessage | None:
        return self.by_id.get(message.reply_to) if message.reply_to else None

    def other_replies(self, message: ChatMessage, within: timedelta | None = None):
        for reply in self.replies.get(message.id, ()):
            if reply.sender == message.sender:
                continue
            if within is not None and reply.at > message.at + within:
                break
            yield reply


def load_archive(session: Session, scope: OwnerScope, snapshot_id: str) -> Archive:
    corpus_id = scope.corpus_id
    raw = session.execute(
        _snapshot_query(
            corpus_id,
            snapshot_id,
            Message.id,
            Message.conversation_id,
            Message.external_id,
            Message.reply_to_external_id,
            Participant.id,
            Message.sent_at,
        )
        .outerjoin(
            Participant,
            and_(Participant.id == Message.sender_id, Participant.corpus_id == corpus_id),
        )
        .execution_options(yield_per=5000)
    ).all()
    conversations = {row[1] for row in raw}
    single = len(conversations) <= 1
    chat_ids = {row[0]: row[2] if single else f"{row[1]}:{row[2]}" for row in raw}
    by_external = {(row[1], row[2]): row[0] for row in raw}
    explicit = _explicit_replies(session, snapshot_id) if raw else {}

    rows: list[_Row] = []
    unknown = 0
    now: datetime | None = None
    start: datetime | None = None
    for message_id, conversation_id, _external, reply_ext, sender, sent_at in raw:
        at = as_utc(sent_at)
        now = at if now is None or at > now else now
        start = at if start is None or at < start else start
        if sender is None:
            unknown += 1
            continue
        person = scope.person(sender)
        if person is None:
            continue
        target = by_external.get((conversation_id, reply_ext)) if reply_ext else None
        target = target or explicit.get(message_id)
        known = target is not None and target != message_id and target in chat_ids
        reply_to = chat_ids[target] if known and target else None
        rows.append(_Row(message_id, chat_ids[message_id], person, at, reply_to))
    rows.sort(key=lambda row: order_key(ChatMessage(row.chat_id, None, row.at)))
    archive = Archive(scope, snapshot_id, rows, len(raw), unknown, now, start)
    if now is None:
        return archive

    since = now - 2 * WINDOW
    recent = [row for row in rows if row.at > since]
    present = {row.chat_id for row in recent}
    wanted = {row.reply_to for row in recent if row.reply_to and row.reply_to not in present}
    older = [row for row in rows if row.chat_id in wanted] if wanted else []
    details = _details(session, corpus_id, snapshot_id, [row.message_id for row in recent + older])

    def chat(row: _Row) -> ChatMessage:
        text, forwarded, _ = details.get(row.message_id, ("", False, 0))
        return ChatMessage(row.chat_id, row.sender, row.at, text, row.reply_to, forwarded=forwarded)

    archive.messages = [chat(row) for row in recent]
    archive.by_id = {message.id: message for message in archive.messages}
    for row in older:
        archive.by_id[row.chat_id] = chat(row)
    archive.times = [message.at for message in archive.messages]
    archive.talks = group_talks(archive.messages)
    replies: dict[str, list[ChatMessage]] = defaultdict(list)
    for message in archive.messages:
        if message.reply_to:
            replies[message.reply_to].append(message)
    archive.replies = replies
    archive.reactions = {
        row.chat_id: details[row.message_id][2] for row in recent if row.message_id in details
    }
    archive.has_reactions = any(archive.reactions.values()) or _any_reactions(
        session, corpus_id, snapshot_id
    )
    return archive


def _detail_columns() -> tuple[Any, ...]:
    return (
        Message.id,
        MessageRevision.text,
        Message.raw_metadata["forwarded_from"].as_string(),
        SnapshotMessageObservation.id,
        SnapshotMessageObservation.reactions,
    )


def _with_observation(query, snapshot_id: str):
    return query.outerjoin(
        SnapshotMessageObservation,
        and_(
            SnapshotMessageObservation.snapshot_id == snapshot_id,
            SnapshotMessageObservation.message_id == Message.id,
        ),
    )


def _fallback_reactions(
    session: Session, corpus_id: str, snapshot_id: str, ids: Sequence[str]
) -> dict[str, int]:
    found: dict[str, int] = {}
    for index in range(0, len(ids), 500):
        chunk = ids[index : index + 500]
        for message_id, raw in session.execute(
            _snapshot_query(
                corpus_id, snapshot_id, Message.id, Message.raw_metadata["reactions"]
            ).where(Message.id.in_(chunk))
        ):
            found[message_id] = reaction_count(raw)
    return found


def _details(
    session: Session, corpus_id: str, snapshot_id: str, ids: Sequence[str]
) -> dict[str, tuple[str, bool, int]]:
    found: dict[str, tuple[str, bool, int]] = {}
    missing: list[str] = []
    for index in range(0, len(ids), 500):
        chunk = ids[index : index + 500]
        query = _with_observation(
            _snapshot_query(corpus_id, snapshot_id, *_detail_columns()), snapshot_id
        ).where(SnapshotMessageRevision.message_id.in_(chunk))
        for message_id, text, forwarded, observed, reactions in session.execute(query):
            if observed is None:
                missing.append(message_id)
            found[message_id] = (text or "", bool(forwarded), reaction_count(reactions))
    for message_id, count in _fallback_reactions(session, corpus_id, snapshot_id, missing).items():
        text, forwarded, _ = found[message_id]
        found[message_id] = (text, forwarded, count)
    return found


def _any_reactions(session: Session, corpus_id: str, snapshot_id: str) -> bool:
    from .importers.merger import reactions_hash

    empty = reactions_hash([])
    query = (
        select(SnapshotMessageObservation.id)
        .join(Message, Message.id == SnapshotMessageObservation.message_id)
        .join(Conversation, Conversation.id == Message.conversation_id)
        .where(
            SnapshotMessageObservation.snapshot_id == snapshot_id,
            Conversation.corpus_id == corpus_id,
            SnapshotMessageObservation.reactions_hash != empty,
        )
        .limit(1)
    )
    return session.scalar(query) is not None


# Position


@dataclass(frozen=True, slots=True)
class _Value:
    count: int
    cases: int | None = None


def measure_window(
    archive: Archive, start: datetime, end: datetime
) -> dict[str, dict[str, _Value]]:
    """Every measure for every person who wrote in ``(start, end]``."""
    assert archive.now is not None
    settled = archive.now - DAY
    messages = archive.window(start, end)
    counts: dict[str, Counter[str]] = defaultdict(Counter)
    replied_to: dict[str, set[str]] = defaultdict(set)
    replied_by: dict[str, set[str]] = defaultdict(set)
    for message in messages:
        sender = message.sender
        assert sender is not None
        own = counts[sender]
        own["messages"] += 1
        own["reactions"] += archive.reactions.get(message.id, 0)
        if message.at <= settled:
            own["settled"] += 1
            if next(archive.other_replies(message, DAY), None) is not None:
                own["replied"] += 1
        if is_question(message.text, forwarded=message.forwarded):
            own["questions_asked"] += 1
            first = next(archive.other_replies(message), None)
            if first is not None and first.sender is not None:
                counts[first.sender]["questions_answered_first"] += 1
        target = archive.target(message)
        if target is not None and target.sender is not None and target.sender != sender:
            replied_to[sender].add(target.sender)
            replied_by[target.sender].add(sender)
            if message.at <= settled:
                other = counts[target.sender]
                other["incoming"] += 1
                answered = any(
                    reply.sender == target.sender and reply.at <= message.at + DAY
                    for reply in archive.replies.get(message.id, ())
                )
                if not answered:
                    other["replies_i_left_open"] += 1

    for talk in archive.talks:
        if start < talk.first_at <= end:
            starter = archive.by_id[talk.id].sender
            if starter is not None and len(talk.people - {starter}) >= 2:
                counts[starter]["talks_continued"] += 1

    result: dict[str, dict[str, _Value]] = {}
    for person in {message.sender for message in messages if message.sender}:
        own = counts[person]
        result[person] = {
            "messages": _Value(own["messages"]),
            "people_i_replied_to": _Value(len(replied_to[person])),
            "people_who_replied_to_me": _Value(len(replied_by[person])),
            "reply_share": _Value(own["replied"], own["settled"]),
            "replies_i_left_open": _Value(own["replies_i_left_open"], own["incoming"]),
            "questions_asked": _Value(own["questions_asked"]),
            "questions_answered_first": _Value(own["questions_answered_first"]),
            "talks_continued": _Value(own["talks_continued"]),
            "reactions_per_message": _Value(own["reactions"], own["messages"]),
        }
    return result


def value_of(table: dict[str, dict[str, _Value]], person: str, key: str) -> _Value:
    found = table.get(person)
    if found is not None:
        return found[key]
    return _Value(0, 0 if key in SHARE_MEASURES or key == "replies_i_left_open" else None)


def _shown(key: str, value: _Value) -> dict[str, Any]:
    if key in SHARE_MEASURES:
        cases = value.cases or 0
        share = round(value.count / cases, 4) if cases >= MIN_CASES else None
        return {"value": share, "count": value.count, "cases": cases}
    return {"value": value.count, "count": value.count, "cases": value.cases}


def position(archive: Archive) -> dict[str, Any]:
    if archive.now is None:
        return {"measures": [], "group_size": 0, "group_note": TOO_FEW_PEOPLE}
    now, me = archive.now, archive.scope.me
    current = measure_window(archive, now - WINDOW, now)
    earlier = measure_window(archive, now - 2 * WINDOW, now - WINDOW)
    others = [
        values
        for person, values in current.items()
        if person != me and values["messages"].count >= ACTIVE_MESSAGES
    ]
    measures = []
    for key, label in MEASURES:
        if key == "reactions_per_message" and not archive.has_reactions:
            continue
        group_values = [
            shown
            for values in others
            if (shown := _shown(key, values[key])["value"]) is not None
        ]
        group = None
        if len(group_values) >= MIN_GROUP:
            low, middle, high = np.percentile(group_values, [25, 50, 75])
            group = {
                "median": round(float(middle), 4),
                "q1": round(float(low), 4),
                "q3": round(float(high), 4),
                "people": len(group_values),
            }
        measures.append(
            {
                "key": key,
                "label": label,
                "mine": _shown(key, value_of(current, me, key)),
                "earlier": _shown(key, value_of(earlier, me, key)),
                "group": group,
                "group_note": None if group else TOO_FEW_PEOPLE,
            }
        )
    return {
        "measures": measures,
        "group_size": len(others),
        "group_note": None if len(others) >= MIN_GROUP else TOO_FEW_PEOPLE,
    }


# Community


def top_people(counts: Counter[str], size: int = CORE_SIZE) -> list[str]:
    ordered = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    return [person for person, _ in ordered[:size]]


def _share(count: int, cases: int) -> dict[str, Any]:
    return {
        "value": round(count / cases, 4) if cases >= MIN_CASES else None,
        "count": count,
        "cases": cases,
    }


def community(archive: Archive) -> dict[str, Any]:
    if archive.now is None or archive.start is None:
        return {"current": None, "earlier": None, "goal": COMMUNITY_GOAL}
    first_rows: dict[str, _Row] = {}
    for row in archive.rows:
        assert row.sender is not None
        first_rows.setdefault(row.sender, row)

    def counts_in(start: datetime, end: datetime) -> Counter[str]:
        return Counter(row.sender for row in archive.rows if start < row.at <= end and row.sender)

    def block(start: datetime, end: datetime) -> dict[str, Any]:
        assert archive.now is not None and archive.start is not None
        counts = counts_in(start, end)
        total = sum(counts.values())
        core = top_people(counts)
        before = top_people(counts_in(start - CORE_HISTORY, start))
        newcomers = [
            row
            for row in first_rows.values()
            if start < row.at <= end and row.at > archive.start + NEWCOMER_AFTER
        ]
        answered = 0
        settled = 0
        for row in newcomers:
            message = archive.by_id.get(row.chat_id)
            replied = (
                message is not None and next(archive.other_replies(message, DAY), None) is not None
            )
            if row.at <= archive.now - DAY:
                settled += 1
                answered += 1 if replied else 0
        return {
            "start": start.isoformat(),
            "end": end.isoformat(),
            "people_who_wrote": len(counts),
            "top_ten_share": _share(sum(counts[person] for person in core), total),
            "newcomers": len(newcomers),
            "newcomers_answered": _share(answered, settled),
            "newcomers_unknown": len(newcomers) - settled,
            "new_in_core": sum(1 for person in core if person not in before),
            "core_history_complete": archive.start <= start - CORE_HISTORY,
        }

    now = archive.now
    return {
        "current": block(now - WINDOW, now),
        "earlier": block(now - 2 * WINDOW, now - WINDOW),
        "newcomer_note": "Новичками считаются те, кто впервые написал позже первых 90 дней архива.",
        "goal": COMMUNITY_GOAL,
    }


# Pattern

PATTERN_KINDS: tuple[tuple[str, str], ...] = (
    ("long", "30 и больше слов"),
    ("medium", "От 8 до 29 слов"),
    ("asks_question", "Задаёт вопрос"),
    ("answers_question", "Отвечает на вопрос"),
    ("other_reply", "Другой ответ"),
    ("thanks", "Благодарит"),
    ("link", "Содержит ссылку"),
    ("media_only", "Медиа без текста"),
)
PATTERN_MIN_PERSON = 30
PATTERN_MIN_KIND = 100
PATTERN_RESAMPLES = 1000
PATTERN_SEED = 1
PATTERN_NOTE = (
    "Так бывает в этом чате в среднем. Это внимание, а не уважение, и это не доказывает причину."
)
PATTERN_NAMESPACE = "owner-pattern-v1"
REPORT_NAMESPACE = "owner-report-v1"


def _media_of(session: Session, corpus_id: str, snapshot_id: str) -> dict[str, str]:
    found: dict[str, str] = {}
    rows = session.execute(
        select(AttachmentRef.message_id, AttachmentRef.media_type)
        .join(
            SnapshotMessageRevision,
            SnapshotMessageRevision.message_id == AttachmentRef.message_id,
        )
        .join(Message, Message.id == AttachmentRef.message_id)
        .join(Conversation, Conversation.id == Message.conversation_id)
        .where(
            SnapshotMessageRevision.snapshot_id == snapshot_id,
            Conversation.corpus_id == corpus_id,
        )
    )
    for message_id, media_type in rows:
        kind = (media_type or "").lower()
        if kind.startswith("image"):
            label = "photo"
        elif kind.startswith("video"):
            label = "video"
        elif kind.startswith("audio"):
            label = "voice"
        else:
            label = "file"
        found.setdefault(message_id, label)
    return found


def _whole_archive(session: Session, archive: Archive) -> tuple[list[ChatMessage], list[int]]:
    corpus_id, snapshot_id = archive.scope.corpus_id, archive.snapshot_id
    media = _media_of(session, corpus_id, snapshot_id)
    details: dict[str, tuple[str, bool, int, str | None]] = {}
    missing: list[str] = []
    query = _with_observation(
        _snapshot_query(
            corpus_id,
            snapshot_id,
            *_detail_columns(),
            Message.raw_metadata["source"]["media_type"].as_string(),
        ),
        snapshot_id,
    ).execution_options(yield_per=5000)
    for message_id, text, forwarded, observed, reactions, source_media in session.execute(query):
        if observed is None:
            missing.append(message_id)
        label = media.get(message_id) or (str(source_media) if source_media else None)
        details[message_id] = (text or "", bool(forwarded), reaction_count(reactions), label)
    for message_id, count in _fallback_reactions(session, corpus_id, snapshot_id, missing).items():
        text, forwarded, _, label = details[message_id]
        details[message_id] = (text, forwarded, count, label)
    messages: list[ChatMessage] = []
    counts: list[int] = []
    for row in archive.rows:
        text, forwarded, count, label = details.get(row.message_id, ("", False, 0, None))
        messages.append(
            ChatMessage(
                row.chat_id,
                row.sender,
                row.at,
                text,
                row.reply_to,
                forwarded=forwarded,
                media=label,
            )
        )
        counts.append(count)
    return messages, counts


def _solve(matrix: np.ndarray, target: np.ndarray) -> np.ndarray:
    try:
        return np.linalg.solve(matrix, target[..., None])[..., 0]
    except np.linalg.LinAlgError:
        return (np.linalg.pinv(matrix) @ target[..., None])[..., 0]


def fit_pattern(
    messages: Sequence[ChatMessage], reactions: Sequence[int], me: str
) -> dict[str, Any]:
    """Effects of each kind of message inside each person, with ranges over resampled people."""
    by_id = {message.id: message for message in messages}
    replied: set[str] = set()
    for message in messages:
        target = by_id.get(message.reply_to) if message.reply_to else None
        if target is not None and target.sender != message.sender and message.at <= target.at + DAY:
            replied.add(target.id)
    keys = [key for key, _ in PATTERN_KINDS]
    features: list[list[bool]] = []
    reacted: list[bool] = []
    answered: list[bool] = []
    groups: dict[str, list[int]] = defaultdict(list)
    for message, count in zip(messages, reactions, strict=True):
        if message.sender is None or message.forwarded:
            continue
        target = by_id.get(message.reply_to) if message.reply_to else None
        kinds = message_kinds(message, target)
        groups[message.sender].append(len(features))
        features.append([key in kinds for key in keys])
        reacted.append(count > 0)
        answered.append(message.id in replied)
    empty: dict[str, Any] = {"kinds": [], "people": 0, "messages": len(features)}
    usable = [
        np.array(groups[person])
        for person in sorted(groups)
        if len(groups[person]) >= PATTERN_MIN_PERSON
    ]
    if len(usable) < 2:
        return empty
    x = np.array(features, dtype=float)
    outcomes = {"reply": np.array(answered, dtype=float)}
    if any(reacted):
        outcomes = {"reaction": np.array(reacted, dtype=float), **outcomes}
    xtx = np.empty((len(usable), len(keys), len(keys)))
    xty = {name: np.empty((len(usable), len(keys))) for name in outcomes}
    for index, members in enumerate(usable):
        block = x[members]
        centered = block - block.mean(axis=0)
        xtx[index] = centered.T @ centered
        for name, outcome in outcomes.items():
            values = outcome[members]
            xty[name][index] = centered.T @ (values - values.mean())

    rng = np.random.default_rng(PATTERN_SEED)
    people = len(usable)
    weights = rng.multinomial(people, np.full(people, 1 / people), size=PATTERN_RESAMPLES)
    weights = weights.astype(float)
    sampled = (weights @ xtx.reshape(people, -1)).reshape(-1, len(keys), len(keys))
    fitted: dict[str, tuple[np.ndarray, np.ndarray, np.ndarray]] = {}
    for name in outcomes:
        effect = _solve(xtx.sum(axis=0), xty[name].sum(axis=0))
        samples = _solve(sampled, weights @ xty[name])
        low, high = np.percentile(samples, [2.5, 97.5], axis=0)
        fitted[name] = (effect, low, high)

    mine = np.array(groups.get(me, []), dtype=int)
    totals = x.sum(axis=0)
    shown = []
    for index, (key, label) in enumerate(PATTERN_KINDS):
        if totals[index] < PATTERN_MIN_KIND:
            continue
        effects = {}
        for name, (effect, low, high) in fitted.items():
            if low[index] <= 0 <= high[index]:
                continue
            own = mine[x[mine, index] > 0] if len(mine) else mine
            effects[name] = {
                "effect": round(float(effect[index]), 4),
                "low": round(float(low[index]), 4),
                "high": round(float(high[index]), 4),
                "mine": {"count": int(outcomes[name][own].sum()), "cases": len(own)},
            }
        if effects:
            shown.append(
                {"kind": key, "label": label, "messages": int(totals[index]), "effects": effects}
            )
    return {"kinds": shown, "people": people, "messages": len(features)}


def _pattern_block(pattern: dict[str, Any], replay: Replay | None) -> dict[str, Any]:
    kinds = pattern["kinds"]
    if replay is not None:
        ranges = replay.check("pattern").get("range")
        if isinstance(ranges, dict):
            kept = []
            for item in kinds:
                per_kind = ranges.get(item["kind"])
                if not isinstance(per_kind, dict):
                    continue
                effects = {}
                for name, effect in item["effects"].items():
                    span = _range(per_kind.get(name))
                    if span is not None and not span[0] <= 0 <= span[1]:
                        effects[name] = effect
                if effects:
                    kept.append({**item, "effects": effects})
            kinds = kept
    return {**pattern, "kinds": kinds, "note": PATTERN_NOTE}


def _cache_spec(
    session: Session,
    scope: OwnerScope,
    snapshot: CorpusSnapshot,
    namespace: str,
    parts: tuple[Any, ...],
    producer: Callable[[], dict[str, Any]],
) -> CachedJsonSpec:
    base = read_snapshot_epochs(session, scope.corpus_id, snapshot).base
    key = (scope.corpus_id, snapshot.id, base, *parts)
    return CachedJsonSpec(
        cache_key=(namespace, db_cache_identity(session), key),
        etag=build_weak_etag(namespace, *key),
        bypass_cache=has_uncommitted_writes(session),
        producer=producer,
        verify_commit=lambda: read_snapshot_epochs(session, scope.corpus_id, snapshot).base == base,
        l2_session=session,
        l2_corpus_id=scope.corpus_id,
        l2_snapshot_id=snapshot.id,
        l2_namespace=namespace,
        l2_key_parts=key,
    )


# Steps


RECENT = timedelta(days=14)
INVITE_PAUSE = timedelta(days=60)
CANDIDATES = 3
TREND_WEEKS = 8
TREND_KEYS = ("people_who_replied_to_me", "people_i_replied_to", "questions_answered_first")
TREND_NOTE = (
    "Такие числа часто заметно меняются и сами по себе. По ним нельзя сказать, что шаг сработал."
)


def weekly_trend(archive: Archive) -> dict[str, Any]:
    weeks: list[dict[str, Any]] = []
    if archive.now is not None:
        for index in reversed(range(TREND_WEEKS)):
            end = archive.now - timedelta(days=7 * index)
            start = end - timedelta(days=7)
            table = measure_window(archive, start, end)
            weeks.append(
                {
                    "start": start.isoformat(),
                    "end": end.isoformat(),
                    **{key: value_of(table, archive.scope.me, key).count for key in TREND_KEYS},
                }
            )
    return {"weeks": weeks, "note": TREND_NOTE}


def new_partner_candidates(archive: Archive, replay: Replay | None, today: datetime) -> list[str]:
    if archive.now is None or replay is None or not replay.passed("new_partner"):
        return []
    if today - archive.now > TOO_OLD_FOR_NAMES:
        return []
    return rank_new_partners(
        archive.by_id.values(),
        me=frozenset({archive.scope.me}),
        ignored=archive.scope.ignored | archive.scope.excluded,
        now=archive.now,
        limit=CANDIDATES,
    )


def invite_candidates(session: Session, archive: Archive, today: datetime) -> list[str]:
    if archive.now is None or today - archive.now > TOO_OLD_FOR_NAMES:
        return []
    window = archive.window(archive.now - WINDOW, archive.now)
    core = set(top_people(Counter(m.sender for m in window if m.sender)))
    paused: set[str] = set()
    for chosen, created in session.execute(
        select(OwnerStep.chosen_participant_id, OwnerStep.created_at).where(
            OwnerStep.corpus_id == archive.scope.corpus_id,
            OwnerStep.kind == "invite_by_name",
            OwnerStep.chosen_participant_id.is_not(None),
        )
    ):
        moment = as_utc(created)
        if chosen and moment is not None and today - moment < INVITE_PAUSE:
            paused.add(chosen)
    found: list[str] = []
    for message in reversed(archive.window(archive.now - RECENT, archive.now)):
        person = message.sender
        if person is None or person == archive.scope.me or person in core or person in paused:
            continue
        if person not in found:
            found.append(person)
            if len(found) == CANDIDATES:
                break
    return found


def habit_numbers(replay: Replay | None) -> tuple[dict[str, float], bool] | None:
    """The ``habit`` numbers and whether the link was confirmed."""
    if replay is None:
        return None
    entry = replay.check("habit")
    value = entry.get("value")
    effect = _number(value.get("effect")) if isinstance(value, dict) else _number(value)
    span = _range(entry.get("range"))
    if effect is None or span is None:
        return None
    numbers = {"effect": effect, "low": span[0], "high": span[1]}
    cases = _number(entry.get("cases"))
    if cases is not None:
        numbers["cases"] = cases
    return numbers, entry.get("passed") is True and not span[0] <= 0 <= span[1]


# Report


def warnings_for(archive: Archive, replay: Replay | None, today: datetime) -> list[dict[str, str]]:
    found: list[dict[str, str]] = []
    if archive.now is not None and today - archive.now > STALE_AFTER:
        found.append({"code": "stale_archive", "text": STALE_WARNING})
    share = archive.unknown / archive.total if archive.total else 0.0
    coverage = replay.check("coverage") if replay else {}
    value = coverage.get("value")
    replayed = _number(value.get("share_without_author")) if isinstance(value, dict) else None
    if share > UNKNOWN_SHARE_LIMIT or (replayed is not None and replayed > UNKNOWN_SHARE_LIMIT):
        found.append({"code": "unknown_authors", "text": COVERAGE_WARNING})
    if replay is None:
        found.append({"code": "replay_missing", "text": REPLAY_MISSING})
    return found


def archive_age(archive: Archive, today: datetime) -> timedelta | None:
    return None if archive.now is None else today - archive.now


class OwnerReportService:
    def __init__(
        self,
        session: Session,
        *,
        clock: Callable[[], datetime] = now_utc,
        replay_path: Path | None = None,
    ) -> None:
        self.session = session
        self.clock = clock
        self.replay_path = replay_path

    def archive(
        self, corpus_id: str, snapshot_id: str | None = None
    ) -> tuple[OwnerProfile, CorpusSnapshot, Archive]:
        profile = require_profile(self.session, corpus_id)
        snapshot = require_snapshot(self.session, corpus_id, snapshot_id)
        scope = owner_scope(self.session, profile)
        return profile, snapshot, load_archive(self.session, scope, snapshot.id)

    def report(self, corpus_id: str, snapshot_id: str | None = None) -> dict[str, Any]:
        profile = require_profile(self.session, corpus_id)
        snapshot = require_snapshot(self.session, corpus_id, snapshot_id)
        scope = owner_scope(self.session, profile)
        replay = read_replay(corpus_id, self.replay_path, snapshot_id=snapshot.id)
        return self._compute(scope, snapshot, replay)

    def report_cache_spec(self, corpus_id: str, snapshot_id: str | None = None) -> CachedJsonSpec:
        profile = require_profile(self.session, corpus_id)
        snapshot = require_snapshot(self.session, corpus_id, snapshot_id)
        scope = owner_scope(self.session, profile)
        replay = read_replay(corpus_id, self.replay_path, snapshot_id=snapshot.id)
        links = sorted(
            tuple(row)
            for row in self.session.execute(
                select(
                    ParticipantAccountLink.id,
                    ParticipantAccountLink.participant_a_id,
                    ParticipantAccountLink.participant_b_id,
                    ParticipantAccountLink.relation_kind,
                ).where(
                    ParticipantAccountLink.corpus_id == corpus_id,
                    ParticipantAccountLink.status == "active",
                )
            )
        )
        last = as_utc(
            self.session.scalar(_snapshot_query(corpus_id, snapshot.id, func.max(Message.sent_at)))
        )
        age = None if last is None else (self.clock() - last).days
        updated = as_utc(profile.updated_at)
        parts = (
            updated.isoformat() if updated else None,
            hashlib.sha256(json.dumps(links).encode()).hexdigest(),
            replay.created_at if replay else None,
            replay.digest if replay else None,
            tuple(sorted(scope.ignored)),
            tuple(sorted(scope.excluded)),
            age,
        )
        return _cache_spec(
            self.session,
            scope,
            snapshot,
            REPORT_NAMESPACE,
            parts,
            lambda: self._compute(scope, snapshot, replay),
        )

    def _compute(
        self, scope: OwnerScope, snapshot: CorpusSnapshot, replay: Replay | None
    ) -> dict[str, Any]:
        archive = load_archive(self.session, scope, snapshot.id)
        pattern = resolve_cached_json_dict(
            _cache_spec(
                self.session,
                scope,
                snapshot,
                PATTERN_NAMESPACE,
                (
                    tuple(sorted(scope.ignored)),
                    tuple(sorted(scope.excluded)),
                    tuple(sorted(scope.accounts)),
                    scope.me,
                ),
                lambda: fit_pattern(*_whole_archive(self.session, archive), scope.me),
            )
        )
        today = self.clock()
        age = archive_age(archive, today)
        return {
            "archive_last_message_at": archive.now.isoformat() if archive.now else None,
            "archive_age_days": age.days if age is not None else None,
            "corpus_id": scope.corpus_id,
            "snapshot_id": snapshot.id,
            "window_days": WINDOW.days,
            "warnings": warnings_for(archive, replay, today),
            "replay_available": replay is not None,
            "position": position(archive),
            "pattern": _pattern_block(pattern, replay),
            "community": community(archive),
            "trend": weekly_trend(archive),
            "notes": [ATTENTION_NOTE, QUESTION_NOTE],
        }

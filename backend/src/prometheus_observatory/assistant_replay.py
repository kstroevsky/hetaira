"""Replay past archive data against the shared chat rules. Numbers only."""

from __future__ import annotations

import json
import math
import random
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import unquote

import numpy as np
from sqlalchemy import Engine, and_, create_engine, event, select
from sqlalchemy.engine.url import make_url
from sqlalchemy.orm import Session

from chat_rules.digest import Start, build_digest
from chat_rules.helpers import suggest_helpers
from chat_rules.kinds import message_kinds
from chat_rules.messages import ChatMessage, order_key
from chat_rules.partners import rank_new_partners
from chat_rules.questions import is_question
from chat_rules.talks import Talk, group_talks

from .database import create_read_only_engine
from .models import (
    Conversation,
    Corpus,
    CorpusSnapshot,
    Message,
    MessageRevision,
    Participant,
    SnapshotMessageObservation,
    SnapshotMessageRevision,
)

SCHEMA_VERSION = 1
REPLAY_SEED = 1
DEFAULT_OUT = Path("backend/data/assistant_replay.json")
CHECK_KEYS = (
    "coverage",
    "returns",
    "talk_gap",
    "digest_shape",
    "desk_wait",
    "helpers",
    "new_partner",
    "habit",
    "pattern",
    "newcomers",
)
TALK_GAPS = (2, 5, 10, 20, 30)
DESK_WAITS = (30, 60, 180)
DAY = timedelta(days=1)
HOUR = timedelta(hours=1)
BOOTSTRAP_PARTNER = 500
BOOTSTRAP_HABIT = 400
BOOTSTRAP_PATTERN = 1000
PATTERN_KINDS = (
    "long",
    "medium",
    "asks_question",
    "answers_question",
    "other_reply",
    "thanks",
    "link",
    "media_only",
)


class ReplayNotFound(LookupError):
    """The corpus or snapshot is missing."""


class ReplayInvalid(ValueError):
    """The replay request cannot be run."""


@dataclass(frozen=True, slots=True)
class LoadedArchive:
    corpus_id: str
    snapshot_id: str
    messages: tuple[ChatMessage, ...]
    reactions: tuple[int, ...]
    missing_replies: int
    ignored: frozenset[str]


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _share(part: int, whole: int) -> float | None:
    if whole <= 0:
        return None
    return round(part / whole, 6)


def _round(value: float | None, digits: int = 6) -> float | None:
    if value is None or not math.isfinite(value):
        return None
    return round(float(value), digits)


def sqlite_path_from_url(database_url: str) -> Path:
    url = make_url(database_url)
    if url.get_backend_name() != "sqlite":
        raise ReplayInvalid("SQLite URL expected")
    database = unquote(url.database or "")
    if database.startswith("file:"):
        database = database[5:]
    if not database or database == ":memory:":
        raise ReplayInvalid("SQLite replay needs a file path")
    return Path(database).expanduser().resolve()


def open_sqlite_readonly(path: Path) -> Engine:
    """Open a SQLite file read-only without creating folders or changing journal mode."""
    absolute = path.expanduser().resolve()
    if not absolute.is_file():
        raise ReplayNotFound("database file is missing")
    engine = create_engine(
        f"sqlite:///file:{absolute}?mode=ro&uri=true",
        connect_args={"check_same_thread": False, "uri": True},
    )

    @event.listens_for(engine, "connect")
    def _query_only(dbapi_connection: Any, _connection_record: Any) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA query_only=ON")
        cursor.close()

    return engine


def open_replay_engine(database_url: str) -> Engine:
    url = make_url(database_url)
    backend = url.get_backend_name()
    if backend == "sqlite":
        return open_sqlite_readonly(sqlite_path_from_url(database_url))
    if backend == "postgresql":
        return create_read_only_engine(database_url)
    raise ReplayInvalid("unsupported database")


def _media_label(photo: str | None, media_type: str | None, file_path: str | None) -> str | None:
    kind = (media_type or "").lower()
    if photo:
        return "photo"
    if "sticker" in kind:
        return "sticker"
    if "voice" in kind or kind.startswith("audio"):
        return "voice"
    if "video" in kind:
        return "video"
    if file_path or kind:
        return "file"
    return None


def _reaction_total(raw: Any) -> int:
    if not raw:
        return 0
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except json.JSONDecodeError:
            return 0
    if not isinstance(raw, list):
        return 0
    total = 0
    for item in raw:
        if isinstance(item, dict):
            total += int(item.get("count") or 0)
        else:
            total += 1
    return total


def latest_snapshot_id(session: Session, corpus_id: str) -> str:
    snapshot_id = session.scalar(
        select(CorpusSnapshot.id)
        .where(CorpusSnapshot.corpus_id == corpus_id)
        .order_by(CorpusSnapshot.created_at.desc(), CorpusSnapshot.id.desc())
        .limit(1)
    )
    if snapshot_id is None:
        raise ReplayNotFound("snapshot is missing")
    return snapshot_id


def load_archive(
    session: Session,
    corpus_id: str,
    snapshot_id: str | None = None,
    ignored: Iterable[str] = (),
) -> LoadedArchive:
    corpus = session.get(Corpus, corpus_id)
    if corpus is None:
        raise ReplayNotFound("corpus is missing")
    chosen = snapshot_id or latest_snapshot_id(session, corpus_id)
    snapshot = session.get(CorpusSnapshot, chosen)
    if snapshot is None or snapshot.corpus_id != corpus_id:
        raise ReplayNotFound("snapshot is missing")
    ignored_ids = frozenset(ignored)
    rows = session.execute(
        select(
            Message.id,
            Message.conversation_id,
            Message.external_id,
            Message.reply_to_external_id,
            Message.sender_id,
            Participant.id,
            Message.sent_at,
            MessageRevision.text,
            Message.raw_metadata["forwarded_from"].as_string().label("forwarded_from"),
            Message.raw_metadata["source"]["photo"].as_string().label("photo"),
            Message.raw_metadata["source"]["media_type"].as_string().label("media_type"),
            Message.raw_metadata["source"]["file"].as_string().label("file_path"),
            Message.raw_metadata["reactions"].label("raw_reactions"),
            SnapshotMessageObservation.reactions.label("observed_reactions"),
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
            and_(Participant.id == Message.sender_id, Participant.corpus_id == corpus_id),
        )
        .outerjoin(
            SnapshotMessageObservation,
            and_(
                SnapshotMessageObservation.snapshot_id == chosen,
                SnapshotMessageObservation.message_id == Message.id,
                SnapshotMessageObservation.revision_id == SnapshotMessageRevision.revision_id,
            ),
        )
        .where(
            SnapshotMessageRevision.snapshot_id == chosen,
            Conversation.corpus_id == corpus_id,
            Message.message_type == "message",
        )
        .execution_options(stream_results=True, yield_per=2000)
    )
    loaded: list[tuple[ChatMessage, int, str | None]] = []
    by_external: dict[tuple[str, str], str] = {}
    pending_reply: list[tuple[int, str, str | None]] = []
    for (
        message_id,
        conversation_id,
        external_id,
        reply_ext,
        sender_id,
        participant_id,
        sent_at,
        text,
        forwarded_from,
        photo,
        media_type,
        file_path,
        raw_reactions,
        observed_reactions,
    ) in rows:
        sender = participant_id if participant_id is not None else None
        chat = ChatMessage(
            id=str(external_id or message_id),
            sender=sender,
            at=_as_utc(sent_at),
            text=text or "",
            reply_to=None,
            forwarded=bool(forwarded_from),
            media=_media_label(photo, media_type, file_path),
        )
        reactions = _reaction_total(
            observed_reactions if observed_reactions is not None else raw_reactions
        )
        by_external[(conversation_id, str(external_id or ""))] = chat.id
        pending_reply.append((len(loaded), conversation_id, reply_ext))
        loaded.append((chat, reactions, sender_id if sender is None else None))
    missing = 0
    messages: list[ChatMessage] = []
    reactions_out: list[int] = []
    for index, (chat, reactions, _) in enumerate(loaded):
        _, conversation_id, reply_ext = pending_reply[index]
        reply_to = by_external.get((conversation_id, reply_ext)) if reply_ext else None
        if reply_ext and reply_to is None:
            missing += 1
        messages.append(
            ChatMessage(
                chat.id,
                chat.sender,
                chat.at,
                chat.text,
                reply_to,
                chat.topic,
                chat.forwarded,
                chat.media,
            )
        )
        reactions_out.append(reactions)
    ordered = sorted(
        zip(messages, reactions_out, strict=True),
        key=lambda item: order_key(item[0]),
    )
    return LoadedArchive(
        corpus_id,
        chosen,
        tuple(item[0] for item in ordered),
        tuple(item[1] for item in ordered),
        missing,
        ignored_ids,
    )


def _without_ignored(archive: LoadedArchive) -> tuple[list[ChatMessage], list[int]]:
    if not archive.ignored:
        return list(archive.messages), list(archive.reactions)
    kept_messages: list[ChatMessage] = []
    kept_reactions: list[int] = []
    for message, reactions in zip(archive.messages, archive.reactions, strict=True):
        if message.sender in archive.ignored:
            continue
        kept_messages.append(message)
        kept_reactions.append(reactions)
    return kept_messages, kept_reactions


def _index(messages: Sequence[ChatMessage]) -> dict[str, ChatMessage]:
    return {message.id: message for message in messages}


def _replies_to(messages: Sequence[ChatMessage]) -> dict[str, list[ChatMessage]]:
    found: dict[str, list[ChatMessage]] = defaultdict(list)
    known = {message.id for message in messages}
    for message in messages:
        if message.reply_to in known:
            found[message.reply_to].append(message)
    return found


def _by_sender(messages: Sequence[ChatMessage]) -> dict[str, list[ChatMessage]]:
    grouped: dict[str, list[ChatMessage]] = defaultdict(list)
    for message in messages:
        if message.sender:
            grouped[message.sender].append(message)
    return grouped


def _returns(
    messages: Sequence[ChatMessage], *, min_gap: timedelta, since: datetime
) -> list[tuple[str, ChatMessage, ChatMessage, int]]:
    found: list[tuple[str, ChatMessage, ChatMessage, int]] = []
    index = {message.id: position for position, message in enumerate(messages)}
    for sender, rows in _by_sender(messages).items():
        for previous, current in zip(rows, rows[1:], strict=False):
            if current.at < since or current.at - previous.at < min_gap:
                continue
            missed = index[current.id] - index[previous.id] - 1
            found.append((sender, previous, current, missed))
    found.sort(key=lambda item: (item[2].at, item[2].id, item[0]))
    return found


def _talk_map(messages: Sequence[ChatMessage], gap_minutes: int) -> dict[str, Talk]:
    talks = group_talks(messages, timedelta(minutes=gap_minutes))
    mapping: dict[str, Talk] = {}
    for talk in talks:
        for message_id in talk.message_ids:
            mapping[message_id] = talk
    return mapping


def _newest_talks(missed: Sequence[ChatMessage], talk_of: Mapping[str, Talk]) -> list[Talk]:
    latest: dict[str, datetime] = {}
    seen: dict[str, Talk] = {}
    for message in missed:
        talk = talk_of.get(message.id)
        if talk is None:
            continue
        seen[talk.id] = talk
        latest[talk.id] = message.at
    return sorted(seen.values(), key=lambda talk: (latest[talk.id], talk.id), reverse=True)


def _dig05_ids(
    missed: Sequence[ChatMessage],
    talk_of: Mapping[str, Talk],
    answered: Mapping[str, int],
) -> set[str]:
    parts: dict[str, list[ChatMessage]] = defaultdict(list)
    for message in missed:
        talk = talk_of.get(message.id)
        if talk is not None:
            parts[talk.id].append(message)
    newest = sorted(parts, key=lambda key: order_key(parts[key][-1]), reverse=True)[:3]
    shown: set[str] = set()
    by_id = {message.id: message for message in missed}
    for key in newest:
        part = parts[key]
        top = max(part, key=lambda message: (answered[message.id], order_key(message)))
        top_id = top.id if answered[top.id] else None
        chosen = {part[0].id, *(message.id for message in part[-3:])} | (
            {top_id} if top_id else set()
        )
        shown.update(message_id for message_id in chosen if message_id in by_id)
    return shown


def _return_cases(
    messages: Sequence[ChatMessage], now: datetime
) -> list[tuple[str, ChatMessage, ChatMessage, list[ChatMessage], set[str]]]:
    index = {message.id: position for position, message in enumerate(messages)}
    by_sender = _by_sender(messages)
    cases = []
    for sender, previous, current, missed_count in _returns(
        messages, min_gap=DAY, since=now - timedelta(days=365)
    ):
        if missed_count <= 100:
            continue
        missed = list(messages[index[previous.id] + 1 : index[current.id]])
        missed_ids = {row.id: row for row in missed}
        targets: set[str] = set()
        for reply in by_sender.get(sender, []):
            if not (current.at <= reply.at <= current.at + HOUR):
                continue
            target = missed_ids.get(reply.reply_to or "")
            if target is not None and target.sender != sender:
                targets.add(target.id)
        if targets:
            cases.append((sender, previous, current, missed, targets))
    return cases


def check_coverage(archive: LoadedArchive) -> dict[str, Any]:
    messages = archive.messages
    total = len(messages)
    unknown = sum(1 for message in messages if message.sender is None)
    counts = Counter(message.sender for message in messages if message.sender)
    heavy = sum(1 for count in counts.values() if count >= 50)
    share = _share(unknown, total)
    return {
        "value": {
            "share_without_author": share,
            "replies_to_missing": archive.missing_replies,
            "people_with_50_or_more": heavy,
        },
        "range": None,
        "cases": total,
        "passed": share is not None and share <= 0.10,
    }


def check_returns(messages: Sequence[ChatMessage], now: datetime) -> dict[str, Any]:
    rows = _returns(messages, min_gap=DAY, since=now - timedelta(days=365))
    heavy = [row for row in rows if row[3] > 100]
    per_week = round(len(rows) / 52, 6) if rows else 0.0
    heavy_per_week = round(len(heavy) / 52, 6) if heavy else 0.0
    return {
        "value": {
            "per_week": per_week,
            "share_over_100_missed": _share(len(heavy), len(rows)),
            "over_100_per_week": heavy_per_week,
        },
        "range": None,
        "cases": len(rows),
        "passed": heavy_per_week >= 5,
    }


def check_talk_gap(messages: Sequence[ChatMessage], now: datetime) -> dict[str, Any]:
    cases = _return_cases(messages, now)
    shares: dict[str, float | None] = {}
    hits: dict[int, int] = {}
    for gap in TALK_GAPS:
        talk_of = _talk_map(messages, gap)
        hit = 0
        for _sender, _previous, _current, missed, targets in cases:
            newest = {talk.id for talk in _newest_talks(missed, talk_of)[:3]}
            if any(talk_of[target].id in newest for target in targets if target in talk_of):
                hit += 1
        hits[gap] = hit
        shares[str(gap)] = _share(hit, len(cases))
    numeric = {gap: (hits[gap] / len(cases) if cases else 0.0) for gap in TALK_GAPS}
    best = max(numeric.values()) if cases else 0.0
    chosen = next((gap for gap in TALK_GAPS if numeric[gap] >= best - 0.02), TALK_GAPS[0])
    return {
        "value": {
            "shares": shares,
            "best_share": _round(best) if cases else None,
            "chosen_gap_minutes": chosen if cases else None,
        },
        "range": None,
        "cases": len(cases),
        "passed": bool(cases) and best >= 0.80,
        "_chosen_gap": chosen,
    }


def check_digest_shape(
    messages: Sequence[ChatMessage], now: datetime, gap_minutes: int
) -> dict[str, Any]:
    cases = _return_cases(messages, now)
    talk_of = _talk_map(messages, gap_minutes)
    by_id = _index(messages)
    times = [message.at for message in messages]
    answered = Counter(
        message.reply_to
        for message in messages
        if message.reply_to
        and message.sender != by_id.get(message.reply_to, message).sender
    )
    hit = 0
    for sender, previous, current, missed, targets in cases:
        left = bisect_left(times, previous.at)
        right = bisect_right(times, current.at)
        window = list(messages[left:right])
        digest = build_digest(
            window,
            me=sender,
            start=Start(after=previous.at),
            names={},
            reply_to_sender={},
            buffer_since=window[0].at if window else current.at,
            gap=timedelta(minutes=gap_minutes),
        )
        digest_ids = {line.message_id for block in digest.now for line in block.lines}
        shown = _dig05_ids(missed, talk_of, answered)
        if targets & (digest_ids or shown):
            hit += 1
    share = _share(hit, len(cases))
    return {
        "value": {"share_shown": share, "gap_minutes": gap_minutes},
        "range": None,
        "cases": len(cases),
        "passed": share is not None and share >= 0.60,
    }


def check_desk_wait(messages: Sequence[ChatMessage], now: datetime) -> dict[str, Any]:
    replies = _replies_to(messages)
    start = now - timedelta(days=182)
    questions = [
        message
        for message in messages
        if message.sender
        and is_question(message.text, forwarded=message.forwarded)
        and start < message.at < now - timedelta(days=3)
    ]
    own_times: dict[str, list[datetime]] = defaultdict(list)
    for message in messages:
        if message.sender:
            own_times[message.sender].append(message.at)
    weeks = 182 / 7
    by_wait: dict[str, dict[str, float | int | None]] = {}
    for wait in DESK_WAITS:
        limit = timedelta(minutes=wait)
        open_cases = []
        for question in questions:
            window_end = question.at + limit
            replied = any(
                reply.sender not in {None, question.sender} and reply.at <= window_end
                for reply in replies.get(question.id, [])
            )
            times = own_times[question.sender or ""]
            later_own = bisect_right(times, question.at)
            silent = later_own >= len(times) or times[later_own] > window_end
            if not replied and silent:
                open_cases.append(question)
        later = sum(
            any(
                reply.sender not in {None, question.sender} and reply.at > question.at + limit
                for reply in replies.get(question.id, [])
            )
            for question in open_cases
        )
        by_wait[str(wait)] = {
            "per_week": round(len(open_cases) / weeks, 6),
            "share_answered_later": _share(later, len(open_cases)),
            "cases": len(open_cases),
        }
    hour = by_wait["60"]
    per_week = float(hour["per_week"] or 0)
    later_share = hour["share_answered_later"]
    passed = 1 <= per_week <= 14 and (later_share is None or later_share <= 0.25)
    return {
        "value": by_wait,
        "range": None,
        "cases": len(questions),
        "passed": passed,
    }


def _present_before(
    messages: Sequence[ChatMessage],
    times: Sequence[datetime],
    asked_at: datetime,
    minutes: int,
) -> set[str]:
    start = asked_at - timedelta(minutes=minutes)
    left = bisect_left(times, start)
    right = bisect_left(times, asked_at)
    return {message.sender for message in messages[left:right] if message.sender}


def check_helpers(
    messages: Sequence[ChatMessage], ignored: frozenset[str], rng: random.Random
) -> dict[str, Any]:
    replies = _replies_to(messages)
    hits = {"last_writers": 0, "most_active": 0, "frequent_repliers": 0, "chance": 0.0}
    cases = 0
    reply_history: dict[str, list[tuple[datetime, str]]] = defaultdict(list)
    by_id = _index(messages)
    times = [message.at for message in messages]
    for message in messages:
        target = by_id.get(message.reply_to or "")
        if message.sender and target and target.sender and target.sender != message.sender:
            reply_history[message.sender].append((message.at, target.sender))
    for question in messages:
        if not question.sender or not is_question(question.text, forwarded=question.forwarded):
            continue
        present = _present_before(messages, times, question.at, 30)
        answerers = {
            reply.sender
            for reply in replies.get(question.id, [])
            if reply.sender
            and reply.sender != question.sender
            and reply.at <= question.at + DAY
            and reply.sender not in present
        }
        if not answerers:
            continue
        cut = bisect_left(times, question.at)
        window_start = bisect_left(times, question.at - timedelta(days=14))
        history = messages[window_start:cut]
        last = suggest_helpers(question.sender, history, ignored, question.at, limit=3)
        recent = [
            message
            for message in history
            if message.sender
            and message.sender != question.sender
            and message.sender not in ignored
            and message.sender not in present
        ]
        active = Counter(message.sender for message in recent if message.sender)
        candidates = sorted(active)
        if len(candidates) < 6:
            continue
        frequent = Counter()
        horizon = question.at - timedelta(days=60)
        for person in candidates:
            stamps = [at for at, _target in reply_history[person]]
            frequent[person] = bisect_left(stamps, question.at) - bisect_left(stamps, horizon)
        top_active = [
            person
            for person, _count in sorted(active.items(), key=lambda item: (-item[1], item[0]))[:3]
        ]
        top_frequent = [
            person
            for person, _count in sorted(
                frequent.items(), key=lambda item: (-item[1], item[0])
            )[:3]
        ]
        cases += 1
        hits["last_writers"] += int(bool(set(last) & answerers))
        hits["most_active"] += int(bool(set(top_active) & answerers))
        hits["frequent_repliers"] += int(bool(set(top_frequent) & answerers))
        sample = candidates[:]
        rng.shuffle(sample)
        hits["chance"] += int(bool(set(sample[:3]) & answerers))
    shares = {
        key: _share(int(value), cases) if key != "chance" else _share(int(hits["chance"]), cases)
        for key, value in hits.items()
    }
    last_share = shares["last_writers"] or 0.0
    others = [
        shares["most_active"] or 0.0,
        shares["frequent_repliers"] or 0.0,
    ]
    passed = cases > 0 and last_share + 0.03 >= max(others)
    return {
        "value": shares,
        "range": None,
        "cases": cases,
        "passed": passed,
    }


def _chance_top3(candidates: int, hits: int) -> float:
    if candidates < 3 or hits <= 0:
        return 0.0
    miss = 1.0
    for step in range(3):
        remain = candidates - step
        leftover = candidates - hits - step
        if remain <= 0:
            return 1.0
        miss *= max(leftover, 0) / remain
    return 1.0 - miss


def check_new_partner(
    messages: Sequence[ChatMessage],
    ignored: frozenset[str],
    now: datetime,
    rng: random.Random,
) -> dict[str, Any]:
    replies = [
        message
        for message in messages
        if message.sender and message.reply_to
    ]
    by_id = _index(messages)
    person_hits: dict[str, list[float]] = defaultdict(list)
    rule_hits = 0
    chance_sum = 0.0
    cases = 0
    for step in range(1, 27):
        moment = now - timedelta(days=28 * step)
        if not messages or moment < messages[0].at + timedelta(days=28):
            break
        window = [
            message
            for message in messages
            if moment - timedelta(days=28) <= message.at <= moment
        ]
        future = [
            message
            for message in replies
            if moment < message.at <= moment + timedelta(days=28)
        ]
        people = sorted({message.sender for message in window if message.sender})
        for me in people:
            ranked = rank_new_partners(
                window, me=frozenset({me}), ignored=ignored, now=moment, limit=3
            )
            if not ranked:
                continue
            recent = {
                message.sender
                for message in window
                if message.sender and message.at >= moment - timedelta(days=14)
            }
            linked: set[str] = set()
            for message in window:
                target = by_id.get(message.reply_to or "")
                if not message.sender or target is None or target.sender is None:
                    continue
                if message.sender == me:
                    linked.add(target.sender)
                if target.sender == me:
                    linked.add(message.sender)
            candidates = sorted(recent - {me} - ignored - linked)
            later = {
                message.sender
                for message in future
                if message.reply_to in by_id
                and by_id[message.reply_to].sender == me
                and message.sender
                and message.sender != me
            }
            useful = later & set(candidates)
            if not useful:
                continue
            cases += 1
            hit = float(bool(set(ranked) & useful))
            chance = _chance_top3(len(candidates), len(useful))
            rule_hits += int(hit)
            chance_sum += chance
            person_hits[me].append(hit - chance)
    rule_share = _share(rule_hits, cases)
    chance_share = _round(chance_sum / cases) if cases else None
    difference = (
        None if rule_share is None or chance_share is None else _round(rule_share - chance_share)
    )
    people = sorted(person_hits)
    samples: list[float] = []
    if people:
        for _ in range(BOOTSTRAP_PARTNER):
            drawn = [people[rng.randrange(len(people))] for _ in people]
            values = [value for person in drawn for value in person_hits[person]]
            samples.append(sum(values) / len(values) if values else 0.0)
        samples.sort()
        low = samples[int(0.025 * (len(samples) - 1))]
        high = samples[int(0.975 * (len(samples) - 1))]
    else:
        low = high = None
    return {
        "value": {
            "share": rule_share,
            "chance_share": chance_share,
            "difference": difference,
        },
        "range": None if low is None else [_round(low), _round(high)],
        "cases": cases,
        "passed": low is not None and low > 0.10,
    }


def _window_index(moment: datetime, end: datetime) -> int:
    span = timedelta(days=28)
    if moment > end or end - moment >= span * 10_000:
        return -1
    return int((end - moment) / span)


def _two_way_demean(
    values: np.ndarray, people: np.ndarray, months: np.ndarray
) -> np.ndarray:
    """Remove person and month means before the habit regression."""
    demeaned = values.copy()
    for _ in range(20):
        for groups in (people, months):
            for group in np.unique(groups):
                mask = groups == group
                demeaned[mask] -= demeaned[mask].mean(0)
    return demeaned


def check_habit(messages: Sequence[ChatMessage], now: datetime) -> dict[str, Any]:
    by_id = _index(messages)
    features: dict[tuple[str, int], np.ndarray] = defaultdict(lambda: np.zeros(7))
    replied_to: dict[tuple[str, int], set[str]] = defaultdict(set)
    received: dict[tuple[str, int], set[str]] = defaultdict(set)
    counts: dict[tuple[str, int], int] = defaultdict(int)
    for message in messages:
        if not message.sender:
            continue
        bucket = _window_index(message.at, now)
        if bucket < 0:
            continue
        key = (message.sender, bucket)
        counts[key] += 1
        row = features[key]
        row[0] += 1
        row[2] += int(is_question(message.text, forwarded=message.forwarded))
        row[5] += int(len(message.text.split()) >= 30)
        target = by_id.get(message.reply_to or "")
        if target and target.sender and target.sender != message.sender:
            replied_to[key].add(target.sender)
            row[3] += int(is_question(message.text, forwarded=message.forwarded))
            row[4] += int(is_question(target.text, forwarded=target.forwarded))
            received[(target.sender, bucket)].add(message.sender)
    rows: list[tuple[str, int, list[float], float, float]] = []
    for (person, bucket), count in counts.items():
        nxt = (person, bucket - 1)
        if count < 20 or counts.get(nxt, 0) < 20:
            continue
        row = features[(person, bucket)]
        rows.append(
            (
                person,
                bucket,
                [
                    math.log1p(row[0]),
                    math.log1p(len(replied_to[(person, bucket)])),
                    row[2] / row[0],
                    row[3] / row[0],
                    row[4] / row[0],
                    row[5] / row[0],
                    math.log1p(len(received[(person, bucket)])),
                ],
                math.log1p(len(received[nxt])),
                math.log1p(counts[nxt]),
            )
        )
    if len(rows) < 8:
        return {
            "value": {"effect": None},
            "range": None,
            "cases": len(rows),
            "passed": False,
        }
    people = np.array([row[0] for row in rows])
    months = np.array([row[1] for row in rows])
    design = np.array([row[2] for row in rows], float)
    outcome = np.array([row[3] for row in rows], float)
    next_messages = np.array([row[4] for row in rows], float)
    stacked = _two_way_demean(
        np.column_stack([design, outcome, next_messages]), people, months
    )
    matrix = np.column_stack([stacked[:, :7], stacked[:, 8]])
    target = stacked[:, 7]
    coef = np.linalg.lstsq(matrix, target, rcond=None)[0]
    scale = stacked[:, :7].std(0)
    effect = float(coef[1] * scale[1])
    rng = np.random.default_rng(REPLAY_SEED)
    unique = np.unique(people)
    index = {person: np.where(people == person)[0] for person in unique}
    samples = []
    for _ in range(BOOTSTRAP_HABIT):
        chosen = rng.choice(unique, len(unique))
        picked = np.concatenate([index[person] for person in chosen])
        boot = np.linalg.lstsq(matrix[picked], target[picked], rcond=None)[0]
        samples.append(float(boot[1] * stacked[picked, :7].std(0)[1]))
    low, high = np.percentile(samples, [2.5, 97.5])
    return {
        "value": {"effect": _round(effect)},
        "range": [_round(float(low)), _round(float(high))],
        "cases": len(rows),
        "passed": not (low <= 0 <= high),
    }


def check_pattern(
    messages: Sequence[ChatMessage], reactions: Sequence[int]
) -> dict[str, Any]:
    by_id = _index(messages)
    rows: list[tuple[str, list[float], float, float]] = []
    reply_within = set()
    replies = _replies_to(messages)
    for message, count in zip(messages, reactions, strict=True):
        if not message.sender or message.forwarded:
            continue
        answered = by_id.get(message.reply_to or "")
        kinds = message_kinds(message, answered)
        flags = [float(kind in kinds) for kind in PATTERN_KINDS]
        got_reply = any(
            reply.sender not in {None, message.sender} and reply.at <= message.at + DAY
            for reply in replies.get(message.id, [])
        )
        rows.append((message.sender, flags, float(count > 0), float(got_reply)))
        if got_reply:
            reply_within.add(message.id)
    grouped: dict[str, list[int]] = defaultdict(list)
    for index, row in enumerate(rows):
        grouped[row[0]].append(index)
    usable = [indexes for indexes in grouped.values() if len(indexes) >= 30]
    if len(usable) < 2:
        empty = {kind: {"reaction": None, "reply": None} for kind in PATTERN_KINDS}
        return {"value": empty, "range": None, "cases": len(rows), "passed": False}
    features = np.array([row[1] for row in rows], float)
    reacted = np.array([row[2] for row in rows], float)
    replied = np.array([row[3] for row in rows], float)

    def _person_blocks(outcome: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        xtx = []
        xty = []
        for indexes in usable:
            block = features[indexes]
            centered_x = block - block.mean(0)
            centered_y = outcome[indexes] - outcome[indexes].mean()
            xtx.append(centered_x.T @ centered_x)
            xty.append(centered_x.T @ centered_y)
        return np.array(xtx), np.array(xty)

    def _solve(matrix: np.ndarray, target: np.ndarray) -> np.ndarray:
        try:
            return np.linalg.solve(matrix, target)
        except np.linalg.LinAlgError:
            return np.linalg.lstsq(matrix, target, rcond=None)[0]

    reaction_xtx, reaction_xty = _person_blocks(reacted)
    reply_xtx, reply_xty = _person_blocks(replied)
    reaction_coef = _solve(reaction_xtx.sum(0), reaction_xty.sum(0))
    reply_coef = _solve(reply_xtx.sum(0), reply_xty.sum(0))
    rng = np.random.default_rng(REPLAY_SEED)
    reaction_samples = []
    reply_samples = []
    people = len(usable)
    for _ in range(BOOTSTRAP_PATTERN):
        picked = rng.integers(0, people, people)
        reaction_samples.append(_solve(reaction_xtx[picked].sum(0), reaction_xty[picked].sum(0)))
        reply_samples.append(_solve(reply_xtx[picked].sum(0), reply_xty[picked].sum(0)))
    reaction_low, reaction_high = np.percentile(reaction_samples, [2.5, 97.5], axis=0)
    reply_low, reply_high = np.percentile(reply_samples, [2.5, 97.5], axis=0)
    value: dict[str, Any] = {}
    ranges: dict[str, Any] = {}
    shown = 0
    kind_counts = features.sum(0)
    for index, kind in enumerate(PATTERN_KINDS):
        value[kind] = {
            "reaction": _round(float(reaction_coef[index])),
            "reply": _round(float(reply_coef[index])),
            "messages": int(kind_counts[index]),
        }
        ranges[kind] = {
            "reaction": [_round(float(reaction_low[index])), _round(float(reaction_high[index]))],
            "reply": [_round(float(reply_low[index])), _round(float(reply_high[index]))],
        }
        reaction_excludes = not (reaction_low[index] <= 0 <= reaction_high[index])
        reply_excludes = not (reply_low[index] <= 0 <= reply_high[index])
        if kind_counts[index] >= 100 and (reaction_excludes or reply_excludes):
            shown += 1
    return {
        "value": value,
        "range": ranges,
        "cases": len(rows),
        "passed": shown > 0,
    }


def check_newcomers(messages: Sequence[ChatMessage], now: datetime) -> dict[str, Any]:
    if not messages:
        return {
            "value": {
                "newcomers": 0,
                "answered_within_24h": 0,
                "wrote_again": 0,
                "share_answered": None,
                "share_wrote_again": None,
            },
            "range": None,
            "cases": 0,
            "passed": True,
        }
    start = messages[0].at
    first: dict[str, ChatMessage] = {}
    by_sender = _by_sender(messages)
    replies = _replies_to(messages)
    for sender, rows in by_sender.items():
        first[sender] = rows[0]
    newcomers = [
        sender
        for sender, message in first.items()
        if start + timedelta(days=90) < message.at < now - timedelta(days=30)
    ]
    answered = 0
    wrote_again = 0
    for sender in newcomers:
        origin = first[sender]
        got = any(
            reply.sender not in {None, sender} and reply.at <= origin.at + DAY
            for message in by_sender[sender]
            if message.at <= origin.at + DAY
            for reply in replies.get(message.id, [])
        )
        back = any(
            origin.at + DAY < message.at <= origin.at + timedelta(days=30)
            for message in by_sender[sender]
        )
        answered += int(got)
        wrote_again += int(back)
    return {
        "value": {
            "newcomers": len(newcomers),
            "answered_within_24h": answered,
            "wrote_again": wrote_again,
            "share_answered": _share(answered, len(newcomers)),
            "share_wrote_again": _share(wrote_again, len(newcomers)),
        },
        "range": None,
        "cases": len(newcomers),
        "passed": True,
    }


def evaluate_archive(archive: LoadedArchive) -> dict[str, Any]:
    messages, reactions = _without_ignored(archive)
    now = messages[-1].at if messages else datetime(1970, 1, 1, tzinfo=UTC)
    rng = random.Random(REPLAY_SEED)
    talk = check_talk_gap(messages, now)
    chosen = int(talk.pop("_chosen_gap"))
    checks = {
        "coverage": check_coverage(archive),
        "returns": check_returns(messages, now),
        "talk_gap": talk,
        "digest_shape": check_digest_shape(messages, now, chosen),
        "desk_wait": check_desk_wait(messages, now),
        "helpers": check_helpers(messages, archive.ignored, rng),
        "new_partner": check_new_partner(messages, archive.ignored, now, rng),
        "habit": check_habit(messages, now),
        "pattern": check_pattern(messages, reactions),
        "newcomers": check_newcomers(messages, now),
    }
    payload = {
        "schema_version": SCHEMA_VERSION,
        "corpus_id": archive.corpus_id,
        "snapshot_id": archive.snapshot_id,
        "created_at": now.isoformat(),
        "protocol": {
            "read_when": "before a feature is built or changed",
            "seed": REPLAY_SEED,
            "decisions": {
                "coverage_unknown_share_max": 0.10,
                "returns_heavy_per_week_min": 5,
                "talk_gap_best_min": 0.80,
                "talk_gap_within_best": 0.02,
                "digest_shape_min": 0.60,
                "desk_wait_per_week_min": 1,
                "desk_wait_per_week_max": 14,
                "desk_wait_later_max": 0.25,
                "helpers_margin": 0.03,
                "new_partner_difference_min": 0.10,
            },
        },
    }
    payload.update(checks)
    return payload


def dumps_replay(payload: Mapping[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def run_replay(
    database_url: str,
    corpus_id: str,
    *,
    snapshot_id: str | None = None,
    ignored: Iterable[str] = (),
    out: Path | None = None,
    record_consent: str | None = None,
    recorded_at: datetime | None = None,
) -> dict[str, Any]:
    if record_consent not in (None, "G-DATA"):
        raise ReplayInvalid("unsupported consent gate")
    engine = open_replay_engine(database_url)
    try:
        with Session(engine) as session:
            archive = load_archive(session, corpus_id, snapshot_id, ignored)
            payload = evaluate_archive(archive)
    finally:
        engine.dispose()
    if record_consent == "G-DATA":
        when = recorded_at or datetime.now(UTC)
        payload["consent"] = {"gate": "G-DATA", "recorded_at": when.isoformat()}
    target = Path(out) if out is not None else DEFAULT_OUT
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(dumps_replay(payload), encoding="utf-8")
    return payload

"""Person, pair and community measures for one period of the pinned snapshot.

The portrait and atlas services describe the whole snapshot. This module applies their message
and reply-outcome definitions to a period, over the same cached, text-free context. Open
questions use ``chat_rules.questions``. A message belongs to the period when it was sent. It
counts as answered even when the reply came later, so a question asked on the last day of a
month is not reported as ignored.
"""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from statistics import median
from typing import Any

from sqlalchemy import and_, select
from sqlalchemy.orm import Session

from chat_rules.messages import ChatMessage, order_key
from chat_rules.questions import HOUR, is_question, question_state

from ..excluded_people import excluded_participants
from ..models import (
    Conversation,
    Message,
    MessageRevision,
    Participant,
    SnapshotMessageRevision,
)
from ..portraits import SUBSTANTIVE_MIN_CHARS
from .grounding import TemporalBounds, as_utc
from .structured_results import period, person, reply_rate, share
from .tool_schemas import pct
from .topics import TopicIndex, summarise_topics

_TOP_PEOPLE = 5
_MAX_EXCERPTS = 5
REPLY_TIMING_NOTE = (
    "Сообщение относится к периоду по дате отправки; ответ на него учитывается, "
    "даже если пришёл позже."
)


@dataclass(frozen=True, slots=True)
class TurnPick:
    message_id: str
    revision_id: str
    role_tag: str
    is_counterexample: bool = False


@dataclass(slots=True)
class PeriodDossier:
    facts: list[str]
    turns: list[TurnPick] = field(default_factory=list)
    limitations: list[str] = field(default_factory=list)
    data: dict[str, Any] = field(default_factory=dict)
    numbers: dict[str, Any] = field(default_factory=dict)
    next_steps: list[tuple[str, str]] = field(default_factory=list)
    untrusted: set[str] = field(default_factory=set)


@dataclass(frozen=True, slots=True)
class ReplyOutcomes:
    answered: int
    unanswered: int
    unknown: int

    @property
    def total(self) -> int:
        return self.answered + self.unanswered + self.unknown

    def rate(self) -> dict[str, float | None]:
        if self.total == 0:
            return reply_rate(None, None)
        return reply_rate(
            self.answered / self.total, (self.answered + self.unknown) / self.total
        )

    def describe(self) -> str:
        if self.total == 0:
            return "ответ получили 0 из 0"
        text = f"ответ получили {self.answered} из {self.total} ({pct(self.answered / self.total)}"
        if self.unknown:
            text += (
                f"; с учётом {self.unknown} неизвестных исходов — до "
                f"{pct((self.answered + self.unknown) / self.total)}"
            )
        return text + ")"


class PeriodScope:
    """Messages of one snapshot context that were sent within ``bounds``."""

    def __init__(self, ctx: dict[str, Any], bounds: TemporalBounds) -> None:
        self.ctx = ctx
        self.label = bounds.label
        self.period = period(bounds.label, bounds.date_from, bounds.date_to_exclusive)
        self.messages: dict[str, tuple[Any, Any, Any]] = {
            mid: row for mid, row in ctx["msg_map"].items() if row[0].message_type != "service"
        }
        self.archive_ids = [mid for mid in ctx["ordered_ids"] if mid in self.messages]
        self.ids = [
            mid for mid in self.archive_ids if _within(self.messages[mid][0].sent_at, bounds)
        ]
        self._in_period = set(self.ids)

    def __contains__(self, message_id: str) -> bool:
        return message_id in self._in_period

    def sender(self, message_id: str) -> str | None:
        part = self.messages[message_id][2]
        return part.id if part is not None else None

    def name(self, participant_id: str) -> str:
        name: str = self.ctx["part_by_id"][participant_id].display_name
        return name

    def outcomes(self, ids: list[str]) -> ReplyOutcomes:
        counts = Counter(self.outcome(mid) for mid in ids)
        return ReplyOutcomes(counts["confirmed"], counts["negative"], counts["unresolved"])

    def outcome(self, message_id: str) -> str:
        state: str = self.ctx["reply_outcome_by_msg"].get(message_id, ("negative", None))[0]
        return state

    def replies_from_others(self, message_id: str) -> int:
        author = self.sender(message_id)
        return sum(
            1
            for rid in self.ctx["incoming_by_msg"].get(message_id, ())
            if rid in self.messages and self.sender(rid) not in {None, author}
        )

    def replies_sent(self) -> list[tuple[str, str]]:
        """(reply, target) between two different resolved people, replies sent in the period."""
        pairs = [
            (src, tgt)
            for src, tgt in self.ctx["edges"]
            if src in self
            and tgt in self.messages
            and self.sender(src) is not None
            and self.sender(tgt) is not None
            and self.sender(src) != self.sender(tgt)
        ]
        return sorted(pairs, key=lambda pair: (self.messages[pair[0]][0].sent_at, pair))

    def pick(self, message_id: str, role_tag: str, *, contrast: bool = False) -> TurnPick:
        return TurnPick(message_id, self.messages[message_id][1].id, role_tag, contrast)

    def most_discussed(self, ids: list[str], limit: int) -> list[str]:
        return sorted(
            ids,
            key=lambda mid: (
                -self.replies_from_others(mid),
                -self.messages[mid][1].char_count,
                mid,
            ),
        )[:limit]

    def archive_range(self) -> str:
        if not self.archive_ids:
            return "в снимке нет сообщений"
        first, last = (
            self.messages[mid][0].sent_at.date().isoformat()
            for mid in (self.archive_ids[0], self.archive_ids[-1])
        )
        return f"архив охватывает {first}..{last}"


def _within(sent_at: datetime, bounds: TemporalBounds) -> bool:
    moment = as_utc(sent_at)
    assert moment is not None
    if bounds.date_from is not None and moment < bounds.date_from:
        return False
    return bounds.date_to_exclusive is None or moment < bounds.date_to_exclusive


QUESTION_RULE_NOTE = (
    "Вопрос — сообщение известного автора не короче трёх слов со знаком «?» "
    "или с просьбой о помощи. Риторические вопросы тоже считаются. "
    "Пересланные тексты и ссылки со знаком «?» не считаются."
)
MAYBE_ANSWERED_NOTE = "возможно, ответили без кнопки «Ответить»"
_DAY = timedelta(hours=24)


class QuestionIndex:
    """Question ids and states of one snapshot. Texts are read once and then dropped."""

    def __init__(
        self,
        question_ids: frozenset[str],
        states: dict[str, str],
        archive_end: datetime | None,
    ) -> None:
        self.question_ids = question_ids
        self.states = states
        self.archive_end = archive_end

    def is_question(self, message_id: str) -> bool:
        return message_id in self.question_ids

    def state(self, message_id: str) -> str | None:
        return self.states.get(message_id)


def load_question_index(session: Session, corpus_id: str, snapshot_id: str) -> QuestionIndex:
    """Read the pinned snapshot once, apply the shared question rules, keep ids and states."""
    rows = session.execute(
        select(
            Message.id,
            Message.conversation_id,
            Message.external_id,
            Message.reply_to_external_id,
            Message.sender_id,
            Participant.display_name,
            Message.sent_at,
            MessageRevision.text,
            Message.raw_metadata["forwarded_from"].as_string().label("forwarded_from"),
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
        .execution_options(stream_results=True, yield_per=2000)
    )
    hidden = excluded_participants(session, corpus_id)
    by_external: dict[tuple[str, str], str] = {}
    loaded: list[tuple[str, str | None, datetime, str, str | None, str | None, bool]] = []
    for (
        message_id,
        conversation_id,
        external_id,
        reply_ext,
        sender_id,
        part_name,
        sent_at,
        text,
        forwarded_from,
    ) in rows:
        if sender_id in hidden:
            sender_id = part_name = None
        moment = as_utc(sent_at)
        assert moment is not None
        by_external[(conversation_id, external_id or "")] = message_id
        sender = sender_id if part_name is not None else None
        loaded.append(
            (
                message_id,
                sender,
                moment,
                text or "",
                conversation_id,
                reply_ext,
                bool(forwarded_from),
            )
        )
    messages = [
        ChatMessage(
            message_id,
            sender,
            moment,
            text,
            by_external.get((conversation_id, reply_ext or "")),
            forwarded=forwarded,
        )
        for message_id, sender, moment, text, conversation_id, reply_ext, forwarded in loaded
    ]
    ordered = sorted(messages, key=order_key)
    replies: dict[str, list[ChatMessage]] = defaultdict(list)
    for message in ordered:
        if message.reply_to:
            replies[message.reply_to].append(message)
    times = [message.at for message in ordered]
    now = ordered[-1].at if ordered else None
    question_ids: set[str] = set()
    states: dict[str, str] = {}
    if now is not None:
        for message in ordered:
            if not is_question(message.text, forwarded=message.forwarded):
                continue
            question_ids.add(message.id)
            start = bisect_left(times, message.at)
            stop = bisect_right(times, message.at + HOUR)
            states[message.id] = question_state(
                message, replies.get(message.id, ()), ordered[start:stop], now
            )
    return QuestionIndex(frozenset(question_ids), states, now)


def unanswered_questions(
    scope: PeriodScope, index: QuestionIndex
) -> tuple[list[str], str, dict[str, int]]:
    """Open questions, newest first, and their counts as one sentence and as numbers."""
    questions = [
        mid for mid in scope.ids if scope.sender(mid) is not None and index.is_question(mid)
    ]
    answered: list[str] = []
    unknown: list[str] = []
    maybe: list[str] = []
    unanswered: list[str] = []
    archive_end = index.archive_end
    for mid in questions:
        state = index.state(mid)
        asked_at = as_utc(scope.messages[mid][0].sent_at)
        assert asked_at is not None
        no_reply = state not in {"answered", "answer_unknown"}
        recent = (
            archive_end is not None and asked_at > archive_end - _DAY
        )
        if state == "answered":
            answered.append(mid)
        elif state == "answer_unknown" or (no_reply and recent):
            unknown.append(mid)
        elif state == "maybe_answered":
            maybe.append(mid)
        else:
            unanswered.append(mid)
    unanswered.sort(
        key=lambda mid: (as_utc(scope.messages[mid][0].sent_at), mid),
        reverse=True,
    )
    text = f"Вопросов без явного ответа: {len(unanswered)} из {len(questions)}"
    if unknown:
        text += f"; исход неизвестен: {len(unknown)}"
    if maybe:
        text += f"; {MAYBE_ANSWERED_NOTE}: {len(maybe)}"
    numbers = {
        "questions": len(questions),
        "answered_questions": len(answered),
        "unanswered_questions": len(unanswered),
        "questions_with_unknown_outcome": len(unknown),
        "maybe_answered_questions": len(maybe),
    }
    return unanswered, text + ".", numbers


def _person(
    scope: PeriodScope, person_label: Callable[[str], str], participant_id: str
) -> dict[str, str]:
    return person(person_label(participant_id).split(" ", 1)[0], scope.name(participant_id))


def community_in_period(
    scope: PeriodScope,
    *,
    focus: str,
    person_label: Callable[[str], str],
    questions: QuestionIndex,
) -> PeriodDossier:
    if not scope.ids:
        return PeriodDossier(
            facts=[f"За {scope.label} сообщений нет; {scope.archive_range()}."],
            data={"messages": 0},
            numbers={**scope.period, "messages": 0},
        )
    resolved = [mid for mid in scope.ids if scope.sender(mid) is not None]
    by_person = Counter(scope.sender(mid) for mid in resolved)
    unanswered, unanswered_text, question_numbers = unanswered_questions(scope, questions)
    headline = (
        f"За {scope.label}: {len(scope.ids)} сообщ. из {len(scope.archive_ids)} в архиве, "
        f"участников: {len(by_person)}, ответов другим: {len(scope.replies_sent())}."
    )
    unresolved_note = (
        f"Сообщений с неразрешённым отправителем за период: {len(scope.ids) - len(resolved)}; "
        "они не входят в счёт по участникам."
    )
    dossier = PeriodDossier(
        facts=[headline, unanswered_text],
        limitations=[unresolved_note, REPLY_TIMING_NOTE, QUESTION_RULE_NOTE],
        data={"messages": len(scope.ids), "unanswered": len(unanswered)},
        numbers={
            **scope.period,
            "messages": len(scope.ids),
            "archive_messages": len(scope.archive_ids),
            "participants": len(by_person),
            "replies": len(scope.replies_sent()),
            "unresolved_sender_messages": len(scope.ids) - len(resolved),
            **question_numbers,
        },
    )
    if focus == "unanswered":
        dossier.turns = [
            scope.pick(mid, "unanswered_question") for mid in unanswered[:_MAX_EXCERPTS]
        ]
        return dossier

    outcomes = scope.outcomes(resolved)
    dossier.facts.append(f"Среди сообщений участников {outcomes.describe()}.")
    dossier.numbers["reply_rate"] = outcomes.rate()
    ranked = sorted(by_person.items(), key=lambda item: (-item[1], str(item[0])))[:_TOP_PEOPLE]
    dossier.facts.append(
        "Самые активные: "
        + "; ".join(f"{person_label(str(pid))}: {count}" for pid, count in ranked)
        + "."
    )
    dossier.numbers["most_active"] = [
        {**_person(scope, person_label, str(pid)), "messages": count} for pid, count in ranked
    ]
    discussed = scope.most_discussed(scope.ids, _MAX_EXCERPTS - 1)
    dossier.turns = [
        scope.pick(mid, "most_replied" if scope.replies_from_others(mid) else "longest")
        for mid in discussed
    ]
    dossier.turns.extend(
        scope.pick(mid, "unanswered_question", contrast=True)
        for mid in unanswered
        if mid not in discussed
    )
    dossier.turns = dossier.turns[:_MAX_EXCERPTS]
    return dossier


def topics_in_period(
    scope: PeriodScope,
    index: TopicIndex,
    *,
    person_id: str | None = None,
    subject: str | None = None,
) -> PeriodDossier:
    """What was talked about in the scope, by everyone or by one person."""
    archive_ids = scope.archive_ids
    ids = scope.ids
    if person_id is not None:
        archive_ids = [mid for mid in archive_ids if scope.sender(mid) == person_id]
        ids = [mid for mid in ids if scope.sender(mid) == person_id]
    whose = f" у {subject}" if subject else ""
    if not ids:
        return PeriodDossier(
            facts=[f"За {scope.label}{whose} сообщений нет; {scope.archive_range()}."],
            data={"topics": []},
            numbers={**scope.period, "messages": 0, "topics": []},
        )
    size = (
        f"Весь архив{whose}: {len(ids)} сообщ."
        if len(ids) == len(archive_ids)
        else f"За {scope.label}{whose}: {len(ids)} сообщ. из {len(archive_ids)} в архиве."
    )
    topics = summarise_topics(index, ids, one_person=person_id is not None)
    dossier = PeriodDossier(
        facts=[size],
        data={"topics": [t.word for t in topics]},
        numbers={
            **scope.period,
            "messages": len(ids),
            "archive_messages": len(archive_ids),
            "topics": [
                {
                    "word": t.word,
                    "related": list(t.related),
                    "messages": t.messages,
                    **({} if person_id is not None else {"people": t.people}),
                }
                for t in topics
            ],
        },
    )
    if not topics:
        dossier.facts.append(
            "Повторяющихся тем нет: ни одно слово не выделяется. Показаны отдельные сообщения."
        )
        dossier.turns = [
            scope.pick(mid, "most_replied" if scope.replies_from_others(mid) else "longest")
            for mid in scope.most_discussed(ids, _MAX_EXCERPTS)
        ]
        return dossier

    dossier.facts[0] += f" Главные темы: {', '.join(t.word for t in topics)}."
    shown: set[str] = set()
    for topic in topics:
        beside = f" (рядом: {', '.join(topic.related)})" if topic.related else ""
        people = "" if person_id is not None else f", участников: {topic.people}."
        dossier.facts.append(f"«{topic.word}»{beside}: {topic.messages} сообщ.{people}")
        dossier.untrusted.update((topic.word, *topic.related))
        examples = scope.most_discussed(
            [mid for mid in topic.message_ids if mid in scope and mid not in shown], 1
        )
        if examples and len(dossier.turns) < _MAX_EXCERPTS:
            shown.update(examples)
            dossier.turns.append(scope.pick(examples[0], f"тема «{topic.word}»"))
    dossier.limitations.append(
        "Темы выделены по словам, а не по смыслу: показаны слова, которые подхватывают другие "
        "участники или которые здесь звучат заметно чаще обычного. Одну тему могут называть "
        "разными словами."
    )
    return dossier


def first_and_last_fact(first: str, last: str) -> str:
    return f"Первое сообщение: {first}, последнее: {last}."


def edge_of(ids: list[str], count: int) -> list[str]:
    """The first ``count`` of the chronological ``ids``, or the last ones when it is negative."""
    return ids[:count] if count > 0 else ids[count:]


def person_in_period(
    scope: PeriodScope,
    account_ids: set[str],
    *,
    participant_id: str,
    person_label: Callable[[str], str],
    edge_messages: int = 0,
) -> PeriodDossier:
    """One person in one period. ``edge_messages`` shows only the first or last messages."""
    subject = person_label(participant_id)
    archive_total = sum(1 for mid in scope.archive_ids if scope.sender(mid) in account_ids)
    own = [mid for mid in scope.ids if scope.sender(mid) in account_ids]
    numbers: dict[str, Any] = {
        "person": _person(scope, person_label, participant_id),
        **scope.period,
        "messages": len(own),
        "archive_messages": archive_total,
    }
    if not own:
        return PeriodDossier(
            facts=[
                f"За {scope.label} у {subject} нет сообщений; всего в архиве {archive_total}, "
                f"{scope.archive_range()}."
            ],
            data={"messages": 0},
            numbers=numbers,
        )
    others = [mid for mid in scope.ids if scope.sender(mid) not in account_ids | {None}]

    def wrote(ids: list[str]) -> list[Any]:
        """Forwarded messages are somebody else's words."""
        return [rev for rev in (scope.messages[mid][1] for mid in ids) if not rev.is_forwarded]

    def part(revisions: list[Any], predicate: Callable[[Any], bool]) -> float | None:
        if not revisions:
            return None
        return sum(1 for rev in revisions if predicate(rev)) / len(revisions)

    def is_question(rev: Any) -> bool:
        return bool(rev.is_question)

    def is_substantive(rev: Any) -> bool:
        return bool(rev.own_char_count >= SUBSTANTIVE_MIN_CHARS)

    own_words, others_words = wrote(own), wrote(others)
    length = median(rev.own_char_count for rev in own_words) if own_words else 0
    questions = part(own_words, is_question)
    others_questions = part(others_words, is_question)
    substantive = part(own_words, is_substantive)
    others_substantive = part(others_words, is_substantive)
    outcomes, others_outcomes = scope.outcomes(own), scope.outcomes(others)
    facts = [
        f"За {scope.label} {subject}: {len(own)} сообщ. из {archive_total} в архиве "
        f"(вопросов {pct(questions)}, у других за тот же период "
        f"{pct(others_questions)}; содержательных {pct(substantive)}, у других "
        f"{pct(others_substantive)}; медиана длины {length:g} симв.).",
        f"На сообщения участника за период {outcomes.describe()}; "
        f"у других {others_outcomes.describe()}.",
    ]
    first, last = (scope.messages[mid][0].sent_at.date().isoformat() for mid in (own[0], own[-1]))
    facts.append(first_and_last_fact(first, last))
    numbers |= {
        "first_date": first,
        "last_date": last,
        "question_share": share(questions),
        "substantive_share": share(substantive),
        "median_length": length,
        "reply_rate": outcomes.rate(),
        "messages_with_unknown_outcome": outcomes.unknown,
        "others": {
            "question_share": share(others_questions),
            "substantive_share": share(others_substantive),
            "reply_rate": others_outcomes.rate(),
        },
    }
    sent: Counter[str] = Counter()
    received: Counter[str] = Counter()
    for src, tgt in scope.replies_sent():
        source, target = str(scope.sender(src)), str(scope.sender(tgt))
        if source in account_ids and target not in account_ids:
            sent[target] += 1
        elif target in account_ids and source not in account_ids:
            received[source] += 1
    partners = sorted(sent.keys() | received.keys(), key=lambda p: (-(sent[p] + received[p]), p))
    numbers["partners"] = [
        {**_person(scope, person_label, pid), "sent": sent[pid], "received": received[pid]}
        for pid in partners[:_TOP_PEOPLE]
    ]
    if partners:
        facts.append(
            "Ответы за период: "
            + "; ".join(
                f"{person_label(pid)} (отправил {sent[pid]}, получил {received[pid]})"
                for pid in partners[:_TOP_PEOPLE]
            )
            + "."
        )
    discussed = scope.most_discussed(own, _MAX_EXCERPTS - 1)
    turns = [scope.pick(mid, "representative") for mid in discussed]
    turns.extend(
        scope.pick(mid, "unanswered", contrast=True)
        for mid in own
        if mid not in discussed and scope.outcome(mid) == "negative"
    )
    if edge_messages:
        turns = [
            scope.pick(mid, "first_message" if edge_messages > 0 else "last_message")
            for mid in edge_of(own, edge_messages)
        ]
    return PeriodDossier(
        facts=facts,
        turns=turns[:_MAX_EXCERPTS],
        limitations=[REPLY_TIMING_NOTE],
        data={"messages": len(own)},
        numbers=numbers,
    )


def pair_in_period(
    scope: PeriodScope,
    person_a: str,
    person_b: str,
    *,
    person_label: Callable[[str], str],
    topic_members: set[str] | None = None,
) -> PeriodDossier:
    a, b = _person(scope, person_label, person_a), _person(scope, person_label, person_b)
    label_a, label_b = a["alias"], b["alias"]
    replies = scope.replies_sent()

    def directed(source: str, target: str) -> list[str]:
        return [
            src
            for src, tgt in replies
            if scope.sender(src) == source
            and scope.sender(tgt) == target
            and (topic_members is None or {src, tgt} <= topic_members)
        ]

    a_to_b, b_to_a = directed(person_a, person_b), directed(person_b, person_a)
    sent = Counter(scope.sender(src) for src, _tgt in replies)
    messages = Counter(scope.sender(mid) for mid in scope.ids)
    facts = [
        f"За {scope.label}: {label_a}->{label_b} ответов: {len(a_to_b)}, "
        f"{label_b}->{label_a} ответов: {len(b_to_a)}.",
        f"Всего за период: {label_a} — {messages[person_a]} сообщ. и {sent[person_a]} ответов "
        f"другим, {label_b} — {messages[person_b]} сообщ. и {sent[person_b]} ответов другим.",
    ]
    if not messages[person_a] and not messages[person_b]:
        facts.append(f"За период оба ничего не писали; {scope.archive_range()}.")
    turns = [scope.pick(mid, "directed_reply") for mid in a_to_b[:3]]
    turns.extend(scope.pick(mid, "directed_reply") for mid in b_to_a[: _MAX_EXCERPTS - len(turns)])
    return PeriodDossier(
        facts=facts,
        turns=turns,
        limitations=[
            "Ответ относится к периоду по дате отправки. Согласие, несогласие и трёхсторонние "
            "эпизоды считаются только по всему архиву, без period."
        ],
        data={"a_to_b": len(a_to_b), "b_to_a": len(b_to_a)},
        numbers={
            "person_a": a,
            "person_b": b,
            **scope.period,
            "a_to_b": len(a_to_b),
            "b_to_a": len(b_to_a),
            "a_messages": messages[person_a],
            "b_messages": messages[person_b],
            "a_replies": sent[person_a],
            "b_replies": sent[person_b],
        },
    )

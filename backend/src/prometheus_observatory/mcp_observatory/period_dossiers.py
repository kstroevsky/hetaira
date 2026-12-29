"""Person, pair and community measures for one period of the pinned snapshot.

The portrait and atlas services describe the whole snapshot. This module applies their message,
question and reply-outcome definitions to a period, over the same cached, text-free context.
A message belongs to the period when it was sent. It counts as answered even when the reply came
later, so a question asked on the last day of a month is not reported as ignored.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from statistics import median
from typing import Any

from ..portraits import SUBSTANTIVE_MIN_CHARS
from .grounding import TemporalBounds, as_utc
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


def unanswered_questions(scope: PeriodScope) -> tuple[list[str], str]:
    """Unanswered questions, longest first, and one sentence that counts them."""
    questions = [
        mid
        for mid in scope.ids
        if scope.sender(mid) is not None and scope.messages[mid][1].is_question
    ]
    unanswered = sorted(
        (mid for mid in questions if scope.outcome(mid) == "negative"),
        key=lambda mid: (-scope.messages[mid][1].char_count, mid),
    )
    unknown = sum(1 for mid in questions if scope.outcome(mid) == "unresolved")
    text = f"Вопросов без явного ответа: {len(unanswered)} из {len(questions)}"
    if unknown:
        text += f"; исход неизвестен: {unknown}"
    return unanswered, text + "."


def community_in_period(
    scope: PeriodScope, *, focus: str, person_label: Callable[[str], str]
) -> PeriodDossier:
    if not scope.ids:
        return PeriodDossier(
            facts=[f"За {scope.label} сообщений нет; {scope.archive_range()}."],
            data={"messages": 0},
        )
    resolved = [mid for mid in scope.ids if scope.sender(mid) is not None]
    by_person = Counter(scope.sender(mid) for mid in resolved)
    unanswered, unanswered_text = unanswered_questions(scope)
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
        limitations=[unresolved_note, REPLY_TIMING_NOTE],
        data={"messages": len(scope.ids), "unanswered": len(unanswered)},
    )
    if focus == "unanswered":
        dossier.turns = [
            scope.pick(mid, "unanswered_question") for mid in unanswered[:_MAX_EXCERPTS]
        ]
        return dossier

    dossier.facts.append(f"Среди сообщений участников {scope.outcomes(resolved).describe()}.")
    ranked = sorted(by_person.items(), key=lambda item: (-item[1], str(item[0])))
    dossier.facts.append(
        "Самые активные: "
        + "; ".join(f"{person_label(str(pid))}: {count}" for pid, count in ranked[:_TOP_PEOPLE])
        + "."
    )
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
        )
    size = (
        f"Весь архив{whose}: {len(ids)} сообщ."
        if len(ids) == len(archive_ids)
        else f"За {scope.label}{whose}: {len(ids)} сообщ. из {len(archive_ids)} в архиве."
    )
    topics = summarise_topics(index, ids, one_person=person_id is not None)
    dossier = PeriodDossier(facts=[size], data={"topics": [t.word for t in topics]})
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


def person_in_period(
    scope: PeriodScope,
    account_ids: set[str],
    *,
    subject: str,
    person_label: Callable[[str], str],
) -> PeriodDossier:
    archive_total = sum(1 for mid in scope.archive_ids if scope.sender(mid) in account_ids)
    own = [mid for mid in scope.ids if scope.sender(mid) in account_ids]
    if not own:
        return PeriodDossier(
            facts=[
                f"За {scope.label} у {subject} нет сообщений; всего в архиве {archive_total}, "
                f"{scope.archive_range()}."
            ],
            data={"messages": 0},
        )
    others = [mid for mid in scope.ids if scope.sender(mid) not in account_ids | {None}]

    def share(ids: list[str], predicate: Callable[[Any], bool]) -> str:
        if not ids:
            return pct(None)
        return pct(sum(1 for mid in ids if predicate(scope.messages[mid][1])) / len(ids))

    def is_question(rev: Any) -> bool:
        return bool(rev.is_question)

    def is_substantive(rev: Any) -> bool:
        return bool(rev.char_count >= SUBSTANTIVE_MIN_CHARS)

    length = median(scope.messages[mid][1].char_count for mid in own)
    facts = [
        f"За {scope.label} {subject}: {len(own)} сообщ. из {archive_total} в архиве "
        f"(вопросов {share(own, is_question)}, у других за тот же период "
        f"{share(others, is_question)}; содержательных {share(own, is_substantive)}, у других "
        f"{share(others, is_substantive)}; медиана длины {length:g} симв.).",
        f"На сообщения участника за период {scope.outcomes(own).describe()}; "
        f"у других {scope.outcomes(others).describe()}.",
    ]
    sent: Counter[str] = Counter()
    received: Counter[str] = Counter()
    for src, tgt in scope.replies_sent():
        source, target = str(scope.sender(src)), str(scope.sender(tgt))
        if source in account_ids and target not in account_ids:
            sent[target] += 1
        elif target in account_ids and source not in account_ids:
            received[source] += 1
    partners = sorted(sent.keys() | received.keys(), key=lambda p: (-(sent[p] + received[p]), p))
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
    return PeriodDossier(
        facts=facts,
        turns=turns[:_MAX_EXCERPTS],
        limitations=[REPLY_TIMING_NOTE],
        data={"messages": len(own)},
    )


def pair_in_period(
    scope: PeriodScope,
    person_a: str,
    person_b: str,
    *,
    label_a: str,
    label_b: str,
    topic_members: set[str] | None = None,
) -> PeriodDossier:
    """``label_*`` are the short aliases that the facts use for each direction."""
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
    )

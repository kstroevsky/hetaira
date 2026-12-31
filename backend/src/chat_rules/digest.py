"""What a returning member missed, chosen without a language model."""

from __future__ import annotations

import html
import re
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from .messages import ChatMessage, order_key
from .questions import HOUR
from .talks import group_talks


@dataclass
class Line:
    message_id: str
    name: str
    text: str
    media: str | None


@dataclass
class TalkBlock:
    missed: int
    people: int
    since: datetime
    lines: list[Line]
    most_answered_id: str | None


@dataclass(frozen=True, slots=True)
class Start:
    """All given conditions must hold, so the later point wins."""

    after: datetime | None = None
    after_id: int | None = None
    not_before: datetime | None = None
    fallback_day: bool = False

    def missed(self, message: ChatMessage) -> bool:
        return (
            (self.after is None or message.at > self.after)
            and (self.after_id is None or int(message.id) > self.after_id)
            and (self.not_before is None or message.at >= self.not_before)
        )


def digest_start(
    messages: Iterable[ChatMessage],
    me: str,
    now: datetime,
    *,
    period: timedelta | None = None,
    last_shown_id: int | None = None,
    joined_at: datetime | None = None,
) -> Start:
    """For a repeat within 60 minutes ``now`` is the time of the first digest and
    ``last_shown_id`` the former value, so that the same missed part comes out again."""
    if period is not None:
        return Start(after=now - period, not_before=joined_at)
    own = sorted(
        message.at for message in messages if message.sender == me and message.at <= now
    )
    following = [*own[1:], now] if own else []
    ends = [
        start
        for start, later in zip(own, following, strict=True)
        if later - start >= HOUR
    ]
    if ends or last_shown_id is not None:
        return Start(after=ends[-1] if ends else None, after_id=last_shown_id, not_before=joined_at)
    return Start(after=now - timedelta(days=1), not_before=joined_at, fallback_day=True)


@dataclass
class Digest:
    kind: str
    missed: int = 0
    people: int = 0
    first_id: str | None = None
    now: list[TalkBlock] = field(default_factory=list)
    replies: list[Line] = field(default_factory=list)
    others: list[tuple[Line, int, int]] = field(default_factory=list)
    hidden_talks: int = 0
    hidden_messages: int = 0
    memory_since: datetime | None = None
    opted_out: bool = False
    fallback_day: bool = False


def build_digest(
    messages: Iterable[ChatMessage],
    *,
    me: str,
    start: Start,
    names: Mapping[str, str],
    reply_to_sender: Mapping[str, str],
    buffer_since: datetime,
    opted_out: bool = False,
    gap: timedelta = timedelta(minutes=10),
) -> Digest:
    ordered = sorted(messages, key=order_key)
    known_start = max(
        (moment for moment in (start.after, start.not_before) if moment is not None),
        default=None,
    )
    first = next((message for message in ordered if message.at >= buffer_since), None)
    begins_earlier = (known_start is None or known_start < buffer_since) and (
        first is None or start.missed(first)
    )
    memory_since = buffer_since if begins_earlier else None
    missed = [message for message in ordered if start.missed(message) and message.sender != me]
    if not missed:
        return Digest(
            "none",
            memory_since=memory_since,
            opted_out=opted_out,
            fallback_day=start.fallback_day,
        )
    people = {message.sender for message in missed if message.sender}
    if len(missed) <= 15:
        return Digest(
            "few",
            len(missed),
            len(people),
            missed[0].id,
            memory_since=memory_since,
            opted_out=opted_out,
            fallback_day=start.fallback_day,
        )

    def line(message: ChatMessage) -> Line:
        return Line(
            message.id,
            names.get(message.sender or "", "Участник"),
            message.text,
            message.media,
        )

    by_id = {message.id: message for message in ordered}
    answered = Counter(
        message.reply_to
        for message in ordered
        if message.reply_to in by_id and by_id[message.reply_to].sender != message.sender
    )
    talk_of = {mid: talk.id for talk in group_talks(ordered, gap) for mid in talk.message_ids}
    parts: dict[str, list[ChatMessage]] = defaultdict(list)
    for message in missed:
        parts[talk_of[message.id]].append(message)
    newest = sorted(parts, key=lambda key: order_key(parts[key][-1]), reverse=True)
    digest = Digest(
        "full",
        len(missed),
        len(people),
        missed[0].id,
        memory_since=memory_since,
        opted_out=opted_out,
        fallback_day=start.fallback_day,
    )
    shown_messages = 0
    for key in newest[:3]:
        part = parts[key]
        top = max(part, key=lambda message: (answered[message.id], order_key(message)))
        top_id = top.id if answered[top.id] else None
        chosen = {part[0].id, *(message.id for message in part[-3:])} | (
            {top_id} if top_id else set()
        )
        digest.now.append(
            TalkBlock(
                len(part),
                len({message.sender for message in part if message.sender}),
                part[0].at,
                [line(message) for message in part if message.id in chosen],
                top_id,
            )
        )
        shown_messages += len(part)
    digest.replies = [
        line(message) for message in reversed(missed) if reply_to_sender.get(message.id) == me
    ][:5]
    def size(key: str) -> int:
        return len({message.sender for message in parts[key] if message.sender})

    big = sorted(
        (key for key in newest[3:] if len(parts[key]) >= 10 and size(key) >= 3),
        key=lambda key: (size(key), len(parts[key]), order_key(parts[key][-1])),
        reverse=True,
    )[:5]
    digest.others = [(line(parts[key][0]), len(parts[key]), size(key)) for key in big]
    digest.hidden_talks = len(parts) - len(digest.now) - len(digest.others)
    digest.hidden_messages = (
        len(missed) - shown_messages - sum(count for _, count, _ in digest.others)
    )
    return digest


def visible_length(markup: str) -> int:
    """UTF-16 units of the visible text, so that an emoji counts as two."""
    plain = html.unescape(re.sub(r"<[^>]+>", "", markup))
    return len(plain.encode("utf-16-le")) // 2

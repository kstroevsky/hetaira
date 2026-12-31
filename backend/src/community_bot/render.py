"""Turn a Digest into Telegram HTML. No network, no clock, no state."""

from __future__ import annotations

import html
from collections.abc import Callable
from datetime import datetime

from chat_rules.digest import Digest, Line, visible_length
from chat_rules.text import excerpt, safe_name

When = Callable[[datetime], str]
Link = Callable[[str], str]


def _default_when(moment: datetime) -> str:
    return moment.strftime("%H:%M")


def _counted(count: int, one: str, few: str, many: str) -> str:
    tail = abs(count) % 100
    if 11 <= tail <= 14:
        word = many
    elif tail % 10 == 1:
        word = one
    elif 2 <= tail % 10 <= 4:
        word = few
    else:
        word = many
    return f"{count} {word}"


def counted_messages(count: int) -> str:
    return _counted(count, "сообщение", "сообщения", "сообщений")


def _volume(messages: int, people: int) -> str:
    return f"{counted_messages(messages)}, {_counted(people, 'человек', 'человека', 'человек')}"


def render(
    digest: Digest,
    link: Link,
    when: When | None = None,
    limit: int = 3900,
) -> str:
    clock = when or _default_when
    notes: list[str] = []
    if digest.fallback_day:
        notes.append("Показываю последние 24 часа. Больше: /missed 7d")
    if digest.memory_since:
        notes.append(f"Без пропусков помню чат с {clock(digest.memory_since)}.")
    if digest.opted_out:
        notes.append("Есть участники, чьи сообщения я не храню.")
    if digest.kind == "none":
        return "\n".join(["Новых сообщений нет.", *notes])
    if digest.kind == "few":
        href = html.escape(link(digest.first_id or ""), quote=True)
        head = (
            f"Новых сообщений: {digest.missed}. "
            f'Проще прочитать целиком: <a href="{href}">с первого →</a>'
        )
        return "\n".join([head, *notes])

    def draw(width: int, others: int, replies: int, with_top: bool) -> str:
        def one(line: Line) -> str:
            name = html.escape(safe_name(line.name))
            text = html.escape(excerpt(line.text, width, line.media))
            href = html.escape(link(line.message_id), quote=True)
            return f'<b>{name}</b>: {text} <a href="{href}">→</a>'

        out = [
            f"Пока вас не было: {_volume(digest.missed, digest.people)}.",
            "",
            "<b>Сейчас обсуждают</b>",
        ]
        for index, talk in enumerate(digest.now, 1):
            out.append(
                f"{index}) {_volume(talk.missed, talk.people)}, с {clock(talk.since)}"
            )
            last = {line.message_id for line in talk.lines[-3:]}
            if talk.lines:
                last.add(talk.lines[0].message_id)
            for line in talk.lines:
                if with_top or line.message_id != talk.most_answered_id or line.message_id in last:
                    out.append(one(line))
        shown_replies = digest.replies[:replies]
        if shown_replies:
            out += ["", "<b>Ответы вам</b>", *(one(line) for line in shown_replies)]
            if len(digest.replies) > replies:
                out.append(f"и ещё {len(digest.replies) - replies}")
        kept_others = digest.others[:others]
        if kept_others:
            out += ["", "<b>Другие большие разговоры</b>"]
            for line, count, people in kept_others:
                out.append(f"{one(line)} · {_volume(count, people)}")
        dropped = digest.others[others:]
        talks = digest.hidden_talks + len(dropped)
        messages = digest.hidden_messages + sum(count for _, count, _ in dropped)
        out.append("")
        if talks:
            hidden = _counted(talks, "разговор", "разговора", "разговоров")
            out.append(f"Не показано: {hidden}, {counted_messages(messages)}.")
        return "\n".join([*out, *notes]).strip()

    steps = (
        [(120, count, 5, True) for count in range(5, -1, -1)]
        + [(60, 0, 5, True), (60, 0, 3, True), (60, 0, 3, False)]
    )
    text = ""
    for step in steps:
        text = draw(*step)
        if visible_length(text) <= limit:
            return text
    return text

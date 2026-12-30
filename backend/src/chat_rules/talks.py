"""Grouping of messages into talks."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta

from .messages import ChatMessage, order_key


@dataclass(frozen=True, slots=True)
class Talk:
    id: str
    message_ids: tuple[str, ...]
    people: frozenset[str]
    first_at: datetime
    last_at: datetime


def group_talks(
    messages: Iterable[ChatMessage], gap: timedelta = timedelta(minutes=10)
) -> list[Talk]:
    ordered = sorted(messages, key=order_key)
    talk_of: dict[str, int] = {}
    topic_of: dict[str, str | None] = {}
    last_in_topic: dict[str | None, ChatMessage] = {}
    groups: list[list[ChatMessage]] = []
    for message in ordered:
        previous = last_in_topic.get(message.topic)
        if message.reply_to in talk_of and topic_of[message.reply_to] == message.topic:
            index = talk_of[message.reply_to]
        elif previous is not None and message.at - previous.at <= gap:
            index = talk_of[previous.id]
        else:
            index = len(groups)
            groups.append([])
        groups[index].append(message)
        talk_of[message.id] = index
        topic_of[message.id] = message.topic
        last_in_topic[message.topic] = message
    return [
        Talk(
            group[0].id,
            tuple(message.id for message in group),
            frozenset(message.sender for message in group if message.sender),
            group[0].at,
            group[-1].at,
        )
        for group in groups
    ]

"""Topic summaries: which words count as topics, over synthetic messages with known answers."""

from __future__ import annotations

import random
from datetime import UTC, datetime, timedelta

from prometheus_observatory.mcp_observatory.topics import (
    TopicIndex,
    TopicMessage,
    summarise_topics,
    topic_words,
)

_PEOPLE = ("p1", "p2", "p3", "p4", "p5")
_START = datetime(2025, 1, 1, 12, 0, tzinfo=UTC)


def _message(number: int, sender: str, words: set[str], *, day: int) -> TopicMessage:
    return TopicMessage(
        message_id=f"m{number:04d}",
        revision_id=f"r{number:04d}",
        conversation_id="chat",
        sender_id=sender,
        sent_at=_START + timedelta(days=day, minutes=number % 40),
        words=frozenset(words),
        reply_to=None,
    )


def _busy_chat() -> list[TopicMessage]:
    """40 days of 40 messages: "кирпич" everywhere by chance, "марафон" talked over on 3 days."""
    rng = random.Random(7)
    messages: list[TopicMessage] = []
    for day in range(40):
        for _ in range(40):
            words: set[str] = set()
            if rng.random() < 0.2:
                words.add("кирпич")
            if day in {5, 6, 20} and rng.random() < 0.4:
                words.add("марафон")
                if rng.random() < 0.6:
                    words.add("дистанция")
            messages.append(_message(len(messages), rng.choice(_PEOPLE), words, day=day))
    return messages


def _names(messages: list[TopicMessage], **options: object) -> list[str]:
    index = TopicIndex(messages)
    ids = [m.message_id for m in messages]
    return [t.word for t in summarise_topics(index, ids, **options)]  # type: ignore[arg-type]


def test_a_word_that_others_pick_up_is_a_topic_and_an_everyday_word_is_not() -> None:
    assert _names(_busy_chat()) == ["марафон"]


def test_a_word_of_the_same_messages_is_shown_beside_the_topic() -> None:
    messages = _busy_chat()
    topic = summarise_topics(TopicIndex(messages), [m.message_id for m in messages])[0]
    assert topic.related == ("дистанция",)
    assert topic.messages == sum("марафон" in m.words for m in messages)
    assert topic.people == 5


def test_a_word_that_one_person_repeats_alone_is_their_topic_but_not_the_chat_s() -> None:
    messages = _busy_chat()
    for number, message in enumerate(messages):
        if message.sender_id == "p1" and number % 3 == 0:
            messages[number] = _message(number, "p1", {*message.words, "реклама"}, day=number // 40)
    assert "реклама" not in _names(messages)
    index = TopicIndex(messages)
    own = [m.message_id for m in messages if m.sender_id == "p1"]
    assert "реклама" in [t.word for t in summarise_topics(index, own, one_person=True)]


def test_a_reply_after_a_long_pause_still_picks_the_word_up() -> None:
    question = _message(0, "p1", {"палатка"}, day=0)
    fillers = [_message(n, "p3", set(), day=1) for n in range(1, 20)]
    answer = TopicMessage(
        "m0030",
        "r0030",
        "chat",
        "p2",
        _START + timedelta(days=9),
        frozenset({"палатка"}),
        reply_to="m0000",
    )
    assert _names([question, *fillers, answer]) == ["палатка"]


def test_topic_words_are_nouns_without_names_links_and_numbers() -> None:
    text = "Анна, чеки за 2024 год тут: https://example.org/otchet и @boris видел YouTube"
    assert topic_words(text, skip=frozenset({"анна"})) == {"чек", "youtube"}

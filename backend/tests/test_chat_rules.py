"""Shared chat rules on invented messages only."""

from __future__ import annotations

import random
import unicodedata
from datetime import UTC, datetime, timedelta

from chat_rules import (
    ChatMessage,
    Start,
    build_digest,
    digest_start,
    excerpt,
    group_talks,
    is_question,
    message_kinds,
    question_state,
    rank_new_partners,
    safe_name,
    suggest_helpers,
    visible_length,
)

T0 = datetime(2026, 1, 5, 9, tzinfo=UTC)


def _msg(
    ident: int | str,
    sender: str | None,
    minutes: float,
    text: str = "текст",
    **kwargs: object,
) -> ChatMessage:
    return ChatMessage(str(ident), sender, T0 + timedelta(minutes=minutes), text, **kwargs)  # type: ignore[arg-type]


def test_link_with_question_mark_is_not_a_question() -> None:
    assert not is_question("https://a.b/?q=1 смотри сюда вот")
    assert not is_question("www.example.test/?q=1 смотри сюда")
    assert not is_question("t.me/chat/?start=1 смотри сюда")


def test_really_two_question_marks_is_not_a_question() -> None:
    assert not is_question("Really??")
    assert not is_question("Правда??")


def test_request_for_advice_without_question_mark_is_a_question() -> None:
    assert is_question("подскажите хорошего врача")
    assert is_question("посоветуйте место рядом")
    assert is_question("кто-нибудь знает расписание")
    assert not is_question("кто идёт сегодня?", forwarded=True)


def test_each_of_the_five_question_states() -> None:
    question = _msg(10, "1", 0, "Кто возьмёт дежурство завтра?")
    now = T0 + timedelta(hours=3)
    assert question_state(question, [_msg(11, "2", 90)], [], now) == "answered"
    assert question_state(question, [_msg(11, None, 5)], [], now) == "answer_unknown"
    assert (
        question_state(question, [], [_msg(11, "2", 5), _msg(12, "1", 9)], now) == "maybe_answered"
    )
    assert question_state(question, [], [_msg(11, "2", 5), _msg(12, "1", 61)], now) == "open"
    assert (
        question_state(
            question, [], [_msg(12, "1", 9), _msg(11, "2", 10)], T0 + timedelta(minutes=30)
        )
        == "waiting"
    )


def test_reply_to_a_missing_message_falls_back_to_the_previous_message() -> None:
    first = _msg(1, "1", 0)
    second = _msg(2, "2", 3, reply_to="missing")
    talks = group_talks([second, first])
    assert [talk.message_ids for talk in talks] == [("1", "2")]


def test_ten_minutes_joins_and_one_second_more_does_not() -> None:
    first = ChatMessage("1", "1", T0)
    joined = ChatMessage("2", "2", T0 + timedelta(minutes=10))
    split = ChatMessage("3", "2", T0 + timedelta(minutes=20, seconds=1))
    assert [len(talk.message_ids) for talk in group_talks([split, first, joined])] == [2, 1]


def test_forum_topics_never_mix() -> None:
    first = _msg(1, "1", 0, topic="a")
    second = ChatMessage("2", "2", T0 + timedelta(minutes=1), "x", reply_to="1", topic="b")
    assert len(group_talks([first, second])) == 2


def test_shuffled_input_gives_the_same_result() -> None:
    rng = random.Random(7)
    messages = [
        ChatMessage(
            str(index),
            rng.choice(["1", "2", "3", None]),
            T0 + timedelta(seconds=index * rng.choice([5, 40, 200, 900])),
            "слово " * rng.randint(1, 8),
            str(rng.randint(1, index)) if index > 1 and rng.random() < 0.4 else None,
        )
        for index in range(1, 40)
    ]
    shuffled = messages[:]
    rng.shuffle(shuffled)
    assert group_talks(shuffled) == group_talks(messages)
    start = Start(after=T0)
    names = {"1": "Анна", "2": "Борис", "3": "Вера"}
    replies = {
        message.id: next(item.sender or "" for item in messages if item.id == message.reply_to)
        for message in messages
        if message.reply_to
    }
    kwargs = dict(
        me="1",
        start=start,
        names=names,
        reply_to_sender=replies,
        buffer_since=T0,
    )
    assert build_digest(shuffled, **kwargs) == build_digest(messages, **kwargs)


def test_emoji_yo_and_decomposed_yo() -> None:
    composed = "ёлка"
    decomposed = unicodedata.normalize("NFD", "ёлка")
    assert excerpt("ёлка 😀 рядом") == "ёлка 😀 рядом"
    assert excerpt(composed) == "ёлка"
    assert excerpt(decomposed) == "ёлка"
    assert excerpt("елка") == "елка"
    assert excerpt("ёлка") != excerpt("елка")


def test_excerpt_never_holds_a_working_link_mention_or_direction_mark() -> None:
    text = excerpt("пиши @anna на https://evil.example/x и site.com /stop #tag \u202eabc\u2066")
    assert "://" not in text
    assert "@\u2060anna" in text
    assert "/\u2060stop" in text
    assert "#\u2060tag" in text
    assert "site.\u2060com" in text
    assert "\u202e" not in text
    assert "\u2066" not in text
    assert excerpt("", media="photo") == "[фото]"
    assert excerpt("   ") == "[без текста]"
    assert safe_name("") == "Участник"
    assert "\u200e" not in excerpt("имя\u200eскрыто")


def test_helpers_partners_and_kinds_follow_the_reference() -> None:
    before = [
        _msg(7, "3", 20),
        _msg(1, "2", -50),
        _msg(2, "3", -10),
        _msg(3, "4", -40),
        _msg(4, "1", -60),
        _msg(5, None, -70),
        _msg(6, "5", -60 * 24 * 15),
    ]
    assert suggest_helpers("1", before, frozenset(), T0) == ["4", "2"]
    assert suggest_helpers("1", before, frozenset({"4"}), T0) == ["2"]

    people = [_msg(index, f"p{index}", -100 - index) for index in range(1, 9)] + [
        _msg(20, "me", -90, reply_to="1"),
        _msg(21, "p2", -80, reply_to="20"),
        _msg(22, "p3", -70, reply_to="4"),
        _msg(23, "p3", -60, reply_to="5"),
        _msg(24, "p4", -50, reply_to="5"),
    ]
    assert rank_new_partners(people, me=frozenset({"me"}), ignored=frozenset({"p8"}), now=T0) == []
    people.append(_msg(30, "p9", -40))
    assert rank_new_partners(
        people, me=frozenset({"me"}), ignored=frozenset({"p8"}), now=T0
    ) == ["p3", "p4", "p5"]
    assert (
        rank_new_partners(
            [*people, _msg(40, "me", 0, reply_to="4")],
            me=frozenset({"me"}),
            ignored=frozenset({"p8"}),
            now=T0,
        )
        == []
    )
    assert message_kinds(
        ChatMessage("1", "1", T0, "спасибо https://a.b"),
        ChatMessage("2", "2", T0, "кто знает хорошего врача?"),
    ) == {"thanks", "link", "answers_question"}
    assert message_kinds(ChatMessage("1", "1", T0, "https://a.b"), None) == {"link"}
    assert message_kinds(ChatMessage("1", "1", T0, media="photo"), None) == {"media_only"}


def test_digest_start_and_visible_length() -> None:
    messages = [
        _msg(1, "1", 0),
        _msg(2, "2", 5),
        _msg(3, "3", 200),
        _msg(4, "1", 400),
        _msg(5, "2", 401),
    ]
    now = T0 + timedelta(minutes=402)

    def missed(start: Start) -> list[str]:
        return [message.id for message in messages if start.missed(message)]
    assert missed(digest_start(messages, "1", now)) == ["2", "3", "4", "5"]
    assert missed(digest_start(messages, "1", now, last_shown_id=3)) == ["4", "5"]
    assert missed(digest_start(messages, "1", now, period=timedelta(minutes=10))) == ["4", "5"]
    assert missed(digest_start(messages, "1", now, joined_at=T0 + timedelta(minutes=300))) == [
        "4",
        "5",
    ]
    assert digest_start(messages, "9", now).fallback_day
    few = build_digest(
        messages,
        me="1",
        start=Start(after=T0),
        names={},
        reply_to_sender={},
        buffer_since=T0,
    )
    assert few.kind == "few"
    assert visible_length("<b>😀</b>") == 2
    assert visible_length("аб") == 2

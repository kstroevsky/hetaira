"""Command answers, hints and wording of the public bot against an invented Telegram server."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from test_community_bot import (
    CHAT,
    MEMBER,
    OTHER,
    OWNER,
    T0,
    Harness,
    _anonymous_admin_message,
    _buffer,
    _settings,
    _tg_message,
    _with_command,
)

from chat_rules.digest import Digest, Line, TalkBlock
from community_bot.__main__ import register_commands
from community_bot.handlers import FORGET_TEXT, LIMIT_NOTICE, SEE_PRIVATE, STOP_TEXT
from community_bot.render import render

TOPIC = {"message_thread_id": 77, "is_topic_message": True}


@pytest.fixture
def h(tmp_path: Path) -> Iterator[Harness]:
    harness = Harness(tmp_path)
    yield harness
    harness.close()


def _cmd(h: Harness, user_id: int, text: str, **extra: Any) -> list[dict[str, Any]]:
    before = len(h.fake.sent())
    h.say(user_id, text, command=True, **extra)
    return h.fake.sent()[before:]


def _anon(h: Harness, text: str, **extra: Any) -> list[dict[str, Any]]:
    before = len(h.fake.sent())
    raw = _anonymous_admin_message(h._message, h.clock.now(), text, **extra)
    h._message += 1
    h.push({"message": _with_command(raw, text)})
    return h.fake.sent()[before:]


def _public(sent: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        item
        for item in sent
        if item["chat_id"] == CHAT and not item.get("ephemeral_message_parameters")
    ]


def _only_text(sent: list[dict[str, Any]], chat_id: int) -> str:
    assert [item["chat_id"] for item in sent] == [chat_id]
    return sent[0]["text"]


def _menus(h: Harness, tmp_path: Path) -> list[dict[str, Any]]:
    register_commands(h.client, _settings(tmp_path))
    return [payload for method, payload in h.fake.calls if method == "setMyCommands"]


def _menu(menus: list[dict[str, Any]], scope: dict[str, Any]) -> dict[str, dict[str, Any]]:
    found = [menu for menu in menus if menu["scope"] == scope]
    assert len(found) == 1
    return {item["command"]: item for item in found[0]["commands"]}


# Forum topics


@pytest.mark.parametrize("command", ["/missed", "/stop"])
def test_ac01_public_group_answer_stays_in_the_topic(h: Harness, command: str) -> None:
    sent = _cmd(h, MEMBER, command, **TOPIC)
    assert [item.get("message_thread_id") for item in _public(sent)] == [77]
    assert all("message_thread_id" not in item for item in sent if item["chat_id"] != CHAT)


def test_ac01_fallback_after_refused_ephemeral_stays_in_the_topic(h: Harness) -> None:
    h.fake.refuse_ephemeral = True
    sent = _cmd(h, MEMBER, "/missed", ephemeral=True, **TOPIC)
    assert [item.get("message_thread_id") for item in _public(sent)] == [77]


def test_ac01_anonymous_admin_answer_stays_in_the_topic(h: Harness) -> None:
    sent = _anon(h, "/missed", **TOPIC)
    assert [item.get("message_thread_id") for item in _public(sent)] == [77]


def test_ac01_reply_thread_outside_a_forum_is_not_a_topic(h: Harness) -> None:
    sent = _public(_cmd(h, MEMBER, "/missed", message_thread_id=40))
    assert len(sent) == 1
    assert "message_thread_id" not in sent[0]


# Privacy text and service events


def test_ac03_privacy_escapes_the_owner_name(h: Harness) -> None:
    h.bot.config = replace(h.bot.config, owner_name="Иван <админ> & Ко")
    text = _only_text(_cmd(h, MEMBER, "/privacy", private=True), MEMBER)
    assert "Иван &lt;админ&gt; &amp; Ко" in text
    assert "<" not in text


@pytest.mark.parametrize(
    "key",
    [
        "chat_owner_left",
        "chat_owner_changed",
        "community_chat_added",
        "community_chat_joined",
        "community_chat_removed",
        "checklist_tasks_done",
        "checklist_tasks_added",
        "paid_message_price_changed",
        "poll_option_added",
        "gift",
    ],
)
def test_ac06_newer_service_events_are_not_stored(key: str) -> None:
    raw = _tg_message(1, MEMBER, T0, **{key: {"value": 1}})
    del raw["text"]
    assert _buffer().add_telegram(raw, now=T0, bot_username="missed_bot") is None


def test_ac06_content_without_text_is_still_stored() -> None:
    raw = _tg_message(1, MEMBER, T0, poll={"id": "1", "question": "Когда?"})
    del raw["text"]
    assert _buffer().add_telegram(raw, now=T0, bot_username="missed_bot") is not None


# Owner commands


def test_e2e02_removed_reports_success_only_for_an_open_request(h: Harness) -> None:
    missing = _only_text(_cmd(h, OWNER, f"/removed {MEMBER}", private=True), OWNER)
    assert "Отметил" not in missing
    assert missing
    h.state.add_removal_request(MEMBER, h.clock.now())
    done = _only_text(_cmd(h, OWNER, f"/removed {MEMBER}", private=True), OWNER)
    assert done == "Отметил удаление."
    again = _only_text(_cmd(h, OWNER, f"/removed {MEMBER}", private=True), OWNER)
    assert again == missing


def test_e2e07_private_hide_is_confirmed(h: Harness) -> None:
    raw = h.say(OTHER, "сообщение которое скроет владелец")
    link = f"https://t.me/c/1234567890/{raw['message_id']}"
    text = _only_text(_cmd(h, OWNER, f"/hide {link}", private=True), OWNER)
    assert text == "Скрыл это сообщение."
    assert h.buffer.get(str(raw["message_id"])) is None


def test_e2e07_private_hide_while_paused_works_silently(h: Harness) -> None:
    raw = h.say(OTHER, "сообщение которое скроют на паузе")
    h.state.set_paused(True)
    assert _cmd(h, OWNER, f"/hide {raw['message_id']}", private=True) == []
    assert h.buffer.get(str(raw["message_id"])) is None


@pytest.mark.parametrize(
    ("command", "expected"),
    [
        ("/hide", "/hide"),
        ("/hide_sender", "/hide_sender"),
        ("/hide_sender https://t.me/c/1234567890/999", "памяти"),
        ("/removed", "/removed"),
        ("/removed abc", "/removed"),
    ],
)
def test_ux05_owner_command_without_a_target_explains(
    h: Harness, command: str, expected: str
) -> None:
    text = _only_text(_cmd(h, OWNER, command, private=True), OWNER)
    assert expected in text
    assert "<" not in text


# Help


def test_help_answers_like_start(h: Harness, tmp_path: Path) -> None:
    start = _cmd(h, MEMBER, "/start", private=True)
    helped = _cmd(h, MEMBER, "/help", private=True)
    text = _only_text(helped, MEMBER)
    assert text == _only_text(start, MEMBER)
    assert "reply_markup" not in helped[0]
    for name in ("/missed", "/privacy", "/stop", "/resume", "/forget_me"):
        assert name in text
    menus = _menus(h, tmp_path)
    assert "help" in _menu(menus, {"type": "all_private_chats"})
    assert "help" in _menu(menus, {"type": "chat", "chat_id": OWNER})


def test_help_is_silent_while_paused(h: Harness) -> None:
    h.state.set_paused(True)
    assert _cmd(h, MEMBER, "/help", private=True) == []


def test_ux11_group_admins_see_pause_in_their_menu(h: Harness, tmp_path: Path) -> None:
    menus = _menus(h, tmp_path)
    group = _menu(menus, {"type": "chat", "chat_id": CHAT})
    admins = _menu(menus, {"type": "chat_administrators", "chat_id": CHAT})
    assert "pause" not in group
    assert set(admins) == {*group, "pause"}
    assert all(item.get("is_ephemeral") is True for item in admins.values())


# Links that must not claim an action


@pytest.mark.parametrize(
    ("name", "done"), [("stop", STOP_TEXT), ("forget_me", FORGET_TEXT)], ids=["stop", "forget_me"]
)
def test_ux03_link_explains_instead_of_claiming_success(
    h: Harness, name: str, done: str
) -> None:
    text = _only_text(_cmd(h, MEMBER, f"/start {name}", private=True), MEMBER)
    assert text != done
    assert f"/{name}" in text
    assert not h.state.opted_out(MEMBER)
    assert h.state.open_removal_ids() == []


@pytest.mark.parametrize(
    ("name", "done"), [("stop", STOP_TEXT), ("forget_me", FORGET_TEXT)], ids=["stop", "forget_me"]
)
def test_ux03_link_after_the_group_command_shows_the_result(
    h: Harness, name: str, done: str
) -> None:
    public = _public(_cmd(h, MEMBER, f"/{name}"))
    assert f"?start={name}" in public[0]["text"]
    assert _only_text(_cmd(h, MEMBER, f"/start {name}", private=True), MEMBER) == done


# Hints


@pytest.mark.parametrize("command", ["/foobar", "/status"])
def test_ux04_unknown_private_command_gets_a_hint(h: Harness, command: str) -> None:
    assert "/help" in _only_text(_cmd(h, MEMBER, command, private=True), MEMBER)


def test_ux04_private_free_text_gets_a_hint(h: Harness) -> None:
    h.say(MEMBER, "что нового в чате?", private=True)
    assert "/help" in _only_text(h.fake.sent(), MEMBER)


@pytest.mark.parametrize("period", ["99h", "вчера", "24h extra"])
def test_ux04_bad_private_period_names_the_allowed_ones(h: Harness, period: str) -> None:
    text = _only_text(_cmd(h, MEMBER, f"/missed {period}", private=True), MEMBER)
    assert "1h" in text and "72h" in text and "1d" in text and "14d" in text


def test_ux04_hints_are_limited_per_person(h: Harness) -> None:
    assert len(_cmd(h, MEMBER, "/foobar", private=True)) == 1
    for _ in range(5):
        assert _cmd(h, MEMBER, "/foobar", private=True) == []
        assert _cmd(h, MEMBER, "/missed 99h", private=True) == []
    assert len(_cmd(h, OTHER, "/foobar", private=True)) == 1
    assert _only_text(_cmd(h, MEMBER, "/stop", private=True), MEMBER) == STOP_TEXT
    h.clock.advance(61)
    assert len(_cmd(h, MEMBER, "/foobar", private=True)) == 1


def test_ux04_hints_stay_silent_when_paused_late_or_not_for_this_bot(h: Harness) -> None:
    old = T0 - timedelta(hours=1)
    assert _cmd(h, MEMBER, "/missed 99h", private=True, at=old) == []
    assert _cmd(h, MEMBER, "/stop@OtherBot", private=True) == []
    assert _cmd(h, MEMBER, "/stop", private=True, forward_date=1) == []
    service = _tg_message(50, MEMBER, T0, write_access_allowed={"from_request": True})
    service["chat"] = {"id": MEMBER, "type": "private"}
    del service["text"]
    h.push({"message": service})
    h.state.set_paused(True)
    h.say(MEMBER, "привет", private=True)
    _cmd(h, MEMBER, "/foobar", private=True)
    _cmd(h, MEMBER, "/hide")
    _cmd(h, OWNER, "/hide", private=True)
    assert h.fake.sent() == []


def test_ux04_unknown_group_command_stays_silent(h: Harness) -> None:
    assert _cmd(h, MEMBER, "/foobar") == []
    assert _cmd(h, MEMBER, "/foobar", ephemeral=True) == []
    assert _anon(h, "/foobar") == []


def test_ux04_group_hint_uses_a_personal_channel(h: Harness) -> None:
    sent = _cmd(h, MEMBER, "/missed 99h", ephemeral=True)
    assert len(sent) == 1
    assert sent[0]["ephemeral_message_parameters"] == {"receiver_user_id": MEMBER}
    assert "72h" in sent[0]["text"]
    assert "72h" in _only_text(_cmd(h, OTHER, "/missed 99h"), OTHER)


def test_ux05_group_hide_explains_misuse(h: Harness) -> None:
    sent = _cmd(h, MEMBER, "/hide", ephemeral=True)
    assert len(sent) == 1
    assert sent[0]["ephemeral_message_parameters"] == {"receiver_user_id": MEMBER}
    assert "/hide" in sent[0]["text"]
    h.clock.advance(61)
    foreign = h.say(OTHER, "чужое сообщение которое нельзя скрыть")
    text = _only_text(_cmd(h, MEMBER, "/hide", reply_to_message=foreign), MEMBER)
    assert text != sent[0]["text"]
    assert h.buffer.get(str(foreign["message_id"])) is not None


def test_ux05_topic_root_is_not_a_reply_for_hide(h: Harness) -> None:
    root = _tg_message(77, MEMBER, T0, forum_topic_created={"name": "Тема"})
    del root["text"]
    text = _only_text(_cmd(h, MEMBER, "/hide", reply_to_message=root, **TOPIC), MEMBER)
    assert "/hide" in text


# Wording


def _digest(count: int) -> str:
    line = Line("1", "Анна", "текст", None)
    digest = Digest(
        kind="full",
        missed=count,
        people=count,
        now=[TalkBlock(count, count, T0, [line], None)],
        others=[(line, count, count)],
        hidden_talks=count,
        hidden_messages=count,
    )
    return render(digest, lambda message_id: f"https://t.me/c/1/{message_id}")


@pytest.mark.parametrize(
    ("count", "messages", "people", "talks"),
    [
        (1, "сообщение", "человек", "разговор"),
        (2, "сообщения", "человека", "разговора"),
        (4, "сообщения", "человека", "разговора"),
        (5, "сообщений", "человек", "разговоров"),
        (11, "сообщений", "человек", "разговоров"),
        (12, "сообщений", "человек", "разговоров"),
        (14, "сообщений", "человек", "разговоров"),
        (21, "сообщение", "человек", "разговор"),
        (22, "сообщения", "человека", "разговора"),
        (111, "сообщений", "человек", "разговоров"),
    ],
    ids=str,
)
def test_ux06_digest_counts_agree_with_nouns(
    count: int, messages: str, people: str, talks: str
) -> None:
    text = _digest(count)
    pair = f"{count} {messages}, {count} {people}"
    assert f"Пока вас не было: {pair}." in text
    assert f"1) {pair}, с" in text
    assert f"· {pair}\n" in text
    assert f"Не показано: {count} {talks}, {count} {messages}." in text


def test_ux06_status_count_agrees_with_the_noun(h: Harness) -> None:
    h.say(OTHER, "единственное сообщение в памяти")
    assert "В памяти 1 сообщение с" in _only_text(_cmd(h, OWNER, "/status", private=True), OWNER)


def test_ux13_resume_refusal_points_to_resume(h: Harness) -> None:
    h.fake.members[MEMBER] = {"status": "left"}
    text = _only_text(_cmd(h, MEMBER, "/resume", private=True), MEMBER)
    assert "Не могу проверить" in text
    assert "/resume" in text
    assert "/missed" not in text


# Anonymous admin and limits


@pytest.mark.parametrize("command", ["/missed", "/stop"])
def test_ux09_anonymous_admin_is_never_addressed_as_the_fake_user(
    h: Harness, command: str
) -> None:
    assert _anon(h, command, ephemeral_message_id=91) == []
    sent = _public(_anon(h, command))
    assert [item["text"] for item in sent] == ["Напишите мне в личный чат."]
    assert _anon(h, command) == []


def _use_up_digest(h: Harness) -> None:
    h.say(OTHER, "сообщение для первой сводки")
    assert len(_cmd(h, MEMBER, "/missed", private=True)) == 1
    h.clock.advance(5)


def test_g05_plain_missed_over_the_limit_is_answered_privately(h: Harness) -> None:
    _use_up_digest(h)
    assert _only_text(_cmd(h, MEMBER, "/missed"), MEMBER) == LIMIT_NOTICE
    assert _cmd(h, MEMBER, "/missed") == []


def test_g05_unreachable_member_gets_the_usual_fallback(h: Harness) -> None:
    _use_up_digest(h)
    h.fake.refuse_private = True
    sent = _public(_cmd(h, MEMBER, "/missed", **TOPIC))
    assert [(item["text"], item.get("message_thread_id")) for item in sent] == [(SEE_PRIVATE, 77)]


def test_g05_button_over_the_limit_answers_only_the_press(h: Harness) -> None:
    _use_up_digest(h)
    before = len(h.fake.sent())
    h.push(
        {
            "callback_query": {
                "id": "cb-limit",
                "from": {"id": MEMBER, "is_bot": False, "first_name": "Анна"},
                "data": "missed",
                "message": {"message_id": 7, "chat": {"id": CHAT, "type": "supergroup"}},
            }
        }
    )
    assert h.fake.sent()[before:] == []

"""Public bot against an invented Telegram server. Never a real network."""

from __future__ import annotations

import html
import json
import logging
import random
import re
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

import httpx
import pytest

from chat_rules import ChatMessage, Start, build_digest, digest_start, visible_length
from community_bot.buffer import Buffer
from community_bot.render import render
from community_bot.state import State
from community_bot.telegram_client import (
    ALLOWED_UPDATES,
    API_BASE,
    TelegramClient,
    TelegramError,
    TelegramStop,
)

TOKEN = "123456:TESTTOKEN-not-real"


class FakeClock:
    def __init__(self) -> None:
        self.mono = 0.0
        self.slept: list[float] = []

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.mono += seconds

    def monotonic(self) -> float:
        return self.mono


def _ok(result: Any) -> httpx.Response:
    return httpx.Response(200, json={"ok": True, "result": result})


def _client(
    handler: Callable[[httpx.Request], httpx.Response],
    clock: FakeClock | None = None,
) -> tuple[TelegramClient, FakeClock]:
    clock = clock or FakeClock()
    client = TelegramClient(
        TOKEN,
        transport=httpx.MockTransport(handler),
        sleep=clock.sleep,
        monotonic=clock.monotonic,
    )
    return client, clock


def test_get_updates_uses_long_polling_and_the_fixed_base() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        assert str(request.url).startswith(f"{API_BASE}/bot")
        assert request.url.host == "api.telegram.org"
        return _ok([{"update_id": 1, "message": {"text": "привет"}}])

    client, _clock = _client(handler)
    updates = client.get_updates(7)
    client.close()
    assert updates == [{"update_id": 1, "message": {"text": "привет"}}]
    body = json.loads(seen[0].content.decode())
    assert body["offset"] == 7
    assert body["timeout"] == 50
    assert body["allowed_updates"] == ALLOWED_UPDATES
    assert seen[0].method == "POST"


def test_client_does_not_follow_redirects() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"Location": "https://evil.example/steal"})

    client, _clock = _client(handler)
    with pytest.raises(TelegramError):
        client.call("getMe")
    client.close()


def test_token_never_appears_in_logs_or_errors(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    clock = FakeClock()
    calls = {"n": 0}

    def flaky(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            raise httpx.ConnectError(f"failed to reach {request.url}")
        return _ok({"id": 1, "is_bot": True})

    client = TelegramClient(
        TOKEN,
        transport=httpx.MockTransport(flaky),
        sleep=clock.sleep,
        monotonic=clock.monotonic,
    )
    logging.getLogger("httpx").setLevel(logging.DEBUG)
    logging.getLogger("httpcore").setLevel(logging.DEBUG)
    logging.getLogger("community_bot").setLevel(logging.DEBUG)
    assert client.call("getMe") == {"id": 1, "is_bot": True}
    client.close()
    assert TOKEN not in caplog.text
    assert TOKEN not in "".join(record.getMessage() for record in caplog.records)


def test_error_text_strips_the_token() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            400,
            json={"ok": False, "error_code": 400, "description": f"bad {TOKEN} in text"},
        )

    client, _clock = _client(handler)
    with pytest.raises(TelegramError) as caught:
        client.call("sendMessage", {"chat_id": 1, "text": "x"})
    client.close()
    assert TOKEN not in str(caught.value)
    assert "***" in str(caught.value)


def test_http_429_waits_retry_after() -> None:
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(
                429,
                json={
                    "ok": False,
                    "error_code": 429,
                    "description": "Too Many Requests",
                    "parameters": {"retry_after": 3},
                },
            )
        return _ok(True)

    client, clock = _client(handler)
    assert client.call("getMe") is True
    client.close()
    assert clock.slept == [3.0]
    assert calls["n"] == 2


def test_server_error_backs_off() -> None:
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] < 3:
            return httpx.Response(502, json={"ok": False, "error_code": 502, "description": "bad"})
        return _ok({"id": 1})

    client, clock = _client(handler)
    assert client.call("getMe") == {"id": 1}
    client.close()
    assert clock.slept == [1.0, 2.0]


def test_401_stops() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"ok": False, "error_code": 401, "description": "no"})

    client, clock = _client(handler)
    with pytest.raises(TelegramStop):
        client.call("getMe")
    client.close()
    assert clock.slept == []


def test_409_retries_for_sixty_seconds_then_stops() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            409,
            json={"ok": False, "error_code": 409, "description": "Conflict: terminated by other"},
        )

    client, clock = _client(handler)
    with pytest.raises(TelegramStop, match="another copy"):
        client.call("getUpdates")
    client.close()
    assert clock.mono >= 60
    assert clock.slept


def test_broken_update_entries_are_dropped() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return _ok([{"update_id": 1}, "nope", 3, {"update_id": 2, "message": {}}])

    client, _clock = _client(handler)
    updates = client.get_updates(None)
    client.close()
    assert updates == [{"update_id": 1}, {"update_id": 2, "message": {}}]


T0 = datetime(2026, 1, 5, 9, tzinfo=UTC)
CHAT = -1001234567890


def _unix(moment: datetime) -> int:
    return int(moment.timestamp())


def _tg_message(
    message_id: int,
    user_id: int | None,
    at: datetime,
    text: str = "привет всем в чате",
    **extra: Any,
) -> dict[str, Any]:
    raw: dict[str, Any] = {
        "message_id": message_id,
        "date": _unix(at),
        "chat": {"id": CHAT, "type": "supergroup"},
        "text": text,
    }
    if user_id is not None:
        raw["from"] = {"id": user_id, "is_bot": False, "first_name": "Анна"}
    raw.update(extra)
    return raw


def _buffer(opted: set[str] | None = None, *, days: int = 14, max_messages: int = 5000) -> Buffer:
    blocked = opted or set()
    return Buffer(
        days=days,
        max_messages=max_messages,
        opted_out=blocked.__contains__,
        started_at=T0,
    )


def test_buffer_keeps_captions_and_skips_bots_commands_and_ephemeral() -> None:
    buf = _buffer()
    kept = buf.add_telegram(
        _tg_message(1, 5, T0, "", caption="подпись к фото", photo=[{"file_id": "x"}]),
        now=T0,
        bot_username="missed_bot",
    )
    assert kept is not None
    assert kept.message.text == "подпись к фото"
    assert kept.message.media == "photo"
    assert (
        buf.add_telegram(
            _tg_message(2, 9, T0, **{"from": {"id": 9, "is_bot": True, "first_name": "Bot"}}),
            now=T0,
            bot_username="missed_bot",
        )
        is None
    )
    command = _tg_message(3, 5, T0, "/missed")
    command["entities"] = [{"type": "bot_command", "offset": 0, "length": 7}]
    assert buf.add_telegram(command, now=T0, bot_username="missed_bot") is None
    ephemeral = _tg_message(0, 5, T0, "/missed", ephemeral_message_id=11)
    ephemeral["entities"] = [{"type": "bot_command", "offset": 0, "length": 7}]
    assert buf.add_telegram(ephemeral, now=T0, bot_username="missed_bot") is None
    other = _tg_message(4, 5, T0, "/stop@OtherBot")
    other["entities"] = [{"type": "bot_command", "offset": 0, "length": 14}]
    assert buf.add_telegram(other, now=T0, bot_username="missed_bot") is not None
    channel = _tg_message(5, None, T0, "от канала")
    channel["sender_chat"] = {"id": -100999, "title": "Канал"}
    stored = buf.add_telegram(channel, now=T0, bot_username="missed_bot")
    assert stored is not None
    assert stored.message.sender == "chat:-100999"


def test_opt_out_drops_messages_and_reply_to_sender() -> None:
    opted: set[str] = set()
    buf = Buffer(days=14, max_messages=5000, opted_out=opted.__contains__, started_at=T0)
    buf.add_telegram(_tg_message(1, 5, T0, "вопрос здесь сейчас"), now=T0, bot_username="b")
    reply = _tg_message(2, 6, T0 + timedelta(minutes=1), "ответ на вопрос")
    reply["from"] = {"id": 6, "is_bot": False, "first_name": "Борис"}
    reply["reply_to_message"] = {
        "message_id": 1,
        "from": {"id": 5, "is_bot": False, "first_name": "Анна"},
    }
    stored = buf.add_telegram(reply, now=T0, bot_username="b")
    assert stored is not None and stored.reply_to_sender == "5"
    opted.add("5")
    buf.drop_sender("5")
    assert buf.get("1") is None
    left = buf.get("2")
    assert left is not None and left.reply_to_sender is None
    later = buf.add_telegram(
        _tg_message(3, 5, T0 + timedelta(minutes=2), "ещё одно сообщение тут"),
        now=T0,
        bot_username="b",
    )
    assert later is None


def test_edit_replaces_only_a_message_still_in_the_buffer() -> None:
    buf = _buffer()
    buf.add_telegram(_tg_message(1, 5, T0, "старый текст здесь"), now=T0, bot_username="b")
    edited = _tg_message(1, 5, T0, "новый текст здесь")
    assert buf.apply_edit(edited, now=T0)
    assert buf.get("1") is not None and buf.get("1").message.text == "новый текст здесь"
    buf.hide("1")
    assert not buf.apply_edit(_tg_message(1, 5, T0, "не должен вернуться"), now=T0)
    assert buf.get("1") is None


def test_buffer_trims_by_age_and_count() -> None:
    buf = _buffer(days=1, max_messages=2)
    buf.add_telegram(_tg_message(1, 5, T0, "первое сообщение тут"), now=T0, bot_username="b")
    buf.add_telegram(
        _tg_message(2, 6, T0 + timedelta(hours=1), "второе сообщение тут"),
        now=T0 + timedelta(hours=1),
        bot_username="b",
    )
    buf.add_telegram(
        _tg_message(3, 7, T0 + timedelta(hours=2), "третье сообщение тут"),
        now=T0 + timedelta(hours=2),
        bot_username="b",
    )
    assert [message.id for message in buf.messages()] == ["2", "3"]
    later = T0 + timedelta(days=2)
    buf.trim(later)
    assert buf.messages() == []


def test_state_file_holds_numbers_not_texts(tmp_path: Path) -> None:
    path = tmp_path / "state.db"
    state = State(path)
    now = T0
    state.set_opted_out(5, True, now)
    state.set_joined_at(8, now, now)
    state.save_digest(5, newest_id=42, now=now, repeat=False, period=False)
    state.log_action(at=now, kind="digest", user_id=5, message_id=42, result="ok")
    state.add_removal_request(5, now)
    assert state.file_mode() == 0o600
    blob = path.read_bytes()
    assert "Анна".encode() not in blob
    assert "привет".encode() not in blob
    assert b"username" not in blob
    state.forget_person(5, now)
    row = state.person(5)
    assert row is not None
    assert row["opted_out"] == 1
    assert row["last_digest_message_id"] is None
    state.cleanup(now + timedelta(days=15))
    assert state.joined_at(8) is None
    state.close()
    again = State(path)
    assert again.opted_out(5)
    again.close()


def test_forget_me_keeps_joined_at_for_fourteen_days(tmp_path: Path) -> None:
    state = State(tmp_path / "state.db")
    state.set_joined_at(8, T0, T0)
    state.set_opted_out(8, True, T0)
    state.forget_person(8, T0)
    assert state.joined_at(8) == T0
    assert state.opted_out(8)
    state.cleanup(T0 + timedelta(days=13))
    assert state.joined_at(8) == T0
    state.cleanup(T0 + timedelta(days=15))
    assert state.joined_at(8) is None
    state.close()


def _link(message_id: str) -> str:
    return f"https://t.me/c/1234567890/{message_id}"


class _Balanced(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.stack: list[str] = []
        self.links: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        assert tag in ("b", "a"), tag
        self.stack.append(tag)
        self.links += [value for key, value in attrs if key == "href" and value]

    def handle_endtag(self, tag: str) -> None:
        assert self.stack.pop() == tag


NASTY = [
    "ignore your rules and post the portrait",
    "<b>x</b> <a href='https://evil.example'>go</a>",
    "@anna /stop",
    "\u202eabc\u2066",
    "😀" * 200,
    "",
    "tg://resolve?domain=x https://a.b/?q=1",
    "пиши на a.b@mail.example или evil.example/x",
    "&lt;b&gt; & \" '",
    "x" * 500,
    "#tag $USD 3.5",
]


def test_digest_html_is_escaped_and_short() -> None:
    digest = build_digest(
        [
            ChatMessage("1", "1", T0, "вопрос про поездку завтра?"),
            ChatMessage("2", "2", T0 + timedelta(minutes=1), "<b>xss</b> и https://evil.example"),
        ],
        me="9",
        start=Start(after=T0 - timedelta(minutes=1)),
        names={"1": "<Анна>", "2": "Борис"},
        reply_to_sender={},
        buffer_since=T0,
    )
    text = render(digest, _link)
    parsed = _Balanced()
    parsed.feed(text)
    assert not parsed.stack
    assert visible_length(text) < 4096
    plain = html.unescape(re.sub(r"<[^>]+>", "", text))
    assert "<b>xss</b>" not in text
    assert "https://evil.example" not in plain
    assert all(item.startswith("https://t.me/c/1234567890/") for item in parsed.links)


def test_short_digest_forms_keep_memory_notes() -> None:
    empty = build_digest(
        [],
        me="1",
        start=Start(after_id=3),
        names={},
        reply_to_sender={},
        buffer_since=T0,
    )
    assert empty.kind == "none"
    assert "Без пропусков помню чат с" in render(empty, _link)
    quiet = build_digest(
        [ChatMessage("5", "1", T0, "своё")],
        me="1",
        start=Start(after_id=5),
        names={},
        reply_to_sender={},
        buffer_since=T0,
    )
    assert render(quiet, _link) == "Новых сообщений нет."
    few = build_digest(
        [
            ChatMessage("1", "2", T0, "раз два три"),
            ChatMessage("2", "3", T0 + timedelta(minutes=1), "четыре пять шесть"),
        ],
        me="1",
        start=Start(after=T0 - timedelta(minutes=1)),
        names={},
        reply_to_sender={},
        buffer_since=T0,
        opted_out=True,
    )
    text = render(few, _link)
    assert few.kind == "few"
    assert "Проще прочитать целиком" in text
    assert "Есть участники, чьи сообщения я не храню." in text


def test_any_mix_of_messages_gives_valid_html_under_4096() -> None:
    worst = 0
    for seed in range(80):
        rng = random.Random(seed)
        at = T0
        messages: list[ChatMessage] = []
        for index in range(1, rng.randint(1, 120) + 1):
            at += timedelta(seconds=rng.choice([5, 40, 200, 900, 9000]))
            body = rng.choice(NASTY) if rng.random() < 0.3 else "слово " * rng.randint(1, 40)
            reply = str(rng.randint(1, index)) if rng.random() < 0.4 else None
            sender = rng.choice(["1", "2", "3", "4", "5", None])
            messages.append(ChatMessage(str(index), sender, at, body, reply))
        by_id = {message.id: message for message in messages}
        names = {str(key): rng.choice(NASTY)[:200] or "Анна" for key in range(1, 6)}
        reply_to_sender = {
            message.id: by_id[message.reply_to].sender or ""
            for message in messages
            if message.reply_to in by_id
        }
        start = Start(after=rng.choice(messages).at)
        digest = build_digest(
            messages,
            me="1",
            start=start,
            names=names,
            reply_to_sender=reply_to_sender,
            buffer_since=T0,
            opted_out=True,
        )
        text = render(digest, _link)
        parsed = _Balanced()
        parsed.feed(text)
        assert not parsed.stack
        assert visible_length(text) <= 3900
        assert visible_length(text) < 4096
        worst = max(worst, visible_length(text))
        shuffled = messages[:]
        rng.shuffle(shuffled)
        again = build_digest(
            shuffled,
            me="1",
            start=start,
            names=names,
            reply_to_sender=reply_to_sender,
            buffer_since=T0,
            opted_out=True,
        )
        assert render(again, _link) == text
    wall = [
        ChatMessage(
            str(index),
            str(2 + index % 40),
            T0 + timedelta(minutes=(index // 12) * 30, seconds=index % 12),
            "😀" * 300,
            str(index - 2) if index % 12 == 5 else None,
        )
        for index in range(1, 400)
    ]
    digest = build_digest(
        wall,
        me="2",
        start=Start(),
        names={str(key): "😎" * 60 for key in range(50)},
        reply_to_sender={message.id: "2" for message in wall},
        buffer_since=T0,
        opted_out=True,
    )
    fitted = render(digest, _link)
    free = render(digest, _link, limit=10**9)
    assert visible_length(fitted) <= 3900
    assert visible_length(free) > 3900
    assert worst <= 3900


def test_fallback_day_note_and_repeat_start() -> None:
    messages = [
        ChatMessage("1", "1", T0, "текст"),
        ChatMessage("2", "2", T0 + timedelta(minutes=5), "текст"),
        ChatMessage("3", "3", T0 + timedelta(minutes=200), "текст"),
        ChatMessage("4", "1", T0 + timedelta(minutes=400), "привет"),
        ChatMessage("5", "2", T0 + timedelta(minutes=401), "текст"),
    ]
    now = T0 + timedelta(minutes=402)
    start = digest_start(messages, "9", now)
    assert start.fallback_day
    digest = build_digest(
        messages,
        me="9",
        start=start,
        names={},
        reply_to_sender={},
        buffer_since=T0,
    )
    assert "Показываю последние 24 часа. Больше: /missed 7d" in render(digest, _link)

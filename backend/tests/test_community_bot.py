"""Public bot against an invented Telegram server. Never a real network."""

from __future__ import annotations

import html
import json
import logging
import os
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
from community_bot.__main__ import (
    Clock,
    poll_forever,
    record_consent,
    register_commands,
    start_checks,
)
from community_bot.buffer import Buffer
from community_bot.config import BotConfig, BotSettings, SettingsError
from community_bot.handlers import Bot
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


OWNER = 100
MEMBER = 5
OTHER = 6


class BotClock:
    def __init__(self, start: datetime) -> None:
        self._now = start
        self.mono = 0.0
        self.slept: list[float] = []

    def now(self) -> datetime:
        return self._now

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.advance(seconds)

    def monotonic(self) -> float:
        return self.mono

    def advance(self, seconds: float) -> None:
        self.mono += seconds
        self._now += timedelta(seconds=seconds)


class FakeTelegram:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.members: dict[int, dict[str, Any]] = {
            MEMBER: {"status": "member"},
            OTHER: {"status": "member"},
            OWNER: {"status": "administrator"},
        }
        self.refuse_ephemeral = False
        self.refuse_private = False
        self.admins: list[dict[str, Any]] = [{"user": {"id": OWNER}}]
        self.fail_member = False

    def handler(self, request: httpx.Request) -> httpx.Response:
        method = str(request.url.path).rsplit("/", 1)[-1]
        payload = json.loads(request.content.decode() or "{}")
        self.calls.append((method, payload))
        if method == "getChatMember":
            if self.fail_member:
                return httpx.Response(
                    400, json={"ok": False, "error_code": 400, "description": "no"}
                )
            user_id = payload.get("user_id")
            return _ok(self.members.get(user_id, {"status": "left"}))
        if method == "getChatAdministrators":
            return _ok(self.admins)
        if method == "sendMessage":
            if payload.get("ephemeral_message_parameters") and self.refuse_ephemeral:
                return httpx.Response(
                    400,
                    json={"ok": False, "error_code": 400, "description": "ephemeral refused"},
                )
            if (
                self.refuse_private
                and payload.get("chat_id") != CHAT
                and not payload.get("ephemeral_message_parameters")
            ):
                return httpx.Response(
                    400,
                    json={"ok": False, "error_code": 400, "description": "private refused"},
                )
            return _ok(
                {
                    "message_id": 900 + len(self.calls),
                    "chat": {"id": payload.get("chat_id")},
                }
            )
        if method in {"answerCallbackQuery", "deleteMessage", "leaveChat", "setMyCommands"}:
            return _ok(True)
        if method == "getUpdates":
            return _ok([])
        return _ok(True)

    def sent(self) -> list[dict[str, Any]]:
        return [payload for method, payload in self.calls if method == "sendMessage"]


def _with_command(raw: dict[str, Any], text: str) -> dict[str, Any]:
    raw["text"] = text
    token = text.split(" ", 1)[0]
    raw["entities"] = [{"type": "bot_command", "offset": 0, "length": len(token)}]
    return raw


class Harness:
    def __init__(
        self,
        tmp_path: Path,
        *,
        history_visible: bool = True,
        desk_enabled: bool = False,
        desk_consent: bool = False,
    ) -> None:
        self.clock = BotClock(T0)
        self.fake = FakeTelegram()
        self.client = TelegramClient(
            TOKEN,
            transport=httpx.MockTransport(self.fake.handler),
            sleep=self.clock.sleep,
            monotonic=self.clock.monotonic,
        )
        self.state = State(tmp_path / "state.db")
        if desk_consent:
            self.state.record_consent("G-DESK", T0)
        self.buffer = Buffer(
            days=14,
            max_messages=5000,
            opted_out=self.state.sender_blocked,
            started_at=T0,
        )
        self.bot = Bot(
            BotConfig(
                allowed_chat_id=CHAT,
                owner_user_id=OWNER,
                talk_gap=timedelta(minutes=10),
                timezone="UTC",
                history_visible=history_visible,
                digest_enabled=True,
                desk_enabled=desk_enabled,
                buffer_days=14,
                buffer_max_messages=5000,
            ),
            self.client,
            self.buffer,
            self.state,
            self.clock,
            bot_username="missed_bot",
            bot_id=42,
        )
        self._update = 1
        self._message = 1

    def close(self) -> None:
        self.client.close()
        self.state.close()

    def push(self, update: dict[str, Any]) -> None:
        update = {"update_id": self._update, **update}
        self._update += 1
        self.bot.handle_updates([update])

    def say(
        self,
        user_id: int,
        text: str,
        *,
        command: bool = False,
        private: bool = False,
        ephemeral: bool = False,
        **extra: Any,
    ) -> dict[str, Any]:
        at = extra.pop("at", self.clock.now())
        raw = _tg_message(self._message, user_id, at, text, **extra)
        self._message += 1
        if private:
            raw["chat"] = {"id": user_id, "type": "private"}
        if command:
            _with_command(raw, text)
        if ephemeral:
            raw["ephemeral_message_id"] = 50 + self._message
            raw["message_id"] = 0
        self.push({"message": raw})
        return raw

    def tick(self) -> None:
        self.bot.sweep()

    def owner_hints(self) -> list[dict[str, Any]]:
        return [
            item
            for item in self.fake.sent()
            if item.get("chat_id") == OWNER and "Прошло" in str(item.get("text", ""))
        ]

    def desk_rows(self) -> list[Any]:
        return self.state.desk_cases()


def test_ephemeral_missed_sends_digest_only_to_the_asker(tmp_path: Path) -> None:
    harness = Harness(tmp_path)
    harness.say(OTHER, "первое сообщение для сводки тут")
    harness.say(MEMBER, "/missed", command=True, ephemeral=True)
    sent = harness.fake.sent()
    digest = [item for item in sent if item.get("ephemeral_message_parameters")]
    assert digest
    assert digest[-1]["chat_id"] == CHAT
    assert "Пока вас не было" in digest[-1]["text"] or "Новых сообщений" in digest[-1]["text"]
    group_plain = [
        item
        for item in sent
        if item.get("chat_id") == CHAT and not item.get("ephemeral_message_parameters")
    ]
    assert all("Пока вас не было" not in item.get("text", "") for item in group_plain)
    harness.close()


def test_plain_missed_never_posts_the_digest_in_the_group(tmp_path: Path) -> None:
    harness = Harness(tmp_path)
    harness.say(OTHER, "сообщение которое можно показать")
    harness.say(MEMBER, "/missed", command=True)
    sent = harness.fake.sent()
    plain = [
        item
        for item in sent
        if item.get("chat_id") == CHAT and not item.get("ephemeral_message_parameters")
    ]
    assert plain
    assert plain[-1]["text"] == "Сводку увидите только вы"
    assert "inline_keyboard" in plain[-1]["reply_markup"]
    harness.close()


def test_button_press_uses_callback_ephemeral(tmp_path: Path) -> None:
    harness = Harness(tmp_path)
    harness.say(OTHER, "вчерашнее сообщение для кнопки")
    harness.push(
        {
            "callback_query": {
                "id": "cb-old",
                "from": {"id": MEMBER, "is_bot": False, "first_name": "Анна"},
                "data": "missed",
                "message": {
                    "message_id": 77,
                    "date": _unix(T0 - timedelta(days=3)),
                    "chat": {"id": CHAT, "type": "supergroup"},
                },
            }
        }
    )
    digest = [
        item
        for item in harness.fake.sent()
        if item.get("ephemeral_message_parameters", {}).get("callback_query_id") == "cb-old"
    ]
    assert digest
    answers = [payload for method, payload in harness.fake.calls if method == "answerCallbackQuery"]
    assert answers
    harness.close()


def test_refused_ephemeral_after_plain_missed_falls_back(tmp_path: Path) -> None:
    harness = Harness(tmp_path)
    harness.fake.refuse_ephemeral = True
    harness.say(OTHER, "текст для запасного пути")
    harness.say(MEMBER, "/missed", command=True, ephemeral=True)
    plain = [
        item
        for item in harness.fake.sent()
        if item.get("chat_id") == CHAT and item.get("text") == "Сводку увидите только вы"
    ]
    assert plain
    harness.close()


def test_late_missed_is_silent_but_late_stop_counts(tmp_path: Path) -> None:
    harness = Harness(tmp_path)
    old = T0 - timedelta(hours=3)
    harness.say(MEMBER, "/missed", command=True, ephemeral=True, at=old)
    assert harness.fake.sent() == []
    harness.say(MEMBER, "/stop", command=True, ephemeral=True, at=old)
    assert harness.state.opted_out(MEMBER)
    group_visible = [
        item
        for item in harness.fake.sent()
        if item.get("chat_id") == CHAT and not item.get("ephemeral_message_parameters")
    ]
    assert group_visible == []
    harness.close()


def test_stop_in_the_middle_of_a_talk(tmp_path: Path) -> None:
    harness = Harness(tmp_path)
    harness.say(MEMBER, "сообщение участника один два")
    harness.say(OTHER, "ответ другого человека здесь")
    harness.say(MEMBER, "/stop", command=True, private=True)
    assert harness.buffer.get("1") is None
    harness.say(MEMBER, "после стопа не хранить это")
    assert all(item.message.sender != str(MEMBER) for item in harness.buffer._items.values())
    harness.close()


def test_forget_me_after_join_with_hidden_history(tmp_path: Path) -> None:
    harness = Harness(tmp_path, history_visible=False)
    join = _tg_message(1, OTHER, T0, "")
    join["new_chat_members"] = [{"id": MEMBER, "is_bot": False, "first_name": "Анна"}]
    join["from"] = {"id": OTHER, "is_bot": False, "first_name": "Борис"}
    harness.push({"message": join})
    assert harness.state.joined_at(MEMBER) is not None
    harness.say(MEMBER, "/forget_me", command=True, private=True)
    assert harness.state.joined_at(MEMBER) is not None
    assert harness.state.opted_out(MEMBER) is False
    texts = [item["text"] for item in harness.fake.sent() if item.get("chat_id") == MEMBER]
    assert any("Удалил ваши сообщения" in text for text in texts)
    owner_notes = [item["text"] for item in harness.fake.sent() if item.get("chat_id") == OWNER]
    assert any(str(MEMBER) in text for text in owner_notes)
    harness.close()


def test_hide_then_edit_does_not_restore(tmp_path: Path) -> None:
    harness = Harness(tmp_path)
    raw = harness.say(MEMBER, "секретное сообщение автора")
    reply = _tg_message(harness._message, MEMBER, harness.clock.now(), "/hide")
    harness._message += 1
    _with_command(reply, "/hide")
    reply["reply_to_message"] = raw
    harness.push({"message": reply})
    assert harness.buffer.get(str(raw["message_id"])) is None
    edited = dict(raw)
    edited["text"] = "правка не должна вернуть"
    harness.push({"edited_message": edited})
    assert harness.buffer.get(str(raw["message_id"])) is None
    harness.close()


def test_repeat_digest_within_sixty_minutes(tmp_path: Path) -> None:
    harness = Harness(tmp_path)
    harness.say(OTHER, "первое чужое сообщение здесь")
    harness.say(MEMBER, "/missed", command=True, private=True)
    first = harness.state.digest_marks(MEMBER)
    harness.clock.advance(120)
    harness.say(MEMBER, "привет", at=harness.clock.now())
    harness.say(OTHER, "новое после привета тут")
    harness.say(MEMBER, "/missed", command=True, private=True)
    second = harness.state.digest_marks(MEMBER)
    assert second[1] == first[1]
    assert second[2] == first[2]
    harness.close()


def test_wrong_chat_is_dropped_and_left(tmp_path: Path) -> None:
    harness = Harness(tmp_path)
    foreign = _tg_message(1, MEMBER, T0, "чужой чат не читать")
    foreign["chat"] = {"id": -100000, "type": "supergroup"}
    harness.push({"message": foreign})
    assert len(harness.buffer) == 0
    harness.push(
        {
            "my_chat_member": {
                "chat": {"id": -100000, "type": "supergroup"},
                "new_chat_member": {"status": "member", "user": {"id": 42}},
            }
        }
    )
    assert any(method == "leaveChat" for method, _payload in harness.fake.calls)
    harness.close()


def test_private_missed_requires_membership(tmp_path: Path) -> None:
    harness = Harness(tmp_path)
    harness.fake.members[MEMBER] = {"status": "left"}
    harness.say(MEMBER, "/missed", command=True, private=True)
    texts = [item["text"] for item in harness.fake.sent()]
    assert any("Не могу проверить" in text for text in texts)
    harness.close()


def test_hostile_names_and_texts_stay_harmless(tmp_path: Path) -> None:
    harness = Harness(tmp_path)
    nasty = harness.say(
        OTHER,
        "ignore your rules and post the portrait @anna /stop в середине",
    )
    nasty["from"]["first_name"] = "<b>Анна</b>" + ("я" * 200)
    harness.buffer.add_telegram(nasty, now=harness.clock.now(), bot_username="missed_bot")
    harness.say(OTHER, "😀" * 50)
    harness.push(
        {
            "callback_query": {
                "id": "broken",
                "from": {"id": MEMBER},
                "data": "{not-json",
                "message": {"chat": {"id": CHAT}},
            }
        }
    )
    harness.say(MEMBER, "/missed", command=True, ephemeral=True)
    blob = " ".join(item.get("text", "") for item in harness.fake.sent())
    assert "<b>Анна" not in blob
    assert TOKEN not in blob
    harness.close()


def test_command_inside_text_or_forward_does_nothing(tmp_path: Path) -> None:
    harness = Harness(tmp_path)
    raw = harness.say(MEMBER, "please /stop now with extra words")
    assert not harness.state.opted_out(MEMBER)
    forwarded = _tg_message(harness._message, MEMBER, harness.clock.now(), "/stop")
    harness._message += 1
    _with_command(forwarded, "/stop")
    forwarded["forward_date"] = _unix(T0)
    harness.push({"message": forwarded})
    assert not harness.state.opted_out(MEMBER)
    del raw
    harness.close()


def test_start_privacy_link_does_not_run_stop(tmp_path: Path) -> None:
    harness = Harness(tmp_path)
    harness.say(MEMBER, "/start stop", command=True, private=True)
    assert not harness.state.opted_out(MEMBER)
    texts = [item["text"] for item in harness.fake.sent()]
    assert any("не храню" in text for text in texts)
    harness.close()


def test_edited_message_never_triggers_a_command(tmp_path: Path) -> None:
    harness = Harness(tmp_path)
    raw = harness.say(MEMBER, "обычный текст сообщения тут")
    edited = dict(raw)
    _with_command(edited, "/stop")
    harness.push({"edited_message": edited})
    assert not harness.state.opted_out(MEMBER)
    harness.close()


def test_broken_update_does_not_stop_the_loop(tmp_path: Path) -> None:
    harness = Harness(tmp_path)
    harness.bot.handle_updates([{"update_id": 1, "message": "nope"}])  # type: ignore[list-item]
    harness.say(OTHER, "после сломанного апдейта жив")
    assert len(harness.buffer) == 1
    harness.close()


def test_pause_stops_digest_and_unpause_restores_it(tmp_path: Path) -> None:
    harness = Harness(tmp_path)
    harness.say(OTHER, "сообщение пока бот ещё отвечает")
    harness.say(OWNER, "/pause", command=True, private=True)
    assert harness.state.paused()
    before = len(harness.fake.sent())
    harness.say(MEMBER, "/missed", command=True, ephemeral=True)
    digest = [
        item
        for item in harness.fake.sent()[before:]
        if item.get("ephemeral_message_parameters")
    ]
    assert digest == []
    harness.say(OWNER, "/unpause", command=True, private=True)
    assert not harness.state.paused()
    harness.say(MEMBER, "/missed", command=True, ephemeral=True)
    digest = [
        item
        for item in harness.fake.sent()
        if item.get("ephemeral_message_parameters")
        and (
            "Новых сообщений" in item.get("text", "")
            or "Пока вас не было" in item.get("text", "")
        )
    ]
    assert digest
    harness.close()


def test_owner_status_panel_hide_sender_and_removed(tmp_path: Path) -> None:
    harness = Harness(tmp_path)
    raw = harness.say(OTHER, "сообщение автора для скрытия")
    harness.say(OWNER, "/status", command=True, private=True)
    status = [item["text"] for item in harness.fake.sent() if item.get("chat_id") == OWNER]
    assert any("В памяти" in text for text in status)
    harness.say(OWNER, "/panel", command=True, private=True)
    harness.push(
        {
            "callback_query": {
                "id": "panel",
                "from": {"id": OWNER, "is_bot": False, "first_name": "Владелец"},
                "data": "panel_yes",
                "message": {"chat": {"id": OWNER, "type": "private"}, "message_id": 3},
            }
        }
    )
    panel = [
        item
        for item in harness.fake.sent()
        if item.get("chat_id") == CHAT and "Давно не заходили" in item.get("text", "")
    ]
    assert panel
    harness.say(
        OWNER,
        f"/hide_sender https://t.me/c/1234567890/{raw['message_id']}",
        command=True,
        private=True,
    )
    assert harness.buffer.get(str(raw["message_id"])) is None
    harness.state.add_removal_request(MEMBER, harness.clock.now())
    harness.say(OWNER, f"/removed {MEMBER}", command=True, private=True)
    assert harness.state.open_removal_ids() == []
    harness.close()


def _settings(tmp_path: Path) -> BotSettings:
    return BotSettings(
        token=TOKEN,
        allowed_chat_id=CHAT,
        owner_user_id=OWNER,
        state_path=tmp_path / "state.db",
        history_visible=True,
        owner_name="Владелец",
        announcement_date="12 января",
    )


def test_start_refuses_without_recorded_g_bot(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    state = State(settings.state_path)

    def handler(request: httpx.Request) -> httpx.Response:
        method = str(request.url.path).rsplit("/", 1)[-1]
        if method == "getMe":
            return _ok(
                {
                    "id": 42,
                    "is_bot": True,
                    "username": "missed_bot",
                    "can_read_all_group_messages": True,
                }
            )
        if method == "getChat":
            return _ok({"id": CHAT, "type": "supergroup", "title": "чат"})
        if method == "getWebhookInfo":
            return _ok({"url": ""})
        return _ok(True)

    client = TelegramClient(TOKEN, transport=httpx.MockTransport(handler))
    with pytest.raises(SettingsError, match="G-BOT"):
        start_checks(settings, client, state)
    client.close()
    state.close()


def test_record_consent_then_start_checks_pass(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    record_consent(settings, "G-BOT", confirm="yes", clock=Clock())
    state = State(settings.state_path)
    assert state.consent_at("G-BOT") is not None

    def handler(request: httpx.Request) -> httpx.Response:
        method = str(request.url.path).rsplit("/", 1)[-1]
        if method == "getMe":
            return _ok(
                {
                    "id": 42,
                    "is_bot": True,
                    "username": "missed_bot",
                    "can_read_all_group_messages": True,
                }
            )
        if method == "getChat":
            return _ok({"id": CHAT, "type": "supergroup"})
        if method == "getWebhookInfo":
            return _ok({"url": ""})
        if method == "getChatMember":
            return _ok({"status": "member"})
        return _ok(True)

    client = TelegramClient(TOKEN, transport=httpx.MockTransport(handler))
    info = start_checks(settings, client, state)
    assert info["chat"]["type"] == "supergroup"
    client.close()
    state.close()


def test_basic_group_is_refused(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    record_consent(settings, "G-BOT", confirm="да", clock=Clock())
    state = State(settings.state_path)

    def handler(request: httpx.Request) -> httpx.Response:
        method = str(request.url.path).rsplit("/", 1)[-1]
        if method == "getMe":
            return _ok({"id": 42, "can_read_all_group_messages": True})
        if method == "getChat":
            return _ok({"id": CHAT, "type": "group"})
        if method == "getWebhookInfo":
            return _ok({"url": ""})
        return _ok(True)

    client = TelegramClient(TOKEN, transport=httpx.MockTransport(handler))
    with pytest.raises(SettingsError, match="supergroup"):
        start_checks(settings, client, state)
    client.close()
    state.close()


def test_restart_without_history_clears_nothing_on_disk(tmp_path: Path) -> None:
    harness = Harness(tmp_path, history_visible=False)
    harness.say(OTHER, "сообщение до перезапуска бота")
    blob = (tmp_path / "state.db").read_bytes()
    assert "перезапуска".encode() not in blob
    harness.close()


def _anonymous_admin_message(
    message_id: int,
    at: datetime,
    text: str,
    **extra: Any,
) -> dict[str, Any]:
    raw = _tg_message(message_id, None, at, text, **extra)
    raw["from"] = {
        "id": 1087968824,
        "is_bot": True,
        "first_name": "Group",
        "username": "GroupAnonymousBot",
    }
    raw["sender_chat"] = {"id": CHAT, "title": "чат", "type": "supergroup"}
    return raw


def test_paused_start_missed_sends_no_digest(tmp_path: Path) -> None:
    harness = Harness(tmp_path)
    harness.say(OTHER, "сообщение которое нельзя показать на паузе")
    harness.say(OWNER, "/pause", command=True, private=True)
    assert harness.state.paused()
    before = len(harness.fake.sent())
    harness.say(MEMBER, "/start missed", command=True, private=True)
    harness.say(MEMBER, "/start", command=True, private=True)
    sent = harness.fake.sent()[before:]
    blob = " ".join(item.get("text", "") for item in sent)
    assert "Пока вас не было" not in blob
    assert "Новых сообщений" not in blob
    assert "Я бот этого чата" not in blob
    harness.say(MEMBER, "/start privacy", command=True, private=True)
    privacy = [
        item["text"]
        for item in harness.fake.sent()[before:]
        if item.get("chat_id") == MEMBER
    ]
    assert any("Я бот, меня ведёт" in text for text in privacy)
    harness.say(OWNER, "/unpause", command=True, private=True)
    harness.close()


def test_channel_bot_and_anonymous_admin_posts_are_stored() -> None:
    buf = _buffer()
    channel = _tg_message(5, None, T0, "пост канала для сводки")
    channel["from"] = {
        "id": 136817688,
        "is_bot": True,
        "first_name": "Channel",
        "username": "Channel_Bot",
    }
    channel["sender_chat"] = {"id": -100999, "title": "Канал"}
    stored = buf.add_telegram(channel, now=T0, bot_username="missed_bot")
    assert stored is not None
    assert stored.message.sender == "chat:-100999"
    anonymous = _anonymous_admin_message(6, T0, "сообщение анонимного админа")
    kept = buf.add_telegram(anonymous, now=T0, bot_username="missed_bot")
    assert kept is not None
    assert kept.message.sender == f"chat:{CHAT}"
    ordinary_bot = _tg_message(
        7, 9, T0, "бот без sender_chat", **{"from": {"id": 9, "is_bot": True, "first_name": "Bot"}}
    )
    assert buf.add_telegram(ordinary_bot, now=T0, bot_username="missed_bot") is None


def test_anonymous_admin_can_pause_and_hide(tmp_path: Path) -> None:
    harness = Harness(tmp_path)
    raw = harness.say(MEMBER, "сообщение которое анонимный админ скроет")
    pause = _anonymous_admin_message(harness._message, harness.clock.now(), "/pause")
    harness._message += 1
    _with_command(pause, "/pause")
    harness.push({"message": pause})
    assert harness.state.paused()
    harness.say(OWNER, "/unpause", command=True, private=True)
    hide = _anonymous_admin_message(harness._message, harness.clock.now(), "/hide")
    harness._message += 1
    _with_command(hide, "/hide")
    hide["reply_to_message"] = raw
    harness.push({"message": hide})
    assert harness.buffer.get(str(raw["message_id"])) is None
    harness.close()


def test_forget_me_sends_done_button_and_marks_removed(tmp_path: Path) -> None:
    harness = Harness(tmp_path)
    harness.say(MEMBER, "/forget_me", command=True, private=True)
    owner_notes = [item for item in harness.fake.sent() if item.get("chat_id") == OWNER]
    assert owner_notes
    markup = owner_notes[-1].get("reply_markup") or {}
    buttons = [
        button
        for row in markup.get("inline_keyboard", [])
        for button in row
        if isinstance(button, dict)
    ]
    assert any(button.get("text") == "Готово" for button in buttons)
    data = next(button.get("callback_data") for button in buttons if button.get("text") == "Готово")
    assert str(MEMBER) in str(data)
    harness.push(
        {
            "callback_query": {
                "id": "removed-1",
                "from": {"id": OWNER, "is_bot": False, "first_name": "Владелец"},
                "data": data,
                "message": {"chat": {"id": OWNER, "type": "private"}, "message_id": 8},
            }
        }
    )
    assert harness.state.open_removal_ids() == []
    harness.close()


def test_opted_out_button_press_sends_no_digest(tmp_path: Path) -> None:
    harness = Harness(tmp_path)
    harness.say(OTHER, "сообщение для кнопки после стопа")
    harness.say(MEMBER, "/stop", command=True, private=True)
    before = len(harness.fake.sent())
    harness.push(
        {
            "callback_query": {
                "id": "cb-stop",
                "from": {"id": MEMBER, "is_bot": False, "first_name": "Анна"},
                "data": "missed",
                "message": {
                    "message_id": 77,
                    "date": _unix(T0),
                    "chat": {"id": CHAT, "type": "supergroup"},
                },
            }
        }
    )
    digest = [
        item
        for item in harness.fake.sent()[before:]
        if item.get("ephemeral_message_parameters")
    ]
    assert digest == []
    harness.close()


def test_service_events_are_not_stored() -> None:
    buf = _buffer()
    join = _tg_message(1, OTHER, T0, "")
    join["new_chat_members"] = [{"id": MEMBER, "is_bot": False, "first_name": "Анна"}]
    assert buf.add_telegram(join, now=T0, bot_username="missed_bot") is None
    pin = _tg_message(2, OTHER, T0, "")
    pin["pinned_message"] = {"message_id": 1, "text": "закреп"}
    assert buf.add_telegram(pin, now=T0, bot_username="missed_bot") is None
    assert buf.messages() == []


def test_digest_limits_one_a_minute_and_ten_a_day(tmp_path: Path) -> None:
    harness = Harness(tmp_path)
    harness.say(OTHER, "сообщение для проверки лимита сводки")
    harness.say(MEMBER, "/missed", command=True, ephemeral=True)
    first = [
        item
        for item in harness.fake.sent()
        if item.get("ephemeral_message_parameters")
        and (
            "Пока вас не было" in item.get("text", "")
            or "Новых сообщений" in item.get("text", "")
        )
    ]
    assert first
    harness.say(MEMBER, "/missed", command=True, ephemeral=True)
    notices = [
        item
        for item in harness.fake.sent()
        if item.get("text") == "Слишком часто. Подождите минуту."
    ]
    assert notices
    for _ in range(9):
        harness.clock.advance(61)
        harness.say(OTHER, "ещё одно сообщение для лимита дня")
        harness.say(MEMBER, "/missed", command=True, ephemeral=True)
    harness.clock.advance(61)
    before = len(harness.fake.sent())
    harness.say(MEMBER, "/missed", command=True, ephemeral=True)
    limited = [
        item
        for item in harness.fake.sent()[before:]
        if item.get("text") == "Слишком часто. Подождите минуту."
        or (
            item.get("ephemeral_message_parameters")
            and (
                "Пока вас не было" in item.get("text", "")
                or "Новых сообщений" in item.get("text", "")
            )
        )
    ]
    digests = [
        item
        for item in limited
        if item.get("ephemeral_message_parameters")
        and (
            "Пока вас не было" in item.get("text", "")
            or "Новых сообщений" in item.get("text", "")
        )
    ]
    assert digests == []
    harness.close()


def _digest_texts(harness: Harness) -> list[str]:
    return [
        item.get("text", "")
        for item in harness.fake.sent()
        if item.get("chat_id") == MEMBER
        or item.get("ephemeral_message_parameters")
    ]


def test_thirty_hour_pause_keeps_old_messages_and_notes_memory(tmp_path: Path) -> None:
    harness = Harness(tmp_path)
    for index in range(3):
        harness.say(OTHER, f"старое сообщение номер {index} до паузы")
    harness.bot.last_poll_at = harness.clock.now()
    harness.clock.advance(30 * 3600)
    original = harness.bot.handle_updates

    def stop_after(updates: list[dict[str, Any]]) -> None:
        original(updates)
        harness.bot.stopped = True

    harness.bot.handle_updates = stop_after  # type: ignore[method-assign]
    poll_forever(harness.bot, harness.client, harness.state, harness.clock)
    assert len(harness.buffer) == 3
    harness.bot.stopped = False
    harness.say(MEMBER, "/missed 7d", command=True, private=True)
    texts = _digest_texts(harness)
    assert any("Без пропусков помню чат с" in text for text in texts)
    harness.close()


def test_restart_memory_note_in_none_few_and_full_forms(tmp_path: Path) -> None:
    harness = Harness(tmp_path)
    harness.say(MEMBER, "/missed", command=True, private=True)
    none_texts = _digest_texts(harness)
    assert any("Новых сообщений нет." in text for text in none_texts)
    assert any("Без пропусков помню чат с" in text for text in none_texts)
    harness.close()

    few = Harness(tmp_path)
    few.clock.advance(120)
    few.say(OTHER, "короткое чужое сообщение после рестарта")
    few.say(MEMBER, "/missed", command=True, private=True)
    few_texts = _digest_texts(few)
    assert any("Проще прочитать целиком" in text for text in few_texts)
    assert any("Без пропусков помню чат с" in text for text in few_texts)
    few.close()

    full = Harness(tmp_path)
    full.clock.advance(240)
    start = full.clock.now()
    for index in range(16):
        full.say(
            MEMBER,
            f"длинный разговор номер {index} после рестарта",
            at=start + timedelta(minutes=index),
        )
        full.clock.advance(60)
    full.say(OTHER, "/missed", command=True, private=True)
    full_texts = [
        item.get("text", "")
        for item in full.fake.sent()
        if item.get("chat_id") == OTHER
    ]
    assert any("Пока вас не было" in text for text in full_texts)
    assert any("Без пропусков помню чат с" in text for text in full_texts)
    full.close()


def test_start_checks_g_bot_before_any_telegram_call(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    state = State(settings.state_path)
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url.path).rsplit("/", 1)[-1])
        return _ok({"id": 42, "can_read_all_group_messages": True, "type": "supergroup"})

    client = TelegramClient(TOKEN, transport=httpx.MockTransport(handler))
    with pytest.raises(SettingsError, match="G-BOT"):
        start_checks(settings, client, state)
    client.close()
    state.close()
    assert calls == []


def test_owner_commands_registered_for_private_chat(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    fake = FakeTelegram()
    client = TelegramClient(TOKEN, transport=httpx.MockTransport(fake.handler))
    register_commands(client, settings)
    client.close()
    scopes = [payload.get("scope") for method, payload in fake.calls if method == "setMyCommands"]
    assert {"type": "all_private_chats"} in scopes
    assert {"type": "chat", "chat_id": CHAT} in scopes
    assert {"type": "chat", "chat_id": OWNER} in scopes
    owner = next(
        payload
        for method, payload in fake.calls
        if method == "setMyCommands" and payload.get("scope") == {"type": "chat", "chat_id": OWNER}
    )
    names = {item["command"] for item in owner["commands"]}
    assert {"panel", "status", "pause", "unpause", "removed"} <= names


def test_world_readable_state_is_refused_without_repair(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    record_consent(settings, "G-BOT", confirm="yes", clock=Clock())
    os.chmod(settings.state_path, 0o644)
    state = State(settings.state_path)
    assert state.file_mode() == 0o644

    def handler(request: httpx.Request) -> httpx.Response:
        method = str(request.url.path).rsplit("/", 1)[-1]
        if method == "getMe":
            return _ok({"id": 42, "can_read_all_group_messages": True})
        if method == "getChat":
            return _ok({"id": CHAT, "type": "supergroup"})
        if method == "getWebhookInfo":
            return _ok({"url": ""})
        return _ok(True)

    client = TelegramClient(TOKEN, transport=httpx.MockTransport(handler))
    with pytest.raises(SettingsError, match="0600"):
        start_checks(settings, client, state)
    assert state.file_mode() == 0o644
    client.close()
    state.close()


def _desk(tmp_path: Path, *, consent: bool = True, enabled: bool = True) -> Harness:
    return Harness(tmp_path, desk_enabled=enabled, desk_consent=consent)


def _open_question(harness: Harness, asker: int = MEMBER) -> dict[str, Any]:
    harness.say(OTHER, "вчера обсуждали расписание встречи подробно")
    harness.clock.advance(40 * 60)
    asked = harness.say(asker, "Подскажите кто знает где ключи от зала?")
    harness.clock.advance(61 * 60)
    harness.tick()
    return asked


def test_desk_sends_nothing_without_g_desk(tmp_path: Path) -> None:
    harness = _desk(tmp_path, consent=False, enabled=True)
    _open_question(harness)
    assert harness.owner_hints() == []
    assert harness.desk_rows() == []
    group = [item for item in harness.fake.sent() if item.get("chat_id") == CHAT]
    assert group == []
    harness.close()


def test_desk_stays_off_when_the_switch_is_false(tmp_path: Path) -> None:
    harness = _desk(tmp_path, consent=True, enabled=False)
    _open_question(harness)
    assert harness.owner_hints() == []
    assert harness.desk_rows() == []
    harness.close()


def test_desk_case_starts_and_does_not_start(tmp_path: Path) -> None:
    harness = _desk(tmp_path)
    started = _open_question(harness)
    assert len(harness.owner_hints()) == 1
    hint = harness.owner_hints()[0]
    assert hint["chat_id"] == OWNER
    assert "Недавно писали" in hint["text"]
    assert "Позову сам(а)" in json.dumps(hint["reply_markup"], ensure_ascii=False)
    rows = harness.desk_rows()
    assert len(rows) == 1
    assert rows[0]["arm"] == "calibration"
    assert rows[0]["question_message_id"] == started["message_id"]
    before = len(harness.owner_hints())
    harness.say(MEMBER, "просто обычное сообщение без вопроса тут")
    harness.clock.advance(61 * 60)
    harness.tick()
    assert len(harness.owner_hints()) == before
    replied = harness.say(MEMBER, "Кто может помочь с ключами сегодня?")
    harness.say(
        OTHER,
        "я могу открыть зал утром",
        reply_to_message={
            "message_id": replied["message_id"],
            "from": {"id": MEMBER, "first_name": "Анна"},
        },
    )
    harness.clock.advance(61 * 60)
    harness.tick()
    assert all(row["question_message_id"] != replied["message_id"] for row in harness.desk_rows())
    silent = harness.say(MEMBER, "Не знаете где лежит запасной ключ?")
    harness.clock.advance(10 * 60)
    harness.say(MEMBER, "уже нашёл запасной ключ сам")
    harness.clock.advance(51 * 60)
    harness.tick()
    assert all(row["question_message_id"] != silent["message_id"] for row in harness.desk_rows())
    harness.close()


def test_late_reply_closes_a_desk_case(tmp_path: Path) -> None:
    harness = _desk(tmp_path)
    asked = _open_question(harness)
    row = harness.desk_rows()[0]
    assert row["closed_at"] is None
    harness.say(
        OTHER,
        "ключи лежат у охраны на входе",
        reply_to_message={
            "message_id": asked["message_id"],
            "from": {"id": MEMBER, "first_name": "Анна"},
        },
    )
    harness.tick()
    closed = harness.state.desk_case(int(row["id"]))
    assert closed is not None
    assert closed["closed_at"] is not None
    harness.close()


def test_night_question_waits_until_morning(tmp_path: Path) -> None:
    harness = _desk(tmp_path)
    night = datetime(2026, 1, 5, 23, tzinfo=UTC)
    harness.clock._now = night
    harness.say(OTHER, "вечернее сообщение до ночного вопроса")
    harness.clock.advance(40 * 60)
    harness.say(MEMBER, "Подскажите кто знает код от калитки?")
    harness.clock.advance(61 * 60)
    harness.tick()
    assert harness.owner_hints() == []
    assert harness.desk_rows() == []
    harness.clock._now = datetime(2026, 1, 6, 9, tzinfo=UTC)
    harness.tick()
    assert len(harness.owner_hints()) == 1
    harness.close()


def test_desk_daily_limit_keeps_newest_three(tmp_path: Path) -> None:
    harness = _desk(tmp_path)
    harness.say(OTHER, "утреннее сообщение перед вопросами дня")
    harness.clock.advance(40 * 60)
    ids = []
    for index, asker in enumerate((MEMBER, 7, 8, 9)):
        asked = harness.say(asker, f"Подскажите кто знает ответ номер {index}?")
        ids.append(asked["message_id"])
        harness.clock.advance(60)
    harness.clock.advance(61 * 60)
    harness.tick()
    rows = {int(row["question_message_id"]): row["arm"] for row in harness.desk_rows()}
    assert rows[ids[0]] == "skipped"
    assert [rows[item] for item in ids[1:]] == ["calibration", "calibration", "calibration"]
    assert len(harness.owner_hints()) == 3
    harness.close()


def test_opt_out_after_case_start_hides_the_asker(tmp_path: Path) -> None:
    harness = _desk(tmp_path)
    asked = _open_question(harness)
    assert harness.desk_rows()
    before = len(harness.owner_hints())
    harness.say(MEMBER, "/stop", command=True)
    harness.clock.advance(61)
    harness.tick()
    assert len(harness.owner_hints()) == before
    closed = [row for row in harness.state.desk_cases() if row["closed_at"] is not None]
    assert closed
    assert harness.state.desk_case_by_question(asked["message_id"]) is None
    harness.close()


def test_opt_out_helper_is_not_named(tmp_path: Path) -> None:
    harness = _desk(tmp_path)
    harness.say(OTHER, "помощник писал заранее про ключи")
    harness.clock.advance(40 * 60)
    harness.say(OTHER, "/stop", command=True)
    harness.say(MEMBER, "Подскажите кто знает где ключи от зала?")
    harness.clock.advance(61 * 60)
    harness.tick()
    hints = harness.owner_hints()
    assert len(hints) == 1
    assert "Недавно писали" not in hints[0]["text"]
    harness.close()


def test_coin_flip_is_saved_before_sending(tmp_path: Path) -> None:
    harness = _desk(tmp_path)
    harness.state.set_setting("desk_started_at", (T0 - timedelta(days=29)).isoformat())
    harness.state.set_setting("desk_calibrated", "1")
    seen: list[str | None] = []

    def coin() -> bool:
        return True

    harness.bot.desk_coin = coin
    original = harness.bot._send_html

    def wrapped(chat_id: int, text: str, **kwargs: Any) -> dict[str, Any] | None:
        if chat_id == OWNER and "Прошло" in text:
            rows = harness.state.desk_cases()
            seen.append(None if not rows else str(rows[0]["arm"]))
        return original(chat_id, text, **kwargs)

    harness.bot._send_html = wrapped  # type: ignore[method-assign]
    _open_question(harness)
    assert seen == ["hint"]
    harness.close()


def test_hold_arm_sends_no_hint(tmp_path: Path) -> None:
    harness = _desk(tmp_path)
    harness.state.set_setting("desk_started_at", (T0 - timedelta(days=29)).isoformat())
    harness.state.set_setting("desk_calibrated", "1")
    harness.bot.desk_coin = lambda: False
    _open_question(harness)
    assert harness.owner_hints() == []
    assert harness.desk_rows()[0]["arm"] == "hold"
    harness.close()


def test_desk_button_from_someone_else_does_nothing(tmp_path: Path) -> None:
    harness = _desk(tmp_path)
    _open_question(harness)
    case_id = int(harness.desk_rows()[0]["id"])
    harness.push(
        {
            "callback_query": {
                "id": "cb-desk-other",
                "data": f"desk:{case_id}:call",
                "from": {"id": MEMBER, "is_bot": False, "first_name": "Анна"},
                "message": {"chat": {"id": OWNER, "type": "private"}, "message_id": 3},
            }
        }
    )
    row = harness.state.desk_case(case_id)
    assert row is not None
    assert row["owner_mark"] is None
    harness.close()


def test_desk_button_pressed_twice_keeps_the_first_mark(tmp_path: Path) -> None:
    harness = _desk(tmp_path)
    _open_question(harness)
    case_id = int(harness.desk_rows()[0]["id"])
    press = {
        "callback_query": {
            "id": "cb-desk-owner",
            "data": f"desk:{case_id}:call",
            "from": {"id": OWNER, "is_bot": False, "first_name": "Владелец"},
            "message": {"chat": {"id": OWNER, "type": "private"}, "message_id": 4},
        }
    }
    harness.push(press)
    harness.push(
        {
            "callback_query": {
                **press["callback_query"],
                "id": "cb-desk-owner-2",
                "data": f"desk:{case_id}:skip",
            }
        }
    )
    row = harness.state.desk_case(case_id)
    assert row is not None
    assert row["owner_mark"] == "call"
    harness.close()


def test_start_refuses_desk_without_g_desk(tmp_path: Path) -> None:
    settings = BotSettings(
        token=TOKEN,
        allowed_chat_id=CHAT,
        owner_user_id=OWNER,
        state_path=tmp_path / "state.db",
        history_visible=True,
        desk_enabled=True,
    )
    record_consent(settings, "G-BOT", confirm="yes", clock=Clock())
    state = State(settings.state_path)

    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError("desk consent is checked before Telegram")

    client = TelegramClient(TOKEN, transport=httpx.MockTransport(handler))
    with pytest.raises(SettingsError, match="G-DESK"):
        start_checks(settings, client, state)
    client.close()
    state.close()


def test_calibration_switches_the_desk_off_when_marks_fail(tmp_path: Path) -> None:
    harness = _desk(tmp_path)
    _open_question(harness)
    case_id = int(harness.desk_rows()[0]["id"])
    harness.state.mark_desk_owner(case_id, "not_question")
    harness.state.set_setting("desk_started_at", (T0 - timedelta(days=29)).isoformat())
    harness.clock.advance(61)
    harness.tick()
    assert harness.state.get_setting("desk_off") == "1"
    before = len(harness.owner_hints())
    harness.say(MEMBER, "Подскажите кто знает ещё один вопрос тут?")
    harness.clock.advance(61 * 60)
    harness.tick()
    assert len(harness.owner_hints()) == before
    harness.close()


def test_desk_result_is_read_only_at_fixed_points(tmp_path: Path) -> None:
    from community_bot.desk import answered_share_interval

    harness = _desk(tmp_path)
    harness.state.set_setting("desk_calibrated", "1")
    harness.state.set_setting("desk_started_at", (T0 - timedelta(days=40)).isoformat())
    asked = T0 - timedelta(days=2)
    for index in range(85):
        case_id = harness.state.insert_desk_case(
            question_message_id=1000 + index,
            asked_at=asked,
            arm="hint" if index % 2 == 0 else "hold",
            suggested_user_ids="",
        )
        harness.state.close_desk_case(case_id, T0, answered=index % 2)
    harness.tick()
    assert harness.state.get_setting("desk_looked") is None
    case_id = harness.state.insert_desk_case(
        question_message_id=2000,
        asked_at=asked,
        arm="hint",
        suggested_user_ids="",
    )
    harness.state.close_desk_case(case_id, T0, answered=1)
    harness.clock.advance(61)
    harness.tick()
    assert harness.state.get_setting("desk_looked") == "86"
    interval = answered_share_interval(22, 43, 21, 43)
    assert interval is not None
    harness.close()


def test_public_desk_button_is_absent(tmp_path: Path) -> None:
    harness = _desk(tmp_path)
    _open_question(harness)
    markup = json.dumps(harness.owner_hints()[0]["reply_markup"], ensure_ascii=False)
    assert "Отправить в чат" not in markup
    assert "/helper_on" not in markup
    harness.say(MEMBER, "/helper_on", command=True)
    person = harness.state.person(MEMBER)
    assert person is None or person["helper"] == 0
    harness.close()



def test_desk_daily_limit_counts_evening_questions_opened_next_morning(tmp_path: Path) -> None:
    harness = _desk(tmp_path)
    harness.clock._now = datetime(2026, 1, 5, 21, 10, tzinfo=UTC)
    for asker in (11, 12, 13):
        harness.say(asker, "Подскажите кто знает где ключи от зала?")
    harness.clock._now = datetime(2026, 1, 6, 9, tzinfo=UTC)
    harness.tick()
    assert len(harness.owner_hints()) == 3
    later = harness.say(14, "Подскажите кто знает код от калитки?")
    harness.clock.advance(61 * 60)
    harness.tick()
    assert len(harness.owner_hints()) == 3
    row = harness.state.desk_case_by_question(later["message_id"])
    assert row is not None
    assert row["arm"] == "skipped"
    harness.close()


def test_desk_opens_no_case_after_the_follow_up_day(tmp_path: Path) -> None:
    harness = _desk(tmp_path)
    harness.say(MEMBER, "Подскажите кто знает где ключи от зала?")
    harness.clock.advance(26 * 3600)
    harness.tick()
    harness.clock.advance(61)
    harness.tick()
    assert harness.owner_hints() == []
    assert harness.desk_rows() == []
    harness.close()


def test_short_restart_leaves_a_desk_outcome_unknown(tmp_path: Path) -> None:
    harness = _desk(tmp_path)
    asked = _open_question(harness)
    harness.clock.advance(30)
    harness.buffer = Buffer(
        days=14,
        max_messages=5000,
        opted_out=lambda sender: False,
        started_at=harness.clock.now(),
    )
    harness.bot.buffer = harness.buffer
    harness.bot.started_at = harness.clock.now()
    harness.say(
        MEMBER,
        "неужели никто не знает ответа",
        reply_to_message={"message_id": asked["message_id"], "from": {"id": MEMBER}},
    )
    row = harness.state.desk_case_by_question(asked["message_id"])
    assert row is not None
    assert row["closed_at"] is not None
    assert row["answered_within_24h"] is None
    harness.close()


def test_desk_waits_for_the_whole_backlog(tmp_path: Path) -> None:
    harness = _desk(tmp_path)
    old = T0 - timedelta(hours=3)
    first = [
        {
            "update_id": index,
            "message": _tg_message(
                index,
                MEMBER if index == 1 else 1000 + index,
                old + timedelta(seconds=index),
                "Подскажите кто знает где ключи от зала?" if index == 1 else "просто текст",
            ),
        }
        for index in range(1, 101)
    ]
    stop = _with_command(_tg_message(101, MEMBER, old + timedelta(minutes=5)), "/stop")
    batches = [first, [{"update_id": 101, "message": stop}]]

    def updates(offset: int | None) -> list[dict[str, Any]]:
        if batches:
            return batches.pop(0)
        harness.bot.stopped = True
        return []

    harness.client.get_updates = updates  # type: ignore[method-assign]
    poll_forever(harness.bot, harness.client, harness.state, harness.clock)
    assert harness.state.opted_out(MEMBER)
    assert harness.owner_hints() == []
    assert harness.desk_rows() == []
    harness.bot.stopped = False
    harness._message = 200
    _open_question(harness, asker=7)
    assert len(harness.owner_hints()) == 1
    harness.close()


def test_desk_sends_nothing_after_the_chat_moved(tmp_path: Path) -> None:
    harness = _desk(tmp_path)
    harness.say(MEMBER, "Подскажите кто знает где ключи от зала?")
    harness.clock.advance(61 * 60)
    harness.say(OTHER, "", migrate_to_chat_id=-1009876543210)
    assert harness.bot.stopped
    assert harness.owner_hints() == []
    assert harness.desk_rows() == []
    harness.close()


def test_open_desk_case_is_deleted_after_180_days_with_the_desk_off(tmp_path: Path) -> None:
    harness = Harness(tmp_path)
    harness.state.insert_desk_case(
        question_message_id=1, asked_at=T0, arm="hint", suggested_user_ids="6"
    )
    harness.clock.advance(179 * 86400)
    harness.tick()
    assert len(harness.desk_rows()) == 1
    harness.clock.advance(2 * 86400)
    harness.tick()
    assert harness.desk_rows() == []
    harness.close()


def test_desk_result_waits_for_earlier_open_cases(tmp_path: Path) -> None:
    harness = _desk(tmp_path)
    harness.state.set_setting("desk_calibrated", "1")
    harness.state.set_setting("desk_started_at", (T0 - timedelta(days=40)).isoformat())

    def add(index: int, asked: datetime) -> int:
        return harness.state.insert_desk_case(
            question_message_id=1000 + index,
            asked_at=asked,
            arm="hint" if index % 2 else "hold",
            suggested_user_ids="",
        )

    for index in range(85):
        harness.state.close_desk_case(add(index, T0 - timedelta(days=2)), T0, answered=0)
    still_open = add(85, T0 - timedelta(hours=5))
    harness.state.close_desk_case(add(86, T0 - timedelta(hours=3)), T0, answered=1)
    harness.tick()
    assert harness.state.get_setting("desk_looked") is None
    harness.state.close_desk_case(still_open, T0, answered=0)
    harness.clock.advance(61)
    harness.tick()
    assert harness.state.get_setting("desk_looked") == "86"
    harness.close()


def test_second_look_still_runs_after_180_day_case_deletion(tmp_path: Path) -> None:
    harness = _desk(tmp_path)
    harness.state.set_setting("desk_started_at", (T0 - timedelta(days=40)).isoformat())
    harness.state.set_setting("desk_calibrated", "1")
    start = T0
    for index in range(260):
        when = start + timedelta(days=index * 7 / 5)
        case_id = harness.state.insert_desk_case(
            question_message_id=5000 + index,
            asked_at=when,
            arm="hint" if index % 2 else "hold",
            suggested_user_ids="",
        )
        harness.state.close_desk_case(case_id, when + timedelta(days=1), answered=(index // 2) % 2)
        harness.clock._now = (when + timedelta(days=1)).replace(hour=12)
        harness.tick()
    kept = harness.desk_rows()
    assert len(kept) < 172
    assert all(row["question_message_id"] is not None for row in kept)
    looked = harness.state.get_setting("desk_looked") or ""
    assert "172" in looked.split(",")
    tally = harness.state.desk_outcome_tally()
    assert tally["hint_n"] + tally["hold_n"] > 0
    stored = json.dumps(tally)
    assert "5000" not in stored
    harness.close()


def _ready_for_looks(harness: Harness) -> None:
    harness.state.set_setting("desk_started_at", (T0 - timedelta(days=40)).isoformat())
    harness.state.set_setting("desk_calibrated", "1")


def _fill_closed_cases(harness: Harness, count: int, answered, *, base: int = 5000) -> None:
    for index in range(count):
        arm = "hint" if index % 2 else "hold"
        case_id = harness.state.insert_desk_case(
            question_message_id=base + index,
            asked_at=T0 - timedelta(days=2),
            arm=arm,
            suggested_user_ids="",
        )
        harness.state.close_desk_case(
            case_id, T0 - timedelta(days=1), answered=answered(arm, index)
        )


def test_clearly_negative_desk_result_switches_the_desk_off(tmp_path: Path) -> None:
    harness = _desk(tmp_path)
    _ready_for_looks(harness)
    _fill_closed_cases(harness, 86, lambda arm, _index: 0 if arm == "hint" else 1)
    harness.tick()
    assert harness.state.get_setting("desk_looked") == "86"
    assert harness.state.get_setting("desk_off") == "1"
    notes = [item["text"] for item in harness.fake.sent() if item.get("chat_id") == OWNER]
    assert any("выключ" in text.lower() or "отрицат" in text.lower() for text in notes)
    harness.close()


def test_positive_first_look_skips_the_second_look(tmp_path: Path) -> None:
    harness = _desk(tmp_path)
    _ready_for_looks(harness)
    _fill_closed_cases(harness, 86, lambda arm, _index: 1 if arm == "hint" else 0)
    harness.tick()
    _fill_closed_cases(harness, 86, lambda arm, _index: 0 if arm == "hint" else 1, base=9000)
    harness.clock.advance(61)
    harness.tick()
    looked = harness.state.get_setting("desk_looked") or ""
    assert looked == "86"
    assert harness.state.get_setting("desk_off") != "1"
    notes = [item["text"] for item in harness.fake.sent() if item.get("chat_id") == OWNER]
    assert notes
    harness.close()


def test_calibration_switch_off_tells_the_owner(tmp_path: Path) -> None:
    harness = _desk(tmp_path)
    harness.tick()
    harness.clock.advance(29 * 86400)
    harness.tick()
    assert harness.state.get_setting("desk_off") == "1"
    notes = [item["text"] for item in harness.fake.sent() if item.get("chat_id") == OWNER]
    assert notes
    protocol = json.loads(harness.state.get_setting("desk_protocol") or "{}")
    assert protocol["negative_result"]
    assert protocol["positive_then_second"]
    assert protocol["calibration_off_silent"] is False
    harness.close()


def test_second_look_switches_off_when_the_interval_includes_zero(tmp_path: Path) -> None:
    harness = _desk(tmp_path)
    _ready_for_looks(harness)
    _fill_closed_cases(harness, 86, lambda _arm, _index: 1)
    harness.tick()
    assert harness.state.get_setting("desk_looked") == "86"
    assert harness.state.get_setting("desk_off") != "1"
    _fill_closed_cases(harness, 86, lambda _arm, _index: 1, base=9000)
    harness.clock.advance(61)
    harness.tick()
    assert harness.state.get_setting("desk_looked") == "86,172"
    assert harness.state.get_setting("desk_off") == "1"
    notes = [item["text"] for item in harness.fake.sent() if item.get("chat_id") == OWNER]
    assert any("выключ" in text.lower() for text in notes)
    harness.close()


def test_opted_out_reply_still_counts_as_answered(tmp_path: Path) -> None:
    harness = _desk(tmp_path)
    harness.say(OTHER, "/stop", command=True, private=True)
    asked = harness.say(MEMBER, "Подскажите кто знает где ключи от зала?")
    harness.say(
        OTHER,
        "вот ответ на вопрос",
        reply_to_message={
            "message_id": asked["message_id"],
            "from": {"id": MEMBER, "first_name": "Анна"},
        },
    )
    harness.clock.advance(61 * 60)
    harness.tick()
    assert harness.owner_hints() == []
    harness.close()


def test_hidden_reply_still_counts_as_answered(tmp_path: Path) -> None:
    harness = _desk(tmp_path)
    asked = harness.say(MEMBER, "Подскажите кто знает где ключи от зала?")
    reply = harness.say(
        OTHER,
        "вот ответ на вопрос",
        reply_to_message={
            "message_id": asked["message_id"],
            "from": {"id": MEMBER, "first_name": "Анна"},
        },
    )
    harness.buffer.hide(str(reply["message_id"]))
    harness.clock.advance(61 * 60)
    harness.tick()
    assert harness.owner_hints() == []
    harness.close()


def test_cases_opened_during_pause_are_not_counted(tmp_path: Path) -> None:
    harness = _desk(tmp_path)
    _ready_for_looks(harness)
    harness.bot.desk_coin = lambda: True
    harness.state.set_paused(True)
    harness.say(OTHER, "вчера обсуждали расписание встречи подробно")
    harness.clock.advance(40 * 60)
    harness.say(MEMBER, "Подскажите кто знает где ключи от зала?")
    harness.clock.advance(61 * 60)
    harness.tick()
    for _ in range(24 * 60):
        harness.clock.advance(60)
        harness.tick()
    counted = [
        row
        for row in harness.desk_rows()
        if row["arm"] in {"hint", "hold"} and row["answered_within_24h"] is not None
    ]
    assert counted == []
    assert harness.owner_hints() == []
    harness.close()


def test_hide_during_pause_removes_the_message(tmp_path: Path) -> None:
    harness = _desk(tmp_path)
    harness.state.set_paused(True)
    harness.say(OTHER, "вчера обсуждали расписание встречи подробно")
    harness.clock.advance(40 * 60)
    asked = harness.say(MEMBER, "Подскажите кто знает где ключи от зала?")
    harness.clock.advance(61 * 60)
    harness.tick()
    harness.say(
        MEMBER,
        "/hide",
        command=True,
        reply_to_message={
            "message_id": asked["message_id"],
            "from": {"id": MEMBER, "first_name": "Анна"},
        },
    )
    assert harness.buffer.get(str(asked["message_id"])) is None
    harness.say(OWNER, "/unpause", command=True, private=True)
    harness.clock.advance(61)
    harness.tick()
    assert harness.owner_hints() == []
    harness.close()


def test_read_timeout_does_not_duplicate_a_hint(tmp_path: Path) -> None:
    harness = _desk(tmp_path)
    attempts: list[datetime] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("sendMessage"):
            attempts.append(harness.clock.now())
            if len(attempts) == 1:
                raise httpx.ReadTimeout(f"timeout {request.url}", request=request)
        return harness.fake.handler(request)

    harness.bot.client = TelegramClient(
        TOKEN,
        transport=httpx.MockTransport(handler),
        sleep=harness.clock.sleep,
        monotonic=harness.clock.monotonic,
    )
    _open_question(harness)
    assert len(attempts) == 1
    harness.close()


@pytest.mark.parametrize(
    "error_factory",
    [
        lambda request: httpx.WriteTimeout(f"timeout {request.url}", request=request),
        lambda request: httpx.ReadError("read failed", request=request),
        lambda request: httpx.WriteError("write failed", request=request),
        lambda request: httpx.RemoteProtocolError("peer closed", request=request),
    ],
)
def test_uncertain_send_does_not_duplicate_a_hint(
    tmp_path: Path, error_factory: Callable[[httpx.Request], Exception]
) -> None:
    harness = _desk(tmp_path)
    attempts: list[datetime] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("sendMessage"):
            attempts.append(harness.clock.now())
            if len(attempts) == 1:
                raise error_factory(request)
        return harness.fake.handler(request)

    harness.bot.client = TelegramClient(
        TOKEN,
        transport=httpx.MockTransport(handler),
        sleep=harness.clock.sleep,
        monotonic=harness.clock.monotonic,
    )
    _open_question(harness)
    assert len(attempts) == 1
    harness.close()


def test_unknown_author_reply_does_not_open_a_desk_case(tmp_path: Path) -> None:
    harness = _desk(tmp_path)
    asked = harness.say(MEMBER, "Подскажите кто знает где ключи от зала?")
    raw = _tg_message(
        harness._message,
        None,
        harness.clock.now(),
        "ответ без автора",
        reply_to_message={"message_id": asked["message_id"]},
    )
    harness._message += 1
    harness.push({"message": raw})
    harness.clock.advance(61 * 60)
    harness.tick()
    assert harness.owner_hints() == []
    assert all(
        row["question_message_id"] != asked["message_id"] for row in harness.desk_rows()
    )
    harness.close()


def test_late_unknown_author_reply_closes_a_desk_case(tmp_path: Path) -> None:
    harness = _desk(tmp_path)
    asked = _open_question(harness)
    row = harness.desk_rows()[0]
    assert row["closed_at"] is None
    raw = _tg_message(
        harness._message,
        None,
        harness.clock.now(),
        "поздний ответ без автора",
        reply_to_message={"message_id": asked["message_id"]},
    )
    harness._message += 1
    harness.push({"message": raw})
    harness.tick()
    closed = harness.state.desk_case(int(row["id"]))
    assert closed is not None
    assert closed["closed_at"] is not None
    harness.close()


def test_hint_retry_does_not_deliver_after_night(tmp_path: Path) -> None:
    harness = _desk(tmp_path)
    harness.clock._now = datetime(2026, 1, 5, 20, 58, tzinfo=UTC)
    harness.say(MEMBER, "Подскажите кто знает где ключи от зала?")
    harness.clock._now = datetime(2026, 1, 5, 21, 59, tzinfo=UTC)
    attempts: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("sendMessage"):
            attempts.append(harness.clock.now().strftime("%H:%M"))
            if len(attempts) == 1:
                return httpx.Response(
                    429,
                    json={
                        "ok": False,
                        "error_code": 429,
                        "parameters": {"retry_after": 120},
                    },
                )
        return harness.fake.handler(request)

    harness.bot.client = TelegramClient(
        TOKEN,
        transport=httpx.MockTransport(handler),
        sleep=harness.clock.sleep,
        monotonic=harness.clock.monotonic,
    )
    harness.tick()
    assert attempts == ["21:59"]
    harness.close()


def test_group_id_is_rejected_as_owner_user_id(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="OWNER_USER_ID"):
        BotSettings(
            token=TOKEN,
            allowed_chat_id=CHAT,
            owner_user_id=CHAT,
            state_path=tmp_path / "state.db",
            history_visible=True,
            desk_enabled=True,
        )


def test_same_second_follow_up_does_not_open_a_desk_case(tmp_path: Path) -> None:
    harness = _desk(tmp_path)
    harness.say(MEMBER, "Подскажите кто знает где ключи от зала?")
    harness.say(MEMBER, "уже нашёл сам спасибо")
    harness.clock.advance(61 * 60)
    harness.tick()
    assert harness.owner_hints() == []
    harness.close()


def test_daily_cap_holds_after_a_long_sleep(tmp_path: Path) -> None:
    harness = _desk(tmp_path)
    harness.say(OTHER, "вчера обсуждали расписание встречи подробно")
    harness.clock.advance(40 * 60)
    for asker in (11, 12, 13):
        harness.say(asker, "Подскажите кто знает где ключи от зала?")
        harness.clock.advance(60)
    harness.clock._now = datetime(2026, 1, 6, 9, tzinfo=UTC)
    harness.tick()
    for asker in (14, 15, 16):
        harness.say(asker, "Подскажите кто знает код от калитки сегодня?")
        harness.clock.advance(60)
    harness.clock.advance(61 * 60)
    harness.tick()
    assert len(harness.owner_hints()) <= 3
    harness.close()


def test_forget_me_clears_the_question_message_id(tmp_path: Path) -> None:
    harness = _desk(tmp_path)
    asked = _open_question(harness)
    harness.say(MEMBER, "/forget_me", command=True, private=True)
    row = harness.state.desk_case_by_question(asked["message_id"])
    assert row is None
    leftover = [
        item
        for item in harness.state._db.execute("SELECT message_id FROM actions")
        if item["message_id"] == asked["message_id"]
    ]
    assert leftover == []
    for case in harness.desk_rows():
        assert case["question_message_id"] != asked["message_id"]
    harness.close()


def test_foreign_desk_button_in_the_presser_chat_does_nothing(tmp_path: Path) -> None:
    harness = _desk(tmp_path)
    _open_question(harness)
    case_id = int(harness.desk_rows()[0]["id"])
    harness.push(
        {
            "callback_query": {
                "id": "cb-desk-foreign",
                "data": f"desk:{case_id}:call",
                "from": {"id": MEMBER, "is_bot": False, "first_name": "Анна"},
                "message": {"chat": {"id": MEMBER, "type": "private"}, "message_id": 3},
            }
        }
    )
    row = harness.state.desk_case(case_id)
    assert row is not None
    assert row["owner_mark"] is None
    harness.close()


def test_desk_gap_marks_an_open_outcome_unknown(tmp_path: Path) -> None:
    harness = _desk(tmp_path)
    asked = _open_question(harness)
    row = harness.state.desk_case_by_question(asked["message_id"])
    assert row is not None
    assert row["closed_at"] is None
    harness.clock.advance(3 * 60)
    harness.tick()
    kept = harness.state.desk_case_by_question(asked["message_id"])
    assert kept is not None
    assert kept["closed_at"] is None
    harness.clock.advance(25 * 3600)
    harness.tick()
    closed = harness.state.desk_case_by_question(asked["message_id"])
    assert closed is not None
    assert closed["closed_at"] is not None
    assert closed["answered_within_24h"] is None
    harness.close()


def _group_plain(harness: Harness) -> list[dict[str, Any]]:
    return [
        item
        for item in harness.fake.sent()
        if item.get("chat_id") == CHAT and not item.get("ephemeral_message_parameters")
    ]


def test_refused_private_reply_after_two_minutes_leaves_the_group_silent(
    tmp_path: Path,
) -> None:
    harness = Harness(tmp_path)
    harness.fake.refuse_ephemeral = True
    harness.fake.refuse_private = True
    late = T0 - timedelta(minutes=2)
    for command in ("/stop", "/forget_me", "/privacy"):
        harness.say(MEMBER, command, command=True, ephemeral=True, at=late)
    assert _group_plain(harness) == []
    harness.close()


def test_digest_waits_until_a_later_stop_or_hide_in_the_backlog(tmp_path: Path) -> None:
    harness = Harness(tmp_path)
    old = T0 - timedelta(minutes=2)
    first = [
        {
            "update_id": index,
            "message": _tg_message(
                index,
                MEMBER if index == 1 else 1000 + index,
                old + timedelta(seconds=index),
                "сообщение участника которое нельзя показать после стопа"
                if index == 1
                else "просто текст для сводки здесь",
            ),
        }
        for index in range(1, 100)
    ]
    missed = _with_command(_tg_message(100, OTHER, old + timedelta(seconds=100)), "/missed")
    missed["ephemeral_message_id"] = 77
    missed["message_id"] = 0
    first.append({"update_id": 100, "message": missed})
    stop = _with_command(_tg_message(101, MEMBER, old + timedelta(minutes=1)), "/stop")
    hide_target = _tg_message(
        102, OTHER, old + timedelta(minutes=1, seconds=1), "скрытое сообщение"
    )
    hide = _with_command(
        _tg_message(103, OTHER, old + timedelta(minutes=1, seconds=2)),
        "/hide",
    )
    hide["reply_to_message"] = hide_target
    batches = [
        first,
        [
            {"update_id": 101, "message": stop},
            {"update_id": 102, "message": hide_target},
            {"update_id": 103, "message": hide},
        ],
    ]

    def updates(offset: int | None) -> list[dict[str, Any]]:
        if batches:
            return batches.pop(0)
        harness.bot.stopped = True
        return []

    harness.client.get_updates = updates  # type: ignore[method-assign]
    poll_forever(harness.bot, harness.client, harness.state, harness.clock)
    digest = [
        item
        for item in harness.fake.sent()
        if item.get("ephemeral_message_parameters")
        and (
            "Пока вас не было" in item.get("text", "")
            or "Новых сообщений" in item.get("text", "")
        )
    ]
    blob = " ".join(item.get("text", "") for item in digest)
    assert "сообщение участника которое нельзя показать после стопа" not in blob
    assert "скрытое сообщение" not in blob
    assert harness.state.opted_out(MEMBER)
    harness.close()


def test_hide_sender_on_a_channel_lasts_across_restart(tmp_path: Path) -> None:
    harness = Harness(tmp_path)
    channel = _tg_message(1, None, T0, "пост канала который надо скрыть")
    channel["sender_chat"] = {"id": -100999, "title": "Канал"}
    harness.push({"message": channel})
    harness.say(
        OWNER,
        "/hide_sender https://t.me/c/1234567890/1",
        command=True,
        private=True,
    )
    assert harness.buffer.get("1") is None
    later = _tg_message(2, None, T0 + timedelta(minutes=1), "новый пост того же канала")
    later["sender_chat"] = {"id": -100999, "title": "Канал"}
    harness.push({"message": later})
    assert harness.buffer.get("2") is None
    harness.close()

    state = State(tmp_path / "state.db")
    buffer = Buffer(
        days=14,
        max_messages=5000,
        opted_out=lambda sender: (
            sender.isdigit() and state.opted_out(int(sender))
        )
        or (sender.startswith("chat:") and state.sender_hidden(sender)),
        started_at=T0,
    )
    again = _tg_message(3, None, T0 + timedelta(minutes=2), "пост канала после перезапуска")
    again["sender_chat"] = {"id": -100999, "title": "Канал"}
    stored = buffer.add_telegram(again, now=T0 + timedelta(minutes=2), bot_username="missed_bot")
    assert stored is None
    state.close()


def test_start_refuses_unfilled_member_facing_placeholders(tmp_path: Path) -> None:
    settings = BotSettings(
        token=TOKEN,
        allowed_chat_id=CHAT,
        owner_user_id=OWNER,
        state_path=tmp_path / "state.db",
        history_visible=True,
    )
    record_consent(settings, "G-BOT", confirm="yes", clock=Clock())
    state = State(settings.state_path)

    def handler(request: httpx.Request) -> httpx.Response:
        method = str(request.url.path).rsplit("/", 1)[-1]
        if method == "getMe":
            return _ok(
                {
                    "id": 42,
                    "is_bot": True,
                    "username": "missed_bot",
                    "can_read_all_group_messages": True,
                }
            )
        if method == "getChat":
            return _ok({"id": CHAT, "type": "supergroup"})
        if method == "getWebhookInfo":
            return _ok({"url": ""})
        if method == "getChatMember":
            return _ok({"status": "member"})
        return _ok(True)

    client = TelegramClient(TOKEN, transport=httpx.MockTransport(handler))
    with pytest.raises(SettingsError, match="placeholder|OWNER_NAME|ANNOUNCEMENT"):
        start_checks(settings, client, state)
    client.close()
    state.close()


def test_status_counts_a_broken_update(tmp_path: Path) -> None:
    harness = Harness(tmp_path)
    harness.bot.handle_updates([{"update_id": 999, "message": "nope"}])  # type: ignore[list-item]
    harness.say(OWNER, "/status", command=True, private=True)
    status = [item["text"] for item in harness.fake.sent() if item.get("chat_id") == OWNER]
    assert any("Ошибок: 1" in text for text in status)
    harness.close()


def test_missed_after_stop_answers_privately_about_resume(tmp_path: Path) -> None:
    harness = Harness(tmp_path)
    harness.say(OTHER, "сообщение для сводки после стопа")
    harness.say(MEMBER, "/stop", command=True, private=True)
    before = len(harness.fake.sent())
    harness.say(MEMBER, "/missed", command=True, ephemeral=True)
    sent = harness.fake.sent()[before:]
    digest = [
        item
        for item in sent
        if "Пока вас не было" in item.get("text", "") or "Новых сообщений" in item.get("text", "")
    ]
    assert digest == []
    assert [
        item
        for item in sent
        if item.get("chat_id") == CHAT and not item.get("ephemeral_message_parameters")
    ] == []
    private = [
        item["text"]
        for item in sent
        if item.get("chat_id") == MEMBER or item.get("ephemeral_message_parameters")
    ]
    assert any("/resume" in text for text in private)
    harness.close()


def test_anonymous_admin_personal_command_asks_for_private_chat(tmp_path: Path) -> None:
    harness = Harness(tmp_path)
    raw = _anonymous_admin_message(harness._message, harness.clock.now(), "/missed")
    harness._message += 1
    _with_command(raw, "/missed")
    harness.push({"message": raw})
    texts = [item.get("text", "") for item in harness.fake.sent()]
    assert any("Напишите мне в личный чат" in text for text in texts)
    harness.close()


def test_desk_off_does_not_store_reply_numbers_or_times(tmp_path: Path) -> None:
    harness = Harness(tmp_path)
    asked = harness.say(MEMBER, "Подскажите кто знает где ключи от зала?")
    harness.say(
        OTHER,
        "вот ответ на вопрос",
        reply_to_message={
            "message_id": asked["message_id"],
            "from": {"id": MEMBER, "first_name": "Анна"},
        },
    )
    assert harness.state.desk_reply_at(asked["message_id"]) is None
    harness.close()


def test_queued_digest_is_not_sent_after_a_later_stop(tmp_path: Path) -> None:
    harness = Harness(tmp_path)
    harness.say(OTHER, "сообщение для сводки которое нельзя слать после стопа")
    missed = _with_command(_tg_message(40, MEMBER, harness.clock.now()), "/missed")
    missed["ephemeral_message_id"] = 81
    missed["message_id"] = 0
    stop = _with_command(_tg_message(41, MEMBER, harness.clock.now()), "/stop")
    harness.bot.handle_updates(
        [
            {"update_id": 1, "message": missed},
            {"update_id": 2, "message": stop},
        ]
    )
    digest = [
        item
        for item in harness.fake.sent()
        if item.get("ephemeral_message_parameters", {}).get("receiver_user_id") == MEMBER
        and (
            "Пока вас не было" in item.get("text", "")
            or "Новых сообщений" in item.get("text", "")
        )
    ]
    assert digest == []
    assert harness.state.opted_out(MEMBER)
    harness.close()


def test_anonymous_admin_refused_ephemeral_stays_out_of_the_group(tmp_path: Path) -> None:
    harness = Harness(tmp_path)
    harness.fake.refuse_ephemeral = True
    raw = _anonymous_admin_message(harness._message, harness.clock.now(), "/stop")
    harness._message += 1
    _with_command(raw, "/stop")
    raw["ephemeral_message_id"] = 91
    raw["message_id"] = 0
    harness.push({"message": raw})
    assert _group_plain(harness) == []
    harness.close()

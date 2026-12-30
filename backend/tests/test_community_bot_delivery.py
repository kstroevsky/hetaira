"""Delivery and privacy regressions for the public community bot."""

from __future__ import annotations

import json
import os
import signal
import socket
import stat
import threading
from contextlib import suppress
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest

from community_bot.__main__ import poll_forever, register_commands, start_checks
from community_bot.buffer import Buffer
from community_bot.config import (
    HOME_DIR,
    BotConfig,
    BotSettings,
    SettingsError,
    ensure_private_dir,
)
from community_bot.handlers import Bot
from community_bot.state import State
from community_bot.telegram_client import TelegramClient, TelegramError, TelegramStop
from community_bot.texts_ru import ANNOUNCEMENT_DESK, PRIVACY

TOKEN = "123456:TESTTOKEN-not-real"
T0 = datetime(2026, 1, 5, 9, tzinfo=UTC)
CHAT = -1001234567890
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
        if len(self.slept) > 40 or self.mono > 120:
            raise RuntimeError("retry budget exceeded")

    def monotonic(self) -> float:
        return self.mono

    def advance(self, seconds: float) -> None:
        self.mono += seconds
        self._now += timedelta(seconds=seconds)


def _ok(result: Any) -> httpx.Response:
    return httpx.Response(200, json={"ok": True, "result": result})


def _err(code: int, description: str = "no", retry_after: float | None = None) -> httpx.Response:
    payload: dict[str, Any] = {"ok": False, "error_code": code, "description": description}
    if retry_after is not None:
        payload["parameters"] = {"retry_after": retry_after}
    return httpx.Response(code if code >= 400 else 200, json=payload)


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


def _with_command(raw: dict[str, Any], text: str) -> dict[str, Any]:
    raw["text"] = text
    token = text.split(" ", 1)[0]
    raw["entities"] = [{"type": "bot_command", "offset": 0, "length": len(token)}]
    return raw


class FakeTelegram:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.delivered: list[dict[str, Any]] = []
        self.timeouts: list[Any] = []
        self.members: dict[int, dict[str, Any]] = {
            MEMBER: {"status": "member"},
            OTHER: {"status": "member"},
            OWNER: {"status": "administrator"},
        }
        self.refuse_ephemeral = False
        self.fail_send: dict[int, httpx.Response] | None = None
        self.send_hook: Any = None

    def handler(self, request: httpx.Request) -> httpx.Response:
        method = str(request.url.path).rsplit("/", 1)[-1]
        payload = json.loads(request.content.decode() or "{}")
        self.calls.append((method, payload))
        timeout = request.extensions.get("timeout")
        self.timeouts.append(timeout)
        if self.send_hook is not None and method == "sendMessage":
            hooked = self.send_hook(payload)
            if hooked is not None:
                return hooked
        if method == "getChatMember":
            user_id = payload.get("user_id")
            return _ok(self.members.get(user_id, {"status": "left"}))
        if method == "getChatAdministrators":
            return _ok([{"user": {"id": OWNER}}])
        if method == "sendMessage":
            chat_id = payload.get("chat_id")
            if self.fail_send and chat_id in self.fail_send:
                return self.fail_send[chat_id]
            if payload.get("ephemeral_message_parameters") and self.refuse_ephemeral:
                return _err(400, "ephemeral refused")
            result = {"message_id": 900 + len(self.calls), "chat": {"id": chat_id}}
            self.delivered.append(payload)
            return _ok(result)
        if method in {"answerCallbackQuery", "deleteMessage", "leaveChat", "setMyCommands"}:
            return _ok(True)
        if method == "getUpdates":
            return _ok([])
        return _ok(True)

    def sent(self) -> list[dict[str, Any]]:
        return [payload for method, payload in self.calls if method == "sendMessage"]

    def methods(self) -> list[str]:
        return [method for method, _payload in self.calls]


class Harness:
    def __init__(
        self,
        tmp_path: Path,
        *,
        desk_enabled: bool = False,
        desk_consent: bool = False,
        allowed_chat_id: int = CHAT,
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
                allowed_chat_id=allowed_chat_id,
                owner_user_id=OWNER,
                talk_gap=timedelta(minutes=10),
                timezone="UTC",
                history_visible=True,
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
        if "update_id" not in update:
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

    def restart(self, tmp_path: Path) -> None:
        self.client.close()
        self.state.close()
        self.state = State(tmp_path / "state.db")
        self.buffer = Buffer(
            days=14,
            max_messages=5000,
            opted_out=self.state.sender_blocked,
            started_at=self.clock.now(),
        )
        self.client = TelegramClient(
            TOKEN,
            transport=httpx.MockTransport(self.fake.handler),
            sleep=self.clock.sleep,
            monotonic=self.clock.monotonic,
        )
        self.bot = Bot(
            self.bot.config,
            self.client,
            self.buffer,
            self.state,
            self.clock,
            bot_username="missed_bot",
            bot_id=42,
        )


def _open_desk_question(harness: Harness, asker: int = MEMBER) -> dict[str, Any]:
    harness.say(OTHER, "вчера обсуждали расписание встречи подробно")
    harness.clock.advance(40 * 60)
    asked = harness.say(asker, "Подскажите кто знает где ключи от зала?")
    harness.clock.advance(61 * 60)
    harness.bot.sweep()
    return asked


def test_sp01_forget_me_after_stop_clears_desk_question_id(tmp_path: Path) -> None:
    harness = Harness(tmp_path, desk_enabled=True, desk_consent=True)
    asked = _open_desk_question(harness)
    harness.say(MEMBER, "/stop", command=True, private=True)
    harness.say(MEMBER, "/forget_me", command=True, private=True)
    leftover = [
        row
        for row in harness.state.desk_cases()
        if row["question_message_id"] == asked["message_id"]
    ]
    assert leftover == []
    for row in harness.state.desk_cases():
        suggested = str(row["suggested_user_ids"] or "")
        assert str(MEMBER) not in suggested.split(",")
    harness.close()


def test_sp02_stop_clears_asker_question_message_id(tmp_path: Path) -> None:
    harness = Harness(tmp_path, desk_enabled=True, desk_consent=True)
    asked = _open_desk_question(harness)
    harness.say(MEMBER, "/stop", command=True, private=True)
    row = harness.state.desk_case_by_question(asked["message_id"])
    assert row is None
    for case in harness.state.desk_cases():
        assert case["question_message_id"] != asked["message_id"]
        assert case["closed_at"] is not None or case["question_message_id"] is None
    harness.close()


def test_dr02_failed_removal_notice_is_retried_and_listed(tmp_path: Path) -> None:
    harness = Harness(tmp_path)
    harness.fake.fail_send = {OWNER: _err(403, "Forbidden: bot was blocked by the user")}
    harness.say(MEMBER, "/forget_me", command=True, private=True)
    assert harness.state.open_removal_ids() == [MEMBER]
    harness.fake.fail_send = None
    harness.clock.advance(60)
    harness.bot.sweep()
    owner_texts = [item["text"] for item in harness.fake.delivered if item.get("chat_id") == OWNER]
    assert any(str(MEMBER) in text for text in owner_texts)
    harness.say(OWNER, "/status", command=True, private=True)
    status = [item["text"] for item in harness.fake.delivered if item.get("chat_id") == OWNER]
    assert any(str(MEMBER) in text and "Ошибок" in text for text in status)
    harness.close()


def test_dr01_send_gives_up_quickly_and_does_not_deliver_late_digest(tmp_path: Path) -> None:
    harness = Harness(tmp_path)
    harness.say(OTHER, "секретный текст участника для сводки")
    harness.fake.send_hook = lambda payload: _err(502, "bad")
    harness.say(MEMBER, "/missed", command=True, private=True)
    assert harness.clock.mono <= 16
    harness.fake.send_hook = None
    harness.fake.members[MEMBER] = {"status": "kicked"}
    harness.clock.advance(3 * 3600)
    harness.bot.sweep()
    late = [item for item in harness.fake.delivered if item.get("chat_id") == MEMBER]
    digest_late = [
        item
        for item in late
        if "секретный" in item.get("text", "") or "Пока вас не было" in item.get("text", "")
    ]
    assert digest_late == []
    harness.close()


def test_dr01b_long_retry_after_does_not_post_late_group_confirmation(tmp_path: Path) -> None:
    harness = Harness(tmp_path)
    harness.fake.send_hook = lambda payload: (
        _err(429, "Too Many Requests", retry_after=3600)
        if payload.get("chat_id") == CHAT
        else None
    )
    harness.say(MEMBER, "/stop", command=True)
    group = [
        item
        for item in harness.fake.delivered
        if item.get("chat_id") == CHAT and not item.get("ephemeral_message_parameters")
    ]
    assert group == []
    assert 3600 not in harness.clock.slept
    harness.close()


def test_dr03_every_call_has_a_timeout() -> None:
    seen: list[Any] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.extensions.get("timeout"))
        method = str(request.url.path).rsplit("/", 1)[-1]
        if method == "getUpdates":
            return _ok([])
        return _ok({"id": 1})

    client = TelegramClient(TOKEN, transport=httpx.MockTransport(handler), timeout=0.3)
    client.call("getMe")
    client.call("sendMessage", {"chat_id": MEMBER, "text": "x"})
    client.get_updates(None)
    client.close()
    assert seen
    assert all(item is not None for item in seen)
    for item in seen:
        if isinstance(item, dict):
            assert any(value is not None for value in item.values())


def test_dr03b_silent_peer_times_out() -> None:
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(5)
    client = TelegramClient(TOKEN, timeout=0.3, sleep=lambda _seconds: None)
    client._http.base_url = f"http://127.0.0.1:{server.getsockname()[1]}"
    thread = threading.Thread(
        target=lambda: _quiet_send(client),
        daemon=True,
    )
    thread.start()
    thread.join(3)
    hung = thread.is_alive()
    server.close()
    client.close()
    assert not hung


def _quiet_send(client: TelegramClient) -> None:
    with suppress(BaseException):
        client.call("sendMessage", {"chat_id": 1, "text": "x"})


def test_dr04_flood_limited_chat_does_not_stall_another_reply(tmp_path: Path) -> None:
    harness = Harness(tmp_path)

    def hook(payload: dict[str, Any]) -> httpx.Response | None:
        if payload.get("chat_id") == MEMBER:
            return _err(429, "Too Many Requests", retry_after=600)
        return None

    harness.fake.send_hook = hook
    harness.say(MEMBER, "/start", command=True, private=True)
    started = harness.clock.mono
    harness.say(OTHER, "/stop", command=True, ephemeral=True)
    ephemeral = [
        item for item in harness.fake.sent() if item.get("ephemeral_message_parameters")
    ]
    assert ephemeral
    assert harness.clock.mono - started <= 15
    assert 600 not in harness.clock.slept
    harness.close()


def test_get_updates_still_honours_retry_after() -> None:
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            return _err(429, "Too Many Requests", retry_after=3)
        return _ok([])

    clock = BotClock(T0)
    client = TelegramClient(
        TOKEN,
        transport=httpx.MockTransport(handler),
        sleep=clock.sleep,
        monotonic=clock.monotonic,
    )
    assert client.get_updates(None) == []
    client.close()
    assert clock.slept == [3.0]


def test_dr05_stranger_forget_me_does_not_flood_owner(tmp_path: Path) -> None:
    harness = Harness(tmp_path)
    for _ in range(50):
        harness.say(999, "/forget_me", command=True, private=True)
    owner = [item for item in harness.fake.sent() if item.get("chat_id") == OWNER]
    assert len(owner) <= 5
    harness.close()


def test_dr05b_anonymous_admin_replies_respect_group_limit(tmp_path: Path) -> None:
    harness = Harness(tmp_path)
    for _ in range(30):
        raw = _tg_message(harness._message, 1087968824, harness.clock.now(), "/missed")
        harness._message += 1
        raw["sender_chat"] = {"id": CHAT, "type": "supergroup"}
        _with_command(raw, "/missed")
        harness.push({"message": raw})
    group = [
        item
        for item in harness.fake.sent()
        if item.get("chat_id") == CHAT and not item.get("ephemeral_message_parameters")
    ]
    assert len(group) <= 1
    harness.close()


def test_dr06_start_maps_getchat_errors(tmp_path: Path) -> None:
    settings = BotSettings(
        token=TOKEN,
        allowed_chat_id=CHAT,
        owner_user_id=OWNER,
        state_path=tmp_path / "state.db",
        history_visible=True,
        owner_name="Владелец",
        announcement_date="12 января",
    )
    state = State(settings.state_path)
    state.record_consent("G-BOT", T0)

    def handler(request: httpx.Request) -> httpx.Response:
        method = str(request.url.path).rsplit("/", 1)[-1]
        if method == "getMe":
            return _ok({"id": 42, "can_read_all_group_messages": True})
        if method == "getChat":
            return _err(403, "Forbidden")
        return _ok(True)

    client = TelegramClient(TOKEN, transport=httpx.MockTransport(handler), sleep=lambda _s: None)
    with pytest.raises(SettingsError):
        start_checks(settings, client, state)
    client.close()
    state.close()


def test_dr06_owner_command_scope_failure_is_not_fatal(tmp_path: Path) -> None:
    settings = BotSettings(
        token=TOKEN,
        allowed_chat_id=CHAT,
        owner_user_id=OWNER,
        state_path=tmp_path / "state.db",
        history_visible=True,
        owner_name="Владелец",
        announcement_date="12 января",
    )

    def handler(request: httpx.Request) -> httpx.Response:
        method = str(request.url.path).rsplit("/", 1)[-1]
        payload = json.loads(request.content.decode() or "{}")
        if method == "setMyCommands" and payload.get("scope", {}).get("chat_id") == OWNER:
            return _err(400, "Bad Request: chat not found")
        return _ok(True)

    client = TelegramClient(TOKEN, transport=httpx.MockTransport(handler), sleep=lambda _s: None)
    register_commands(client, settings)
    client.close()


def test_e2e01_getupdates_403_does_not_escape_poll_loop(tmp_path: Path) -> None:
    harness = Harness(tmp_path)

    def updates(offset: int | None) -> list[dict[str, Any]]:
        raise TelegramError("Forbidden", status=403, error_code=403)

    harness.client.get_updates = updates  # type: ignore[method-assign]
    with pytest.raises(SettingsError, match="403"):
        poll_forever(harness.bot, harness.client, harness.state, harness.clock)
    harness.close()


def test_dr07_status_counts_failed_deliveries(tmp_path: Path) -> None:
    harness = Harness(tmp_path)
    harness.fake.fail_send = {
        MEMBER: _err(400, "Bad Request: can't parse entities"),
        OTHER: _err(400, "Bad Request: can't parse entities"),
    }
    harness.say(MEMBER, "/missed", command=True, private=True)
    harness.say(OTHER, "/missed", command=True, private=True)
    harness.say(OWNER, "/status", command=True, private=True)
    status = [item["text"] for item in harness.fake.sent() if item.get("chat_id") == OWNER]
    assert status
    assert "Ошибок: 0" not in status[-1]
    harness.close()


def _start_settings(tmp_path: Path, chat_id: int = CHAT) -> BotSettings:
    return BotSettings(
        token=TOKEN,
        allowed_chat_id=chat_id,
        owner_user_id=OWNER,
        state_path=tmp_path / "state.db",
        history_visible=True,
        owner_name="Владелец",
        announcement_date="12 января",
    )


def _start_handler(chat_id: int = CHAT) -> Any:
    def handler(request: httpx.Request) -> httpx.Response:
        method = str(request.url.path).rsplit("/", 1)[-1]
        if method == "getMe":
            return _ok({"id": 42, "can_read_all_group_messages": True})
        if method == "getChat":
            return _ok({"id": chat_id, "type": "supergroup"})
        if method == "getWebhookInfo":
            return _ok({"url": ""})
        if method == "getChatMember":
            return _ok({"status": "member"})
        return _ok(True)

    return handler


def test_dr10_state_of_another_chat_is_refused(tmp_path: Path) -> None:
    settings = _start_settings(tmp_path)
    state = State(settings.state_path)
    state.record_consent("G-BOT", T0)
    client = TelegramClient(
        TOKEN, transport=httpx.MockTransport(_start_handler()), sleep=lambda _s: None
    )
    start_checks(settings, client, state)
    client.close()
    other = _start_settings(tmp_path, chat_id=-1005555555555)
    client = TelegramClient(
        TOKEN,
        transport=httpx.MockTransport(_start_handler(-1005555555555)),
        sleep=lambda _s: None,
    )
    with pytest.raises(SettingsError, match="another chat|другому чату|ALLOWED_CHAT_ID"):
        start_checks(other, client, state)
    client.close()
    state.close()


def test_dr10_state_without_chat_adopts_current(tmp_path: Path) -> None:
    settings = _start_settings(tmp_path)
    state = State(settings.state_path)
    state.record_consent("G-BOT", T0)
    client = TelegramClient(
        TOKEN, transport=httpx.MockTransport(_start_handler()), sleep=lambda _s: None
    )
    start_checks(settings, client, state)
    assert state.get_setting("allowed_chat_id") == str(CHAT)
    start_checks(settings, client, state)
    client.close()
    state.close()


def test_dr11_signal_sets_stopped(tmp_path: Path) -> None:
    harness = Harness(tmp_path)
    from community_bot.__main__ import install_stop_signals

    install_stop_signals(harness.bot)
    previous = signal.getsignal(signal.SIGTERM)
    try:
        os.kill(os.getpid(), signal.SIGTERM)
        assert harness.bot.stop_requested
    finally:
        signal.signal(signal.SIGTERM, previous)
        harness.close()


def test_g01_duplicate_command_is_not_answered_twice(tmp_path: Path) -> None:
    harness = Harness(tmp_path)
    raw = _with_command(
        _tg_message(1, MEMBER, harness.clock.now(), "/privacy"),
        "/privacy",
    )
    raw["chat"] = {"id": MEMBER, "type": "private"}
    harness.push({"update_id": 7, "message": raw})
    first = len([item for item in harness.fake.sent() if item.get("chat_id") == MEMBER])
    harness.push({"update_id": 7, "message": raw})
    second = len([item for item in harness.fake.sent() if item.get("chat_id") == MEMBER])
    assert first == 1
    assert second == 1
    harness.close()


def test_g01_duplicate_plain_message_rebuilds_buffer(tmp_path: Path) -> None:
    harness = Harness(tmp_path)
    raw = _tg_message(3, OTHER, harness.clock.now(), "текст для восстановления памяти")
    harness.push({"update_id": 8, "message": raw})
    assert harness.buffer.get("3") is not None
    harness.buffer.hide("3")
    assert harness.buffer.get("3") is None
    harness.push({"update_id": 8, "message": raw})
    assert harness.buffer.get("3") is not None
    harness.close()


def test_g02_digest_limit_survives_restart(tmp_path: Path) -> None:
    harness = Harness(tmp_path)
    harness.say(OTHER, "сообщение для первой сводки здесь")
    harness.say(MEMBER, "/missed", command=True, private=True)
    first = [
        item
        for item in harness.fake.sent()
        if item.get("chat_id") == MEMBER
        and (
            "Пока вас не было" in item.get("text", "")
            or "Новых сообщений" in item.get("text", "")
        )
    ]
    assert first
    harness.restart(tmp_path)
    harness.say(MEMBER, "/missed", command=True, private=True)
    notices = [
        item
        for item in harness.fake.sent()
        if item.get("chat_id") == MEMBER and "Слишком часто" in item.get("text", "")
    ]
    second_digests = [
        item
        for item in harness.fake.sent()
        if item.get("chat_id") == MEMBER
        and (
            "Пока вас не было" in item.get("text", "")
            or "Новых сообщений" in item.get("text", "")
        )
    ]
    assert notices
    assert len(second_digests) == 1
    harness.close()


def test_g03_ephemeral_sends_count_toward_group_ceiling(tmp_path: Path) -> None:
    harness = Harness(tmp_path)
    harness.say(OTHER, "сообщение для многих сводок сразу")
    for index in range(22):
        user_id = 200 + index
        harness.fake.members[user_id] = {"status": "member"}
        harness.say(user_id, "/missed", command=True, ephemeral=True)
        harness.clock.advance(0.01)
    ephemeral = [
        item for item in harness.fake.sent() if item.get("ephemeral_message_parameters")
    ]
    assert len(ephemeral) <= 20
    harness.close()


def test_dr12_pending_deletion_survives_restart(tmp_path: Path) -> None:
    harness = Harness(tmp_path)
    harness.say(MEMBER, "/stop", command=True)
    group = [
        item
        for item in harness.fake.sent()
        if item.get("chat_id") == CHAT and not item.get("ephemeral_message_parameters")
    ]
    assert group
    harness.clock.advance(20)
    harness.restart(tmp_path)
    harness.clock.advance(50)
    harness.bot.sweep()
    assert "deleteMessage" in harness.fake.methods()
    harness.close()


def test_dr15_conflicts_across_polls_stop_the_client() -> None:
    calls = {"n": 0}
    clock = BotClock(T0)

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] % 2:
            clock.advance(3)
            return _err(409, "Conflict: terminated by other getUpdates request")
        clock.advance(5)
        return _ok([])

    client = TelegramClient(
        TOKEN,
        transport=httpx.MockTransport(handler),
        sleep=clock.sleep,
        monotonic=clock.monotonic,
    )
    stopped = False
    try:
        for _ in range(40):
            client.get_updates(None)
    except TelegramStop:
        stopped = True
    client.close()
    assert stopped
    assert clock.mono < 30 * 60


def test_dr16_uncertain_ephemeral_send_skips_fallback(tmp_path: Path) -> None:
    harness = Harness(tmp_path)
    harness.say(OTHER, "сообщение для эфемерной сводки тут")

    def hook(payload: dict[str, Any]) -> httpx.Response | None:
        if payload.get("ephemeral_message_parameters"):
            raise httpx.ReadTimeout("t")
        return None

    harness.fake.send_hook = hook
    harness.say(MEMBER, "/missed", command=True, ephemeral=True)
    group = [
        item
        for item in harness.fake.sent()
        if item.get("chat_id") == CHAT and not item.get("ephemeral_message_parameters")
    ]
    assert group == []
    harness.close()


def test_ac02_held_callback_is_answered_before_digest(tmp_path: Path) -> None:
    harness = Harness(tmp_path)
    harness.say(OTHER, "сообщение до нажатия кнопки тут")
    harness.bot.digest_held = True
    harness.push(
        {
            "callback_query": {
                "id": "cb-held",
                "data": "missed",
                "from": {"id": MEMBER, "is_bot": False, "first_name": "Анна"},
                "message": {"chat": {"id": CHAT, "type": "supergroup"}, "message_id": 3},
            }
        }
    )
    answers = [
        payload
        for method, payload in harness.fake.calls
        if method == "answerCallbackQuery" and payload.get("callback_query_id") == "cb-held"
    ]
    assert answers
    harness.close()


def test_ac08_failed_callback_digest_is_answered_once(tmp_path: Path) -> None:
    harness = Harness(tmp_path)
    harness.say(OTHER, "сообщение для отказа эфемерной сводки")
    harness.fake.refuse_ephemeral = True
    harness.push(
        {
            "callback_query": {
                "id": "cb-once",
                "data": "missed",
                "from": {"id": MEMBER, "is_bot": False, "first_name": "Анна"},
                "message": {"chat": {"id": CHAT, "type": "supergroup"}, "message_id": 3},
            }
        }
    )
    answers = [
        payload
        for method, payload in harness.fake.calls
        if method == "answerCallbackQuery" and payload.get("callback_query_id") == "cb-once"
    ]
    assert len(answers) == 1
    harness.close()


def test_sp04_private_unblock_does_not_leave_chat(tmp_path: Path) -> None:
    harness = Harness(tmp_path)
    harness.push(
        {
            "my_chat_member": {
                "chat": {"id": 777, "type": "private"},
                "new_chat_member": {"status": "member", "user": {"id": 42}},
            }
        }
    )
    assert "leaveChat" not in harness.fake.methods()
    harness.close()


def test_ac07_kicked_from_allowed_chat_stops_the_bot(tmp_path: Path) -> None:
    harness = Harness(tmp_path)
    harness.push(
        {
            "my_chat_member": {
                "chat": {"id": CHAT, "type": "supergroup"},
                "new_chat_member": {"status": "kicked", "user": {"id": 42}},
            }
        }
    )
    assert harness.bot.stopped
    harness.close()


def test_sp05_custom_existing_parent_is_not_chmodded(tmp_path: Path) -> None:
    parent = tmp_path / "shared"
    parent.mkdir()
    os.chmod(parent, 0o755)
    ensure_private_dir(parent)
    mode = stat.S_IMODE(parent.stat().st_mode)
    assert mode == 0o755


def test_sp05_created_directory_is_private(tmp_path: Path) -> None:
    created = tmp_path / "bot-owned"
    ensure_private_dir(created)
    mode = stat.S_IMODE(created.stat().st_mode)
    assert mode == 0o700
    assert HOME_DIR.name == ".hetaira-community-bot"


def test_sp03_privacy_mentions_question_excerpt() -> None:
    assert "отрывок" in ANNOUNCEMENT_DESK or "фрагмент" in ANNOUNCEMENT_DESK
    assert ANNOUNCEMENT_DESK in PRIVACY


def test_sp06_privacy_names_stored_number_tables() -> None:
    for needle in (
        "скрыт",
        "ответ",
        "помощник",
        "время сводки",
    ):
        assert needle in PRIVACY.lower() or needle in PRIVACY

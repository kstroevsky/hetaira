"""Public bot against an invented Telegram server. Never a real network."""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from typing import Any

import httpx
import pytest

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

"""Recheck regressions RC-01..RC-08 for the public bot and Desktop importer."""

from __future__ import annotations

import json
import os
import signal
import threading
import time
from pathlib import Path
from typing import Any

import httpx
import pytest
from test_community_bot_delivery import (
    CHAT,
    MEMBER,
    OTHER,
    OWNER,
    T0,
    Harness,
    _ok,
    _tg_message,
    _with_command,
)

from community_bot.__main__ import install_stop_signals, poll_forever
from community_bot.handlers import LIMIT_NOTICE, RESUME_TEXT, STOP_TEXT
from community_bot.telegram_client import TelegramClient
from community_bot.texts_ru import PRIVACY
from prometheus_observatory.importers.telegram import TelegramParser, _rich_message_plain

PLAN = Path(__file__).resolve().parents[2] / "docs" / "community-assistant-plan.md"


def _digestish(text: object) -> bool:
    value = str(text)
    return "Пока вас не было" in value or "Новых сообщений" in value


def _private_texts(harness: Harness, user_id: int) -> list[str]:
    return [
        str(item.get("text", ""))
        for item in harness.fake.sent()
        if item.get("chat_id") == user_id and not item.get("ephemeral_message_parameters")
    ]


def _write_export(tmp_path: Path, rich_message: dict[str, Any]) -> Path:
    path = tmp_path / "export.json"
    path.write_text(
        json.dumps(
            {
                "id": "chat-shapes",
                "name": "Вымышленный чат",
                "messages": [
                    {
                        "id": 1,
                        "type": "message",
                        "date": "2026-03-01T12:00:00",
                        "date_unixtime": "1772366400",
                        "from": "Анна",
                        "from_id": "user-anna",
                        "rich_message": rich_message,
                    }
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return path


def test_rc01_crash_before_digest_flush_replays_the_digest(tmp_path: Path) -> None:
    harness = Harness(tmp_path)
    harness.say(OTHER, "текст для сводки после падения")
    original = harness.bot.flush_digests

    def boom() -> None:
        raise RuntimeError("crash-before-flush")

    harness.bot.flush_digests = boom  # type: ignore[method-assign]
    with pytest.raises(RuntimeError, match="crash-before-flush"):
        harness.say(MEMBER, "/missed", command=True, ephemeral=True)
    missed_id = harness._update - 1
    assert harness.state.update_seen(missed_id) is False
    assert [item for item in harness.fake.sent() if _digestish(item.get("text"))] == []
    harness.bot.flush_digests = original  # type: ignore[method-assign]
    harness.restart(tmp_path)
    replay = {
        "message_id": 0,
        "date": int(harness.clock.now().timestamp()),
        "chat": {"id": CHAT, "type": "supergroup", "title": "t"},
        "from": {"id": MEMBER, "first_name": "M", "is_bot": False},
        "text": "/missed",
        "entities": [{"type": "bot_command", "offset": 0, "length": 7}],
        "ephemeral_message_id": 81,
    }
    harness.bot.handle_updates([{"update_id": missed_id, "message": replay}])
    after = [item for item in harness.fake.sent() if _digestish(item.get("text"))]
    assert after
    assert harness.state.update_seen(missed_id) is True
    harness.close()


def test_rc01_marked_plain_message_still_only_reingests(tmp_path: Path) -> None:
    harness = Harness(tmp_path)
    raw = harness.say(OTHER, "сообщение которое должно вернуться в память")
    update_id = harness._update - 1
    assert harness.state.update_seen(update_id) is True
    harness.restart(tmp_path)
    assert len(harness.buffer) == 0
    harness.bot.handle_updates([{"update_id": update_id, "message": raw}])
    texts = [item.text for item in harness.buffer.messages()]
    assert any("вернуться в память" in text for text in texts)
    harness.close()


def test_rc08_crash_after_digest_send_saves_marks_on_replay(tmp_path: Path) -> None:
    harness = Harness(tmp_path)
    other = harness.say(OTHER, "текст для сводки до падения записи")
    other_id = harness._update - 1
    original = harness.state.save_digest

    def boom(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("crash-after-send")

    harness.state.save_digest = boom  # type: ignore[method-assign]
    harness.say(MEMBER, "/missed", command=True, private=True)
    missed_id = harness._update - 1
    first = [item for item in harness.fake.sent() if item.get("chat_id") == MEMBER]
    assert first
    assert harness.state.digest_marks(MEMBER) == (None, None, None)
    assert harness.state.update_seen(missed_id) is False
    harness.state.save_digest = original  # type: ignore[method-assign]
    harness.restart(tmp_path)
    replay = _with_command(
        _tg_message(99, MEMBER, harness.clock.now(), "/missed"),
        "/missed",
    )
    replay["chat"] = {"id": MEMBER, "type": "private"}
    harness.bot.handle_updates(
        [
            {"update_id": other_id, "message": other},
            {"update_id": missed_id, "message": replay},
        ]
    )
    marks = harness.state.digest_marks(MEMBER)
    assert marks[2] is not None
    assert harness.state.update_seen(missed_id) is True
    harness.close()


def test_rc02_stop_confirmation_retries_after_hold_within_ten_minutes(
    tmp_path: Path,
) -> None:
    harness = Harness(tmp_path)
    harness.client._chat_limited_until[MEMBER] = harness.client._monotonic() + 30
    harness.say(MEMBER, "/stop", command=True, private=True)
    assert harness.state.opted_out(MEMBER) is True
    assert _private_texts(harness, MEMBER) == []
    harness.clock.advance(31)
    harness.client._chat_limited_until.pop(MEMBER, None)
    harness.bot.sweep()
    texts = _private_texts(harness, MEMBER)
    assert any(STOP_TEXT[:12] in text for text in texts)
    harness.bot.sweep()
    assert _private_texts(harness, MEMBER) == texts
    harness.close()


def test_rc02_held_stop_confirmation_is_dropped_after_ten_minutes(tmp_path: Path) -> None:
    harness = Harness(tmp_path)
    harness.client._chat_limited_until[MEMBER] = harness.client._monotonic() + 600
    harness.say(MEMBER, "/stop", command=True, private=True)
    harness.clock.advance(601)
    harness.client._chat_limited_until.pop(MEMBER, None)
    harness.bot.sweep()
    assert _private_texts(harness, MEMBER) == []
    assert harness.state.opted_out(MEMBER) is True
    harness.close()


def test_rc02_held_stop_confirmation_is_dropped_if_resume_already_happened(
    tmp_path: Path,
) -> None:
    harness = Harness(tmp_path)
    harness.client._chat_limited_until[MEMBER] = harness.client._monotonic() + 30
    harness.say(MEMBER, "/stop", command=True, private=True)
    harness.say(MEMBER, "/resume", command=True, private=True)
    assert harness.state.opted_out(MEMBER) is False
    harness.clock.advance(31)
    harness.client._chat_limited_until.pop(MEMBER, None)
    harness.bot.sweep()
    texts = _private_texts(harness, MEMBER)
    assert not any(STOP_TEXT[:12] in text for text in texts)
    harness.close()


def test_rc03_resume_and_unpause_are_confirmed_within_the_same_minute(
    tmp_path: Path,
) -> None:
    harness = Harness(tmp_path)
    harness.say(MEMBER, "/stop", command=True, private=True)
    harness.say(MEMBER, "/resume", command=True, private=True)
    texts = _private_texts(harness, MEMBER)
    assert any(STOP_TEXT[:12] in text for text in texts)
    assert any(RESUME_TEXT[:8] in text for text in texts)
    harness.say(OWNER, "/pause", command=True, private=True)
    harness.say(OWNER, "/unpause", command=True, private=True)
    owner = _private_texts(harness, OWNER)
    assert any("Пауза" in text for text in owner)
    assert any("Снова отвечаю" in text for text in owner)
    harness.close()


def test_rc03_repeating_the_same_private_command_stays_limited(tmp_path: Path) -> None:
    harness = Harness(tmp_path)
    harness.say(MEMBER, "/stop", command=True, private=True)
    harness.say(MEMBER, "/stop", command=True, private=True)
    texts = _private_texts(harness, MEMBER)
    assert sum(1 for text in texts if STOP_TEXT[:12] in text) == 1
    harness.close()


def _fill_group_minute(harness: Harness) -> None:
    for index in range(20):
        user_id = 1000 + index
        harness.fake.members[user_id] = {"status": "member"}
        harness.say(user_id, "/privacy", command=True, ephemeral=True)
        harness.clock.advance(1)


def test_rc04_group_cap_answers_callback_without_another_group_message(
    tmp_path: Path,
) -> None:
    harness = Harness(tmp_path)
    harness.say(OTHER, "текст чтобы сводка была не пустой")
    _fill_group_minute(harness)
    before_sends = len(harness.fake.sent())
    before_answers = [
        payload
        for method, payload in harness.fake.calls
        if method == "answerCallbackQuery"
    ]
    harness.push(
        {
            "callback_query": {
                "id": "cb-limit",
                "from": {"id": MEMBER, "is_bot": False, "first_name": "M"},
                "data": "missed",
                "chat_instance": "1",
                "message": {
                    "message_id": 40,
                    "date": int(harness.clock.now().timestamp()),
                    "chat": {"id": CHAT, "type": "supergroup"},
                },
            }
        }
    )
    answers = [
        payload
        for method, payload in harness.fake.calls
        if method == "answerCallbackQuery"
    ]
    assert len(answers) == len(before_answers) + 1
    assert answers[-1].get("callback_query_id") == "cb-limit"
    assert LIMIT_NOTICE[:8] in str(answers[-1].get("text", ""))
    assert len(harness.fake.sent()) == before_sends
    harness.close()


def test_rc04_group_cap_sends_private_notice_for_ephemeral_missed(
    tmp_path: Path,
) -> None:
    harness = Harness(tmp_path)
    harness.say(OTHER, "текст чтобы сводка была не пустой")
    _fill_group_minute(harness)
    before = list(harness.fake.sent())
    harness.say(MEMBER, "/missed", command=True, ephemeral=True)
    new = harness.fake.sent()[len(before) :]
    group = [
        item
        for item in new
        if item.get("chat_id") == CHAT or item.get("ephemeral_message_parameters")
    ]
    private = [item for item in new if item.get("chat_id") == MEMBER]
    assert group == []
    assert any(LIMIT_NOTICE[:8] in str(item.get("text", "")) for item in private)
    harness.close()


def test_rc05_desktop_and_bot_api_math_and_details_flatten(tmp_path: Path) -> None:
    desktop = {
        "rtl": False,
        "part": False,
        "blocks": [
            {
                "type": "paragraph",
                "text": {
                    "type": "concat",
                    "text": [
                        {"type": "plain", "text": "до "},
                        {"type": "math", "source": "E=mc^2"},
                    ],
                },
            },
            {"type": "math", "formula": "a^2+b^2"},
            {
                "type": "details",
                "title": {"type": "plain", "text": "Скрытый заголовок"},
                "open": False,
                "blocks": [
                    {
                        "type": "paragraph",
                        "text": {"type": "plain", "text": "тело"},
                    }
                ],
            },
        ],
    }
    desktop_text = _rich_message_plain(desktop)
    assert "E=mc^2" in desktop_text
    assert "a^2+b^2" in desktop_text
    assert "Скрытый заголовок" in desktop_text
    assert "тело" in desktop_text
    (parsed,) = TelegramParser().iter_messages(_write_export(tmp_path, desktop))
    assert "E=mc^2" in parsed.text
    assert "Скрытый заголовок" in parsed.text

    bot_api = {
        "blocks": [
            {"type": "mathematical_expression", "expression": "E=mc^2"},
            {
                "type": "paragraph",
                "text": {"type": "mathematical_expression", "expression": "x+y"},
            },
            {
                "type": "details",
                "summary": "Сводка",
                "blocks": [{"type": "paragraph", "text": "внутри"}],
            },
        ]
    }
    bot_text = _rich_message_plain(bot_api)
    assert "E=mc^2" in bot_text
    assert "x+y" in bot_text
    assert "Сводка" in bot_text
    assert "внутри" in bot_text


def test_rc06_privacy_and_plan_name_digest_send_times() -> None:
    lowered = PRIVACY.lower()
    assert "сводок" in lowered or "отправк" in lowered
    assert "digest_sends" in PLAN.read_text(encoding="utf-8")
    assert "сутки" in lowered or "день" in lowered or "дня" in lowered


def test_rc07_stop_aborts_long_poll_and_confirms_offset(tmp_path: Path) -> None:
    started = threading.Event()
    confirms: list[dict[str, Any]] = []
    polls = {"n": 0}
    holder: dict[str, TelegramClient] = {}

    class HoldTransport(httpx.BaseTransport):
        def handle_request(self, request: httpx.Request) -> httpx.Response:
            method = str(request.url.path).rsplit("/", 1)[-1]
            payload = json.loads(request.content.decode() or "{}")
            if method == "getUpdates":
                polls["n"] += 1
                if payload.get("timeout") == 0:
                    confirms.append(payload)
                    return _ok([])
                if polls["n"] == 1:
                    return _ok(
                        [
                            {
                                "update_id": 12,
                                "message": _tg_message(
                                    1,
                                    OTHER,
                                    T0,
                                    "текст до остановки",
                                ),
                            }
                        ]
                    )
                started.set()
                deadline = time.monotonic() + 20
                while time.monotonic() < deadline:
                    client = holder.get("client")
                    if client is not None and getattr(client, "_poll_aborted", False):
                        raise httpx.ReadError("poll aborted")
                    time.sleep(0.05)
                return _ok([])
            if method == "getChatMember":
                return _ok({"status": "member"})
            if method == "getChatAdministrators":
                return _ok([{"user": {"id": OWNER}}])
            return _ok(True)

    harness = Harness(tmp_path)
    harness.client.close()
    harness.client = TelegramClient(
        "123456:TESTTOKEN-not-real",
        transport=HoldTransport(),
        sleep=harness.clock.sleep,
        monotonic=harness.clock.monotonic,
    )
    holder["client"] = harness.client
    harness.bot.client = harness.client
    install_stop_signals(harness.bot)
    previous = signal.getsignal(signal.SIGTERM)

    def stop_later() -> None:
        assert started.wait(5)
        os.kill(os.getpid(), signal.SIGTERM)

    stopper = threading.Thread(target=stop_later, daemon=True)
    try:
        began = time.monotonic()
        stopper.start()
        poll_forever(harness.bot, harness.client, harness.state, harness.clock)
        elapsed = time.monotonic() - began
        assert elapsed < 8
        assert confirms
        assert confirms[-1].get("offset") == 13
        assert confirms[-1].get("timeout") == 0
    finally:
        harness.bot.stopped = True
        signal.signal(signal.SIGTERM, previous)
        stopper.join(1)
        harness.close()


def test_stop_signal_during_a_batch_still_handles_the_rest_of_it(tmp_path: Path) -> None:
    """A /stop behind the update in flight must run before the batch is confirmed."""
    harness = Harness(tmp_path)
    confirms: list[dict[str, Any]] = []
    served = {"batch": False, "signalled": False}
    batch = [
        {
            "update_id": update_id,
            "message": _with_command(
                {
                    **_tg_message(message_id, MEMBER, T0, text),
                    "chat": {"id": MEMBER, "type": "private"},
                },
                text,
            ),
        }
        for update_id, message_id, text in ((31, 1, "/privacy"), (32, 2, "/stop"))
    ]
    original = harness.fake.handler

    def handler(request: httpx.Request) -> httpx.Response:
        method = str(request.url.path).rsplit("/", 1)[-1]
        payload = json.loads(request.content.decode() or "{}")
        if method == "getUpdates":
            if payload.get("timeout") == 0:
                confirms.append(payload)
                return _ok([])
            if served["batch"]:
                return _ok([])
            served["batch"] = True
            return _ok(batch)
        if method == "sendMessage" and not served["signalled"]:
            served["signalled"] = True
            os.kill(os.getpid(), signal.SIGTERM)
        return original(request)

    harness.client._http._transport = httpx.MockTransport(handler)
    previous = signal.getsignal(signal.SIGTERM)
    install_stop_signals(harness.bot)
    try:
        poll_forever(harness.bot, harness.client, harness.state, harness.clock)
        assert served["signalled"]
        assert harness.state.opted_out(MEMBER) is True
        assert any(STOP_TEXT[:12] in text for text in _private_texts(harness, MEMBER))
        assert confirms[-1].get("offset") == 33
    finally:
        signal.signal(signal.SIGTERM, previous)
        harness.close()


@pytest.mark.parametrize("command", ["/resume", "/unpause"])
def test_resume_and_unpause_confirmations_survive_a_chat_hold(
    tmp_path: Path, command: str
) -> None:
    harness = Harness(tmp_path)
    user_id = MEMBER if command == "/resume" else OWNER
    expected = RESUME_TEXT[:8] if command == "/resume" else "Снова отвечаю"
    harness.client._chat_limited_until[user_id] = harness.client._monotonic() + 30
    harness.say(user_id, command, command=True, private=True)
    assert _private_texts(harness, user_id) == []
    harness.clock.advance(31)
    harness.client._chat_limited_until.pop(user_id, None)
    harness.bot.sweep()
    assert any(expected in text for text in _private_texts(harness, user_id))
    harness.close()


def test_one_held_confirmation_per_person_and_command(tmp_path: Path) -> None:
    harness = Harness(tmp_path)
    harness.client._chat_limited_until[MEMBER] = harness.client._monotonic() + 300
    harness.say(MEMBER, "/stop", command=True, private=True)
    harness.clock.advance(61)
    harness.say(MEMBER, "/stop", command=True, private=True)
    harness.clock.advance(300)
    harness.client._chat_limited_until.pop(MEMBER, None)
    harness.bot.sweep()
    stops = [text for text in _private_texts(harness, MEMBER) if STOP_TEXT[:12] in text]
    assert len(stops) == 1
    harness.close()


def test_plain_missed_at_the_group_ceiling_gets_the_private_notice(tmp_path: Path) -> None:
    harness = Harness(tmp_path)
    now = harness.clock.now()
    harness.bot._group_sends.extend([now] * 20)
    before = len(harness.fake.sent())
    harness.say(MEMBER, "/missed", command=True)
    new = harness.fake.sent()[before:]
    assert [item.get("chat_id") for item in new] == [MEMBER]
    assert new[0].get("text") == LIMIT_NOTICE
    harness.close()

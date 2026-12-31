"""Desk delivery and measurement honesty against an invented Telegram server."""

from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from test_community_bot import (
    MEMBER,
    OTHER,
    OWNER,
    Harness,
    _desk,
    _fill_closed_cases,
    _open_question,
    _ready_for_looks,
)

from community_bot.handlers import Bot


def _refuse_owner_sends(harness: Harness, status: int) -> None:
    original = harness.fake.handler

    def handler(request: httpx.Request) -> httpx.Response:
        method = str(request.url.path).rsplit("/", 1)[-1]
        payload = json.loads(request.content.decode() or "{}")
        if method == "sendMessage" and payload.get("chat_id") == OWNER:
            harness.fake.calls.append((method, payload))
            return httpx.Response(
                status,
                json={
                    "ok": False,
                    "error_code": status,
                    "description": "Forbidden: bot was blocked by the user"
                    if status == 403
                    else "Bad Request: message is too long",
                },
            )
        return original(request)

    harness.fake.handler = handler  # type: ignore[method-assign]
    harness.client._http._transport = httpx.MockTransport(handler)


def _timeout_owner_sends(harness: Harness) -> dict[str, bool]:
    flag = {"fail": True}
    original = harness.fake.handler

    def handler(request: httpx.Request) -> httpx.Response:
        method = str(request.url.path).rsplit("/", 1)[-1]
        if flag["fail"] and method == "sendMessage":
            raise httpx.ReadTimeout("lost")
        return original(request)

    harness.fake.handler = handler  # type: ignore[method-assign]
    harness.client._http._transport = httpx.MockTransport(handler)
    return flag


def _owner_notes(harness: Harness) -> list[str]:
    return [
        str(item.get("text", ""))
        for item in harness.fake.sent()
        if item.get("chat_id") == OWNER and "Прошло" not in str(item.get("text", ""))
    ]


def _reply(harness: Harness, asked: dict[str, Any]) -> None:
    harness.say(
        OTHER,
        "вот ответ на вопрос",
        reply_to_message={
            "message_id": asked["message_id"],
            "from": {"id": MEMBER, "first_name": "Анна"},
        },
    )


def _hint_arm(harness: Harness) -> None:
    harness.state.set_setting("desk_calibrated", "1")
    harness.bot.desk_coin = lambda: True


def test_undelivered_hint_stays_in_the_hint_arm(tmp_path: Path) -> None:
    """The coin decided the arm before the send, so delivery must not change it."""
    harness = _desk(tmp_path)
    _hint_arm(harness)
    _refuse_owner_sends(harness, 403)
    asked = _open_question(harness)
    _reply(harness, asked)
    harness.tick()
    row = harness.state.desk_case_by_question(asked["message_id"])
    assert row is not None
    assert row["arm"] == "hint"
    assert row["hinted_at"] is None
    assert row["answered_within_24h"] == 1
    harness.close()


@pytest.mark.parametrize("status", [400, 403])
def test_refused_hint_is_retried_only_a_few_times(tmp_path: Path, status: int) -> None:
    harness = _desk(tmp_path)
    _hint_arm(harness)
    _refuse_owner_sends(harness, status)
    _open_question(harness)
    for _ in range(10):
        harness.clock.advance(60)
        harness.tick()
    sends = [payload for method, payload in harness.fake.calls if method == "sendMessage"]
    assert len(sends) == 3
    row = harness.desk_rows()[0]
    assert row["hinted_at"] is None
    assert row["closed_at"] is None
    harness.close()


def test_reply_before_a_paused_hint_counts_in_the_hint_arm(tmp_path: Path) -> None:
    harness = _desk(tmp_path)
    _hint_arm(harness)
    asked = harness.say(MEMBER, "Подскажите кто знает где ключи от зала?")
    harness.state.insert_desk_case(
        question_message_id=asked["message_id"],
        asked_at=harness.clock.now(),
        arm="hint",
        suggested_user_ids="",
    )
    harness.state.set_paused(True)
    _reply(harness, asked)
    harness.tick()
    row = harness.state.desk_case_by_question(asked["message_id"])
    assert row is not None
    assert row["hinted_at"] is None
    assert row["answered_within_24h"] == 1
    harness.close()


def test_short_in_process_gap_keeps_an_open_desk_outcome(tmp_path: Path) -> None:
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
    _reply(harness, asked)
    harness.tick()
    closed = harness.state.desk_case_by_question(asked["message_id"])
    assert closed is not None
    assert closed["answered_within_24h"] == 1
    harness.close()


def test_in_process_gap_beyond_a_day_marks_the_outcome_unknown(tmp_path: Path) -> None:
    harness = _desk(tmp_path)
    asked = _open_question(harness)
    harness.clock.advance(25 * 3600)
    harness.tick()
    closed = harness.state.desk_case_by_question(asked["message_id"])
    assert closed is not None
    assert closed["closed_at"] is not None
    assert closed["answered_within_24h"] is None
    harness.close()


def test_restart_still_marks_an_open_outcome_unknown(tmp_path: Path) -> None:
    harness = _desk(tmp_path)
    asked = _open_question(harness)
    harness.bot.started_at = harness.clock.now()
    harness.clock.advance(3 * 60)
    restarted = Bot(
        harness.bot.config,
        harness.client,
        harness.buffer,
        harness.state,
        harness.clock,
        bot_username="missed_bot",
        bot_id=42,
        started_at=harness.clock.now(),
    )
    harness.bot = restarted
    harness.tick()
    closed = harness.state.desk_case_by_question(asked["message_id"])
    assert closed is not None
    assert closed["answered_within_24h"] is None
    harness.close()


def test_trimmed_buffer_marks_an_open_outcome_unknown(tmp_path: Path) -> None:
    harness = _desk(tmp_path)
    asked = _open_question(harness)
    harness.buffer.buffer_since = harness.clock.now() + timedelta(seconds=1)
    harness.clock.advance(60)
    harness.tick()
    closed = harness.state.desk_case_by_question(asked["message_id"])
    assert closed is not None
    assert closed["closed_at"] is not None
    assert closed["answered_within_24h"] is None
    harness.close()


def test_desk_result_notice_is_retried_after_a_lost_send(tmp_path: Path) -> None:
    harness = _desk(tmp_path)
    _ready_for_looks(harness)
    _fill_closed_cases(harness, 86, lambda arm, _index: 1 if arm == "hint" else 0)
    flag = _timeout_owner_sends(harness)
    harness.tick()
    assert harness.state.get_setting("desk_looked") == "86"
    assert _owner_notes(harness) == []
    flag["fail"] = False
    harness.clock.advance(60)
    harness.tick()
    notes = _owner_notes(harness)
    assert notes
    assert any("подсказ" in text.lower() or "ответ" in text.lower() for text in notes)
    harness.close()


def test_switch_off_notice_is_retried_after_the_desk_is_already_off(
    tmp_path: Path,
) -> None:
    harness = _desk(tmp_path)
    _ready_for_looks(harness)
    _fill_closed_cases(harness, 86, lambda arm, _index: 0 if arm == "hint" else 1)
    flag = _timeout_owner_sends(harness)
    harness.tick()
    assert harness.state.get_setting("desk_off") == "1"
    assert _owner_notes(harness) == []
    flag["fail"] = False
    harness.clock.advance(60)
    harness.tick()
    notes = _owner_notes(harness)
    assert any("выключ" in text.lower() for text in notes)
    harness.close()


def test_hold_arm_still_counts_when_no_hint_was_sent(tmp_path: Path) -> None:
    harness = _desk(tmp_path)
    harness.state.set_setting("desk_calibrated", "1")
    harness.bot.desk_coin = lambda: False
    asked = _open_question(harness)
    _reply(harness, asked)
    harness.tick()
    row = harness.state.desk_case_by_question(asked["message_id"])
    assert row is not None
    assert row["arm"] == "hold"
    assert row["hinted_at"] is None
    assert row["answered_within_24h"] == 1
    harness.close()

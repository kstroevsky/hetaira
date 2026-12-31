"""Private open-question hints for the owner. Silent unless G-DESK is recorded."""

from __future__ import annotations

import html
import json
import math
import random
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from statistics import NormalDist
from typing import Any
from zoneinfo import ZoneInfo

from chat_rules.helpers import suggest_helpers
from chat_rules.messages import ChatMessage, order_key
from chat_rules.questions import is_question
from chat_rules.text import excerpt, safe_name

from .config import BotConfig
from .state import State

WAIT = timedelta(minutes=60)
LOOK_EVERY = timedelta(minutes=1)
DAY_LIMIT = 3
NIGHT_START = 22
NIGHT_END = 9
CALIBRATION = timedelta(days=28)
FOLLOW = timedelta(hours=24)
LOOKS = (86, 172)
HINT_ATTEMPTS = 3
PENDING_NOTICE = "desk_pending_notice"
NOTICES = {
    "calibration_off": "Стол открытых вопросов выключен: калибровка не прошла.",
    "look_negative": "Стол открытых вопросов выключен: ответы реже приходили с подсказкой.",
    "look_positive": "Подсказки связаны с более частыми ответами. Стол остаётся включённым.",
    "look_unclear_second": "Стол открытых вопросов выключен: после второго взгляда разница неясна.",
    "look_unclear_first": "Первый взгляд неясен. Второй взгляд будет после 172 случаев.",
}
INTERVAL = 0.975
CALL = "call"
DONE = "done"
NOT_QUESTION = "not_question"
NOT_NEEDED = "not_needed"
MARKS = {
    "call": CALL,
    "done": DONE,
    "notq": NOT_QUESTION,
    "skip": NOT_NEEDED,
}
BUTTONS = (
    ("Позову сам(а)", "call"),
    ("Уже решено", "done"),
    ("Это не вопрос", "notq"),
    ("Не нужно", "skip"),
)
PROTOCOL = {
    "measure": "share of desk cases answered by another person's Reply within 24 hours",
    "arms": ["hint", "hold"],
    "skipped_excluded": True,
    "unknown_if_gap": True,
    "unknown_if_short_in_process_gap": False,
    "gap_loss_after_hours": 24,
    "unknown_if_restart": True,
    "unknown_if_buffer_trimmed": True,
    "keep_undelivered_hint_in_arm": True,
    "looks_after_cases": [86, 172],
    "interval": 0.975,
    "stop_if_second_look_includes_zero": True,
    "calibration_days": 28,
    "calibration_min_useful": 0.60,
    "calibration_max_not_question": 0.30,
    "negative_result": "switch the desk off and tell the owner",
    "positive_then_second": "do not take a second look after a positive first look",
    "calibration_off_silent": False,
    "tell_owner_each_result": True,
    "on_first_look_includes_zero": "tell the owner and wait for the second look",
    "on_second_look_positive": "keep the desk on and tell the owner",
}


def desk_allowed(config: BotConfig, state: State) -> bool:
    if not config.desk_enabled:
        return False
    if state.consent_at("G-DESK") is None:
        return False
    return state.get_setting("desk_off") != "1"


def tick(
    bot: Any | None = None,
    *,
    now: datetime | None = None,
    coin: Callable[[], bool] | None = None,
) -> None:
    if bot is None or bot.desk_held or bot.stopped:
        return
    run(bot, now=now or bot.now(), coin=coin or bot.desk_coin)


def run(bot: Any, *, now: datetime, coin: Callable[[], bool]) -> None:
    _flush_owner_notice(bot)
    if not desk_allowed(bot.config, bot.state):
        return
    last = _parse(bot.state.get_setting("desk_last_look_at"))
    started = bot.started_at
    restarted = last is not None and started is not None and last < started
    if last is not None and now - last < LOOK_EVERY and not restarted:
        _refresh_open(bot, now)
        return
    _ensure_protocol(bot.state, now)
    _note_gap(bot, now, last, restarted=restarted)
    bot.state.set_setting("desk_last_look_at", now.isoformat())
    _refresh_open(bot, now)
    if _in_night(now, bot.config.timezone):
        return
    _maybe_finish_calibration(bot, now)
    if not desk_allowed(bot.config, bot.state):
        return
    if not bot.state.paused():
        _open_cases(bot, now, coin)
        _send_pending(bot, now)
    _maybe_read_result(bot, now)


def handle_mark(bot: Any, user_id: int, data: str) -> str | None:
    if user_id != bot.config.owner_user_id:
        return None
    if not desk_allowed(bot.config, bot.state):
        return None
    parts = data.split(":")
    if len(parts) != 3 or parts[0] != "desk" or not parts[1].isdigit():
        return None
    mark = MARKS.get(parts[2])
    if mark is None:
        return None
    case_id = int(parts[1])
    row = bot.state.desk_case(case_id)
    if row is None:
        return None
    if row["owner_mark"]:
        return "Уже отмечено"
    if not bot.state.mark_desk_owner(case_id, mark):
        return "Уже отмечено"
    return "Записал"


def hint_html(
    *,
    text: str,
    media: str | None,
    link: str,
    minutes: int,
    helper_names: list[str],
) -> str:
    body = html.escape(excerpt(text, 120, media))
    href = html.escape(link, quote=True)
    lines = [
        f"{body} <a href=\"{href}\">→</a>",
        f"Прошло {minutes} мин.",
    ]
    if helper_names:
        names = ", ".join(html.escape(safe_name(name)) for name in helper_names)
        lines.append(f"Недавно писали: {names}")
    return "\n".join(lines)


def hint_markup(case_id: int) -> dict[str, Any]:
    return {
        "inline_keyboard": [
            [{"text": label, "callback_data": f"desk:{case_id}:{key}"}]
            for label, key in BUTTONS
        ]
    }


def answered_share_interval(
    hint_yes: int,
    hint_n: int,
    hold_yes: int,
    hold_n: int,
) -> tuple[float, float] | None:
    if hint_n <= 0 or hold_n <= 0:
        return None
    p_hint = hint_yes / hint_n
    p_hold = hold_yes / hold_n
    diff = p_hint - p_hold
    se = math.sqrt(p_hint * (1 - p_hint) / hint_n + p_hold * (1 - p_hold) / hold_n)
    z = NormalDist().inv_cdf(1 - (1 - INTERVAL) / 2)
    return diff - z * se, diff + z * se


def _ensure_protocol(state: State, now: datetime) -> None:
    stored = state.get_setting("desk_protocol")
    wanted = json.dumps(PROTOCOL, sort_keys=True)
    if stored != wanted:
        state.set_setting("desk_protocol", wanted)
    if state.get_setting("desk_started_at") is None:
        state.set_setting("desk_started_at", now.isoformat())


def _flush_owner_notice(bot: Any) -> None:
    key = bot.state.get_setting(PENDING_NOTICE) or ""
    text = NOTICES.get(key)
    if not text:
        return
    sent = bot._send_html(bot.config.owner_user_id, text)
    if sent is not None:
        bot.state.set_setting(PENDING_NOTICE, "")


def _queue_owner_notice(bot: Any, key: str) -> None:
    bot.state.set_setting(PENDING_NOTICE, key)
    _flush_owner_notice(bot)


def _switch_desk_off(bot: Any, notice: str) -> None:
    already = bot.state.get_setting("desk_off") == "1"
    bot.state.set_setting("desk_off", "1")
    if not already:
        _queue_owner_notice(bot, notice)


def _note_gap(
    bot: Any, now: datetime, last: datetime | None, *, restarted: bool = False
) -> None:
    lost_run = restarted or (last is not None and now - last > FOLLOW)
    for row in bot.state.desk_cases():
        if row["closed_at"] is not None:
            continue
        asked = _parse(row["asked_at"])
        if asked is None:
            continue
        origin = bot.started_at or bot.buffer.started_at
        trimmed = asked < bot.buffer.buffer_since and bot.buffer.buffer_since > origin
        missed = lost_run and asked <= now and (last is None or asked + FOLLOW >= last)
        if trimmed or missed:
            bot.state.close_desk_case(int(row["id"]), now, answered=None)


def _refresh_open(bot: Any, now: datetime) -> None:
    messages = bot.buffer.messages()
    replies = _replies(messages)
    opted = {str(user_id) for user_id in bot.state.opted_out_ids()}
    for row in bot.state.desk_cases():
        case_id = int(row["id"])
        asked = _parse(row["asked_at"])
        question_id = row["question_message_id"]
        if asked is None or not isinstance(question_id, int):
            continue
        question = bot.buffer.get(str(question_id))
        asker = question.message.sender if question is not None else None
        if asker and asker in opted:
            bot.state.close_desk_case(int(row["id"]), now, answered=row["answered_within_24h"])
            continue
        others = [
            item
            for item in replies.get(str(question_id), [])
            if item.sender != asker
        ]
        noted = bot.state.desk_reply_at(question_id)
        reply_times = [item.at for item in others]
        if noted is not None:
            reply_times.append(noted)
        if reply_times and row["closed_at"] is None:
            first = min(reply_times)
            answered = 1 if first <= asked + FOLLOW else 0
            bot.state.close_desk_case(int(row["id"]), now, answered=answered)
            continue
        if row["closed_at"] is not None:
            continue
        if now < asked + FOLLOW:
            if reply_times:
                bot.state.set_desk_answered(case_id, 1)
            continue
        if row["answered_within_24h"] is None and reply_times:
            bot.state.close_desk_case(int(row["id"]), now, answered=1)
        elif row["answered_within_24h"] is None:
            known = 0 if question is not None else None
            bot.state.close_desk_case(int(row["id"]), now, answered=known)
        else:
            bot.state.close_desk_case(int(row["id"]), now, answered=int(row["answered_within_24h"]))


def _open_cases(bot: Any, now: datetime, coin: Callable[[], bool]) -> None:
    messages = bot.buffer.messages()
    replies = _replies(messages)
    opted = {str(user_id) for user_id in bot.state.opted_out_ids()}
    known = {
        int(row["question_message_id"])
        for row in bot.state.desk_cases()
        if isinstance(row["question_message_id"], int)
    }
    ready: list[ChatMessage] = []
    for message in messages:
        if not message.id.isdigit() or int(message.id) in known:
            continue
        noted = bot.state.desk_reply_at(int(message.id)) is not None
        if not _eligible(
            message, messages, replies, opted, now, bot.config.timezone, noted=noted
        ):
            continue
        ready.append(message)
    ready.sort(key=order_key, reverse=True)
    remaining = DAY_LIMIT - _opened_today(bot.state, now, bot.config.timezone)
    calibration = _in_calibration(bot.state, now)
    for message in ready:
        question_id = int(message.id)
        if remaining <= 0:
            bot.state.insert_desk_case(
                question_message_id=question_id,
                asked_at=message.at,
                arm="skipped",
                suggested_user_ids="",
            )
            continue
        helpers = _helpers(message, messages, opted)
        arm = "calibration" if calibration else "hint" if coin() else "hold"
        bot.state.insert_desk_case(
            question_message_id=question_id,
            asked_at=message.at,
            arm=arm,
            suggested_user_ids=",".join(helpers),
        )
        _note_opened(bot.state, now, bot.config.timezone)
        remaining -= 1


def _send_pending(bot: Any, now: datetime) -> None:
    failed: dict[int, int] = bot.__dict__.setdefault("desk_hint_failures", {})
    if bot.state.paused() or _in_night(now, bot.config.timezone):
        return
    names = bot.buffer.names()
    for row in bot.state.desk_cases():
        if row["arm"] not in {"calibration", "hint"}:
            continue
        if row["hinted_at"] is not None or row["closed_at"] is not None:
            continue
        if failed.get(int(row["id"]), 0) >= HINT_ATTEMPTS:
            continue
        question_id = row["question_message_id"]
        asked = _parse(row["asked_at"])
        if not isinstance(question_id, int) or asked is None:
            continue
        item = bot.buffer.get(str(question_id))
        if item is None:
            continue
        if item.message.sender and bot.state.opted_out(int(item.message.sender)):
            bot.state.close_desk_case(int(row["id"]), now, answered=None)
            continue
        helper_ids = [part for part in str(row["suggested_user_ids"] or "").split(",") if part]
        helper_names = [
            names.get(helper, "Участник")
            for helper in helper_ids
            if helper.isdigit() and not bot.state.opted_out(int(helper))
        ]
        minutes = max(int((now - asked).total_seconds() // 60), 0)
        text = hint_html(
            text=item.message.text,
            media=item.message.media,
            link=bot._link(str(question_id)),
            minutes=minutes,
            helper_names=helper_names[:3],
        )
        sent = bot._send_html(
            bot.config.owner_user_id,
            text,
            reply_markup=hint_markup(int(row["id"])),
            retry_if=lambda: (
                not bot.state.paused() and not _in_night(bot.now(), bot.config.timezone)
            ),
        )
        if sent or bot.send_uncertain:
            bot.state.mark_desk_hinted(int(row["id"]), bot.now())
            bot.state.log_action(
                at=now,
                kind="desk_hint",
                message_id=question_id,
                result=row["arm"],
            )
            continue
        if bot.state.paused() or _in_night(bot.now(), bot.config.timezone):
            continue
        # The case keeps its arm and its outcome is still measured; hinted_at
        # stays empty. Only the retries stop.
        failed[int(row["id"])] = failed.get(int(row["id"]), 0) + 1


def _maybe_finish_calibration(bot: Any, now: datetime) -> None:
    if bot.state.get_setting("desk_calibrated") == "1":
        return
    started = _parse(bot.state.get_setting("desk_started_at"))
    if started is None or now < started + CALIBRATION:
        return
    rows = [row for row in bot.state.desk_cases() if row["arm"] == "calibration"]
    hinted = [row for row in rows if row["hinted_at"] is not None]
    if not hinted:
        _switch_desk_off(bot, "calibration_off")
        return
    useful = sum(1 for row in hinted if row["owner_mark"] in {CALL, DONE})
    not_question = sum(1 for row in hinted if row["owner_mark"] == NOT_QUESTION)
    if useful / len(hinted) < 0.60 or not_question / len(hinted) > 0.30:
        _switch_desk_off(bot, "calibration_off")
        return
    bot.state.set_setting("desk_calibrated", "1")


def _maybe_read_result(bot: Any, now: datetime) -> None:
    if bot.state.get_setting("desk_calibrated") != "1":
        return
    tally = bot.state.desk_outcome_tally()
    archived = tally["hint_n"] + tally["hold_n"]
    known = []
    for row in bot.state.desk_cases():
        if row["arm"] not in {"hint", "hold"}:
            continue
        if row["answered_within_24h"] is not None:
            known.append(row)
        elif row["closed_at"] is None:
            # Answered cases close early; reading past an open one would favour them.
            break
    looked = bot.state.get_setting("desk_looked") or ""
    for point in LOOKS:
        key = str(point)
        if point == LOOKS[-1] and _first_look_was_positive(bot.state):
            continue
        if archived + len(known) < point or key in looked.split(","):
            continue
        need_live = max(point - archived, 0)
        sample = known[:need_live]
        hint_rows = [row for row in sample if row["arm"] == "hint"]
        hold_rows = [row for row in sample if row["arm"] == "hold"]
        interval = answered_share_interval(
            tally["hint_yes"] + sum(int(row["answered_within_24h"]) for row in hint_rows),
            tally["hint_n"] + len(hint_rows),
            tally["hold_yes"] + sum(int(row["answered_within_24h"]) for row in hold_rows),
            tally["hold_n"] + len(hold_rows),
        )
        looked = ",".join(part for part in [*looked.split(","), key] if part)
        bot.state.set_setting("desk_looked", looked)
        if interval is None:
            continue
        low, high = interval
        bot.state.set_setting(
            f"desk_interval_{point}",
            json.dumps({"low": low, "high": high, "n": point}, sort_keys=True),
        )
        if high < 0:
            _switch_desk_off(bot, "look_negative")
        elif low > 0:
            _queue_owner_notice(bot, "look_positive")
        elif point == LOOKS[-1]:
            _switch_desk_off(bot, "look_unclear_second")
        else:
            _queue_owner_notice(bot, "look_unclear_first")
        break


def _first_look_was_positive(state: State) -> bool:
    raw = state.get_setting("desk_interval_86")
    if not raw:
        return False
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return False
    low = data.get("low")
    return isinstance(low, (int, float)) and low > 0


def _eligible(
    question: ChatMessage,
    messages: list[ChatMessage],
    replies: dict[str, list[ChatMessage]],
    opted: set[str],
    now: datetime,
    timezone: str,
    *,
    noted: bool = False,
) -> bool:
    if not question.sender or not question.sender.isdigit():
        return False
    if question.sender in opted:
        return False
    if not is_question(question.text, forwarded=question.forwarded):
        return False
    if now < question.at + WAIT or now >= question.at + FOLLOW:
        return False
    if _asked_at_night(question.at, timezone) and _in_night(now, timezone):
        return False
    if _asked_at_night(question.at, timezone) and now < _morning_after(question.at, timezone):
        return False
    if any(reply.sender != question.sender for reply in replies.get(question.id, [])):
        return False
    if noted:
        return False
    window_end = question.at + WAIT
    for message in messages:
        if message.sender != question.sender or message.id == question.id:
            continue
        if question.at <= message.at <= window_end:
            return False
    return True


def _helpers(question: ChatMessage, messages: list[ChatMessage], opted: set[str]) -> list[str]:
    found = suggest_helpers(question.sender, messages, frozenset(opted), question.at, 3)
    return [person for person in found if person.isdigit()]


def _replies(messages: list[ChatMessage]) -> dict[str, list[ChatMessage]]:
    found: dict[str, list[ChatMessage]] = {}
    for message in messages:
        if message.reply_to:
            found.setdefault(message.reply_to, []).append(message)
    return found


def _day_key(now: datetime, timezone: str) -> str:
    return now.astimezone(ZoneInfo(timezone)).date().isoformat()


def _opened_today(state: State, now: datetime, timezone: str) -> int:
    day = _day_key(now, timezone)
    if state.get_setting("desk_open_day") != day:
        return 0
    raw = state.get_setting("desk_open_count") or "0"
    return int(raw) if raw.isdigit() else 0


def _note_opened(state: State, now: datetime, timezone: str) -> None:
    day = _day_key(now, timezone)
    count = _opened_today(state, now, timezone) + 1
    state.set_setting("desk_open_day", day)
    state.set_setting("desk_open_count", str(count))


def _in_calibration(state: State, now: datetime) -> bool:
    if state.get_setting("desk_calibrated") == "1":
        return False
    started = _parse(state.get_setting("desk_started_at"))
    return started is None or now < started + CALIBRATION


def _in_night(now: datetime, timezone: str) -> bool:
    hour = now.astimezone(ZoneInfo(timezone)).hour
    return hour >= NIGHT_START or hour < NIGHT_END


def _asked_at_night(asked_at: datetime, timezone: str) -> bool:
    return _in_night(asked_at, timezone)


def _morning_after(asked_at: datetime, timezone: str) -> datetime:
    zone = ZoneInfo(timezone)
    local = asked_at.astimezone(zone)
    morning = local.replace(hour=NIGHT_END, minute=0, second=0, microsecond=0)
    if local.hour >= NIGHT_START:
        morning = morning + timedelta(days=1)
    return morning.astimezone(UTC)


def _parse(value: object) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def default_coin() -> bool:
    return random.SystemRandom().random() < 0.5

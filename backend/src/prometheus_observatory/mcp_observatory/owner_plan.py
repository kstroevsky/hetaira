"""The owner's plan as facts for the read-only ``review_owner_plan`` tool."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import inspect, select
from sqlalchemy.orm import Session

from ..models import OwnerGoal, OwnerProfile, OwnerStep, Participant, now_utc
from ..owner_assistant import GOAL_STEPS, week_start
from ..owner_report import (
    ATTENTION_NOTE,
    QUESTION_NOTE,
    WINDOW,
    OwnerAssistantConflict,
    load_archive,
    owner_scope,
    position,
    read_replay,
    warnings_for,
)
from .packer import FactSkeleton, sanitize_inline_label
from .session_state import ObservatorySessionState

_TABLES = ("owner_profiles", "owner_goals", "owner_steps", "excluded_people")
NOT_MIGRATED = (
    "Таблиц личного плана ещё нет. Обновите базу командой alembic upgrade head "
    "и откройте «Мой план» в Hetaira."
)
NO_PROFILE = (
    "Личный план ещё не создан. Откройте в Hetaira раздел «Участники» и нажмите «Мой план»."
)
GOALS = {
    "known_by_more": "знакомиться с большим числом людей",
    "helpful": "быть полезным",
    "admin_path": "путь к роли администратора",
    "welcome_people": "встречать новых людей",
    "custom": "своя цель",
}
STATES = {
    "proposed": "предложен",
    "accepted": "принят",
    "done": "сделан",
    "skipped": "пропущен",
}


def _number(value: float | int | None) -> float | int | None:
    if value is None or isinstance(value, int):
        return value
    return round(float(value), 1)


def _shown(value: float | int | None) -> str:
    if value is None:
        return "н/д"
    return str(value) if isinstance(value, int) else f"{value:.1f}"


def _value(key: str, entry: dict[str, Any]) -> tuple[dict[str, Any], str]:
    value = entry["value"]
    value = _number(value * 100 if key == "reply_share" and value is not None else value)
    data: dict[str, Any] = {"value": value, "count": entry["count"]}
    if entry["cases"] is not None:
        data["cases"] = entry["cases"]
    text = _shown(value)
    if entry["cases"] is not None:
        counts = f"{entry['count']} из {entry['cases']}"
        text = counts if value is None else f"{text} ({counts})"
    return data, text


def owner_plan_skeleton(
    session: Session,
    state: ObservatorySessionState,
    corpus_id: str,
    snapshot_id: str,
    today: datetime | None = None,
) -> FactSkeleton | str:
    """The facts of the plan, or a text that says what to do first."""
    inspector = inspect(session.connection())
    if not all(inspector.has_table(name) for name in _TABLES):
        return NOT_MIGRATED
    profile = session.scalar(select(OwnerProfile).where(OwnerProfile.corpus_id == corpus_id))
    if profile is None:
        return NO_PROFILE
    try:
        scope = owner_scope(session, profile)
    except OwnerAssistantConflict as error:
        return error.message
    today = today or now_utc()
    archive = load_archive(session, scope, snapshot_id)
    replay = read_replay(corpus_id, snapshot_id=snapshot_id)
    def aliases(ids: list[str]) -> list[str]:
        wanted = [pid for pid in ids if pid not in scope.excluded]
        if not wanted:
            return []
        names = {
            pid: name
            for pid, name in session.execute(
                select(Participant.id, Participant.display_name).where(
                    Participant.corpus_id == corpus_id, Participant.id.in_(wanted)
                )
            )
        }
        return [
            state.bind_participant(
                corpus_id=corpus_id, participant_id=pid, display_name=names[pid]
            ).alias
            for pid in wanted
            if pid in names
        ]

    found = aliases([scope.me])
    if not found:
        return NO_PROFILE
    owner = found[0]
    last = archive.now.date().isoformat() if archive.now else ""
    facts = [f"Последнее сообщение в архиве: {last or 'нет сообщений'}. Владелец плана: {owner}."]
    untrusted: set[str] = set()
    allowed: set[str] = set()

    def own_text(text: str | None, limit: int) -> str:
        cleaned = sanitize_inline_label(text or "", max_chars=limit)
        if cleaned:
            untrusted.add(cleaned)
        return cleaned

    goal = session.scalar(
        select(OwnerGoal).where(OwnerGoal.corpus_id == corpus_id, OwnerGoal.status == "active")
    )
    goal_data: dict[str, Any] = {}
    steps_data: list[dict[str, Any]] = []
    week = week_start(today, profile.timezone)
    if goal is None:
        facts.append("Активной цели нет.")
    else:
        goal_data = {"kind": goal.kind, "label": GOALS.get(goal.kind, goal.kind)}
        line = f"Цель: {goal_data['label']}"
        if goal.text:
            goal_data["text"] = own_text(goal.text, 120)
            line += f" — «{goal_data['text']}»"
        facts.append(line + ".")
        order = {kind: index for index, kind in enumerate(GOAL_STEPS.get(goal.kind, ()))}
        steps = sorted(
            session.scalars(
                select(OwnerStep).where(
                    OwnerStep.corpus_id == corpus_id,
                    OwnerStep.goal_id == goal.id,
                    OwnerStep.week_start == week,
                )
            ),
            key=lambda step: (order.get(step.kind, len(order)), step.kind),
        )
        if not steps:
            facts.append(f"На неделю с {week.isoformat()} шагов пока нет.")
        for step in steps:
            then = own_text(step.then_text, 120)
            text = f"{step.if_text} {then}"
            facts.append(f"Шаг ({STATES.get(step.state, step.state)}): {text}")
            cautions = []
            for reason in step.reasons or []:
                reason_text = sanitize_inline_label(str(reason.get("text", "")), max_chars=200)
                if reason.get("kind") == "caution":
                    cautions.append(reason_text)
                    facts.append(f"Осторожно: {reason_text}")
                else:
                    facts.append(f"Причина: {reason_text}")
            candidates = aliases(list(step.candidates or []))
            entry: dict[str, Any] = {
                "kind": step.kind,
                "state": step.state,
                "cautions": cautions,
                "candidates": candidates,
            }
            if candidates:
                facts.append(f"Предложенные собеседники: {', '.join(candidates)}.")
            steps_data.append(entry)

    table = position(archive)
    rows = []
    facts.append(f"Положение за последние {WINDOW.days} дней архива:")
    for measure in table["measures"]:
        key = measure["key"]
        mine, mine_text = _value(key, measure["mine"])
        earlier, earlier_text = _value(key, measure["earlier"])
        label = measure["label"] + (", %" if key == "reply_share" else "")
        row: dict[str, Any] = {"key": key, "mine": mine, "earlier": earlier}
        line = f"{label}: {mine_text}; раньше {earlier_text}"
        group = measure["group"]
        if group is not None:
            scale = 100 if key == "reply_share" else 1
            row["group"] = {
                name: _number(group[name] * scale) for name in ("median", "q1", "q3")
            }
            row["group"]["people"] = group["people"]
            g = row["group"]
            line += (
                f"; у других {_shown(g['median'])} ({_shown(g['q1'])}–{_shown(g['q3'])}, "
                f"людей {g['people']})"
            )
        facts.append(line + ".")
        for part in (mine, earlier, row.get("group", {})):
            for value in part.values():
                if value is not None:
                    allowed.add(str(value))
        rows.append(row)
    if table["group_note"]:
        facts.append(f"Сравнение с другими: {table['group_note']}.")

    warnings = [item["text"] for item in warnings_for(archive, replay, today)]
    facts[1:1] = warnings
    return FactSkeleton(
        title="Мой план",
        corpus_id=corpus_id,
        snapshot_id=snapshot_id,
        facts=facts,
        untrusted_strings=untrusted,
        extra_allowed_numbers=allowed,
        limitations=[ATTENTION_NOTE, QUESTION_NOTE],
        verified_summary_rail=facts[0],
        structured_payload={
            "archive_last_date": last,
            "owner": owner,
            "week_start": week.isoformat(),
            "goal": goal_data,
            "steps": steps_data,
            "position": rows,
        },
    )

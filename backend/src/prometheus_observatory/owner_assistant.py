"""The owner's profile, goals and weekly steps."""

from __future__ import annotations

import unicodedata
from collections.abc import Callable, Mapping
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .excluded_people import as_utc, list_excluded_ids
from .models import (
    Corpus,
    OwnerGoal,
    OwnerProfile,
    OwnerStep,
    Participant,
    ParticipantIdentity,
    new_id,
    now_utc,
)

GOAL_KINDS = ("known_by_more", "helpful", "admin_path", "welcome_people", "custom")
STEP_STATES = ("proposed", "accepted", "done", "skipped")
STEP_CHANGES = {
    "proposed": frozenset({"accepted", "skipped"}),
    "accepted": frozenset({"done", "skipped"}),
}
TEXT_LIMIT = 500
SHARED_WORK_LIMIT = 200
SHARED_WORK_QUESTION = "Какое одно полезное дело для чата вы закончите на этой неделе?"
SHARED_WORK_PREFIX = "то я сделаю: "
BOT_ENDINGS = ("bot", "бот")


class _OwnerAssistantError(Exception):
    def __init__(self, code: str, message: str | None = None, **extra: Any) -> None:
        super().__init__(message or code)
        self.code = code
        self.message = message or code
        self.extra = extra


class OwnerAssistantNotFound(_OwnerAssistantError, LookupError):
    pass


class OwnerAssistantConflict(_OwnerAssistantError, RuntimeError):
    pass


class OwnerAssistantInvalid(_OwnerAssistantError, ValueError):
    pass


def profile_missing() -> OwnerAssistantConflict:
    return OwnerAssistantConflict(
        "assistant_profile_missing", "Сначала отметьте, кто вы в этом чате."
    )


def excluded_participants(session: Session, corpus_id: str) -> frozenset[str]:
    excluded = list_excluded_ids(session)
    if not excluded:
        return frozenset()
    return frozenset(
        session.scalars(
            select(ParticipantIdentity.participant_id).where(
                ParticipantIdentity.corpus_id == corpus_id,
                ParticipantIdentity.external_id.in_(sorted(excluded)),
            )
        )
    )


def _clean(value: str | None, limit: int, field: str) -> str | None:
    if value is None:
        return None
    cleaned = unicodedata.normalize("NFC", value).strip()
    if "\x00" in cleaned:
        raise OwnerAssistantInvalid(
            f"assistant_{field}_invalid", "В тексте есть недопустимый знак."
        )
    if len(cleaned) > limit:
        raise OwnerAssistantInvalid(
            f"assistant_{field}_too_long", f"Текст длиннее {limit} знаков."
        )
    return cleaned or None


def _shared_work(step: OwnerStep) -> str | None:
    if step.kind != "shared_work" or not step.then_text.startswith(SHARED_WORK_PREFIX):
        return None
    return step.then_text.removeprefix(SHARED_WORK_PREFIX) or None


def _shared_work_then(text: str | None) -> str:
    return f"{SHARED_WORK_PREFIX}{text}" if text else SHARED_WORK_QUESTION


class OwnerAssistantService:
    def __init__(self, session: Session, *, clock: Callable[[], datetime] = now_utc) -> None:
        self.session = session
        self.clock = clock

    # Profile

    def get_profile(self, corpus_id: str) -> dict[str, Any]:
        self._corpus(corpus_id)
        profile = self._profile(corpus_id)
        if profile is None:
            raise OwnerAssistantNotFound(
                "assistant_profile_missing",
                "Профиль ещё не создан.",
                suggested_ignored=self.suggested_ignored(corpus_id),
            )
        return self._profile_read(profile)

    def suggested_ignored(
        self, corpus_id: str, owner_id: str | None = None
    ) -> list[dict[str, str]]:
        hidden = excluded_participants(self.session, corpus_id)
        rows = self.session.execute(
            select(Participant.id, Participant.display_name)
            .where(Participant.corpus_id == corpus_id)
            .order_by(Participant.display_name, Participant.id)
        )
        return [
            {"participant_id": pid, "display_name": name}
            for pid, name in rows
            if pid != owner_id
            and pid not in hidden
            and unicodedata.normalize("NFC", name).strip().casefold().endswith(BOT_ENDINGS)
        ]

    def save_profile(
        self,
        corpus_id: str,
        *,
        participant_id: str,
        include_linked_accounts: bool = True,
        ignored_participant_ids: list[str] | tuple[str, ...] = (),
        timezone: str = "UTC",
    ) -> dict[str, Any]:
        self._corpus(corpus_id)
        ignored = list(dict.fromkeys(ignored_participant_ids))
        known = self._names(corpus_id, [participant_id, *ignored])
        if participant_id not in known or any(pid not in known for pid in ignored):
            raise OwnerAssistantNotFound(
                "assistant_participant_not_found", "Участник не найден в этом архиве."
            )
        if participant_id in ignored:
            raise OwnerAssistantInvalid(
                "assistant_owner_ignored", "Нельзя исключить из подсчёта самого себя."
            )
        hidden = excluded_participants(self.session, corpus_id)
        if participant_id in hidden or any(pid in hidden for pid in ignored):
            raise OwnerAssistantInvalid(
                "assistant_participant_excluded", "Этот участник исключён из архивов."
            )
        _zone(timezone)
        profile = self._profile(corpus_id)
        if profile is None:
            profile = OwnerProfile(id=new_id(), corpus_id=corpus_id)
            self.session.add(profile)
        profile.participant_id = participant_id
        profile.include_linked_accounts = include_linked_accounts
        profile.ignored_participant_ids = ignored
        profile.timezone = timezone
        profile.updated_at = now_utc()
        self._commit("assistant_profile_conflict")
        return self._profile_read(profile)

    def delete_profile(self, corpus_id: str) -> None:
        self._corpus(corpus_id)
        if self._profile(corpus_id) is None:
            raise OwnerAssistantNotFound("assistant_profile_missing", "Профиль ещё не создан.")
        for model in (OwnerStep, OwnerGoal, OwnerProfile):
            self.session.execute(delete(model).where(model.corpus_id == corpus_id))
        self.session.commit()

    # Goals

    def list_goals(self, corpus_id: str) -> list[dict[str, Any]]:
        self._corpus(corpus_id)
        goals = self.session.scalars(
            select(OwnerGoal)
            .where(OwnerGoal.corpus_id == corpus_id)
            .order_by(OwnerGoal.created_at.desc(), OwnerGoal.id.desc())
        )
        return [_goal_read(goal) for goal in goals]

    def create_goal(self, corpus_id: str, *, kind: str, text: str | None = None) -> dict[str, Any]:
        self._corpus(corpus_id)
        if self._profile(corpus_id) is None:
            raise profile_missing()
        if kind not in GOAL_KINDS:
            raise OwnerAssistantInvalid("assistant_goal_kind_invalid", "Неизвестная цель.")
        cleaned = _clean(text, TEXT_LIMIT, "goal_text")
        if kind == "custom" and cleaned is None:
            raise OwnerAssistantInvalid("assistant_goal_text_missing", "Опишите свою цель.")
        if self._active_goal(corpus_id) is not None:
            raise OwnerAssistantConflict(
                "assistant_goal_active", "Уже есть активная цель. Сначала закройте её."
            )
        goal = OwnerGoal(id=new_id(), corpus_id=corpus_id, kind=kind, text=cleaned)
        self.session.add(goal)
        self._commit("assistant_goal_active")
        return _goal_read(goal)

    def close_goal(self, corpus_id: str, goal_id: str, status: str = "closed") -> dict[str, Any]:
        goal = self._goal(corpus_id, goal_id)
        if status != "closed":
            raise OwnerAssistantConflict(
                "assistant_goal_status_invalid", "Цель можно только закрыть."
            )
        if goal.status == "closed":
            raise OwnerAssistantConflict("assistant_goal_closed", "Цель уже закрыта.")
        moment = self.clock()
        goal.status = "closed"
        goal.closed_at = moment
        for step in self.session.scalars(
            select(OwnerStep).where(
                OwnerStep.corpus_id == corpus_id,
                OwnerStep.goal_id == goal.id,
                OwnerStep.state == "proposed",
            )
        ):
            _move(step, "skipped", moment)
        self.session.commit()
        return _goal_read(goal)

    # Steps

    def list_steps(self, corpus_id: str, limit: int = 30) -> list[dict[str, Any]]:
        self._corpus(corpus_id)
        if not 1 <= limit <= 100:
            raise OwnerAssistantInvalid("assistant_limit_invalid", "limit должен быть от 1 до 100.")
        steps = list(
            self.session.scalars(
                select(OwnerStep)
                .where(OwnerStep.corpus_id == corpus_id)
                .order_by(OwnerStep.week_start.desc(), OwnerStep.created_at.desc(), OwnerStep.id)
                .limit(limit)
            )
        )
        return self._steps_read(corpus_id, steps)

    def update_step(
        self, corpus_id: str, step_id: str, changes: Mapping[str, Any]
    ) -> dict[str, Any]:
        """``changes`` holds only the fields the caller sent."""
        self._corpus(corpus_id)
        step = self.session.scalar(
            select(OwnerStep).where(OwnerStep.id == step_id, OwnerStep.corpus_id == corpus_id)
        )
        if step is None:
            raise OwnerAssistantNotFound("assistant_step_not_found", "Шаг не найден.")
        state = changes.get("state")
        if state is not None:
            if state not in STEP_STATES:
                raise OwnerAssistantInvalid(
                    "assistant_step_state_invalid", "Неизвестное состояние."
                )
            if state == step.state:
                return self._steps_read(corpus_id, [step])[0]
            if state not in STEP_CHANGES.get(step.state, frozenset()):
                raise OwnerAssistantConflict(
                    "assistant_step_state_conflict", "Так изменить состояние шага нельзя."
                )

        note = _clean(changes.get("note"), TEXT_LIMIT, "note")
        chosen = changes.get("chosen_participant_id")
        if chosen is not None:
            if chosen not in self._names(corpus_id, [chosen]):
                raise OwnerAssistantNotFound(
                    "assistant_participant_not_found", "Участник не найден в этом архиве."
                )
            hidden = excluded_participants(self.session, corpus_id)
            if chosen not in (step.candidates or []) or chosen in hidden:
                raise OwnerAssistantInvalid(
                    "assistant_candidate_invalid", "Выберите человека из предложенных."
                )
        work = None
        if "shared_work_text" in changes:
            if step.kind != "shared_work":
                raise OwnerAssistantInvalid(
                    "assistant_shared_work_invalid", "У этого шага нет общего дела."
                )
            if step.state != "proposed":
                raise OwnerAssistantConflict(
                    "assistant_shared_work_fixed", "Дело можно менять, пока шаг не принят."
                )
            work = _clean(changes["shared_work_text"], SHARED_WORK_LIMIT, "shared_work_text")
        if state == "accepted" and step.kind == "shared_work":
            pending = work if "shared_work_text" in changes else _shared_work(step)
            if pending is None:
                raise OwnerAssistantConflict("assistant_shared_work_missing", SHARED_WORK_QUESTION)

        if "note" in changes:
            step.note = note
        if "chosen_participant_id" in changes:
            step.chosen_participant_id = chosen
        if "shared_work_text" in changes:
            step.then_text = _shared_work_then(work)
        if state is not None:
            _move(step, state, self.clock())
        self.session.commit()
        return self._steps_read(corpus_id, [step])[0]

    # Helpers

    def _corpus(self, corpus_id: str) -> Corpus:
        corpus = self.session.get(Corpus, corpus_id)
        if corpus is None:
            raise OwnerAssistantNotFound("corpus_not_found", "Архив не найден.")
        return corpus

    def _profile(self, corpus_id: str) -> OwnerProfile | None:
        return self.session.scalar(select(OwnerProfile).where(OwnerProfile.corpus_id == corpus_id))

    def _active_goal(self, corpus_id: str) -> OwnerGoal | None:
        return self.session.scalar(
            select(OwnerGoal).where(OwnerGoal.corpus_id == corpus_id, OwnerGoal.status == "active")
        )

    def _goal(self, corpus_id: str, goal_id: str) -> OwnerGoal:
        self._corpus(corpus_id)
        goal = self.session.scalar(
            select(OwnerGoal).where(OwnerGoal.id == goal_id, OwnerGoal.corpus_id == corpus_id)
        )
        if goal is None:
            raise OwnerAssistantNotFound("assistant_goal_not_found", "Цель не найдена.")
        return goal

    def _names(self, corpus_id: str, ids: list[str]) -> dict[str, str]:
        if not ids:
            return {}
        rows = self.session.execute(
            select(Participant.id, Participant.display_name).where(
                Participant.corpus_id == corpus_id, Participant.id.in_(sorted(set(ids)))
            )
        )
        return {pid: name for pid, name in rows}

    def _commit(self, code: str) -> None:
        try:
            self.session.commit()
        except IntegrityError as error:
            self.session.rollback()
            raise OwnerAssistantConflict(
                code, "Данные уже изменились. Обновите страницу."
            ) from error

    def _profile_read(self, profile: OwnerProfile) -> dict[str, Any]:
        hidden = excluded_participants(self.session, profile.corpus_id)
        ignored = [pid for pid in profile.ignored_participant_ids or [] if pid not in hidden]
        names = self._names(profile.corpus_id, [profile.participant_id, *ignored])
        owner_hidden = profile.participant_id in hidden
        return {
            "id": profile.id,
            "corpus_id": profile.corpus_id,
            "participant_id": profile.participant_id,
            "display_name": None if owner_hidden else names.get(profile.participant_id),
            "include_linked_accounts": profile.include_linked_accounts,
            "ignored_participant_ids": [pid for pid in ignored if pid in names],
            "ignored_participants": [
                {"participant_id": pid, "display_name": names[pid]}
                for pid in ignored
                if pid in names
            ],
            "timezone": profile.timezone,
            "suggested_ignored": self.suggested_ignored(profile.corpus_id, profile.participant_id),
            "created_at": as_utc(profile.created_at),
            "updated_at": as_utc(profile.updated_at),
        }

    def _steps_read(self, corpus_id: str, steps: list[OwnerStep]) -> list[dict[str, Any]]:
        if not steps:
            return []
        hidden = excluded_participants(self.session, corpus_id)
        ids = [pid for step in steps for pid in step.candidates or [] if pid not in hidden]
        names = self._names(corpus_id, ids)
        return [_step_read(step, names) for step in steps]


def _zone(name: str) -> ZoneInfo:
    try:
        if not name or len(name) > 64:
            raise ValueError(name)
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError, OSError) as error:
        raise OwnerAssistantInvalid(
            "assistant_timezone_invalid", "Неизвестный часовой пояс."
        ) from error


def _move(step: OwnerStep, state: str, moment: datetime) -> None:
    if step.state == "proposed":
        step.decided_at = moment
    if state in ("done", "skipped"):
        step.finished_at = moment
    step.state = state


def _goal_read(goal: OwnerGoal) -> dict[str, Any]:
    return {
        "id": goal.id,
        "corpus_id": goal.corpus_id,
        "kind": goal.kind,
        "text": goal.text,
        "status": goal.status,
        "closed_at": as_utc(goal.closed_at),
        "created_at": as_utc(goal.created_at),
        "updated_at": as_utc(goal.updated_at),
    }


def _step_read(step: OwnerStep, names: Mapping[str, str]) -> dict[str, Any]:
    candidates = [pid for pid in step.candidates or [] if pid in names]
    chosen = step.chosen_participant_id if step.chosen_participant_id in candidates else None
    return {
        "id": step.id,
        "corpus_id": step.corpus_id,
        "goal_id": step.goal_id,
        "week_start": step.week_start,
        "kind": step.kind,
        "snapshot_id": step.snapshot_id,
        "if_text": step.if_text,
        "then_text": step.then_text,
        "shared_work_text": _shared_work(step),
        "reasons": list(step.reasons or []),
        "candidates": [{"participant_id": pid, "display_name": names[pid]} for pid in candidates],
        "chosen_participant_id": chosen,
        "state": step.state,
        "note": step.note,
        "decided_at": as_utc(step.decided_at),
        "finished_at": as_utc(step.finished_at),
        "created_at": as_utc(step.created_at),
        "updated_at": as_utc(step.updated_at),
    }

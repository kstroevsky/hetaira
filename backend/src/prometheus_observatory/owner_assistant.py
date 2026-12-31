"""The owner's profile, goals and weekly steps."""

from __future__ import annotations

import unicodedata
from collections.abc import Callable, Mapping
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .excluded_people import as_utc
from .models import (
    Corpus,
    OwnerGoal,
    OwnerProfile,
    OwnerStep,
    Participant,
    ParticipantAccountLink,
    ParticipantIdentity,
    new_id,
    now_utc,
)
from .owner_report import (
    WINDOW,
    Archive,
    OwnerAssistantConflict,
    OwnerAssistantInvalid,
    OwnerAssistantNotFound,
    OwnerReportService,
    Replay,
    community,
    excluded_participants,
    habit_numbers,
    invite_candidates,
    measure_window,
    new_partner_candidates,
    profile_missing,
    read_replay,
    require_corpus,
    valid_id,
    value_of,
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
STEPS_PER_WEEK = 3
GOAL_STEPS: dict[str, tuple[str, ...]] = {
    "known_by_more": ("reply_someone_new", "answer_and_ask", "shared_work"),
    "helpful": ("answer_and_ask", "welcome_newcomer", "shared_work"),
    "admin_path": ("shared_work", "welcome_newcomer", "reply_someone_new"),
    "welcome_people": ("welcome_newcomer", "invite_by_name", "reply_someone_new"),
    "custom": ("reply_someone_new", "answer_and_ask", "shared_work"),
}
STEP_TEXTS: dict[str, tuple[str, str]] = {
    "reply_someone_new": (
        "Если увижу сообщение от человека, которому давно не отвечал(а), и мне есть что сказать,",
        "то отвечу кнопкой «Ответить».",
    ),
    "answer_and_ask": (
        "Если мне ответят или спросят,",
        "то я отвечу в тот же день и задам один вопрос о том, что человек написал.",
    ),
    "welcome_newcomer": (
        "Если новый человек напишет первое сообщение,",
        "то я в тот же день отвечу ему по имени и задам простой вопрос.",
    ),
    "invite_by_name": (
        "Если речь зайдёт о том, в чём человек разбирается,",
        "то я спрошу его мнение по имени.",
    ),
    "shared_work": ("Если до конца недели никто не возьмётся,", SHARED_WORK_QUESTION),
}
HABIT_REASON = (
    "Люди, которые отвечали большему числу разных собеседников, "
    "в следующем месяце получали ответы от большего числа людей"
)
HABIT_UNCONFIRMED = "в этом чате связь не подтвердилась"
ADMIN_TEXT = "Это решение владельца чата. По архиву нельзя посчитать ваши шансы."
ADMIN_LIST = (
    "Спросите владельца чата напрямую, какая помощь нужна.",
    "Берите на себя организационную работу или работу над правилами.",
    "Участвуйте в разговорах разного рода.",
    "Объясняйте, что вы меняете и зачем.",
    "Благодарите людей.",
    "Не раздувайте конфликты.",
    "Не ведите предвыборную кампанию.",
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
    def __init__(
        self,
        session: Session,
        *,
        clock: Callable[[], datetime] = now_utc,
        replay_path: Path | None = None,
    ) -> None:
        self.session = session
        self.clock = clock
        self.replay_path = replay_path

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

    def plan_week(
        self,
        corpus_id: str,
        *,
        goal_id: str,
        snapshot_id: str | None = None,
        shared_work_text: str | None = None,
    ) -> list[dict[str, Any]]:
        self._corpus(corpus_id)
        profile = self._profile(corpus_id)
        if profile is None:
            raise profile_missing()
        goal = self._goal(corpus_id, goal_id)
        if goal.status != "active":
            raise OwnerAssistantConflict("assistant_goal_closed", "Цель уже закрыта.")
        work = _clean(shared_work_text, SHARED_WORK_LIMIT, "shared_work_text")
        today = self.clock()
        week = week_start(today, profile.timezone)
        existing = self._week_steps(goal, week)
        if existing:
            return self._steps_read(corpus_id, existing)
        taken = self.session.scalar(
            select(func.count())
            .select_from(OwnerStep)
            .where(
                OwnerStep.corpus_id == corpus_id,
                OwnerStep.week_start == week,
                OwnerStep.state.in_(("proposed", "accepted", "done")),
            )
        )
        free = max(STEPS_PER_WEEK - int(taken or 0), 0)
        reports = OwnerReportService(self.session, clock=self.clock)
        _, snapshot, archive = reports.archive(corpus_id, snapshot_id)
        replay = read_replay(corpus_id, self.replay_path, snapshot_id=snapshot.id)
        steps: list[OwnerStep] = []
        for kind in GOAL_STEPS[goal.kind][:free]:
            if_text, then_text = STEP_TEXTS[kind]
            candidates: list[str] = []
            if kind == "reply_someone_new":
                candidates = new_partner_candidates(archive, replay, today)
            elif kind == "invite_by_name":
                candidates = invite_candidates(self.session, archive, today)
            elif kind == "shared_work":
                then_text = _shared_work_then(work)
            steps.append(
                OwnerStep(
                    id=new_id(),
                    corpus_id=corpus_id,
                    goal_id=goal.id,
                    week_start=week,
                    kind=kind,
                    snapshot_id=snapshot.id,
                    if_text=if_text,
                    then_text=then_text,
                    reasons=_reasons(kind, goal.kind, archive, replay),
                    candidates=candidates,
                    state="proposed",
                    created_at=today,
                )
            )
        if steps:
            self.session.add_all(steps)
            try:
                self.session.commit()
            except IntegrityError as error:
                self.session.rollback()
                steps = self._week_steps(goal, week)
                if not steps:
                    raise OwnerAssistantConflict(
                        "assistant_plan_conflict", "Данные уже изменились. Обновите страницу."
                    ) from error
        return self._steps_read(corpus_id, steps)

    def _week_steps(self, goal: OwnerGoal, week: date) -> list[OwnerStep]:
        order = {kind: index for index, kind in enumerate(GOAL_STEPS.get(goal.kind, ()))}
        steps = self.session.scalars(
            select(OwnerStep).where(
                OwnerStep.corpus_id == goal.corpus_id,
                OwnerStep.goal_id == goal.id,
                OwnerStep.week_start == week,
            )
        )
        return sorted(steps, key=lambda step: (order.get(step.kind, len(order)), step.kind))

    def update_step(
        self, corpus_id: str, step_id: str, changes: Mapping[str, Any]
    ) -> dict[str, Any]:
        """``changes`` holds only the fields the caller sent."""
        self._corpus(corpus_id)
        step = (
            self.session.scalar(
                select(OwnerStep).where(OwnerStep.id == step_id, OwnerStep.corpus_id == corpus_id)
            )
            if valid_id(step_id)
            else None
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

    # Copying

    def copy_from(self, corpus_id: str, old_corpus_id: str) -> dict[str, Any]:
        """Carry the profile, goals, steps and confirmed account links into this corpus."""
        self._corpus(corpus_id)
        self._corpus(old_corpus_id)
        if old_corpus_id == corpus_id:
            raise OwnerAssistantInvalid(
                "assistant_copy_same_corpus", "Выберите другой архив для переноса."
            )
        if self._profile(corpus_id) is not None:
            raise OwnerAssistantConflict(
                "assistant_profile_exists", "В этом архиве уже есть профиль."
            )
        match = self._matching_people(old_corpus_id, corpus_id)
        old_profile = self._profile(old_corpus_id)
        if old_profile is not None and old_profile.participant_id not in match:
            raise OwnerAssistantConflict(
                "assistant_owner_not_found", "Ваш аккаунт не найден в новом архиве."
            )
        counts = {
            "profiles": 0,
            "goals": 0,
            "steps": 0,
            "account_links": 0,
            "skipped_account_links": 0,
            "skipped_people": 0,
        }
        skipped: set[str] = set()

        def moved(pid: str | None) -> str | None:
            if pid is None:
                return None
            target = match.get(pid)
            if target is None:
                skipped.add(pid)
            return target

        present = {
            frozenset(pair)
            for pair in self.session.execute(
                select(
                    ParticipantAccountLink.participant_a_id, ParticipantAccountLink.participant_b_id
                ).where(
                    ParticipantAccountLink.corpus_id == corpus_id,
                    ParticipantAccountLink.status == "active",
                )
            )
        }
        for link in self.session.scalars(
            select(ParticipantAccountLink)
            .where(
                ParticipantAccountLink.corpus_id == old_corpus_id,
                ParticipantAccountLink.status == "active",
                ParticipantAccountLink.relation_kind == "same_person_confirmed",
            )
            .order_by(ParticipantAccountLink.created_at, ParticipantAccountLink.id)
        ):
            first, second = moved(link.participant_a_id), moved(link.participant_b_id)
            pair = frozenset((first, second))
            if first is None or second is None or first == second or pair in present:
                counts["skipped_account_links"] += 1
                continue
            low, high = sorted((first, second))
            self.session.add(
                ParticipantAccountLink(
                    id=new_id(),
                    corpus_id=corpus_id,
                    participant_a_id=low,
                    participant_b_id=high,
                    relation_kind=link.relation_kind,
                    status="active",
                    reason=link.reason,
                    actor=link.actor,
                )
            )
            present.add(pair)
            counts["account_links"] += 1

        if old_profile is not None:
            owner = match[old_profile.participant_id]
            ignored = [moved(pid) for pid in old_profile.ignored_participant_ids or []]
            self.session.add(
                OwnerProfile(
                    id=new_id(),
                    corpus_id=corpus_id,
                    participant_id=owner,
                    include_linked_accounts=old_profile.include_linked_accounts,
                    ignored_participant_ids=[pid for pid in ignored if pid and pid != owner],
                    timezone=old_profile.timezone,
                )
            )
            counts["profiles"] = 1
            goals: dict[str, str] = {}
            for goal in self.session.scalars(
                select(OwnerGoal)
                .where(OwnerGoal.corpus_id == old_corpus_id)
                .order_by(OwnerGoal.created_at, OwnerGoal.id)
            ):
                goals[goal.id] = new_id()
                self.session.add(
                    OwnerGoal(
                        id=goals[goal.id],
                        corpus_id=corpus_id,
                        kind=goal.kind,
                        text=goal.text,
                        status=goal.status,
                        closed_at=goal.closed_at,
                        created_at=goal.created_at,
                    )
                )
            try:
                self.session.flush()
            except IntegrityError as error:
                self.session.rollback()
                raise OwnerAssistantConflict(
                    "assistant_profile_exists", "В этом архиве уже есть профиль."
                ) from error
            counts["goals"] = len(goals)
            for step in self.session.scalars(
                select(OwnerStep)
                .where(OwnerStep.corpus_id == old_corpus_id)
                .order_by(OwnerStep.created_at, OwnerStep.id)
            ):
                if step.goal_id not in goals:
                    continue
                candidates = [pid for pid in map(moved, step.candidates or []) if pid]
                chosen = moved(step.chosen_participant_id)
                self.session.add(
                    OwnerStep(
                        id=new_id(),
                        corpus_id=corpus_id,
                        goal_id=goals[step.goal_id],
                        week_start=step.week_start,
                        kind=step.kind,
                        snapshot_id=None,
                        if_text=step.if_text,
                        then_text=step.then_text,
                        reasons=list(step.reasons or []),
                        candidates=candidates,
                        chosen_participant_id=chosen if chosen in candidates else None,
                        state=step.state,
                        note=step.note,
                        decided_at=step.decided_at,
                        finished_at=step.finished_at,
                        created_at=step.created_at,
                    )
                )
                counts["steps"] += 1
        counts["skipped_people"] = len(skipped)
        self._commit("assistant_profile_exists")
        return counts

    def _matching_people(self, old_corpus_id: str, corpus_id: str) -> dict[str, str]:
        def by_external(owner: str) -> dict[str, set[str]]:
            hidden = excluded_participants(self.session, owner)
            found: dict[str, set[str]] = {}
            for external, pid in self.session.execute(
                select(ParticipantIdentity.external_id, ParticipantIdentity.participant_id)
                .join(Participant, Participant.id == ParticipantIdentity.participant_id)
                .where(ParticipantIdentity.corpus_id == owner, Participant.corpus_id == owner)
            ):
                if pid not in hidden:
                    found.setdefault(external, set()).add(pid)
            return found

        old, new = by_external(old_corpus_id), by_external(corpus_id)
        match: dict[str, str] = {}
        for external, sources in old.items():
            targets = new.get(external, set())
            if len(sources) == 1 and len(targets) == 1:
                match[next(iter(sources))] = next(iter(targets))
        return match

    # Helpers

    def _corpus(self, corpus_id: str) -> Corpus:
        return require_corpus(self.session, corpus_id)

    def _profile(self, corpus_id: str) -> OwnerProfile | None:
        return self.session.scalar(select(OwnerProfile).where(OwnerProfile.corpus_id == corpus_id))

    def _active_goal(self, corpus_id: str) -> OwnerGoal | None:
        return self.session.scalar(
            select(OwnerGoal).where(OwnerGoal.corpus_id == corpus_id, OwnerGoal.status == "active")
        )

    def _goal(self, corpus_id: str, goal_id: str) -> OwnerGoal:
        self._corpus(corpus_id)
        goal = (
            self.session.scalar(
                select(OwnerGoal).where(OwnerGoal.id == goal_id, OwnerGoal.corpus_id == corpus_id)
            )
            if valid_id(goal_id)
            else None
        )
        if goal is None:
            raise OwnerAssistantNotFound("assistant_goal_not_found", "Цель не найдена.")
        return goal

    def _names(self, corpus_id: str, ids: list[str]) -> dict[str, str]:
        ids = [pid for pid in ids if valid_id(pid)]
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


def week_start(moment: datetime, timezone: str) -> date:
    local = (as_utc(moment) or moment).astimezone(_zone(timezone)).date()
    return local - timedelta(days=local.weekday())


def _reason(text: str, kind: str, **numbers: float) -> dict[str, Any]:
    return {"text": text, "kind": kind, "numbers": numbers}


def _reasons(
    kind: str, goal_kind: str, archive: Archive, replay: Replay | None
) -> list[dict[str, Any]]:
    if kind == "reply_someone_new":
        habit = habit_numbers(replay)
        if habit is None:
            reason = _reason(HABIT_REASON, "chat")
        elif habit[1]:
            reason = _reason(HABIT_REASON, "chat", **habit[0])
        else:
            reason = _reason(f"{HABIT_REASON}, но {HABIT_UNCONFIRMED}", "chat", **habit[0])
        return [
            reason,
            _reason(
                "Связь слабая и держится около месяца. "
                "Пишите, только если правда есть что сказать.",
                "caution",
            ),
        ]
    if kind == "answer_and_ask":
        reasons = []
        if archive.now is not None:
            table = measure_window(archive, archive.now - WINDOW, archive.now)
            left = value_of(table, archive.scope.me, "replies_i_left_open")
            cases = left.cases or 0
            reasons.append(
                _reason(
                    f"За последние 28 дней архива вы не ответили в течение суток "
                    f"на {left.count} из {cases} ответов вам.",
                    "chat",
                    replies_i_left_open=left.count,
                    cases=cases,
                )
            )
        reasons.append(
            _reason(
                "Люди теплее относятся к тем, кто задаёт уточняющие вопросы, "
                "но это проверяли в личных разговорах, а не в чатах.",
                "caution",
            )
        )
        return reasons
    if kind == "welcome_newcomer":
        reasons = []
        current = community(archive)["current"]
        if current is not None:
            answered = current["newcomers_answered"]
            reasons.append(
                _reason(
                    f"За последние 28 дней архива впервые написали {current['newcomers']}. "
                    f"Ответ в течение суток получили {answered['count']} из {answered['cases']}.",
                    "chat",
                    newcomers=current["newcomers"],
                    answered=answered["count"],
                    cases=answered["cases"],
                )
            )
        reasons.append(
            _reason(
                "Разница между теми, кому ответили, и остальными могла быть случайной.", "caution"
            )
        )
        return reasons
    if kind == "invite_by_name":
        return [
            _reason("Молчание может быть выбором. Одного приглашения достаточно.", "caution"),
        ]
    reasons = []
    if goal_kind == "admin_path":
        reasons.extend(_reason(item, "study") for item in ADMIN_LIST)
        reasons.append(_reason(ADMIN_TEXT, "caution"))
    reasons.append(_reason("Берите только то, что успеете закончить за неделю.", "caution"))
    return reasons

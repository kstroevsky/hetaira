from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from owner_archive import END, Chat, latest_snapshot, people, small_chat
from sqlalchemy import select
from sqlalchemy.orm import Session
from test_owner_report import replay_file

from prometheus_observatory.identity import ParticipantIdentityService
from prometheus_observatory.models import (
    ExcludedPerson,
    OwnerGoal,
    OwnerProfile,
    OwnerStep,
    ParticipantAccountLink,
)
from prometheus_observatory.owner_assistant import (
    ADMIN_TEXT,
    GOAL_STEPS,
    HABIT_UNCONFIRMED,
    SHARED_WORK_QUESTION,
    OwnerAssistantConflict,
    OwnerAssistantInvalid,
    OwnerAssistantNotFound,
    OwnerAssistantService,
    week_start,
)
from prometheus_observatory.owner_report import TREND_NOTE, OwnerReportService


@pytest.fixture
def chat(db_session: Session, tmp_path: Path):
    archive = Chat()
    for who in (1, 2, 3):
        archive.say(who, 2, minutes=who)
    archive.say(4, 1, name="HelperBot")
    archive.say(5, 1, minutes=1, name="Помощник Бот")
    archive.say(1, 0)
    corpus_id = archive.store(db_session, tmp_path)
    return OwnerAssistantService(db_session), corpus_id, people(db_session, corpus_id)


def _step(session: Session, goal: dict, kind: str = "reply_someone_new", **extra) -> str:
    values = {"if_text": "Если", "then_text": "то", **extra}
    step = OwnerStep(
        corpus_id=goal["corpus_id"],
        goal_id=goal["id"],
        week_start=date(2026, 3, 30),
        kind=kind,
        **values,
    )
    session.add(step)
    session.commit()
    return step.id


def test_missing_profile_offers_bots_to_ignore(chat) -> None:
    service, corpus_id, ids = chat
    with pytest.raises(OwnerAssistantNotFound) as caught:
        service.get_profile(corpus_id)
    assert caught.value.code == "assistant_profile_missing"
    suggested = {item["participant_id"] for item in caught.value.extra["suggested_ignored"]}
    assert suggested == {ids[4], ids[5]}

    saved = service.save_profile(corpus_id, participant_id=ids[1], timezone="Europe/Berlin")
    assert saved["ignored_participant_ids"] == []
    assert saved["include_linked_accounts"] is True
    assert len(service.get_profile(corpus_id)["suggested_ignored"]) == 2


def test_profile_rules(chat, db_session: Session, tmp_path: Path) -> None:
    service, corpus_id, ids = chat
    other = small_chat(901).store(db_session, tmp_path)
    foreign = people(db_session, other)[1]
    for kwargs in (
        {"participant_id": foreign},
        {"participant_id": ids[1], "ignored_participant_ids": [foreign]},
    ):
        with pytest.raises(OwnerAssistantNotFound):
            service.save_profile(corpus_id, **kwargs)
    with pytest.raises(OwnerAssistantInvalid):
        service.save_profile(corpus_id, participant_id=ids[1], ignored_participant_ids=[ids[1]])
    for zone in ("Mars/Olympus", "", "../etc/passwd", "Europe"):
        with pytest.raises(OwnerAssistantInvalid):
            service.save_profile(corpus_id, participant_id=ids[1], timezone=zone)

    db_session.add(ExcludedPerson(external_id="user4", checked_corpus_ids=[]))
    db_session.commit()
    with pytest.raises(OwnerAssistantInvalid):
        service.save_profile(corpus_id, participant_id=ids[4])
    saved = service.save_profile(
        corpus_id, participant_id=ids[1], ignored_participant_ids=[ids[5], ids[5]]
    )
    assert saved["ignored_participant_ids"] == [ids[5]]
    assert [item["participant_id"] for item in saved["suggested_ignored"]] == [ids[5]]


def test_goal_rules(chat, db_session: Session) -> None:
    service, corpus_id, ids = chat
    with pytest.raises(OwnerAssistantConflict) as caught:
        service.create_goal(corpus_id, kind="helpful")
    assert caught.value.code == "assistant_profile_missing"
    service.save_profile(corpus_id, participant_id=ids[1])
    with pytest.raises(OwnerAssistantInvalid):
        service.create_goal(corpus_id, kind="custom", text="  ")
    with pytest.raises(OwnerAssistantInvalid):
        service.create_goal(corpus_id, kind="custom", text="я" * 501)
    with pytest.raises(OwnerAssistantInvalid):
        service.create_goal(corpus_id, kind="power")

    goal = service.create_goal(corpus_id, kind="helpful")
    with pytest.raises(OwnerAssistantConflict):
        service.create_goal(corpus_id, kind="custom", text="Другое")
    proposed = _step(db_session, goal)
    accepted = _step(db_session, goal, "answer_and_ask", state="accepted")

    closed = service.close_goal(corpus_id, goal["id"])
    assert closed["status"] == "closed" and closed["closed_at"] is not None
    states = {step["id"]: step["state"] for step in service.list_steps(corpus_id)}
    assert states == {proposed: "skipped", accepted: "accepted"}
    with pytest.raises(OwnerAssistantConflict):
        service.close_goal(corpus_id, goal["id"], "active")
    with pytest.raises(OwnerAssistantConflict):
        service.close_goal(corpus_id, goal["id"])

    second = service.create_goal(corpus_id, kind="custom", text="Своя цель")
    assert [item["id"] for item in service.list_goals(corpus_id)] == [second["id"], goal["id"]]


def test_step_changes(chat, db_session: Session, tmp_path: Path) -> None:
    service, corpus_id, ids = chat
    service.save_profile(corpus_id, participant_id=ids[1])
    goal = service.create_goal(corpus_id, kind="known_by_more")
    step_id = _step(db_session, goal, candidates=[ids[2], ids[3]])

    with pytest.raises(OwnerAssistantConflict):
        service.update_step(corpus_id, step_id, {"state": "done"})
    with pytest.raises(OwnerAssistantInvalid):
        service.update_step(corpus_id, step_id, {"chosen_participant_id": ids[4]})
    other = small_chat(901).store(db_session, tmp_path)
    with pytest.raises(OwnerAssistantNotFound):
        service.update_step(
            corpus_id, step_id, {"chosen_participant_id": people(db_session, other)[1]}
        )
    with pytest.raises(OwnerAssistantNotFound):
        service.update_step(other, step_id, {"note": "x"})
    with pytest.raises(OwnerAssistantNotFound):
        service.close_goal(other, goal["id"])

    edited = service.update_step(
        corpus_id, step_id, {"chosen_participant_id": ids[2], "note": "заметка"}
    )
    assert edited["state"] == "proposed" and edited["chosen_participant_id"] == ids[2]
    accepted = service.update_step(corpus_id, step_id, {"state": "accepted"})
    assert accepted["decided_at"] is not None and accepted["finished_at"] is None
    again = service.update_step(corpus_id, step_id, {"state": "accepted", "note": "другое"})
    assert again == accepted
    with pytest.raises(OwnerAssistantConflict):
        service.update_step(corpus_id, step_id, {"state": "proposed"})
    done = service.update_step(corpus_id, step_id, {"state": "done"})
    assert done["finished_at"] is not None
    with pytest.raises(OwnerAssistantConflict):
        service.update_step(corpus_id, step_id, {"state": "skipped"})

    db_session.add(ExcludedPerson(external_id="user2", checked_corpus_ids=[]))
    db_session.commit()
    shown = service.list_steps(corpus_id)[0]
    assert [item["participant_id"] for item in shown["candidates"]] == [ids[3]]
    assert shown["chosen_participant_id"] is None


def test_shared_work_needs_text_before_accepting(chat, db_session: Session) -> None:
    service, corpus_id, ids = chat
    service.save_profile(corpus_id, participant_id=ids[1])
    goal = service.create_goal(corpus_id, kind="helpful")
    step_id = _step(db_session, goal, "shared_work", then_text=SHARED_WORK_QUESTION)
    with pytest.raises(OwnerAssistantConflict):
        service.update_step(corpus_id, step_id, {"state": "accepted"})
    with pytest.raises(OwnerAssistantInvalid):
        service.update_step(corpus_id, step_id, {"shared_work_text": "я" * 201})
    filled = service.update_step(corpus_id, step_id, {"shared_work_text": "сводка недели"})
    assert filled["shared_work_text"] == "сводка недели"
    service.update_step(corpus_id, step_id, {"state": "accepted"})
    with pytest.raises(OwnerAssistantConflict):
        service.update_step(corpus_id, step_id, {"shared_work_text": "другое"})


def test_deleting_the_profile_removes_goals_and_steps(chat, db_session: Session) -> None:
    service, corpus_id, ids = chat
    service.save_profile(corpus_id, participant_id=ids[1])
    _step(db_session, service.create_goal(corpus_id, kind="helpful"))
    service.delete_profile(corpus_id)
    for model in (OwnerProfile, OwnerGoal, OwnerStep):
        assert db_session.scalar(select(model)) is None
    with pytest.raises(OwnerAssistantNotFound):
        service.delete_profile(corpus_id)


def _crowd() -> Chat:
    chat = Chat()
    for who in range(2, 16):
        for index in range(who % 4 + 1):
            chat.say(who, 12 - index, minutes=who)
    chat.say(1, 0)
    return chat


def _planner(session: Session, tmp_path: Path, chat: Chat, kind: str, **options):
    corpus_id = chat.store(session, tmp_path)
    ids = people(session, corpus_id)
    service = OwnerAssistantService(session, clock=lambda: END, **options)
    service.save_profile(corpus_id, participant_id=ids[1])
    goal = service.create_goal(corpus_id, kind=kind, text="Своя цель")
    return service, corpus_id, ids, goal


@pytest.mark.parametrize("kind", sorted(GOAL_STEPS))
def test_each_goal_plans_its_steps(db_session: Session, tmp_path: Path, kind: str) -> None:
    service, corpus_id, _, goal = _planner(db_session, tmp_path, _crowd(), kind)
    steps = service.plan_week(corpus_id, goal_id=goal["id"])
    assert [step["kind"] for step in steps] == list(GOAL_STEPS[kind])
    for step in steps:
        assert step["if_text"].startswith("Если")
        assert step["week_start"] == date(2026, 3, 30)
        assert step["snapshot_id"] == latest_snapshot(db_session, corpus_id)
        assert any(reason["kind"] == "caution" for reason in step["reasons"])
        assert all(set(reason) == {"text", "kind", "numbers"} for reason in step["reasons"])
        texts = [reason["text"] for reason in step["reasons"]]
        assert (ADMIN_TEXT in texts) == (kind == "admin_path" and step["kind"] == "shared_work")
        if step["kind"] in ("reply_someone_new", "welcome_newcomer"):
            assert step["candidates"] == []
    again = service.plan_week(corpus_id, goal_id=goal["id"])
    assert [step["id"] for step in again] == [step["id"] for step in steps]


def test_planning_is_stable_and_capped(db_session: Session, tmp_path: Path) -> None:
    chat = small_chat()
    service, corpus_id, ids, goal = _planner(db_session, tmp_path, chat, "helpful")
    steps = service.plan_week(corpus_id, goal_id=goal["id"], shared_work_text="сводка")
    assert steps[2]["shared_work_text"] == "сводка"
    chat.say(2, 0, minutes=5)
    chat.store(db_session, tmp_path, corpus_id)
    again = service.plan_week(corpus_id, goal_id=goal["id"])
    assert [step["id"] for step in again] == [step["id"] for step in steps]
    assert again[0]["snapshot_id"] == steps[0]["snapshot_id"]

    service.update_step(corpus_id, steps[0]["id"], {"state": "accepted"})
    service.update_step(corpus_id, steps[1]["id"], {"state": "accepted"})
    service.close_goal(corpus_id, goal["id"])
    with pytest.raises(OwnerAssistantConflict):
        service.plan_week(corpus_id, goal_id=goal["id"])
    second = service.create_goal(corpus_id, kind="admin_path")
    planned = service.plan_week(corpus_id, goal_id=second["id"])
    assert [step["kind"] for step in planned] == ["shared_work"]

    service.save_profile(corpus_id, participant_id=ids[1], timezone="Pacific/Kiritimati")
    assert {step["week_start"] for step in service.list_steps(corpus_id)} == {date(2026, 3, 30)}
    sunday = datetime(2026, 3, 29, 20, 0, tzinfo=UTC)
    assert week_start(sunday, "UTC") == date(2026, 3, 23)
    assert week_start(sunday, "Asia/Tokyo") == date(2026, 3, 30)


def test_planning_needs_a_profile_and_own_snapshot(db_session: Session, tmp_path: Path) -> None:
    corpus_id = small_chat().store(db_session, tmp_path)
    service = OwnerAssistantService(db_session, clock=lambda: END)
    with pytest.raises(OwnerAssistantConflict) as caught:
        service.plan_week(corpus_id, goal_id="none")
    assert caught.value.code == "assistant_profile_missing"
    service.save_profile(corpus_id, participant_id=people(db_session, corpus_id)[1])
    goal = service.create_goal(corpus_id, kind="helpful")
    other = small_chat(901).store(db_session, tmp_path)
    with pytest.raises(OwnerAssistantNotFound):
        service.plan_week(
            corpus_id, goal_id=goal["id"], snapshot_id=latest_snapshot(db_session, other)
        )


def test_new_partner_names_follow_the_replay(db_session: Session, tmp_path: Path) -> None:
    service, corpus_id, ids, goal = _planner(db_session, tmp_path, _crowd(), "known_by_more")
    snapshot_id = latest_snapshot(db_session, corpus_id)
    service.replay_path = replay_file(tmp_path, corpus_id, snapshot_id)
    step = service.plan_week(corpus_id, goal_id=goal["id"])[0]
    assert len(step["candidates"]) == 3
    assert ids[1] not in {item["participant_id"] for item in step["candidates"]}
    assert step["reasons"][0]["numbers"]["effect"] == 0.5

    service.replay_path = replay_file(
        tmp_path,
        corpus_id,
        snapshot_id,
        new_partner={"value": {}, "range": [0.0, 0.2], "cases": 10, "passed": False},
        habit={"value": {"effect": 0.1}, "range": [-0.1, 0.3], "cases": 10, "passed": False},
    )
    service.clock = lambda: END + timedelta(days=7)
    step = service.plan_week(corpus_id, goal_id=goal["id"])[0]
    assert step["candidates"] == []
    assert HABIT_UNCONFIRMED in step["reasons"][0]["text"]

    service.replay_path = replay_file(tmp_path, corpus_id, snapshot_id)
    service.clock = lambda: END + timedelta(days=35)
    assert service.plan_week(corpus_id, goal_id=goal["id"])[0]["candidates"] == []


def test_invited_people_rest_for_sixty_days(db_session: Session, tmp_path: Path) -> None:
    chat = _crowd()
    service, corpus_id, _, goal = _planner(db_session, tmp_path, chat, "welcome_people")
    step = service.plan_week(corpus_id, goal_id=goal["id"])[1]
    offered = [item["participant_id"] for item in step["candidates"]]
    assert len(offered) == 3
    service.update_step(corpus_id, step["id"], {"chosen_participant_id": offered[0]})
    service.clock = lambda: END + timedelta(days=7)
    later = service.plan_week(corpus_id, goal_id=goal["id"])[1]
    assert offered[0] not in {item["participant_id"] for item in later["candidates"]}
    assert len(later["candidates"]) == 3

    trend = OwnerReportService(db_session, clock=lambda: END).report(corpus_id)["trend"]
    assert len(trend["weeks"]) == 8 and trend["note"] == TREND_NOTE
    assert trend["weeks"][-1]["end"] == END.isoformat()


def _link(session: Session, corpus_id: str, a: str, b: str, kind: str = "same_person_confirmed"):
    ParticipantIdentityService(session).create_account_link(
        corpus_id, participant_a_id=a, participant_b_id=b, relation_kind=kind, reason="связь"
    )


def _links(session: Session, corpus_id: str) -> set[frozenset[str]]:
    rows = session.scalars(
        select(ParticipantAccountLink).where(ParticipantAccountLink.corpus_id == corpus_id)
    )
    return {frozenset((row.participant_a_id, row.participant_b_id)) for row in rows}


def test_copy_from_carries_the_plan_over(db_session: Session, tmp_path: Path) -> None:
    members = (1, 2, 3, 4, 5, 6, 7)
    service, old, ids, goal = _planner(
        db_session, tmp_path, small_chat(900, members), "known_by_more"
    )
    service.save_profile(
        old, participant_id=ids[1], ignored_participant_ids=[ids[6], ids[7]], timezone="UTC"
    )
    _link(db_session, old, ids[1], ids[2])
    _link(db_session, old, ids[3], ids[4])
    _link(db_session, old, ids[4], ids[5], "same_person_suspected")
    steps = service.plan_week(old, goal_id=goal["id"])
    stored = db_session.get(OwnerStep, steps[0]["id"])
    stored.candidates = [ids[3], ids[5], ids[7]]
    stored.chosen_participant_id = ids[3]
    db_session.commit()

    new = small_chat(900, (1, 2, 3, 4, 5, 6)).store(db_session, tmp_path)
    fresh = people(db_session, new)
    _link(db_session, new, fresh[3], fresh[4])
    db_session.add(ExcludedPerson(external_id="user5", checked_corpus_ids=[]))
    db_session.commit()

    counts = service.copy_from(new, old)
    assert counts == {
        "profiles": 1,
        "goals": 1,
        "steps": 3,
        "account_links": 1,
        "skipped_account_links": 1,
        "skipped_people": 2,
    }
    profile = service.get_profile(new)
    assert profile["participant_id"] == fresh[1]
    assert profile["ignored_participant_ids"] == [fresh[6]]
    assert _links(db_session, new) == {
        frozenset((fresh[1], fresh[2])),
        frozenset((fresh[3], fresh[4])),
    }
    copied = {step["kind"]: step for step in service.list_steps(new)}
    first = copied["reply_someone_new"]
    assert first["snapshot_id"] is None
    assert first["if_text"] == steps[0]["if_text"]
    assert first["week_start"] == steps[0]["week_start"]
    assert [item["participant_id"] for item in first["candidates"]] == [fresh[3]]
    assert first["chosen_participant_id"] == fresh[3]
    with pytest.raises(OwnerAssistantConflict):
        service.copy_from(new, old)


def test_copy_from_without_profile_or_owner(db_session: Session, tmp_path: Path) -> None:
    service = OwnerAssistantService(db_session)
    old = small_chat(900).store(db_session, tmp_path)
    new = small_chat(900, (2, 3, 4)).store(db_session, tmp_path)
    ids, fresh = people(db_session, old), people(db_session, new)
    _link(db_session, old, ids[2], ids[3])
    counts = service.copy_from(new, old)
    assert counts["profiles"] == 0 and counts["account_links"] == 1
    assert _links(db_session, new) == {frozenset((fresh[2], fresh[3]))}
    assert service.copy_from(new, old)["skipped_account_links"] == 1

    _link(db_session, old, ids[3], ids[4])
    service.save_profile(old, participant_id=ids[1])
    with pytest.raises(OwnerAssistantConflict) as caught:
        service.copy_from(new, old)
    assert caught.value.code == "assistant_owner_not_found"
    assert len(_links(db_session, new)) == 1
    with pytest.raises(OwnerAssistantInvalid):
        service.copy_from(old, old)
    with pytest.raises(OwnerAssistantNotFound):
        service.copy_from(new, "missing")

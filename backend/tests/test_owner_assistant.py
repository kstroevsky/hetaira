from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest
from owner_archive import Chat, people, small_chat
from sqlalchemy import select
from sqlalchemy.orm import Session

from prometheus_observatory.models import ExcludedPerson, OwnerGoal, OwnerProfile, OwnerStep
from prometheus_observatory.owner_assistant import (
    SHARED_WORK_QUESTION,
    OwnerAssistantConflict,
    OwnerAssistantInvalid,
    OwnerAssistantNotFound,
    OwnerAssistantService,
)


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

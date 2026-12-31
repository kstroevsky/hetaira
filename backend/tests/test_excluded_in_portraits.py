"""An excluded person leaves the portraits of every archive at once."""

from __future__ import annotations

import json
import queue
from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from mcp_archive import toolbox_for
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from test_portrait_repairs import NAMES, T0, Chat, _person

import prometheus_observatory.excluded_people as excluded_people
import prometheus_observatory.read_cache as read_cache
from prometheus_observatory.api import get_session, router
from prometheus_observatory.database import Base, create_configured_engine
from prometheus_observatory.excluded_people import ExcludedPeopleService
from prometheus_observatory.identity import ParticipantIdentityService
from prometheus_observatory.models import Corpus, CorpusSnapshot, ExcludedPerson, SnapshotReadCache
from prometheus_observatory.read_cache import clear_all_read_caches, flush_pending_l2_writes

SECRET = "кракозябра"


@pytest.fixture
def session(tmp_path: Path) -> Iterator[Session]:
    # Answers are stored only for a database in a file.
    engine = create_configured_engine(f"sqlite:///{tmp_path / 'chat.db'}")
    Base.metadata.create_all(engine)
    clear_all_read_caches()
    with Session(engine, expire_on_commit=False) as opened:
        yield opened
    clear_all_read_caches()
    engine.dispose()


@pytest.fixture
def client(session: Session) -> TestClient:
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_session] = lambda: session
    return TestClient(app)


def _archive(session: Session, tmp_path: Path, name: str) -> Corpus:
    chat = Chat()
    for day in range(3):
        # Only the last day has his word and his name, so both could name that conversation.
        last = day == 2
        chat.start = T0 + timedelta(days=day)
        opened = chat.say("user1", "Кто пойдёт завтра в поход?")
        chat.say("user2", f"{SECRET} {SECRET}, я пойду" if last else "Я пойду", reply_to=opened)
        again = chat.say("user2", f"{SECRET} нужна палатка?" if last else "Нужна палатка?")
        chat.say("user1", "Борис, Борис, палатка есть" if last else "Есть", reply_to=again)
        chat.say("user3", "Я тоже пойду, если будет тепло", reply_to=opened)
    return chat.load(session, tmp_path, name)


def _reads(client: TestClient, corpus: Corpus, person: str) -> dict[str, Any]:
    base = f"/api/corpora/{corpus.id}"
    answers = {
        "group": client.get(f"{base}/group-portrait"),
        "roster": client.get(f"{base}/participants"),
        "person": client.get(f"{base}/participants/{person}/portrait"),
        "compare": client.get(
            f"{base}/participants/{person}/compare", params={"dimension": "purpose"}
        ),
    }
    for name, answer in answers.items():
        assert answer.status_code == 200, (name, answer.text)
    return {name: answer.json() for name, answer in answers.items()}


def test_an_excluded_person_leaves_every_portrait_of_every_archive(
    session: Session,
    client: TestClient,
    tmp_path: Path,
) -> None:
    archives = [_archive(session, tmp_path, name) for name in ("Старый", "Новый")]
    anna = {corpus.id: _person(session, corpus, "user1") for corpus in archives}
    boris = {corpus.id: _person(session, corpus, "user2") for corpus in archives}
    before = {corpus.id: _reads(client, corpus, anna[corpus.id]) for corpus in archives}
    for corpus in archives:
        everything = json.dumps(before[corpus.id], ensure_ascii=False)
        assert NAMES["user2"] in everything
        assert boris[corpus.id] in everything
        assert SECRET in json.dumps(before[corpus.id]["group"], ensure_ascii=False)
    assert flush_pending_l2_writes()
    assert session.scalar(select(func.count()).select_from(SnapshotReadCache))

    added = client.post("/api/excluded-people", json={"external_id": "user2"})
    assert added.status_code == 200, added.text
    assert session.scalar(select(func.count()).select_from(SnapshotReadCache)) == 0

    for corpus in archives:
        after = _reads(client, corpus, anna[corpus.id])
        for name, answer in after.items():
            if name == "person":  # The score shows the text of nearby messages, theirs too.
                around = [{**m, "excerpt": ""} for m in answer["score"]["messages"]]
                answer = {**answer, "score": {**answer["score"], "messages": around}}
            text = json.dumps(answer, ensure_ascii=False)
            assert boris[corpus.id] not in text, name
            assert SECRET not in text, name
            if name != "person":  # Anna's own words may address him.
                assert f'"{NAMES["user2"]}"' not in text, name
        base = f"/api/corpora/{corpus.id}/participants"
        assert client.get(f"{base}/{boris[corpus.id]}/portrait").status_code == 404
        assert client.get(f"{base}/{boris[corpus.id]}/score").status_code == 404
        score = client.get(f"{base}/{anna[corpus.id]}/score").json()
        assert score == after["person"]["score"]
        partner = {"dimension": "partner", "slice_a": boris[corpus.id]}
        assert client.get(f"{base}/{anna[corpus.id]}/compare", params=partner).status_code == 404
        # His messages stay as messages of an unnamed person.
        coverage = after["group"]["coverage"]
        assert coverage["total_messages"] == 15
        assert coverage["unresolved_sender_messages"] == 6

    person_id = client.get("/api/excluded-people").json()[0]["id"]
    assert client.delete(f"/api/excluded-people/{person_id}").status_code == 204
    for corpus in archives:
        back = _reads(client, corpus, anna[corpus.id])
        assert boris[corpus.id] in json.dumps(back, ensure_ascii=False)


def test_the_joined_view_drops_an_excluded_account(
    session: Session,
    client: TestClient,
    tmp_path: Path,
) -> None:
    corpus = _archive(session, tmp_path, "Чат")
    anna, boris = _person(session, corpus, "user1"), _person(session, corpus, "user2")
    ParticipantIdentityService(session).create_account_link(
        corpus.id,
        participant_a_id=anna,
        participant_b_id=boris,
        relation_kind="same_person_confirmed",
        reason="проверка",
    )
    session.commit()
    client.post("/api/excluded-people", json={"external_id": "user2"})

    answer = client.get(
        f"/api/corpora/{corpus.id}/participants/{anna}/portrait",
        params={"include_linked_accounts": True},
    ).json()

    assert answer["linked_accounts_count"] == 0
    assert answer["outgoing_contributions"]["messages_sent"] == 6
    assert boris not in json.dumps(answer)


def test_the_browser_pack_does_not_carry_an_excluded_person(
    session: Session,
    client: TestClient,
    tmp_path: Path,
) -> None:
    corpus = _archive(session, tmp_path, "Чат")
    boris = _person(session, corpus, "user2").encode()
    snapshot_id = session.scalar(
        select(CorpusSnapshot.id).where(CorpusSnapshot.corpus_id == corpus.id)
    )
    url = f"/api/corpora/{corpus.id}/snapshots/{snapshot_id}/facts-pack"
    assert boris in client.get(url).content
    client.post("/api/excluded-people", json={"external_id": "user2"})
    assert boris not in client.get(url).content


def test_an_answer_still_being_stored_does_not_outlive_the_exclusion(
    session: Session, client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    corpus = _archive(session, tmp_path, "Чат")
    assert flush_pending_l2_writes()
    # Answers are stored by a background thread: hold it back until the person is excluded.
    with monkeypatch.context() as held:
        held.setattr(read_cache, "_ensure_l2_worker_started", lambda: None)
        held.setattr(read_cache, "_L2_WRITE_QUEUE", waiting := queue.Queue())
        _reads(client, corpus, _person(session, corpus, "user1"))
        assert waiting.qsize() == 4
        client.post("/api/excluded-people", json={"external_id": "user2"})
    while not waiting.empty():
        read_cache._execute_l2_write_task(waiting.get())

    assert session.scalar(select(func.count()).select_from(SnapshotReadCache)) == 0

    _reads(client, corpus, _person(session, corpus, "user1"))
    assert flush_pending_l2_writes()
    assert session.scalar(select(func.count()).select_from(SnapshotReadCache)) == 4


def test_nothing_is_saved_when_the_removal_fails(
    session: Session,
    client: TestClient,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    corpus = _archive(session, tmp_path, "Чат")
    _reads(client, corpus, _person(session, corpus, "user1"))
    assert flush_pending_l2_writes()
    stored = session.scalar(select(func.count()).select_from(SnapshotReadCache))

    def fail(*_args: Any) -> None:
        raise RuntimeError("disk")

    monkeypatch.setattr(excluded_people, "purge_person", fail)
    with pytest.raises(RuntimeError):
        ExcludedPeopleService(session).add(external_id="user2")

    session.expire_all()
    assert session.scalar(select(func.count()).select_from(ExcludedPerson)) == 0
    assert session.scalar(select(func.count()).select_from(SnapshotReadCache)) == stored


def test_the_assistant_does_not_describe_an_excluded_person(
    session: Session, client: TestClient, tmp_path: Path
) -> None:
    corpus = _archive(session, tmp_path, "Чат")
    toolbox = toolbox_for(session, corpus.id)
    known = toolbox.inspect_person(person="Борис")
    assert known.ok
    alias = known.skeleton.structured_payload["person"]["alias"]
    assert "Борис" in toolbox.inspect_person(person="Анна", period="январь 2026").text

    client.post("/api/excluded-people", json={"external_id": "user2"})

    for name in ("Борис", alias):
        about = toolbox.inspect_person(person=name)
        assert not about.ok
        assert SECRET not in about.text
    for answer in (
        toolbox.inspect_community(),
        toolbox.inspect_person(person="Вера"),
        toolbox.inspect_person(person="Анна", period="январь 2026"),
    ):
        assert answer.ok, answer.text
        # Anna's own words may address him.
        assert "Борис" not in answer.text.replace("Борис, Борис, палатка есть", "")

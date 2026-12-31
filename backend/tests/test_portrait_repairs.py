"""What a portrait may say about a person: own words only, real links, a real middle person."""

from __future__ import annotations

import io
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from mcp_archive import toolbox_for
from sqlalchemy import create_engine, delete, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from prometheus_observatory.api import get_session, router
from prometheus_observatory.identity import ParticipantIdentityService
from prometheus_observatory.importers.service import ImportService
from prometheus_observatory.models import (
    Base,
    Corpus,
    Participant,
    SnapshotMessageFact,
)
from prometheus_observatory.object_store import ContentAddressedStore
from prometheus_observatory.read_cache import clear_all_read_caches

T0 = datetime(2026, 1, 5, 9, tzinfo=UTC)
LONG = "Подробный рассказ о том, как мы вчера собирали палатку под дождём и что из этого вышло"
NAMES = {"user1": "Анна", "user2": "Борис", "user3": "Вера", "user4": "Глеб", "user5": "Дина"}


@pytest.fixture
def session() -> Any:
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    clear_all_read_caches()
    with Session(engine, expire_on_commit=False) as opened:
        yield opened
    clear_all_read_caches()


@pytest.fixture
def client(session: Session) -> TestClient:
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_session] = lambda: session
    return TestClient(app)


class Chat:
    """Invented messages, one per minute."""

    def __init__(self) -> None:
        self.messages: list[dict[str, Any]] = []
        self.start = T0

    def say(self, person: str, text: Any, *, reply_to: int | None = None, **extra: Any) -> int:
        ident = len(self.messages) + 1
        message = {
            "id": ident,
            "type": "message",
            "date": (self.start + timedelta(minutes=ident)).isoformat(),
            "from": NAMES[person],
            "from_id": person,
            "text": text,
            **extra,
        }
        if reply_to is not None:
            message["reply_to_message_id"] = reply_to
        self.messages.append(message)
        return ident

    def load(self, session: Session, tmp_path: Path, name: str = "Чат") -> Corpus:
        corpus = Corpus(name=name, language="ru")
        session.add(corpus)
        session.commit()
        payload = {"id": name, "name": name, "messages": self.messages}
        stored = ContentAddressedStore(tmp_path / f"store-{corpus.id}").put_stream(
            io.BytesIO(json.dumps(payload, ensure_ascii=False).encode())
        )
        ImportService(session).import_object(
            corpus, stored, "export.json", "application/json", "telegram"
        )
        return corpus


def _person(session: Session, corpus: Corpus, person: str) -> str:
    found = session.scalar(
        select(Participant.id).where(
            Participant.corpus_id == corpus.id, Participant.display_name == NAMES[person]
        )
    )
    assert found is not None
    return found


def _portrait(client: TestClient, corpus: Corpus, participant_id: str, **params: Any) -> dict:
    response = client.get(
        f"/api/corpora/{corpus.id}/participants/{participant_id}/portrait", params=params
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_forwarded_messages_are_not_the_persons_own_words(
    session: Session, client: TestClient, tmp_path: Path
) -> None:
    chat = Chat()
    for _ in range(4):
        chat.say("user1", "Коротко раз")
    first = chat.say("user1", f"{LONG}, правда?", forwarded_from="Канал новостей")
    chat.say("user2", "Спасибо, что прислали", reply_to=first)
    chat.say("user1", f"{LONG}, правда?", forwarded_from=None, forwarded_from_id="channel77")
    corpus = chat.load(session, tmp_path)

    out = _portrait(client, corpus, _person(session, corpus, "user1"))["outgoing_contributions"]

    assert out["messages_sent"] == 6
    assert out["forwarded_messages"] == 2
    assert out["questions_asked"] == 0
    assert out["question_rate"] == 0
    assert out["substantive_messages_count"] == 0
    assert out["median_message_chars"] == 11
    cards = out["representative_turns"] + out["atypical_or_exception_turns"]
    assert cards
    assert all("палатку" not in card["excerpt"] for card in cards)


def test_shares_of_text_are_counted_over_own_messages(
    session: Session, client: TestClient, tmp_path: Path
) -> None:
    chat = Chat()
    chat.say("user1", "Кто пойдёт завтра в поход?")
    chat.say("user1", LONG)
    chat.say("user1", LONG, forwarded_from="Канал новостей")
    chat.say("user1", LONG, forwarded_from="Канал новостей")
    corpus = chat.load(session, tmp_path)

    out = _portrait(client, corpus, _person(session, corpus, "user1"))["outgoing_contributions"]

    assert out["question_rate"] == 0.5
    assert out["substantive_rate"] == 0.5


def test_quotes_and_links_do_not_make_a_message_long(
    session: Session, client: TestClient, tmp_path: Path
) -> None:
    chat = Chat()
    chat.say("user1", f"> {LONG}\nда, согласна")
    chat.say("user1", f"https://example.test/{'a' * 90}?q=1")
    corpus = chat.load(session, tmp_path)

    out = _portrait(client, corpus, _person(session, corpus, "user1"))["outgoing_contributions"]

    assert out["substantive_messages_count"] == 0
    assert out["questions_asked"] == 0


def test_a_question_follows_the_shared_rule(
    session: Session, client: TestClient, tmp_path: Path
) -> None:
    chat = Chat()
    chat.say("user1", "Правда??")
    chat.say("user1", "смотри сюда вот https://example.test/?q=1")
    chat.say("user1", "подскажите хорошего врача")
    corpus = chat.load(session, tmp_path)
    person = _person(session, corpus, "user1")

    assert _portrait(client, corpus, person)["outgoing_contributions"]["questions_asked"] == 1
    compare = client.get(
        f"/api/corpora/{corpus.id}/participants/{person}/compare", params={"dimension": "purpose"}
    ).json()
    assert compare["slice_a"]["label"] == "Вопросы и просьбы о совете"
    assert compare["slice_a"]["eligible_messages"] == 1
    assert compare["slice_b"]["label"] == "Остальные реплики"
    assert compare["slice_b"]["eligible_messages"] == 2


def test_slices_measure_only_own_words(
    session: Session, client: TestClient, tmp_path: Path
) -> None:
    chat = Chat()
    chat.say("user1", "Кто пойдёт завтра в поход?")
    chat.say("user1", "Коротко раз")
    chat.say("user1", LONG, forwarded_from="Канал новостей")
    corpus = chat.load(session, tmp_path)
    person = _person(session, corpus, "user1")

    rest = client.get(
        f"/api/corpora/{corpus.id}/participants/{person}/compare", params={"dimension": "purpose"}
    ).json()["slice_b"]

    assert rest["eligible_messages"] == 2
    assert rest["own_messages"] == 1
    assert rest["substantive_count"] == 0
    assert rest["median_chars"] == 11
    assert all("палатку" not in card["excerpt"] for card in rest["representative_turns"])


def test_portrait_is_the_same_without_stored_facts(
    session: Session, client: TestClient, tmp_path: Path
) -> None:
    chat = Chat()
    chat.say("user1", "Кто пойдёт завтра в поход?")
    chat.say("user1", f"> {LONG}\nда, согласна")
    chat.say("user1", LONG, forwarded_from="Канал новостей")
    chat.say("user2", "Я пойду", reply_to=1)
    corpus = chat.load(session, tmp_path)
    person = _person(session, corpus, "user1")
    with_facts = _portrait(client, corpus, person)

    session.execute(delete(SnapshotMessageFact))
    session.commit()
    clear_all_read_caches()

    assert _portrait(client, corpus, person) == with_facts


def test_a_person_is_compared_with_the_median_person(
    session: Session, client: TestClient, tmp_path: Path
) -> None:
    chat = Chat()
    for person, questions, total in (
        ("user1", 5, 10),
        ("user2", 1, 10),
        ("user3", 2, 10),
        ("user4", 180, 200),  # one heavy writer must not set the comparison
        ("user5", 9, 9),  # too few messages to be compared with
    ):
        for number in range(total):
            chat.say(person, "Кто пойдёт завтра в поход?" if number < questions else "Коротко раз")
    corpus = chat.load(session, tmp_path)

    out = _portrait(client, corpus, _person(session, corpus, "user1"))["outgoing_contributions"]

    assert out["question_rate"] == 0.5
    baseline = out["group_baseline"]
    assert baseline["available"] is True
    assert baseline["people"] == 3
    assert baseline["min_own_messages"] == 10
    assert baseline["question_rate"] == 0.2


def test_reply_rate_is_compared_with_the_median_person(
    session: Session, client: TestClient, tmp_path: Path
) -> None:
    chat = Chat()
    for person, answered in (("user1", 0), ("user2", 1), ("user3", 4), ("user4", 9)):
        for number in range(10):
            ident = chat.say(person, "Коротко раз")
            if number < answered:
                chat.say("user5", "Ага", reply_to=ident)
    corpus = chat.load(session, tmp_path)

    portrait = _portrait(
        client, corpus, _person(session, corpus, "user1"), censor_window_hours=0
    )

    # Answered shares of the others: .1, .4, .9 and nobody answered the fifth person.
    assert portrait["incoming_reception"]["group_baseline_reply_rate_confirmed"] == 0.25


def test_there_is_no_comparison_without_three_other_people(
    session: Session, client: TestClient, tmp_path: Path
) -> None:
    chat = Chat()
    for person in ("user1", "user2", "user3"):
        for _ in range(12):
            chat.say(person, "Коротко раз")
    corpus = chat.load(session, tmp_path)

    portrait = _portrait(client, corpus, _person(session, corpus, "user1"))

    baseline = portrait["outgoing_contributions"]["group_baseline"]
    assert baseline["available"] is False
    assert baseline["people"] == 0
    assert baseline["question_rate"] is None
    assert portrait["incoming_reception"]["group_baseline_reply_rate_confirmed"] is None


def _link(session: Session, corpus: Corpus, one: str, other: str, kind: str) -> None:
    ParticipantIdentityService(session).create_account_link(
        corpus.id,
        participant_a_id=one,
        participant_b_id=other,
        relation_kind=kind,
        reason="Синтетическая связь",
    )
    session.commit()


def test_only_confirmed_accounts_are_joined(
    session: Session, client: TestClient, tmp_path: Path
) -> None:
    chat = Chat()
    for person in ("user1", "user2", "user3"):
        chat.say(person, "Коротко раз")
    corpus = chat.load(session, tmp_path)
    me, confirmed, suspected = (_person(session, corpus, f"user{n}") for n in (1, 2, 3))
    _link(session, corpus, me, confirmed, "same_person_confirmed")
    _link(session, corpus, me, suspected, "same_person_suspected")

    portrait = _portrait(client, corpus, me, include_linked_accounts=True)

    assert portrait["linked_accounts_count"] == 1
    assert {account["id"] for account in portrait["included_accounts"]} == {me, confirmed}
    assert portrait["outgoing_contributions"]["messages_sent"] == 2
    roster = client.get(f"/api/corpora/{corpus.id}/participants").json()
    linked = {row["id"]: row["linked_accounts_count"] for row in roster["participants"]}
    assert linked == {me: 1, confirmed: 1, suspected: 0}


def test_another_account_of_the_same_person_is_not_one_of_the_others(
    session: Session, client: TestClient, tmp_path: Path
) -> None:
    chat = Chat()
    for person in ("user1", "user2", "user3", "user4", "user5"):
        for _ in range(10):
            chat.say(person, "Коротко раз")
    corpus = chat.load(session, tmp_path)
    ids = [_person(session, corpus, f"user{n}") for n in range(1, 6)]
    _link(session, corpus, ids[0], ids[1], "same_person_confirmed")

    alone = _portrait(client, corpus, ids[0])["outgoing_contributions"]["group_baseline"]

    assert alone["people"] == 3


def test_the_portrait_of_a_period_also_counts_own_words_only(
    session: Session, tmp_path: Path
) -> None:
    chat = Chat()
    chat.say("user1", "Кто пойдёт завтра в поход?")
    chat.say("user1", LONG, forwarded_from="Канал новостей")
    chat.say("user2", "Коротко раз")
    corpus = chat.load(session, tmp_path)

    answer = toolbox_for(session, corpus.id).inspect_person(
        person=NAMES["user1"], period="январь 2026"
    )

    assert answer.ok, answer.text
    assert "вопросов 100" in answer.text
    assert "содержательных 0" in answer.text
    assert "медиана длины 26 симв." in answer.text

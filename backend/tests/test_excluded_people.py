"""SAFE-06/08: excluded-people routes, places, and the checked mark."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, select
from sqlalchemy.orm import Session

from prometheus_observatory.api import router
from prometheus_observatory.config import get_settings
from prometheus_observatory.database import create_configured_engine, get_session
from prometheus_observatory.models import (
    Conversation,
    Corpus,
    Message,
    Participant,
    ParticipantAccountLink,
    ParticipantIdentity,
)
from prometheus_observatory.slicing import CorpusSliceService

ROOT = Path(__file__).parents[2]
PRE_EXCLUDED_PEOPLE = "a7b8c9d0e1f2"


def _client(db_session: Session) -> TestClient:
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_session] = lambda: db_session
    return TestClient(app)


def _corpus(session: Session, name: str = "Исключения") -> Corpus:
    corpus = Corpus(name=name, language="ru", privacy_policy="LOCAL_ONLY")
    session.add(corpus)
    session.commit()
    return corpus


def _write_export(path: Path, messages: list[dict], **extra: object) -> Path:
    payload = {
        "id": "chat-exclude-1",
        "name": "Вымышленный чат",
        "type": "private_supergroup",
        "messages": messages,
        **extra,
    }
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


def _import_json(
    client: TestClient, corpus_id: str, path: Path, monkeypatch: pytest.MonkeyPatch, store: Path
) -> None:
    monkeypatch.setenv("PROMETHEUS_OBJECT_STORE", str(store))
    get_settings.cache_clear()
    with path.open("rb") as handle:
        response = client.post(
            f"/api/corpora/{corpus_id}/imports/telegram",
            files={"file": (path.name, handle, "application/json")},
        )
    assert response.status_code == 200, response.text


MESSAGES = [
    {
        "id": 1,
        "type": "message",
        "date": "2025-01-01T09:00:00+00:00",
        "from": "Анна",
        "from_id": "user101",
        "text": "Сообщение Анны",
    },
    {
        "id": 2,
        "type": "message",
        "date": "2025-01-02T09:00:00+00:00",
        "from": "Борис",
        "from_id": "user202",
        "text": "Сообщение Бориса",
    },
]


def test_add_by_bare_number_and_reject_html_username(db_session: Session) -> None:
    client = _client(db_session)
    created = client.post("/api/excluded-people", json={"external_id": "101"})
    assert created.status_code == 200, created.text
    assert created.json()["stored"][0]["external_id"] == "user101"
    listed = client.get("/api/excluded-people")
    assert listed.status_code == 200
    assert listed.json()[0]["external_id"] == "user101"
    rejected = client.post("/api/excluded-people", json={"external_id": "username:anna"})
    assert rejected.status_code == 422
    assert "нет номера" in rejected.json()["detail"]


def test_add_by_participant_stores_numbered_linked_accounts(
    db_session: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    corpus = _corpus(db_session)
    client = _client(db_session)
    export = _write_export(tmp_path / "chat.json", MESSAGES)
    _import_json(client, corpus.id, export, monkeypatch, tmp_path / "objects")
    anna = db_session.scalar(
        select(ParticipantIdentity).where(ParticipantIdentity.external_id == "user101")
    )
    boris = db_session.scalar(
        select(ParticipantIdentity).where(ParticipantIdentity.external_id == "user202")
    )
    assert anna is not None and boris is not None
    db_session.add(
        ParticipantAccountLink(
            corpus_id=corpus.id,
            participant_a_id=anna.participant_id,
            participant_b_id=boris.participant_id,
            relation_kind="same_person_confirmed",
            status="active",
            reason="проверка",
        )
    )
    db_session.commit()
    response = client.post("/api/excluded-people", json={"participant_id": anna.participant_id})
    assert response.status_code == 200, response.text
    stored = {item["external_id"] for item in response.json()["stored"]}
    assert stored == {"user101", "user202"}


def test_add_by_participant_walks_confirmed_links_transitively(
    db_session: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    corpus = _corpus(db_session)
    client = _client(db_session)
    export = _write_export(
        tmp_path / "chat.json",
        [
            *MESSAGES,
            {
                "id": 3,
                "type": "message",
                "date": "2025-01-03T09:00:00+00:00",
                "from": "Вера",
                "from_id": "user303",
                "text": "Сообщение Веры",
            },
        ],
    )
    _import_json(client, corpus.id, export, monkeypatch, tmp_path / "objects")
    identities = {
        row.external_id: row
        for row in db_session.scalars(select(ParticipantIdentity)).all()
    }
    anna = identities["user101"]
    boris = identities["user202"]
    vera = identities["user303"]
    db_session.add_all(
        [
            ParticipantAccountLink(
                corpus_id=corpus.id,
                participant_a_id=anna.participant_id,
                participant_b_id=boris.participant_id,
                relation_kind="same_person_confirmed",
                status="active",
                reason="проверка",
            ),
            ParticipantAccountLink(
                corpus_id=corpus.id,
                participant_a_id=boris.participant_id,
                participant_b_id=vera.participant_id,
                relation_kind="same_person_confirmed",
                status="active",
                reason="проверка",
            ),
        ]
    )
    db_session.commit()
    response = client.post("/api/excluded-people", json={"participant_id": anna.participant_id})
    assert response.status_code == 200, response.text
    stored = {item["external_id"] for item in response.json()["stored"]}
    assert stored == {"user101", "user202", "user303"}


def test_html_participant_without_number_is_rejected(db_session: Session) -> None:
    corpus = _corpus(db_session)
    participant = Participant(corpus_id=corpus.id, display_name="Анна", pseudonym="Участник 1")
    db_session.add(participant)
    db_session.flush()
    db_session.add(
        ParticipantIdentity(
            participant_id=participant.id,
            corpus_id=corpus.id,
            platform="telegram_html",
            source_namespace="html",
            external_id="username:anna",
            display_name="Анна",
        )
    )
    db_session.commit()
    client = _client(db_session)
    response = client.post("/api/excluded-people", json={"participant_id": participant.id})
    assert response.status_code == 422
    assert response.json()["detail"] == (
        "У этого участника нет номера. Найдите его в архиве из JSON."
    )


def test_places_lists_slice_html_and_merged_corpora(
    db_session: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = _client(db_session)
    json_corpus = _corpus(db_session, "JSON")
    export = _write_export(tmp_path / "chat.json", MESSAGES)
    _import_json(client, json_corpus.id, export, monkeypatch, tmp_path / "objects")
    slice_created = CorpusSliceService(db_session).create_date_slice(
        json_corpus.id,
        date_from="2025-01-01",
        date_to_exclusive="2025-01-03",
        name="Срез января",
    )
    html_corpus = _corpus(db_session, "HTML")
    html_person = Participant(
        corpus_id=html_corpus.id, display_name="Анна", pseudonym="Участник 1"
    )
    db_session.add(html_person)
    db_session.flush()
    db_session.add(
        ParticipantIdentity(
            participant_id=html_person.id,
            corpus_id=html_corpus.id,
            platform="telegram_html",
            source_namespace="html",
            external_id="username:anna",
            display_name="Анна",
        )
    )
    conversation = Conversation(
        corpus_id=html_corpus.id,
        platform="telegram_html",
        source_namespace="html",
        external_id="html-chat",
        title="HTML",
    )
    db_session.add(conversation)
    db_session.flush()
    db_session.add(
        Message(
            conversation_id=conversation.id,
            external_id="1",
            sender_id=html_person.id,
            sent_at=datetime(2025, 1, 1, tzinfo=UTC),
            source_local_timestamp="2025-01-01T09:00:00",
            resolved_timestamp=datetime(2025, 1, 1, tzinfo=UTC),
            raw_metadata={"sender_external_id": None},
        )
    )
    merged = _corpus(db_session, "Склейка")
    merged_person = Participant(
        corpus_id=merged.id, display_name="Анна", pseudonym="Участник 1"
    )
    db_session.add(merged_person)
    db_session.flush()
    db_session.add(
        ParticipantIdentity(
            participant_id=merged_person.id,
            corpus_id=merged.id,
            platform="telegram",
            source_namespace="telegram",
            external_id="user101",
            display_name="Анна",
        )
    )
    merged_conversation = Conversation(
        corpus_id=merged.id,
        platform="telegram",
        source_namespace="telegram",
        external_id="merged-chat",
        title="Склейка",
    )
    db_session.add(merged_conversation)
    db_session.flush()
    db_session.add(
        Message(
            conversation_id=merged_conversation.id,
            external_id="1",
            sender_id=merged_person.id,
            sent_at=datetime(2025, 1, 1, tzinfo=UTC),
            source_local_timestamp="2025-01-01T09:00:00",
            resolved_timestamp=datetime(2025, 1, 1, tzinfo=UTC),
            raw_metadata={"sender_external_id": "username:anna"},
        )
    )
    db_session.commit()

    added = client.post("/api/excluded-people", json={"external_id": "user101"})
    person_id = added.json()["stored"][0]["id"]
    places = client.get(f"/api/excluded-people/{person_id}/places")
    assert places.status_code == 200, places.text
    payload = places.json()
    by_id = {item["corpus_id"]: item for item in payload["places"]}
    assert json_corpus.id in by_id
    assert by_id[json_corpus.id]["cannot_verify"] is False
    assert slice_created["corpus_id"] in by_id
    assert html_corpus.id in by_id
    assert by_id[html_corpus.id]["cannot_verify"] is True
    assert merged.id in by_id
    assert by_id[merged.id]["cannot_verify"] is True
    assert payload["incomplete_reason"] == "Не закончено: старый архив нельзя проверить"

    checked = client.post(
        f"/api/excluded-people/{person_id}/checked",
        json={"corpus_id": html_corpus.id},
    )
    assert checked.status_code == 200
    html_place = next(
        (item for item in checked.json()["places"] if item["corpus_id"] == html_corpus.id),
        None,
    )
    assert html_place is None

    other = client.post("/api/excluded-people", json={"external_id": "user202"})
    other_id = other.json()["stored"][0]["id"]
    other_places = client.get(f"/api/excluded-people/{other_id}/places").json()
    other_html = next(
        item for item in other_places["places"] if item["corpus_id"] == html_corpus.id
    )
    assert other_html["cannot_verify"] is True

    still_there = client.post(
        f"/api/excluded-people/{person_id}/checked",
        json={"corpus_id": merged.id},
    )
    merged_place = next(
        item for item in still_there.json()["places"] if item["corpus_id"] == merged.id
    )
    assert merged_place["message_count"] == 1
    assert merged_place["cannot_verify"] is False


def test_delete_excluded_person(db_session: Session) -> None:
    client = _client(db_session)
    created = client.post("/api/excluded-people", json={"external_id": "user303"})
    person_id = created.json()["stored"][0]["id"]
    deleted = client.delete(f"/api/excluded-people/{person_id}")
    assert deleted.status_code == 204
    assert client.get("/api/excluded-people").json() == []
    missing = client.get(f"/api/excluded-people/{person_id}/places")
    assert missing.status_code == 404


def _alembic(database_url: str, command: str, revision: str) -> None:
    completed = subprocess.run(
        [
            sys.executable,
            "-m",
            "alembic",
            "-c",
            str(ROOT / "backend" / "alembic.ini"),
            command,
            revision,
        ],
        cwd=ROOT,
        env={**os.environ, "PROMETHEUS_DATABASE_URL": database_url},
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr


def _assert_excluded_people_round_trip(database_url: str) -> None:
    _alembic(database_url, "upgrade", "head")
    engine = create_configured_engine(database_url)
    columns = {column["name"] for column in inspect(engine).get_columns("excluded_people")}
    assert {"id", "external_id", "checked_corpus_ids", "created_at"} <= columns
    engine.dispose()

    _alembic(database_url, "downgrade", PRE_EXCLUDED_PEOPLE)
    engine = create_engine(database_url)
    assert "excluded_people" not in inspect(engine).get_table_names()
    engine.dispose()
    _alembic(database_url, "upgrade", "head")


def test_excluded_people_migration_on_sqlite(tmp_path: Path) -> None:
    _assert_excluded_people_round_trip(f"sqlite:///{tmp_path / 'excluded.db'}")

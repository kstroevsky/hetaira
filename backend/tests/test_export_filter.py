"""SAFE-06/08: filter a Telegram JSON export and keep excluded people out of later imports."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from prometheus_observatory.api import router
from prometheus_observatory.config import get_settings
from prometheus_observatory.database import get_session
from prometheus_observatory.export_filter import ExportFilterError, write_without_people
from prometheus_observatory.importers.service import ImportInterrupted, ImportService
from prometheus_observatory.models import (
    Corpus,
    ExcludedPerson,
    ImportRun,
    Message,
    Participant,
    ParticipantIdentity,
    ResponseRelation,
    SnapshotMessageObservation,
)
from prometheus_observatory.object_store import ContentAddressedStore


def _export(messages: list[dict], **extra: object) -> dict:
    payload = {
        "id": "chat-filter-1",
        "name": "Вымышленный чат",
        "type": "private_supergroup",
        "messages": messages,
    }
    payload.update(extra)
    return payload


def _write(path: Path, payload: dict) -> Path:
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


def _client(db_session: Session) -> TestClient:
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_session] = lambda: db_session
    return TestClient(app)


def _corpus(session: Session) -> Corpus:
    corpus = Corpus(name="Фильтр", language="ru", privacy_policy="LOCAL_ONLY")
    session.add(corpus)
    session.commit()
    return corpus


def test_empty_exclusion_list_copies_bytes(tmp_path: Path) -> None:
    source = _write(
        tmp_path / "in.json",
        _export(
            [
                {
                    "id": 1,
                    "type": "message",
                    "date": "2025-01-01T09:00:00+00:00",
                    "from": "Анна",
                    "from_id": "user101",
                    "text": "Привет",
                }
            ]
        ),
    )
    target = tmp_path / "out.json"
    result = write_without_people(source, target, frozenset())
    assert target.read_bytes() == source.read_bytes()
    assert result.kept_messages == 0


def test_filter_removes_messages_service_events_and_reaction_entries(tmp_path: Path) -> None:
    source = _write(
        tmp_path / "in.json",
        _export(
            [
                {
                    "id": 1,
                    "type": "message",
                    "date": "2025-01-01T09:00:00+00:00",
                    "from": "Анна",
                    "from_id": "user101",
                    "text": "Вопрос",
                    "reactions": [
                        {
                            "emoji": "👍",
                            "count": 2,
                            "recent": [
                                {"from_id": "user202", "from": "Борис"},
                                {"from_id": "user101", "from": "Анна"},
                            ],
                        }
                    ],
                },
                {
                    "id": 2,
                    "type": "message",
                    "date": "2025-01-01T09:01:00+00:00",
                    "from": "Борис",
                    "from_id": "user202",
                    "text": "Ответ",
                    "reply_to_message_id": 1,
                },
                {
                    "id": 3,
                    "type": "service",
                    "date": "2025-01-01T09:02:00+00:00",
                    "actor": "Анна",
                    "actor_id": "user101",
                    "action": "invite_members",
                },
            ]
        ),
    )
    target = tmp_path / "out.json"
    result = write_without_people(source, target, {"user101"})
    payload = json.loads(target.read_text(encoding="utf-8"))
    assert [item["id"] for item in payload["messages"]] == [2]
    assert payload["messages"][0]["reply_to_message_id"] == 1
    assert result.removed_messages == 1
    assert result.removed_service_events == 1
    kept_source = json.loads(source.read_text(encoding="utf-8"))
    assert kept_source["messages"][0]["reactions"][0]["recent"][1]["from_id"] == "user101"


def test_filter_keeps_non_integer_location_numbers(tmp_path: Path) -> None:
    kept = {
        "id": 1,
        "type": "message",
        "date": "2025-01-01T09:00:00+00:00",
        "date_unixtime": "1735722000",
        "from": "Борис",
        "from_id": "user202",
        "text": "Точка на карте",
        "location_information": {"latitude": 12.3456, "longitude": 65.4321},
    }
    source = _write(
        tmp_path / "in.json",
        _export(
            [
                kept,
                {
                    "id": 2,
                    "type": "message",
                    "date": "2025-01-01T09:01:00+00:00",
                    "from": "Анна",
                    "from_id": "user101",
                    "text": "Другое",
                },
            ]
        ),
    )
    target = tmp_path / "out.json"
    result = write_without_people(source, target, {"user101"})
    payload = json.loads(target.read_text(encoding="utf-8"))
    assert result.kept_messages == 1
    assert payload["messages"] == [kept]
    assert payload["name"] == "Вымышленный чат"
    assert payload["id"] == "chat-filter-1"


def test_filter_strips_reaction_entries_on_kept_messages(tmp_path: Path) -> None:
    source = _write(
        tmp_path / "in.json",
        _export(
            [
                {
                    "id": 1,
                    "type": "message",
                    "date": "2025-01-01T09:00:00+00:00",
                    "from": "Борис",
                    "from_id": "user202",
                    "text": "Текст",
                    "reactions": [
                        {
                            "emoji": "👍",
                            "count": 2,
                            "recent": [
                                {"from_id": "user202", "from": "Борис"},
                                {"from_id": "user101", "from": "Анна"},
                            ],
                        }
                    ],
                }
            ]
        ),
    )
    target = tmp_path / "out.json"
    result = write_without_people(source, target, {"user101"})
    payload = json.loads(target.read_text(encoding="utf-8"))
    recent = payload["messages"][0]["reactions"][0]["recent"]
    assert recent == [{"from_id": "user202", "from": "Борис"}]
    assert result.removed_reaction_entries == 1


def test_filter_cleans_the_people_a_merged_export_keeps(tmp_path: Path) -> None:
    def named(*people: str) -> list[dict[str, object]]:
        return [{"reaction": "👍", "from_id": who, "from": "Имя"} for who in people]

    history = [
        {"export_index": 0, "reactions": [{"emoji": "👍", "count": 2, "recent": named("user101")}]},
        {"export_index": 1, "reactions": [{"emoji": "👍", "count": 3}]},
    ]
    merged = {"reactors": named("user101", "user202"), "reaction_history": history}
    source = tmp_path / "merged.json"
    message = {
        "id": 1,
        "type": "message",
        "date": "2025-01-01T09:00:00+00:00",
        "from_id": "user202",
        "text": "Текст",
        "reactions": [{"emoji": "👍", "count": 3}],
        "hetaira_merge": merged,
    }
    source.write_text(
        json.dumps({"hetaira_merge_manifest": {}, "messages": [message]}), encoding="utf-8"
    )
    target = tmp_path / "out.json"
    result = write_without_people(source, target, {"user101"})

    written = target.read_text(encoding="utf-8")
    assert "user101" not in written
    (kept,) = json.loads(written)["messages"]
    assert kept["hetaira_merge"]["reactors"] == named("user202")
    counts = [step["reactions"][0]["count"] for step in kept["hetaira_merge"]["reaction_history"]]
    assert counts == [2, 3]
    assert result.removed_reaction_entries == 2


def test_broken_json_leaves_no_target(tmp_path: Path) -> None:
    source = tmp_path / "broken.json"
    source.write_text("{not json", encoding="utf-8")
    target = tmp_path / "out.json"
    with pytest.raises(ExportFilterError):
        write_without_people(source, target, {"user101"})
    assert not target.exists()


def test_merged_file_without_numbered_author_is_rejected(tmp_path: Path) -> None:
    source = _write(
        tmp_path / "merged.json",
        _export(
            [
                {
                    "id": 1,
                    "type": "message",
                    "date": "2025-01-01T09:00:00+00:00",
                    "from": "Анна",
                    "text": "Без номера",
                }
            ],
            hetaira_merge_manifest={"counts": {}},
        ),
    )
    target = tmp_path / "out.json"
    with pytest.raises(ExportFilterError):
        write_without_people(source, target, {"user101"})
    assert not target.exists()


def test_ordinary_json_counts_messages_without_a_number(tmp_path: Path) -> None:
    source = _write(
        tmp_path / "in.json",
        _export(
            [
                {
                    "id": 1,
                    "type": "message",
                    "date": "2025-01-01T09:00:00+00:00",
                    "from": "Анна",
                    "text": "Без номера",
                }
            ]
        ),
    )
    target = tmp_path / "out.json"
    result = write_without_people(source, target, {"user101"})
    assert result.messages_without_reliable_id == 1
    assert json.loads(target.read_text(encoding="utf-8"))["messages"][0]["id"] == 1


def _sample_messages() -> list[dict]:
    return [
        {
            "id": 1,
            "type": "message",
            "date": "2025-01-01T09:00:00+00:00",
            "from": "Анна",
            "from_id": "user101",
            "text": "Сообщение Анны",
            "reactions": [
                {
                    "emoji": "👍",
                    "count": 1,
                    "recent": [{"from_id": "user101", "from": "Анна"}],
                }
            ],
        },
        {
            "id": 2,
            "type": "message",
            "date": "2025-01-01T09:01:00+00:00",
            "from": "Борис",
            "from_id": "user202",
            "text": "Ответ Бориса",
            "reply_to_message_id": 1,
        },
        {
            "id": 3,
            "type": "service",
            "date": "2025-01-01T09:02:00+00:00",
            "actor": "Анна",
            "actor_id": "user101",
            "action": "pin_message",
        },
    ]


def test_http_import_drops_excluded_person_from_archive_and_store(
    db_session: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PROMETHEUS_OBJECT_STORE", str(tmp_path / "objects"))
    get_settings.cache_clear()
    db_session.add(ExcludedPerson(external_id="user101", checked_corpus_ids=[]))
    db_session.commit()
    corpus = _corpus(db_session)
    export_path = _write(tmp_path / "chat.json", _export(_sample_messages()))
    client = _client(db_session)
    with export_path.open("rb") as handle:
        response = client.post(
            f"/api/corpora/{corpus.id}/imports/telegram",
            files={"file": ("chat.json", handle, "application/json")},
        )
    assert response.status_code == 200, response.text
    identities = list(db_session.scalars(select(ParticipantIdentity.external_id)))
    assert "user101" not in identities
    assert "user202" in identities
    texts = [
        row[0]
        for row in db_session.execute(
            select(Message.raw_metadata)
        )
    ]
    senders = {item.get("sender_external_id") for item in texts}
    assert "user101" not in senders
    reply = db_session.scalar(select(Message).where(Message.external_id == "2"))
    assert reply is not None
    assert reply.reply_to_external_id == "1"
    assert db_session.scalar(select(func.count()).select_from(ResponseRelation)) == 0
    observations = list(db_session.scalars(select(SnapshotMessageObservation)))
    for observation in observations:
        for reaction in observation.reactions or []:
            for entry in reaction.get("recent") or []:
                assert entry.get("from_id") != "user101"
    stored_files = list((tmp_path / "objects").rglob("*"))
    stored_text = ""
    for path in stored_files:
        if path.is_file():
            stored_text += path.read_text(encoding="utf-8", errors="ignore")
    assert "user101" not in stored_text
    assert db_session.scalar(select(func.count()).select_from(Participant)) == 1


def test_later_import_does_not_bring_excluded_person_back(
    db_session: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PROMETHEUS_OBJECT_STORE", str(tmp_path / "objects"))
    get_settings.cache_clear()
    corpus = _corpus(db_session)
    export_path = _write(tmp_path / "chat.json", _export(_sample_messages()))
    client = _client(db_session)
    with export_path.open("rb") as handle:
        first = client.post(
            f"/api/corpora/{corpus.id}/imports/telegram",
            files={"file": ("chat.json", handle, "application/json")},
        )
    assert first.status_code == 200, first.text
    db_session.add(ExcludedPerson(external_id="user101", checked_corpus_ids=[]))
    db_session.commit()
    other = _corpus(db_session)
    with export_path.open("rb") as handle:
        second = client.post(
            f"/api/corpora/{other.id}/imports/telegram",
            files={"file": ("chat.json", handle, "application/json")},
        )
    assert second.status_code == 200, second.text
    other_ids = list(
        db_session.scalars(
            select(ParticipantIdentity.external_id).where(
                ParticipantIdentity.corpus_id == other.id
            )
        )
    )
    assert other_ids == ["user202"]


def test_http_broken_json_is_rejected_without_leaving_store_files(
    db_session: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    objects = tmp_path / "objects"
    monkeypatch.setenv("PROMETHEUS_OBJECT_STORE", str(objects))
    get_settings.cache_clear()
    db_session.add(ExcludedPerson(external_id="user101", checked_corpus_ids=[]))
    db_session.commit()
    corpus = _corpus(db_session)
    broken = tmp_path / "broken.json"
    broken.write_text("{not json", encoding="utf-8")
    client = _client(db_session)
    with broken.open("rb") as handle:
        response = client.post(
            f"/api/corpora/{corpus.id}/imports/telegram",
            files={"file": ("broken.json", handle, "application/json")},
        )
    assert response.status_code == 422
    leftovers = [path for path in objects.rglob("*") if path.is_file()] if objects.exists() else []
    assert leftovers == []


def test_html_import_with_exclusion_list_is_rejected(
    db_session: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PROMETHEUS_OBJECT_STORE", str(tmp_path / "objects"))
    get_settings.cache_clear()
    db_session.add(ExcludedPerson(external_id="user101", checked_corpus_ids=[]))
    db_session.commit()
    corpus = _corpus(db_session)
    html = tmp_path / "messages.html"
    html.write_text("<html><body>чат</body></html>", encoding="utf-8")
    client = _client(db_session)
    with html.open("rb") as handle:
        response = client.post(
            f"/api/corpora/{corpus.id}/imports/telegram_html",
            files={"file": ("messages.html", handle, "text/html")},
        )
    assert response.status_code == 422
    assert "Используйте JSON" in response.text


def test_resume_refuses_when_a_person_was_excluded_after_the_run_began(
    db_session: Session, tmp_path: Path
) -> None:
    corpus = _corpus(db_session)
    export_path = _write(tmp_path / "chat.json", _export(_sample_messages()))
    stored = ContentAddressedStore(tmp_path / "objects").put_stream(export_path.open("rb"))
    with pytest.raises(ImportInterrupted):
        ImportService(db_session).import_object(
            corpus,
            stored,
            "chat.json",
            "application/json",
            "telegram",
            interrupt_after=1,
        )
    run = db_session.scalar(select(ImportRun).where(ImportRun.corpus_id == corpus.id))
    assert run is not None
    db_session.add(
        ExcludedPerson(
            external_id="user101",
            checked_corpus_ids=[],
            created_at=datetime.now(UTC) + timedelta(seconds=1),
        )
    )
    db_session.commit()
    client = _client(db_session)
    response = client.post(f"/api/imports/{run.id}/resume")
    assert response.status_code == 409
    assert response.json()["detail"] == "Начните импорт заново."


def test_safety_net_blocks_unfiltered_excluded_identity(
    db_session: Session, tmp_path: Path
) -> None:
    db_session.add(ExcludedPerson(external_id="user101", checked_corpus_ids=[]))
    db_session.commit()
    corpus = _corpus(db_session)
    export_path = _write(tmp_path / "chat.json", _export(_sample_messages()))
    stored = ContentAddressedStore(tmp_path / "objects").put_stream(export_path.open("rb"))
    with pytest.raises(Exception, match="исключён"):
        ImportService(db_session).import_object(
            corpus,
            stored,
            "chat.json",
            "application/json",
            "telegram",
        )

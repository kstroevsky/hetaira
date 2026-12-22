from __future__ import annotations

import json
from io import BytesIO
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from prometheus_observatory.api import router
from prometheus_observatory.database import get_session
from prometheus_observatory.importers import ImportService
from prometheus_observatory.models import Corpus, Message, Participant, ResponseRelation
from prometheus_observatory.object_store import ContentAddressedStore
from prometheus_observatory.slicing import CorpusSliceService


def _make_client(db_session: Session) -> TestClient:
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_session] = lambda: db_session
    return TestClient(app)


def _seed_corpus(db_session: Session, tmp_path: Path) -> Corpus:
    corpus = Corpus(name="Большой архив", language="ru", privacy_policy="LOCAL_ONLY")
    db_session.add(corpus)
    db_session.commit()
    messages = [
        {
            "id": 1,
            "type": "message",
            "date": "2025-01-10T10:00:00+00:00",
            "from": "Анна",
            "from_id": "user-anna",
            "text": "Январское сообщение.",
        },
        {
            "id": 2,
            "type": "message",
            "date": "2025-02-10T10:00:00+00:00",
            "from": "Борис",
            "from_id": "user-boris",
            "reply_to_message_id": 1,
            "text": "Февральский ответ на январь.",
        },
        {
            "id": 3,
            "type": "message",
            "date": "2025-02-11T10:00:00+00:00",
            "from": "Анна",
            "from_id": "user-anna",
            "reply_to_message_id": 2,
            "text": "Февральский ответ Борису.",
        },
        {
            "id": 4,
            "type": "message",
            "date": "2025-03-10T10:00:00+00:00",
            "from": "Виктор",
            "from_id": "user-viktor",
            "text": "Мартовская реплика.",
        },
    ]
    encoded = json.dumps(
        {"name": "Чат", "id": "slice-chat-1", "messages": messages},
        ensure_ascii=False,
    ).encode()
    stored = ContentAddressedStore(tmp_path / "objects").put_stream(BytesIO(encoded))
    ImportService(db_session).import_object(
        corpus, stored, "chat.json", "application/json", "telegram"
    )
    return corpus


def test_date_slice_preview_and_create_preserves_provenance_and_caps(
    db_session: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    corpus = _seed_corpus(db_session, tmp_path)
    client = _make_client(db_session)

    # Preview February window
    resp = client.get(
        f"/api/corpora/{corpus.id}/date-slice/preview",
        params={"date_from": "2025-02-01", "date_to_exclusive": "2025-03-01"},
    )
    assert resp.status_code == 200
    preview = resp.json()
    assert preview["total_snapshot_messages"] == 4
    assert preview["matched_messages"] == 2
    assert preview["within_small_n_limit"] is True

    # Inverted dates rejected with 422
    bad_resp = client.get(
        f"/api/corpora/{corpus.id}/date-slice/preview",
        params={"date_from": "2025-03-01", "date_to_exclusive": "2025-02-01"},
    )
    assert bad_resp.status_code == 422

    # Create bounded February slice corpus
    created_resp = client.post(
        f"/api/corpora/{corpus.id}/date-slice",
        json={"date_from": "2025-02-01", "date_to_exclusive": "2025-03-01"},
    )
    assert created_resp.status_code == 201
    created = created_resp.json()
    assert created["message_count"] == 2
    assert created["participant_count"] == 2
    assert created["source_corpus_id"] == corpus.id
    assert "Срез 2025-02-01..2025-02-28" in created["corpus_name"]

    # Slice preserves only in-slice replies (3->2 kept, 2->1 outside slice not falsely linked)
    slice_msgs = list(
        db_session.scalars(
            select(Message)
            .join(Corpus, Corpus.id == created["corpus_id"])
            .where(Message.conversation_id.in_(
                select(Message.conversation_id).where(Message.raw_metadata.is_not(None))
            ))
        )
    )
    slice_only = [
        m for m in slice_msgs
        if (m.raw_metadata or {}).get("hetaira_slice_provenance", {}).get("source_corpus_id")
        == corpus.id
    ]
    assert len(slice_only) == 2
    slice_ids = {m.id for m in slice_only}
    slice_rels = list(
        db_session.scalars(
            select(ResponseRelation).where(ResponseRelation.source_message_id.in_(slice_ids))
        )
    )
    assert len(slice_rels) == 1
    assert slice_rels[0].target_message_id in slice_ids

    # Slice participants isolated to derived corpus
    slice_parts = list(
        db_session.scalars(
            select(Participant).where(Participant.corpus_id == created["corpus_id"])
        )
    )
    assert {p.display_name for p in slice_parts} == {"Анна", "Борис"}

    # Over-cap slice is refused with 422
    service = CorpusSliceService(db_session)
    monkeypatch.setattr(service.settings, "analysis_small_n_max_messages", 1)
    with pytest.raises(ValueError, match="превышает безопасный лимит SMALL-N"):
        service.create_date_slice(
            corpus.id,
            date_from="2025-02-01",
            date_to_exclusive="2025-03-01",
        )

    # Enriched corpus stats, rename, and safe deletion lifecycle
    corpora_list = client.get("/api/corpora").json()
    by_id = {row["id"]: row for row in corpora_list}
    assert by_id[corpus.id]["is_date_slice"] is False
    assert by_id[corpus.id]["message_count"] == 4
    assert by_id[created["corpus_id"]]["is_date_slice"] is True
    assert by_id[created["corpus_id"]]["message_count"] == 2

    renamed = client.patch(
        f"/api/corpora/{created['corpus_id']}",
        json={"name": "Февраль · рабочий срез"},
    )
    assert renamed.status_code == 200
    assert renamed.json()["name"] == "Февраль · рабочий срез"

    refused = client.delete(f"/api/corpora/{corpus.id}")
    assert refused.status_code == 422

    deleted = client.delete(f"/api/corpora/{created['corpus_id']}")
    assert deleted.status_code == 200
    assert deleted.json()["deleted_corpus_id"] == created["corpus_id"]
    assert deleted.json()["is_date_slice"] is True

    remaining = client.get("/api/corpora").json()
    assert [row["id"] for row in remaining] == [corpus.id]
    assert remaining[0]["message_count"] == 4


def test_delete_corpus_cleans_unreferenced_object_store_files_and_preserves_shared(
    db_session: Session,
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from prometheus_observatory.models import CorpusSnapshot, ImportRun, SourceArtifact, new_id

    store_dir = tmp_path / "objects"
    store_dir.mkdir(parents=True, exist_ok=True)
    exclusive_file = store_dir / "exclusive.json"
    shared_file = store_dir / "shared.json"
    exclusive_file.write_text("{}", encoding="utf-8")
    shared_file.write_text("{}", encoding="utf-8")

    # Corpus A owns both exclusive_file and shared_file; Corpus B also references shared_file.
    c_a = Corpus(id=new_id(), name="Корпус А", language="ru", privacy_policy="LOCAL_ONLY")
    c_b = Corpus(id=new_id(), name="Корпус Б", language="ru", privacy_policy="LOCAL_ONLY")
    db_session.add_all([c_a, c_b])
    db_session.flush()
    s_a = CorpusSnapshot(
        id=new_id(),
        corpus_id=c_a.id,
        source_hash="ha",
        manifest_hash="ma",
        message_count=0,
        label="v1",
    )
    s_b = CorpusSnapshot(
        id=new_id(),
        corpus_id=c_b.id,
        source_hash="hb",
        manifest_hash="mb",
        message_count=0,
        label="v1",
    )
    db_session.add_all([s_a, s_b])
    db_session.flush()
    db_session.add_all(
        [
            SourceArtifact(
                id=new_id(),
                snapshot_id=s_a.id,
                sha256="a" * 64,
                original_name="exclusive.json",
                media_type="application/json",
                size_bytes=2,
                object_path=str(exclusive_file),
            ),
            SourceArtifact(
                id=new_id(),
                snapshot_id=s_a.id,
                sha256="b" * 64,
                original_name="shared.json",
                media_type="application/json",
                size_bytes=2,
                object_path=str(shared_file),
            ),
            SourceArtifact(
                id=new_id(),
                snapshot_id=s_b.id,
                sha256="b" * 64,
                original_name="shared.json",
                media_type="application/json",
                size_bytes=2,
                object_path=str(shared_file),
            ),
            ImportRun(
                id=new_id(),
                corpus_id=c_a.id,
                source_hash="a" * 64,
                platform="telegram",
                source_namespace="telegram",
                original_name="exclusive.json",
                media_type="application/json",
                object_path=str(exclusive_file),
                size_bytes=2,
                snapshot_id=s_a.id,
                status="completed",
            ),
        ]
    )
    db_session.commit()

    service = CorpusSliceService(db_session)
    monkeypatch.setattr(service.settings, "object_store", store_dir)
    res = service.delete_corpus(c_a.id, confirm=True)

    assert res["deleted_corpus_id"] == c_a.id
    assert res["deleted_artifact_files"] == 1
    assert res["retained_shared_artifacts"] == 1
    assert not exclusive_file.exists()
    assert shared_file.exists()
    assert db_session.scalar(
        select(SourceArtifact).where(SourceArtifact.snapshot_id == s_a.id)
    ) is None
    assert db_session.scalar(
        select(SourceArtifact).where(SourceArtifact.snapshot_id == s_b.id)
    ) is not None

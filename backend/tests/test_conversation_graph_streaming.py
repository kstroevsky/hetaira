from __future__ import annotations

import hashlib
from datetime import UTC, datetime, timedelta

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from prometheus_observatory.api import router
from prometheus_observatory.database import get_session
from prometheus_observatory.models import (
    Conversation,
    Corpus,
    CorpusSnapshot,
    Message,
    MessageRevision,
    Participant,
    SnapshotMessageRevision,
    new_id,
)


def test_explicit_streaming_conversation_graph_unlocks_pair_expressed_alignment(
    db_session: Session,
) -> None:
    corpus_id = new_id()
    db_session.add(
        Corpus(id=corpus_id, name="Потоковый граф", language="ru", privacy_policy="LOCAL_ONLY")
    )
    db_session.flush()
    conv_id = new_id()
    db_session.add(
        Conversation(
            id=conv_id,
            corpus_id=corpus_id,
            platform="telegram",
            source_namespace="telegram",
            external_id="chat-cg",
            title="Обсуждение",
        )
    )
    pa = Participant(id=new_id(), corpus_id=corpus_id, display_name="Анна", pseudonym="P01")
    pb = Participant(id=new_id(), corpus_id=corpus_id, display_name="Борис", pseudonym="P02")
    db_session.add_all([pa, pb])
    snap_id = new_id()
    db_session.add(
        CorpusSnapshot(
            id=snap_id,
            corpus_id=corpus_id,
            source_hash="src-cg",
            manifest_hash="man-cg",
            message_count=4,
            label="v1",
        )
    )
    db_session.flush()

    base = datetime(2026, 7, 1, 10, 0, tzinfo=UTC)
    specs = [
        ("1", pa.id, None, "Предлагаю перейти на потоковую схему обработки."),
        ("2", pb.id, "1", "Согласен, поддерживаю этот план полностью."),
        ("3", pa.id, "2", "Но однако нужно проверить граничный случай с пропусками."),
        ("4", pb.id, "3", "Точнее, давай добавим проверку на пустые реплики."),
    ]
    for idx, (ext, sid, reply_to, text) in enumerate(specs, start=1):
        mid = new_id()
        rid = new_id()
        dt = base + timedelta(minutes=idx * 3)
        db_session.add(
            Message(
                id=mid,
                conversation_id=conv_id,
                external_id=ext,
                sender_id=sid,
                sent_at=dt,
                source_local_timestamp=dt.isoformat(),
                source_timezone_assumption="UTC",
                resolved_timestamp=dt,
                reply_to_external_id=reply_to,
                message_type="message",
                raw_metadata={},
            )
        )
        db_session.flush()
        db_session.add(
            MessageRevision(
                id=rid,
                message_id=mid,
                revision_number=1,
                text=text,
                text_hash=hashlib.sha256(text.encode("utf-8")).hexdigest(),
            )
        )
        db_session.flush()
        db_session.add(
            SnapshotMessageRevision(snapshot_id=snap_id, message_id=mid, revision_id=rid)
        )
    db_session.commit()

    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_session] = lambda: db_session
    client = TestClient(app)

    # Before running conversation-graph, expressed alignment is unavailable
    before = client.get(f"/api/corpora/{corpus_id}/relationships/{pa.id}/{pb.id}")
    assert before.status_code == 200
    assert before.json()["expressed_alignment"]["status"] == "unavailable"

    # Run fast bounded explicit_streaming conversation-graph
    run_resp = client.post(
        f"/api/corpora/{corpus_id}/conversation-graph-runs",
        json={"snapshot_id": snap_id, "mode": "explicit_streaming", "include_encoder": False},
    )
    assert run_resp.status_code == 201
    run_body = run_resp.json()
    assert run_body["status"] == "completed"
    assert run_body["configuration"]["mode"] == "explicit_streaming"
    assert run_body["configuration"]["explicit_pairs_scanned"] == 3
    assert run_body["configuration"]["discourse_relations_created"] >= 3

    # Now Pair Atlas expressed alignment is available with agreeing, disagreeing & uncertain turns!
    after = client.get(f"/api/corpora/{corpus_id}/relationships/{pa.id}/{pb.id}")
    assert after.status_code == 200
    align = after.json()["expressed_alignment"]
    assert align["status"] == "observed"
    assert align["agreeing_count"] >= 1
    assert align["disagreeing_count"] >= 1
    assert align["uncertain_or_repair_count"] >= 1

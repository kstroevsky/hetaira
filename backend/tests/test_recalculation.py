from __future__ import annotations

import hashlib
from datetime import UTC, datetime, timedelta

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from prometheus_observatory.api import router
from prometheus_observatory.database import get_session
from prometheus_observatory.models import (
    AnalysisRun,
    Conversation,
    Corpus,
    CorpusSnapshot,
    Message,
    MessageRevision,
    Participant,
    SnapshotMessageRevision,
    new_id,
)


def _seed_recalc_corpus(session: Session) -> dict[str, str]:
    corpus_id = new_id()
    session.add(
        Corpus(id=corpus_id, name="Автопересчёт", language="ru", privacy_policy="LOCAL_ONLY")
    )
    session.flush()
    conv_id = new_id()
    session.add(
        Conversation(
            id=conv_id,
            corpus_id=corpus_id,
            platform="telegram",
            source_namespace="telegram",
            external_id="chat-r",
            title="Чат",
        )
    )
    p1 = Participant(id=new_id(), corpus_id=corpus_id, display_name="Ирина", pseudonym="P01")
    p2 = Participant(id=new_id(), corpus_id=corpus_id, display_name="Олег", pseudonym="P02")
    session.add_all([p1, p2])
    snap_id = new_id()
    session.add(
        CorpusSnapshot(
            id=snap_id,
            corpus_id=corpus_id,
            source_hash="src-r",
            manifest_hash="man-r",
            message_count=5,
            label="v1",
        )
    )
    session.flush()

    base = datetime(2026, 4, 1, 9, 0, tzinfo=UTC)
    specs = [
        (p1.id, "Ирина", "Как устроен план работы?", None),
        (p2.id, "Олег", "Согласен, давай начнём с базы.", "1"),
        (None, "Ирина", "Вот дополнительная мысль из старого HTML.", "2"),
        (None, "Ирина", "И ещё одна реплика без ID.", "2"),
        (p2.id, "Олег", "Отлично, зафиксировали.", "3"),
    ]
    for idx, (sid, name, text, reply_to) in enumerate(specs, start=1):
        mid = new_id()
        rid = new_id()
        dt = base + timedelta(minutes=idx * 5)
        session.add(
            Message(
                id=mid,
                conversation_id=conv_id,
                external_id=str(idx),
                sender_id=sid,
                sent_at=dt,
                source_local_timestamp=dt.isoformat(),
                source_timezone_assumption="UTC",
                resolved_timestamp=dt,
                reply_to_external_id=reply_to,
                message_type="message",
                raw_metadata={
                    "source_sender_name": name,
                    "sender_identity_basis": (
                        "unresolved_sender_run" if sid is None else "resolved_id"
                    ),
                },
            )
        )
        session.flush()
        session.add(
            MessageRevision(
                id=rid,
                message_id=mid,
                revision_number=1,
                text=text,
                text_hash=hashlib.sha256(text.encode("utf-8")).hexdigest(),
            )
        )
        session.flush()
        session.add(SnapshotMessageRevision(snapshot_id=snap_id, message_id=mid, revision_id=rid))
    session.commit()
    return {"corpus_id": corpus_id, "snapshot_id": snap_id, "p1": p1.id, "p2": p2.id}


def test_structural_edits_automatically_recalculate_all_existing_analyses(
    db_session: Session,
) -> None:
    seeded = _seed_recalc_corpus(db_session)
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_session] = lambda: db_session
    client = TestClient(app)

    cid = seeded["corpus_id"]
    sid = seeded["snapshot_id"]

    # Build two analyses initially: deterministic-foundation and observatory-overview
    f_resp = client.post(f"/api/corpora/{cid}/analyze", json={"snapshot_id": sid})
    assert f_resp.status_code in (200, 201)
    obs1 = client.post(f"/api/corpora/{cid}/observatory", json={"snapshot_id": sid})
    assert obs1.status_code == 201
    obs1_artifact_id = obs1.json()["artifact_id"]
    assert obs1.json()["dimensions"]["data_quality"]["unresolved_sender_messages"] == 2

    # Check recalculation status knows both already-calculated runs and none are stale yet
    st0 = client.get(f"/api/corpora/{cid}/recalculation-status").json()
    assert st0["calculated_run_types"] == ["deterministic-foundation", "observatory-overview"]
    assert st0["stale_run_types"] == []

    # Link unresolved sender "Ирина" -> automatically recalculates BOTH analyses!
    link_resp = client.post(
        f"/api/corpora/{cid}/unresolved-senders/link",
        json={
            "source_sender_name": "Ирина",
            "target_participant_id": seeded["p1"],
            "reason": "Подтверждено по контексту.",
            "snapshot_id": sid,
        },
    )
    assert link_resp.status_code == 201

    # Verify a fresh observatory artifact was automatically created with 0 unresolved messages!
    obs2 = client.get(f"/api/corpora/{cid}/observatory")
    assert obs2.status_code == 200
    assert obs2.json()["artifact_id"] != obs1_artifact_id
    assert obs2.json()["dimensions"]["data_quality"]["unresolved_sender_messages"] == 0

    # Verify deterministic-foundation also got a brand-new versioned completed run (2 total)
    foundation_runs = db_session.scalar(
        select(func.count(AnalysisRun.id)).where(
            AnalysisRun.snapshot_id == sid,
            AnalysisRun.run_type == "deterministic-foundation",
            AnalysisRun.status == "completed",
        )
    )
    assert foundation_runs == 2

    # Verify status reports 0 stale runs after automatic recalculation
    st1 = client.get(f"/api/corpora/{cid}/recalculation-status").json()
    assert st1["stale_run_types"] == []

    # Correct participant display name -> triggers another automatic recalculation!
    corr = client.post(
        f"/api/corpora/{cid}/participants/{seeded['p1']}/identity-correction",
        json={"display_name": "Ирина С.", "reason": "Уточнение имени"},
    )
    assert corr.status_code == 201
    obs3 = client.get(f"/api/corpora/{cid}/observatory").json()
    assert obs3["artifact_id"] != obs2.json()["artifact_id"]
    top_names = [
        row["participant"]
        for row in obs3["dimensions"]["participation"]["top_participants"]
    ]
    assert "Ирина С." in top_names

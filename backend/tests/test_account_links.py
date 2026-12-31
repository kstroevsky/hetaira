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


def _seed_accounts_corpus(session: Session, name: str) -> dict[str, str]:
    corpus_id = new_id()
    session.add(Corpus(id=corpus_id, name=name, language="ru", privacy_policy="LOCAL_ONLY"))
    session.flush()

    conv_id = new_id()
    session.add(
        Conversation(
            id=conv_id,
            corpus_id=corpus_id,
            platform="telegram",
            source_namespace="telegram",
            external_id="chat-acc",
            title="Чат",
        )
    )
    p1 = Participant(id=new_id(), corpus_id=corpus_id, display_name="Основной", pseudonym="P01")
    p2 = Participant(id=new_id(), corpus_id=corpus_id, display_name="Запасной", pseudonym="P02")
    p3 = Participant(id=new_id(), corpus_id=corpus_id, display_name="Возможный", pseudonym="P03")
    session.add_all([p1, p2, p3])

    snap_id = new_id()
    session.add(
        CorpusSnapshot(
            id=snap_id,
            corpus_id=corpus_id,
            source_hash=f"src-{corpus_id[:8]}",
            manifest_hash=f"man-{corpus_id[:8]}",
            message_count=6,
            label="v1",
        )
    )
    session.flush()

    base = datetime(2026, 6, 1, 10, 0, tzinfo=UTC)
    sender_counts = [(p1.id, 3), (p2.id, 2), (p3.id, 1)]
    ext = 0
    for pid, cnt in sender_counts:
        for _ in range(cnt):
            ext += 1
            msg_id = new_id()
            rev_id = new_id()
            sent_dt = base + timedelta(minutes=ext)
            text = f"Сообщение #{ext}"
            session.add(
                Message(
                    id=msg_id,
                    conversation_id=conv_id,
                    external_id=str(ext),
                    sender_id=pid,
                    sent_at=sent_dt,
                    source_local_timestamp=sent_dt.isoformat(),
                    source_timezone_assumption="UTC",
                    resolved_timestamp=sent_dt,
                    message_type="message",
                    raw_metadata={},
                )
            )
            session.flush()
            session.add(
                MessageRevision(
                    id=rev_id,
                    message_id=msg_id,
                    revision_number=1,
                    text=text,
                    text_hash=hashlib.sha256(text.encode("utf-8")).hexdigest(),
                )
            )
            session.flush()
            session.add(
                SnapshotMessageRevision(
                    snapshot_id=snap_id,
                    message_id=msg_id,
                    revision_id=rev_id,
                )
            )
    session.commit()
    return {
        "corpus_id": corpus_id,
        "snapshot_id": snap_id,
        "p1": p1.id,
        "p2": p2.id,
        "p3": p3.id,
    }


def test_account_links_lifecycle_symmetry_cluster_and_isolation(db_session: Session) -> None:
    a = _seed_accounts_corpus(db_session, "Корпус А")
    b = _seed_accounts_corpus(db_session, "Корпус Б")

    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_session] = lambda: db_session
    client = TestClient(app)

    # Guardrails: self-link -> 422, cross-corpus -> 404, empty reason -> 422
    assert (
        client.post(
            f"/api/corpora/{a['corpus_id']}/account-links",
            json={
                "participant_a_id": a["p1"],
                "participant_b_id": a["p1"],
                "reason": "сам с собой",
            },
        ).status_code
        == 422
    )
    assert (
        client.post(
            f"/api/corpora/{a['corpus_id']}/account-links",
            json={
                "participant_a_id": a["p1"],
                "participant_b_id": b["p1"],
                "reason": "чужой корпус",
            },
        ).status_code
        == 404
    )
    assert (
        client.post(
            f"/api/corpora/{a['corpus_id']}/account-links",
            json={
                "participant_a_id": a["p1"],
                "participant_b_id": a["p2"],
                "reason": "   ",
            },
        ).status_code
        == 422
    )

    # 1. Confirm p1 <-> p2 (same_person_confirmed)
    r1 = client.post(
        f"/api/corpora/{a['corpus_id']}/account-links",
        json={
            "participant_a_id": a["p1"],
            "participant_b_id": a["p2"],
            "relation_kind": "same_person_confirmed",
            "reason": "Участник сам написал, что перешёл на новый аккаунт.",
            "actor": "operator",
        },
    )
    assert r1.status_code == 201
    link1_id = r1.json()["id"]

    # Duplicate active link (even reversed order p2 -> p1) returns 409
    dup = client.post(
        f"/api/corpora/{a['corpus_id']}/account-links",
        json={
            "participant_a_id": a["p2"],
            "participant_b_id": a["p1"],
            "relation_kind": "same_person_suspected",
            "reason": "дубль",
        },
    )
    assert dup.status_code == 409

    # 2. Mark p2 <-> p3 as suspected hypothesis
    r2 = client.post(
        f"/api/corpora/{a['corpus_id']}/account-links",
        json={
            "participant_a_id": a["p2"],
            "participant_b_id": a["p3"],
            "relation_kind": "same_person_suspected",
            "reason": "Похожая манера письма и пересечение ссылок.",
        },
    )
    assert r2.status_code == 201

    # 3. Inspect from p1's perspective: direct link to p2, transitive cluster [p1, p2, p3]
    p1_view = client.get(
        f"/api/corpora/{a['corpus_id']}/participants/{a['p1']}/account-links"
    )
    assert p1_view.status_code == 200
    body = p1_view.json()
    assert len(body["links"]) == 1
    assert body["links"][0]["other_participant_id"] == a["p2"]
    assert body["links"][0]["other_message_count"] == 2
    assert {acc["id"] for acc in body["cluster_accounts"]} == {a["p1"], a["p2"], a["p3"]}
    # Honest separation: confirmed cluster total = 3+2=5, full cluster incl. suspected = 3+2+1=6
    assert body["confirmed_cluster_total_messages"] == 5
    assert body["cluster_total_messages"] == 6

    # Group portrait & participant portrait cluster integration
    gp = client.get(f"/api/corpora/{a['corpus_id']}/group-portrait").json()
    p1_gp = next(
        row for row in gp["attention_and_roles"]["participants"] if row["participant_id"] == a["p1"]
    )
    # Only the confirmed link joins accounts in a portrait; the suspected one does not.
    assert p1_gp["linked_accounts_count"] == 1

    pp_single = client.get(
        f"/api/corpora/{a['corpus_id']}/participants/{a['p1']}/portrait"
    ).json()
    assert pp_single["scope_mode"] == "single_account"
    assert pp_single["linked_accounts_count"] == 1
    assert pp_single["coverage"]["participant_messages_count"] == 3

    pp_cluster = client.get(
        f"/api/corpora/{a['corpus_id']}/participants/{a['p1']}/portrait",
        params={"include_linked_accounts": "true"},
    ).json()
    assert pp_cluster["scope_mode"] == "linked_cluster"
    assert pp_cluster["coverage"]["participant_messages_count"] == 5
    assert {acc["id"] for acc in pp_cluster["included_accounts"]} == {a["p1"], a["p2"]}

    # Symmetric view from p2 shows both direct links (p1 and p3)
    p2_view = client.get(
        f"/api/corpora/{a['corpus_id']}/participants/{a['p2']}/account-links"
    )
    assert p2_view.status_code == 200
    assert {lnk["other_participant_id"] for lnk in p2_view.json()["links"]} == {a["p1"], a["p3"]}

    # 4. Revoke link1 preserves audit record & allows re-linking later
    cross_revoke = client.post(
        f"/api/corpora/{b['corpus_id']}/account-links/{link1_id}/revoke",
        json={"reason": "чужой корпус"},
    )
    assert cross_revoke.status_code == 404

    rev = client.post(
        f"/api/corpora/{a['corpus_id']}/account-links/{link1_id}/revoke",
        json={"reason": "Оказались два разных человека с похожими никами."},
    )
    assert rev.status_code == 200
    assert rev.json()["status"] == "revoked"
    assert rev.json()["revoked_reason"] == "Оказались два разных человека с похожими никами."

    # Double revoke -> 409
    assert (
        client.post(
            f"/api/corpora/{a['corpus_id']}/account-links/{link1_id}/revoke",
            json={"reason": "повтор"},
        ).status_code
        == 409
    )

    # Now p1 has 0 active links, 1 revoked history entry, and cluster total back to own 3 msgs
    p1_after = client.get(
        f"/api/corpora/{a['corpus_id']}/participants/{a['p1']}/account-links"
    ).json()
    assert p1_after["links"] == []
    assert len(p1_after["revoked_links"]) == 1
    assert p1_after["cluster_total_messages"] == 3
    assert p1_after["confirmed_cluster_total_messages"] == 3

    # Original L1 messages were never merged or mutated
    assert p1_after["participant_message_count"] == 3

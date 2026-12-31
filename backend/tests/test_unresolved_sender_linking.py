from __future__ import annotations

import hashlib
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from prometheus_observatory.api import router
from prometheus_observatory.database import get_session
from prometheus_observatory.investigations import InvestigationService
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


def _seed_corpus_with_unresolved(session, *, name: str) -> dict[str, str]:
    corpus_id = new_id()
    corpus = Corpus(id=corpus_id, name=name, language="ru", privacy_policy="LOCAL_ONLY")
    session.add(corpus)
    session.flush()

    conv_id = new_id()
    session.add(
        Conversation(
            id=conv_id,
            corpus_id=corpus_id,
            platform="telegram",
            source_namespace="telegram_html",
            external_id="chat-1",
            title="Основной чат",
        )
    )

    p_elena = Participant(id=new_id(), corpus_id=corpus_id, display_name="Елена", pseudonym="P01")
    p_petr = Participant(id=new_id(), corpus_id=corpus_id, display_name="Пётр", pseudonym="P02")
    session.add_all([p_elena, p_petr])

    snap_id = new_id()
    session.add(
        CorpusSnapshot(
            id=snap_id,
            corpus_id=corpus_id,
            source_hash=f"src-{corpus_id[:8]}",
            manifest_hash=f"manifest-{corpus_id[:8]}",
            message_count=8,
            label="merged-v1",
        )
    )
    session.flush()

    base = datetime(2026, 5, 1, 10, 0, tzinfo=UTC)
    specs = [
        # Resolved turns
        (p_elena.id, "message", "Елена", "resolved_id", "Привет всем, обсудим план.", "observed"),
        (p_petr.id, "message", "Пётр", "resolved_id", "Поддерживаю, давай начнём.", "observed"),
        # Unresolved human run matching Елена (3 turns)
        (
            None,
            "message",
            "Елена",
            "unresolved_sender_run",
            "Первая удалённая реплика из старого HTML.",
            "recovered_deleted",
        ),
        (
            None,
            "message",
            "Елена",
            "unresolved_sender_run",
            "Вторая реплика Елены без файла аватарки.",
            "recovered_deleted",
        ),
        (
            None,
            "message",
            "Елена",
            "unresolved_sender_run",
            "Третья реплика Елены в конце диапазона.",
            "recovered_deleted",
        ),
        # Distinct е/ё check: "Петр" vs "Пётр"
        (
            None,
            "message",
            "Петр",
            "unresolved_sender_run",
            "Реплика с буквой е без точек.",
            "recovered_deleted",
        ),
        # Non-linkable placeholder Deleted Account
        (
            None,
            "message",
            "Deleted Account",
            "unresolved_deleted",
            "Реплика удалённого аккаунта.",
            "observed",
        ),
        # Non-message service row with sender_id=None
        (
            None,
            "service",
            "",
            "system",
            "Изменено название группы.",
            "observed",
        ),
    ]

    msg_ids: list[str] = []
    rev_ids: list[str] = []
    for idx, (sender_id, msg_type, src_name, basis, text, presence) in enumerate(specs, start=1):
        msg_id = new_id()
        rev_id = new_id()
        msg_ids.append(msg_id)
        rev_ids.append(rev_id)
        sent_dt = base + timedelta(hours=idx)
        session.add(
            Message(
                id=msg_id,
                conversation_id=conv_id,
                external_id=str(idx),
                sender_id=sender_id,
                sent_at=sent_dt,
                source_local_timestamp=sent_dt.isoformat(),
                source_timezone_assumption="UTC",
                resolved_timestamp=sent_dt,
                message_type=msg_type,
                raw_metadata={
                    "source_sender_name": src_name,
                    "sender_identity_basis": basis,
                    "presence_status": presence,
                },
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
        "elena_id": p_elena.id,
        "petr_id": p_petr.id,
        "resolved_elena_msg_id": msg_ids[0],
        "resolved_elena_rev_id": rev_ids[0],
        "unresolved_elena_msg_ids": msg_ids[2:5],
        "deleted_msg_id": msg_ids[6],
    }


def test_list_and_link_unresolved_senders_with_audit_and_invalidation(db_session: Session) -> None:
    a = _seed_corpus_with_unresolved(db_session, name="Корпус А")
    b = _seed_corpus_with_unresolved(db_session, name="Корпус Б")

    # Create a live group claim + participant claim in Corpus A to verify invalidation.
    inv = InvestigationService(db_session)
    ev = inv.create_evidence_set(
        a["corpus_id"],
        snapshot_id=a["snapshot_id"],
        title="Опорный обмен",
        items=[
            {
                "message_id": a["resolved_elena_msg_id"],
                "revision_id": a["resolved_elena_rev_id"],
                "role": "support",
                "rationale": "Базовая реплика Елены",
            }
        ],
    )
    inv.create_interpretation(
        a["corpus_id"],
        interpretation_key="group-activity-claim",
        snapshot_id=a["snapshot_id"],
        evidence_set_id=ev["id"],
        lens="social",
        subject_type="group",
        subject_id=None,
        claim="У группы есть активные участники.",
        scope_statement="В пределах текущего снимка.",
        placements=[{"view_type": "group", "subject_id": None, "lens": "social"}],
    )
    inv.create_interpretation(
        a["corpus_id"],
        interpretation_key="elena-activity-claim",
        snapshot_id=a["snapshot_id"],
        evidence_set_id=ev["id"],
        lens="personal",
        subject_type="participant",
        subject_id=a["elena_id"],
        claim="Елена инициирует обсуждение.",
        scope_statement="В пределах текущего снимка.",
        placements=[
            {"view_type": "participant", "subject_id": a["elena_id"], "lens": "personal"}
        ],
    )

    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_session] = lambda: db_session
    client = TestClient(app)

    # 1. List unresolved senders in Corpus A
    resp = client.get(f"/api/corpora/{a['corpus_id']}/unresolved-senders")
    assert resp.status_code == 200
    listing = resp.json()
    assert listing["total_unresolved_messages"] == 6
    assert listing["linkable_unresolved_messages"] == 4  # 3 Елена + 1 Петр
    assert listing["non_message_unresolved_count"] == 1  # service message

    groups_by_name = {g["source_sender_name"]: g for g in listing["groups"]}
    assert set(groups_by_name.keys()) == {"Елена", "Петр", "Deleted Account"}

    elena_group = groups_by_name["Елена"]
    assert elena_group["message_count"] == 3
    assert elena_group["linkable"] is True
    assert elena_group["is_placeholder"] is False
    assert [p["id"] for p in elena_group["suggested_participants"]] == [a["elena_id"]]
    assert len(elena_group["sample_messages"]) == 3
    assert elena_group["sample_messages"][0]["snapshot_id"] == a["snapshot_id"]

    # Literal Russian е/ё preservation: "Петр" does not auto-suggest "Пётр"
    petr_group = groups_by_name["Петр"]
    assert petr_group["linkable"] is True
    assert petr_group["suggested_participants"] == []

    # Placeholder Deleted Account cannot be mass-linked
    deleted_group = groups_by_name["Deleted Account"]
    assert deleted_group["is_placeholder"] is True
    assert deleted_group["linkable"] is False
    assert deleted_group["non_linkable_reason"]

    # 2. Guardrail rejections: placeholder, cross-corpus participant, empty reason
    bad_placeholder = client.post(
        f"/api/corpora/{a['corpus_id']}/unresolved-senders/link",
        json={
            "source_sender_name": "Deleted Account",
            "target_participant_id": a["elena_id"],
            "reason": "попытка объединить удалённых",
        },
    )
    assert bad_placeholder.status_code == 422

    bad_cross_corpus = client.post(
        f"/api/corpora/{a['corpus_id']}/unresolved-senders/link",
        json={
            "source_sender_name": "Елена",
            "target_participant_id": b["elena_id"],
            "reason": "чужой корпус",
        },
    )
    assert bad_cross_corpus.status_code == 404

    bad_reason = client.post(
        f"/api/corpora/{a['corpus_id']}/unresolved-senders/link",
        json={
            "source_sender_name": "Елена",
            "target_participant_id": a["elena_id"],
            "reason": "   ",
        },
    )
    assert bad_reason.status_code == 422

    # 3. Audited human link of "Елена" -> a["elena_id"]
    link_payload = {
        "source_sender_name": "Елена",
        "target_participant_id": a["elena_id"],
        "reason": "Сверено по контексту реплик и совпадению дат с тем же участником.",
        "actor": "researcher-1",
        "snapshot_id": a["snapshot_id"],
        "idempotency_key": "link-elena-v1",
    }
    linked = client.post(
        f"/api/corpora/{a['corpus_id']}/unresolved-senders/link",
        json=link_payload,
    )
    assert linked.status_code == 201
    result = linked.json()
    assert result["linked_message_count"] == 3
    assert result["target_participant"]["id"] == a["elena_id"]
    assert result["affected_placement_count"] == 2
    assert result["idempotent_replay"] is False
    event_id = result["invalidation"]["id"]

    # 4. Idempotent replay & conflict detection
    replay = client.post(
        f"/api/corpora/{a['corpus_id']}/unresolved-senders/link",
        json=link_payload,
    )
    assert replay.status_code == 201
    assert replay.json()["idempotent_replay"] is True
    assert replay.json()["linked_message_count"] == 3
    assert replay.json()["invalidation"]["id"] == event_id

    conflict = client.post(
        f"/api/corpora/{a['corpus_id']}/unresolved-senders/link",
        json={**link_payload, "target_participant_id": a["petr_id"]},
    )
    assert conflict.status_code == 409

    # 5. Verify provenance persisted on messages & Deleted Account untouched & Corpus B isolated
    db_session.expire_all()
    for mid in a["unresolved_elena_msg_ids"]:
        msg = db_session.get(Message, mid)
        assert msg is not None
        assert msg.sender_id == a["elena_id"]
        assert msg.raw_metadata["sender_identity_basis"] == "human_reviewed_link"
        link_meta = msg.raw_metadata["human_identity_link"]
        assert link_meta["invalidation_event_id"] == event_id
        assert link_meta["linked_by"] == "researcher-1"
        assert link_meta["previous_sender_identity_basis"] == "unresolved_sender_run"

    deleted_msg = db_session.get(Message, a["deleted_msg_id"])
    assert deleted_msg is not None
    assert deleted_msg.sender_id is None

    # Corpus B unresolved messages remain completely untouched
    for mid in b["unresolved_elena_msg_ids"]:
        msg_b = db_session.get(Message, mid)
        assert msg_b is not None
        assert msg_b.sender_id is None

    # 6. Verify live claims invalidated to pending_review & Group Portrait reflects updated counts
    claims_resp = client.get(f"/api/corpora/{a['corpus_id']}/live-claims")
    assert claims_resp.status_code == 200
    claims_items = claims_resp.json()["items"]
    assert len(claims_items) == 2
    assert all(item["live_status"] == "pending_review" for item in claims_items)

    portrait_resp = client.get(f"/api/corpora/{a['corpus_id']}/group-portrait")
    assert portrait_resp.status_code == 200
    cov = portrait_resp.json()["coverage"]
    assert cov["unresolved_sender_messages"] == 2  # 1 Петр + 1 Deleted Account; no service row
    assert cov["resolved_sender_messages"] == 5  # 2 initial + 3 linked
    participants_table = portrait_resp.json()["attention_and_roles"]["participants"]
    elena_row = next(r for r in participants_table if r["participant_id"] == a["elena_id"])
    assert elena_row["messages_sent"] == 4  # 1 initial + 3 linked


def test_message_immutability_guard_still_blocks_unaudited_and_reassigned_mutations(
    db_session: Session,
) -> None:
    a = _seed_corpus_with_unresolved(db_session, name="Корпус Гвардии")

    # 1. Unaudited direct sender_id assignment on unresolved message must still fail
    unresolved_msg = db_session.get(Message, a["unresolved_elena_msg_ids"][0])
    assert unresolved_msg is not None
    unresolved_msg.sender_id = a["elena_id"]
    with pytest.raises(ValueError, match="Message is immutable"):
        db_session.flush()
    db_session.rollback()

    # 2. Reassigning an already-resolved sender_id must still fail
    resolved_msg = db_session.get(Message, a["resolved_elena_msg_id"])
    assert resolved_msg is not None
    resolved_msg.sender_id = a["petr_id"]
    with pytest.raises(ValueError, match="Message is immutable"):
        db_session.flush()
    db_session.rollback()

    # 3. Deleting a Message must still fail
    resolved_msg = db_session.get(Message, a["resolved_elena_msg_id"])
    assert resolved_msg is not None
    db_session.delete(resolved_msg)
    with pytest.raises(ValueError, match="Message is immutable and cannot be deleted"):
        db_session.flush()
    db_session.rollback()

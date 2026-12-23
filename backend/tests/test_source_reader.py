from __future__ import annotations

import hashlib
import io
import json
from datetime import UTC, datetime
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from prometheus_observatory.api import router
from prometheus_observatory.conversation_graph import ConversationGraphService
from prometheus_observatory.database import get_session
from prometheus_observatory.importers import ImportService
from prometheus_observatory.models import (
    AnalysisRun,
    Annotation,
    AnnotationReview,
    Conversation,
    Corpus,
    CorpusSnapshot,
    Message,
    MessageRevision,
    Participant,
    ResponseRelation,
    SnapshotMessageRevision,
)
from prometheus_observatory.object_store import ContentAddressedStore
from prometheus_observatory.workspace import WorkspaceService

FIXTURE = Path(__file__).parent / "fixtures" / "telegram.json"


def _make_client(db_session: Session) -> TestClient:
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_session] = lambda: db_session
    return TestClient(app)


def _ingest(
    db_session: Session, corpus: Corpus, store: ContentAddressedStore, messages: list[dict]
) -> str:
    payload = json.loads(FIXTURE.read_text(encoding="utf-8"))
    payload["messages"] = messages
    obj = store.put_stream(io.BytesIO(json.dumps(payload, ensure_ascii=False).encode("utf-8")))
    return (
        ImportService(db_session)
        .import_object(corpus, obj, "telegram.json", "application/json", "telegram")
        .snapshot_id
    )


def _lookup(db_session: Session, snapshot_id: str) -> dict[int, tuple[str, str]]:
    rows = db_session.execute(
        select(Message.external_id, Message.id, SnapshotMessageRevision.revision_id)
        .join(SnapshotMessageRevision, Message.id == SnapshotMessageRevision.message_id)
        .where(SnapshotMessageRevision.snapshot_id == snapshot_id)
    ).all()
    return {int(ext_id): (msg_id, rev_id) for ext_id, msg_id, rev_id in rows}


def _build_history_fixture(db_session: Session, tmp_path: Path):
    corpus = Corpus(name="Чтение источника", language="ru")
    other = Corpus(name="Другой корпус", language="ru")
    db_session.add_all([corpus, other])
    db_session.commit()
    store = ContentAddressedStore(tmp_path / "objects")
    base = json.loads(FIXTURE.read_text(encoding="utf-8"))["messages"][0]
    messages_v1 = [
        dict(base, id=1, date="2025-01-01T09:00:00+00:00", text="Первый вопрос в теме."),
        dict(
            base,
            id=2,
            date="2025-01-01T09:01:00+00:00",
            reply_to_message_id=1,
            text="📗 Редкая цитата. Е\u0308лка\r\nВажная оговорка.",
        ),
        dict(base, id=3, date="2025-01-01T09:02:00+00:00", text="Следующая реплика."),
        dict(
            base,
            id=4,
            date="2025-01-01T09:03:00+00:00",
            reply_to_message_id=999,
            text="Ответ на отсутствующее сообщение.",
        ),
    ]
    s1 = _ingest(db_session, corpus, store, messages_v1)
    l1 = _lookup(db_session, s1)

    messages_v2 = [dict(row) for row in messages_v1]
    messages_v2[0]["text"] = "Отредактированный первый вопрос."
    messages_v2[1]["text"] = "Отредактированный текст без цитаты."
    messages_v2.append(
        dict(base, id=5, date="2025-01-01T09:04:00+00:00", text="Новое сообщение только в S2.")
    )
    s2 = _ingest(db_session, corpus, store, messages_v2)
    l2 = _lookup(db_session, s2)
    return corpus, other, s1, l1, s2, l2


def test_scoped_source_verifies_emoji_span_utf16_and_replays_old_snapshot_after_edit(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, _other, s1, l1, s2, _l2 = _build_history_fixture(db_session, tmp_path)
    client = _make_client(db_session)
    msg2_id, rev2_s1 = l1[2]

    # Stored revision is NFC + LF: "📗 Редкая цитата. Ёлка\nВажная оговорка."
    stored = db_session.get(MessageRevision, rev2_s1)
    assert stored is not None
    start_cp = stored.text.index("Ёлка")
    end_cp = start_cp + len("Ёлка")
    span_hash = hashlib.sha256(stored.text[start_cp:end_cp].encode("utf-8")).hexdigest()

    res = client.get(
        f"/api/corpora/{corpus.id}/snapshots/{s1}/messages/{msg2_id}/source",
        params={
            "revision_id": rev2_s1,
            "start_codepoint": start_cp,
            "end_codepoint": end_cp,
            "span_hash": span_hash,
        },
    )
    assert res.status_code == 200
    body = res.json()
    assert body["snapshot_id"] == s1
    assert body["is_latest_snapshot"] is False
    assert body["latest_snapshot_id"] == s2
    assert body["newer_revision_exists"] is True
    assert body["anchor"]["revision_id"] == rev2_s1
    assert body["anchor"]["text"] == stored.text
    assert body["selected_span"] == {
        "start_codepoint": start_cp,
        "end_codepoint": end_cp,
        # Astral emoji 📗 adds +1 UTF-16 code unit before Ёлка.
        "start_utf16": start_cp + 1,
        "end_utf16": end_cp + 1,
        "exact_text": "Ёлка",
        "exact_text_hash": span_hash,
        "hash_algorithm": "sha256-utf8-stored-revision-v1",
        "verified": True,
    }
    # Provenance distinguishes stored normalized revision from raw export bytes.
    assert body["provenance"]["fidelity_level"] == "stored_normalized_revision"
    assert body["provenance"]["raw_export_verified"] is False
    assert body["provenance"]["source_artifact_name"] == "telegram.json"
    assert body["provenance"]["source_artifact_sha256"]

    # Reply target resolves to S1's original unedited revision of message 1!
    assert body["reply_target_status"] == "resolved_in_snapshot"
    assert body["reply_target"]["message_id"] == l1[1][0]
    assert body["reply_target"]["revision_id"] == l1[1][1]
    assert body["reply_target"]["text"] == "Первый вопрос в теме."

    # Neighbors come from S1 in chronological order, never leaking S2 edits or S2-only message 5.
    assert [n["message_id"] for n in body["neighbors_before"]] == [l1[1][0]]
    assert body["neighbors_before"][0]["text"] == "Первый вопрос в теме."
    assert [n["message_id"] for n in body["neighbors_after"]] == [l1[3][0], l1[4][0]]


def test_stale_historical_revision_never_falls_forward_on_source_or_microscope(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, _other, _s1, l1, s2, l2 = _build_history_fixture(db_session, tmp_path)
    client = _make_client(db_session)
    msg2_id, rev2_s1 = l1[2]
    assert l2[2][1] != rev2_s1

    source_res = client.get(
        f"/api/corpora/{corpus.id}/snapshots/{s2}/messages/{msg2_id}/source",
        params={"revision_id": rev2_s1},
    )
    assert source_res.status_code == 409
    assert source_res.json()["detail"]["code"] == "revision_snapshot_mismatch"

    micro_res = client.get(
        f"/api/corpora/{corpus.id}/snapshots/{s2}/messages/{msg2_id}/microscope",
        params={"revision_id": rev2_s1},
    )
    assert micro_res.status_code == 409
    assert micro_res.json()["detail"]["code"] == "revision_snapshot_mismatch"


def test_cross_corpus_out_of_snapshot_and_wrong_conversation_fail_before_serving(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, other, s1, l1, s2, l2 = _build_history_fixture(db_session, tmp_path)
    client = _make_client(db_session)
    msg2_id, _rev2_s1 = l1[2]
    msg5_only_s2, _rev5_s2 = l2[5]

    # Foreign corpus requesting corpus's snapshot -> 422.
    assert (
        client.get(
            f"/api/corpora/{other.id}/snapshots/{s1}/messages/{msg2_id}/source"
        ).status_code
        == 422
    )
    assert (
        client.get(
            f"/api/corpora/{other.id}/snapshots/{s1}/messages/{msg2_id}/microscope"
        ).status_code
        == 422
    )

    # Message present only in S2 requested against S1 -> 404.
    assert (
        client.get(
            f"/api/corpora/{corpus.id}/snapshots/{s1}/messages/{msg5_only_s2}/source"
        ).status_code
        == 404
    )
    assert (
        client.get(
            f"/api/corpora/{corpus.id}/snapshots/{s1}/messages/{msg5_only_s2}/microscope"
        ).status_code
        == 404
    )

    # Wrong conversation_id -> 422.
    assert (
        client.get(
            f"/api/corpora/{corpus.id}/snapshots/{s1}/messages/{msg2_id}/source",
            params={"conversation_id": "wrong-conversation"},
        ).status_code
        == 422
    )

    # Revision belonging to a DIFFERENT message -> 422.
    assert (
        client.get(
            f"/api/corpora/{corpus.id}/snapshots/{s1}/messages/{msg2_id}/source",
            params={"revision_id": l1[1][1]},
        ).status_code
        == 422
    )


def test_span_validation_rejects_partial_out_of_bounds_malformed_or_mismatched_hash(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, _other, s1, l1, _s2, _l2 = _build_history_fixture(db_session, tmp_path)
    client = _make_client(db_session)
    msg2_id, _rev2_s1 = l1[2]
    url = f"/api/corpora/{corpus.id}/snapshots/{s1}/messages/{msg2_id}/source"

    # Only start without end -> 422.
    assert client.get(url, params={"start_codepoint": 0}).status_code == 422
    # span_hash without coordinates -> 422.
    assert client.get(url, params={"span_hash": "a" * 64}).status_code == 422
    # Non-hex span_hash -> 422.
    assert (
        client.get(
            url,
            params={"start_codepoint": 0, "end_codepoint": 3, "span_hash": "not-a-hash"},
        ).status_code
        == 422
    )
    # Inverted or out-of-bounds span -> 422.
    assert client.get(url, params={"start_codepoint": 5, "end_codepoint": 5}).status_code == 422
    assert client.get(url, params={"start_codepoint": 0, "end_codepoint": 9999}).status_code == 422
    # Mismatched valid-format span_hash -> 422.
    assert (
        client.get(
            url,
            params={"start_codepoint": 0, "end_codepoint": 3, "span_hash": "0" * 64},
        ).status_code
        == 422
    )
    # Out-of-bounds context_before / context_after -> 422.
    assert client.get(url, params={"context_before": -1}).status_code == 422
    assert client.get(url, params={"context_after": 21}).status_code == 422


def test_reply_target_missing_in_snapshot_and_not_applicable_states(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, _other, s1, l1, _s2, _l2 = _build_history_fixture(db_session, tmp_path)
    client = _make_client(db_session)

    # Message 4 replies to external_id 999 which is absent in S1.
    missing = client.get(
        f"/api/corpora/{corpus.id}/snapshots/{s1}/messages/{l1[4][0]}/source"
    )
    assert missing.status_code == 200
    assert missing.json()["reply_target_status"] == "missing_in_snapshot"
    assert missing.json()["reply_target_external_id"] == "999"
    assert missing.json()["reply_target"] is None

    # Message 1 has no reply_to_external_id.
    plain = client.get(
        f"/api/corpora/{corpus.id}/snapshots/{s1}/messages/{l1[1][0]}/source"
    )
    assert plain.status_code == 200
    assert plain.json()["reply_target_status"] == "not_applicable"
    assert plain.json()["reply_target"] is None


def test_neighbors_order_deterministically_on_tied_timestamps_and_stay_in_conversation(
    db_session: Session,
) -> None:
    corpus = Corpus(name="Соседи", language="ru")
    db_session.add(corpus)
    db_session.flush()
    conv1 = Conversation(
        corpus_id=corpus.id,
        platform="telegram",
        source_namespace="ns",
        external_id="c1",
        title="Беседа 1",
    )
    conv2 = Conversation(
        corpus_id=corpus.id,
        platform="telegram",
        source_namespace="ns",
        external_id="c2",
        title="Беседа 2",
    )
    snap = CorpusSnapshot(
        corpus_id=corpus.id,
        source_hash="a" * 64,
        manifest_hash="b" * 64,
        message_count=4,
        label="initial",
    )
    db_session.add_all([conv1, conv2, snap])
    db_session.flush()

    ts = datetime(2025, 1, 1, 10, 0, tzinfo=UTC)
    created: list[tuple[str, str]] = []
    for fixed_id, conv, text_val in [
        ("00000000-0000-0000-0000-000000000001", conv1, "Реплика A"),
        ("00000000-0000-0000-0000-000000000002", conv1, "Реплика B"),
        ("00000000-0000-0000-0000-000000000003", conv1, "Реплика C"),
        ("00000000-0000-0000-0000-000000000004", conv2, "Чужая беседа"),
    ]:
        msg = Message(
            id=fixed_id,
            conversation_id=conv.id,
            external_id=fixed_id[-1],
            sender_id=None,
            sent_at=ts,
            source_local_timestamp=ts.isoformat(),
            resolved_timestamp=ts,
            message_type="message",
            raw_metadata={},
        )
        db_session.add(msg)
        db_session.flush()
        rev = MessageRevision(
            message_id=msg.id,
            revision_number=1,
            text=text_val,
            text_hash=hashlib.sha256(text_val.encode("utf-8")).hexdigest(),
            language="ru",
        )
        db_session.add(rev)
        db_session.flush()
        db_session.add(
            SnapshotMessageRevision(snapshot_id=snap.id, message_id=msg.id, revision_id=rev.id)
        )
        created.append((msg.id, rev.id))
    db_session.commit()

    client = _make_client(db_session)
    res = client.get(
        f"/api/corpora/{corpus.id}/snapshots/{snap.id}/messages/{created[1][0]}/source"
    )
    assert res.status_code == 200
    body = res.json()
    assert [n["message_id"] for n in body["neighbors_before"]] == [created[0][0]]
    assert [n["message_id"] for n in body["neighbors_after"]] == [created[2][0]]


def test_unresolved_service_and_foreign_participant_senders_never_leak_identity(
    db_session: Session,
) -> None:
    corpus_a = Corpus(name="Корпус A", language="ru")
    corpus_b = Corpus(name="Корпус B", language="ru")
    db_session.add_all([corpus_a, corpus_b])
    db_session.flush()
    secret_b = Participant(
        corpus_id=corpus_b.id,
        display_name="Приватный участник B",
        pseudonym="Участник B",
    )
    conv_a = Conversation(
        corpus_id=corpus_a.id,
        platform="telegram_html",
        source_namespace="html",
        external_id="c-a",
        title="HTML чат",
    )
    snap_a = CorpusSnapshot(
        corpus_id=corpus_a.id,
        source_hash="1" * 64,
        manifest_hash="2" * 64,
        message_count=2,
        label="initial",
    )
    db_session.add_all([secret_b, conv_a, snap_a])
    db_session.flush()

    ts = datetime(2025, 1, 2, 12, 0, tzinfo=UTC)
    msg_foreign = Message(
        conversation_id=conv_a.id,
        external_id="10",
        sender_id=secret_b.id,
        sent_at=ts,
        source_local_timestamp=ts.isoformat(),
        resolved_timestamp=ts,
        message_type="message",
        raw_metadata={"source_sender_name": "Гость HTML"},
    )
    msg_service = Message(
        conversation_id=conv_a.id,
        external_id="11",
        sender_id=None,
        sent_at=ts.replace(minute=1),
        source_local_timestamp=ts.isoformat(),
        resolved_timestamp=ts.replace(minute=1),
        message_type="service",
        raw_metadata={},
    )
    db_session.add_all([msg_foreign, msg_service])
    db_session.flush()
    r1 = MessageRevision(
        message_id=msg_foreign.id,
        revision_number=1,
        text="Сообщение от гостя",
        text_hash="3" * 64,
        language="ru",
    )
    r2 = MessageRevision(
        message_id=msg_service.id,
        revision_number=1,
        text="Участник присоединился",
        text_hash="4" * 64,
        language="ru",
    )
    db_session.add_all([r1, r2])
    db_session.flush()
    db_session.add_all(
        [
            SnapshotMessageRevision(
                snapshot_id=snap_a.id, message_id=msg_foreign.id, revision_id=r1.id
            ),
            SnapshotMessageRevision(
                snapshot_id=snap_a.id, message_id=msg_service.id, revision_id=r2.id
            ),
        ]
    )
    db_session.commit()

    client = _make_client(db_session)
    res = client.get(
        f"/api/corpora/{corpus_a.id}/snapshots/{snap_a.id}/messages/{msg_foreign.id}/source"
    )
    assert res.status_code == 200
    body = res.json()
    assert body["anchor"]["sender_id"] is None
    assert body["anchor"]["sender_name"] == "Гость HTML"
    assert body["anchor"]["sender_identity_status"] == "unresolved"
    assert "Приватный участник B" not in body["anchor"]["sender_name"]
    assert "HTML" in body["provenance"]["normalization_applied"]
    assert body["neighbors_after"][0]["sender_identity_status"] == "service"
    assert body["neighbors_after"][0]["sender_name"] == "Система"

    # Scoped microscope also suppresses foreign participant identity cleanly.
    micro = client.get(
        f"/api/corpora/{corpus_a.id}/snapshots/{snap_a.id}/messages/{msg_foreign.id}/microscope"
    )
    assert micro.status_code == 200
    assert micro.json()["message"]["sender_id"] is None
    assert micro.json()["message"]["sender_name"] == "Гость HTML"


def test_scoped_microscope_replays_s1_while_legacy_microscope_serves_latest(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, other, s1, l1, s2, l2 = _build_history_fixture(db_session, tmp_path)
    msg2_id, rev2_s1 = l1[2]
    _msg2_id2, rev2_s2 = l2[2]

    # Attach distinct snapshot-specific annotations to S1 and S2.
    run_s1 = AnalysisRun(
        snapshot_id=s1, run_type="analyze", status="completed", progress=1.0, configuration={}
    )
    run_s2 = AnalysisRun(
        snapshot_id=s2, run_type="analyze", status="completed", progress=1.0, configuration={}
    )
    db_session.add_all([run_s1, run_s2])
    db_session.flush()
    db_session.add_all(
        [
            Annotation(
                snapshot_id=s1,
                run_id=run_s1.id,
                object_type="message",
                object_id=msg2_id,
                kind="dialogue_act",
                value={"label": "QUESTION"},
                evidence=[],
                status="provisional",
                alternatives=[],
                provenance={"version": "s1-test"},
            ),
            Annotation(
                snapshot_id=s2,
                run_id=run_s2.id,
                object_type="message",
                object_id=msg2_id,
                kind="dialogue_act",
                value={"label": "ASSERT"},
                evidence=[],
                status="provisional",
                alternatives=[],
                provenance={"version": "s2-test"},
            ),
        ]
    )
    # Also add a corrupted newer cross-corpus snapshot membership to test legacy isolation.
    foreign_snap = CorpusSnapshot(
        corpus_id=other.id,
        source_hash="7" * 64,
        manifest_hash="6" * 64,
        message_count=1,
        label="foreign-hijack",
    )
    db_session.add(foreign_snap)
    db_session.flush()
    db_session.add(
        SnapshotMessageRevision(
            snapshot_id=foreign_snap.id, message_id=msg2_id, revision_id=rev2_s1
        )
    )
    db_session.commit()

    client = _make_client(db_session)
    scoped_s1 = client.get(
        f"/api/corpora/{corpus.id}/snapshots/{s1}/messages/{msg2_id}/microscope",
        params={"revision_id": rev2_s1},
    )
    assert scoped_s1.status_code == 200
    assert scoped_s1.json()["snapshot_id"] == s1
    assert scoped_s1.json()["revision_id"] == rev2_s1
    assert "Редкая цитата" in scoped_s1.json()["message"]["text"]
    s1_acts = next(s for s in scoped_s1.json()["sections"] if s["key"] == "dialogue_act")
    assert [a["value"]["label"] for a in s1_acts["annotations"]] == ["QUESTION"]

    scoped_s2 = client.get(
        f"/api/corpora/{corpus.id}/snapshots/{s2}/messages/{msg2_id}/microscope",
        params={"revision_id": rev2_s2},
    )
    assert scoped_s2.status_code == 200
    assert scoped_s2.json()["snapshot_id"] == s2
    assert scoped_s2.json()["revision_id"] == rev2_s2
    assert "Отредактированный текст" in scoped_s2.json()["message"]["text"]
    s2_acts = next(s for s in scoped_s2.json()["sections"] if s["key"] == "dialogue_act")
    assert [a["value"]["label"] for a in s2_acts["annotations"]] == ["ASSERT"]

    # Legacy route serves corpus's own S2 and is NOT hijacked by foreign_snap!
    legacy = client.get(f"/api/messages/{msg2_id}/microscope")
    assert legacy.status_code == 200
    assert legacy.json()["snapshot_id"] == s2
    assert legacy.json()["revision_id"] == rev2_s2

    # Partial scope arguments must fail fast instead of falling back to latest.
    try:
        WorkspaceService(db_session).microscope(msg2_id, snapshot_id=s1)
    except ValueError:
        pass
    else:
        raise AssertionError("partial scope args should raise ValueError")


def test_append_only_proposed_link_rejection_stays_inspectable_and_leaves_source_intact(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, _other, s1, l1, _s2, _l2 = _build_history_fixture(db_session, tmp_path)
    msg1_id, rev1_s1 = l1[1]
    msg3_id, rev3_s1 = l1[3]

    run = AnalysisRun(
        snapshot_id=s1,
        run_type="conversation-graph",
        status="completed",
        progress=1.0,
        configuration={},
    )
    db_session.add(run)
    db_session.flush()
    annotation = Annotation(
        snapshot_id=s1,
        run_id=run.id,
        object_type="message",
        object_id=msg3_id,
        kind="response_candidate",
        value={"target_message_id": msg1_id},
        evidence=[{"object_type": "message", "object_id": msg3_id, "revision_id": rev3_s1}],
        status="provisional",
        raw_confidence=0.61,
        alternatives=[],
        provenance={"method": "lexical-cosine-ru@0.1.0"},
    )
    db_session.add(annotation)
    db_session.flush()
    relation = ResponseRelation(
        snapshot_id=s1,
        run_id=run.id,
        source_message_id=msg3_id,
        target_message_id=msg1_id,
        source_revision_id=rev3_s1,
        target_revision_id=rev1_s1,
        relation_type="RESPONDS_TO",
        annotation_id=annotation.id,
        confidence=0.61,
        explicit=False,
        scoring_method="lexical-cosine-ru@0.1.0",
        rank=1,
        status="provisional",
    )
    db_session.add(relation)
    db_session.commit()

    client = _make_client(db_session)
    # Reject proposed link via append-only review endpoint.
    review_res = client.post(
        f"/api/annotations/{annotation.id}/reviews",
        json={"decision": "rejected", "reviewer": "pilot-reviewer"},
    )
    assert review_res.status_code == 200
    assert review_res.json()["decision"] == "rejected"

    # Scoped source reader still surfaces the rejected proposed link + review audit trail
    # while leaving the original message text & revision hash completely untouched!
    source_res = client.get(
        f"/api/corpora/{corpus.id}/snapshots/{s1}/messages/{msg3_id}/source"
    )
    assert source_res.status_code == 200
    body = source_res.json()
    assert body["anchor"]["revision_id"] == rev3_s1
    assert body["anchor"]["text"] == "Следующая реплика."
    assert len(body["proposed_links"]) == 1
    link = body["proposed_links"][0]
    assert link["annotation_id"] == annotation.id
    assert link["status"] == "rejected"
    assert link["review_scope"] == "single_link"
    assert link["reviewable"] is True
    assert link["target"]["message_id"] == msg1_id
    assert len(link["reviews"]) == 1
    assert link["reviews"][0]["decision"] == "rejected"
    assert link["reviews"][0]["reviewer"] == "pilot-reviewer"


def test_shared_conversation_graph_annotation_is_not_exposed_as_single_link_review(
    db_session: Session, tmp_path: Path
) -> None:
    corpus = Corpus(name="Граф кандидатов", language="ru")
    db_session.add(corpus)
    db_session.commit()
    store = ContentAddressedStore(tmp_path / "objects")
    base = json.loads(FIXTURE.read_text(encoding="utf-8"))["messages"][0]
    messages = [
        dict(
            base,
            id=1,
            reply_to_message_id=None,
            date="2025-01-01T09:00:00+00:00",
            text="Проверим архитектуру поиска.",
        ),
        dict(
            base,
            id=2,
            reply_to_message_id=None,
            date="2025-01-01T09:01:00+00:00",
            text="Архитектуру поиска нужно проверить.",
        ),
        dict(
            base,
            id=3,
            reply_to_message_id=None,
            date="2025-01-01T09:02:00+00:00",
            text="Да, проверим архитектуру поиска сегодня.",
        ),
    ]
    s1 = _ingest(db_session, corpus, store, messages)
    l1 = _lookup(db_session, s1)
    ConversationGraphService(db_session).create(corpus.id, include_encoder=False)

    client = _make_client(db_session)
    res = client.get(f"/api/corpora/{corpus.id}/snapshots/{s1}/messages/{l1[3][0]}/source")
    assert res.status_code == 200
    links = res.json()["proposed_links"]
    assert len(links) >= 2
    # Multiple ranked candidates sharing one annotation are NOT single-link reviewable.
    assert all(link["review_scope"] == "shared_candidate_set" for link in links)
    assert all(link["reviewable"] is False for link in links)


def test_foreign_annotation_and_incomplete_run_cannot_leak_reviews_into_proposed_links(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, other, s1, l1, _s2, _l2 = _build_history_fixture(db_session, tmp_path)
    msg1_id, rev1_s1 = l1[1]
    msg3_id, rev3_s1 = l1[3]

    other_snap = CorpusSnapshot(
        corpus_id=other.id,
        source_hash="a" * 64,
        manifest_hash="b" * 64,
        message_count=0,
        label="other",
    )
    db_session.add(other_snap)
    db_session.flush()
    other_run = AnalysisRun(
        snapshot_id=other_snap.id,
        run_type="conversation-graph",
        status="completed",
        progress=1.0,
        configuration={},
    )
    completed_run = AnalysisRun(
        snapshot_id=s1,
        run_type="conversation-graph",
        status="completed",
        progress=1.0,
        configuration={},
    )
    failed_run = AnalysisRun(
        snapshot_id=s1,
        run_type="conversation-graph",
        status="failed",
        progress=0.5,
        configuration={},
    )
    db_session.add_all([other_run, completed_run, failed_run])
    db_session.flush()

    foreign_ann = Annotation(
        snapshot_id=other_snap.id,
        run_id=other_run.id,
        object_type="message",
        object_id=msg3_id,
        kind="response_candidate",
        value={},
        evidence=[],
        status="provisional",
        alternatives=[],
        provenance={},
    )
    db_session.add(foreign_ann)
    db_session.flush()
    db_session.add(
        AnnotationReview(
            annotation_id=foreign_ann.id,
            decision="rejected",
            reviewer="secret-foreign-reviewer",
        )
    )
    # Link pointing to foreign annotation + link from failed run.
    db_session.add_all(
        [
            ResponseRelation(
                snapshot_id=s1,
                run_id=completed_run.id,
                source_message_id=msg3_id,
                target_message_id=msg1_id,
                source_revision_id=rev3_s1,
                target_revision_id=rev1_s1,
                relation_type="RESPONDS_TO",
                annotation_id=foreign_ann.id,
                confidence=0.7,
                explicit=False,
                scoring_method="method-a",
                rank=1,
                status="provisional",
            ),
            ResponseRelation(
                snapshot_id=s1,
                run_id=failed_run.id,
                source_message_id=msg3_id,
                target_message_id=msg1_id,
                source_revision_id=rev3_s1,
                target_revision_id=rev1_s1,
                relation_type="RESPONDS_TO",
                annotation_id=None,
                confidence=0.5,
                explicit=False,
                scoring_method="method-failed",
                rank=2,
                status="provisional",
            ),
        ]
    )
    db_session.commit()

    client = _make_client(db_session)
    res = client.get(f"/api/corpora/{corpus.id}/snapshots/{s1}/messages/{msg3_id}/source")
    assert res.status_code == 200
    links = res.json()["proposed_links"]
    # Failed run is excluded; foreign annotation_id and its reviews are completely stripped!
    assert len(links) == 1
    assert links[0]["annotation_id"] is None
    assert links[0]["reviews"] == []
    assert links[0]["reviewable"] is False
    assert links[0]["status"] == "provisional"


def test_multi_conversation_provenance_and_unverified_span_hash_flag(
    db_session: Session, tmp_path: Path
) -> None:
    corpus = Corpus(name="Два чата", language="ru")
    db_session.add(corpus)
    db_session.commit()
    store = ContentAddressedStore(tmp_path / "objects")
    base = json.loads(FIXTURE.read_text(encoding="utf-8"))["messages"][0]

    payload_a = {
        "id": "chat-a",
        "name": "Чат A",
        "messages": [dict(base, id=1, text="Текст чата A")],
    }
    obj_a = store.put_stream(io.BytesIO(json.dumps(payload_a, ensure_ascii=False).encode("utf-8")))
    s1 = (
        ImportService(db_session)
        .import_object(corpus, obj_a, "chat_a.json", "application/json", "telegram")
        .snapshot_id
    )
    payload_b = {
        "id": "chat-b",
        "name": "Чат B",
        "messages": [dict(base, id=1, text="Текст чата B")],
    }
    obj_b = store.put_stream(io.BytesIO(json.dumps(payload_b, ensure_ascii=False).encode("utf-8")))
    s2 = (
        ImportService(db_session)
        .import_object(corpus, obj_b, "chat_b.json", "application/json", "telegram")
        .snapshot_id
    )

    msg_a_id = db_session.scalar(
        select(Message.id)
        .join(Conversation, Conversation.id == Message.conversation_id)
        .where(Conversation.external_id == "chat-a")
    )
    assert msg_a_id is not None and s1 != s2

    client = _make_client(db_session)
    # Reading Conversation A's message under S2 still attributes chat_a.json (NOT chat_b.json)
    # AND omitting span_hash sets verified=False honestly.
    res = client.get(
        f"/api/corpora/{corpus.id}/snapshots/{s2}/messages/{msg_a_id}/source",
        params={"start_codepoint": 0, "end_codepoint": 5},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["provenance"]["source_artifact_name"] == "chat_a.json"
    assert body["selected_span"]["exact_text"] == "Текст"
    assert body["selected_span"]["verified"] is False


def test_scoped_source_rejects_missing_corpus_or_snapshot(
    db_session: Session,
) -> None:
    client = _make_client(db_session)
    assert client.get("/api/corpora/missing/snapshots/s1/messages/m1/source").status_code == 404
    corpus = Corpus(name="Пустой", language="ru")
    db_session.add(corpus)
    db_session.commit()
    assert (
        client.get(f"/api/corpora/{corpus.id}/snapshots/missing/messages/m1/source").status_code
        == 404
    )


def test_scoped_source_accepts_explicit_matching_conversation_and_zero_context(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, _other, s1, l1, _s2, _l2 = _build_history_fixture(db_session, tmp_path)
    msg2 = db_session.get(Message, l1[2][0])
    assert msg2 is not None
    client = _make_client(db_session)
    res = client.get(
        f"/api/corpora/{corpus.id}/snapshots/{s1}/messages/{msg2.id}/source",
        params={
            "conversation_id": msg2.conversation_id,
            "context_before": 0,
            "context_after": 0,
        },
    )
    assert res.status_code == 200
    body = res.json()
    assert body["neighbors_before"] == []
    assert body["neighbors_after"] == []


def test_scoped_source_rejects_cross_corpus_corrupted_snapshot_membership(
    db_session: Session, tmp_path: Path
) -> None:
    _corpus, other, _s1, l1, _s2, _l2 = _build_history_fixture(db_session, tmp_path)
    bad_snap = CorpusSnapshot(
        corpus_id=other.id,
        source_hash="9" * 64,
        manifest_hash="8" * 64,
        message_count=1,
        label="bad",
    )
    db_session.add(bad_snap)
    db_session.flush()
    db_session.add(
        SnapshotMessageRevision(
            snapshot_id=bad_snap.id, message_id=l1[2][0], revision_id=l1[2][1]
        )
    )
    db_session.commit()

    client = _make_client(db_session)
    assert (
        client.get(
            f"/api/corpora/{other.id}/snapshots/{bad_snap.id}/messages/{l1[2][0]}/source"
        ).status_code
        == 404
    )
    assert (
        client.get(
            f"/api/corpora/{other.id}/snapshots/{bad_snap.id}/messages/{l1[2][0]}/microscope"
        ).status_code
        == 404
    )


def test_microscope_suppresses_foreign_corpus_supporting_span_evidence(
    db_session: Session, tmp_path: Path
) -> None:
    from prometheus_observatory.models import Span

    corpus, other, s1, l1, _s2, _l2 = _build_history_fixture(db_session, tmp_path)
    store = ContentAddressedStore(tmp_path / "objects_other")
    base = json.loads(FIXTURE.read_text(encoding="utf-8"))["messages"][0]
    other_snap_id = _ingest(
        db_session,
        other,
        store,
        [dict(base, id=501, date="2025-01-01T10:00:00+00:00", text="СЕКРЕТ ЧУЖОГО ЧАТА")],
    )
    other_lookup = _lookup(db_session, other_snap_id)
    other_msg_id, other_rev_id = other_lookup[501]
    msg1_id, rev1_id = l1[1]

    foreign_span = Span(
        revision_id=other_rev_id,
        start_codepoint=0,
        end_codepoint=18,
        exact_text="СЕКРЕТ ЧУЖОГО ЧАТА",
        exact_text_hash=hashlib.sha256("СЕКРЕТ ЧУЖОГО ЧАТА".encode()).hexdigest(),
    )
    local_span = Span(
        revision_id=rev1_id,
        start_codepoint=0,
        end_codepoint=5,
        exact_text="Свой!",
        exact_text_hash=hashlib.sha256("Свой!".encode()).hexdigest(),
    )
    db_session.add_all([foreign_span, local_span])
    db_session.flush()

    run = AnalysisRun(
        snapshot_id=s1,
        run_type="conversation-graph",
        status="completed",
        progress=1.0,
        configuration={},
    )
    db_session.add(run)
    db_session.flush()

    db_session.add_all(
        [
            Annotation(
                snapshot_id=s1,
                run_id=run.id,
                object_type="message",
                object_id=msg1_id,
                kind="dialogue_act",
                value={"label": "QUESTION"},
                evidence=[{"object_type": "span", "object_id": local_span.id}],
                status="provisional",
                raw_confidence=0.8,
                alternatives=[],
                provenance={},
            ),
            Annotation(
                snapshot_id=s1,
                run_id=run.id,
                object_type="message",
                object_id=msg1_id,
                kind="dialogue_act",
                value={"label": "QUESTION"},
                evidence=[{"object_type": "span", "object_id": foreign_span.id}],
                status="provisional",
                raw_confidence=0.99,
                alternatives=[{"hard_negative": True}],
                provenance={},
            ),
        ]
    )
    db_session.commit()

    client = _make_client(db_session)
    res = client.get(f"/api/corpora/{corpus.id}/snapshots/{s1}/messages/{msg1_id}/microscope")
    assert res.status_code == 200
    body = res.json()
    all_case_texts = [c["text"] for c in body["supporting_cases"]] + [
        c["text"] for c in body["counterexamples"]
    ]
    assert "СЕКРЕТ ЧУЖОГО ЧАТА" not in all_case_texts
    assert "Свой!" in [c["text"] for c in body["supporting_cases"]]


def test_proposed_links_reject_non_response_annotation_kind_and_mark_result_limit_1_shared(
    db_session: Session, tmp_path: Path
) -> None:
    # 1. Production ConversationGraphService with 3 messages (2 eligible targets), result_limit=1:
    #    even though only 1 ResponseRelation is persisted, the ranking annotation retains both
    #    candidates so review_scope MUST be shared_candidate_set and reviewable=False.
    corpus = Corpus(name="Проверка лимита кандидатов", language="ru")
    db_session.add(corpus)
    db_session.commit()
    store = ContentAddressedStore(tmp_path / "objects_limit1")
    base = json.loads(FIXTURE.read_text(encoding="utf-8"))["messages"][0]
    messages = [
        dict(
            base,
            id=1,
            date="2025-01-01T09:00:00+00:00",
            text="Нужно проверить поиск по архиву и морфологию.",
        ),
        dict(
            base,
            id=2,
            date="2025-01-01T09:01:00+00:00",
            text="Да, поиск по архиву и архитектура важны.",
        ),
        dict(
            base,
            id=3,
            reply_to_message_id=None,
            date="2025-01-01T09:02:00+00:00",
            text="Проверим поиск по архиву сегодня.",
        ),
    ]
    s1 = _ingest(db_session, corpus, store, messages)
    l1 = _lookup(db_session, s1)
    msg1_id, rev1_id = l1[1]
    msg3_id, rev3_id = l1[3]

    ConversationGraphService(db_session).create(
        corpus.id, result_limit=1, include_encoder=False
    )

    # 2. Unrelated dialogue_act annotation attached to a ResponseRelation (same snapshot, run,
    #    and source message) MUST NOT leak confirmed status or enable reviewing that annotation.
    run = AnalysisRun(
        snapshot_id=s1,
        run_type="conversation-graph",
        status="completed",
        progress=1.0,
        configuration={},
    )
    db_session.add(run)
    db_session.flush()
    da_ann = Annotation(
        snapshot_id=s1,
        run_id=run.id,
        object_type="message",
        object_id=msg3_id,
        kind="dialogue_act",
        value={"label": "QUESTION"},
        evidence=[],
        status="confirmed",
        alternatives=[],
        provenance={},
    )
    db_session.add(da_ann)
    db_session.flush()
    db_session.add(
        AnnotationReview(
            annotation_id=da_ann.id,
            decision="confirmed",
            reviewer="da-reviewer",
        )
    )
    db_session.add(
        ResponseRelation(
            snapshot_id=s1,
            run_id=run.id,
            source_message_id=msg3_id,
            target_message_id=msg1_id,
            source_revision_id=rev3_id,
            target_revision_id=rev1_id,
            relation_type="RESPONDS_TO",
            annotation_id=da_ann.id,
            confidence=0.6,
            explicit=False,
            scoring_method="wrong-ann-kind",
            rank=1,
            status="provisional",
        )
    )
    db_session.commit()

    client = _make_client(db_session)
    res = client.get(f"/api/corpora/{corpus.id}/snapshots/{s1}/messages/{msg3_id}/source")
    assert res.status_code == 200
    links = res.json()["proposed_links"]
    wrong = next(item for item in links if item["scoring_method"] == "wrong-ann-kind")
    assert wrong["annotation_id"] is None
    assert wrong["reviews"] == []
    assert wrong["review_scope"] == "none"
    assert wrong["reviewable"] is False
    assert wrong["status"] == "provisional"

    prod_links = [item for item in links if item["scoring_method"] != "wrong-ann-kind"]
    assert len(prod_links) == 1
    assert prod_links[0]["annotation_id"] is not None
    assert prod_links[0]["review_scope"] == "shared_candidate_set"
    assert prod_links[0]["reviewable"] is False

    # 3. Mutating, omitting fields from, or emptying the matching alternative's nested
    #    target_evidence on that production annotation must reject it and strip reviews/status.
    prod_ann = db_session.get(Annotation, prod_links[0]["annotation_id"])
    assert prod_ann is not None
    target_id = prod_links[0]["target"]["message_id"]
    original_alts = json.loads(json.dumps(prod_ann.alternatives))
    db_session.add(
        AnnotationReview(
            annotation_id=prod_ann.id,
            decision="rejected",
            reviewer="nested-ev-reviewer",
        )
    )
    for mutation in ("wrong_revision", "missing_revision", "empty_evidence"):
        mutated_alts = []
        for alt in original_alts:
            alt_copy = json.loads(json.dumps(alt))
            if alt_copy["value"]["target_message_id"] == target_id:
                if mutation == "wrong_revision":
                    alt_copy["value"]["target_evidence"]["revision_id"] = rev3_id
                elif mutation == "missing_revision":
                    del alt_copy["value"]["target_evidence"]["revision_id"]
                else:
                    alt_copy["value"]["target_evidence"] = {}
            mutated_alts.append(alt_copy)
        prod_ann.alternatives = mutated_alts
        db_session.commit()

        res_mutated = client.get(
            f"/api/corpora/{corpus.id}/snapshots/{s1}/messages/{msg3_id}/source"
        )
        assert res_mutated.status_code == 200
        prod_after = [
            item
            for item in res_mutated.json()["proposed_links"]
            if item["scoring_method"] != "wrong-ann-kind"
        ]
        assert len(prod_after) == 1
        assert prod_after[0]["annotation_id"] is None, mutation
        assert prod_after[0]["reviews"] == [], mutation
        assert prod_after[0]["review_scope"] == "none", mutation
        assert prod_after[0]["reviewable"] is False, mutation
        assert prod_after[0]["status"] == "provisional", mutation


def test_proposed_links_reject_contradictory_source_and_revision_identities(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, _other, s1, l1, _s2, _l2 = _build_history_fixture(db_session, tmp_path)
    msg1_id, rev1_id = l1[1]
    msg2_id, rev2_id = l1[2]
    msg3_id, rev3_id = l1[3]

    run = AnalysisRun(
        snapshot_id=s1,
        run_type="conversation-graph",
        status="completed",
        progress=1.0,
        configuration={},
    )
    db_session.add(run)
    db_session.flush()

    contradictory_specs = [
        (
            "wrong-source-msg",
            {"source_message_id": msg2_id, "target_message_id": msg1_id},
            [{"object_type": "message", "object_id": msg3_id, "revision_id": rev3_id}],
            [],
        ),
        (
            "wrong-source-ev-rev",
            {"target_message_id": msg1_id},
            [{"object_type": "message", "object_id": msg3_id, "revision_id": rev2_id}],
            [],
        ),
        (
            "wrong-target-rev-with-unversioned-alt",
            {"target_message_id": msg1_id, "target_revision_id": rev2_id},
            [{"object_type": "message", "object_id": msg3_id, "revision_id": rev3_id}],
            [{"value": {"target_message_id": msg1_id}}],
        ),
    ]
    for rank, (method, val, ev, alts) in enumerate(contradictory_specs, start=1):
        ann = Annotation(
            snapshot_id=s1,
            run_id=run.id,
            object_type="message",
            object_id=msg3_id,
            kind="response_candidate",
            value=val,
            evidence=ev,
            status="rejected",
            alternatives=alts,
            provenance={},
        )
        db_session.add(ann)
        db_session.flush()
        db_session.add(
            AnnotationReview(
                annotation_id=ann.id,
                decision="rejected",
                reviewer="strict-reviewer",
            )
        )
        db_session.add(
            ResponseRelation(
                snapshot_id=s1,
                run_id=run.id,
                source_message_id=msg3_id,
                target_message_id=msg1_id,
                source_revision_id=rev3_id,
                target_revision_id=rev1_id,
                relation_type="RESPONDS_TO",
                annotation_id=ann.id,
                confidence=0.65,
                explicit=False,
                scoring_method=method,
                rank=rank,
                status="provisional",
            )
        )
    db_session.commit()

    client = _make_client(db_session)
    res = client.get(f"/api/corpora/{corpus.id}/snapshots/{s1}/messages/{msg3_id}/source")
    assert res.status_code == 200
    by_method = {item["scoring_method"]: item for item in res.json()["proposed_links"]}
    assert set(by_method) == {spec[0] for spec in contradictory_specs}
    for method, link in by_method.items():
        assert link["annotation_id"] is None, method
        assert link["reviews"] == [], method
        assert link["review_scope"] == "none", method
        assert link["reviewable"] is False, method
        assert link["status"] == "provisional", method


def test_revision_lookup_returns_only_revisions_pinned_in_the_corpus_snapshot(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, other, s1, l1, s2, l2 = _build_history_fixture(db_session, tmp_path)
    client = _make_client(db_session)

    def lookup(corpus_id: str, snapshot_id: str, ids: list[str]):
        return client.post(
            f"/api/corpora/{corpus_id}/snapshots/{snapshot_id}/revisions/lookup",
            json={"revision_ids": ids},
        )

    old_first, new_first, third = l1[1][1], l2[1][1], l1[3][1]
    response = lookup(corpus.id, s1, [third, old_first, old_first, new_first, "missing"])
    assert response.status_code == 200
    body = response.json()
    assert body["snapshot_id"] == s1
    # Chronological, without repeats; the later edit is not part of the older snapshot.
    assert [item["revision_id"] for item in body["items"]] == [old_first, third]
    assert body["items"][0]["text"] == "Первый вопрос в теме."
    newer = lookup(corpus.id, s2, [old_first, new_first]).json()["items"]
    assert [item["revision_id"] for item in newer] == [new_first]

    assert lookup(other.id, s1, [old_first]).status_code == 404
    assert lookup(corpus.id, "missing", [old_first]).status_code == 404
    assert lookup(corpus.id, s1, []).status_code == 422
    assert lookup(corpus.id, s1, ["x"] * 201).status_code == 422

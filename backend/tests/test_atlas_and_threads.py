"""Tests for P0.4 Continuing Threads, P1.3 Relationship Atlas, P1.4 Idea & Debate History,
and P2.1 Saved Investigation Diff & Refresh.
"""

from __future__ import annotations

import io
import json
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from prometheus_observatory.api import router
from prometheus_observatory.atlas import canonical_pair_key
from prometheus_observatory.database import get_session
from prometheus_observatory.importers import ImportService
from prometheus_observatory.models import (
    AnalysisRun,
    Annotation,
    ContinuingThread,
    ContinuingThreadLink,
    ContinuingThreadMembership,
    Corpus,
    DiscourseRelation,
    Message,
    Participant,
    SnapshotMessageRevision,
)
from prometheus_observatory.object_store import ContentAddressedStore

FIXTURE = Path(__file__).parent / "fixtures" / "telegram.json"


def _make_client(db_session: Session) -> TestClient:
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_session] = lambda: db_session
    return TestClient(app)


def _ingest(
    db_session: Session,
    corpus: Corpus,
    store: ContentAddressedStore,
    messages: list[dict],
    *,
    chat_id: str = "atlas-chat-1",
    name: str = "Атлас дискуссий",
) -> str:
    payload = {
        "id": chat_id,
        "name": name,
        "type": "private_supergroup",
        "messages": messages,
    }
    obj = store.put_stream(io.BytesIO(json.dumps(payload, ensure_ascii=False).encode("utf-8")))
    return (
        ImportService(db_session)
        .import_object(corpus, obj, f"{chat_id}.json", "application/json", "telegram")
        .snapshot_id
    )


def _lookup(db_session: Session, snapshot_id: str) -> dict[int, tuple[str, str]]:
    rows = db_session.execute(
        select(Message.external_id, Message.id, SnapshotMessageRevision.revision_id)
        .join(SnapshotMessageRevision, Message.id == SnapshotMessageRevision.message_id)
        .where(SnapshotMessageRevision.snapshot_id == snapshot_id)
    ).all()
    return {int(ext_id): (msg_id, rev_id) for ext_id, msg_id, rev_id in rows}


def _participants_by_name(db_session: Session, corpus_id: str) -> dict[str, Participant]:
    rows = db_session.scalars(
        select(Participant).where(Participant.corpus_id == corpus_id)
    ).all()
    return {p.display_name: p for p in rows}


def _build_atlas_fixture(db_session: Session, tmp_path: Path):
    corpus = Corpus(name="Атлас связей и споров", language="ru")
    other = Corpus(name="Чужой корпус", language="ru")
    db_session.add_all([corpus, other])
    db_session.commit()

    store = ContentAddressedStore(tmp_path / "objects")
    messages = [
        # Episode 1 (Jan 1): Anna vs Boris on evidence standards + Vera joins triad
        {
            "id": 1,
            "type": "message",
            "date": "2025-01-01T09:00:00+00:00",
            "from": "Анна",
            "from_id": "user1",
            "text": (
                "Какие источники считать убедительными в спорах о личном опыте и исследованиях?"
            ),
        },
        {
            "id": 2,
            "type": "message",
            "date": "2025-01-01T09:10:00+00:00",
            "from": "Борис",
            "from_id": "user2",
            "reply_to_message_id": 1,
            "text": (
                "Личный опыт не заменяет контролируемых работ, поэтому возражаю против "
                "приравнивания одиночных кейсов к статистическим выборкам."
            ),
        },
        {
            "id": 3,
            "type": "message",
            "date": "2025-01-01T09:20:00+00:00",
            "from": "Анна",
            "from_id": "user1",
            "reply_to_message_id": 2,
            "text": (
                "Уточню различие: для практического выбора протокола кейсы помогают увидеть "
                "краевые эффекты, даже когда общая статистика молчит."
            ),
        },
        {
            "id": 4,
            "type": "message",
            "date": "2025-01-01T09:30:00+00:00",
            "from": "Вера",
            "from_id": "user3",
            "reply_to_message_id": 3,
            "text": "Поддержу разграничение Анны и добавлю ветку про практическую проверяемость.",
        },
        # Interleaved turn (id=5) touching both evidence debate AND logistics thread
        {
            "id": 5,
            "type": "message",
            "date": "2025-01-02T12:00:00+00:00",
            "from": "Борис",
            "from_id": "user2",
            "reply_to_message_id": 3,
            "text": (
                "Повторю пример из прошлой встречи и заодно уточню расписание следующего семинара."
            ),
        },
        {
            "id": 6,
            "type": "message",
            "date": "2025-01-02T12:15:00+00:00",
            "from": "Вера",
            "from_id": "user3",
            "reply_to_message_id": 5,
            "text": "Семинар перенесли на субботу вечером, записывайтесь в общий список.",
        },
        # Unrelated episode (id=7) with similar surface vocabulary
        {
            "id": 7,
            "type": "message",
            "date": "2025-01-10T15:00:00+00:00",
            "from": "Дмитрий",
            "from_id": "user4",
            "text": "Отдельная заметка про старую книгу без связи с прежним спором.",
        },
        # Episode 2 (Feb 15 — 45 days later!): long-gap return with distinction & unresolved branch
        {
            "id": 8,
            "type": "message",
            "date": "2025-02-15T10:00:00+00:00",
            "from": "Борис",
            "from_id": "user2",
            "text": (
                "Возвращаюсь к январскому спору о стандартах доказательств: предлагаю "
                "развести клинические наблюдения и методологические критерии."
            ),
        },
        {
            "id": 9,
            "type": "message",
            "date": "2025-02-15T10:15:00+00:00",
            "from": "Анна",
            "from_id": "user1",
            "reply_to_message_id": 8,
            "text": (
                "Согласна с этим разграничением — в такой формулировке мы говорим об одном "
                "и том же критерии проверяемости."
            ),
        },
        {
            "id": 10,
            "type": "message",
            "date": "2025-02-15T10:30:00+00:00",
            "from": "Вера",
            "from_id": "user3",
            "reply_to_message_id": 8,
            "text": "Остаётся открытым вопрос, кто проведёт контрольную проверку на архиве.",
        },
    ]
    s1 = _ingest(db_session, corpus, store, messages)
    s_other = _ingest(
        db_session,
        other,
        store,
        [
            {
                "id": 100,
                "type": "message",
                "date": "2025-01-01T09:00:00+00:00",
                "from": "Чужой",
                "from_id": "other_u1",
                "text": "Секретное сообщение другого корпуса.",
            }
        ],
        chat_id="other-chat",
        name="Чужой чат",
    )
    return corpus, other, store, s1, _lookup(db_session, s1), s_other, _lookup(db_session, s_other)


def test_long_gap_continuing_thread_and_archive_bounded_first_observation(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, _other, _store, s1, l1, _so, _lo = _build_atlas_fixture(db_session, tmp_path)
    client = _make_client(db_session)

    res = client.post(
        f"/api/corpora/{corpus.id}/threads",
        json={
            "snapshot_id": s1,
            "thread_key": "debate-evidence-standards",
            "title": "Что считается убедительным доказательством",
            "topic_summary": "Спор о соотношении личного опыта и исследований.",
            "debate_category": "evidence_standard",
            "memberships": [
                {"message_id": l1[1][0], "episode_index": 1, "transition_kind": "first_observed"},
                {"message_id": l1[2][0], "episode_index": 1, "transition_kind": "objection"},
                {"message_id": l1[3][0], "episode_index": 1, "transition_kind": "qualification"},
                {
                    "message_id": l1[5][0],
                    "episode_index": 1,
                    "transition_kind": "reuse_without_endorsement",
                },
                {"message_id": l1[8][0], "episode_index": 2, "transition_kind": "distinction"},
                {"message_id": l1[9][0], "episode_index": 2, "transition_kind": "endorsement"},
                {
                    "message_id": l1[10][0],
                    "episode_index": 2,
                    "transition_kind": "unresolved_branch",
                    "branch_label": "verification-protocol",
                },
            ],
            "links": [
                {
                    "source_message_id": l1[2][0],
                    "target_message_id": l1[1][0],
                    "link_kind": "native_reply",
                },
                {
                    "source_message_id": l1[8][0],
                    "target_message_id": l1[3][0],
                    "link_kind": "cross_episode_continuation",
                    "evidence_rationale": "Борис явно ссылается на январский спор спустя 45 дней.",
                },
                {
                    "source_message_id": l1[9][0],
                    "target_message_id": l1[8][0],
                    "link_kind": "native_reply",
                },
            ],
        },
    )
    assert res.status_code == 201, res.text
    body = res.json()
    assert body["version"] == 1
    assert body["debate_category"] == "evidence_standard"
    assert body["first_observed_at"].startswith("2025-01-01")
    assert body["archive_earliest_at"].startswith("2025-01-01")
    assert "архива" in body["archive_bound_note"]

    # Episode 2 occurred 44+ days after Episode 1 -> long gap detected!
    assert len(body["episodes"]) == 2
    assert body["episodes"][0]["gap_hours_since_previous"] is None
    assert body["episodes"][1]["is_long_gap"] is True
    assert body["episodes"][1]["gap_hours_since_previous"] > 1000.0

    # Separated counts never conflate repetition / reuse-without-endorsement with endorsement!
    counts = body["separated_evidence_counts"]
    assert counts["attention_turns"] == 7
    assert counts["objections"] == 1
    assert counts["qualifications"] == 1
    assert counts["reuses_without_endorsement"] == 1
    assert counts["distinctions"] == 1
    assert counts["endorsements"] == 1
    assert counts["unresolved_branches"] == 1

    # Branch summary exposes the unresolved branch distinctly
    branches = {b["branch_label"]: b for b in body["branches"]}
    assert branches["verification-protocol"]["status"] == "unresolved"
    assert branches["main"]["status"] == "active"

    # List endpoint + idea key lookup return consistent summaries
    listed = client.get(f"/api/corpora/{corpus.id}/threads", params={"snapshot_id": s1})
    assert listed.status_code == 200
    assert listed.json()[0]["has_long_gap"] is True
    by_key = client.get(f"/api/corpora/{corpus.id}/ideas/debate-evidence-standards")
    assert by_key.status_code == 200
    assert by_key.json()["id"] == body["id"]


def test_interleaved_multi_thread_membership_and_unrelated_episode_isolation(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, _other, _store, s1, l1, _so, _lo = _build_atlas_fixture(db_session, tmp_path)
    client = _make_client(db_session)

    # Thread A (primary) and Thread B (plausible_alternative) BOTH include interleaved turn id=5!
    res_a = client.post(
        f"/api/corpora/{corpus.id}/threads",
        json={
            "snapshot_id": s1,
            "thread_key": "thread-evidence",
            "title": "Спор о доказательствах",
            "memberships": [
                {"message_id": l1[3][0], "episode_index": 1, "transition_kind": "qualification"},
                {
                    "message_id": l1[5][0],
                    "episode_index": 1,
                    "transition_kind": "repetition",
                    "membership_status": "primary",
                },
            ],
        },
    )
    assert res_a.status_code == 201
    res_b = client.post(
        f"/api/corpora/{corpus.id}/threads",
        json={
            "snapshot_id": s1,
            "thread_key": "thread-seminar-schedule",
            "title": "Расписание семинаров",
            "memberships": [
                {
                    "message_id": l1[5][0],
                    "episode_index": 1,
                    "transition_kind": "context",
                    "membership_status": "plausible_alternative",
                },
                {"message_id": l1[6][0], "episode_index": 1, "transition_kind": "formulation"},
            ],
        },
    )
    assert res_b.status_code == 201
    # Unrelated Episode C remains isolated
    res_c = client.post(
        f"/api/corpora/{corpus.id}/threads",
        json={
            "snapshot_id": s1,
            "thread_key": "thread-unrelated-book",
            "title": "Отдельная заметка о книге",
            "memberships": [
                {"message_id": l1[7][0], "episode_index": 1, "transition_kind": "first_observed"}
            ],
        },
    )
    assert res_c.status_code == 201

    read_a = client.get(f"/api/corpora/{corpus.id}/ideas/thread-evidence").json()
    turn_5 = next(t for t in read_a["turns"] if t["message_id"] == l1[5][0])
    assert [x["thread_key"] for x in turn_5["also_in_threads"]] == ["thread-seminar-schedule"]
    assert turn_5["also_in_threads"][0]["membership_status"] == "plausible_alternative"

    read_c = client.get(f"/api/corpora/{corpus.id}/ideas/thread-unrelated-book").json()
    assert read_c["turns"][0]["also_in_threads"] == []


def test_thread_link_review_creates_immutable_v2_preserves_v1_and_invalidates_live_claims(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, _other, _store, s1, l1, _so, _lo = _build_atlas_fixture(db_session, tmp_path)
    client = _make_client(db_session)

    v1 = client.post(
        f"/api/corpora/{corpus.id}/threads",
        json={
            "snapshot_id": s1,
            "thread_key": "debate-review-test",
            "title": "Возвращение дискуссии",
            "memberships": [
                {"message_id": l1[3][0], "episode_index": 1, "transition_kind": "qualification"},
                {"message_id": l1[8][0], "episode_index": 2, "transition_kind": "distinction"},
            ],
            "links": [
                {
                    "source_message_id": l1[8][0],
                    "target_message_id": l1[3][0],
                    "link_kind": "cross_episode_continuation",
                    "evidence_rationale": "Предполагаемая связь между эпизодами.",
                }
            ],
        },
    ).json()
    assert v1["version"] == 1
    assert v1["links"][0]["review_status"] == "provisional"
    link_id = v1["links"][0]["id"]

    # Create a live 'idea' interpretation consuming this continuing_thread version!
    ev = client.post(
        f"/api/corpora/{corpus.id}/evidence-sets",
        json={
            "snapshot_id": s1,
            "title": "Опоры спора",
            "items": [
                {"message_id": l1[8][0], "revision_id": l1[8][1], "role": "support"}
            ],
        },
    ).json()
    interp = client.post(
        f"/api/corpora/{corpus.id}/interpretations",
        json={
            "interpretation_key": "idea-return-claim",
            "snapshot_id": s1,
            "evidence_set_id": ev["id"],
            "lens": "intellectual",
            "subject_type": "idea",
            "subject_id": "debate-review-test",
            "claim": "В феврале дискуссия вернулась с новым методологическим различением.",
            "scope_statement": "Снимок S1, ветка debate-review-test v1.",
            "consumed_dependencies": [
                {
                    "dependency_type": "continuing_thread",
                    "dependency_key": "debate-review-test",
                    "version_hash": v1["content_hash"],
                }
            ],
        },
    )
    assert interp.status_code == 201, interp.text

    # Reject the cross-episode link -> creates immutable v2 AND invalidates dependent live claim!
    v2_res = client.post(
        f"/api/corpora/{corpus.id}/threads/{v1['id']}/links/{link_id}/review",
        json={
            "decision": "rejected",
            "reviewer": "curator-anna",
            "reason": "Связь не подтверждена источником.",
            "expected_version": 1,
        },
    )
    assert v2_res.status_code == 201, v2_res.text
    v2 = v2_res.json()
    assert v2["version"] == 2
    assert v2["predecessor_id"] == v1["id"]
    assert v2["links"][0]["review_status"] == "rejected"
    assert v2["links"][0]["reviewer"] == "curator-anna"

    # Pinned v1 still replays verbatim as provisional!
    v1_replay = client.get(
        f"/api/corpora/{corpus.id}/ideas/debate-review-test", params={"version": 1}
    ).json()
    assert v1_replay["version"] == 1
    assert v1_replay["links"][0]["review_status"] == "provisional"

    # Live interpretation on 'idea' now shows pending_review atomically!
    live_idea = v2["live_claims"]["items"][0]
    assert live_idea["live_status"] == "pending_review"
    assert "не подтверждена" in (live_idea["invalidation_reason"] or "")

    # Reviewing stale v1 again returns 409!
    stale = client.post(
        f"/api/corpora/{corpus.id}/threads/{v1['id']}/links/{link_id}/review",
        json={"decision": "accepted", "reviewer": "late-reviewer"},
    )
    assert stale.status_code == 409


def test_continuing_thread_rejects_cross_corpus_and_out_of_snapshot_messages(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, _other, _store, s1, l1, _so, lo = _build_atlas_fixture(db_session, tmp_path)
    client = _make_client(db_session)

    # Foreign corpus message rejected with 422
    bad_foreign = client.post(
        f"/api/corpora/{corpus.id}/threads",
        json={
            "snapshot_id": s1,
            "thread_key": "bad-foreign",
            "title": "Утечка",
            "memberships": [{"message_id": lo[100][0]}],
        },
    )
    assert bad_foreign.status_code == 422

    # Duplicate message in same thread rejected with 422
    bad_dup = client.post(
        f"/api/corpora/{corpus.id}/threads",
        json={
            "snapshot_id": s1,
            "thread_key": "bad-dup",
            "title": "Дубликат",
            "memberships": [{"message_id": l1[1][0]}, {"message_id": l1[1][0]}],
        },
    )
    assert bad_dup.status_code == 422

    # Wrong revision ID for message rejected with 409
    bad_rev = client.post(
        f"/api/corpora/{corpus.id}/threads",
        json={
            "snapshot_id": s1,
            "thread_key": "bad-rev",
            "title": "Чужая ревизия",
            "memberships": [{"message_id": l1[1][0], "revision_id": l1[2][1]}],
        },
    )
    assert bad_rev.status_code == 409


def test_continuing_thread_excludes_unresolved_senders_from_person_aggregates(
    db_session: Session, tmp_path: Path
) -> None:
    corpus = Corpus(name="Неизвестный автор", language="ru")
    db_session.add(corpus)
    db_session.commit()
    store = ContentAddressedStore(tmp_path / "objects_unres")
    s1 = _ingest(
        db_session,
        corpus,
        store,
        [
            {
                "id": 1,
                "type": "message",
                "date": "2025-01-01T09:00:00+00:00",
                "from": "Анна",
                "from_id": "u1",
                "text": "Известный участник начинает тему.",
            },
            {
                "id": 2,
                "type": "message",
                "date": "2025-01-01T09:05:00+00:00",
                "text": "Реплика без идентификатора отправителя.",
            },
        ],
    )
    l1 = _lookup(db_session, s1)
    client = _make_client(db_session)
    res = client.post(
        f"/api/corpora/{corpus.id}/threads",
        json={
            "snapshot_id": s1,
            "thread_key": "unres-thread",
            "title": "С неизвестным автором",
            "memberships": [
                {"message_id": l1[1][0], "transition_kind": "first_observed"},
                {"message_id": l1[2][0], "transition_kind": "objection"},
            ],
        },
    )
    assert res.status_code == 201, res.text
    body = res.json()
    turn_2 = next(t for t in body["turns"] if t["message_id"] == l1[2][0])
    assert turn_2["sender_identity_status"] == "unresolved"
    assert turn_2["sender_id"] is None
    # Unresolved sender is excluded from person-level aggregates!
    assert [p["display_name"] for p in body["participant_contributions"]] == ["Анна"]


def test_continuing_thread_idempotency_replay_and_conflict(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, _other, _store, s1, l1, _so, _lo = _build_atlas_fixture(db_session, tmp_path)
    client = _make_client(db_session)
    payload = {
        "snapshot_id": s1,
        "thread_key": "idem-thread",
        "title": "Идемпотентная ветка",
        "memberships": [{"message_id": l1[1][0]}],
        "idempotency_key": "thread-idem-1",
    }
    first = client.post(f"/api/corpora/{corpus.id}/threads", json=payload)
    second = client.post(f"/api/corpora/{corpus.id}/threads", json=payload)
    assert first.status_code == 201 and second.status_code == 201
    assert first.json()["id"] == second.json()["id"]

    conflict = client.post(
        f"/api/corpora/{corpus.id}/threads",
        json={**payload, "title": "Другое название"},
    )
    assert conflict.status_code == 409


def test_relationship_atlas_directed_engagement_separated_from_expressed_alignment(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, _other, _store, s1, l1, _so, _lo = _build_atlas_fixture(db_session, tmp_path)
    parts = _participants_by_name(db_session, corpus.id)
    anna, boris = parts["Анна"], parts["Борис"]
    client = _make_client(db_session)

    # Add a completed DiscourseRelation (objection: Boris -> Anna on msg2 -> msg1)
    run = AnalysisRun(
        snapshot_id=s1,
        run_type="conversation-graph",
        status="completed",
        progress=1.0,
        configuration={},
    )
    db_session.add(run)
    db_session.flush()
    ann = Annotation(
        snapshot_id=s1,
        run_id=run.id,
        object_type="message_pair",
        object_id=l1[2][0],
        kind="discourse_relation",
        value={"relation_type": "CONTRADICTS", "target_message_id": l1[1][0]},
        evidence=[],
        status="confirmed",
        alternatives=[],
        provenance={},
    )
    db_session.add(ann)
    db_session.flush()
    db_session.add(
        DiscourseRelation(
            snapshot_id=s1,
            run_id=run.id,
            source_message_id=l1[2][0],
            target_message_id=l1[1][0],
            source_revision_id=l1[2][1],
            target_revision_id=l1[1][1],
            relation_type="CONTRADICTS",
            annotation_id=ann.id,
            scoring_method="rules-ru-v1",
            raw_score=0.9,
            status="confirmed",
        )
    )
    db_session.commit()

    # Also add a continuing thread with an endorsement (Anna -> Boris on msg9 -> msg8)
    # and a qualification (Anna -> Boris on msg3 -> msg2)
    client.post(
        f"/api/corpora/{corpus.id}/threads",
        json={
            "snapshot_id": s1,
            "thread_key": "debate-evidence-pair",
            "title": "Спор о доказательствах",
            "memberships": [
                {"message_id": l1[1][0], "episode_index": 1, "transition_kind": "first_observed"},
                {"message_id": l1[2][0], "episode_index": 1, "transition_kind": "objection"},
                {"message_id": l1[3][0], "episode_index": 1, "transition_kind": "qualification"},
                {"message_id": l1[8][0], "episode_index": 2, "transition_kind": "distinction"},
                {"message_id": l1[9][0], "episode_index": 2, "transition_kind": "endorsement"},
            ],
            "links": [
                {
                    "source_message_id": l1[3][0],
                    "target_message_id": l1[2][0],
                    "link_kind": "native_reply",
                },
                {
                    "source_message_id": l1[9][0],
                    "target_message_id": l1[8][0],
                    "link_kind": "native_reply",
                },
            ],
        },
    )

    # Symmetry check: /relationships/a/b == /relationships/b/a with identical canonical pair_key
    ab = client.get(f"/api/corpora/{corpus.id}/relationships/{anna.id}/{boris.id}")
    ba = client.get(f"/api/corpora/{corpus.id}/relationships/{boris.id}/{anna.id}")
    assert ab.status_code == 200 and ba.status_code == 200
    body = ab.json()
    assert body["pair_key"] == ba.json()["pair_key"] == canonical_pair_key(anna.id, boris.id)
    assert body["interaction_status"] == "observed"

    # Engagement: 4 directed native replies (msg2->1 B->A, msg3->2 A->B, msg5->3 B->A, msg9->8 A->B)
    eng = body["engagement"]
    assert eng["total_directed_replies"] == 4
    assert eng["a_to_b_replies"] + eng["b_to_a_replies"] == 4
    assert eng["sustained_exchange_count"] >= 1
    assert eng["substantive_turn_count"] == 4

    # Expressed alignment is SEPARATED into agreeing, disagreeing, and uncertain/repair!
    align = body["expressed_alignment"]
    assert align["status"] == "observed"
    assert align["agreeing_count"] == 1
    assert align["disagreeing_count"] == 1
    assert align["uncertain_or_repair_count"] == 1

    # Broader baseline reports full-snapshot totals for both participants
    assert body["baseline"]["a_total_messages"] >= 3
    assert body["baseline"]["b_total_messages"] >= 3

    # Pairs roster lists (Анна, Борис) at top
    listed = client.get(f"/api/corpora/{corpus.id}/relationships")
    assert listed.status_code == 200
    assert any(p["pair_key"] == body["pair_key"] for p in listed.json()["pairs"])


def test_relationship_atlas_topic_filter_updates_denominators_and_triad_context(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, _other, _store, s1, l1, _so, _lo = _build_atlas_fixture(db_session, tmp_path)
    parts = _participants_by_name(db_session, corpus.id)
    anna, boris = parts["Анна"], parts["Борис"]
    client = _make_client(db_session)

    # Topic thread covering ONLY Episode 2 (msg8, msg9, msg10 -> 1 reply A->B)
    client.post(
        f"/api/corpora/{corpus.id}/threads",
        json={
            "snapshot_id": s1,
            "thread_key": "feb-return-only",
            "title": "Февральское возвращение",
            "memberships": [
                {"message_id": l1[8][0], "episode_index": 1, "transition_kind": "distinction"},
                {"message_id": l1[9][0], "episode_index": 1, "transition_kind": "endorsement"},
                {
                    "message_id": l1[10][0],
                    "episode_index": 1,
                    "transition_kind": "unresolved_branch",
                },
            ],
        },
    )

    full = client.get(f"/api/corpora/{corpus.id}/relationships/{anna.id}/{boris.id}").json()
    assert full["engagement"]["total_directed_replies"] == 4
    # Vera (id=4 replied to id=3, id=6 replied to id=5, id=10 replied to id=8) appears as triad!
    assert any(t["third_participant_name"] == "Вера" for t in full["triad_episodes"])

    filtered = client.get(
        f"/api/corpora/{corpus.id}/relationships/{anna.id}/{boris.id}",
        params={"topic_thread_key": "feb-return-only"},
    ).json()
    assert filtered["topic_thread_key"] == "feb-return-only"
    assert filtered["engagement"]["total_directed_replies"] == 1
    assert filtered["interaction_status"] == "sparse"
    # Baseline still reflects full-snapshot denominators honestly
    assert filtered["baseline"]["a_full_snapshot_to_b_replies"] + filtered["baseline"][
        "b_full_snapshot_to_a_replies"
    ] == 4


def test_relationship_atlas_sparse_absent_and_unavailable_stance(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, _other, _store, s1, _l1, _so, _lo = _build_atlas_fixture(db_session, tmp_path)
    parts = _participants_by_name(db_session, corpus.id)
    anna, dmitry, vera = parts["Анна"], parts["Дмитрий"], parts["Вера"]
    client = _make_client(db_session)

    # Anna <-> Dmitry: zero direct replies
    none_res = client.get(f"/api/corpora/{corpus.id}/relationships/{anna.id}/{dmitry.id}").json()
    assert none_res["interaction_status"] == "none"
    assert none_res["engagement"]["total_directed_replies"] == 0
    assert none_res["expressed_alignment"]["status"] == "unavailable"
    assert "не обнаружено" in none_res["availability_note"]

    # Anna <-> Vera: 1 direct reply (msg4 -> msg3), no stance annotations
    sparse_res = client.get(f"/api/corpora/{corpus.id}/relationships/{anna.id}/{vera.id}").json()
    assert sparse_res["interaction_status"] == "sparse"
    assert sparse_res["engagement"]["total_directed_replies"] == 1
    assert sparse_res["expressed_alignment"]["status"] == "unavailable"
    assert "вовлечённость" in sparse_res["expressed_alignment"]["note"]


def test_relationship_atlas_rejects_self_pair_and_foreign_corpus_participants(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, other, _store, _s1, _l1, _so, _lo = _build_atlas_fixture(db_session, tmp_path)
    parts = _participants_by_name(db_session, corpus.id)
    other_parts = _participants_by_name(db_session, other.id)
    anna = parts["Анна"]
    foreign = other_parts["Чужой"]
    client = _make_client(db_session)

    assert (
        client.get(f"/api/corpora/{corpus.id}/relationships/{anna.id}/{anna.id}").status_code == 422
    )
    assert (
        client.get(f"/api/corpora/{corpus.id}/relationships/{anna.id}/{foreign.id}").status_code
        == 404
    )


def test_pair_and_idea_live_claims_validation_and_canonical_key_enforcement(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, _other, _store, s1, l1, _so, _lo = _build_atlas_fixture(db_session, tmp_path)
    parts = _participants_by_name(db_session, corpus.id)
    anna, boris = parts["Анна"], parts["Борис"]
    pkey = canonical_pair_key(anna.id, boris.id)
    a_id, b_id = pkey.split(":")
    reversed_key = f"{b_id}:{a_id}"
    client = _make_client(db_session)

    ev = client.post(
        f"/api/corpora/{corpus.id}/evidence-sets",
        json={
            "snapshot_id": s1,
            "title": "Парные опоры",
            "items": [{"message_id": l1[2][0], "revision_id": l1[2][1], "role": "support"}],
        },
    ).json()

    # Non-canonical b:a key rejected with 422
    bad_key = client.post(
        f"/api/corpora/{corpus.id}/interpretations",
        json={
            "interpretation_key": "bad-pair-order",
            "snapshot_id": s1,
            "evidence_set_id": ev["id"],
            "lens": "relational",
            "subject_type": "pair",
            "subject_id": reversed_key,
            "claim": "Неверный порядок ключа.",
            "scope_statement": "Тест.",
        },
    )
    assert bad_key.status_code == 422

    # Valid canonical key + pair_baseline comparison surfaces cleanly on pair atlas
    cmp_res = client.post(
        f"/api/corpora/{corpus.id}/comparisons",
        json={
            "snapshot_id": s1,
            "question": "Отвечает ли Борис Анне подробнее, чем в среднем по чату?",
            "comparison_kind": "pair_baseline",
            "unit": "substantive_reply_rate",
            "before_label": "Прочие собеседники",
            "after_label": "С Анной",
            "before_strata": [
                {"stratum_key": "general", "label": "Общие темы", "eligible": 10, "confirmed": 4}
            ],
            "after_strata": [
                {"stratum_key": "general", "label": "Общие темы", "eligible": 4, "confirmed": 4}
            ],
            "evidence_set_id": ev["id"],
        },
    )
    assert cmp_res.status_code == 201, cmp_res.text

    good = client.post(
        f"/api/corpora/{corpus.id}/interpretations",
        json={
            "interpretation_key": "pair-anna-boris-disagree-constructively",
            "snapshot_id": s1,
            "evidence_set_id": ev["id"],
            "comparison_id": cmp_res.json()["id"],
            "lens": "relational",
            "subject_type": "pair",
            "subject_id": pkey,
            "claim": (
                "Анна и Борис спорят по стандартам, но продолжают развивать аргументы друг друга."
            ),
            "scope_statement": "Снимок S1, пара Анна–Борис.",
        },
    )
    assert good.status_code == 201, good.text

    pair_view = client.get(f"/api/corpora/{corpus.id}/relationships/{anna.id}/{boris.id}").json()
    assert len(pair_view["live_claims"]["items"]) == 1
    assert len(pair_view["baseline"]["pair_baseline_comparisons"]) == 1

    # Unrelated pair (Anna, Dmitry) MUST NOT see Anna-Boris's pair_baseline comparison!
    dmitry = parts["Дмитрий"]
    other_pair = client.get(f"/api/corpora/{corpus.id}/relationships/{anna.id}/{dmitry.id}").json()
    assert other_pair["baseline"]["pair_baseline_comparisons"] == []


def test_p21_diff_and_refresh_human_review_strengthened_and_weakened(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, _other, _store, s1, l1, _so, _lo = _build_atlas_fixture(db_session, tmp_path)
    client = _make_client(db_session)

    ev = client.post(
        f"/api/corpora/{corpus.id}/evidence-sets",
        json={
            "snapshot_id": s1,
            "title": "Опоры P2.1",
            "items": [{"message_id": l1[1][0], "revision_id": l1[1][1], "role": "support"}],
        },
    ).json()
    rev1 = client.post(
        f"/api/corpora/{corpus.id}/interpretations",
        json={
            "interpretation_key": "p21-claim-review",
            "snapshot_id": s1,
            "evidence_set_id": ev["id"],
            "lens": "intellectual",
            "subject_type": "group",
            "claim": "Группа придерживается единого стандарта доказательств.",
            "scope_statement": "Снимок S1.",
        },
    ).json()
    saved = client.post(
        f"/api/corpora/{corpus.id}/saved-investigations",
        json={
            "title": "Расследование P2.1",
            "question": "Един ли стандарт доказательств в группе?",
            "pinned_snapshot_id": s1,
            "pinned_interpretation_revision_ids": [rev1["revision"]["id"]],
        },
    ).json()

    # Initially unchanged
    diff0 = client.get(f"/api/corpora/{corpus.id}/saved-investigations/{saved['id']}/diff").json()
    assert diff0["has_changes"] is False
    assert diff0["claims"][0]["change_status"] == "unchanged"
    assert diff0["claims"][0]["cause_category"] == "none"

    # Human review challenge with 'support' (no new snapshot!) -> strengthened
    client.post(
        f"/api/corpora/{corpus.id}/interpretations/{rev1['revision']['id']}/challenges",
        json={
            "outcome": "support",
            "rationale": "Дополнительный пример подтвердил наблюдение.",
            "reviewer": "reviewer-1",
        },
    )
    diff1 = client.get(f"/api/corpora/{corpus.id}/saved-investigations/{saved['id']}/diff").json()
    assert diff1["claims"][0]["change_status"] == "strengthened"
    assert diff1["claims"][0]["cause_category"] == "human_review"

    # Now a narrower_wording challenge + supersede to v2 -> weakened, refreshable on S1!
    ch2 = client.post(
        f"/api/corpora/{corpus.id}/interpretations/{rev1['revision']['id']}/challenges",
        json={
            "outcome": "narrower_wording",
            "rationale": "В практических вопросах личный опыт принимается чаще.",
            "reviewer": "reviewer-2",
            "create_superseding_revision": True,
            "updated_claim": "Стандарт различается: для теории ждут работы, для практики — кейсы.",
            "updated_status": "narrowed",
        },
    )
    assert ch2.status_code == 201, ch2.text
    diff2 = client.get(f"/api/corpora/{corpus.id}/saved-investigations/{saved['id']}/diff").json()
    assert diff2["claims"][0]["change_status"] == "weakened"
    assert diff2["claims"][0]["cause_category"] == "human_review"
    assert diff2["claims"][0]["latest_version"] == 2

    # Refresh persists a NEW SavedInvestigation pinned to v2 while original still replays v1!
    ref = client.post(
        f"/api/corpora/{corpus.id}/saved-investigations/{saved['id']}/refresh",
        json={"target_snapshot_id": s1},
    )
    assert ref.status_code == 201, ref.text
    ref_body = ref.json()
    assert ref_body["original_investigation_id"] == saved["id"]
    new_inv = ref_body["refreshed_investigation"]
    assert new_inv["id"] != saved["id"]
    assert new_inv["pinned_revisions"][0]["revision"]["version"] == 2
    assert new_inv["scope"]["refreshed_from_investigation_id"] == saved["id"]

    # Original SavedInvestigation still replays v1 intact!
    orig_replay = client.get(
        f"/api/corpora/{corpus.id}/saved-investigations/{saved['id']}"
    ).json()
    assert orig_replay["pinned_revisions"][0]["revision"]["version"] == 1
    assert "единого стандарта" in orig_replay["pinned_revisions"][0]["revision"]["claim"]


def test_p21_diff_and_refresh_new_snapshot_with_edited_anchor_and_supersede(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, _other, store, s1, l1, _so, _lo = _build_atlas_fixture(db_session, tmp_path)
    client = _make_client(db_session)

    ev1 = client.post(
        f"/api/corpora/{corpus.id}/evidence-sets",
        json={
            "snapshot_id": s1,
            "title": "Опоры S1",
            "items": [{"message_id": l1[1][0], "revision_id": l1[1][1], "role": "support"}],
        },
    ).json()
    rev1 = client.post(
        f"/api/corpora/{corpus.id}/interpretations",
        json={
            "interpretation_key": "p21-snap-claim",
            "snapshot_id": s1,
            "evidence_set_id": ev1["id"],
            "lens": "historical",
            "subject_type": "group",
            "claim": "Формулировка вопроса в январе оставалась стабильной.",
            "scope_statement": "Снимок S1.",
        },
    ).json()
    saved = client.post(
        f"/api/corpora/{corpus.id}/saved-investigations",
        json={
            "title": "Историческая проверка",
            "question": "Менялась ли исходная формулировка?",
            "pinned_snapshot_id": s1,
            "pinned_interpretation_revision_ids": [rev1["revision"]["id"]],
        },
    ).json()

    # Import S2: edits message #1 AND adds message #11!
    s2 = _ingest(
        db_session,
        corpus,
        store,
        [
            {
                "id": 1,
                "type": "message",
                "date": "2025-01-01T09:00:00+00:00",
                "edited": "2025-03-01T10:00:00+00:00",
                "from": "Анна",
                "from_id": "user1",
                "text": "Какие источники считать убедительными (уточнённая версия после правки)?",
            },
            {
                "id": 11,
                "type": "message",
                "date": "2025-03-02T10:00:00+00:00",
                "from": "Борис",
                "from_id": "user2",
                "text": "Новая реплика марта.",
            },
        ],
    )
    l2 = _lookup(db_session, s2)

    diff = client.get(
        f"/api/corpora/{corpus.id}/saved-investigations/{saved['id']}/diff",
        params={"target_snapshot_id": s2},
    ).json()
    assert diff["snapshot_changed"] is True
    assert diff["claims"][0]["change_status"] == "snapshot_expanded"
    assert diff["claims"][0]["cause_category"] == "new_snapshot"
    assert l1[1][0] in diff["claims"][0]["edited_anchor_message_ids"]
    assert diff["claims"][0]["ready_for_target_snapshot"] is False

    # Refreshing onto S2 before authoring S2 revision fails cleanly with 409!
    blocked = client.post(
        f"/api/corpora/{corpus.id}/saved-investigations/{saved['id']}/refresh",
        json={"target_snapshot_id": s2},
    )
    assert blocked.status_code == 409

    # Author S2 evidence set + superseding v2 on S2 -> refresh onto S2 now succeeds!
    ev2 = client.post(
        f"/api/corpora/{corpus.id}/evidence-sets",
        json={
            "snapshot_id": s2,
            "title": "Опоры S2",
            "items": [{"message_id": l2[1][0], "revision_id": l2[1][1], "role": "support"}],
        },
    ).json()
    rev2 = client.post(
        f"/api/corpora/{corpus.id}/interpretations/p21-snap-claim/supersede",
        json={
            "predecessor_revision_id": rev1["revision"]["id"],
            "snapshot_id": s2,
            "evidence_set_id": ev2["id"],
            "claim": "В марте автор отредактировал исходную формулировку вопроса.",
            "scope_statement": "Снимок S2.",
        },
    )
    assert rev2.status_code == 201, rev2.text

    ref_s2 = client.post(
        f"/api/corpora/{corpus.id}/saved-investigations/{saved['id']}/refresh",
        json={"target_snapshot_id": s2},
    )
    assert ref_s2.status_code == 201, ref_s2.text
    assert ref_s2.json()["refreshed_investigation"]["pinned_snapshot_id"] == s2
    assert ref_s2.json()["diff"]["claims"][0]["change_status"] == "superseded"


def test_p21_diff_detects_dependency_invalidation_from_thread_link_review(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, _other, _store, s1, l1, _so, _lo = _build_atlas_fixture(db_session, tmp_path)
    client = _make_client(db_session)

    th = client.post(
        f"/api/corpora/{corpus.id}/threads",
        json={
            "snapshot_id": s1,
            "thread_key": "p21-thread-dep",
            "title": "Зависимая ветка",
            "memberships": [{"message_id": l1[3][0]}, {"message_id": l1[8][0]}],
            "links": [
                {
                    "source_message_id": l1[8][0],
                    "target_message_id": l1[3][0],
                    "link_kind": "cross_episode_continuation",
                }
            ],
        },
    ).json()
    ev = client.post(
        f"/api/corpora/{corpus.id}/evidence-sets",
        json={
            "snapshot_id": s1,
            "title": "Опоры ветки",
            "items": [{"message_id": l1[8][0], "revision_id": l1[8][1], "role": "support"}],
        },
    ).json()
    rev = client.post(
        f"/api/corpora/{corpus.id}/interpretations",
        json={
            "interpretation_key": "p21-dep-claim",
            "snapshot_id": s1,
            "evidence_set_id": ev["id"],
            "lens": "intellectual",
            "subject_type": "idea",
            "subject_id": "p21-thread-dep",
            "claim": "Февральская реплика продолжает январский спор.",
            "scope_statement": "Снимок S1.",
            "consumed_dependencies": [
                {
                    "dependency_type": "continuing_thread",
                    "dependency_key": "p21-thread-dep",
                    "version_hash": th["content_hash"],
                }
            ],
        },
    ).json()
    saved = client.post(
        f"/api/corpora/{corpus.id}/saved-investigations",
        json={
            "title": "Зависимое расследование",
            "question": "Продолжает ли февральская реплика спор?",
            "pinned_snapshot_id": s1,
            "pinned_interpretation_revision_ids": [rev["revision"]["id"]],
        },
    ).json()

    # Reviewing the thread link invalidates the claim -> P2.1 diff flags invalidated_pending_review
    client.post(
        f"/api/corpora/{corpus.id}/threads/{th['id']}/links/{th['links'][0]['id']}/review",
        json={"decision": "accepted", "reviewer": "curator"},
    )
    diff = client.get(f"/api/corpora/{corpus.id}/saved-investigations/{saved['id']}/diff").json()
    assert diff["claims"][0]["change_status"] == "invalidated_pending_review"
    assert diff["claims"][0]["invalidation_event_id"] is not None


def test_immutability_guards_block_continuing_thread_mutation_and_deletion(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, _other, _store, s1, l1, _so, _lo = _build_atlas_fixture(db_session, tmp_path)
    client = _make_client(db_session)
    created = client.post(
        f"/api/corpora/{corpus.id}/threads",
        json={
            "snapshot_id": s1,
            "thread_key": "immutable-thread",
            "title": "Неизменяемая ветка",
            "memberships": [{"message_id": l1[1][0]}, {"message_id": l1[2][0]}],
            "links": [
                {
                    "source_message_id": l1[2][0],
                    "target_message_id": l1[1][0],
                    "link_kind": "native_reply",
                }
            ],
        },
    ).json()

    thread_row = db_session.get(ContinuingThread, created["id"])
    assert thread_row is not None
    thread_row.title = "Подмена"
    with pytest.raises(ValueError, match="immutable"):
        db_session.flush()
    db_session.rollback()

    member_row = db_session.scalar(
        select(ContinuingThreadMembership).where(
            ContinuingThreadMembership.thread_id == created["id"]
        )
    )
    assert member_row is not None
    member_row.branch_label = "tampered"
    with pytest.raises(ValueError, match="immutable"):
        db_session.flush()
    db_session.rollback()

    link_row = db_session.scalar(
        select(ContinuingThreadLink).where(ContinuingThreadLink.thread_id == created["id"])
    )
    assert link_row is not None
    db_session.delete(link_row)
    with pytest.raises(ValueError, match="immutable"):
        db_session.flush()
    db_session.rollback()


def test_pair_atlas_real_conversation_graph_labels_reject_filtering_and_dedup(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, _other, _store, s1, l1, _so, _lo = _build_atlas_fixture(db_session, tmp_path)
    parts = _participants_by_name(db_session, corpus.id)
    anna, boris = parts["Анна"], parts["Борис"]
    client = _make_client(db_session)

    # Older completed run (should be superseded by latest completed run)
    old_run = AnalysisRun(
        snapshot_id=s1,
        run_type="conversation-graph",
        status="completed",
        progress=1.0,
        configuration={"v": 1},
    )
    new_run = AnalysisRun(
        snapshot_id=s1,
        run_type="conversation-graph",
        status="completed",
        progress=1.0,
        configuration={"v": 2},
    )
    db_session.add_all([old_run, new_run])
    db_session.flush()

    def _add_rel(run_id: str, src_idx: int, tgt_idx: int, rel_type: str, status: str) -> None:
        ann = Annotation(
            snapshot_id=s1,
            run_id=run_id,
            object_type="message_pair",
            object_id=l1[src_idx][0],
            kind="discourse_relation",
            value={"relation_type": rel_type, "target_message_id": l1[tgt_idx][0]},
            evidence=[],
            status=status,
            alternatives=[],
            provenance={},
        )
        db_session.add(ann)
        db_session.flush()
        db_session.add(
            DiscourseRelation(
                snapshot_id=s1,
                run_id=run_id,
                source_message_id=l1[src_idx][0],
                target_message_id=l1[tgt_idx][0],
                source_revision_id=l1[src_idx][1],
                target_revision_id=l1[tgt_idx][1],
                relation_type=rel_type,
                annotation_id=ann.id,
                scoring_method="rules-ru-v1",
                raw_score=0.8,
                status=status,
            )
        )

    # Old run has a duplicate REJECTS that must NOT double-count
    _add_rel(old_run.id, 2, 1, "REJECTS", "provisional")
    # Latest run emits real ConversationGraphService labels:
    # REJECTS (disagree), ACCEPTS (agree), ANSWERS (neutral -> excluded!),
    # CONTRASTS with status='rejected' (excluded!)
    _add_rel(new_run.id, 2, 1, "REJECTS", "provisional")
    _add_rel(new_run.id, 9, 8, "ACCEPTS", "provisional")
    _add_rel(new_run.id, 3, 2, "ANSWERS", "provisional")
    _add_rel(new_run.id, 5, 3, "CONTRASTS", "rejected")
    db_session.commit()

    # Also create TWO interleaved threads both marking msg2 as an objection -> must dedup to 1!
    for key in ("dedup-t1", "dedup-t2"):
        client.post(
            f"/api/corpora/{corpus.id}/threads",
            json={
                "snapshot_id": s1,
                "thread_key": key,
                "title": key,
                "memberships": [
                    {"message_id": l1[1][0], "transition_kind": "first_observed"},
                    {"message_id": l1[2][0], "transition_kind": "objection"},
                ],
                "links": [
                    {
                        "source_message_id": l1[2][0],
                        "target_message_id": l1[1][0],
                        "link_kind": "native_reply",
                    }
                ],
            },
        )

    pair = client.get(f"/api/corpora/{corpus.id}/relationships/{anna.id}/{boris.id}").json()
    align = pair["expressed_alignment"]
    assert align["status"] == "observed"
    assert align["agreeing_count"] == 1
    assert align["agreeing_episodes"][0]["relation_type"] == "ACCEPTS"
    assert align["disagreeing_count"] == 1
    assert align["disagreeing_episodes"][0]["relation_type"] == "REJECTS"
    # Neutral ANSWERS and rejected CONTRASTS do NOT appear in uncertain_or_repair!
    assert align["uncertain_or_repair_count"] == 0


def test_thread_review_idempotent_retry_create_v2_invalidation_and_list_gap_parity(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, _other, _store, s1, l1, _so, _lo = _build_atlas_fixture(db_session, tmp_path)
    client = _make_client(db_session)

    # 1. Two-episode thread WITHOUT links -> list_threads still detects the 45-day gap!
    th_no_link = client.post(
        f"/api/corpora/{corpus.id}/threads",
        json={
            "snapshot_id": s1,
            "thread_key": "gap-without-links",
            "title": "Разрыв без явных связей",
            "memberships": [
                {"message_id": l1[1][0], "episode_index": 1, "transition_kind": "first_observed"},
                {"message_id": l1[8][0], "episode_index": 2, "transition_kind": "distinction"},
            ],
        },
    ).json()
    listed = {
        t["thread_key"]: t
        for t in client.get(f"/api/corpora/{corpus.id}/threads", params={"snapshot_id": s1}).json()
    }
    assert listed["gap-without-links"]["has_long_gap"] is True
    assert listed["gap-without-links"]["max_gap_hours"] > 1000.0
    assert th_no_link["episodes"][1]["is_long_gap"] is True

    # 2. Idempotent retry on review_thread_link replays v2 cleanly (never 409 stale_thread_version!)
    v1 = client.post(
        f"/api/corpora/{corpus.id}/threads",
        json={
            "snapshot_id": s1,
            "thread_key": "idem-review-thread",
            "title": "Идемпотентная проверка связи",
            "memberships": [
                {"message_id": l1[1][0], "episode_index": 1},
                {"message_id": l1[8][0], "episode_index": 1},
            ],
            "links": [
                {
                    "source_message_id": l1[8][0],
                    "target_message_id": l1[1][0],
                    "link_kind": "cross_episode_continuation",
                }
            ],
        },
    ).json()
    link_id = v1["links"][0]["id"]
    rev_payload = {
        "decision": "rejected",
        "reviewer": "retry-curator",
        "idempotency_key": "link-review-retry-1",
    }
    r1 = client.post(
        f"/api/corpora/{corpus.id}/threads/{v1['id']}/links/{link_id}/review",
        json=rev_payload,
    )
    r2 = client.post(
        f"/api/corpora/{corpus.id}/threads/{v1['id']}/links/{link_id}/review",
        json=rev_payload,
    )
    assert r1.status_code == 201 and r2.status_code == 201
    assert r1.json()["id"] == r2.json()["id"]
    assert r2.json()["version"] == 2

    # Rejected single-episode link is excluded from list_threads max_gap_hours!
    listed2 = {
        t["thread_key"]: t
        for t in client.get(f"/api/corpora/{corpus.id}/threads", params={"snapshot_id": s1}).json()
    }
    assert listed2["idem-review-thread"]["has_long_gap"] is False
    assert listed2["idem-review-thread"]["max_gap_hours"] == 0.0

    # 3. Calling create_thread on an existing thread_key invalidates live claims consuming v1!
    ev = client.post(
        f"/api/corpora/{corpus.id}/evidence-sets",
        json={
            "snapshot_id": s1,
            "title": "Опоры ветки v1",
            "items": [{"message_id": l1[8][0], "revision_id": l1[8][1], "role": "support"}],
        },
    ).json()
    client.post(
        f"/api/corpora/{corpus.id}/interpretations",
        json={
            "interpretation_key": "claim-on-create-v2",
            "snapshot_id": s1,
            "evidence_set_id": ev["id"],
            "lens": "intellectual",
            "subject_type": "idea",
            "subject_id": "gap-without-links",
            "claim": "Вывод по версии 1 ветки.",
            "scope_statement": "S1.",
            "consumed_dependencies": [
                {
                    "dependency_type": "continuing_thread",
                    "dependency_key": "gap-without-links",
                    "version_hash": th_no_link["content_hash"],
                }
            ],
        },
    )
    v2_create = client.post(
        f"/api/corpora/{corpus.id}/threads",
        json={
            "snapshot_id": s1,
            "thread_key": "gap-without-links",
            "title": "Разрыв без явных связей",
            "debate_category": "value",
            "memberships": [
                {"message_id": l1[1][0], "episode_index": 1, "transition_kind": "first_observed"},
                {"message_id": l1[8][0], "episode_index": 2, "transition_kind": "distinction"},
            ],
        },
    )
    assert v2_create.status_code == 201
    assert v2_create.json()["version"] == 2
    assert v2_create.json()["live_claims"]["items"][0]["live_status"] == "pending_review"


def test_p21_absent_search_target_snapshot_scoping_title_bound_and_challenge_precedence(
    db_session: Session, tmp_path: Path
) -> None:
    corpus, _other, store, s1, l1, _so, _lo = _build_atlas_fixture(db_session, tmp_path)
    parts = _participants_by_name(db_session, corpus.id)
    anna, boris = parts["Анна"], parts["Борис"]
    pkey = canonical_pair_key(anna.id, boris.id)
    client = _make_client(db_session)

    # 1. absent_search item (message_id=None) + stripped subject_id + long 235-char title + extra ev
    ev_absent = client.post(
        f"/api/corpora/{corpus.id}/evidence-sets",
        json={
            "snapshot_id": s1,
            "title": "Пустой поиск",
            "items": [{"role": "absent_search", "note": "Поиск по архиву не дал совпадений."}],
        },
    ).json()
    ev_extra = client.post(
        f"/api/corpora/{corpus.id}/evidence-sets",
        json={
            "snapshot_id": s1,
            "title": "Доп. опора",
            "items": [{"message_id": l1[1][0], "revision_id": l1[1][1], "role": "context"}],
        },
    ).json()
    rev1 = client.post(
        f"/api/corpora/{corpus.id}/interpretations",
        json={
            "interpretation_key": "p21-edge-claim",
            "snapshot_id": s1,
            "evidence_set_id": ev_absent["id"],
            "lens": "relational",
            "subject_type": "pair",
            "subject_id": f"  {pkey}  ",
            "claim": "Опорный вывод S1.",
            "scope_statement": "S1.",
        },
    ).json()
    # subject_id is stored stripped & canonical
    assert rev1["revision"]["subject_id"] == pkey

    long_title = "Д" * 235
    saved = client.post(
        f"/api/corpora/{corpus.id}/saved-investigations",
        json={
            "title": long_title,
            "question": "Сохранятся ли границы и дополнительные опоры?",
            "pinned_snapshot_id": s1,
            "pinned_interpretation_revision_ids": [rev1["revision"]["id"]],
            "pinned_evidence_set_ids": [ev_extra["id"]],
        },
    ).json()

    # Non-superseding challenge sequence ['support', 'changed_interpretation'] -> NOT strengthened!
    client.post(
        f"/api/corpora/{corpus.id}/interpretations/{rev1['revision']['id']}/challenges",
        json={"outcome": "support", "rationale": "Ок.", "reviewer": "r1"},
    )
    client.post(
        f"/api/corpora/{corpus.id}/interpretations/{rev1['revision']['id']}/challenges",
        json={
            "outcome": "changed_interpretation",
            "rationale": "Нужен пересмотр.",
            "reviewer": "r2",
        },
    )
    diff_ch = client.get(
        f"/api/corpora/{corpus.id}/saved-investigations/{saved['id']}/diff",
        params={"target_snapshot_id": s1},
    ).json()
    assert diff_ch["claims"][0]["change_status"] == "invalidated_pending_review"

    # Supersede v1 -> v2 on S1, then import S2 (unanchored edit on msg #7)
    rev2 = client.post(
        f"/api/corpora/{corpus.id}/interpretations/p21-edge-claim/supersede",
        json={
            "predecessor_revision_id": rev1["revision"]["id"],
            "snapshot_id": s1,
            "evidence_set_id": ev_absent["id"],
            "claim": "Уточнённый вывод v2 на S1.",
            "scope_statement": "S1.",
        },
    ).json()
    saved_v2 = client.post(
        f"/api/corpora/{corpus.id}/saved-investigations",
        json={
            "title": "Чистое расследование v2",
            "question": "Проверка absent_search и unanchored edit на S2?",
            "pinned_snapshot_id": s1,
            "pinned_interpretation_revision_ids": [rev2["revision"]["id"]],
        },
    ).json()
    s2 = _ingest(
        db_session,
        corpus,
        store,
        [
            {
                "id": 7,
                "type": "message",
                "date": "2025-01-10T15:00:00+00:00",
                "edited": "2025-03-01T10:00:00+00:00",
                "from": "Дмитрий",
                "from_id": "user4",
                "text": "Правленная сторонняя заметка.",
            }
        ],
    )
    ev_s2 = client.post(
        f"/api/corpora/{corpus.id}/evidence-sets",
        json={
            "snapshot_id": s2,
            "title": "Пустой поиск S2",
            "items": [{"role": "absent_search", "note": "Поиск на S2."}],
        },
    ).json()

    # Diff clean saved_v2 against S2 BEFORE v3 exists: absent_search does NOT produce "None",
    # and unanchored edit on S2 surfaces snapshot_expanded honestly!
    diff_s2_pre = client.get(
        f"/api/corpora/{corpus.id}/saved-investigations/{saved_v2['id']}/diff",
        params={"target_snapshot_id": s2},
    ).json()
    assert diff_s2_pre["claims"][0]["missing_anchor_message_ids"] == []
    assert diff_s2_pre["claims"][0]["change_status"] == "snapshot_expanded"
    assert diff_s2_pre["claims"][0]["cause_category"] == "new_snapshot"
    assert diff_s2_pre["claims"][0]["ready_for_target_snapshot"] is False

    # Create v3 on S2
    client.post(
        f"/api/corpora/{corpus.id}/interpretations/p21-edge-claim/supersede",
        json={
            "predecessor_revision_id": rev2["revision"]["id"],
            "snapshot_id": s2,
            "evidence_set_id": ev_s2["id"],
            "claim": "Вывод v3 на S2.",
            "scope_statement": "S2.",
        },
    )

    # Diff & refresh onto target_snapshot_id=S1 MUST resolve v2 (on S1), NOT v3 (on S2)!
    diff_s1 = client.get(
        f"/api/corpora/{corpus.id}/saved-investigations/{saved['id']}/diff",
        params={"target_snapshot_id": s1},
    ).json()
    assert diff_s1["claims"][0]["latest_version"] == 2
    assert diff_s1["claims"][0]["latest_snapshot_id"] == s1
    assert diff_s1["claims"][0]["ready_for_target_snapshot"] is True

    ref_s1 = client.post(
        f"/api/corpora/{corpus.id}/saved-investigations/{saved['id']}/refresh",
        json={
            "target_snapshot_id": s1,
            "replacement_revision_ids": [rev2["revision"]["id"]],
        },
    )
    assert ref_s1.status_code == 201, ref_s1.text
    new_inv = ref_s1.json()["refreshed_investigation"]
    assert len(new_inv["title"]) <= 240
    assert any(e["id"] == ev_extra["id"] for e in new_inv["pinned_evidence_sets"])
    assert (
        new_inv["scope"]["refresh_claim_statuses"][0]["to_revision_id"] == rev2["revision"]["id"]
    )


def test_atlas_sql_union_deduplication_and_cross_corpus_isolation(
    db_session: Session, tmp_path: Path
) -> None:
    """Verify Slice 14 SQL UNION list_pairs and lightweight get_pair_atlas preserve exact
    deduplication across ResponseRelation + native reply_to_external_id, exclude unresolved
    senders and foreign-corpus participants, and enforce revision ownership.
    """
    from prometheus_observatory.models import Message, ResponseRelation

    corpus, other, _store, s1, l1, _so, lo = _build_atlas_fixture(db_session, tmp_path)
    parts = _participants_by_name(db_session, corpus.id)
    other_parts = _participants_by_name(db_session, other.id)
    anna, boris = parts["Анна"], parts["Борис"]
    foreign_part = other_parts["Чужой"]
    client = _make_client(db_session)

    # Duplicate an existing native reply (msg2 -> msg1) as an explicit ResponseRelation
    # AND add a cross-corpus ResponseRelation (msg1 -> foreign msg) that MUST be ignored!
    m1_id, _ = l1[1]
    m2_id, _ = l1[2]
    foreign_msg_id, _ = next(iter(lo.values()))
    db_session.add_all(
        [
            ResponseRelation(
                source_message_id=m2_id,
                target_message_id=m1_id,
                explicit=True,
                confidence=1.0,
            ),
            ResponseRelation(
                source_message_id=m1_id,
                target_message_id=foreign_msg_id,
                explicit=True,
                confidence=1.0,
            ),
        ]
    )
    db_session.commit()

    # Corrupt a non-pair message's sender_id to a foreign-corpus participant via Core SQL
    # (preserving ORM immutability enforcement) to ensure list_pairs & get_pair_atlas both
    # treat foreign senders as unresolved (excluded!).
    from sqlalchemy import update

    m4_id, _ = l1[4]
    db_session.execute(
        update(Message).where(Message.id == m4_id).values(sender_id=foreign_part.id)
    )
    db_session.commit()
    db_session.expire_all()

    pairs_res = client.get(f"/api/corpora/{corpus.id}/relationships?snapshot_id={s1}")
    assert pairs_res.status_code == 200, pairs_res.text
    pairs_body = pairs_res.json()

    # Foreign participant must NEVER appear in pairs or participant roster
    assert all(p["id"] != foreign_part.id for p in pairs_body["participants"])
    assert all(
        foreign_part.id not in p["pair_key"] for p in pairs_body["pairs"]
    )

    # Anna <-> Boris counts in list_pairs MUST match get_pair_atlas identically (no double count!)
    pkey = canonical_pair_key(anna.id, boris.id)
    ab_summary = next(p for p in pairs_body["pairs"] if p["pair_key"] == pkey)
    ab_detail = client.get(
        f"/api/corpora/{corpus.id}/relationships/{anna.id}/{boris.id}?snapshot_id={s1}"
    ).json()
    assert ab_summary["total_directed_replies"] == ab_detail["engagement"]["total_directed_replies"]
    assert ab_summary["a_to_b_replies"] == ab_detail["engagement"]["a_to_b_replies"]
    assert ab_summary["b_to_a_replies"] == ab_detail["engagement"]["b_to_a_replies"]
    assert ab_detail["engagement"]["episodes"][0]["excerpt"]
    assert ab_detail["engagement"]["substantive_turn_share"] is not None

    # Regression (Slice 14 Finding #1): Empty-string external_id="" and reply_to_external_id=""
    # MUST NOT synthesize a spurious reply edge in SQL list_pairs (must match get_pair_atlas &
    # get_group_portrait = 0!).
    from prometheus_observatory.models import MessageRevision, SnapshotMessageRevision

    vera = parts["Вера"]
    m1_row = db_session.get(Message, m1_id)
    m2_row = db_session.get(Message, m2_id)
    assert m1_row is not None and m2_row is not None
    empty_tgt = Message(
        conversation_id=m1_row.conversation_id,
        external_id="",
        sender_id=anna.id,
        sent_at=m1_row.sent_at,
        source_local_timestamp=m1_row.source_local_timestamp,
        source_timezone_assumption=m1_row.source_timezone_assumption,
        resolved_timestamp=m1_row.resolved_timestamp,
        reply_to_external_id=None,
        message_type="message",
    )
    empty_src = Message(
        conversation_id=m1_row.conversation_id,
        external_id="empty-reply-src",
        sender_id=vera.id,
        sent_at=m2_row.sent_at,
        source_local_timestamp=m2_row.source_local_timestamp,
        source_timezone_assumption=m2_row.source_timezone_assumption,
        resolved_timestamp=m2_row.resolved_timestamp,
        reply_to_external_id="",
        message_type="message",
    )
    db_session.add_all([empty_tgt, empty_src])
    db_session.flush()
    rev_t = MessageRevision(
        message_id=empty_tgt.id,
        revision_number=1,
        text="Пустой external_id",
        text_hash="h-empty-t",
    )
    rev_s = MessageRevision(
        message_id=empty_src.id,
        revision_number=1,
        text="Пустой reply_to_external_id",
        text_hash="h-empty-s",
    )
    db_session.add_all([rev_t, rev_s])
    db_session.flush()
    db_session.add_all(
        [
            SnapshotMessageRevision(
                snapshot_id=s1, message_id=empty_tgt.id, revision_id=rev_t.id
            ),
            SnapshotMessageRevision(
                snapshot_id=s1, message_id=empty_src.id, revision_id=rev_s.id
            ),
        ]
    )
    db_session.commit()

    av_key = canonical_pair_key(anna.id, vera.id)
    pairs_after = client.get(f"/api/corpora/{corpus.id}/relationships?snapshot_id={s1}").json()
    av_summary = next((p for p in pairs_after["pairs"] if p["pair_key"] == av_key), None)
    av_detail = client.get(
        f"/api/corpora/{corpus.id}/relationships/{anna.id}/{vera.id}?snapshot_id={s1}"
    ).json()
    assert av_detail["engagement"]["total_directed_replies"] == 0
    assert av_summary is None or av_summary["total_directed_replies"] == 0

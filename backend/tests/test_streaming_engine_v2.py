from __future__ import annotations

from datetime import UTC, datetime, timedelta
from fractions import Fraction

import numpy as np
import pytest
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from prometheus_observatory.conversation_graph import ConversationGraphService
from prometheus_observatory.models import (
    AnalysisRun,
    Annotation,
    Conversation,
    Corpus,
    CorpusSnapshot,
    DiscourseRelation,
    Message,
    MessageRevision,
    Participant,
    SnapshotMessageRevision,
    Span,
    Utterance,
    new_id,
)
from prometheus_observatory.snapshot_scan import SnapshotCursor
from prometheus_observatory.streaming_engine import (
    AlgorithmRReservoir,
    BudgetWatchdog,
    OnlineMoments,
    SpaceSavingSketch,
    StreamingBudgetExceeded,
    StreamingKitagawaManski,
    bulk_insert_chunks,
    delete_uncheckpointed_run_tail,
    guard_existing_spans,
    guard_existing_utterances,
    iter_snapshot_scalar_batches,
    snapshot_scalar_rows_statement,
)


def _seed_snapshot(
    session: Session,
    *,
    texts: list[str],
    reply_chain: bool = False,
    foreign_sender: bool = False,
) -> tuple[Corpus, CorpusSnapshot, Conversation, list[Message]]:
    corpus = Corpus(id=new_id(), name="Поток", language="ru", privacy_policy="LOCAL_ONLY")
    session.add(corpus)
    session.flush()
    conversation = Conversation(
        id=new_id(),
        corpus_id=corpus.id,
        platform="telegram",
        source_namespace="telegram",
        external_id="stream-chat",
        title="Поток",
    )
    participant = Participant(
        id=new_id(), corpus_id=corpus.id, display_name="Анна", pseudonym="P01"
    )
    session.add_all([conversation, participant])
    foreign_participant = None
    if foreign_sender:
        other = Corpus(id=new_id(), name="Чужой", language="ru", privacy_policy="LOCAL_ONLY")
        session.add(other)
        session.flush()
        foreign_participant = Participant(
            id=new_id(), corpus_id=other.id, display_name="Чужой", pseudonym="X01"
        )
        session.add(foreign_participant)
    snapshot = CorpusSnapshot(
        id=new_id(),
        corpus_id=corpus.id,
        source_hash="a" * 64,
        manifest_hash="b" * 64,
        message_count=len(texts),
        label="v1",
    )
    session.add(snapshot)
    session.flush()
    messages: list[Message] = []
    base = datetime(2026, 1, 1, 10, 0, tzinfo=UTC)
    for index, body in enumerate(texts):
        sent_at = base + timedelta(minutes=index)
        resolved = sent_at + timedelta(minutes=5 if index == 0 else 0)
        sender_id = participant.id
        if foreign_sender and index == 0 and foreign_participant is not None:
            sender_id = foreign_participant.id
        message = Message(
            id=new_id(),
            conversation_id=conversation.id,
            external_id=str(index + 1),
            sender_id=sender_id,
            sent_at=sent_at,
            source_local_timestamp=sent_at.isoformat(),
            source_timezone_assumption="UTC",
            resolved_timestamp=resolved,
            reply_to_external_id=str(index) if reply_chain and index else None,
            message_type="message",
            raw_metadata={"blob": "must-not-hydrate"},
        )
        revision = MessageRevision(
            id=new_id(),
            message_id=message.id,
            revision_number=1,
            text=body,
            text_hash=f"{index:064d}"[:64],
            language="ru",
            revision_kind="original",
        )
        session.add(message)
        session.flush()
        session.add(revision)
        session.flush()
        session.add(
            SnapshotMessageRevision(
                id=new_id(),
                snapshot_id=snapshot.id,
                message_id=message.id,
                revision_id=revision.id,
            )
        )
        messages.append(message)
    session.commit()
    return corpus, snapshot, conversation, messages


def _explain_sqlite_plan(session: Session, statement) -> list[str]:
    compiled = statement.compile(
        dialect=session.bind.dialect,
        compile_kwargs={"literal_binds": True},
    )
    return [
        str(row[-1])
        for row in session.execute(text(f"EXPLAIN QUERY PLAN {compiled}"))
    ]


def test_scalar_keyset_scan_uses_conversation_resolved_index_without_temp_sort(
    db_session: Session,
) -> None:
    texts = [f"строка-{index:02d}" for index in range(64)]
    texts[0] = "один"
    corpus, snapshot, _conversation, _messages = _seed_snapshot(db_session, texts=texts)
    first_page = snapshot_scalar_rows_statement(
        corpus_id=corpus.id,
        snapshot_id=snapshot.id,
        cursor=None,
    ).limit(16)
    first_plan = _explain_sqlite_plan(db_session, first_page)
    assert any("ix_messages_conversation_resolved_id" in row for row in first_plan)
    assert all("TEMP B-TREE" not in row for row in first_plan)

    first_rows = db_session.execute(first_page).all()
    assert len(first_rows) == 16
    cursor = SnapshotCursor.from_values(
        conversation_id=first_rows[-1][2],
        resolved_timestamp=first_rows[-1][5],
        message_id=first_rows[-1][0],
    )
    cursor_page = snapshot_scalar_rows_statement(
        corpus_id=corpus.id,
        snapshot_id=snapshot.id,
        cursor=cursor,
    ).limit(16)
    cursor_plan = _explain_sqlite_plan(db_session, cursor_page)
    assert any("ix_messages_conversation_resolved_id" in row for row in cursor_plan)
    assert all("TEMP B-TREE" not in row for row in cursor_plan)

    batches = list(
        iter_snapshot_scalar_batches(
            db_session,
            corpus_id=corpus.id,
            snapshot_id=snapshot.id,
            batch_size=2,
        )
    )
    rows = [row for batch in batches for row in batch]
    delayed = next(row for row in rows if row.text_nfc == "один")
    assert delayed.resolved_timestamp != delayed.sent_at
    assert rows[0].sequence_index == 0
    assert rows[1].sequence_index == 1
    assert len(rows) == 64


def test_scalar_scan_resolves_foreign_sender_and_enforces_corpus_scope(
    db_session: Session,
) -> None:
    corpus, snapshot, _conversation, _messages = _seed_snapshot(
        db_session, texts=["чужой отправитель", "свой"], foreign_sender=True
    )
    rows = [
        row
        for batch in iter_snapshot_scalar_batches(
            db_session,
            corpus_id=corpus.id,
            snapshot_id=snapshot.id,
            batch_size=10,
        )
        for row in batch
    ]
    foreign = next(row for row in rows if row.text_nfc == "чужой отправитель")
    owned = next(row for row in rows if row.text_nfc == "свой")
    assert foreign.sender_id is None
    assert foreign.sender_id_raw is not None
    assert owned.sender_id is not None
    with pytest.raises(LookupError):
        list(
            iter_snapshot_scalar_batches(
                db_session,
                corpus_id=new_id(),
                snapshot_id=snapshot.id,
                batch_size=2,
            )
        )


def _attach_mismatched_revision(
    session: Session,
    *,
    snapshot_id: str,
    message_id: str,
    owner_message_id: str,
    text_value: str,
) -> MessageRevision:
    revision = MessageRevision(
        id=new_id(),
        message_id=owner_message_id,
        revision_number=99,
        text=text_value,
        text_hash="f" * 64,
        language="ru",
        revision_kind="edit",
    )
    session.add(revision)
    session.flush()
    membership = session.scalar(
        select(SnapshotMessageRevision).where(
            SnapshotMessageRevision.snapshot_id == snapshot_id,
            SnapshotMessageRevision.message_id == message_id,
        )
    )
    assert membership is not None
    membership.revision_id = revision.id
    session.commit()
    return revision


def test_scalar_scan_rejects_mismatched_and_foreign_corpus_revisions(
    db_session: Session,
) -> None:
    corpus, snapshot, _conversation, messages = _seed_snapshot(
        db_session,
        texts=["альфа", "бета", "гамма", "дельта", "эпсилон", "дзета"],
    )
    same_corpus_mismatch = _attach_mismatched_revision(
        db_session,
        snapshot_id=snapshot.id,
        message_id=messages[1].id,
        owner_message_id=messages[2].id,
        text_value="чужой текст той же беседы",
    )
    foreign_corpus = Corpus(
        id=new_id(), name="Чужой", language="ru", privacy_policy="LOCAL_ONLY"
    )
    db_session.add(foreign_corpus)
    db_session.flush()
    foreign_conversation = Conversation(
        id=new_id(),
        corpus_id=foreign_corpus.id,
        platform="telegram",
        source_namespace="telegram",
        external_id="foreign-chat",
        title="Чужой",
    )
    db_session.add(foreign_conversation)
    db_session.flush()
    foreign_message = Message(
        id=new_id(),
        conversation_id=foreign_conversation.id,
        external_id="1",
        sender_id=None,
        sent_at=messages[0].sent_at,
        source_local_timestamp=messages[0].sent_at.isoformat(),
        source_timezone_assumption="UTC",
        resolved_timestamp=messages[0].resolved_timestamp,
        message_type="message",
        raw_metadata={},
    )
    db_session.add(foreign_message)
    db_session.flush()
    foreign_revision = MessageRevision(
        id=new_id(),
        message_id=foreign_message.id,
        revision_number=1,
        text="текст чужого корпуса",
        text_hash="e" * 64,
        language="ru",
        revision_kind="original",
    )
    db_session.add(foreign_revision)
    db_session.flush()
    foreign_membership = db_session.scalar(
        select(SnapshotMessageRevision).where(
            SnapshotMessageRevision.snapshot_id == snapshot.id,
            SnapshotMessageRevision.message_id == messages[3].id,
        )
    )
    assert foreign_membership is not None
    foreign_membership.revision_id = foreign_revision.id
    db_session.commit()

    statement_rows = db_session.execute(
        snapshot_scalar_rows_statement(
            corpus_id=corpus.id,
            snapshot_id=snapshot.id,
            cursor=None,
        )
    ).all()
    mismatched_rows = [row for row in statement_rows if row[-1] != row[0]]
    assert {row[1] for row in mismatched_rows} == {
        same_corpus_mismatch.id,
        foreign_revision.id,
    }
    owned_texts = {row[-2] for row in statement_rows if row[-1] == row[0]}
    assert "чужой текст той же беседы" not in owned_texts
    assert "текст чужого корпуса" not in owned_texts

    for batch_size in (1, 2):
        rows = [
            row
            for batch in iter_snapshot_scalar_batches(
                db_session,
                corpus_id=corpus.id,
                snapshot_id=snapshot.id,
                batch_size=batch_size,
            )
            for row in batch
        ]
        texts = [row.text_nfc for row in rows]
        assert "чужой текст той же беседы" not in texts
        assert "текст чужого корпуса" not in texts
        assert set(texts) == {"альфа", "гамма", "эпсилон", "дзета"}
        assert {row.message_id for row in rows} == {
            messages[0].id,
            messages[2].id,
            messages[4].id,
            messages[5].id,
        }
        batches = list(
            iter_snapshot_scalar_batches(
                db_session,
                corpus_id=corpus.id,
                snapshot_id=snapshot.id,
                batch_size=batch_size,
            )
        )
        assert batches
        assert all(0 < len(batch) <= batch_size for batch in batches)


def test_class_a_delete_tail_and_class_b_never_delete_shared_rows(
    db_session: Session,
) -> None:
    corpus, snapshot, _conversation, messages = _seed_snapshot(
        db_session, texts=["альфа", "бета"]
    )
    run = AnalysisRun(
        id=new_id(),
        snapshot_id=snapshot.id,
        run_type="conversation-graph",
        status="running",
        configuration={},
    )
    db_session.add(run)
    db_session.flush()
    keep = Annotation(
        id=new_id(),
        snapshot_id=snapshot.id,
        run_id=run.id,
        object_type="message_pair",
        object_id=messages[0].id,
        kind="discourse_relation",
        value={"relation_type": "ACKNOWLEDGES"},
        evidence=[],
        provenance={},
    )
    drop = Annotation(
        id=new_id(),
        snapshot_id=snapshot.id,
        run_id=run.id,
        object_type="message_pair",
        object_id=messages[1].id,
        kind="discourse_relation",
        value={"relation_type": "CONTRASTS"},
        evidence=[],
        provenance={},
    )
    db_session.add_all([keep, drop])
    db_session.flush()
    db_session.add(
        DiscourseRelation(
            id=new_id(),
            snapshot_id=snapshot.id,
            run_id=run.id,
            source_message_id=messages[1].id,
            target_message_id=messages[0].id,
            source_revision_id=db_session.scalar(
                select(SnapshotMessageRevision.revision_id).where(
                    SnapshotMessageRevision.message_id == messages[1].id
                )
            ),
            target_revision_id=db_session.scalar(
                select(SnapshotMessageRevision.revision_id).where(
                    SnapshotMessageRevision.message_id == messages[0].id
                )
            ),
            relation_type="CONTRASTS",
            annotation_id=drop.id,
            scoring_method="test",
            status="provisional",
        )
    )
    revision_id = db_session.scalar(
        select(SnapshotMessageRevision.revision_id).where(
            SnapshotMessageRevision.message_id == messages[0].id
        )
    )
    utterance = Utterance(
        id=new_id(),
        revision_id=revision_id,
        start_codepoint=0,
        end_codepoint=5,
        exact_text="альфа",
        exact_text_hash="c" * 64,
        language="ru",
    )
    span_a = Span(
        id=new_id(),
        revision_id=revision_id,
        start_codepoint=0,
        end_codepoint=2,
        exact_text="ал",
        exact_text_hash="d" * 64,
    )
    span_b = Span(
        id=new_id(),
        revision_id=revision_id,
        start_codepoint=2,
        end_codepoint=5,
        exact_text="ьфа",
        exact_text_hash="e" * 64,
    )
    db_session.add_all([utterance, span_a, span_b])
    db_session.commit()

    deleted = delete_uncheckpointed_run_tail(
        db_session, run.id, keep_annotation_ids={keep.id}
    )
    db_session.commit()
    assert deleted["annotations"] == 1
    remaining = list(db_session.scalars(select(Annotation).where(Annotation.run_id == run.id)))
    assert [item.id for item in remaining] == [keep.id]
    assert db_session.scalar(select(func.count()).select_from(DiscourseRelation)) == 0
    assert db_session.scalar(select(func.count()).select_from(Utterance)) == 1
    assert db_session.scalar(select(func.count()).select_from(Span)) == 2

    reused = guard_existing_utterances(db_session, revision_id)
    assert [item.id for item in reused] == [utterance.id]
    assert guard_existing_spans(db_session, revision_id, 0, 2).id == span_a.id
    assert guard_existing_spans(db_session, revision_id, 2, 5).id == span_b.id
    assert guard_existing_spans(db_session, revision_id, 0, 5) is None
    with pytest.raises(ValueError, match="Class A delete-tail"):
        delete_uncheckpointed_run_tail(db_session, run.id)


def test_bulk_insert_chunks_matches_orm_round_trip(db_session: Session) -> None:
    _corpus, snapshot, _conversation, messages = _seed_snapshot(
        db_session, texts=["запись"]
    )
    run = AnalysisRun(
        id=new_id(),
        snapshot_id=snapshot.id,
        run_type="conversation-graph",
        status="running",
        configuration={},
    )
    db_session.add(run)
    db_session.flush()
    created_at = datetime(2026, 1, 1, tzinfo=UTC)
    rows = [
        {
            "id": new_id(),
            "snapshot_id": snapshot.id,
            "run_id": run.id,
            "object_type": "message",
            "object_id": messages[0].id,
            "kind": "discourse_relation",
            "value": {"n": index},
            "evidence": [],
            "status": "provisional",
            "raw_confidence": None,
            "calibrated_confidence": None,
            "alternatives": [],
            "provenance": {"writer": "bulk"},
            "created_at": created_at,
        }
        for index in range(3)
    ]
    inserted = bulk_insert_chunks(db_session, Annotation, rows, chunk_size=2)
    db_session.commit()
    assert inserted == 3
    stored = list(
        db_session.scalars(
            select(Annotation).where(Annotation.run_id == run.id).order_by(Annotation.id)
        )
    )
    assert len(stored) == 3
    assert {item.value["n"] for item in stored} == {0, 1, 2}


def test_algorithm_r_reservoir_is_deterministic_and_bounded() -> None:
    first = AlgorithmRReservoir(capacity=5, seed=42)
    second = AlgorithmRReservoir(capacity=5, seed=42)
    for value in range(40):
        first.offer(value)
        second.offer(value)
    assert first.sample() == second.sample()
    assert len(first.sample()) == 5
    assert first.manifest()["sampled"] is True
    assert first.manifest()["n_seen"] == 40
    other = AlgorithmRReservoir(capacity=5, seed=7)
    for value in range(40):
        other.offer(value)
    assert other.sample() != first.sample()


def test_space_saving_publishes_epsilon_and_round_trips_checkpoint() -> None:
    sketch = SpaceSavingSketch(capacity=3)
    stream = ["a", "b", "a", "c", "a", "d", "b", "a", "e", "a"]
    truth: dict[str, int] = {}
    for key in stream:
        sketch.offer(key)
        truth[key] = truth.get(key, 0) + 1
    payload = sketch.checkpoint()
    assert payload["epsilon"] == pytest.approx(1 / 3)
    restored = SpaceSavingSketch.from_checkpoint(payload)
    assert restored.checkpoint() == payload
    min_counter = min(count for _key, count, _error in sketch.items())
    assert min_counter <= len(stream) // 3
    for key, true_count in truth.items():
        estimate, error = sketch.estimate(key)
        if estimate:
            assert estimate - error <= true_count <= estimate
            assert (estimate - true_count) / len(stream) <= sketch.epsilon + 1e-12


def test_online_moments_match_numpy_and_merge_across_batches() -> None:
    values = np.array([1.0, 2.5, 3.0, 10.0, -4.0, 8.25], dtype=float)
    moments = OnlineMoments()
    for value in values:
        moments.update(float(value))
    assert moments.mean == pytest.approx(float(values.mean()))
    assert moments.variance == pytest.approx(float(values.var(ddof=1)))
    left = OnlineMoments()
    right = OnlineMoments()
    for value in values[:3]:
        left.update(float(value))
    for value in values[3:]:
        right.update(float(value))
    left.merge(right)
    assert left.n == moments.n
    assert left.mean == pytest.approx(moments.mean)
    assert left.variance == pytest.approx(moments.variance)
    restored = OnlineMoments.from_checkpoint(moments.checkpoint())
    assert restored.m2 == pytest.approx(moments.m2)


def test_streaming_kitagawa_manski_matches_exact_decomposition() -> None:
    acc = StreamingKitagawaManski()
    # earlier: A 1/2, B 1/2; later: A 1/4, B 3/4 with rate changes
    for _ in range(1):
        acc.observe("earlier", "A", outcome=1)
        acc.observe("earlier", "A", outcome=0)
        acc.observe("earlier", "B", outcome=1)
        acc.observe("earlier", "B", outcome=0)
    acc.observe("later", "A", outcome=1)
    for _ in range(3):
        acc.observe("later", "A", outcome=0)
    for _ in range(3):
        acc.observe("later", "B", outcome=1)
    acc.observe("later", "B", outcome=0)
    acc.observe("later", "B", outcome=None, unresolved=True)
    kitagawa = acc.kitagawa()
    assert kitagawa["status"] == "available"
    assert kitagawa["within_context_change"] + kitagawa["composition_change"] == (
        kitagawa["total_common_change"]
    )
    manski = acc.manski_bounds()
    assert manski["diff_lower"] == manski["later_lower"] - manski["earlier_upper"]
    assert manski["diff_upper"] == manski["later_upper"] - manski["earlier_lower"]
    assert isinstance(manski["diff_lower"], Fraction)


def test_budget_watchdog_stops_cleanly_on_elapsed_and_result_bytes() -> None:
    ticks = {"now": 0.0}

    def clock() -> float:
        return ticks["now"]

    watchdog = BudgetWatchdog(
        max_rss_mib=10_000,
        max_elapsed_seconds=1.0,
        max_result_bytes=100,
        clock=clock,
        rss_sampler=lambda: 1024,
    )
    watchdog.check(result_bytes=10)
    ticks["now"] = 1.5
    with pytest.raises(StreamingBudgetExceeded) as elapsed:
        watchdog.check(result_bytes=10)
    assert elapsed.value.reason == "elapsed"
    bytes_watch = BudgetWatchdog(
        max_rss_mib=10_000,
        max_elapsed_seconds=100,
        max_result_bytes=50,
        rss_sampler=lambda: 1024,
    )
    with pytest.raises(StreamingBudgetExceeded) as exceeded:
        bytes_watch.check(result_bytes=51)
    assert exceeded.value.reason == "result_bytes"
    rss_watch = BudgetWatchdog(
        max_rss_mib=1,
        max_elapsed_seconds=100,
        max_result_bytes=100,
        rss_sampler=lambda: 8 * 1024 * 1024,
    )
    with pytest.raises(StreamingBudgetExceeded) as rss:
        rss_watch.check()
    assert rss.value.reason == "rss"


def test_conversation_graph_compact_checkpoint_omits_history_text(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    corpus, _snapshot, _conversation, _messages = _seed_snapshot(
        db_session,
        texts=[
            "Совсем другая ранняя тема.",
            "Проверим новый отчёт сегодня.",
            "Новый отчёт проверим сегодня.",
        ],
        reply_chain=True,
    )
    service = ConversationGraphService(db_session)
    monkeypatch.setattr(service.settings, "conversation_graph_batch_size", 2)
    run = service.create(corpus.id, include_encoder=False, execute=False)
    original = service._is_cancelled

    def stop_after_first_batch(run_id: str) -> bool:
        task = service._tasks(run_id)["candidate_generation"]
        return int((task.checkpoint or {}).get("scan", {}).get("processed", 0)) >= 2

    monkeypatch.setattr(service, "_is_cancelled", stop_after_first_batch)
    partial = service.execute(run.id)
    checkpoint = service._tasks(run.id)["candidate_generation"].checkpoint
    assert partial.status == "running"
    assert checkpoint["scan"]["processed"] == 2
    for item in checkpoint["history"] + checkpoint["pending_history"]:
        assert "text" not in item
        assert item["revision_id"]
        assert item["message_id"]
    monkeypatch.setattr(service, "_is_cancelled", original)
    resumed = service.resume(run.id)
    assert resumed.status == "completed"
    completed = service._tasks(run.id)["candidate_generation"].checkpoint
    assert completed["scan"]["processed"] == 3
    for item in completed.get("history", []) + completed.get("pending_history", []):
        assert "text" not in item


def test_explicit_streaming_persists_cursor_and_resumes_without_duplicates(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    corpus, snapshot, _conversation, _messages = _seed_snapshot(
        db_session,
        texts=[
            "Предлагаю перейти на потоковую схему обработки.",
            "Согласен, поддерживаю этот план полностью.",
            "Но однако нужно проверить граничный случай с пропусками.",
            "Точнее, давай добавим проверку на пустые реплики.",
        ],
        reply_chain=True,
    )
    service = ConversationGraphService(db_session)
    run = service.create(
        corpus.id,
        snapshot_id=snapshot.id,
        include_encoder=False,
        execute=False,
        mode="explicit_streaming",
    )
    run.configuration = {**run.configuration, "batch_size": 1}
    db_session.commit()
    original = service._is_cancelled

    def stop_after_first_pair(run_id: str) -> bool:
        task = service._tasks(run_id)["explicit_discourse_stream"]
        cursor = (task.checkpoint or {}).get("cursor")
        return bool(cursor and cursor.get("message_id"))

    monkeypatch.setattr(service, "_is_cancelled", stop_after_first_pair)
    partial = service.execute(run.id)
    checkpoint = service._tasks(run.id)["explicit_discourse_stream"].checkpoint
    assert partial.status in {"running", "cancelled"} or checkpoint.get("cursor")
    assert checkpoint["cursor"]["message_id"]
    assert checkpoint["cursor"]["sent_at"]
    first_relations = db_session.scalar(
        select(func.count()).select_from(DiscourseRelation).where(
            DiscourseRelation.run_id == run.id
        )
    )
    monkeypatch.setattr(service, "_is_cancelled", original)
    if partial.status == "cancelled":
        partial.status = "pending"
        db_session.commit()
    resumed = service.resume(run.id)
    assert resumed.status == "completed"
    final_checkpoint = service._tasks(run.id)["explicit_discourse_stream"].checkpoint
    assert final_checkpoint["cursor"]["message_id"]
    assert final_checkpoint["pairs_scanned"] == 3
    relations = list(
        db_session.scalars(
            select(DiscourseRelation).where(DiscourseRelation.run_id == run.id)
        )
    )
    keys = {
        (
            item.source_message_id,
            item.target_message_id,
            item.relation_type,
            item.scoring_method,
        )
        for item in relations
    }
    assert len(keys) == len(relations)
    assert len(relations) >= first_relations

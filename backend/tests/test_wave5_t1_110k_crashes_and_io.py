"""Wave 5 Track 1: 110k crash, bind-limit, media_type, cascade N+1, census, graph budget."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import event, select
from sqlalchemy.orm import Session
from tone_archive import build_tone_archive

from prometheus_observatory.conversation_graph import ConversationGraphService
from prometheus_observatory.importers import ExportInput, ImportService
from prometheus_observatory.models import (
    Conversation,
    Corpus,
    CorpusSnapshot,
    Message,
    MessageRevision,
    Participant,
    SnapshotMessageReactor,
    SnapshotMessageRevision,
    new_id,
)
from prometheus_observatory.models_tone import SnapshotSignUse, SnapshotToneFact
from prometheus_observatory.object_store import ContentAddressedStore
from prometheus_observatory.streaming_engine import StreamingBudgetExceeded
from prometheus_observatory.text import text_hash
from prometheus_observatory.tone import compute as tone_compute
from prometheus_observatory.tone.cascades import snapshot_reaction_cascades
from prometheus_observatory.tone.census import lottery_sample
from prometheus_observatory.tone.cues import CODEBOOK_VERSION, CUE_VERSION
from prometheus_observatory.tone.facts import build_tone_facts


def _count_sql(session: Session, *, selects_only: bool = False):
    engine = session.get_bind()
    counts = {"n": 0}

    def _before(conn, cursor, statement, parameters, context, executemany) -> None:
        sql = statement.lstrip().split(None, 1)[0].upper() if statement else ""
        if selects_only and sql != "SELECT":
            return
        counts["n"] += 1

    event.listen(engine, "before_cursor_execute", _before)
    return counts, lambda: event.remove(engine, "before_cursor_execute", _before)


def _fact_signature(session: Session, corpus_id: str, snapshot_id: str) -> list[tuple]:
    facts = [
        (
            row.message_id,
            row.revision_id,
            row.cue_class,
            row.cues,
            row.talk_id,
            row.answers_message_id,
            row.next_message_id,
        )
        for row in session.scalars(
            select(SnapshotToneFact)
            .where(
                SnapshotToneFact.corpus_id == corpus_id,
                SnapshotToneFact.snapshot_id == snapshot_id,
            )
            .order_by(SnapshotToneFact.message_id)
        )
    ]
    signs = [
        (row.message_id, row.sign_key, row.ordinal, row.start_codepoint, row.end_codepoint)
        for row in session.scalars(
            select(SnapshotSignUse)
            .where(
                SnapshotSignUse.corpus_id == corpus_id,
                SnapshotSignUse.snapshot_id == snapshot_id,
            )
            .order_by(SnapshotSignUse.message_id, SnapshotSignUse.sign_key, SnapshotSignUse.ordinal)
        )
    ]
    return facts + signs


def test_tone_compute_chunks_in_queries_and_matches_unchunked(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    archive = build_tone_archive(db_session)
    message_ids = {message.id for message in archive.messages.values()}
    assert len(message_ids) == 10
    tone_compute._write_tone_facts_for_messages(
        db_session, archive.corpus.id, archive.snapshot.id, message_ids
    )
    db_session.commit()
    baseline = _fact_signature(db_session, archive.corpus.id, archive.snapshot.id)
    monkeypatch.setattr(tone_compute, "_SQL_IN_CHUNK", 2)
    tone_compute._write_tone_facts_for_messages(
        db_session, archive.corpus.id, archive.snapshot.id, message_ids
    )
    db_session.commit()
    assert _fact_signature(db_session, archive.corpus.id, archive.snapshot.id) == baseline

    first = tone_compute.build_tone_facts_incremental(
        db_session, archive.corpus.id, archive.snapshot.id, hardware_tier="cpu_only"
    )
    db_session.commit()
    later = CorpusSnapshot(
        corpus_id=archive.corpus.id,
        source_hash="c" * 64,
        manifest_hash="d" * 64,
        message_count=archive.snapshot.message_count,
        label="tone-chunk-later",
    )
    db_session.add(later)
    db_session.flush()
    for message in archive.messages.values():
        db_session.add(
            SnapshotMessageRevision(
                snapshot_id=later.id,
                message_id=message.id,
                revision_id=archive.revisions[message.external_id].id,
            )
        )
    db_session.commit()
    copied = tone_compute.build_tone_facts_incremental(
        db_session, archive.corpus.id, later.id, hardware_tier="cpu_only"
    )
    db_session.commit()
    assert first["status"] == "done"
    assert copied["status"] == "done"
    assert copied["reused"] > 0
    assert _fact_signature(db_session, archive.corpus.id, later.id)


def _write_json_export(path: Path, messages: list[dict], *, chat_id: str, name: str) -> Path:
    path.write_text(
        json.dumps(
            {"id": chat_id, "name": name, "type": "private_supergroup", "messages": messages},
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return path


def test_import_merged_exports_preserves_media_type_json_and_html(
    db_session: Session, tmp_path: Path
) -> None:
    json_messages = [
        {
            "id": 1,
            "type": "message",
            "date": "2024-06-17T12:00:00",
            "from": "Анна",
            "from_id": "user1",
            "media_type": "voice_message",
            "text": "",
        },
        {
            "id": 2,
            "type": "message",
            "date": "2024-06-17T12:01:00",
            "from": "Борис",
            "from_id": "user2",
            "media_type": "sticker",
            "sticker_emoji": "👋",
            "file": "stickers/one.webp",
            "forwarded_from": "Вымышленный канал",
            "text": "",
        },
        {
            "id": 3,
            "type": "message",
            "date": "2024-06-17T12:02:00",
            "from": "Анна",
            "from_id": "user1",
            "text": "Обычный текст",
        },
    ]
    older = _write_json_export(
        tmp_path / "media_old.json", json_messages, chat_id="media-chat", name="Медиа чат"
    )
    newer = _write_json_export(
        tmp_path / "media_new.json", json_messages, chat_id="media-chat", name="Медиа чат"
    )
    html_root = tmp_path / "media_html"
    html_root.mkdir()
    (html_root / "messages.html").write_text(
        """<!DOCTYPE html><html><head><meta charset="utf-8"><title>Медиа чат</title></head>
        <body><div class="history">
        <div class="message default clearfix" id="message1"><div class="body">
        <div class="pull_right date details" title="17 June 2024, 12:00:00">12:00</div>
        <div class="from_name">Анна</div>
        <div class="media_wrap clearfix">
          <div class="media clearfix pull_left media_voice_message">
            <div class="body"><div class="title bold">Voice message</div>
            <div class="status details">00:03</div></div>
          </div>
        </div></div></div>
        <div class="message default clearfix" id="message2"><div class="body">
        <div class="pull_right date details" title="17 June 2024, 12:01:00">12:01</div>
        <div class="from_name">Борис</div>
        <div class="media_wrap clearfix">
          <a class="sticker_wrap clearfix pull_left" href="stickers/one.webp">👋</a>
          <div class="title bold">Sticker</div>
        </div>
        <div class="text"></div></div></div>
        <div class="message default clearfix" id="message3"><div class="body">
        <div class="pull_right date details" title="17 June 2024, 12:02:00">12:02</div>
        <div class="from_name">Анна</div>
        <div class="text">Обычный текст</div></div></div>
        </div></body></html>""",
        encoding="utf-8",
    )

    def _import(exports: list[Path], store_name: str) -> dict[str, Message]:
        corpus = Corpus(name=store_name, language="ru", privacy_policy="LOCAL_ONLY")
        db_session.add(corpus)
        db_session.commit()
        store = ContentAddressedStore(tmp_path / store_name)
        ImportService(db_session).import_merged_exports(
            corpus, [ExportInput(path) for path in exports], store=store
        )
        rows = list(
            db_session.scalars(
                select(Message)
                .join(Conversation, Conversation.id == Message.conversation_id)
                .where(Conversation.corpus_id == corpus.id)
            )
        )
        return {row.external_id: row for row in rows}

    json_merged = _import([older, newer], "json-merge")
    assert json_merged["1"].raw_metadata["media_type"] == "voice_message"
    assert json_merged["2"].raw_metadata["media_type"] == "sticker"
    assert json_merged["2"].raw_metadata["sticker_emoji"] == "👋"
    assert json_merged["2"].raw_metadata["forwarded_from"] == "Вымышленный канал"

    mixed = _import([older, html_root], "html-json-merge")
    assert mixed["1"].raw_metadata["media_type"] == "voice_message"
    assert mixed["2"].raw_metadata["media_type"] == "sticker"
    assert mixed["2"].raw_metadata.get("sticker_emoji") == "👋"


def _cascade_archive(session: Session, reacted: int) -> tuple[Corpus, CorpusSnapshot]:
    corpus = Corpus(name=f"Каскад {reacted}", language="ru", privacy_policy="LOCAL_ONLY")
    session.add(corpus)
    session.flush()
    conversation = Conversation(
        corpus_id=corpus.id,
        platform="telegram",
        source_namespace="invented",
        external_id=f"cascade-{reacted}",
        title="Каскад",
    )
    person = Participant(corpus_id=corpus.id, display_name="Анна", pseudonym="anna")
    session.add_all([conversation, person])
    snapshot = CorpusSnapshot(
        corpus_id=corpus.id,
        source_hash="e" * 64,
        manifest_hash="f" * 64,
        message_count=reacted + 1,
        label="cascade",
    )
    session.add(snapshot)
    session.flush()
    start = datetime(2024, 4, 1, 12, 0, tzinfo=UTC)
    for index in range(reacted + 1):
        sent_at = start + timedelta(minutes=index)
        text = f"Сообщение {index} про стенд."
        message = Message(
            id=new_id(),
            conversation_id=conversation.id,
            external_id=str(index + 1),
            sender_id=person.id,
            sent_at=sent_at,
            source_local_timestamp=sent_at.isoformat(),
            resolved_timestamp=sent_at,
            raw_metadata={},
        )
        revision = MessageRevision(
            message_id=message.id,
            text=text,
            text_hash=text_hash(text),
            language="ru",
        )
        session.add_all([message, revision])
        session.flush()
        session.add(
            SnapshotMessageRevision(
                snapshot_id=snapshot.id,
                message_id=message.id,
                revision_id=revision.id,
            )
        )
        if index < reacted:
            session.add(
                SnapshotMessageReactor(
                    snapshot_id=snapshot.id,
                    message_id=message.id,
                    reaction_key="👍",
                    reactor_external_id="user-reactor",
                    participant_id=person.id,
                    reacted_at=sent_at + timedelta(seconds=5),
                    source="export",
                    corpus_id=corpus.id,
                    revision_id=revision.id,
                    names_listed=1,
                    names_total=1,
                )
            )
    session.commit()
    return corpus, snapshot


def test_cascades_query_count_stays_bounded_as_reactions_grow(db_session: Session) -> None:
    small_corpus, small_snapshot = _cascade_archive(db_session, 5)
    large_corpus, large_snapshot = _cascade_archive(db_session, 40)
    counts_small, stop_small = _count_sql(db_session)
    snapshot_reaction_cascades(db_session, small_corpus.id, small_snapshot.id)
    stop_small()
    counts_large, stop_large = _count_sql(db_session)
    snapshot_reaction_cascades(db_session, large_corpus.id, large_snapshot.id)
    stop_large()
    assert counts_small["n"] == counts_large["n"]
    assert counts_large["n"] < 20


def test_lottery_sample_defaults_match_explicit_versions(db_session: Session) -> None:
    archive = build_tone_archive(db_session)
    build_tone_facts(db_session, archive.corpus.id, archive.snapshot.id)
    db_session.commit()
    default_rows, default_diag = lottery_sample(
        db_session,
        archive.corpus.id,
        archive.snapshot.id,
        seed="wave5",
        target_size=4,
    )
    explicit_rows, explicit_diag = lottery_sample(
        db_session,
        archive.corpus.id,
        archive.snapshot.id,
        seed="wave5",
        target_size=4,
        cue_version=CUE_VERSION,
        codebook_version=CODEBOOK_VERSION,
    )
    assert [row["message_id"] for row in default_rows] == [
        row["message_id"] for row in explicit_rows
    ]
    assert default_diag == explicit_diag
    assert default_rows[0]["strata"]["cue_version"] == CUE_VERSION
    assert default_rows[0]["strata"]["codebook_version"] == CODEBOOK_VERSION


def _reply_archive(session: Session, replies: int) -> Corpus:
    corpus = Corpus(name=f"Граф {replies}", language="ru", privacy_policy="LOCAL_ONLY")
    session.add(corpus)
    session.flush()
    conversation = Conversation(
        corpus_id=corpus.id,
        platform="telegram",
        source_namespace="invented",
        external_id=f"graph-{replies}",
        title="Граф",
    )
    anna = Participant(corpus_id=corpus.id, display_name="Анна", pseudonym="anna")
    boris = Participant(corpus_id=corpus.id, display_name="Борис", pseudonym="boris")
    session.add_all([conversation, anna, boris])
    snapshot = CorpusSnapshot(
        corpus_id=corpus.id,
        source_hash="1" * 64,
        manifest_hash="2" * 64,
        message_count=replies + 1,
        label="graph",
    )
    session.add(snapshot)
    session.flush()
    start = datetime(2024, 5, 1, 10, 0, tzinfo=UTC)
    previous_ext = None
    for index in range(replies + 1):
        sent_at = start + timedelta(minutes=index)
        sender = anna if index % 2 == 0 else boris
        text = f"Реплика {index} предлагает проверить стенд и журнал."
        message = Message(
            id=new_id(),
            conversation_id=conversation.id,
            external_id=str(index + 1),
            sender_id=sender.id,
            sent_at=sent_at,
            source_local_timestamp=sent_at.isoformat(),
            resolved_timestamp=sent_at,
            reply_to_external_id=previous_ext,
            raw_metadata={},
        )
        revision = MessageRevision(
            message_id=message.id,
            text=text,
            text_hash=text_hash(text),
            language="ru",
        )
        session.add_all([message, revision])
        session.flush()
        session.add(
            SnapshotMessageRevision(
                snapshot_id=snapshot.id,
                message_id=message.id,
                revision_id=revision.id,
            )
        )
        previous_ext = message.external_id
    session.commit()
    return corpus


def test_conversation_graph_queries_scale_with_batches_not_replies(
    db_session: Session,
) -> None:
    small = _reply_archive(db_session, 5)
    large = _reply_archive(db_session, 40)
    small_counts, stop_small = _count_sql(db_session, selects_only=True)
    ConversationGraphService(db_session).create(small.id, include_encoder=False)
    stop_small()
    large_counts, stop_large = _count_sql(db_session, selects_only=True)
    ConversationGraphService(db_session).create(large.id, include_encoder=False)
    stop_large()
    assert large_counts["n"] <= small_counts["n"] + 8
    assert large_counts["n"] < 80


def test_conversation_graph_result_bytes_cap_and_bounded_checkpoint(
    db_session: Session,
) -> None:
    corpus = _reply_archive(db_session, 6)
    service = ConversationGraphService(db_session)
    run = service.create(corpus.id, include_encoder=False)
    tasks = service._tasks(run.id)
    checkpoint = tasks["candidate_generation"].checkpoint or {}
    history = checkpoint.get("history") or []
    pending = checkpoint.get("pending_history") or []
    assert len(history) <= int(run.configuration["candidate_limit"])
    assert len(pending) <= 6
    budget = checkpoint.get("budget") or {}
    assert int(budget.get("result_bytes") or 0) > 0
    assert int(budget.get("result_bytes") or 0) < int(
        service.settings.analysis_streaming_max_result_bytes
    )

    pending = ConversationGraphService(db_session).create(
        corpus.id, include_encoder=False, execute=False, force=True
    )
    preflight = dict(pending.configuration.get("resource_preflight") or {})
    caps = dict(preflight.get("configured_resource_caps") or {})
    caps["max_result_bytes"] = 1
    pending.configuration = {
        **pending.configuration,
        "resource_preflight": {**preflight, "configured_resource_caps": caps},
    }
    db_session.commit()
    with pytest.raises(StreamingBudgetExceeded) as exceeded:
        ConversationGraphService(db_session).execute(pending.id)
    assert exceeded.value.reason == "result_bytes"


def test_play_cues_chunks_large_message_id_lists(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    from prometheus_observatory.tone import facts as tone_facts
    from prometheus_observatory.tone.facts import play_cues

    archive = build_tone_archive(db_session)
    build_tone_facts(db_session, archive.corpus.id, archive.snapshot.id)
    db_session.commit()
    ids = list(
        db_session.scalars(
            select(SnapshotMessageRevision.message_id).where(
                SnapshotMessageRevision.snapshot_id == archive.snapshot.id
            )
        )
    )
    assert len(ids) >= 6
    expected = play_cues(db_session, archive.corpus.id, archive.snapshot.id, ids)
    monkeypatch.setattr(tone_facts, "_PLAY_CUES_IN_CHUNK", 3)

    in_queries = 0

    def _count(_conn, _cursor, statement, parameters, _context, _executemany) -> None:
        nonlocal in_queries
        if "snapshot_tone_facts" in statement and "IN (" in statement.upper():
            in_queries += 1
            if isinstance(parameters, (tuple, list)):
                assert len(parameters) <= 10

    bind = db_session.get_bind()
    event.listen(bind, "before_cursor_execute", _count)
    try:
        chunked = play_cues(db_session, archive.corpus.id, archive.snapshot.id, ids)
    finally:
        event.remove(bind, "before_cursor_execute", _count)

    assert chunked == expected
    assert in_queries == (len(ids) + 2) // 3

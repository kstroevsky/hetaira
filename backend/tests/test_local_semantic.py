from __future__ import annotations

import hashlib
from datetime import UTC, datetime, timedelta

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from prometheus_observatory.api import router
from prometheus_observatory.database import get_session
from prometheus_observatory.local_semantic import distinctive_words
from prometheus_observatory.models import (
    ContinuingThread,
    Conversation,
    Corpus,
    CorpusSnapshot,
    Message,
    MessageRevision,
    Participant,
    SnapshotMessageRevision,
    new_id,
)


def _seed_russian_corpus(session: Session, name: str) -> dict[str, str]:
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
            external_id="chat-sem",
            title="Научный чат",
        )
    )
    pa = Participant(id=new_id(), corpus_id=corpus_id, display_name="Анна", pseudonym="P01")
    pb = Participant(id=new_id(), corpus_id=corpus_id, display_name="Борис", pseudonym="P02")
    pc = Participant(id=new_id(), corpus_id=corpus_id, display_name="Вера", pseudonym="P03")
    session.add_all([pa, pb, pc])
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

    base = datetime(2026, 8, 1, 10, 0, tzinfo=UTC)
    specs = [
        (
            "1",
            pa.id,
            None,
            "Вышло новое исследование про влияние глубокого сна на память и консолидацию.",
        ),
        (
            "2",
            pb.id,
            "1",
            "Согласен, исследования памяти показывают, что фазы сна критически важны.",
        ),
        (
            "3",
            pc.id,
            "2",
            "Но однако стоит уточнить выборку в этом исследовании — там было мало участников.",
        ),
        (
            "4",
            pa.id,
            "3",
            "Точнее, выборка небольшая, но результаты по консолидации памяти воспроизводятся.",
        ),
        (
            "5",
            pb.id,
            None,
            "Сегодня приготовил отличный кофе и погулял в парке под дождём.",
        ),
        (
            "6",
            pc.id,
            "5",
            "Отличная погода для прогулки, рад за тебя!",
        ),
    ]
    for idx, (ext, sid, reply_to, text) in enumerate(specs, start=1):
        mid = new_id()
        rid = new_id()
        dt = base + timedelta(minutes=idx * 10)
        session.add(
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
    return {"corpus_id": corpus_id, "snapshot_id": snap_id, "pa": pa.id, "pb": pb.id}


def test_local_russian_semantic_search_and_readonly_thread_suggestions(
    db_session: Session,
) -> None:
    a = _seed_russian_corpus(db_session, "Корпус А")
    b = _seed_russian_corpus(db_session, "Корпус Б")

    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_session] = lambda: db_session
    client = TestClient(app)

    # 1. Local semantic search matches inflected Russian word forms (исследований / сном / памяти)
    res = client.post(
        f"/api/corpora/{a['corpus_id']}/semantic-search",
        json={"query": "исследований памяти во сне", "limit": 5},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["privacy_mode"] == "LOCAL_ONLY"
    assert len(body["hits"]) >= 2
    assert "сон" in body["query_lemmas"] or "память" in body["query_lemmas"]
    # Top hit should be about sleep & memory research, not coffee!
    assert "памят" in body["hits"][0]["text"].lower() or "сн" in body["hits"][0]["text"].lower()

    # Cross-corpus participant filter must return 404
    bad_part = client.post(
        f"/api/corpora/{a['corpus_id']}/semantic-search",
        json={"query": "память", "participant_id": b["pa"]},
    )
    assert bad_part.status_code == 404

    # 2. Thread suggestions discover the 4-turn reply chain without auto-creating DB rows
    sug = client.get(f"/api/corpora/{a['corpus_id']}/thread-suggestions")
    assert sug.status_code == 200
    sug_body = sug.json()
    assert sug_body["privacy_mode"] == "LOCAL_ONLY"
    assert sug_body["requires_human_confirmation"] is True
    assert len(sug_body["suggestions"]) == 1
    first = sug_body["suggestions"][0]
    assert first["message_count"] == 4
    assert first["distinct_participants"] == 3
    assert len(first["sample_members"]) == 4

    # Verify strictly read-only (zero ContinuingThread rows auto-created!)
    threads_in_db = db_session.scalar(
        select(func.count(ContinuingThread.id)).where(
            ContinuingThread.corpus_id == a["corpus_id"]
        )
    )
    assert threads_in_db == 0
    # Keywords and suggested_title must exclude Russian function/stopwords
    assert first["keywords"]
    for stop in ("не", "на", "мы", "по", "за", "но", "новый"):
        assert stop not in first["keywords"]
    assert len(first["member_refs"]) == 4


def test_thread_suggestions_preserve_all_member_refs_and_merge_cross_episode_chains(
    db_session: Session,
) -> None:
    corpus_id = new_id()
    db_session.add(
        Corpus(
            id=corpus_id,
            name="Кросс-эпизоды",
            language="ru",
            privacy_policy="LOCAL_ONLY",
        )
    )
    db_session.flush()
    conv_id = new_id()
    db_session.add(
        Conversation(
            id=conv_id,
            corpus_id=corpus_id,
            platform="telegram",
            source_namespace="telegram",
            external_id="chat-cross",
            title="Инженерный чат",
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
            source_hash="src-cross",
            manifest_hash="man-cross",
            message_count=10,
            label="v1",
        )
    )
    db_session.flush()

    ep1 = datetime(2026, 8, 1, 10, 0, tzinfo=UTC)
    ep2 = datetime(2026, 8, 3, 14, 0, tzinfo=UTC)  # >48h later, same topic!
    specs = [
        (
            "1",
            pa.id,
            None,
            ep1,
            "Не на мы по за — проблема в таймаутах очереди миграций базы данных.",
        ),
        (
            "2",
            pb.id,
            "1",
            ep1 + timedelta(minutes=3),
            "Подтверждаю, очередь миграций тормозит релиз и ломает стенд.",
        ),
        (
            "3",
            pa.id,
            "2",
            ep1 + timedelta(minutes=6),
            "Замерим задержку очереди миграций и проверим квантили стенда.",
        ),
        (
            "4",
            pb.id,
            "3",
            ep1 + timedelta(minutes=9),
            "Ок, снимем профилирование миграций базы данных к вечеру.",
        ),
        (
            "5",
            pa.id,
            "4",
            ep1 + timedelta(minutes=12),
            "Фиксируем перенос релиза до стабилизации очереди миграций.",
        ),
        # Episode 2 (48h later, separate reply tree on the exact same topic!)
        (
            "6",
            pb.id,
            None,
            ep2,
            "Вернулись к очереди миграций базы данных после замеров стенда.",
        ),
        (
            "7",
            pa.id,
            "6",
            ep2 + timedelta(minutes=4),
            "Задержка очереди миграций упала вдвое, интеграционный стенд стабилен.",
        ),
        (
            "8",
            pb.id,
            "7",
            ep2 + timedelta(minutes=8),
            "Значит можно выпускать релиз с миграциями без временных моков.",
        ),
        (
            "9",
            pa.id,
            "8",
            ep2 + timedelta(minutes=12),
            "Согласна, протокол проверки миграций полностью подтвердился.",
        ),
        (
            "10",
            pb.id,
            "9",
            ep2 + timedelta(minutes=16),
            "Закрываем инцидент по очереди миграций и сохраняем метрики стенда.",
        ),
    ]
    for ext, sid, reply_to, dt, text in specs:
        mid = new_id()
        rid = new_id()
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

    res = client.get(f"/api/corpora/{corpus_id}/thread-suggestions")
    assert res.status_code == 200
    sugs = res.json()["suggestions"]
    # Two lexically-linked sessions (>48h apart) merge into one cross-episode thread of 10 turns.
    assert len(sugs) == 1
    merged = sugs[0]
    assert merged["message_count"] == 10
    assert len(merged["sample_members"]) == 6
    assert len(merged["member_refs"]) == 10
    assert merged["members_truncated"] is False
    assert merged["span_hours"] >= 48.0
    assert any(k in {"миграция", "очередь", "стенд", "база"} for k in merged["keywords"])
    for stop in ("не", "на", "мы", "по", "за"):
        assert stop not in merged["keywords"]


def test_distinctive_words_are_relative_repeated_and_skip_names() -> None:
    talks = [
        ["Миграция упала на стенде, миграцию чиним.", "Анна, стенд снова упал. Релиз ждёт."],
        ["Релиз готов, метрики поиска растут.", "Метрики смотрели: Анна и Анна. Релиз!"],
        ["Просто привет."],
    ]
    words = distinctive_words(talks, skip=frozenset({"анна"}))
    assert words[0] == ["миграция", "стенд"]  # inflected forms are one word
    assert words[1] == ["метрика", "релиз"]  # used in both talks, but more often here
    assert words[2] == []  # nothing is repeated
    assert distinctive_words([talks[0]]) == [[]]  # nothing to compare with

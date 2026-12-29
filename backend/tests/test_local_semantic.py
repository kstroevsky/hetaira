from __future__ import annotations

import hashlib
from datetime import UTC, datetime, timedelta

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import delete, func, select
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
    SnapshotTurnEmbedding,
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


def test_embedding_status_indexing_and_dense_reranker_api_endpoints(
    db_session: Session, monkeypatch
) -> None:
    """Verify /embeddings/status, /embeddings/index, /embeddings/jobs/{id}, and dense search API."""
    import json
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    from prometheus_observatory.config import get_settings

    a = _seed_russian_corpus(db_session, "Корпус Эмбеддинги А")
    b = _seed_russian_corpus(db_session, "Корпус Эмбеддинги Б")

    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_session] = lambda: db_session
    client = TestClient(app)

    # 1. When PROMETHEUS_LOCAL_EMBEDDING_BASE_URL is unset -> honest unconfigured status & 422 index
    settings = get_settings()
    monkeypatch.setattr(settings, "local_embedding_base_url", None)
    monkeypatch.setattr(settings, "local_reranker_base_url", None)

    st_off = client.get(f"/api/corpora/{a['corpus_id']}/embeddings/status")
    assert st_off.status_code == 200
    body_off = st_off.json()
    assert body_off["configured"] is False
    assert body_off["total_turns"] == 6
    assert body_off["indexed_turns"] == 0

    idx_off = client.post(f"/api/corpora/{a['corpus_id']}/embeddings/index", json={"sync": True})
    assert idx_off.status_code == 422

    # 2. Stand up loopback mock Ollama (/v1/embeddings) + mock cross-encoder (/rerank)
    def _vec(text: str) -> list[float]:
        low = text.casefold()
        v = [0.05, 0.05, 0.05]
        if any(k in low for k in ("сна", "сон", "память", "sleep", "memory")):
            v[0] += 1.0
        if any(k in low for k in ("кофе", "парке", "прогулк", "coffee")):
            v[1] += 1.0
        if any(k in low for k in ("выборк", "уточнить")):
            v[2] += 1.0
        return v

    class _LocalServer(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            return

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            if self.path == "/v1/embeddings":
                resp: object = {
                    "data": [
                        {"index": i, "embedding": _vec(t)} for i, t in enumerate(body["input"])
                    ]
                }
            elif self.path == "/rerank":
                resp = {
                    "results": [
                        {
                            "index": i,
                            "relevance_score": (4.0 if "консолидац" in d else -2.0),
                        }
                        for i, d in enumerate(body["documents"])
                    ]
                }
            else:
                self.send_response(404)
                self.end_headers()
                return
            raw = json.dumps(resp).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    srv = HTTPServer(("127.0.0.1", 0), _LocalServer)
    port = srv.server_address[1]
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    try:
        monkeypatch.setattr(settings, "local_embedding_base_url", f"http://127.0.0.1:{port}/v1")
        monkeypatch.setattr(settings, "local_embedding_model", "bge-m3")
        monkeypatch.setattr(settings, "local_embedding_revision", "api-test-r1")
        monkeypatch.setattr(settings, "local_reranker_base_url", f"http://127.0.0.1:{port}")
        monkeypatch.setattr(settings, "local_reranker_model", "BAAI/bge-reranker-v2-m3")

        # Sync indexing via POST /embeddings/index
        idx_res = client.post(
            f"/api/corpora/{a['corpus_id']}/embeddings/index",
            json={"snapshot_id": a["snapshot_id"], "batch_size": 3, "sync": True},
        )
        assert idx_res.status_code == 202
        job = idx_res.json()
        assert job["status"] == "completed"
        assert job["indexed_new"] == 6
        assert job["total_turns"] == 6
        assert job["dimensions"] == 3

        # Job endpoint enforces strict corpus isolation (404 on corpus B)
        job_a = client.get(f"/api/corpora/{a['corpus_id']}/embeddings/jobs/{job['id']}")
        job_b = client.get(f"/api/corpora/{b['corpus_id']}/embeddings/jobs/{job['id']}")
        assert job_a.status_code == 200
        assert job_b.status_code == 404

        # Status now reports complete=True + reranker_configured=True + latest_job
        st_on = client.get(f"/api/corpora/{a['corpus_id']}/embeddings/status").json()
        assert st_on["configured"] is True
        assert st_on["complete"] is True
        assert st_on["indexed_turns"] == 6
        assert st_on["reranker_configured"] is True
        assert st_on["reranker_model"] == "BAAI/bge-reranker-v2-m3"
        assert st_on["latest_job"]["id"] == job["id"]

        # POST /semantic-search automatically uses persisted dense + cross-encoder reranker!
        s_dense = client.post(
            f"/api/corpora/{a['corpus_id']}/semantic-search",
            json={"query": "sleep and memory consolidation", "limit": 5},
        )
        assert s_dense.status_code == 200
        s_body = s_dense.json()
        assert s_body["method"] == "local_contextual_dense:bge-m3+rerank:BAAI/bge-reranker-v2-m3"
        assert s_body["dense_backend"] == "sqlite_float32"
        assert s_body["reranker_model"] == "BAAI/bge-reranker-v2-m3"
        assert s_body["partial_index"] is False
        assert s_body["hits"]
        assert "консолидац" in s_body["hits"][0]["text"]

        # Explicit engine_mode="tfidf_lsa" still bypasses dense/reranker cleanly
        s_tfidf = client.post(
            f"/api/corpora/{a['corpus_id']}/semantic-search",
            json={"query": "сон память", "engine_mode": "tfidf_lsa", "limit": 5},
        )
        assert s_tfidf.status_code == 200
        assert s_tfidf.json()["method"] == "local_russian_pymorphy3_tfidf_lsa_v1"
        assert s_tfidf.json()["dense_backend"] is None
        assert s_tfidf.json()["fallback_reason"] is None

        # A partly read archive keeps the full word search: the model would hide unread turns.
        search_url = f"/api/corpora/{a['corpus_id']}/semantic-search"
        unread = db_session.scalars(select(SnapshotTurnEmbedding.id).limit(1)).one()
        db_session.execute(delete(SnapshotTurnEmbedding).where(SnapshotTurnEmbedding.id == unread))
        db_session.commit()
        partial = client.post(search_url, json={"query": "сон память"}).json()
        assert partial["method"] == "local_russian_pymorphy3_tfidf_lsa_v1"
        assert partial["fallback_reason"] is None
        forced = client.post(search_url, json={"query": "сон память", "engine_mode": "dense"})
        assert forced.json()["partial_index"] is True
        client.post(f"/api/corpora/{a['corpus_id']}/embeddings/index", json={"sync": True})

        # Nothing read yet: refuse instead of embedding the whole archive in one request.
        unindexed = client.post(
            f"/api/corpora/{b['corpus_id']}/semantic-search",
            json={"query": "сон память", "engine_mode": "dense"},
        )
        assert unindexed.status_code == 422

        # The model goes away: the default search still answers and says how it searched.
        monkeypatch.setattr(settings, "local_embedding_base_url", "http://127.0.0.1:1/v1")
        down = client.post(search_url, json={"query": "сон память"})
        assert down.status_code == 200
        assert down.json()["method"] == "local_russian_pymorphy3_tfidf_lsa_v1"
        assert down.json()["fallback_reason"] == "локальная модель недоступна"
        assert down.json()["hits"]
        forced_down = client.post(search_url, json={"query": "сон память", "engine_mode": "dense"})
        assert forced_down.status_code == 503
        assert "127.0.0.1" not in forced_down.json()["detail"]
    finally:
        srv.shutdown()
        srv.server_close()

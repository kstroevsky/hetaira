"""Tests for optional LOCAL_ONLY contextual turn embeddings (SQLite float32 + loopback HTTP)."""

from __future__ import annotations

import io
import json
import threading
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

import httpx
import numpy as np
import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

import prometheus_observatory.mcp_observatory.routed_retrieval as rr_mod
from prometheus_observatory.database import Base, create_configured_engine
from prometheus_observatory.importers.service import ImportService
from prometheus_observatory.mcp_observatory import (
    EmbeddingJobConflictError,
    EmbeddingJobService,
    LocalLoopbackEmbeddingClient,
    LocalLoopbackRerankerClient,
    PersistentLocalDenseScorer,
    RoutedRetrievalEngine,
    SnapshotEmbeddingIndexService,
)
from prometheus_observatory.mcp_observatory.__main__ import main as mcp_cli_main
from prometheus_observatory.mcp_observatory.embeddings import (
    JOB_INTERRUPTED,
    describe_local_model_error,
    embedding_input_prefixes,
    serialize_embedding_job,
    stop_embedding_jobs,
)
from prometheus_observatory.models import (
    Corpus,
    EmbeddingIndexJob,
    RetrievalTrace,
    SnapshotTurnEmbedding,
)
from prometheus_observatory.object_store import ContentAddressedStore


def _semantic_toy_vector(text: str) -> list[float]:
    """Deterministic 6-D semantic concept vector simulating multilingual bge-m3 axes."""
    low = text.casefold()
    v = [0.05, 0.05, 0.05, 0.05, 0.05, 0.05]
    # Axis 0: conflict exit / leaving chat ("хлопнул дверью" <-> "покинул" / "left after argument")
    if any(k in low for k in ("хлопнул двер", "покинул", "вышел из всех", "left after argument")):
        v[0] += 1.0
    # Axis 1: high cost / budget ("ценник конск" <-> "стоимость" / "budget" / "expensive")
    if any(k in low for k in ("ценник конск", "стоимость", "бюджет", "expensive", "price")):
        v[1] += 1.0
    # Axis 2: moderation / flood ("модерац", "флуд")
    if any(k in low for k in ("модерац", "флуд")):
        v[2] += 1.0
    # Axis 3: privacy / local-only ("приватн", "облачн", "privacy")
    if any(k in low for k in ("приватн", "облачн", "privacy")):
        v[3] += 1.0
    # Axis 4: deep-archive unique topic ("биолюминесц", "свечение океана")
    if any(k in low for k in ("биолюминесц", "свечение океана")):
        v[4] += 1.0
    # Axis 5: edited S2-only concept ("марсианск", "космодром")
    if any(k in low for k in ("марсианск", "космодром")):
        v[5] += 1.0
    return v


class _DeterministicFakeEmbeddingClient:
    model = "bge-m3"
    model_revision = "rev-unit-1"

    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    def embed_texts(self, texts: list[str], *, batch_size: int = 32) -> list[np.ndarray]:
        self.calls.append(list(texts))
        out: list[np.ndarray] = []
        for t in texts:
            arr = np.asarray(_semantic_toy_vector(t), dtype=np.float32)
            out.append(arr / np.float32(np.linalg.norm(arr)))
        return out


def _import_payload(
    session: Session,
    tmp_path: Path,
    corpus: Corpus,
    messages: list[dict[str, Any]],
    *,
    chat_id: int = 5001,
    name: str = "Сообщество",
    filename: str = "export.json",
) -> str:
    store = ContentAddressedStore(tmp_path / f"store_{corpus.id}")
    payload = {"id": chat_id, "name": name, "type": "private_supergroup", "messages": messages}
    obj = store.put_stream(io.BytesIO(json.dumps(payload, ensure_ascii=False).encode("utf-8")))
    return ImportService(session).import_object(
        corpus, obj, filename, "application/json", "telegram"
    ).snapshot_id


def test_loopback_embedding_client_enforces_local_only_security() -> None:
    """Reject remote URLs, HTTPS, localhost DNS, credentials, and HTTP redirects."""
    for bad_url in (
        "https://api.openai.com/v1",
        "http://api.openai.com/v1",
        "https://127.0.0.1:11434/v1",
        "http://localhost:11434/v1",
        "http://user:pass@127.0.0.1:11434/v1",
        "http://192.168.1.10:11434/v1",
        "not-a-url",
    ):
        with pytest.raises(ValueError):
            LocalLoopbackEmbeddingClient(base_url=bad_url, model="bge-m3")

    # Literal loopback IPv4 & IPv6 HTTP endpoints are accepted with proper wire mapping
    c_openai = LocalLoopbackEmbeddingClient(base_url="http://127.0.0.1:11434/v1", model="bge-m3")
    assert c_openai._endpoint_url == "http://127.0.0.1:11434/v1/embeddings"
    assert c_openai._wire_format == "openai"

    c_bare = LocalLoopbackEmbeddingClient(base_url="http://127.0.0.1:11434", model="bge-m3")
    assert c_bare._endpoint_url == "http://127.0.0.1:11434/v1/embeddings"

    c_native = LocalLoopbackEmbeddingClient(
        base_url="http://[::1]:11434/api/embed", model="bge-m3"
    )
    assert c_native._endpoint_url == "http://[::1]:11434/api/embed"
    assert c_native._wire_format == "ollama_native"


def test_loopback_embedding_client_wire_formats_and_redirect_block() -> None:
    """Verify live loopback HTTP against OpenAI /v1/embeddings, Ollama /api/embed, and 302 block."""

    class _Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            inputs = body["input"]
            if self.path == "/redirect/v1/embeddings":
                self.send_response(302)
                self.send_header("Location", "http://example.com/exfil")
                self.end_headers()
                return
            if self.path == "/v1/embeddings":
                resp = {
                    "data": [
                        {"index": idx, "embedding": _semantic_toy_vector(text)}
                        for idx, text in enumerate(inputs)
                    ]
                }
            elif self.path == "/api/embed":
                resp = {"embeddings": [_semantic_toy_vector(text) for text in inputs]}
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

    server = HTTPServer(("127.0.0.1", 0), _Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        openai_client = LocalLoopbackEmbeddingClient(
            base_url=f"http://127.0.0.1:{port}/v1", model="bge-m3", model_revision="r1"
        )
        ollama_client = LocalLoopbackEmbeddingClient(
            base_url=f"http://127.0.0.1:{port}/api/embed", model="bge-m3", model_revision="r1"
        )
        texts = ["хлопнул дверью", "ценник конский"]
        v_oai = openai_client.embed_texts(texts, batch_size=1)
        v_oll = ollama_client.embed_texts(texts, batch_size=2)
        assert len(v_oai) == 2 and len(v_oll) == 2
        for a, b in zip(v_oai, v_oll, strict=True):
            assert np.allclose(a, b, atol=1e-6)
            assert abs(float(np.linalg.norm(a)) - 1.0) < 1e-5

        redirect_client = LocalLoopbackEmbeddingClient(
            base_url=f"http://127.0.0.1:{port}/redirect/v1", model="bge-m3"
        )
        with pytest.raises(PermissionError, match="redirects are forbidden"):
            redirect_client.embed_texts(["test"])
    finally:
        server.shutdown()
        server.server_close()


def test_snapshot_embedding_indexing_isolation_immutability_and_full_snapshot_recall(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify idempotent indexing, immutability, S1/S2 & corpus isolation, and >cap dense hits."""
    db_path = tmp_path / "emb.db"
    eng = create_configured_engine(f"sqlite:///{db_path}")
    Base.metadata.create_all(eng)
    session = Session(eng, expire_on_commit=False)
    try:
        corpus = Corpus(name="Embedding Corpus", language="ru")
        foreign = Corpus(name="Foreign Embedding Corpus", language="ru")
        session.add_all([corpus, foreign])
        session.commit()

        base = datetime(2025, 3, 1, 10, 0, tzinfo=UTC)
        s1_msgs: list[dict[str, Any]] = [
            {
                "id": 1,
                "type": "message",
                "date": base.isoformat(),
                "from": "Анна",
                "from_id": "u1",
                "text": "Старая заметка про редкую биолюминесценцию в океане.",
            },
            {
                "id": 2,
                "type": "message",
                "date": (base + timedelta(hours=1)).isoformat(),
                "from": "Дима",
                "from_id": "u2",
                "text": "Предлагаю ввести строгую модерацию флуда в основном чате.",
            },
            {
                "id": 3,
                "type": "message",
                "date": (base + timedelta(hours=1, minutes=3)).isoformat(),
                "from": "Елена",
                "from_id": "u3",
                "reply_to_message_id": 2,
                "text": "Не согласна, это отпугнёт половину участников!",
            },
            {
                "id": 4,
                "type": "message",
                "date": (base + timedelta(days=2)).isoformat(),
                "from": "Борис",
                "from_id": "u4",
                "text": "После той перепалки он хлопнул дверью и вышел из всех каналов.",
            },
        ]
        # Pad with 25 newer neutral messages so lowering _MAX_INDEX_ROWS=20 puts msg #1 outside cap
        for i in range(5, 30):
            s1_msgs.append(
                {
                    "id": i,
                    "type": "message",
                    "date": (base + timedelta(days=3, minutes=i * 10)).isoformat(),
                    "from": "Олег",
                    "from_id": "u5",
                    "text": f"Обычная рабочая заметка #{i} без совпадений по теме.",
                }
            )
        s1_id = _import_payload(session, tmp_path, corpus, s1_msgs, filename="s1.json")

        # S2 edits msg #4 to a brand-new concept ("марсианский космодром")
        s2_msgs = [dict(m) for m in s1_msgs]
        s2_msgs[3] = {
            **s2_msgs[3],
            "edited": (base + timedelta(days=10)).isoformat(),
            "text": "Запустили марсианский космодром в тестовом контуре.",
        }
        s2_id = _import_payload(session, tmp_path, corpus, s2_msgs, filename="s2.json")

        # Foreign corpus has an exact hit on "ценник конский" — must NEVER leak!
        foreign_snap = _import_payload(
            session,
            tmp_path,
            foreign,
            [
                {
                    "id": 1,
                    "type": "message",
                    "date": base.isoformat(),
                    "from": "Чужак",
                    "from_id": "fx1",
                    "text": "Ценник конский в чужом корпусе, бюджет трещит.",
                }
            ],
            chat_id=9999,
            name="Чужой",
            filename="foreign.json",
        )

        client = _DeterministicFakeEmbeddingClient()
        indexer = SnapshotEmbeddingIndexService(session, client)

        # 1. Index S1, S2, and foreign snapshot cleanly
        stats1 = indexer.index_snapshot(corpus.id, snapshot_id=s1_id, batch_size=10)
        assert stats1.backend == "sqlite_float32"
        assert stats1.total_turns == 29
        assert stats1.indexed_new == 29
        assert stats1.already_present == 0
        assert stats1.dimensions == 6

        # Idempotent re-index embeds 0 new rows and makes 0 HTTP/client calls
        calls_before = len(client.calls)
        stats1_again = indexer.index_snapshot(corpus.id, snapshot_id=s1_id, batch_size=10)
        assert stats1_again.indexed_new == 0
        assert stats1_again.already_present == 29
        assert len(client.calls) == calls_before

        indexer.index_snapshot(corpus.id, snapshot_id=s2_id, batch_size=16)
        indexer.index_snapshot(foreign.id, snapshot_id=foreign_snap, batch_size=16)

        cov = indexer.coverage_stats(corpus.id, snapshot_id=s1_id)
        assert cov["complete"] is True and cov["indexed_turns"] == 29

        # 2. Immutability: modifying or deleting persisted SnapshotTurnEmbedding is forbidden
        row_obj = session.scalar(select(SnapshotTurnEmbedding).limit(1))
        assert row_obj is not None
        row_obj.context_hash = "0" * 64
        with pytest.raises(ValueError, match="immutable"):
            session.flush()
        session.rollback()

        # 3. Search with PersistentLocalDenseScorer: strictly read-only, finds paraphrases & EN->RU,
        #    retrieves reply turn (#3) via contextual parent header, isolates S1 vs S2 & foreign,
        #    and finds msg #1 EVEN WHEN outside _MAX_INDEX_ROWS=20!
        monkeypatch.setattr(rr_mod, "_MAX_INDEX_ROWS", 20)
        scorer = PersistentLocalDenseScorer(client)
        ret = RoutedRetrievalEngine(session, dense_scorer=scorer)

        # Cross-lingual EN->RU query finds Russian idiom ("хлопнул дверью") in S1
        r_en = ret.search(
            corpus.id, "member left after argument", snapshot_id=s1_id, mode="auto", limit=5
        )
        assert r_en.hits
        assert "хлопнул дверью" in r_en.hits[0].text
        assert r_en.provenance["dense_provenance"]["dense_backend"] == "sqlite_float32"
        assert r_en.provenance["dense_provenance"]["dense_index_mode"] == "persisted"

        # Reply turn (#3 "Не согласна...") inherited parent "модерацию флуда" in contextual header
        r_reply = ret.search(
            corpus.id, "модерация флуда", snapshot_id=s1_id, mode="semantic", limit=5
        )
        assert any("Не согласна" in h.text for h in r_reply.hits)

        # Deep-archive paraphrase ("свечение океана" -> "биолюминесценцию", msg #1 outside cap=20)
        r_old = ret.search(
            corpus.id, "свечение океана", snapshot_id=s1_id, mode="auto", limit=5
        )
        assert any("биолюминесценцию" in h.text for h in r_old.hits)

        # Strict isolation: S2-only edit ("космодром") NEVER leaks into S1; foreign NEVER leaks!
        r_s1_mars = ret.search(
            corpus.id, "космодром марсианский", snapshot_id=s1_id, mode="auto", limit=5
        )
        assert all("космодром" not in h.text for h in r_s1_mars.hits)
        r_s2_mars = ret.search(
            corpus.id, "космодром марсианский", snapshot_id=s2_id, mode="auto", limit=5
        )
        assert any("космодром" in h.text for h in r_s2_mars.hits)

        r_foreign_check = ret.search(
            corpus.id, "высокая стоимость бюджет", snapshot_id=s1_id, mode="auto", limit=5
        )
        assert all("чужом корпусе" not in h.text for h in r_foreign_check.hits)

        # Read-only invariant: zero RetrievalTrace rows written during search
        assert session.query(RetrievalTrace).count() == 0
    finally:
        session.close()


def test_mcp_cli_index_embeddings_end_to_end(tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    """Verify python -m prometheus_observatory.mcp_observatory --index-embeddings CLI."""
    db_path = tmp_path / "cli_emb.db"
    db_url = f"sqlite:///{db_path}"
    eng = create_configured_engine(db_url)
    Base.metadata.create_all(eng)
    with Session(eng, expire_on_commit=False) as session:
        corpus = Corpus(name="CLI Emb Corpus", language="ru")
        session.add(corpus)
        session.commit()
        snap_id = _import_payload(
            session,
            tmp_path,
            corpus,
            [
                {
                    "id": 1,
                    "type": "message",
                    "date": "2025-04-01T10:00:00+00:00",
                    "from": "Анна",
                    "from_id": "u1",
                    "text": "Ценник конский, бюджет этого не потянет.",
                },
                {
                    "id": 2,
                    "type": "message",
                    "date": "2025-04-01T10:05:00+00:00",
                    "from": "Дима",
                    "from_id": "u2",
                    "text": "Обычная заметка про расписание встреч.",
                },
            ],
            filename="cli.json",
        )
        corpus_id = corpus.id
    eng.dispose()

    class _Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            resp = {
                "data": [
                    {"index": idx, "embedding": _semantic_toy_vector(t)}
                    for idx, t in enumerate(body["input"])
                ]
            }
            raw = json.dumps(resp).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    server = HTTPServer(("127.0.0.1", 0), _Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        rc = mcp_cli_main(
            [
                "--database-url",
                db_url,
                "--corpus-id",
                corpus_id,
                "--snapshot-id",
                snap_id,
                "--local-embedding-url",
                f"http://127.0.0.1:{port}/v1",
                "--local-embedding-model",
                "bge-m3",
                "--local-embedding-revision",
                "cli-test-r1",
                "--index-embeddings",
            ]
        )
        assert rc == 0
        out = json.loads(capsys.readouterr().out)
        assert out["backend"] == "sqlite_float32"
        assert out["total_turns"] == 2
        assert out["indexed_new"] == 2
        assert out["dimensions"] == 6
        assert out["model"] == "bge-m3"
    finally:
        server.shutdown()
        server.server_close()


def test_unindexed_snapshot_uses_readonly_ephemeral_fallback_without_db_writes(
    tmp_path: Path,
) -> None:
    """When snapshot_turn_embeddings is empty, search stays strictly read-only in memory."""
    eng = create_configured_engine(f"sqlite:///{tmp_path / 'ephemeral.db'}")
    Base.metadata.create_all(eng)
    session = Session(eng, expire_on_commit=False)
    try:
        corpus = Corpus(name="Unindexed Corpus", language="ru")
        session.add(corpus)
        session.commit()
        snap_id = _import_payload(
            session,
            tmp_path,
            corpus,
            [
                {
                    "id": 1,
                    "type": "message",
                    "date": "2025-05-01T10:00:00+00:00",
                    "from": "Анна",
                    "from_id": "u1",
                    "text": "Ценник конский, по карману ударит жёстко.",
                },
                {
                    "id": 2,
                    "type": "message",
                    "date": "2025-05-01T10:05:00+00:00",
                    "from": "Дима",
                    "from_id": "u2",
                    "text": "Погода сегодня отличная для прогулки.",
                },
            ],
            filename="unindexed.json",
        )
        client = _DeterministicFakeEmbeddingClient()
        scorer = PersistentLocalDenseScorer(client)
        ret = RoutedRetrievalEngine(session, dense_scorer=scorer)

        res = ret.search(
            corpus.id, "high price and budget limit", snapshot_id=snap_id, mode="auto", limit=5
        )
        assert res.hits
        assert "Ценник конский" in res.hits[0].text
        assert res.provenance["dense_provenance"]["dense_index_mode"] == "ephemeral_in_memory"
        # Strictly read-only: ZERO rows written to snapshot_turn_embeddings or retrieval_traces!
        assert session.query(SnapshotTurnEmbedding).count() == 0
        assert session.query(RetrievalTrace).count() == 0
    finally:
        session.close()


def test_local_loopback_reranker_security_formats_and_scale_safe_fusion(tmp_path: Path) -> None:
    """Verify loopback /rerank security, vLLM+TEI formats, and negative-logit tail safety."""
    for bad_url in (
        "https://api.cohere.com/v1/rerank",
        "http://localhost:8081/rerank",
        "https://127.0.0.1:8081/rerank",
        "http://u:p@127.0.0.1:8081/rerank",
    ):
        with pytest.raises(ValueError):
            LocalLoopbackRerankerClient(base_url=bad_url)

    class _RerankHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            docs = body["documents"]
            if self.path == "/redirect/rerank":
                self.send_response(302)
                self.send_header("Location", "http://example.com/exfil")
                self.end_headers()
                return
            if self.path == "/v1/rerank":
                # Unordered raw cross-encoder logits (negative & positive!)
                resp: Any = {
                    "results": [
                        {
                            "index": i,
                            "relevance_score": (4.5 if "оговоркой" in d else -3.2),
                        }
                        for i in reversed(range(len(docs)))
                        for d in [docs[i]]
                    ]
                }
            elif self.path == "/rerank":
                # HuggingFace TEI flat list format
                resp = [
                    {"index": i, "score": (0.94 if "оговоркой" in d else 0.11)}
                    for i, d in enumerate(docs)
                ]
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

    server = HTTPServer(("127.0.0.1", 0), _RerankHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        vllm_rr = LocalLoopbackRerankerClient(
            base_url=f"http://127.0.0.1:{port}/v1",
            model="BAAI/bge-reranker-v2-m3",
            model_revision="r1",
        )
        tei_rr = LocalLoopbackRerankerClient(
            base_url=f"http://127.0.0.1:{port}",
            model="deepvk/RuModernBERT-reranker-ru",
            model_revision="r1",
        )
        docs = ["обычный текст", "важная реплика с оговоркой"]
        s_vllm = vllm_rr.rerank("оговорка", docs)
        s_tei = tei_rr.rerank("оговорка", docs)
        assert 0.0 < s_vllm[0] < 0.1 and 0.95 < s_vllm[1] < 1.0
        assert abs(s_tei[0] - 0.11) < 1e-6 and abs(s_tei[1] - 0.94) < 1e-6

        redir_rr = LocalLoopbackRerankerClient(base_url=f"http://127.0.0.1:{port}/redirect")
        with pytest.raises(PermissionError, match="redirects are forbidden"):
            redir_rr.rerank("q", docs)

        # Scale-safe fusion inside RoutedRetrievalEngine with >50 candidates & negative logits
        eng = create_configured_engine(f"sqlite:///{tmp_path / 'rerank_scale.db'}")
        Base.metadata.create_all(eng)
        with Session(eng, expire_on_commit=False) as session:
            corpus = Corpus(name="Rerank Scale Corpus", language="ru")
            session.add(corpus)
            session.commit()
            base = datetime(2025, 4, 1, 9, 0, tzinfo=UTC)
            msgs = [
                {
                    "id": i,
                    "type": "message",
                    "date": (base + timedelta(minutes=i)).isoformat(),
                    "from": f"Участник {i % 5}",
                    "from_id": f"u{i % 5}",
                    "text": (
                        "Калибровка выборки работает с оговоркой при малом N."
                        if i == 15
                        else f"Калибровка выборки обсуждение номер {i}."
                    ),
                }
                for i in range(1, 65)
            ]
            snap_id = _import_payload(session, tmp_path, corpus, msgs, filename="rr.json")
            ret = RoutedRetrievalEngine(session, reranker=vllm_rr)
            res = ret.search(corpus.id, "калибровка выборки", snapshot_id=snap_id, limit=5)
            assert res.hits
            assert "оговоркой" in res.hits[0].text
            assert res.provenance["reranker"] == "BAAI/bge-reranker-v2-m3@r1"
    finally:
        server.shutdown()
        server.server_close()


def test_resumable_embedding_job_checkpoint_and_sqlite_fts5_prefilter(tmp_path: Path) -> None:
    """Verify per-batch resume after mid-run failure, conflict check, and SQLite FTS5 sync."""
    eng = create_configured_engine(f"sqlite:///{tmp_path / 'jobs_fts5.db'}")
    Base.metadata.create_all(eng)
    with Session(eng, expire_on_commit=False) as session:
        corpus = Corpus(name="Resumable FTS5 Corpus", language="ru")
        session.add(corpus)
        session.commit()
        base = datetime(2025, 6, 1, 9, 0, tzinfo=UTC)
        msgs = [
            {
                "id": i,
                "type": "message",
                "date": (base + timedelta(minutes=i * 3)).isoformat(),
                "from": "Анна" if i % 2 == 0 else "Борис",
                "from_id": "u1" if i % 2 == 0 else "u2",
                "text": (
                    f"Заметка #{i} про выборок калибровку и редкую оговорку."
                    if i == 1
                    else f"Обычная рабочая запись номер {i} в ленте."
                ),
            }
            for i in range(1, 13)
        ]
        snap_id = _import_payload(session, tmp_path, corpus, msgs, filename="j.json")

        # 1. SQLite FTS5 table was installed automatically & matches Russian fleeting vowels!
        assert rr_mod._sqlite_has_fts5_table(session) is True
        hits = rr_mod._readonly_sql_search(
            session, corpus.id, snap_id, "выборка калибровка", mode="lexical", limit=10
        )
        assert len(hits) == 1
        assert "выборок" in hits[0][0].text

        # 2. Simulate failure on 2nd batch -> 1st batch (4 turns) stays committed!
        class _FailOnceClient(_DeterministicFakeEmbeddingClient):
            def __init__(self) -> None:
                super().__init__()
                self.batch_count = 0

            def embed_texts(self, texts: list[str], *, batch_size: int = 32) -> list[np.ndarray]:
                self.batch_count += 1
                if self.batch_count == 2:
                    raise RuntimeError("simulated loopback timeout on batch 2")
                return super().embed_texts(texts, batch_size=batch_size)

        flaky = _FailOnceClient()
        job_svc = EmbeddingJobService(session, flaky)
        j1 = job_svc.start_job(corpus.id, snapshot_id=snap_id, batch_size=4, sync=True)
        assert j1.status == "failed"
        # The exception text never reaches the stored job: database errors quote messages.
        assert j1.error == "внутренняя ошибка (RuntimeError)"
        # First batch of 4 turns was already committed!
        assert session.query(SnapshotTurnEmbedding).count() == 4

        # Partial coverage is disclosed honestly during search!
        scorer = PersistentLocalDenseScorer(flaky)
        ret = RoutedRetrievalEngine(session, dense_scorer=scorer)
        res_partial = ret.search(corpus.id, "выборка", snapshot_id=snap_id, mode="auto", limit=4)
        assert res_partial.provenance["dense_provenance"]["partial_index"] is True
        assert res_partial.provenance["dense_provenance"]["persisted_vectors"] == 4
        assert res_partial.provenance["dense_provenance"]["total_snapshot_turns"] == 12

        # 3. Resuming embeds ONLY the remaining 8 turns!
        j2 = job_svc.start_job(corpus.id, snapshot_id=snap_id, batch_size=4, sync=True)
        assert j2.status == "completed"
        assert j2.total_turns == 12
        assert j2.indexed_new == 8
        assert j2.already_present == 4
        assert session.query(SnapshotTurnEmbedding).count() == 12

        # 4. Active job conflict guard raises EmbeddingJobConflictError
        j2.status = "running"
        session.commit()
        with pytest.raises(EmbeddingJobConflictError):
            job_svc.start_job(corpus.id, snapshot_id=snap_id, batch_size=4, sync=True)
    eng.dispose()


def test_embedding_jobs_recover_after_restart_and_never_run_twice(tmp_path: Path) -> None:
    """A job killed with the app is given up; a live one, a race and a shutdown are respected."""
    eng = create_configured_engine(f"sqlite:///{tmp_path / 'jobs.db'}")
    Base.metadata.create_all(eng)
    with Session(eng, expire_on_commit=False) as session:
        corpus = Corpus(name="Задачи", privacy_policy="LOCAL_ONLY")
        session.add(corpus)
        session.commit()
        base = datetime(2025, 6, 1, 9, 0, tzinfo=UTC)
        snap_id = _import_payload(
            session,
            tmp_path,
            corpus,
            [
                {
                    "id": i,
                    "type": "message",
                    "date": (base + timedelta(minutes=i)).isoformat(),
                    "from": "Анна",
                    "from_id": "u1",
                    "text": f"Рабочая запись номер {i}.",
                }
                for i in range(1, 9)
            ],
            filename="jobs.json",
        )

        def leftover(status: str, silent_for: timedelta) -> EmbeddingIndexJob:
            job = EmbeddingIndexJob(
                corpus_id=corpus.id,
                snapshot_id=snap_id,
                model="bge-m3",
                model_revision="rev-unit-1",
                context_version="ctx-turn-v1",
                status=status,
                updated_at=datetime.now(UTC) - silent_for,
            )
            session.add(job)
            session.commit()
            return job

        # 1. A silent job is shown as interrupted and gives way to a new one.
        dead = leftover("running", timedelta(minutes=6))
        assert serialize_embedding_job(dead)["status"] == "failed"
        service = EmbeddingJobService(session, _DeterministicFakeEmbeddingClient())
        assert service.start_job(corpus.id, snapshot_id=snap_id, sync=True).status == "completed"
        session.refresh(dead)
        assert (dead.status, dead.error) == ("failed", JOB_INTERRUPTED)

        # 2. A job that reported recently still blocks, also at the database level.
        alive = leftover("running", timedelta(minutes=1))
        with pytest.raises(EmbeddingJobConflictError):
            service.start_job(corpus.id, snapshot_id=snap_id, sync=True)
        with pytest.raises(IntegrityError):
            leftover("queued", timedelta(0))
        session.rollback()
        alive.status = "failed"
        session.commit()

        # 3. Stopping the app ends a background job after its batch and keeps the batch.
        session.query(SnapshotTurnEmbedding).delete()
        session.commit()
        entered, release = threading.Event(), threading.Event()

        class _SlowClient(_DeterministicFakeEmbeddingClient):
            def embed_texts(self, texts: list[str], *, batch_size: int = 32) -> list[np.ndarray]:
                entered.set()
                assert release.wait(10)
                return super().embed_texts(texts, batch_size=batch_size)

        job = EmbeddingJobService(session, _SlowClient()).start_job(
            corpus.id, snapshot_id=snap_id, batch_size=2
        )
        assert entered.wait(10)
        assert stop_embedding_jobs(timeout=0.01) is False
        release.set()
        assert stop_embedding_jobs(timeout=10) is True
        session.refresh(job)
        assert (job.status, job.error) == ("failed", JOB_INTERRUPTED)
        assert session.query(SnapshotTurnEmbedding).count() == 2
    eng.dispose()


def test_local_model_errors_never_quote_the_exception() -> None:
    request = httpx.Request("POST", "http://127.0.0.1:1/v1/embeddings")
    secret = "вымышленный текст реплики"
    cases = {
        httpx.ReadTimeout(secret, request=request): "локальная модель не ответила вовремя",
        httpx.ConnectError(secret, request=request): "локальная модель недоступна",
        httpx.HTTPStatusError(
            secret, request=request, response=httpx.Response(500, request=request)
        ): "локальная модель ответила ошибкой 500",
        IntegrityError("INSERT", {"text": secret}, ValueError(secret)): (
            "внутренняя ошибка (IntegrityError)"
        ),
    }
    for error, expected in cases.items():
        assert describe_local_model_error(error) == expected


def test_e5_models_get_their_trained_prefixes_and_others_get_plain_text() -> None:
    e5 = ("query: ", "passage: ")
    assert embedding_input_prefixes("intfloat/multilingual-e5-small") == e5
    assert embedding_input_prefixes("multilingual-e5-large:latest") == e5
    assert embedding_input_prefixes("bge-m3") == ("", "")
    assert embedding_input_prefixes("intfloat/multilingual-e5-large-instruct") == ("", "")

    client = _DeterministicFakeEmbeddingClient()
    client.model = "intfloat/multilingual-e5-small"
    PersistentLocalDenseScorer(client).score_documents("бюджет", ["стоимость"])
    assert client.calls == [["passage: стоимость"], ["query: бюджет"]]

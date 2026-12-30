"""Live PostgreSQL 18 parity tests for Hetaira Adaptive MCP Observatory.

Verifies semantic & epistemic parity on real PostgreSQL 18 (timestamptz, PG Russian FTS +
pg_trgm, composite corpus/snapshot isolation, historical S1 non-fallback, unresolved-sender
exclusion, igraph bi-temporal PPR, XS_HARNESS, and JSON-RPC 2.0 MCP Server).

Skipped cleanly unless HETAIRA_POSTGRES_TEST_URL is set.
"""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session

from prometheus_observatory.database import create_configured_engine, create_read_only_engine
from prometheus_observatory.importers.service import ImportService
from prometheus_observatory.mcp_observatory import (
    ModelProfile,
    ObservatoryMCPServer,
    ObservatoryToolbox,
    Sub9BHarness,
)
from prometheus_observatory.models import Corpus, CorpusSnapshot, EmbeddingIndexJob
from prometheus_observatory.object_store import ContentAddressedStore

ROOT = Path(__file__).parents[2]
ALEMBIC_CONFIG = ROOT / "backend" / "alembic.ini"


def _postgres_url() -> str:
    url = os.environ.get("HETAIRA_POSTGRES_TEST_URL")
    if not url:
        pytest.skip("HETAIRA_POSTGRES_TEST_URL is not configured")
    return url


def _ensure_postgres_head(database_url: str) -> None:
    completed = subprocess.run(
        [sys.executable, "-m", "alembic", "-c", str(ALEMBIC_CONFIG), "upgrade", "head"],
        cwd=ROOT,
        env={**os.environ, "PROMETHEUS_DATABASE_URL": database_url},
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr


def _cleanup_corpora(database_url: str) -> None:
    engine = create_configured_engine(database_url)
    try:
        with engine.begin() as conn:
            exists = conn.execute(
                text(
                    "SELECT EXISTS (SELECT 1 FROM information_schema.tables "
                    "WHERE table_schema = 'public' AND table_name = 'corpora')"
                )
            ).scalar()
            if exists:
                conn.execute(text("TRUNCATE TABLE corpora CASCADE"))
    finally:
        engine.dispose()


def test_postgres18_adaptive_mcp_observatory_parity(tmp_path: Path) -> None:
    url = _postgres_url()
    _ensure_postgres_head(url)
    _cleanup_corpora(url)

    engine = create_configured_engine(url)
    store = ContentAddressedStore(tmp_path / "pg_objects")
    try:
        with Session(engine, expire_on_commit=False) as db:
            corpus = Corpus(name="PG18 MCP Observatory Corpus", language="ru")
            foreign = Corpus(name="PG18 Foreign Corpus", language="ru")
            db.add_all([corpus, foreign])
            db.commit()

            base = datetime(2025, 1, 10, 9, 0, tzinfo=UTC)
            s1_messages = [
                {
                    "id": 1,
                    "type": "message",
                    "date": (base + timedelta(days=0)).isoformat(),
                    "from": "Анна",
                    "from_id": "pg_u1",
                    "text": (
                        "Добро пожаловать! Калибровка выборки работает только при условии N > 50."
                    ),
                },
                {
                    "id": 2,
                    "type": "message",
                    "date": (base + timedelta(days=0, minutes=12)).isoformat(),
                    "from": "Дима",
                    "from_id": "pg_u2",
                    "reply_to_message_id": 1,
                    "text": "Согласен с оговоркой, но для малых выборок нужен ручной аудит?",
                },
                {
                    "id": 3,
                    "type": "message",
                    "date": (base + timedelta(days=0, minutes=20)).isoformat(),
                    "from": "Анна",
                    "from_id": "pg_u1",
                    "reply_to_message_id": 2,
                    "text": "Да, особенно когда есть ёлка в тестовом тексте и пропуски.",
                },
                {
                    "id": 4,
                    "type": "message",
                    "date": (base + timedelta(days=40)).isoformat(),
                    "from": "Елена",
                    "from_id": "pg_u3",
                    "text": "Почему в новых темах калибровка выборки упоминается без условий?",
                },
                {
                    "id": 5,
                    "type": "message",
                    "date": (base + timedelta(days=40, minutes=30)).isoformat(),
                    "from": "Дима",
                    "from_id": "pg_u2",
                    "reply_to_message_id": 4,
                    "text": "Обычная елка без ё и потерянное условие — классический дрейф.",
                },
                {
                    "id": 6,
                    "type": "message",
                    "date": (base + timedelta(days=41)).isoformat(),
                    "from": None,
                    "from_id": None,
                    "text": "Анонимная реплика про калибровку выборки от удалённого аккаунта.",
                },
            ]

            importer = ImportService(db)
            obj1 = store.put_stream(
                io.BytesIO(
                    json.dumps(
                        {"id": 777, "name": "PG Клуб", "messages": s1_messages},
                        ensure_ascii=False,
                    ).encode("utf-8")
                )
            )
            s1_id = importer.import_object(
                corpus, obj1, "pg_s1.json", "application/json", "telegram"
            ).snapshot_id

            # S2 edits message 1 — must NEVER leak back into historical S1 queries!
            s2_messages = [dict(m) for m in s1_messages]
            s2_messages[0] = {
                **s2_messages[0],
                "edited": (base + timedelta(days=60)).isoformat(),
                "text": "Отредактировано в PG S2: калибровка без ограничений.",
            }
            obj2 = store.put_stream(
                io.BytesIO(
                    json.dumps(
                        {"id": 777, "name": "PG Клуб", "messages": s2_messages},
                        ensure_ascii=False,
                    ).encode("utf-8")
                )
            )
            importer.import_object(corpus, obj2, "pg_s2.json", "application/json", "telegram")

            # Foreign corpus with matching terms — must NEVER leak!
            obj_f = store.put_stream(
                io.BytesIO(
                    json.dumps(
                        {
                            "id": 888,
                            "name": "Чужой PG",
                            "messages": [
                                {
                                    "id": 1,
                                    "type": "message",
                                    "date": base.isoformat(),
                                    "from": "Чужак",
                                    "from_id": "pg_fx",
                                    "text": "Секретная калибровка выборки чужого корпуса.",
                                }
                            ],
                        },
                        ensure_ascii=False,
                    ).encode("utf-8")
                )
            )
            importer.import_object(
                foreign, obj_f, "pg_foreign.json", "application/json", "telegram"
            )

            # Exercise full M_BALANCED toolbox on live PostgreSQL 18 pinned to historical S1
            tb = ObservatoryToolbox(
                db,
                corpus.id,
                snapshot_id=s1_id,
                profile=ModelProfile.M_BALANCED,
                context_tokens=32768,
            )

            # 1. Routed search on PG18 (PG FTS + contextual semantic + igraph PPR)
            r_ev = tb.call_tool("find_evidence", {"query": "калибровка выборки", "limit": 6})
            assert r_ev.ok is True
            assert "чужого корпуса" not in r_ev.text
            assert "Отредактировано в PG S2" not in r_ev.text
            assert "N > 50" in r_ev.text

            # 2. Exact Cyrillic е/ё distinction preserved on PG18
            r_yo = tb.call_tool("find_evidence", {"query": "ёлка", "mode": "exact", "limit": 5})
            assert r_yo.ok is True
            assert r_yo.data["returned"] == 1
            assert "ёлка" in r_yo.text

            # 3. Historical read_context shows S1 frozen text + newer S2 warning
            assert r_ev.packed is not None
            first_alias = r_ev.packed.included_aliases[0]
            r_ctx = tb.call_tool(
                "read_and_check", {"action": "read_context", "target": first_alias}
            )
            assert r_ctx.ok is True
            assert "Отредактировано в PG S2" not in r_ctx.text

            # 4. Community portrait + Kitagawa + Manski + LOO on PG18 timestamptz
            r_comm = tb.call_tool(
                "inspect_community",
                {"question_focus": "period_change", "exclude_top_speaker": True},
            )
            assert r_comm.ok is True
            assert "Границы Мански" in r_comm.text

            # 5. Russian morphological grounding + participant portrait + pair atlas on PG18
            r_pers = tb.call_tool("inspect_person", {"person": "с Димой", "compare_by": "purpose"})
            assert r_pers.ok is True
            assert "Дима" in r_pers.text

            r_pair = tb.call_tool("inspect_pair", {"person_a": "Анна", "person_b": "Дима"})
            assert r_pair.ok is True
            assert "Направленное взаимодействие" in r_pair.text

            # 5a. The same tools for one period, with timestamptz bounds
            january = "с 10 по 12 января 2025"
            r_comm_jan = tb.call_tool("inspect_community", {"period": january})
            assert "За 2025-01-10..2025-01-12: 3 сообщ." in r_comm_jan.text
            r_pers_jan = tb.call_tool("inspect_person", {"person": "Анна", "period": january})
            assert "Анна: 2 сообщ." in r_pers_jan.text
            r_pair_jan = tb.call_tool(
                "inspect_pair", {"person_a": "Анна", "person_b": "Дима", "period": january}
            )
            assert (r_pair_jan.data["a_to_b"], r_pair_jan.data["b_to_a"]) == (1, 1)

            # 6. Typed analytical view excludes unresolved sender from participant summary
            r_view = tb.call_tool("query_observatory_views", {"view": "participants_summary"})
            assert r_view.ok is True
            assert len(r_view.data["rows"]) == 3
            assert "неразрешённых сообщений исключено: 1" in r_view.text

            # 7. XS_HARNESS 0B/deterministic & JSON-RPC 2.0 MCP server on live PG18
            server = ObservatoryMCPServer(tb, harness=Sub9BHarness(tb))
            resp = server.handle_message(
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "tools/call",
                    "params": {
                        "name": "trace_idea_or_term",
                        "arguments": {"query_or_thread": "калибровка выборки"},
                    },
                }
            )
            assert resp is not None
            assert resp["result"]["isError"] is False
            assert "Первое наблюдаемое упоминание" in resp["result"]["content"][0]["text"]

            # 8. Live PG18 vs SQLite lexical OR-parity on multi-word inflected Russian queries
            #    (regression guard: PG plainto_tsquery AND must never drop single-term matches!)
            from prometheus_observatory.database import Base as SqlBase
            from prometheus_observatory.mcp_observatory.routed_retrieval import (
                _readonly_sql_search,
            )

            sq_engine = create_configured_engine(f"sqlite:///{tmp_path / 'parity_sq.db'}")
            SqlBase.metadata.create_all(sq_engine)
            try:
                with Session(sq_engine, expire_on_commit=False) as sq_db:
                    sq_corpus = Corpus(name="SQ Parity Mirror", language="ru")
                    sq_db.add(sq_corpus)
                    sq_db.commit()
                    sq_store = ContentAddressedStore(tmp_path / "sq_objects")
                    sq_obj = sq_store.put_stream(
                        io.BytesIO(
                            json.dumps(
                                {"id": 777, "name": "PG Клуб", "messages": s1_messages},
                                ensure_ascii=False,
                            ).encode("utf-8")
                        )
                    )
                    sq_s1 = ImportService(sq_db).import_object(
                        sq_corpus, sq_obj, "sq_s1.json", "application/json", "telegram"
                    ).snapshot_id

                    for multi_q in ("калибровкой выборки", "калибровку дрейфом", "ёлка выборкой"):
                        pg_hits = _readonly_sql_search(
                            db,
                            corpus_id=corpus.id,
                            snapshot_id=s1_id,
                            query=multi_q,
                            mode="lexical",
                            limit=20,
                        )
                        sq_hits = _readonly_sql_search(
                            sq_db,
                            corpus_id=sq_corpus.id,
                            snapshot_id=sq_s1,
                            query=multi_q,
                            mode="lexical",
                            limit=20,
                        )
                        assert [r[0].text for r in pg_hits] == [
                            r[0].text for r in sq_hits
                        ], f"PG18/SQLite lexical parity mismatch for {multi_q!r}"
                        assert len(pg_hits) >= 2

                    # 9. Topic summaries read the whole snapshot the same way on both databases
                    pg_topics, sq_topics = (
                        ObservatoryToolbox(
                            session, corpus_id, snapshot_id=snapshot_id
                        ).call_tool("inspect_community", {"question_focus": "top_topics"})
                        for session, corpus_id, snapshot_id in (
                            (db, corpus.id, s1_id),
                            (sq_db, sq_corpus.id, sq_s1),
                        )
                    )
                    assert pg_topics.ok and sq_topics.ok
                    assert pg_topics.data["topics"] == sq_topics.data["topics"]
            finally:
                sq_engine.dispose()
    finally:
        engine.dispose()
        _cleanup_corpora(url)


def test_postgres18_pgvector_contextual_embeddings_parity(tmp_path: Path) -> None:
    """Verify native PG18 pgvector <=> cosine ranking parity with SQLite float32 + isolation."""
    import numpy as np

    from prometheus_observatory.database import Base as SqlBase
    from prometheus_observatory.mcp_observatory import (
        PersistentLocalDenseScorer,
        RoutedRetrievalEngine,
        SnapshotEmbeddingIndexService,
    )
    from prometheus_observatory.models import RetrievalTrace

    url = _postgres_url()
    _ensure_postgres_head(url)
    _cleanup_corpora(url)

    def _toy_vec(text_val: str) -> np.ndarray:
        low = text_val.casefold()
        v = np.asarray([0.05, 0.05, 0.05, 0.05], dtype=np.float32)
        if any(k in low for k in ("хлопнул двер", "left after argument", "покинул")):
            v[0] += 1.0
        if any(k in low for k in ("ценник конск", "высокая стоимость", "expensive")):
            v[1] += 1.0
        if any(k in low for k in ("модерац", "флуд")):
            v[2] += 1.0
        if any(k in low for k in ("космодром", "марсианск")):
            v[3] += 1.0
        return v / np.float32(np.linalg.norm(v))

    class _ParityClient:
        model = "bge-m3"
        model_revision = "pg18-parity-r1"

        def embed_texts(self, texts: list[str], *, batch_size: int = 32) -> list[np.ndarray]:
            return [_toy_vec(t) for t in texts]

    base = datetime(2025, 3, 1, 9, 0, tzinfo=UTC)
    s1_messages = [
        {
            "id": 1,
            "type": "message",
            "date": base.isoformat(),
            "from": "Анна",
            "from_id": "u1",
            "text": "После той перепалки он хлопнул дверью и вышел из всех каналов.",
        },
        {
            "id": 2,
            "type": "message",
            "date": (base + timedelta(hours=1)).isoformat(),
            "from": "Дима",
            "from_id": "u2",
            "text": "Предлагаю обсудить модерацию флуда в основном канале.",
        },
        {
            "id": 3,
            "type": "message",
            "date": (base + timedelta(hours=1, minutes=5)).isoformat(),
            "from": "Елена",
            "from_id": "u3",
            "reply_to_message_id": 2,
            "text": "Не согласна, это убьёт живое общение!",
        },
        {
            "id": 4,
            "type": "message",
            "date": (base + timedelta(days=5)).isoformat(),
            "from": "Борис",
            "from_id": "u4",
            "text": "Ценник конский, по карману ударит жёстко.",
        },
    ]
    s2_messages = [dict(m) for m in s1_messages]
    s2_messages[0] = {
        **s2_messages[0],
        "edited": (base + timedelta(days=15)).isoformat(),
        "text": "Построили марсианский космодром только в S2.",
    }

    pg_engine = create_configured_engine(url)
    sq_engine = create_configured_engine(f"sqlite:///{tmp_path / 'pgvec_parity_sq.db'}")
    SqlBase.metadata.create_all(sq_engine)
    client = _ParityClient()
    try:
        with (
            Session(pg_engine, expire_on_commit=False) as pg_db,
            Session(sq_engine, expire_on_commit=False) as sq_db,
        ):
            pg_corpus = Corpus(name="PGVec Corpus", language="ru")
            pg_foreign = Corpus(name="PGVec Foreign", language="ru")
            pg_db.add_all([pg_corpus, pg_foreign])
            pg_db.commit()

            sq_corpus = Corpus(name="SQVec Corpus", language="ru")
            sq_db.add(sq_corpus)
            sq_db.commit()

            pg_store = ContentAddressedStore(tmp_path / "pg_vec_obj")
            sq_store = ContentAddressedStore(tmp_path / "sq_vec_obj")

            def _imp(sess: Session, st: ContentAddressedStore, corp: Corpus, msgs: list, fn: str):
                raw_json = json.dumps(
                    {"id": 701, "name": "Клуб", "messages": msgs}, ensure_ascii=False
                ).encode("utf-8")
                obj = st.put_stream(io.BytesIO(raw_json))
                return ImportService(sess).import_object(
                    corp, obj, fn, "application/json", "telegram"
                ).snapshot_id

            pg_s1 = _imp(pg_db, pg_store, pg_corpus, s1_messages, "s1.json")
            pg_s2 = _imp(pg_db, pg_store, pg_corpus, s2_messages, "s2.json")
            pg_fx = _imp(
                pg_db,
                pg_store,
                pg_foreign,
                [
                    {
                        "id": 1,
                        "type": "message",
                        "date": base.isoformat(),
                        "from": "Чужак",
                        "from_id": "fx1",
                        "text": "Секретный марсианский космодром из чужого корпуса.",
                    }
                ],
                "fx.json",
            )
            sq_s1 = _imp(sq_db, sq_store, sq_corpus, s1_messages, "s1.json")

            pg_indexer = SnapshotEmbeddingIndexService(pg_db, client)
            sq_indexer = SnapshotEmbeddingIndexService(sq_db, client)

            pg_stats = pg_indexer.index_snapshot(pg_corpus.id, snapshot_id=pg_s1)
            assert pg_stats.backend == "pgvector"
            assert pg_stats.indexed_new == 4
            pg_indexer.index_snapshot(pg_corpus.id, snapshot_id=pg_s2)
            pg_indexer.index_snapshot(pg_foreign.id, snapshot_id=pg_fx)

            sq_stats = sq_indexer.index_snapshot(sq_corpus.id, snapshot_id=sq_s1)
            assert sq_stats.backend == "sqlite_float32"
            assert sq_stats.indexed_new == 4

            pg_ret = RoutedRetrievalEngine(pg_db, dense_scorer=PersistentLocalDenseScorer(client))
            sq_ret = RoutedRetrievalEngine(sq_db, dense_scorer=PersistentLocalDenseScorer(client))

            for query in (
                "member left after argument",
                "высокая стоимость и бюджет",
                "модерация флуда",
            ):
                pg_res = pg_ret.search(
                    pg_corpus.id, query, snapshot_id=pg_s1, mode="auto", limit=4
                )
                sq_res = sq_ret.search(
                    sq_corpus.id, query, snapshot_id=sq_s1, mode="auto", limit=4
                )
                assert pg_res.provenance["dense_provenance"]["dense_backend"] == "pgvector"
                assert sq_res.provenance["dense_provenance"]["dense_backend"] == "sqlite_float32"
                assert [h.text for h in pg_res.hits] == [h.text for h in sq_res.hits], query

            # Strict S1 vs S2 & foreign isolation on native pgvector!
            pg_s1_mars = pg_ret.search(
                pg_corpus.id, "марсианский космодром", snapshot_id=pg_s1, mode="auto", limit=4
            )
            assert all("космодром" not in h.text for h in pg_s1_mars.hits)

            pg_s2_mars = pg_ret.search(
                pg_corpus.id, "марсианский космодром", snapshot_id=pg_s2, mode="auto", limit=4
            )
            assert any("только в S2" in h.text for h in pg_s2_mars.hits)
            assert all("чужого корпуса" not in h.text for h in pg_s2_mars.hits)
            assert pg_db.query(RetrievalTrace).count() == 0

            # Also verify live PG18 pgvector 1.0 halfvec(1024) HNSW + SET LOCAL iterative_scan!
            def _vec_1024(text_val: str) -> np.ndarray:
                v = np.full(1024, 0.001, dtype=np.float32)
                low = text_val.casefold()
                if any(k in low for k in ("хлопнул двер", "left after argument")):
                    v[0] = 1.0
                if any(k in low for k in ("ценник конск", "expensive")):
                    v[1] = 1.0
                return v / np.float32(np.linalg.norm(v))

            class _Client1024:
                model = "bge-m3-1024"
                model_revision = "hnsw-r1"

                def embed_texts(self, texts: list[str], *, batch_size: int = 32):
                    return [_vec_1024(t) for t in texts]

            c1024 = _Client1024()
            st1024 = SnapshotEmbeddingIndexService(pg_db, c1024).index_snapshot(
                pg_corpus.id, snapshot_id=pg_s1
            )
            assert st1024.dimensions == 1024
            hnsw_scorer = PersistentLocalDenseScorer(c1024, hnsw_min_rows=1)
            pg_hnsw_ret = RoutedRetrievalEngine(pg_db, dense_scorer=hnsw_scorer)
            res_hnsw = pg_hnsw_ret.search(
                pg_corpus.id,
                "member left after argument",
                snapshot_id=pg_s1,
                mode="auto",
                limit=4,
            )
            assert res_hnsw.hits
            assert "хлопнул дверью" in res_hnsw.hits[0].text
            assert (
                res_hnsw.provenance["dense_provenance"]["dense_backend"]
                == "pgvector_halfvec_hnsw_1024"
            )
            assert res_hnsw.provenance["dense_provenance"]["partial_index"] is False
    finally:
        pg_engine.dispose()
        sq_engine.dispose()
        _cleanup_corpora(url)


def test_postgres18_refuses_mcp_writes_and_a_second_live_embedding_job() -> None:
    url = _postgres_url()
    _ensure_postgres_head(url)
    _cleanup_corpora(url)
    engine, read_only = create_configured_engine(url), create_read_only_engine(url)
    try:
        with Session(engine) as session:
            corpus = Corpus(name="Задачи", privacy_policy="LOCAL_ONLY")
            session.add(corpus)
            session.flush()
            snapshot = CorpusSnapshot(
                corpus_id=corpus.id, source_hash="0" * 64, manifest_hash="0" * 64
            )
            session.add(snapshot)
            session.commit()

            def add_job(status: str) -> None:
                session.add(
                    EmbeddingIndexJob(
                        corpus_id=corpus.id,
                        snapshot_id=snapshot.id,
                        model="bge-m3",
                        model_revision="r1",
                        context_version="ctx-turn-v1",
                        status=status,
                    )
                )
                session.commit()

            add_job("failed")
            add_job("running")
            with pytest.raises(IntegrityError, match="uq_emb_job_active"):
                add_job("queued")
            session.rollback()

        with Session(read_only) as session:
            assert session.scalar(text("SELECT count(*) FROM embedding_index_jobs")) == 2
            with pytest.raises(DBAPIError, match="read-only transaction"):
                session.execute(text("DELETE FROM embedding_index_jobs"))
            session.rollback()
            # Still refused after a rollback, when the pooled connection starts a new transaction.
            with pytest.raises(DBAPIError, match="read-only transaction"):
                session.execute(text("DELETE FROM embedding_index_jobs"))
    finally:
        engine.dispose()
        read_only.dispose()
        _cleanup_corpora(url)


def test_postgres18_owner_plan_and_follow_latest(tmp_path: Path) -> None:
    from owner_archive import Chat, latest_snapshot, people

    from prometheus_observatory.mcp_observatory.__main__ import (
        build_arg_parser,
        build_server,
        toolbox_factory,
    )
    from prometheus_observatory.mcp_observatory.server import ARCHIVE_UPDATED
    from prometheus_observatory.owner_assistant import OwnerAssistantService

    url = _postgres_url()
    _ensure_postgres_head(url)
    _cleanup_corpora(url)
    engine = create_configured_engine(url)
    reader_engine = create_read_only_engine(url)
    try:
        with Session(engine, expire_on_commit=False) as writer:
            chat = Chat()
            chat.say(1, 3, "Обсудили бюджет клуба на весну")
            chat.say(2, 2, "Бюджет клуба подходит всем")
            corpus_id = chat.store(writer, tmp_path)
            service = OwnerAssistantService(writer)
            service.save_profile(corpus_id, participant_id=people(writer, corpus_id)[1])
            goal = service.create_goal(corpus_id, kind="helpful")
            service.plan_week(corpus_id, goal_id=goal["id"])
            with Session(reader_engine, expire_on_commit=False) as reader:
                args = build_arg_parser().parse_args(["--corpus-id", corpus_id, "--follow-latest"])
                server = build_server(toolbox_factory(reader, args), args)
                call = {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "tools/call",
                    "params": {"name": "review_owner_plan", "arguments": {}},
                }
                first = server.handle_message(call)
                assert first is not None and not first["result"]["isError"]
                chat.say(3, 0, "Новое сообщение после импорта")
                chat.store(writer, tmp_path, corpus_id)
                second = server.handle_message(call)
                assert second is not None
                assert second["result"]["content"][0]["text"].startswith(ARCHIVE_UPDATED)
                assert server.toolbox.snapshot.id == latest_snapshot(writer, corpus_id)
                reader.rollback()

                with engine.begin() as connection:
                    connection.execute(text("ALTER TABLE owner_profiles RENAME TO owner_hidden"))
                try:
                    missing = server.toolbox.call_tool("review_owner_plan", {})
                    assert missing.is_error and "alembic upgrade head" in missing.text
                    assert server.toolbox.call_tool("inspect_community", {}).ok
                finally:
                    reader.rollback()
                    with engine.begin() as connection:
                        connection.execute(
                            text("ALTER TABLE owner_hidden RENAME TO owner_profiles")
                        )
    finally:
        reader_engine.dispose()
        engine.dispose()
        _cleanup_corpora(url)

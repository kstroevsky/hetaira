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
from sqlalchemy.orm import Session

from prometheus_observatory.database import create_configured_engine
from prometheus_observatory.importers.service import ImportService
from prometheus_observatory.mcp_observatory import (
    ModelProfile,
    ObservatoryMCPServer,
    ObservatoryToolbox,
    Sub9BHarness,
)
from prometheus_observatory.models import Corpus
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
            finally:
                sq_engine.dispose()
    finally:
        engine.dispose()
        _cleanup_corpora(url)

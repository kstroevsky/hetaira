"""Live PostgreSQL parity tests for P0.1 archive search, P0.2 scoped source reader,
and P1.5 shared investigations & Alembic replay.

Skipped cleanly unless HETAIRA_POSTGRES_TEST_URL is configured (e.g. Docker pgvector/pgvector:pg18).
"""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from prometheus_observatory.api import router
from prometheus_observatory.database import create_configured_engine, get_session
from prometheus_observatory.importers import ExportInput, ImportService
from prometheus_observatory.models import (
    Corpus,
    Message,
    MessageRevision,
    Participant,
    ResponseRelation,
    SnapshotMessageObservation,
)
from prometheus_observatory.object_store import ContentAddressedStore

ROOT = Path(__file__).parents[2]
ALEMBIC_CONFIG = ROOT / "backend" / "alembic.ini"


def _postgres_url() -> str:
    url = os.environ.get("HETAIRA_POSTGRES_TEST_URL")
    if not url:
        pytest.skip("HETAIRA_POSTGRES_TEST_URL is not configured")
    return url


def _alembic(database_url: str, command: str, revision: str) -> None:
    completed = subprocess.run(
        [
            sys.executable,
            "-m",
            "alembic",
            "-c",
            str(ALEMBIC_CONFIG),
            command,
            revision,
        ],
        cwd=ROOT,
        env={**os.environ, "PROMETHEUS_DATABASE_URL": database_url},
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr


def _reset_test_rows(database_url: str) -> None:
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


def _prepare_clean_postgres(database_url: str) -> None:
    _reset_test_rows(database_url)
    _alembic(database_url, "downgrade", "base")
    _alembic(database_url, "upgrade", "head")


def test_postgres_full_alembic_round_trip() -> None:
    url = _postgres_url()
    _reset_test_rows(url)
    _alembic(url, "upgrade", "head")
    _alembic(url, "downgrade", "base")
    _alembic(url, "upgrade", "head")


def test_postgres_archive_search_source_reader_and_investigations_parity(
    tmp_path: Path,
) -> None:
    url = _postgres_url()
    _prepare_clean_postgres(url)
    engine = create_configured_engine(url)
    store = ContentAddressedStore(tmp_path / "objects")
    try:
        with Session(engine, expire_on_commit=False) as db:
            app = FastAPI()
            app.include_router(router)
            app.dependency_overrides[get_session] = lambda: db
            client = TestClient(app)

            corpus = Corpus(name="PG18 Parity Corpus", language="ru")
            db.add(corpus)
            db.commit()

            base = {
                "id": 1,
                "type": "message",
                "date": "2025-01-01T09:00:00+00:00",
                "from": "Анна",
                "from_id": "user101",
                "text": "",
            }
            rows = [
                dict(base, id=i, text="обсуждаем книги и методологию")
                for i in range(1, 51)
            ]
            rows.extend(
                [
                    dict(
                        base,
                        id=51,
                        date="2025-01-02T09:00:00+00:00",
                        reply_to_message_id=50,
                        text="📗 Редкая цитата. Е\u0308лка\r\n100%_тест Straße",
                    ),
                    dict(
                        base,
                        id=52,
                        date="2025-01-02T09:05:00+00:00",
                        text="Обычная елка стоит в лесу. Да, ок! №1",
                    ),
                ]
            )
            payload = {"id": "chat-pg-parity", "name": "PG Parity", "messages": rows}
            obj = store.put_stream(
                io.BytesIO(json.dumps(payload, ensure_ascii=False).encode())
            )
            s1 = (
                ImportService(db)
                .import_object(corpus, obj, "pg.json", "application/json", "telegram")
                .snapshot_id
            )

            # 1. Indexed PostgreSQL Russian FTS pagination across all 50 tied records.
            seen: list[str] = []
            cursor: str | None = None
            while True:
                res = client.post(
                    f"/api/corpora/{corpus.id}/archive-search",
                    json={
                        "query": "книгу",
                        "mode": "lexical",
                        "snapshot_id": s1,
                        "limit": 17,
                        "cursor": cursor,
                    },
                )
                assert res.status_code == 200, res.text
                body = res.json()
                assert body["status"] == "complete"
                assert body["strategy"] == "postgres-fts-trigram-v2"
                seen.extend(h["message_id"] for h in body["hits"])
                if not body["has_more"]:
                    break
                cursor = body["next_cursor"]
            assert len(seen) == 50 and len(set(seen)) == 50

            # 2. Phrase mode: NFC-decomposed vs composed 'Ёлка' both match message 51 only
            # (preserving ё vs е), short tokens ('ок') route cleanly, and LIKE chars escape.
            yo_hits = client.post(
                f"/api/corpora/{corpus.id}/archive-search",
                json={"query": "Ёлка", "mode": "phrase", "snapshot_id": s1},
            ).json()["hits"]
            nfd_hits = client.post(
                f"/api/corpora/{corpus.id}/archive-search",
                json={"query": "Е\u0308лка", "mode": "phrase", "snapshot_id": s1},
            ).json()["hits"]
            ye_hits = client.post(
                f"/api/corpora/{corpus.id}/archive-search",
                json={"query": "елка", "mode": "phrase", "snapshot_id": s1},
            ).json()["hits"]
            pct_hits = client.post(
                f"/api/corpora/{corpus.id}/archive-search",
                json={"query": "100%_", "mode": "phrase", "snapshot_id": s1},
            ).json()["hits"]
            short_hits = client.post(
                f"/api/corpora/{corpus.id}/archive-search",
                json={"query": "ок", "mode": "phrase", "snapshot_id": s1},
            ).json()["hits"]
            assert len(yo_hits) == 1 and len(nfd_hits) == 1
            assert yo_hits[0]["message_id"] == nfd_hits[0]["message_id"]
            assert len(ye_hits) == 1 and ye_hits[0]["message_id"] != yo_hits[0]["message_id"]
            assert len(pct_hits) == 1 and pct_hits[0]["message_id"] == yo_hits[0]["message_id"]
            assert len(short_hits) == 1

            # 2b. Lexical Russian morphology parity on PG18 (fleeting vowels, suppletives,
            # irregular verbs, and multi-word partial matching match SQLite semantics).
            morph_corpus = Corpus(name="PG18 Morph Parity", language="ru")
            db.add(morph_corpus)
            db.commit()
            morph_rows = [
                dict(
                    base,
                    id=101,
                    text="Для малых выборок нужна ручная проверка смещения.",
                ),
                dict(
                    base,
                    id=102,
                    date="2025-01-03T09:01:00+00:00",
                    text="Людьми в чате движет любопытство, а не спор.",
                ),
                dict(
                    base,
                    id=103,
                    date="2025-01-03T09:02:00+00:00",
                    text="Проблема с детьми участников на офлайн-встрече решена.",
                ),
                dict(
                    base,
                    id=104,
                    date="2025-01-03T09:03:00+00:00",
                    text="Мы сожгли половину лимита времени на согласования.",
                ),
                dict(
                    base,
                    id=105,
                    date="2025-01-03T09:04:00+00:00",
                    text="Сложная ситуация со льдом на дороге сорвала выезд.",
                ),
            ]
            morph_obj = store.put_stream(
                io.BytesIO(
                    json.dumps(
                        {"id": "chat-pg-morph", "name": "Morph", "messages": morph_rows},
                        ensure_ascii=False,
                    ).encode()
                )
            )
            morph_s1 = (
                ImportService(db)
                .import_object(
                    morph_corpus, morph_obj, "morph.json", "application/json", "telegram"
                )
                .snapshot_id
            )
            for morph_query, expected_substr in (
                ("калибровка выборки", "малых выборок"),
                ("человек в чате", "Людьми в чате"),
                ("ребёнок на офлайн-встрече", "детьми участников"),
                ("сжечь лимит времени", "сожгли половину"),
                ("лёд на дороге", "льдом на дороге"),
            ):
                m_res = client.post(
                    f"/api/corpora/{morph_corpus.id}/archive-search",
                    json={"query": morph_query, "mode": "lexical", "snapshot_id": morph_s1},
                )
                assert m_res.status_code == 200, m_res.text
                m_body = m_res.json()
                assert m_body["strategy"] == "postgres-fts-trigram-v2"
                assert m_body["hits"], f"No PG18 hits for Russian query: {morph_query}"
                assert any(expected_substr in h["text"] for h in m_body["hits"]), (
                    morph_query,
                    [h["text"] for h in m_body["hits"]],
                )

            # 3. Scoped exact-source reader & microscope on PostgreSQL 18.
            hit51 = yo_hits[0]
            span = hit51["match_spans"][0]
            src = client.get(
                f"/api/corpora/{corpus.id}/snapshots/{s1}/messages/{hit51['message_id']}/source",
                params={
                    "revision_id": hit51["revision_id"],
                    "start_codepoint": span["start_codepoint"],
                    "end_codepoint": span["end_codepoint"],
                    "span_hash": span["exact_text_hash"],
                },
            )
            assert src.status_code == 200, src.text
            assert src.json()["selected_span"]["verified"] is True
            assert src.json()["selected_span"]["start_utf16"] == span["start_utf16"]
            assert src.json()["reply_target_status"] == "resolved_in_snapshot"

            mic = client.get(
                f"/api/corpora/{corpus.id}/snapshots/{s1}/messages/{hit51['message_id']}/microscope",
                params={"revision_id": hit51["revision_id"]},
            )
            assert mic.status_code == 200, mic.text

            # 4. Slice 4 Investigations: unique/NULL constraints, Kitagawa, invalidation & replay.
            anna = db.scalar(select(Participant).where(Participant.corpus_id == corpus.id))
            assert anna is not None
            ev = client.post(
                f"/api/corpora/{corpus.id}/evidence-sets",
                json={
                    "snapshot_id": s1,
                    "title": "PG Evidence",
                    "items": [
                        {
                            "role": "support",
                            "message_id": hit51["message_id"],
                            "revision_id": hit51["revision_id"],
                            "start_codepoint": span["start_codepoint"],
                            "end_codepoint": span["end_codepoint"],
                            "exact_text_hash": span["exact_text_hash"],
                        }
                    ],
                },
            )
            assert ev.status_code == 201, ev.text
            cmp_res = client.post(
                f"/api/corpora/{corpus.id}/comparisons",
                json={
                    "snapshot_id": s1,
                    "evidence_set_id": ev.json()["id"],
                    "question": "PG Kitagawa Reversal",
                    "comparison_kind": "period_rates",
                    "unit": "question",
                    "before_strata": [
                        {"stratum_key": "d", "label": "D", "eligible": 90, "confirmed": 72},
                        {"stratum_key": "o", "label": "O", "eligible": 10, "confirmed": 2},
                    ],
                    "after_strata": [
                        {"stratum_key": "d", "label": "D", "eligible": 10, "confirmed": 9},
                        {"stratum_key": "o", "label": "O", "eligible": 90, "confirmed": 27},
                    ],
                },
            )
            assert cmp_res.status_code == 201
            assert (
                cmp_res.json()["computed_result"]["kitagawa_decomposition"]["direction_reversal"]
                is True
            )

            v1 = client.post(
                f"/api/corpora/{corpus.id}/interpretations",
                json={
                    "interpretation_key": "pg-k1",
                    "snapshot_id": s1,
                    "evidence_set_id": ev.json()["id"],
                    "comparison_id": cmp_res.json()["id"],
                    "lens": "social",
                    "subject_type": "group",
                    "claim": "PG v1",
                    "scope_statement": "S1",
                    "placements": [
                        {"view_type": "group", "lens": "social"},
                        {"view_type": "participant", "subject_id": anna.id, "lens": "social"},
                    ],
                    "consumed_dependencies": [
                        {
                            "dependency_type": "participant_identity",
                            "dependency_key": f"participant:{anna.id}",
                            "version_hash": "1" * 64,
                        }
                    ],
                },
            )
            assert v1.status_code == 201, v1.text
            # Multiple NULL predecessor_id root interpretations permitted on PostgreSQL.
            v1_second = client.post(
                f"/api/corpora/{corpus.id}/interpretations",
                json={
                    "interpretation_key": "pg-k2",
                    "snapshot_id": s1,
                    "evidence_set_id": ev.json()["id"],
                    "lens": "cultural",
                    "subject_type": "group",
                    "claim": "PG second root",
                    "scope_statement": "S1",
                },
            )
            assert v1_second.status_code == 201, v1_second.text

            saved = client.post(
                f"/api/corpora/{corpus.id}/saved-investigations",
                json={
                    "title": "PG Saved",
                    "question": "Q",
                    "pinned_snapshot_id": s1,
                    "pinned_interpretation_revision_ids": [v1.json()["revision"]["id"]],
                },
            )
            assert saved.status_code == 201, saved.text

            # Both pg-k1 (2 placements) and pg-k2 (1 placement citing anna's evidence turn)
            # depend on participant_identity for anna -> all 3 placements invalidate atomically!
            inv = client.post(
                f"/api/corpora/{corpus.id}/dependencies/invalidate",
                json={
                    "dependency_type": "participant_identity",
                    "dependency_key": f"participant:{anna.id}",
                    "previous_version_hash": "1" * 64,
                    "new_version_hash": "2" * 64,
                    "reason": "PG swap",
                },
            )
            assert inv.status_code == 201 and inv.json()["affected_placement_count"] == 3

            # P0.2 Participant Identity Correction on PostgreSQL 18 + TOCTOU-safe ack recovery.
            id_corr = client.post(
                f"/api/corpora/{corpus.id}/participants/{anna.id}/identity-correction",
                json={
                    "display_name": "Анна PG18",
                    "reason": "PG18 identity verification",
                    "idempotency_key": "pg18-id-corr-1",
                },
            )
            assert id_corr.status_code == 201, id_corr.text
            assert id_corr.json()["affected_placement_count"] == 3
            id_corr_ev_id = id_corr.json()["invalidation"]["id"]

            v2 = client.post(
                f"/api/corpora/{corpus.id}/interpretations/pg-k1/supersede",
                json={
                    "predecessor_revision_id": v1.json()["revision"]["id"],
                    "claim": "PG v2",
                    "scope_statement": "S1",
                    "acknowledged_invalidation_ids": [id_corr_ev_id],
                },
            )
            assert v2.status_code == 201, v2.text
            pg_k1_live = [
                it
                for it in client.get(
                    f"/api/corpora/{corpus.id}/live-claims?view_type=group"
                ).json()["items"]
                if it["interpretation_key"] == "pg-k1"
            ][0]
            assert pg_k1_live["live_status"] == "current"
            # Duplicate successor against v1 -> HTTP 409 on PostgreSQL unique constraint.
            conflict = client.post(
                f"/api/corpora/{corpus.id}/interpretations/pg-k1/supersede",
                json={
                    "predecessor_revision_id": v1.json()["revision"]["id"],
                    "claim": "PG duplicate",
                    "scope_statement": "S1",
                },
            )
            assert conflict.status_code == 409

            reopened = client.get(
                f"/api/corpora/{corpus.id}/saved-investigations/{saved.json()['id']}"
            )
            assert reopened.status_code == 200
            assert reopened.json()["pinned_revisions"][0]["revision"]["version"] == 1
            assert reopened.json()["live_claim_status_changed"] is True

            # 5. Missing GIN index returns honest 'unavailable' (restored in finally).
            db.execute(text("DROP INDEX ix_message_revisions_text_trgm"))
            db.commit()
            try:
                unavail = client.post(
                    f"/api/corpora/{corpus.id}/archive-search",
                    json={"query": "Ёлка", "mode": "phrase", "snapshot_id": s1},
                )
                assert unavail.status_code == 200
                assert unavail.json()["status"] == "unavailable"
            finally:
                db.execute(
                    text(
                        "CREATE INDEX IF NOT EXISTS ix_message_revisions_text_trgm "
                        "ON message_revisions USING gin (text gin_trgm_ops)"
                    )
                )
                db.commit()
    finally:
        engine.dispose()


def test_postgres_export_merge_and_reaction_observation_parity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    url = _postgres_url()
    _prepare_clean_postgres(url)
    monkeypatch.setenv("PROMETHEUS_OBJECT_STORE", str(tmp_path / "http_objects"))
    from prometheus_observatory.config import get_settings

    get_settings.cache_clear()
    engine = create_configured_engine(url)
    store = ContentAddressedStore(tmp_path / "objects")
    try:
        with Session(engine, expire_on_commit=False) as db:
            corpus = Corpus(name="PG18 Merge Corpus", language="ru")
            db.add(corpus)
            db.commit()

            exp1 = tmp_path / "pg_old.json"
            exp2 = tmp_path / "pg_new.json"
            exp1.write_text(
                json.dumps(
                    {
                        "id": "pg-chat-merge",
                        "name": "PG Merge",
                        "messages": [
                            {
                                "id": 1,
                                "type": "message",
                                "date": "2025-01-01T09:00:00+00:00",
                                "from": "Анна",
                                "from_id": "u1",
                                "text": "Версия до правки",
                                "reactions": [],
                            },
                            {
                                "id": 2,
                                "type": "message",
                                "date": "2025-01-01T09:05:00+00:00",
                                "from": "Борис",
                                "from_id": "u2",
                                "text": "Удалённое сообщение с редким словом дихотомия",
                                "reactions": [{"emoji": "🔥", "count": 2}],
                            },
                        ],
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            exp2.write_text(
                json.dumps(
                    {
                        "id": "pg-chat-merge",
                        "name": "PG Merge",
                        "messages": [
                            {
                                "id": 1,
                                "type": "message",
                                "date": "2025-01-01T09:00:00+00:00",
                                "from": "Анна",
                                "from_id": "u1",
                                "text": "Версия после правки",
                                "reactions": [{"emoji": "👍", "count": 4}],
                            },
                            {
                                "id": 3,
                                "type": "message",
                                "date": "2025-01-02T09:00:00+00:00",
                                "from": "Вера",
                                "from_id": "u3",
                                "reply_to_message_id": 2,
                                "text": "Ответ на удалённое #2",
                            },
                        ],
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )

            svc = ImportService(db)
            svc.settings = svc.settings.model_copy(update={"import_batch_size": 2})
            merged = svc.import_merged_exports(
                corpus, [ExportInput(exp2), ExportInput(exp1)], store=store
            )
            assert merged.merge_manifest["counts"]["recovered_deleted"] == 1
            assert merged.merge_manifest["counts"]["recovered_reply_targets"] == 1

            msg1 = db.scalar(select(Message).where(Message.external_id == "1"))
            msg2 = db.scalar(select(Message).where(Message.external_id == "2"))
            msg3 = db.scalar(select(Message).where(Message.external_id == "3"))
            assert msg1 is not None and msg2 is not None and msg3 is not None
            revs1 = list(
                db.scalars(
                    select(MessageRevision)
                    .where(MessageRevision.message_id == msg1.id)
                    .order_by(MessageRevision.revision_number.asc())
                )
            )
            assert [r.text for r in revs1] == ["Версия до правки", "Версия после правки"]

            # Cross-batch explicit reply to recovered deleted message #2 is materialized on PG18!
            rel = db.scalar(
                select(ResponseRelation).where(
                    ResponseRelation.source_message_id == msg3.id,
                    ResponseRelation.target_message_id == msg2.id,
                    ResponseRelation.explicit.is_(True),
                )
            )
            assert rel is not None

            obs1 = db.scalar(
                select(SnapshotMessageObservation).where(
                    SnapshotMessageObservation.snapshot_id == merged.snapshot_id,
                    SnapshotMessageObservation.message_id == msg1.id,
                )
            )
            obs2 = db.scalar(
                select(SnapshotMessageObservation).where(
                    SnapshotMessageObservation.snapshot_id == merged.snapshot_id,
                    SnapshotMessageObservation.message_id == msg2.id,
                )
            )
            assert obs1 is not None and obs1.reactions == [{"emoji": "👍", "count": 4}]
            assert obs2 is not None and obs2.presence_status == "recovered_deleted"

            # Verify HTTP POST /imports/merge end-to-end against live PostgreSQL 18!
            app = FastAPI()
            app.include_router(router)
            app.dependency_overrides[get_session] = lambda: db
            client = TestClient(app)
            http_corpus = Corpus(name="PG18 HTTP Merge", language="ru")
            db.add(http_corpus)
            db.commit()
            resp = client.post(
                f"/api/corpora/{http_corpus.id}/imports/merge",
                files=[
                    ("files", ("pg_new.json", exp2.read_bytes(), "application/json")),
                    ("files", ("pg_old.json", exp1.read_bytes(), "application/json")),
                ],
            )
            assert resp.status_code == 200, resp.text
            assert resp.json()["merge_manifest"]["counts"]["recovered_deleted"] == 1
            assert resp.json()["merge_manifest"]["counts"]["recovered_reply_targets"] == 1
    finally:
        engine.dispose()


def test_postgres_continuing_threads_relationship_atlas_and_p21_refresh(tmp_path: Path) -> None:
    """Verify P0.4 continuing threads, P1.3 relationship atlas, P1.4 idea history, and P2.1
    saved investigation diff/refresh end-to-end against live PostgreSQL 18 (migration e0f1a2b3c4d5).
    """
    from prometheus_observatory.config import get_settings

    url = _postgres_url()
    _prepare_clean_postgres(url)
    get_settings.cache_clear()
    engine = create_configured_engine(url)
    store = ContentAddressedStore(tmp_path / "pg_atlas_objects")
    try:
        with Session(engine, expire_on_commit=False) as db:
            corpus = Corpus(name="PG18 Atlas Corpus", language="ru")
            db.add(corpus)
            db.commit()

            payload = {
                "id": "pg-atlas-chat",
                "name": "PG Атлас",
                "messages": [
                    {
                        "id": 1,
                        "type": "message",
                        "date": "2025-01-01T09:00:00+00:00",
                        "from": "Анна",
                        "from_id": "u1",
                        "text": "Какие критерии доказательности мы считаем обязательными?",
                    },
                    {
                        "id": 2,
                        "type": "message",
                        "date": "2025-01-01T09:10:00+00:00",
                        "from": "Борис",
                        "from_id": "u2",
                        "reply_to_message_id": 1,
                        "text": "Возражаю против смешения единичных кейсов и выборочных оценок.",
                    },
                    {
                        "id": 3,
                        "type": "message",
                        "date": "2025-02-20T10:00:00+00:00",
                        "from": "Анна",
                        "from_id": "u1",
                        "reply_to_message_id": 2,
                        "text": "Возвращаюсь к спору: разведём практические кейсы и общие выводы.",
                    },
                ],
            }
            obj = store.put_stream(
                io.BytesIO(json.dumps(payload, ensure_ascii=False).encode("utf-8"))
            )
            snap_id = (
                ImportService(db)
                .import_object(corpus, obj, "atlas.json", "application/json", "telegram")
                .snapshot_id
            )
            msgs = {
                int(m.external_id): m.id
                for m in db.scalars(select(Message)).all()
            }
            revs = {
                r.message_id: r.id
                for r in db.scalars(select(MessageRevision)).all()
            }
            parts = {
                p.display_name: p.id
                for p in db.scalars(
                    select(Participant).where(Participant.corpus_id == corpus.id)
                ).all()
            }

            app = FastAPI()
            app.include_router(router)
            app.dependency_overrides[get_session] = lambda: db
            client = TestClient(app)

            # 1. Create long-gap continuing thread and review link -> immutable v2
            v1 = client.post(
                f"/api/corpora/{corpus.id}/threads",
                json={
                    "snapshot_id": snap_id,
                    "thread_key": "pg-debate-criteria",
                    "title": "Критерии доказательности",
                    "debate_category": "evidence_standard",
                    "memberships": [
                        {
                            "message_id": msgs[1],
                            "episode_index": 1,
                            "transition_kind": "first_observed",
                        },
                        {
                            "message_id": msgs[2],
                            "episode_index": 1,
                            "transition_kind": "objection",
                        },
                        {
                            "message_id": msgs[3],
                            "episode_index": 2,
                            "transition_kind": "distinction",
                        },
                    ],
                    "links": [
                        {
                            "source_message_id": msgs[3],
                            "target_message_id": msgs[2],
                            "link_kind": "cross_episode_continuation",
                        }
                    ],
                },
            )
            assert v1.status_code == 201, v1.text
            assert v1.json()["episodes"][1]["is_long_gap"] is True

            v2 = client.post(
                f"/api/corpora/{corpus.id}/threads/{v1.json()['id']}"
                f"/links/{v1.json()['links'][0]['id']}/review",
                json={"decision": "accepted", "reviewer": "pg-reviewer"},
            )
            assert v2.status_code == 201, v2.text
            assert v2.json()["version"] == 2

            # 2. Pair Atlas separates engagement & alignment on PG18
            pair = client.get(
                f"/api/corpora/{corpus.id}/relationships/{parts['Анна']}/{parts['Борис']}"
            )
            assert pair.status_code == 200, pair.text
            assert pair.json()["engagement"]["total_directed_replies"] == 2
            assert pair.json()["expressed_alignment"]["status"] == "observed"

            # 3. P2.1 diff & refresh on PG18
            ev = client.post(
                f"/api/corpora/{corpus.id}/evidence-sets",
                json={
                    "snapshot_id": snap_id,
                    "title": "PG Опоры",
                    "items": [
                        {
                            "message_id": msgs[3],
                            "revision_id": revs[msgs[3]],
                            "role": "support",
                        }
                    ],
                },
            ).json()
            rev = client.post(
                f"/api/corpora/{corpus.id}/interpretations",
                json={
                    "interpretation_key": "pg-p21-claim",
                    "snapshot_id": snap_id,
                    "evidence_set_id": ev["id"],
                    "lens": "intellectual",
                    "subject_type": "idea",
                    "subject_id": "pg-debate-criteria",
                    "claim": "Спор вернулся с уточнением критериев.",
                    "scope_statement": "PG18 snapshot.",
                },
            ).json()
            saved = client.post(
                f"/api/corpora/{corpus.id}/saved-investigations",
                json={
                    "title": "PG Расследование",
                    "question": "Что изменилось при возвращении спора?",
                    "pinned_snapshot_id": snap_id,
                    "pinned_interpretation_revision_ids": [rev["revision"]["id"]],
                },
            ).json()
            client.post(
                f"/api/corpora/{corpus.id}/interpretations/{rev['revision']['id']}/challenges",
                json={
                    "outcome": "narrower_wording",
                    "rationale": "Уточнение области.",
                    "reviewer": "pg-reviewer",
                    "create_superseding_revision": True,
                    "updated_claim": "Уточнение касалось только практических кейсов.",
                    "updated_status": "narrowed",
                },
            )
            ref = client.post(
                f"/api/corpora/{corpus.id}/saved-investigations/{saved['id']}/refresh",
                json={"target_snapshot_id": snap_id},
            )
            assert ref.status_code == 201, ref.text
            ref_json = ref.json()
            assert ref_json["diff"]["claims"][0]["change_status"] == "weakened"
            assert (
                ref_json["refreshed_investigation"]["pinned_revisions"][0]["revision"]["version"]
                == 2
            )
    finally:
        engine.dispose()


def test_postgres_group_and_bidirectional_participant_portraits(tmp_path: Path) -> None:
    """Verify P1.1 Group Portrait and P1.2 Bidirectional Participant Portrait + Within-Person
    Contextual Slice Comparison end-to-end against live PostgreSQL 18.
    """
    from prometheus_observatory.config import get_settings

    url = _postgres_url()
    _prepare_clean_postgres(url)
    get_settings.cache_clear()
    engine = create_configured_engine(url)
    store = ContentAddressedStore(tmp_path / "pg_portraits_objects")
    try:
        with Session(engine, expire_on_commit=False) as db:
            corpus = Corpus(name="PG18 Portraits Corpus", language="ru")
            db.add(corpus)
            db.commit()

            payload = {
                "id": "pg-portraits-chat",
                "name": "PG Портреты",
                "messages": [
                    {
                        "id": 1,
                        "type": "message",
                        "date": "2025-01-01T10:00:00+00:00",
                        "from": "Анна",
                        "from_id": "u1",
                        "text": "Какие границы применимости у этого вывода?",
                    },
                    {
                        "id": 2,
                        "type": "message",
                        "date": "2025-01-01T10:10:00+00:00",
                        "from": "Борис",
                        "from_id": "u2",
                        "reply_to_message_id": 1,
                        "text": "Уточню: критерий работает только в сопоставимой страте.",
                    },
                    {
                        "id": 3,
                        "type": "message",
                        "date": "2025-01-01T10:20:00+00:00",
                        "from": "Вера",
                        "from_id": "u3",
                        "reply_to_message_id": 2,
                        "text": "Согласна с уточнением Бориса.",
                    },
                    {
                        "id": 4,
                        "type": "message",
                        "date": "2025-01-05T11:00:00+00:00",
                        "from": "Анна",
                        "from_id": "u1",
                        "text": "Возвращаемся к сравнению без вопроса.",
                    },
                    {
                        "id": 5,
                        "type": "message",
                        "date": "2025-01-06T12:00:00+00:00",
                        "from": None,
                        "from_id": None,
                        "reply_to_message_id": 4,
                        "text": "Анонимная реплика для проверки исключения неразрешённых авторов.",
                    },
                    {
                        "id": 6,
                        "type": "message",
                        "date": "2025-01-12T12:00:00+00:00",
                        "from": "Борис",
                        "from_id": "u2",
                        "text": "Финальная реплика периода.",
                    },
                ],
            }
            obj = store.put_stream(
                io.BytesIO(json.dumps(payload, ensure_ascii=False).encode("utf-8"))
            )
            ImportService(db).import_object(
                corpus, obj, "portraits.json", "application/json", "telegram"
            )
            parts = {
                p.display_name: p.id
                for p in db.scalars(
                    select(Participant).where(Participant.corpus_id == corpus.id)
                ).all()
            }

            app = FastAPI()
            app.include_router(router)
            app.dependency_overrides[get_session] = lambda: db
            client = TestClient(app)

            gp = client.get(f"/api/corpora/{corpus.id}/group-portrait")
            assert gp.status_code == 200, gp.text
            gp_json = gp.json()
            assert gp_json["coverage"]["total_messages"] == 6
            assert gp_json["coverage"]["unresolved_sender_messages"] == 1
            assert gp_json["period_comparison"]["available"] is True
            activity = gp_json["reply_activity"]
            assert len(activity["message_outcomes"]) == 6
            assert sum(d["unresolved_sender"] for d in activity["days"]) == 1
            totals = gp_json["period_comparison"]["all_participants"]["result"]["totals"]
            assert sum(d["answered"] for d in activity["days"]) == (
                totals["before"]["confirmed"] + totals["after"]["confirmed"]
            )
            assert len(gp_json["cultural_and_social_entries"]["joint_multi_person_exchanges"]) == 1

            pp = client.get(
                f"/api/corpora/{corpus.id}/participants/{parts['Анна']}/portrait"
            )
            assert pp.status_code == 200, pp.text
            pp_json = pp.json()
            assert pp_json["outgoing_contributions"]["messages_sent"] == 2
            assert pp_json["incoming_reception"]["explicit_replies_received"] == 1
            assert pp_json["incoming_reception"]["unresolved_sender_replies_received"] == 1
            align_recv = pp_json["incoming_reception"]["expressed_alignment_received"]
            assert align_recv["available"] is False

            # Slice 14 PG18 parity: SQL UNION list_pairs + lightweight get_pair_atlas +
            # single-pass group portrait active_pairs_preview all agree identically!
            rel_list = client.get(f"/api/corpora/{corpus.id}/relationships")
            assert rel_list.status_code == 200, rel_list.text
            rel_pairs = rel_list.json()["pairs"]
            assert len(rel_pairs) == 2
            assert len(gp_json["active_pairs_preview"]) == 2
            assert {p["pair_key"] for p in gp_json["active_pairs_preview"]} == {
                p["pair_key"] for p in rel_pairs
            }

            ab = client.get(
                f"/api/corpora/{corpus.id}/relationships/{parts['Анна']}/{parts['Борис']}"
            )
            assert ab.status_code == 200, ab.text
            ab_json = ab.json()
            assert ab_json["engagement"]["total_directed_replies"] == 1
            assert ab_json["engagement"]["episodes"][0]["excerpt"].startswith(
                "Какие границы применимости"
            )
            assert len(ab_json["triad_episodes"]) == 1
            assert ab_json["triad_episodes"][0]["third_participant_name"] == "Вера"

            cmp_resp = client.get(
                f"/api/corpora/{corpus.id}/participants/{parts['Анна']}/compare",
                params={"dimension": "purpose"},
            )
            assert cmp_resp.status_code == 200, cmp_resp.text
            cmp_json = cmp_resp.json()
            assert cmp_json["comparison_available"] is True
            assert cmp_json["slice_a"]["eligible_messages"] == 1
            assert cmp_json["slice_b"]["eligible_messages"] == 1
    finally:
        engine.dispose()


def test_postgres_read_epochs_do_not_lock_mid_transaction_or_deadlock_imports() -> None:
    """Verify corpus_read_epochs acquires row locks ONLY at commit and never across corpora."""
    import threading
    from datetime import UTC, datetime

    from sqlalchemy.orm import sessionmaker

    from prometheus_observatory.models import (
        AnalysisRun,
        Conversation,
        Corpus,
        CorpusSnapshot,
        Message,
        MessageRevision,
        Participant,
        SavedInvestigation,
    )
    from prometheus_observatory.read_epochs import read_corpus_epochs

    database_url = _postgres_url()
    _alembic(database_url, "upgrade", "head")
    _reset_test_rows(database_url)
    engine = create_configured_engine(database_url)
    SessionFactory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    try:
        t0 = datetime(2025, 4, 1, 10, 0, tzinfo=UTC)
        with SessionFactory() as s:
            for cid in ("pg-c1", "pg-c2"):
                s.add(Corpus(id=cid, name=cid, language="ru"))
            s.flush()
            for cid in ("pg-c1", "pg-c2"):
                s.add(
                    Conversation(
                        id=f"conv-{cid}",
                        corpus_id=cid,
                        external_id="1",
                        source_namespace="pg",
                        title=cid,
                        platform="telegram",
                    )
                )
                s.add(
                    CorpusSnapshot(
                        id=f"snap-{cid}",
                        corpus_id=cid,
                        source_hash="a" * 64,
                        manifest_hash="b" * 64,
                        message_count=1,
                    )
                )
                s.add(
                    Participant(
                        id=f"part-{cid}",
                        corpus_id=cid,
                        display_name=f"User {cid}",
                        pseudonym=f"u_{cid}",
                    )
                )
            s.flush()
            for cid in ("pg-c1", "pg-c2"):
                s.add(
                    Message(
                        id=f"msg-{cid}",
                        conversation_id=f"conv-{cid}",
                        external_id="1",
                        sender_id=f"part-{cid}",
                        sent_at=t0,
                        resolved_timestamp=t0,
                        source_local_timestamp=t0.isoformat(),
                        message_type="message",
                        raw_metadata={},
                    )
                )
            s.commit()

        # 1. Mid-transaction AnalysisRun flush in pg-c1 MUST NOT hold a corpus_read_epochs lock
        # blocking a concurrent SavedInvestigation insert in the SAME corpus pg-c1.
        with SessionFactory() as long_tx:
            long_tx.add(
                AnalysisRun(
                    id="run-mid-tx",
                    snapshot_id="snap-pg-c1",
                    run_type="deterministic-foundation",
                    status="running",
                    configuration={},
                )
            )
            long_tx.flush()

            with SessionFactory() as user_tx:
                user_tx.execute(text("SET LOCAL lock_timeout = '1s'"))
                user_tx.add(
                    SavedInvestigation(
                        id="saved-concurrent",
                        corpus_id="pg-c1",
                        title="Concurrent Save",
                        question="Does it block?",
                        scope={},
                        pinned_snapshot_id="snap-pg-c1",
                        pinned_interpretation_revision_ids=[],
                        pinned_evidence_set_ids=[],
                        pinned_comparison_ids=[],
                        content_hash="9" * 64,
                    )
                )
                user_tx.commit()

            long_tx.commit()

        # 2. Two concurrent transactions each flushing Participant + MessageRevision in distinct
        # corpora (import flush order) must NEVER deadlock or lock each other's epoch row.
        barrier = threading.Barrier(2)
        errors: list[str] = []

        def _import_worker(cid: str, idx: int) -> None:
            try:
                with SessionFactory() as tx:
                    tx.execute(text("SET LOCAL lock_timeout = '2s'"))
                    tx.add(
                        Participant(
                            id=f"imp-p-{cid}",
                            corpus_id=cid,
                            display_name=f"Import {cid}",
                            pseudonym=f"imp_{idx}",
                        )
                    )
                    tx.flush()
                    barrier.wait(timeout=5.0)
                    tx.add(
                        MessageRevision(
                            id=f"imp-rev-{cid}",
                            message_id=f"msg-{cid}",
                            revision_number=2,
                            revision_kind="edited",
                            text="Обновлённый текст",
                            text_hash=str(idx) * 64,
                        )
                    )
                    tx.flush()
                    barrier.wait(timeout=5.0)
                    tx.commit()
            except Exception as exc:  # pragma: no cover - assertion target
                errors.append(f"{cid}: {exc}")

        t1 = threading.Thread(target=_import_worker, args=("pg-c1", 1))
        t2 = threading.Thread(target=_import_worker, args=("pg-c2", 2))
        t1.start()
        t2.start()
        t1.join(timeout=15.0)
        t2.join(timeout=15.0)
        assert not errors, errors

        with SessionFactory() as check_s:
            ep1 = read_corpus_epochs(check_s, "pg-c1")
            ep2 = read_corpus_epochs(check_s, "pg-c2")
            assert ep1 is not None and ep1.base_seq >= 2 and ep1.claims_seq >= 2
            assert ep2 is not None and ep2.base_seq >= 2
    finally:
        engine.dispose()


def test_postgres_owner_assistant_tables() -> None:
    from test_owner_assistant_tables import _assert_round_trip

    _assert_round_trip(_postgres_url())


def test_postgres_excluded_people_migration() -> None:
    from test_excluded_people import _assert_excluded_people_round_trip

    _assert_excluded_people_round_trip(_postgres_url())


def test_postgres_owner_report(tmp_path: Path) -> None:
    import test_owner_assistant as service_cases
    import test_owner_assistant_api as api_cases
    import test_owner_report as cases

    url = _postgres_url()
    _alembic(url, "upgrade", "head")
    engine = create_configured_engine(url)
    try:
        for case in (
            cases.test_position_counts_by_hand,
            cases.test_left_out_senders_and_linked_accounts,
            cases.test_reactions_come_from_the_snapshot,
            cases.test_community_signs,
            cases.test_pattern_in_the_report,
            service_cases.test_planning_is_stable_and_capped,
            service_cases.test_new_partner_names_follow_the_replay,
            service_cases.test_invited_people_rest_for_sixty_days,
            service_cases.test_copy_from_carries_the_plan_over,
            api_cases.test_assistant_routes,
            api_cases.test_assistant_route_errors,
        ):
            with engine.begin() as connection:
                connection.execute(text("TRUNCATE TABLE corpora, excluded_people CASCADE"))
            with Session(engine, expire_on_commit=False) as session:
                case(session, tmp_path)
        with engine.begin() as connection:
            connection.execute(text("TRUNCATE TABLE corpora, excluded_people CASCADE"))
    finally:
        engine.dispose()

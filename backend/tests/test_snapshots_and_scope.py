"""Tests for Slice 15: GET /api/corpora/{corpus_id}/snapshots, cross-snapshot isolation,
and post-import PostgreSQL planner ANALYZE refresh.
"""

from __future__ import annotations

import io
import json
from pathlib import Path
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from prometheus_observatory.api import router
from prometheus_observatory.database import get_session
from prometheus_observatory.importers import ImportService
from prometheus_observatory.models import Corpus
from prometheus_observatory.object_store import ContentAddressedStore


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
    filename: str = "chat.json",
) -> str:
    payload = {"id": "scope-chat", "name": "Область анализа", "messages": messages}
    obj = store.put_stream(io.BytesIO(json.dumps(payload, ensure_ascii=False).encode("utf-8")))
    return ImportService(db_session).import_object(
        corpus, obj, filename, "application/json", "telegram"
    ).snapshot_id


def test_list_corpus_snapshots_ordering_lineage_and_isolation(
    db_session: Session, tmp_path: Path
) -> None:
    corpus_a = Corpus(name="Архив А", language="ru")
    corpus_b = Corpus(name="Архив Б", language="ru")
    empty_corpus = Corpus(name="Пустой архив", language="ru")
    db_session.add_all([corpus_a, corpus_b, empty_corpus])
    db_session.commit()

    store = ContentAddressedStore(tmp_path / "objects")
    s1 = _ingest(
        db_session,
        corpus_a,
        store,
        [
            {
                "id": 1,
                "type": "message",
                "date": "2025-01-01T10:00:00+00:00",
                "from": "Анна",
                "from_id": "u1",
                "text": "Исходная формулировка в первом снимке.",
            },
            {
                "id": 2,
                "type": "message",
                "date": "2025-01-01T10:10:00+00:00",
                "from": "Борис",
                "from_id": "u2",
                "reply_to_message_id": 1,
                "text": "Ответ Бориса в первом снимке.",
            },
        ],
        filename="s1.json",
    )
    s2 = _ingest(
        db_session,
        corpus_a,
        store,
        [
            {
                "id": 1,
                "type": "message",
                "date": "2025-01-01T10:00:00+00:00",
                "edited": "2025-01-02T12:00:00+00:00",
                "from": "Анна",
                "from_id": "u1",
                "text": "Исправленная формулировка во втором снимке.",
            },
            {
                "id": 2,
                "type": "message",
                "date": "2025-01-01T10:10:00+00:00",
                "from": "Борис",
                "from_id": "u2",
                "reply_to_message_id": 1,
                "text": "Ответ Бориса в первом снимке.",
            },
            {
                "id": 3,
                "type": "message",
                "date": "2025-01-03T11:00:00+00:00",
                "from": "Вера",
                "from_id": "u3",
                "reply_to_message_id": 2,
                "text": "Новая реплика Веры во втором снимке.",
            },
        ],
        filename="s2.json",
    )
    s_other = _ingest(
        db_session,
        corpus_b,
        store,
        [
            {
                "id": 1,
                "type": "message",
                "date": "2025-01-01T10:00:00+00:00",
                "from": "Чужой",
                "from_id": "u99",
                "text": "Чужое сообщение.",
            }
        ],
        filename="other.json",
    )

    client = _make_client(db_session)

    # Unknown corpus -> 404
    assert client.get("/api/corpora/missing-corpus-id/snapshots").status_code == 404

    # Empty corpus -> []
    empty_res = client.get(f"/api/corpora/{empty_corpus.id}/snapshots")
    assert empty_res.status_code == 200
    assert empty_res.json() == []

    # Corpus A -> newest-first [S2, S1], isolated from Corpus B
    snaps_res = client.get(f"/api/corpora/{corpus_a.id}/snapshots")
    assert snaps_res.status_code == 200
    snaps = snaps_res.json()
    assert [s["id"] for s in snaps] == [s2, s1]
    assert snaps[0]["is_latest"] is True
    assert snaps[0]["parent_snapshot_id"] == s1
    assert snaps[0]["message_count"] == 3
    assert snaps[1]["is_latest"] is False
    assert snaps[1]["message_count"] == 2
    assert all(s["id"] != s_other for s in snaps)

    # Historical snapshot scope switching across Group Portrait & Relationships
    gp_s1 = client.get(f"/api/corpora/{corpus_a.id}/group-portrait?snapshot_id={s1}")
    gp_s2 = client.get(f"/api/corpora/{corpus_a.id}/group-portrait?snapshot_id={s2}")
    assert gp_s1.status_code == 200 and gp_s2.status_code == 200
    assert gp_s1.json()["coverage"]["total_messages"] == 2
    assert gp_s2.json()["coverage"]["total_messages"] == 3

    rel_s1 = client.get(f"/api/corpora/{corpus_a.id}/relationships?snapshot_id={s1}").json()
    rel_s2 = client.get(f"/api/corpora/{corpus_a.id}/relationships?snapshot_id={s2}").json()
    assert len(rel_s1["pairs"]) == 1
    assert len(rel_s2["pairs"]) == 2


def test_refresh_postgres_planner_stats_guards_threshold_and_dialect(db_session: Session) -> None:
    svc = ImportService(db_session)
    # No-op on SQLite even for >= 500
    svc._refresh_postgres_planner_stats(1000)

    # Mock PostgreSQL bind to verify ANALYZE runs for >= 500 and skips < 500
    executed: list[str] = []
    committed = []

    class FakeSession:
        def get_bind(self):
            return SimpleNamespace(dialect=SimpleNamespace(name="postgresql"))

        def execute(self, stmt):
            executed.append(str(stmt))

        def commit(self):
            committed.append(True)

        def rollback(self):
            committed.append(False)

    fake_svc = ImportService(FakeSession())  # type: ignore[arg-type]
    fake_svc._refresh_postgres_planner_stats(499)
    assert executed == []

    fake_svc._refresh_postgres_planner_stats(500)
    assert len(executed) == 1
    assert "ANALYZE messages" in executed[0]
    assert committed == [True]

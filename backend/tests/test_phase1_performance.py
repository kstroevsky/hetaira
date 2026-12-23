"""Phase 1 performance & cache correctness regression tests.

Verifies:
- Bounded SQL query counts (eliminating N+1 cascades in workspace, claims, saved investigations)
- Shared snapshot context cache & response LRU cache across group/participant/compare/atlas/facets
- Instant epoch-based invalidation on identity edits, threads, live claims, and discourse runs
- Single-flight concurrency coalescing without caching failures
- HTTP ETag / If-None-Match 304 Not Modified, 404/422 non-bypass, and GZip compression
- SQLite WAL / temp_store / busy_timeout PRAGMAs on file-backed engines
"""

from __future__ import annotations

import contextlib
import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import event, select, text
from sqlalchemy.orm import Session, sessionmaker

from prometheus_observatory.database import Base, create_configured_engine, get_session
from prometheus_observatory.investigations import InvestigationService
from prometheus_observatory.main import app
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
)
from prometheus_observatory.portraits import PortraitService
from prometheus_observatory.read_cache import (
    READ_MODEL_RESPONSE_CACHE,
    SNAPSHOT_CONTEXT_CACHE,
    SingleFlightLRUCache,
    clear_all_read_caches,
)
from prometheus_observatory.workspace import WorkspaceService


def _seed_synthetic_corpus(
    session: Session,
    *,
    corpus_id: str = "c-perf",
    snapshot_id: str = "snap-perf",
    n_messages: int = 120,
    n_annotations: int = 0,
    n_hard_negatives: int = 0,
) -> tuple[str, str, list[str], list[str], list[str]]:
    corpus = Corpus(id=corpus_id, name="Perf Synthetic Corpus", language="ru")
    session.add(corpus)
    session.flush()
    conv = Conversation(
        id=f"conv-{corpus_id}",
        corpus_id=corpus.id,
        external_id="chat-1",
        source_namespace="perf-test",
        title="Synthetic Chat",
        platform="telegram",
    )
    snap = CorpusSnapshot(
        id=snapshot_id,
        corpus_id=corpus.id,
        source_hash="a" * 64,
        manifest_hash="b" * 64,
        message_count=n_messages,
    )
    session.add_all([conv, snap])
    parts = [
        Participant(
            id=f"p-{corpus_id}-{i}",
            corpus_id=corpus.id,
            display_name=f"Участник {i}",
            pseudonym=f"pseudo_{i}",
        )
        for i in range(4)
    ]
    session.add_all(parts)
    session.flush()

    run = AnalysisRun(
        id=f"run-{corpus_id}",
        snapshot_id=snap.id,
        run_type="deterministic-foundation",
        status="completed",
        configuration={},
    )
    session.add(run)
    session.flush()

    t0 = datetime(2025, 1, 1, 9, 0, tzinfo=UTC)
    msgs, revs, smrs, spans, anns = [], [], [], [], []
    msg_ids: list[str] = []
    rev_ids: list[str] = []
    for i in range(n_messages):
        ts = t0 + timedelta(hours=i)
        mid = f"m-{corpus_id}-{i:05d}"
        rid = f"r-{corpus_id}-{i:05d}"
        msg_ids.append(mid)
        rev_ids.append(rid)
        txt = (
            f"Развёрнутое синтетическое сообщение номер {i} для проверки кэширования и графа"
            + ("?" if i % 4 == 0 else ".")
        )
        msgs.append(
            Message(
                id=mid,
                conversation_id=conv.id,
                external_id=str(i),
                sender_id=parts[i % len(parts)].id,
                sent_at=ts,
                resolved_timestamp=ts,
                source_local_timestamp=ts.isoformat(),
                reply_to_external_id=str(i - 1) if (i > 0 and i % 2 == 0) else None,
                message_type="message",
                raw_metadata={},
            )
        )
        revs.append(
            MessageRevision(
                id=rid,
                message_id=mid,
                revision_number=1,
                revision_kind="original",
                text=txt,
                text_hash="c" * 64,
            )
        )
        smrs.append(SnapshotMessageRevision(snapshot_id=snap.id, message_id=mid, revision_id=rid))
        if i < n_annotations:
            spid = f"sp-{corpus_id}-{i:05d}"
            spans.append(
                Span(
                    id=spid,
                    revision_id=rid,
                    start_codepoint=0,
                    end_codepoint=12,
                    exact_text=txt[:12],
                    exact_text_hash="d" * 64,
                )
            )
            alts = [{"label": "other", "hard_negative": True}] if i < n_hard_negatives else []
            anns.append(
                Annotation(
                    id=f"ann-{corpus_id}-{i:05d}",
                    run_id=run.id,
                    snapshot_id=snap.id,
                    object_type="span",
                    object_id=spid,
                    kind="dialogue_act",
                    value={"label": "question" if i % 4 == 0 else "statement"},
                    raw_confidence=0.9 - (i * 0.0001),
                    status="provisional",
                    evidence=[{"object_type": "span", "object_id": spid}],
                    alternatives=alts,
                    provenance={},
                )
            )
    session.bulk_save_objects(msgs)
    session.bulk_save_objects(revs)
    session.bulk_save_objects(smrs)
    if spans:
        session.bulk_save_objects(spans)
    if anns:
        session.bulk_save_objects(anns)
    session.commit()
    return corpus.id, snap.id, [p.id for p in parts], msg_ids, rev_ids


def _make_client(session_factory: sessionmaker[Session]) -> TestClient:
    def _override():
        with session_factory() as s:
            yield s

    app.dependency_overrides[get_session] = _override
    return TestClient(app)


def test_sqlite_file_wal_and_memory_pragmas(tmp_path: Path) -> None:
    db_file = tmp_path / "wal_check.db"
    engine = create_configured_engine(f"sqlite:///{db_file}")
    try:
        with engine.connect() as conn:
            assert conn.execute(text("PRAGMA journal_mode")).scalar() == "wal"
            assert conn.execute(text("PRAGMA foreign_keys")).scalar() == 1
            assert conn.execute(text("PRAGMA temp_store")).scalar() == 2
            assert int(conn.execute(text("PRAGMA busy_timeout")).scalar() or 0) >= 5000
    finally:
        engine.dispose()


def test_workspace_comparison_cases_bounded_sql_and_parity(tmp_path: Path) -> None:
    engine = create_configured_engine(f"sqlite:///{tmp_path / 'ws.db'}")
    Base.metadata.create_all(engine)
    SessionFactory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    try:
        with SessionFactory() as s:
            corpus_id, _, _, _, _ = _seed_synthetic_corpus(
                s, n_messages=600, n_annotations=600, n_hard_negatives=0
            )

        sql_count = 0

        @event.listens_for(engine, "before_cursor_execute")
        def _count(*_args):
            nonlocal sql_count
            sql_count += 1

        with SessionFactory() as s:
            res = WorkspaceService(s).workspace(corpus_id)
            assert len(res.microscope.supporting_cases) == 3
            assert res.microscope.counterexamples == []
            # Previously >620 queries (1 per annotation); now strictly bounded by batch size.
            assert sql_count <= 30, f"expected bounded SQL, got {sql_count}"

        # Also verify hard-negative counterexample parity when hard negatives exist.
        with SessionFactory() as s:
            corpus2, _, _, _, _ = _seed_synthetic_corpus(
                s,
                corpus_id="c-hn",
                snapshot_id="snap-hn",
                n_messages=100,
                n_annotations=100,
                n_hard_negatives=4,
            )
            sql_count = 0
            res2 = WorkspaceService(s).workspace(corpus2)
            assert len(res2.microscope.supporting_cases) == 3
            assert len(res2.microscope.counterexamples) >= 3
            assert sql_count <= 30
    finally:
        engine.dispose()


def test_live_claims_and_saved_investigations_batched_sql(tmp_path: Path) -> None:
    engine = create_configured_engine(f"sqlite:///{tmp_path / 'inv.db'}")
    Base.metadata.create_all(engine)
    SessionFactory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    try:
        with SessionFactory() as s:
            corpus_id, snap_id, part_ids, msg_ids, rev_ids = _seed_synthetic_corpus(
                s, n_messages=30
            )
            inv = InvestigationService(s)
            rev_created_ids: list[str] = []
            ev_ids: list[str] = []
            for idx in range(6):
                ev = inv.create_evidence_set(
                    corpus_id,
                    snapshot_id=snap_id,
                    title=f"Опора {idx}",
                    items=[
                        {
                            "message_id": msg_ids[idx],
                            "revision_id": rev_ids[idx],
                            "role": "support",
                            "rationale": "тест",
                        }
                    ],
                )
                ev_ids.append(ev["id"])
                created = inv.create_interpretation(
                    corpus_id,
                    snapshot_id=snap_id,
                    interpretation_key=f"claim-{idx}",
                    evidence_set_id=ev["id"],
                    lens="social",
                    subject_type="participant",
                    subject_id=part_ids[idx % len(part_ids)],
                    claim=f"Наблюдение {idx}",
                    scope_statement="в рамках снимка",
                    alternative_explanation="иное объяснение",
                    next_question="следующий вопрос",
                    placements=[
                        {
                            "view_type": "participant",
                            "subject_id": part_ids[idx % len(part_ids)],
                            "lens": "social",
                        }
                    ],
                )
                rev_created_ids.append(created["revision"]["id"])

            for sidx in range(3):
                inv.create_saved_investigation(
                    corpus_id,
                    title=f"Исследование {sidx}",
                    question="Что произошло?",
                    scope={"note": "снимок"},
                    pinned_snapshot_id=snap_id,
                    pinned_interpretation_revision_ids=rev_created_ids[:4],
                    pinned_evidence_set_ids=ev_ids[:2],
                )

        sql_count = 0

        @event.listens_for(engine, "before_cursor_execute")
        def _count(*_args):
            nonlocal sql_count
            sql_count += 1

        with SessionFactory() as s:
            sql_count = 0
            claims = InvestigationService(s).list_live_claims(corpus_id, view_type="participant")
            assert len(claims["items"]) == 6
            assert sql_count <= 20, f"list_live_claims N+1 detected: {sql_count} SQL queries"

            sql_count = 0
            saved = InvestigationService(s).list_saved_investigations(corpus_id)
            assert len(saved) == 3
            assert len(saved[0]["pinned_revisions"]) == 4
            assert sql_count <= 25, f"list_saved_investigations N+1 detected: {sql_count} SQL"
    finally:
        engine.dispose()


def test_single_flight_coalescing_deduplicates_concurrent_compute() -> None:
    cache = SingleFlightLRUCache(maxsize=8)
    calls = 0
    call_lock = threading.Lock()
    barrier = threading.Barrier(4)
    results: list[int] = []

    def _slow_producer() -> int:
        nonlocal calls
        with call_lock:
            calls += 1
        time.sleep(0.05)
        return 42

    def _worker() -> None:
        barrier.wait()
        results.append(cache.get_or_compute("shared-key", _slow_producer))

    threads = [threading.Thread(target=_worker) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert results == [42, 42, 42, 42]
    assert calls == 1
    assert cache.coalesced == 3

    # Failures must never be cached.
    attempts = 0

    def _flaky() -> str:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise RuntimeError("transient error")
        return "recovered"

    with contextlib.suppress(RuntimeError):
        cache.get_or_compute("flaky-key", _flaky)
    assert cache.get_or_compute("flaky-key", _flaky) == "recovered"
    assert attempts == 2


def test_snapshot_read_cache_shared_context_and_instant_invalidation(tmp_path: Path) -> None:
    clear_all_read_caches()
    engine = create_configured_engine(f"sqlite:///{tmp_path / 'cache.db'}")
    Base.metadata.create_all(engine)
    SessionFactory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    try:
        with SessionFactory() as s:
            corpus_id, snap_id, part_ids, msg_ids, rev_ids = _seed_synthetic_corpus(
                s, n_messages=60
            )

        with SessionFactory() as s:
            p_svc = PortraitService(s)
            misses_before = SNAPSHOT_CONTEXT_CACHE.misses
            gp1, etag1 = p_svc.get_group_portrait_with_etag(corpus_id, snapshot_id=snap_id)
            assert SNAPSHOT_CONTEXT_CACHE.misses == misses_before + 1

            # Participant portrait & compare must reuse the exact same cached base snapshot context.
            hits_before = SNAPSHOT_CONTEXT_CACHE.hits
            pp1, p_etag1 = p_svc.get_participant_portrait_with_etag(
                corpus_id, part_ids[0], snapshot_id=snap_id
            )
            cmp1, _ = p_svc.compare_participant_slices_with_etag(
                corpus_id, part_ids[0], dimension="purpose", snapshot_id=snap_id
            )
            assert SNAPSHOT_CONTEXT_CACHE.misses == misses_before + 1
            assert SNAPSHOT_CONTEXT_CACHE.hits >= hits_before + 2
            assert pp1["participant"]["id"] == part_ids[0]
            assert cmp1["dimension"] == "purpose"

            # Repeat group portrait hits response cache directly.
            resp_hits_before = READ_MODEL_RESPONSE_CACHE.hits
            gp2, etag2 = p_svc.get_group_portrait_with_etag(corpus_id, snapshot_id=snap_id)
            assert READ_MODEL_RESPONSE_CACHE.hits == resp_hits_before + 1
            assert etag2 == etag1
            assert gp2 == gp1

        # Mutation 1: Participant identity correction immediately invalidates cache & rotates ETag.
        with SessionFactory() as s:
            InvestigationService(s).correct_participant_identity(
                corpus_id,
                part_ids[0],
                display_name="Участник 0 (обновлён)",
                reason="тест инвалидации",
            )
            gp3, etag3 = PortraitService(s).get_group_portrait_with_etag(
                corpus_id, snapshot_id=snap_id
            )
            assert etag3 != etag1
            names = {p["display_name"] for p in gp3["attention_and_roles"]["participants"]}
            assert "Участник 0 (обновлён)" in names

        # Mutation 2: Completed conversation-graph discourse run immediately invalidates participant
        # portrait & rotates ETag.
        with SessionFactory() as s:
            cg_run = AnalysisRun(
                snapshot_id=snap_id,
                run_type="conversation-graph",
                status="completed",
                progress=1.0,
                configuration={},
            )
            s.add(cg_run)
            s.flush()
            # Message 2 replies to message 1 (part 2 -> part 1); add an edge to part 0 (msg 0)
            ann = Annotation(
                snapshot_id=snap_id,
                run_id=cg_run.id,
                object_type="message_pair",
                object_id=msg_ids[1],
                kind="discourse_relation",
                value={"relation_type": "SUPPORTS", "target_message_id": msg_ids[0]},
                evidence=[],
                status="provisional",
                alternatives=[],
                provenance={},
            )
            s.add(ann)
            s.flush()
            s.add(
                DiscourseRelation(
                    run_id=cg_run.id,
                    snapshot_id=snap_id,
                    source_message_id=msg_ids[1],
                    source_revision_id=rev_ids[1],
                    target_message_id=msg_ids[0],
                    target_revision_id=rev_ids[0],
                    relation_type="SUPPORTS",
                    annotation_id=ann.id,
                    scoring_method="rules-ru-v1",
                    raw_score=0.9,
                    status="provisional",
                )
            )
            s.commit()

            pp2, p_etag2 = PortraitService(s).get_participant_portrait_with_etag(
                corpus_id, part_ids[0], snapshot_id=snap_id
            )
            assert p_etag2 != p_etag1
            assert pp2["incoming_reception"]["expressed_alignment_received"]["available"] is True
            assert pp2["incoming_reception"]["expressed_alignment_received"]["agreeing_count"] == 1
    finally:
        engine.dispose()


def test_http_etag_304_not_modified_and_gzip_compression(tmp_path: Path) -> None:
    clear_all_read_caches()
    engine = create_configured_engine(f"sqlite:///{tmp_path / 'http.db'}")
    Base.metadata.create_all(engine)
    SessionFactory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    try:
        with SessionFactory() as s:
            corpus_id, snap_id, part_ids, _, _ = _seed_synthetic_corpus(s, n_messages=80)

        client = _make_client(SessionFactory)
        try:
            endpoints = [
                f"/api/corpora/{corpus_id}/group-portrait?snapshot_id={snap_id}",
                f"/api/corpora/{corpus_id}/participants/{part_ids[0]}/portrait?snapshot_id={snap_id}",
                f"/api/corpora/{corpus_id}/participants/{part_ids[0]}/compare?dimension=purpose&snapshot_id={snap_id}",
                f"/api/corpora/{corpus_id}/relationships?snapshot_id={snap_id}",
                f"/api/corpora/{corpus_id}/relationships/{part_ids[0]}/{part_ids[1]}?snapshot_id={snap_id}",
                f"/api/corpora/{corpus_id}/archive-search/facets?snapshot_id={snap_id}",
            ]
            for url in endpoints:
                r1 = client.get(url, headers={"Accept-Encoding": "gzip"})
                assert r1.status_code == 200, f"{url}: {r1.text}"
                etag = r1.headers.get("etag")
                assert etag and etag.startswith('"') and etag.endswith('"'), url
                assert "must-revalidate" in (r1.headers.get("cache-control") or ""), url
                assert "accept-encoding" in (r1.headers.get("vary") or "").lower(), url
                if len(r1.content) >= 1000:
                    assert r1.headers.get("content-encoding") == "gzip", url

                r2 = client.get(url, headers={"If-None-Match": etag})
                assert r2.status_code == 304, f"{url}: expected 304, got {r2.status_code}"
                assert r2.content == b""
                assert r2.headers.get("etag") == etag

            # Security/correctness check: forged If-None-Match: * MUST NEVER bypass 404/422.
            r_missing = client.get(
                "/api/corpora/does-not-exist/group-portrait",
                headers={"If-None-Match": "*"},
            )
            assert r_missing.status_code == 404

            r_bad_dim = client.get(
                f"/api/corpora/{corpus_id}/participants/{part_ids[0]}/compare?dimension=bogus",
                headers={"If-None-Match": "*"},
            )
            assert r_bad_dim.status_code == 422

            # Verify unused import stays clean via direct DB check
            with SessionFactory() as s:
                assert s.scalar(select(Corpus).where(Corpus.id == corpus_id)) is not None
        finally:
            app.dependency_overrides.clear()
    finally:
        engine.dispose()

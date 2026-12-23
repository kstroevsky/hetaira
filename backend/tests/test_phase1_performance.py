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
from sqlalchemy import event, insert, select, text
from sqlalchemy.orm import Session, sessionmaker

from prometheus_observatory.archive_search import ArchiveSearchService
from prometheus_observatory.atlas import AtlasService
from prometheus_observatory.database import Base, create_configured_engine, get_session
from prometheus_observatory.identity import ParticipantIdentityService
from prometheus_observatory.investigations import InvestigationService
from prometheus_observatory.main import app
from prometheus_observatory.models import (
    AnalysisRun,
    Annotation,
    Conversation,
    Corpus,
    CorpusSnapshot,
    DerivationEdge,
    DiscourseRelation,
    Finding,
    InterpretationPlacement,
    Message,
    MessageRevision,
    Participant,
    ParticipantAccountLink,
    ResponseRelation,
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
                assert etag and etag.startswith('W/"') and etag.endswith('"'), url
                assert "must-revalidate" in (r1.headers.get("cache-control") or ""), url
                assert "accept-encoding" in (r1.headers.get("vary") or "").lower(), url
                if len(r1.content) >= 1000:
                    assert r1.headers.get("content-encoding") == "gzip", url

                r_ident = client.get(url, headers={"Accept-Encoding": "identity"})
                assert r_ident.status_code == 200
                assert r_ident.headers.get("etag") == etag

                r2 = client.get(url, headers={"If-None-Match": etag})
                assert r2.status_code == 304, f"{url}: expected 304, got {r2.status_code}"
                assert r2.content == b""
                assert r2.headers.get("etag") == etag

            # Security/correctness check: forged If-None-Match: * MUST NEVER bypass 404/422,
            # and empty/whitespace parameters must never alias warm-cached unfiltered responses.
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

            r_empty_split = client.get(
                f"/api/corpora/{corpus_id}/group-portrait?snapshot_id={snap_id}&split_at=",
                headers={"If-None-Match": "*"},
            )
            assert r_empty_split.status_code == 422

            r_ws_topic = client.get(
                f"/api/corpora/{corpus_id}/relationships/{part_ids[0]}/{part_ids[1]}"
                f"?snapshot_id={snap_id}&topic_thread_key=%20%20%20",
                headers={"If-None-Match": "*"},
            )
            assert r_ws_topic.status_code == 404

            # Verify unused import stays clean via direct DB check
            with SessionFactory() as s:
                assert s.scalar(select(Corpus).where(Corpus.id == corpus_id)) is not None
        finally:
            app.dependency_overrides.clear()
    finally:
        engine.dispose()


def test_stale_orm_participant_identity_map_does_not_poison_cache(tmp_path: Path) -> None:
    clear_all_read_caches()
    engine = create_configured_engine(f"sqlite:///{tmp_path / 'orm_poison.db'}")
    Base.metadata.create_all(engine)
    SessionFactory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    try:
        with SessionFactory() as s:
            corpus_id, snap_id, part_ids, _, _ = _seed_synthetic_corpus(s, n_messages=16)

        with SessionFactory() as session_a, SessionFactory() as session_b:
            # Session A holds Participant 0 in its identity map with the old name.
            stale_p = session_a.get(Participant, part_ids[0])
            assert stale_p is not None and stale_p.display_name == "Участник 0"

            # Session B commits an identity correction.
            InvestigationService(session_b).correct_participant_identity(
                corpus_id,
                part_ids[0],
                display_name="Участник 0 (новое имя)",
                reason="тест параллельной правки",
            )

            # Session A requests portrait -> scalar read must never poison the cache with old name.
            pp_a, etag_a = PortraitService(session_a).get_participant_portrait_with_etag(
                corpus_id, part_ids[0], snapshot_id=snap_id
            )
            assert pp_a["participant"]["display_name"] == "Участник 0 (новое имя)"

        with SessionFactory() as session_c:
            pp_c, etag_c = PortraitService(session_c).get_participant_portrait_with_etag(
                corpus_id, part_ids[0], snapshot_id=snap_id
            )
            assert pp_c["participant"]["display_name"] == "Участник 0 (новое имя)"
            assert etag_c == etag_a

            pa_c = AtlasService(session_c).get_pair_atlas(
                corpus_id, part_ids[0], part_ids[1], snapshot_id=snap_id
            )
            names = {pa_c["participant_a"]["display_name"], pa_c["participant_b"]["display_name"]}
            assert "Участник 0 (новое имя)" in names
    finally:
        engine.dispose()


def test_reverse_timestamp_account_link_revocations_invalidate_cache(tmp_path: Path) -> None:
    clear_all_read_caches()
    engine = create_configured_engine(f"sqlite:///{tmp_path / 'links.db'}")
    Base.metadata.create_all(engine)
    SessionFactory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    try:
        with SessionFactory() as s:
            corpus_id, snap_id, part_ids, _, _ = _seed_synthetic_corpus(s, n_messages=16)
            link1 = ParticipantAccountLink(
                id="lnk-1",
                corpus_id=corpus_id,
                participant_a_id=part_ids[0],
                participant_b_id=part_ids[1],
                status="active",
                reason="test link 1",
            )
            link2 = ParticipantAccountLink(
                id="lnk-2",
                corpus_id=corpus_id,
                participant_a_id=part_ids[0],
                participant_b_id=part_ids[2],
                status="active",
                reason="test link 2",
            )
            s.add_all([link1, link2])
            s.commit()

        with SessionFactory() as s:
            pp0, etag0 = PortraitService(s).get_participant_portrait_with_etag(
                corpus_id, part_ids[0], snapshot_id=snap_id
            )
            assert pp0["linked_accounts_count"] == 2

        # Revoke link1 with newer timestamp t2 first.
        with SessionFactory() as s:
            l1 = s.get(ParticipantAccountLink, "lnk-1")
            assert l1 is not None
            l1.status = "revoked"
            l1.revoked_at = datetime(2026, 2, 2, 12, 0, tzinfo=UTC)
            s.commit()

        with SessionFactory() as s:
            pp1, etag1 = PortraitService(s).get_participant_portrait_with_etag(
                corpus_id, part_ids[0], snapshot_id=snap_id
            )
            assert etag1 != etag0
            assert pp1["linked_accounts_count"] == 1

        # Revoke link2 with OLDER timestamp t1 < t2: max(revoked_at) stays t2, yet cache flips.
        with SessionFactory() as s:
            l2 = s.get(ParticipantAccountLink, "lnk-2")
            assert l2 is not None
            l2.status = "revoked"
            l2.revoked_at = datetime(2026, 2, 1, 12, 0, tzinfo=UTC)
            s.commit()

        with SessionFactory() as s:
            pp2, etag2 = PortraitService(s).get_participant_portrait_with_etag(
                corpus_id, part_ids[0], snapshot_id=snap_id
            )
            assert etag2 != etag1
            assert pp2["linked_accounts_count"] == 0
    finally:
        engine.dispose()


def test_flushed_uncommitted_writes_bypass_shared_cache(tmp_path: Path) -> None:
    clear_all_read_caches()
    engine = create_configured_engine(f"sqlite:///{tmp_path / 'flush.db'}")
    Base.metadata.create_all(engine)
    SessionFactory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    try:
        with SessionFactory() as s:
            corpus_id, _, part_ids, msg_ids, rev_ids = _seed_synthetic_corpus(s, n_messages=8)

        with SessionFactory() as s:
            snap2 = CorpusSnapshot(
                id="snap-flushed",
                corpus_id=corpus_id,
                source_hash="e" * 64,
                manifest_hash="f" * 64,
                message_count=4,
            )
            s.add(snap2)
            s.flush()
            # Reading facets right after flush (0 memberships yet) must NOT publish 0 to cache.
            mid_tx = ArchiveSearchService(s).facets(corpus_id, snapshot_id=snap2.id)
            assert len(mid_tx["participants"]) == 0

            for idx in range(4):
                s.add(
                    SnapshotMessageRevision(
                        snapshot_id=snap2.id,
                        message_id=msg_ids[idx],
                        revision_id=rev_ids[idx],
                    )
                )
            s.commit()

        with SessionFactory() as fresh:
            after_commit = ArchiveSearchService(fresh).facets(corpus_id, snapshot_id="snap-flushed")
            assert len(after_commit["participants"]) == len(part_ids)
    finally:
        engine.dispose()


def test_in_memory_sqlite_per_thread_connections_do_not_cross_contaminate_cache() -> None:
    clear_all_read_caches()
    engine = create_configured_engine("sqlite:///:memory:")
    SessionFactory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    barrier = threading.Barrier(2)
    observed_years: dict[str, str] = {}

    def _run_thread(label: str, year: int) -> None:
        with SessionFactory() as s:
            Base.metadata.create_all(s.connection())
            corpus = Corpus(id="same-c", name="Same", language="ru")
            conv = Conversation(
                id="same-conv",
                corpus_id="same-c",
                external_id="1",
                source_namespace="mem",
                title="Chat",
                platform="telegram",
            )
            snap = CorpusSnapshot(
                id="same-snap",
                corpus_id="same-c",
                source_hash="a" * 64,
                manifest_hash="b" * 64,
                message_count=1,
            )
            part = Participant(
                id="same-p",
                corpus_id="same-c",
                display_name="Участник",
                pseudonym="p",
            )
            ts = datetime(year, 6, 1, 10, 0, tzinfo=UTC)
            msg = Message(
                id="same-m",
                conversation_id="same-conv",
                external_id="1",
                sender_id="same-p",
                sent_at=ts,
                resolved_timestamp=ts,
                source_local_timestamp=ts.isoformat(),
                message_type="message",
                raw_metadata={},
            )
            rev = MessageRevision(
                id="same-r",
                message_id="same-m",
                revision_number=1,
                revision_kind="original",
                text="Тест.",
                text_hash="c" * 64,
            )
            smr = SnapshotMessageRevision(
                snapshot_id="same-snap", message_id="same-m", revision_id="same-r"
            )
            s.add(corpus)
            s.flush()
            s.add_all([conv, snap, part])
            s.flush()
            s.add(msg)
            s.flush()
            s.add(rev)
            s.flush()
            s.add(smr)
            s.commit()

            barrier.wait()
            facets = ArchiveSearchService(s).facets("same-c", snapshot_id="same-snap")
            observed_years[label] = facets["date_bounds"]["min_sent_at"][:4]

    try:
        t1 = threading.Thread(target=_run_thread, args=("t2025", 2025))
        t2 = threading.Thread(target=_run_thread, args=("t2024", 2024))
        t1.start()
        t2.start()
        t1.join()
        t2.join()
        assert observed_years == {"t2025": "2025", "t2024": "2024"}
    finally:
        engine.dispose()


def test_response_relation_in_corpus_b_does_not_invalidate_corpus_a_etag(tmp_path: Path) -> None:
    clear_all_read_caches()
    engine = create_configured_engine(f"sqlite:///{tmp_path / 'iso_rr.db'}")
    Base.metadata.create_all(engine)
    SessionFactory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    try:
        with SessionFactory() as s:
            ca, sa, _, _, _ = _seed_synthetic_corpus(
                s, corpus_id="corpus-a", snapshot_id="snap-a", n_messages=16
            )
            _, sb, _, mb, rb = _seed_synthetic_corpus(
                s, corpus_id="corpus-b", snapshot_id="snap-b", n_messages=8
            )

        with SessionFactory() as s:
            _, etag_before = PortraitService(s).get_group_portrait_with_etag(ca, snapshot_id=sa)
            hits_before = READ_MODEL_RESPONSE_CACHE.hits

        with SessionFactory() as s:
            s.add(
                ResponseRelation(
                    snapshot_id=sb,
                    source_message_id=mb[1],
                    target_message_id=mb[0],
                    source_revision_id=rb[1],
                    target_revision_id=rb[0],
                    explicit=True,
                )
            )
            s.commit()

        with SessionFactory() as s:
            _, etag_after = PortraitService(s).get_group_portrait_with_etag(ca, snapshot_id=sa)
            assert etag_after == etag_before
            assert READ_MODEL_RESPONSE_CACHE.hits == hits_before + 1
    finally:
        engine.dispose()


def test_microscope_chunks_over_1000_connected_findings_on_sqlite(tmp_path: Path) -> None:
    import sqlite3

    engine = create_configured_engine(f"sqlite:///{tmp_path / 'chunk_in.db'}")

    @event.listens_for(engine, "connect")
    def _cap_vars(dbapi_connection, _rec) -> None:
        if hasattr(dbapi_connection, "setlimit") and hasattr(
            sqlite3, "SQLITE_LIMIT_VARIABLE_NUMBER"
        ):
            dbapi_connection.setlimit(sqlite3.SQLITE_LIMIT_VARIABLE_NUMBER, 999)

    Base.metadata.create_all(engine)
    SessionFactory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    try:
        with SessionFactory() as s:
            corpus_id, snap_id, _, msg_ids, _ = _seed_synthetic_corpus(s, n_messages=4)
            run_id = f"run-{corpus_id}"
            findings = [
                Finding(
                    id=f"f-{idx:04d}",
                    run_id=run_id,
                    claim=f"Finding {idx}",
                    epistemic_level="descriptive",
                    causal_status="associational",
                    dependency_dag_root=f"root-{idx}",
                    provenance={},
                )
                for idx in range(1050)
            ]
            edges = [
                DerivationEdge(
                    id=f"de-{idx:04d}",
                    run_id=run_id,
                    source_type="message",
                    source_id=msg_ids[0],
                    target_type="finding",
                    target_id=f"f-{idx:04d}",
                    relation="supports",
                )
                for idx in range(1050)
            ]
            s.bulk_save_objects(findings)
            s.bulk_save_objects(edges)
            s.commit()

        with SessionFactory() as s:
            scope = WorkspaceService(s).microscope(
                msg_ids[0], corpus_id=corpus_id, snapshot_id=snap_id
            )
            assert len(scope.evidence_chain) >= 3
            l3 = next(stage for stage in scope.evidence_chain if stage.level == "L3")
            assert len(l3.items) == 2
            assert l3.items[0]["claim"] == "Finding 0"
    finally:
        engine.dispose()


def test_savepoints_and_first_statement_dml_keep_uncommitted_cache_bypass(tmp_path: Path) -> None:
    clear_all_read_caches()
    engine = create_configured_engine(f"sqlite:///{tmp_path / 'savepoint_dml.db'}")
    Base.metadata.create_all(engine)
    SessionFactory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    try:
        with SessionFactory() as s:
            corpus_id, _, part_ids, msg_ids, rev_ids = _seed_synthetic_corpus(s, n_messages=8)

        # Case 1: flush + nested savepoint commit AND rollback must preserve outer write marker.
        with SessionFactory() as s:
            snap_sp = CorpusSnapshot(
                id="snap-sp",
                corpus_id=corpus_id,
                source_hash="1" * 64,
                manifest_hash="2" * 64,
                message_count=4,
            )
            s.add(snap_sp)
            s.flush()
            with s.begin_nested():
                s.execute(text("SELECT 1"))
            with contextlib.suppress(RuntimeError), s.begin_nested():
                raise RuntimeError("abort nested only")
            mid = ArchiveSearchService(s).facets(corpus_id, snapshot_id="snap-sp")
            assert len(mid["participants"]) == 0
            for idx in range(4):
                s.add(
                    SnapshotMessageRevision(
                        snapshot_id="snap-sp",
                        message_id=msg_ids[idx],
                        revision_id=rev_ids[idx],
                    )
                )
            s.commit()

        with SessionFactory() as fresh:
            after = ArchiveSearchService(fresh).facets(corpus_id, snapshot_id="snap-sp")
            assert len(after["participants"]) == len(part_ids)

        # Case 2: first-statement Core INSERT before autobegin must also bypass shared cache.
        with SessionFactory() as s:
            s.execute(
                insert(CorpusSnapshot).values(
                    id="snap-core-dml",
                    corpus_id=corpus_id,
                    source_hash="3" * 64,
                    manifest_hash="4" * 64,
                    message_count=4,
                )
            )
            mid2 = ArchiveSearchService(s).facets(corpus_id, snapshot_id="snap-core-dml")
            assert len(mid2["participants"]) == 0
            for idx in range(4):
                s.add(
                    SnapshotMessageRevision(
                        snapshot_id="snap-core-dml",
                        message_id=msg_ids[idx],
                        revision_id=rev_ids[idx],
                    )
                )
            s.commit()

        with SessionFactory() as fresh:
            after2 = ArchiveSearchService(fresh).facets(corpus_id, snapshot_id="snap-core-dml")
            assert len(after2["participants"]) == len(part_ids)
    finally:
        engine.dispose()


def test_in_memory_sqlite_repeated_session_churn_uses_stable_conn_uid() -> None:
    clear_all_read_caches()
    engine = create_configured_engine("sqlite:///:memory:")
    SessionFactory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    barrier = threading.Barrier(2)
    observed: dict[str, set[str]] = {"t2024": set(), "t2023": set()}

    def _worker(label: str, year: int) -> None:
        with SessionFactory() as s:
            Base.metadata.create_all(s.connection())
            corpus = Corpus(id="churn-c", name="Same", language="ru")
            conv = Conversation(
                id="churn-conv",
                corpus_id="churn-c",
                external_id="1",
                source_namespace="mem",
                title="Chat",
                platform="telegram",
            )
            snap = CorpusSnapshot(
                id="churn-snap",
                corpus_id="churn-c",
                source_hash="a" * 64,
                manifest_hash="b" * 64,
                message_count=1,
            )
            part = Participant(
                id="churn-p",
                corpus_id="churn-c",
                display_name="Участник",
                pseudonym="p",
            )
            ts = datetime(year, 5, 1, 10, 0, tzinfo=UTC)
            msg = Message(
                id="churn-m",
                conversation_id="churn-conv",
                external_id="1",
                sender_id="churn-p",
                sent_at=ts,
                resolved_timestamp=ts,
                source_local_timestamp=ts.isoformat(),
                message_type="message",
                raw_metadata={},
            )
            rev = MessageRevision(
                id="churn-r",
                message_id="churn-m",
                revision_number=1,
                revision_kind="original",
                text="Тест.",
                text_hash="c" * 64,
            )
            smr = SnapshotMessageRevision(
                snapshot_id="churn-snap", message_id="churn-m", revision_id="churn-r"
            )
            s.add(corpus)
            s.flush()
            s.add_all([conv, snap, part])
            s.flush()
            s.add(msg)
            s.flush()
            s.add(rev)
            s.flush()
            s.add(smr)
            s.commit()

        barrier.wait()
        # Repeatedly open & close sessions so SQLAlchemy Connection wrapper addresses churn.
        for _ in range(15):
            with SessionFactory() as s:
                facets = ArchiveSearchService(s).facets("churn-c", snapshot_id="churn-snap")
                observed[label].add(facets["date_bounds"]["min_sent_at"][:4])

    try:
        t1 = threading.Thread(target=_worker, args=("t2024", 2024))
        t2 = threading.Thread(target=_worker, args=("t2023", 2023))
        t1.start()
        t2.start()
        t1.join()
        t2.join()
        assert observed == {"t2024": {"2024"}, "t2023": {"2023"}}
    finally:
        engine.dispose()


def test_pair_atlas_and_superseded_placement_never_poison_shared_cache(tmp_path: Path) -> None:
    clear_all_read_caches()
    engine = create_configured_engine(f"sqlite:///{tmp_path / 'orm_nested.db'}")
    Base.metadata.create_all(engine)
    SessionFactory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    try:
        with SessionFactory() as s:
            corpus_id, snap_id, part_ids, msg_ids, rev_ids = _seed_synthetic_corpus(
                s, n_messages=16
            )
            inv = InvestigationService(s)
            ev = inv.create_evidence_set(
                corpus_id,
                snapshot_id=snap_id,
                title="Опора",
                items=[
                    {
                        "message_id": msg_ids[0],
                        "revision_id": rev_ids[0],
                        "role": "support",
                        "rationale": "тест",
                    }
                ],
            )
            created = inv.create_interpretation(
                corpus_id,
                snapshot_id=snap_id,
                interpretation_key="live-v1-key",
                evidence_set_id=ev["id"],
                lens="social",
                subject_type="participant",
                subject_id=part_ids[0],
                claim="Версия 1",
                scope_statement="снимок",
                alternative_explanation="иное",
                next_question="вопрос",
                placements=[
                    {
                        "view_type": "participant",
                        "subject_id": part_ids[0],
                        "lens": "social",
                    }
                ],
            )
            rev1_id = created["revision"]["id"]

        with SessionFactory() as session_a, SessionFactory() as session_b:
            # Session A holds stale Participant AND stale InterpretationPlacement in identity map.
            stale_part = session_a.get(Participant, part_ids[0])
            stale_pl = session_a.scalar(
                select(InterpretationPlacement).where(
                    InterpretationPlacement.interpretation_key == "live-v1-key"
                )
            )
            assert stale_part is not None and stale_pl is not None
            assert stale_pl.active_revision_id == rev1_id

            # Session B renames Participant AND supersedes InterpretationPlacement v1 -> v2.
            inv_b = InvestigationService(session_b)
            inv_b.correct_participant_identity(
                corpus_id,
                part_ids[0],
                display_name="Участник 0 (переименован)",
                reason="тест атласа",
            )
            inv_b.supersede_interpretation(
                corpus_id,
                "live-v1-key",
                predecessor_revision_id=rev1_id,
                snapshot_id=snap_id,
                evidence_set_id=ev["id"],
                lens="social",
                claim="Версия 2",
                scope_statement="снимок",
                alternative_explanation="иное",
                next_question="вопрос",
            )

            # Session A computes BOTH pair atlas and participant portrait.
            atlas_a = AtlasService(session_a).get_pair_atlas(
                corpus_id, part_ids[0], part_ids[1], snapshot_id=snap_id
            )
            claim_part_names = {
                p["display_name"] for p in atlas_a["live_claims"]["participants"]
            }
            assert "Участник 0 (переименован)" in claim_part_names
            assert "Участник 0" not in claim_part_names

            pp_a = PortraitService(session_a).get_participant_portrait(
                corpus_id, part_ids[0], snapshot_id=snap_id
            )
            assert pp_a["live_claims"]["items"][0]["revision"]["version"] == 2
            assert pp_a["live_claims"]["items"][0]["revision"]["claim"] == "Версия 2"

        # Fresh Session C reading from warm cache must receive v2 and renamed participant.
        with SessionFactory() as session_c:
            pp_c = PortraitService(session_c).get_participant_portrait(
                corpus_id, part_ids[0], snapshot_id=snap_id
            )
            assert pp_c["live_claims"]["items"][0]["revision"]["version"] == 2
            assert pp_c["participant"]["display_name"] == "Участник 0 (переименован)"

            atlas_c = AtlasService(session_c).get_pair_atlas(
                corpus_id, part_ids[0], part_ids[1], snapshot_id=snap_id
            )
            assert {
                p["display_name"] for p in atlas_c["live_claims"]["participants"]
            } == claim_part_names
    finally:
        engine.dispose()


def test_overlapping_s2_response_relation_does_not_invalidate_s1_facets_etag(
    tmp_path: Path,
) -> None:
    clear_all_read_caches()
    engine = create_configured_engine(f"sqlite:///{tmp_path / 's1_s2_facets.db'}")
    Base.metadata.create_all(engine)
    SessionFactory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    try:
        with SessionFactory() as s:
            corpus_id, snap1_id, _, msg_ids, rev_ids = _seed_synthetic_corpus(s, n_messages=8)
            snap2 = CorpusSnapshot(
                id="snap-2-overlap",
                corpus_id=corpus_id,
                parent_snapshot_id=snap1_id,
                source_hash="7" * 64,
                manifest_hash="8" * 64,
                message_count=2,
            )
            s.add(snap2)
            s.flush()
            for idx in range(2):
                s.add(
                    SnapshotMessageRevision(
                        snapshot_id=snap2.id,
                        message_id=msg_ids[idx],
                        revision_id=rev_ids[idx],
                    )
                )
            s.commit()

        with SessionFactory() as s:
            _, etag_before = ArchiveSearchService(s).facets_with_etag(
                corpus_id, snapshot_id=snap1_id
            )

        with SessionFactory() as s:
            s.add(
                ResponseRelation(
                    snapshot_id="snap-2-overlap",
                    source_message_id=msg_ids[1],
                    target_message_id=msg_ids[0],
                    source_revision_id=rev_ids[1],
                    target_revision_id=rev_ids[0],
                    explicit=True,
                )
            )
            s.commit()

        with SessionFactory() as s:
            _, etag_after = ArchiveSearchService(s).facets_with_etag(
                corpus_id, snapshot_id=snap1_id
            )
            assert etag_after == etag_before
    finally:
        engine.dispose()


def test_unresolved_sender_linking_invalidates_facets_cache_and_etag(tmp_path: Path) -> None:
    clear_all_read_caches()
    engine = create_configured_engine(f"sqlite:///{tmp_path / 'unlink_facets.db'}")
    Base.metadata.create_all(engine)
    SessionFactory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    try:
        with SessionFactory() as s:
            corpus = Corpus(id="c-unres", name="Unres", language="ru")
            s.add(corpus)
            s.flush()
            conv = Conversation(
                id="conv-unres",
                corpus_id="c-unres",
                external_id="1",
                source_namespace="test",
                title="Chat",
                platform="telegram",
            )
            snap = CorpusSnapshot(
                id="snap-unres",
                corpus_id="c-unres",
                source_hash="a" * 64,
                manifest_hash="b" * 64,
                message_count=1,
            )
            # Existing corpus participant currently absent from snapshot messages.
            existing_part = Participant(
                id="p-existing",
                corpus_id="c-unres",
                display_name="Анна Петрова",
                pseudonym="anna",
            )
            ts = datetime(2025, 3, 1, 12, 0, tzinfo=UTC)
            msg = Message(
                id="m-unres-1",
                conversation_id="conv-unres",
                external_id="1",
                sender_id=None,
                sent_at=ts,
                resolved_timestamp=ts,
                source_local_timestamp=ts.isoformat(),
                message_type="message",
                raw_metadata={"source_sender_name": "Аня (старый аккаунт)"},
            )
            rev = MessageRevision(
                id="r-unres-1",
                message_id="m-unres-1",
                revision_number=1,
                revision_kind="original",
                text="Привет из архива.",
                text_hash="c" * 64,
            )
            smr = SnapshotMessageRevision(
                snapshot_id="snap-unres", message_id="m-unres-1", revision_id="r-unres-1"
            )
            s.add_all([conv, snap, existing_part])
            s.flush()
            s.add(msg)
            s.flush()
            s.add(rev)
            s.flush()
            s.add(smr)
            s.commit()

        with SessionFactory() as s:
            f0, etag0 = ArchiveSearchService(s).facets_with_etag(
                "c-unres", snapshot_id="snap-unres"
            )
            assert len(f0["participants"]) == 0

        with SessionFactory() as s:
            ParticipantIdentityService(s).link_unresolved_sender(
                "c-unres",
                source_sender_name="Аня (старый аккаунт)",
                target_participant_id="p-existing",
                reason="подтверждено по контексту",
                snapshot_id="snap-unres",
            )

        with SessionFactory() as s:
            f1, etag1 = ArchiveSearchService(s).facets_with_etag(
                "c-unres", snapshot_id="snap-unres"
            )
            assert etag1 != etag0
            assert len(f1["participants"]) == 1
            assert f1["participants"][0]["id"] == "p-existing"
    finally:
        engine.dispose()

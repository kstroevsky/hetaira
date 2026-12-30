"""Phase 1.5 & Phase 2 performance, epoch tracking, read-model, and API regression tests."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import event, func, select, text
from sqlalchemy.orm import Session, sessionmaker

from prometheus_observatory.archive_search import (
    ArchiveSearchService,
    _folded_with_origins,
    find_literal_match_spans,
)
from prometheus_observatory.atlas import AtlasService
from prometheus_observatory.database import Base, create_configured_engine, get_session
from prometheus_observatory.identity import ParticipantIdentityService
from prometheus_observatory.importers import ImportService
from prometheus_observatory.investigations import InvestigationService
from prometheus_observatory.main import app
from prometheus_observatory.models import (
    AnalysisRun,
    Annotation,
    ContinuingThread,
    ContinuingThreadLink,
    ContinuingThreadMembership,
    Conversation,
    Corpus,
    CorpusReadEpoch,
    CorpusSnapshot,
    DiscourseRelation,
    Message,
    MessageRevision,
    Participant,
    ParticipantAccountLink,
    SnapshotMessageFact,
    SnapshotMessageRevision,
    SnapshotReadCache,
    Span,
)
from prometheus_observatory.object_store import ContentAddressedStore
from prometheus_observatory.portraits import PortraitService
from prometheus_observatory.read_cache import (
    READ_MODEL_RESPONSE_CACHE,
    SNAPSHOT_CONTEXT_CACHE,
    SNAPSHOT_COUNT_CACHE,
    clear_all_read_caches,
    flush_pending_l2_writes,
)
from prometheus_observatory.read_epochs import read_corpus_epochs
from prometheus_observatory.recalculation import RecalculationService
from prometheus_observatory.workspace import WorkspaceService


def _seed_corpus(
    session: Session,
    *,
    corpus_id: str = "c-p2",
    snapshot_id: str = "snap-p2",
    n_messages: int = 80,
    n_annotations: int = 0,
    n_null_conf: int = 0,
    n_hard_negatives: int = 0,
) -> tuple[str, str, list[str], list[str], list[str]]:
    corpus = Corpus(id=corpus_id, name=f"Phase2 {corpus_id}", language="ru")
    session.add(corpus)
    session.flush()
    conv = Conversation(
        id=f"conv-{corpus_id}",
        corpus_id=corpus.id,
        external_id="chat-1",
        source_namespace="p2-test",
        title="Synthetic P2 Chat",
        platform="telegram",
    )
    snap = CorpusSnapshot(
        id=snapshot_id,
        corpus_id=corpus.id,
        source_hash="a" * 64,
        manifest_hash="b" * 64,
        message_count=n_messages,
    )
    parts = [
        Participant(
            id=f"p-{corpus_id}-{i}",
            corpus_id=corpus.id,
            display_name=f"Участник {i}",
            pseudonym=f"pseudo_{i}",
        )
        for i in range(4)
    ]
    session.add_all([conv, snap, *parts])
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

    t0 = datetime(2025, 2, 1, 10, 0, tzinfo=UTC)
    msg_ids: list[str] = []
    rev_ids: list[str] = []
    msgs: list[Message] = []
    revs: list[MessageRevision] = []
    smrs: list[SnapshotMessageRevision] = []
    for i in range(n_messages):
        ts = t0 + timedelta(hours=i)
        mid = f"m-{corpus_id}-{i:05d}"
        rid = f"r-{corpus_id}-{i:05d}"
        msg_ids.append(mid)
        rev_ids.append(rid)
        txt = (
            f"Тестовое сообщение {i}: обсуждаем норму, ёлку и правила"
            + ("?" if i % 3 == 0 else ".")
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
    session.add_all(msgs)
    session.flush()
    session.add_all(revs)
    session.flush()
    session.add_all(smrs)
    session.flush()

    if n_annotations > 0:
        span_objs: list[object] = []
        ann_objs: list[object] = []
        for idx in range(n_annotations):
            rid = rev_ids[idx % len(rev_ids)]
            spid = f"sp-{corpus_id}-{idx:05d}"
            span_objs.append(
                Span(
                    id=spid,
                    revision_id=rid,
                    start_codepoint=0,
                    end_codepoint=10,
                    exact_text="Тестовое с",
                    exact_text_hash="d" * 64,
                )
            )
            is_null = idx >= (n_annotations - n_null_conf)
            alts = [{"label": "other", "hard_negative": True}] if idx < n_hard_negatives else []
            ann_objs.append(
                Annotation(
                    id=f"ann-{corpus_id}-{idx:05d}",
                    run_id=run.id,
                    snapshot_id=snap.id,
                    object_type="span",
                    object_id=spid,
                    kind="dialogue_act",
                    value={"label": "question" if idx % 3 == 0 else "statement"},
                    raw_confidence=None if is_null else round(0.95 - idx * 0.0001, 6),
                    status="provisional",
                    evidence=[{"object_type": "span", "object_id": spid}],
                    alternatives=alts,
                    provenance={},
                )
            )
        session.add_all(span_objs)
        session.flush()
        session.add_all(ann_objs)

    session.commit()
    return corpus.id, snap.id, [p.id for p in parts], msg_ids, rev_ids


def _make_client(session_factory: sessionmaker[Session]) -> TestClient:
    def _override():
        with session_factory() as s:
            yield s

    app.dependency_overrides[get_session] = _override
    return TestClient(app)


def test_cold_http_304_skips_producer_and_uses_minimal_sql(tmp_path: Path, monkeypatch) -> None:
    clear_all_read_caches()
    engine = create_configured_engine(f"sqlite:///{tmp_path / 'cold304.db'}")
    Base.metadata.create_all(engine)
    SessionFactory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    try:
        with SessionFactory() as s:
            corpus_id, snap_id, part_ids, _, _ = _seed_corpus(s, n_messages=40)

        client = _make_client(SessionFactory)
        try:
            endpoints = [
                f"/api/corpora/{corpus_id}/group-portrait?snapshot_id={snap_id}",
                f"/api/corpora/{corpus_id}/participants/{part_ids[0]}/portrait?snapshot_id={snap_id}",
                f"/api/corpora/{corpus_id}/participants/{part_ids[0]}/compare?dimension=purpose&snapshot_id={snap_id}",
                f"/api/corpora/{corpus_id}/relationships?snapshot_id={snap_id}",
                f"/api/corpora/{corpus_id}/relationships/{part_ids[0]}/{part_ids[1]}?snapshot_id={snap_id}",
                f"/api/corpora/{corpus_id}/archive-search/facets?snapshot_id={snap_id}",
                f"/api/corpora/{corpus_id}/participants?snapshot_id={snap_id}",
            ]
            etags: dict[str, str] = {}
            for url in endpoints:
                res = client.get(url)
                assert res.status_code == 200, f"{url}: {res.text}"
                etags[url] = res.headers["etag"]

            # Simulate completely cold server process: clear all L1 caches AND delete L2 rows.
            clear_all_read_caches()
            with engine.begin() as conn:
                conn.execute(text("DELETE FROM snapshot_read_cache"))

            # Fail loudly if ANY heavy producer executes on a valid cold conditional 304!
            def _boom(*_args, **_kwargs):
                raise AssertionError("Cold 304 must never execute producer!")

            monkeypatch.setattr(PortraitService, "_compute_group_portrait", _boom)
            monkeypatch.setattr(PortraitService, "_compute_participant_portrait", _boom)
            monkeypatch.setattr(PortraitService, "_compute_participant_slice_compare", _boom)
            monkeypatch.setattr(PortraitService, "_compute_participants_roster", _boom)
            monkeypatch.setattr(AtlasService, "_compute_list_pairs", _boom)
            monkeypatch.setattr(AtlasService, "_compute_pair_atlas", _boom)
            monkeypatch.setattr(ArchiveSearchService, "_compute_facets", _boom)

            sql_count = 0

            @event.listens_for(engine, "before_cursor_execute")
            def _count(*_args):
                nonlocal sql_count
                sql_count += 1

            for url, etag in etags.items():
                sql_count = 0
                res = client.get(url, headers={"If-None-Match": etag})
                assert res.status_code == 304, f"{url}: expected 304, got {res.status_code}"
                assert res.content == b""
                assert sql_count <= 6, f"{url}: expected <=6 SQL on 304, got {sql_count}"
        finally:
            app.dependency_overrides.clear()
    finally:
        engine.dispose()


def test_preserialized_cache_returns_isolated_dict_copies(tmp_path: Path) -> None:
    clear_all_read_caches()
    engine = create_configured_engine(f"sqlite:///{tmp_path / 'immutable_dict.db'}")
    Base.metadata.create_all(engine)
    SessionFactory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    try:
        with SessionFactory() as s:
            corpus_id, snap_id, _, _, _ = _seed_corpus(s, n_messages=24)

        with SessionFactory() as s:
            gp1 = PortraitService(s).get_group_portrait(corpus_id, snapshot_id=snap_id)
            original_total = gp1["coverage"]["total_messages"]
            gp1["coverage"]["total_messages"] = -999
            gp1["discovery_leads"].clear()

            gp2 = PortraitService(s).get_group_portrait(corpus_id, snapshot_id=snap_id)
            assert gp2["coverage"]["total_messages"] == original_total
            assert gp2 is not gp1
    finally:
        engine.dispose()


def test_keyset_comparison_cases_handles_nulls_and_caps_counterexamples(tmp_path: Path) -> None:
    engine = create_configured_engine(f"sqlite:///{tmp_path / 'keyset.db'}")
    Base.metadata.create_all(engine)
    SessionFactory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    try:
        with SessionFactory() as s:
            corpus_id, _, _, _, _ = _seed_corpus(
                s,
                n_messages=60,
                n_annotations=1150,
                n_null_conf=100,
                n_hard_negatives=12,
            )

        sql_count = 0

        @event.listens_for(engine, "before_cursor_execute")
        def _count(*_args):
            nonlocal sql_count
            sql_count += 1

        with SessionFactory() as s:
            ws = WorkspaceService(s).workspace(corpus_id)
            assert len(ws.microscope.supporting_cases) == 3
            assert len(ws.microscope.counterexamples) == 3
            assert sql_count <= 30, f"expected bounded keyset SQL, got {sql_count}"
    finally:
        engine.dispose()


def test_monotonic_corpus_read_epochs_cover_all_mutation_lanes_and_rollbacks(
    tmp_path: Path,
) -> None:
    clear_all_read_caches()
    engine = create_configured_engine(f"sqlite:///{tmp_path / 'epochs.db'}")
    Base.metadata.create_all(engine)
    SessionFactory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    try:
        with SessionFactory() as s:
            corpus_id, snap_id, part_ids, msg_ids, rev_ids = _seed_corpus(s, n_messages=20)
            ep0 = read_corpus_epochs(s, corpus_id)
            assert ep0 is not None
            assert ep0.base_seq >= 1

        # 1. Rollback must NEVER advance epoch counters.
        with SessionFactory() as s:
            p = s.get(Participant, part_ids[0])
            assert p is not None
            p.display_name = "Откат"
            s.flush()
            s.rollback()
        with SessionFactory() as s:
            ep_after_rb = read_corpus_epochs(s, corpus_id)
            assert ep_after_rb == ep0

        # 2. DiscourseRelation provisional -> accepted -> rejected must advance discourse_seq.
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
            dr = DiscourseRelation(
                id="dr-p2-1",
                run_id=cg_run.id,
                snapshot_id=snap_id,
                source_message_id=msg_ids[1],
                source_revision_id=rev_ids[1],
                target_message_id=msg_ids[0],
                target_revision_id=rev_ids[0],
                relation_type="SUPPORTS",
                annotation_id=ann.id,
                scoring_method="rules-ru-v1",
                raw_score=0.88,
                status="provisional",
            )
            s.add(dr)
            s.commit()
            ep_dr1 = read_corpus_epochs(s, corpus_id)
            assert ep_dr1 is not None and ep_dr1.discourse_seq > ep0.discourse_seq

        with SessionFactory() as s:
            dr = s.get(DiscourseRelation, "dr-p2-1")
            assert dr is not None
            dr.status = "accepted"
            s.commit()
            ep_dr2 = read_corpus_epochs(s, corpus_id)
            assert ep_dr2 is not None and ep_dr2.discourse_seq > ep_dr1.discourse_seq

        # 3. ParticipantAccountLink & ContinuingThreadLink advance base_seq.
        with SessionFactory() as s:
            s.add(
                ParticipantAccountLink(
                    id="lnk-p2",
                    corpus_id=corpus_id,
                    participant_a_id=part_ids[0],
                    participant_b_id=part_ids[1],
                    status="active",
                    reason="test",
                )
            )
            s.commit()
            ep_lnk = read_corpus_epochs(s, corpus_id)
            assert ep_lnk is not None and ep_lnk.base_seq > ep_dr2.base_seq

        with SessionFactory() as s:
            th = ContinuingThread(
                id="th-p2",
                corpus_id=corpus_id,
                snapshot_id=snap_id,
                thread_key="topic-a",
                version=1,
                title="Тема А",
                topic_summary="описание",
                reviewer="tester",
                membership_hash="1" * 64,
                content_hash="2" * 64,
            )
            s.add(th)
            s.flush()
            s.add(
                ContinuingThreadMembership(
                    thread_id=th.id,
                    message_id=msg_ids[0],
                    revision_id=rev_ids[0],
                    episode_index=1,
                    position_in_thread=0,
                    transition_kind="opening",
                )
            )
            s.add(
                ContinuingThreadLink(
                    thread_id=th.id,
                    source_message_id=msg_ids[1],
                    source_revision_id=rev_ids[1],
                    target_message_id=msg_ids[0],
                    target_revision_id=rev_ids[0],
                    link_kind="continuation",
                    evidence_rationale="test",
                    provenance="human",
                    review_status="accepted",
                )
            )
            s.commit()
            ep_th = read_corpus_epochs(s, corpus_id)
            assert ep_th is not None and ep_th.base_seq > ep_lnk.base_seq

        # 4. Raw SQL DML via session.execute(text(...)) advances epochs.
        with SessionFactory() as s:
            s.execute(
                text("UPDATE participants SET display_name = 'Raw SQL Name' WHERE id = :pid"),
                {"pid": part_ids[0]},
            )
            s.commit()
            ep_raw = read_corpus_epochs(s, corpus_id)
            assert ep_raw is not None
            assert ep_raw.base_seq > ep_th.base_seq
            assert ep_raw.facets_seq > ep_th.facets_seq

        # 5. Deleting a corpus cascades cleanly without FK error from corpus_read_epochs.
        with SessionFactory() as s:
            c2 = Corpus(id="c-del", name="Delete Me", language="ru")
            s.add(c2)
            s.flush()
            s.add(
                Participant(
                    id="p-del",
                    corpus_id=c2.id,
                    display_name="Временный",
                    pseudonym="tmp",
                )
            )
            s.commit()
            assert s.get(CorpusReadEpoch, "c-del") is not None
        with SessionFactory() as s:
            c2 = s.get(Corpus, "c-del")
            assert c2 is not None
            s.delete(c2)
            s.commit()
            assert s.get(CorpusReadEpoch, "c-del") is None
    finally:
        engine.dispose()


def test_snapshot_message_facts_eager_import_lazy_backfill_and_parity(tmp_path: Path) -> None:
    clear_all_read_caches()
    engine = create_configured_engine(f"sqlite:///{tmp_path / 'facts.db'}")
    Base.metadata.create_all(engine)
    SessionFactory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    try:
        # 1. Eager population during real Telegram JSON import.
        export_payload = {
            "name": "Facts Import Chat",
            "id": 9001,
            "type": "private_supergroup",
            "messages": [
                {
                    "id": 1,
                    "type": "message",
                    "date": "2025-03-01T10:00:00",
                    "from": "Анна",
                    "from_id": "user1",
                    "text": "Как устроена норма в этой группе?",
                },
                {
                    "id": 2,
                    "type": "message",
                    "date": "2025-03-01T10:15:00",
                    "from": "Борис",
                    "from_id": "user2",
                    "reply_to_message_id": 1,
                    "text": "Давай разберём по шагам, с примерами из архива и ссылками на реплики.",
                },
            ],
        }
        store = ContentAddressedStore(tmp_path / "objects")
        stored = store.put_bytes(json.dumps(export_payload, ensure_ascii=False).encode("utf-8"))
        with SessionFactory() as s:
            c_imp = Corpus(name="Imported Facts Corpus", language="ru")
            s.add(c_imp)
            s.commit()
            imp_res = ImportService(s).import_object(
                c_imp, stored, "chat.json", "application/json", "telegram"
            )
            fact_cnt = s.scalar(
                select(func.count())
                .select_from(SnapshotMessageFact)
                .where(SnapshotMessageFact.snapshot_id == imp_res.snapshot_id)
            )
            assert fact_cnt == 2

        # 2. Legacy snapshot without facts -> exact parity vs facts-backed + text-free _LightRev.
        with SessionFactory() as s:
            corpus_id, snap_id, part_ids, _, _ = _seed_corpus(s, n_messages=40)
            assert (
                s.scalar(
                    select(func.count())
                    .select_from(SnapshotMessageFact)
                    .where(SnapshotMessageFact.snapshot_id == snap_id)
                )
                == 0
            )

        # Compute reference payload without facts (simulate table/backfill disabled via bypass).
        with SessionFactory() as s:
            svc = PortraitService(s)
            gp_no_facts = svc._compute_group_portrait(
                corpus_id,
                s.get(CorpusSnapshot, snap_id),
                split_at=None,
                lens=None,
                censor_hours=24.0,
                base_epoch="ref",
            )
            # Lazy backfill happened inside ensure_snapshot_facts! Verify facts now populated.
            assert (
                s.scalar(
                    select(func.count())
                    .select_from(SnapshotMessageFact)
                    .where(SnapshotMessageFact.snapshot_id == snap_id)
                )
                == 40
            )

        # Now clear caches and compute strictly from SnapshotMessageFact -> exact JSON parity!
        clear_all_read_caches()
        with SessionFactory() as s:
            gp_with_facts = PortraitService(s).get_group_portrait(corpus_id, snapshot_id=snap_id)
            assert gp_with_facts == gp_no_facts
            pp = PortraitService(s).get_participant_portrait(
                corpus_id, part_ids[0], snapshot_id=snap_id
            )
            assert pp["participant"]["id"] == part_ids[0]
            cmp_res = PortraitService(s).compare_participant_slices(
                corpus_id, part_ids[0], dimension="purpose", snapshot_id=snap_id
            )
            assert cmp_res["dimension"] == "purpose"

            # Verify cached _LightRev retains ZERO raw message text strings in RAM.
            cached_ctx = next(iter(SNAPSHOT_CONTEXT_CACHE._entries.values()))
            sample_rev = next(iter(cached_ctx["msg_map"].values()))[1]
            assert not hasattr(sample_rev, "text")
            assert hasattr(sample_rev, "char_count")
            assert hasattr(sample_rev, "length_stratum")
            assert hasattr(sample_rev, "is_question")
    finally:
        engine.dispose()


def test_persistent_l2_gzip_cache_survives_l1_clear_and_rotates_on_mutation(
    tmp_path: Path, monkeypatch
) -> None:
    clear_all_read_caches()
    engine = create_configured_engine(f"sqlite:///{tmp_path / 'l2cache.db'}")
    Base.metadata.create_all(engine)
    SessionFactory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    try:
        with SessionFactory() as s:
            corpus_id, snap_id, part_ids, _, _ = _seed_corpus(s, n_messages=30)

        with SessionFactory() as s:
            gp1, etag1 = PortraitService(s).get_group_portrait_with_etag(
                corpus_id, snapshot_id=snap_id
            )
            assert flush_pending_l2_writes(timeout=5.0)
            l2_rows = s.scalar(
                select(func.count())
                .select_from(SnapshotReadCache)
                .where(SnapshotReadCache.corpus_id == corpus_id)
            )
            assert l2_rows >= 1

        # Simulate process restart: wipe ALL L1 in-memory caches!
        clear_all_read_caches()

        # Verify L2 serves the exact payload with ZERO producer executions.
        def _boom(*_args, **_kwargs):
            raise AssertionError("L2 cache hit must not run _compute_group_portrait!")

        monkeypatch.setattr(PortraitService, "_compute_group_portrait", _boom)
        with SessionFactory() as s:
            gp2, etag2 = PortraitService(s).get_group_portrait_with_etag(
                corpus_id, snapshot_id=snap_id
            )
            assert etag2 == etag1
            assert gp2 == gp1
            assert READ_MODEL_RESPONSE_CACHE.misses == 1  # missed L1, served from L2!

        # Restore producer, mutate participant name -> epoch rotates -> L2 misses & recomputes.
        monkeypatch.undo()
        with SessionFactory() as s:
            InvestigationService(s).correct_participant_identity(
                corpus_id, part_ids[0], display_name="Участник 0 (L2 обновлён)", reason="l2 test"
            )
        clear_all_read_caches()
        with SessionFactory() as s:
            gp3, etag3 = PortraitService(s).get_group_portrait_with_etag(
                corpus_id, snapshot_id=snap_id
            )
            assert etag3 != etag1
            names = {p["display_name"] for p in gp3["attention_and_roles"]["participants"]}
            assert "Участник 0 (L2 обновлён)" in names
    finally:
        engine.dispose()


def test_archive_search_nfc_fast_reject_and_single_pass_parity(tmp_path: Path) -> None:
    # Verify exact Unicode fast-path parity across Russian е/ё, NFD, CRLF, and ß boundary cases.
    cases = [
        ("Обычный текст без совпадения", "ёлка"),
        ("В лесу родилась Ёлка и елка", "ёлка"),
        ("В лесу родилась е\u0308лка (NFD)", "ёлка"),
        ("Строка один\r\nСтрока два", "один\nстрока"),
        ("Große", "s"),
        ("Große Straße", "ss"),
        ("Привет 😊 мир", "мир"),
    ]
    for source_text, query in cases:
        spans = find_literal_match_spans(source_text, query)
        folded, origins = _folded_with_origins(source_text)
        # Ensure fast-reject never drops a true match and preserves exact UTF-16 & codepoint spans.
        for sp in spans:
            assert source_text[sp.start_codepoint : sp.end_codepoint] == sp.exact_text
            assert sp.start_utf16 == len(source_text[: sp.start_codepoint].encode("utf-16-le")) // 2
            assert sp.end_utf16 == len(source_text[: sp.end_codepoint].encode("utf-16-le")) // 2
        if query == "s" and "Große" in source_text:
            assert spans == []
        if query == "ёлка" and "е\u0308лка" in source_text:
            assert len(spans) == 1
        assert len(folded) == len(origins)

    # Verify single-pass lexical bounded scan + SNAPSHOT_COUNT_CACHE reuse.
    clear_all_read_caches()
    engine = create_configured_engine(f"sqlite:///{tmp_path / 'search_p2.db'}")
    Base.metadata.create_all(engine)
    SessionFactory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    try:
        with SessionFactory() as s:
            corpus_id, snap_id, _, _, _ = _seed_corpus(s, n_messages=50)
            svc = ArchiveSearchService(s)
            p1 = svc.search_page(corpus_id, "ёлку", mode="lexical", snapshot_id=snap_id)
            assert p1.snapshot_message_count == 50
            assert len(p1.hits) > 0
            hits_before = SNAPSHOT_COUNT_CACHE.hits
            p2 = svc.search_page(corpus_id, "правила", mode="lexical", snapshot_id=snap_id)
            assert p2.snapshot_message_count == 50
            assert SNAPSHOT_COUNT_CACHE.hits >= hits_before + 1
    finally:
        engine.dispose()


def test_sqlite_recalculation_stays_synchronous_so_follow_up_writes_never_lock(
    tmp_path: Path,
) -> None:
    engine = create_configured_engine(f"sqlite:///{tmp_path / 'sync_recalc.db'}")
    Base.metadata.create_all(engine)
    SessionFactory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    try:
        with SessionFactory() as s:
            corpus_id, snap_id, _, _, _ = _seed_corpus(s, n_messages=12)
            s.add(
                AnalysisRun(
                    snapshot_id=snap_id,
                    run_type="observatory-overview",
                    status="completed",
                    progress=1.0,
                    configuration={},
                )
            )
            s.commit()
            status = RecalculationService(s).trigger_after_structural_change(
                corpus_id,
                snapshot_id=snap_id,
                trigger_reason="sqlite sync safety test",
            )
            assert status["status"] in {"completed", "idle"}
            assert not status["failed_run_types"]

        # Immediate follow-up user write succeeds without SQLite writer lock contention.
        with SessionFactory() as s:
            s.add(
                Participant(
                    id="p-follow-up",
                    corpus_id=corpus_id,
                    display_name="Новый участник",
                    pseudonym="new_member",
                )
            )
            s.commit()
            assert s.get(Participant, "p-follow-up") is not None
    finally:
        engine.dispose()


def test_sqlite_reads_and_l2_cache_never_fail_or_stall_under_writer_or_concurrency(
    tmp_path: Path,
) -> None:
    import sqlite3
    import threading
    import time

    clear_all_read_caches()
    db_file = tmp_path / "sqlite_lock_free.db"
    engine = create_configured_engine(f"sqlite:///{db_file}")
    Base.metadata.create_all(engine)
    SessionFactory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    try:
        with SessionFactory() as s:
            corpus_id, snap_id, part_ids, _, _ = _seed_corpus(s, n_messages=30)

        client = _make_client(SessionFactory)
        try:
            # 1. Hold BEGIN IMMEDIATE on a separate raw SQLite connection while serving cold GETs
            # on a snapshot with NO snapshot_message_facts yet. Reads must fall back cleanly to
            # HTTP 200 in < 1.5s (never HTTP 500, never waiting for 5s busy_timeout).
            blocker = sqlite3.connect(str(db_file), isolation_level=None)
            try:
                blocker.execute("BEGIN IMMEDIATE")
                for url in (
                    f"/api/corpora/{corpus_id}/group-portrait?snapshot_id={snap_id}",
                    f"/api/corpora/{corpus_id}/participants?snapshot_id={snap_id}",
                    f"/api/corpora/{corpus_id}/relationships?snapshot_id={snap_id}",
                    f"/api/corpora/{corpus_id}/archive-search/facets?snapshot_id={snap_id}",
                ):
                    clear_all_read_caches()
                    t0 = time.perf_counter()
                    res = client.get(url)
                    elapsed = time.perf_counter() - t0
                    assert res.status_code == 200, f"{url}: {res.text}"
                    assert elapsed < 1.5, f"{url}: stalled {elapsed:.2f}s under active writer"
            finally:
                blocker.execute("ROLLBACK")
                blocker.close()

            # 2. 10 concurrent cold reads across distinct keys must never exhaust the pool or stall.
            clear_all_read_caches()
            errors: list[str] = []
            barrier = threading.Barrier(10)

            def _worker(idx: int) -> None:
                try:
                    barrier.wait(timeout=5.0)
                    with SessionFactory() as ws:
                        PortraitService(ws).compare_participant_slices_with_etag(
                            corpus_id,
                            part_ids[idx % len(part_ids)],
                            dimension="purpose",
                            snapshot_id=snap_id,
                            censor_window_hours=float(idx + 1),
                        )
                except Exception as exc:  # pragma: no cover - assertion target
                    errors.append(f"worker {idx}: {exc}")

            t0 = time.perf_counter()
            threads = [threading.Thread(target=_worker, args=(i,)) for i in range(10)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=15.0)
            elapsed = time.perf_counter() - t0
            assert not errors, errors
            assert elapsed < 10.0, f"10 concurrent cold reads stalled {elapsed:.2f}s"
            flush_pending_l2_writes(timeout=5.0)
        finally:
            app.dependency_overrides.clear()
    finally:
        engine.dispose()


def test_participants_roster_scopes_live_claim_count_to_snapshot_lineage(tmp_path: Path) -> None:
    clear_all_read_caches()
    engine = create_configured_engine(f"sqlite:///{tmp_path / 'roster_scope.db'}")
    Base.metadata.create_all(engine)
    SessionFactory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    try:
        with SessionFactory() as s:
            corpus_id, s1_id, part_ids, msg_ids, rev_ids = _seed_corpus(
                s, corpus_id="c-scope", snapshot_id="snap-s1", n_messages=10
            )
            s2 = CorpusSnapshot(
                id="snap-s2",
                corpus_id=corpus_id,
                parent_snapshot_id=s1_id,
                source_hash="f" * 64,
                manifest_hash="e" * 64,
                message_count=10,
            )
            s.add(s2)
            s.flush()
            for mid, rid in zip(msg_ids, rev_ids, strict=True):
                s.add(SnapshotMessageRevision(snapshot_id=s2.id, message_id=mid, revision_id=rid))
            s.commit()

            inv = InvestigationService(s)
            ev_s2 = inv.create_evidence_set(
                corpus_id,
                snapshot_id=s2.id,
                title="Опора S2",
                items=[
                    {
                        "message_id": msg_ids[0],
                        "revision_id": rev_ids[0],
                        "role": "support",
                        "rationale": "тест S2",
                    }
                ],
            )
            inv.create_interpretation(
                corpus_id,
                snapshot_id=s2.id,
                interpretation_key="claim-s2-only",
                evidence_set_id=ev_s2["id"],
                lens="social",
                subject_type="participant",
                subject_id=part_ids[0],
                claim="Вывод только на S2",
                scope_statement="S2",
                alternative_explanation="иное",
                next_question="вопрос",
                placements=[
                    {"view_type": "participant", "subject_id": part_ids[0], "lens": "social"}
                ],
            )

        with SessionFactory() as s:
            roster_s1 = PortraitService(s).list_participants_roster(corpus_id, snapshot_id=s1_id)
            roster_s2 = PortraitService(s).list_participants_roster(
                corpus_id, snapshot_id="snap-s2"
            )
            s1_by_id = {p["id"]: p for p in roster_s1["participants"]}
            s2_by_id = {p["id"]: p for p in roster_s2["participants"]}
            assert s1_by_id[part_ids[0]]["live_claim_count"] == 0
            assert s2_by_id[part_ids[0]]["live_claim_count"] == 1
    finally:
        engine.dispose()


def test_phase2_bootstrap_messages_participants_and_summary_studies_endpoints(
    tmp_path: Path,
) -> None:
    clear_all_read_caches()
    engine = create_configured_engine(f"sqlite:///{tmp_path / 'api_p2.db'}")
    Base.metadata.create_all(engine)
    SessionFactory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    try:
        client = _make_client(SessionFactory)
        try:
            # 1. Empty database bootstrap returns status='empty_corpora' without 404.
            r_empty = client.get("/api/bootstrap")
            assert r_empty.status_code == 200
            assert r_empty.json()["status"] == "empty_corpora"

            # 2. Seed two corpora + saved investigations.
            with SessionFactory() as s:
                c1, s1, p1s, m1s, r1s = _seed_corpus(
                    s, corpus_id="c-one", snapshot_id="s-one", n_messages=30
                )
                c2, s2, _, _, _ = _seed_corpus(
                    s, corpus_id="c-two", snapshot_id="s-two", n_messages=10
                )
                inv = InvestigationService(s)
                ev = inv.create_evidence_set(
                    c1,
                    snapshot_id=s1,
                    title="Опора P2",
                    items=[
                        {
                            "message_id": m1s[0],
                            "revision_id": r1s[0],
                            "role": "support",
                            "rationale": "пример",
                        }
                    ],
                )
                created = inv.create_interpretation(
                    c1,
                    snapshot_id=s1,
                    interpretation_key="p2-claim",
                    evidence_set_id=ev["id"],
                    lens="social",
                    subject_type="participant",
                    subject_id=p1s[0],
                    claim="Вывод P2",
                    scope_statement="снимок",
                    alternative_explanation="иное",
                    next_question="далее",
                    placements=[
                        {"view_type": "participant", "subject_id": p1s[0], "lens": "social"}
                    ],
                )
                inv.create_saved_investigation(
                    c1,
                    title="Исследование P2",
                    question="Вопрос P2?",
                    scope={"note": "снимок"},
                    pinned_snapshot_id=s1,
                    pinned_interpretation_revision_ids=[created["revision"]["id"]],
                    pinned_evidence_set_ids=[ev["id"]],
                )

            # 3. Bootstrap ready + corpus_not_found.
            r_boot = client.get(f"/api/bootstrap?corpus_id={c1}")
            assert r_boot.status_code == 200
            boot = r_boot.json()
            assert boot["status"] == "ready"
            assert boot["corpus"]["id"] == c1
            assert len(boot["corpora"]) == 2
            assert len(boot["snapshots"]) == 1
            assert boot["overview"]["snapshot_id"] == s1
            assert boot["overview"]["message_count"] == 30
            assert boot["selected_message_id"] == m1s[4]
            assert "base_seq" in boot["read_epochs"]

            r_missing = client.get("/api/bootstrap?corpus_id=no-such-corpus")
            assert r_missing.status_code == 200
            assert r_missing.json()["status"] == "corpus_not_found"
            assert len(r_missing.json()["corpora"]) == 2

            # 4. Scoped /messages endpoint enforces snapshot ownership.
            r_msgs = client.get(f"/api/corpora/{c1}/messages?snapshot_id={s1}&limit=10")
            assert r_msgs.status_code == 200
            assert len(r_msgs.json()) == 10
            r_cross = client.get(f"/api/corpora/{c1}/messages?snapshot_id={s2}")
            assert r_cross.status_code == 404

            # 5. Lightweight /participants roster endpoint with counts, ETag, and 304.
            r_parts = client.get(f"/api/corpora/{c1}/participants?snapshot_id={s1}")
            assert r_parts.status_code == 200
            roster = r_parts.json()
            assert roster["snapshot_id"] == s1
            assert len(roster["participants"]) == 4
            by_id = {p["id"]: p for p in roster["participants"]}
            assert sum(p["snapshot_message_count"] for p in roster["participants"]) == 30
            assert by_id[p1s[0]]["live_claim_count"] == 1
            r_parts_304 = client.get(
                f"/api/corpora/{c1}/participants?snapshot_id={s1}",
                headers={"If-None-Match": r_parts.headers["etag"]},
            )
            assert r_parts_304.status_code == 304

            # 6. /saved-investigations?summary=true returns lightweight sidebar rows while
            # default summary=false preserves full payload backward compatibility.
            r_sum = client.get(f"/api/corpora/{c1}/saved-investigations?summary=true")
            assert r_sum.status_code == 200
            sums = r_sum.json()
            assert len(sums) == 1
            assert sums[0]["title"] == "Исследование P2"
            assert sums[0]["pinned_revisions_count"] == 1
            assert "pinned_revisions" not in sums[0]

            r_full = client.get(f"/api/corpora/{c1}/saved-investigations")
            assert r_full.status_code == 200
            fulls = r_full.json()
            assert len(fulls) == 1
            assert len(fulls[0]["pinned_revisions"]) == 1
            assert fulls[0]["id"] == sums[0]["id"]

            # 7. Unresolved sender linking immediately rotates /participants ETag & counts.
            with SessionFactory() as s:
                msg_unres = Message(
                    id="m-unres-p2",
                    conversation_id=f"conv-{c1}",
                    external_id="9999",
                    sender_id=None,
                    sent_at=datetime(2025, 2, 10, 10, 0, tzinfo=UTC),
                    resolved_timestamp=datetime(2025, 2, 10, 10, 0, tzinfo=UTC),
                    source_local_timestamp="2025-02-10T10:00:00+00:00",
                    message_type="message",
                    raw_metadata={"source_sender_name": "Старый ник"},
                )
                s.add(msg_unres)
                s.flush()
                rev_unres = MessageRevision(
                    id="r-unres-p2",
                    message_id=msg_unres.id,
                    revision_number=1,
                    revision_kind="original",
                    text="Сообщение без автора",
                    text_hash="e" * 64,
                )
                s.add(rev_unres)
                s.flush()
                s.add(
                    SnapshotMessageRevision(
                        snapshot_id=s1, message_id=msg_unres.id, revision_id=rev_unres.id
                    )
                )
                s.commit()

                ParticipantIdentityService(s).link_unresolved_sender(
                    c1,
                    source_sender_name="Старый ник",
                    target_participant_id=p1s[0],
                    reason="проверка обновления счётчика",
                    snapshot_id=s1,
                )
            r_parts_after = client.get(f"/api/corpora/{c1}/participants?snapshot_id={s1}")
            assert r_parts_after.status_code == 200
            assert r_parts_after.headers["etag"] != r_parts.headers["etag"]
            by_id_after = {p["id"]: p for p in r_parts_after.json()["participants"]}
            assert (
                by_id_after[p1s[0]]["snapshot_message_count"]
                == by_id[p1s[0]]["snapshot_message_count"] + 1
            )
        finally:
            app.dependency_overrides.clear()
    finally:
        engine.dispose()


def test_service_events_are_left_out_with_and_without_snapshot_facts(
    db_session: Session, tmp_path: Path, monkeypatch
) -> None:
    from test_portraits import _archive_with_join_events, _assert_service_events_are_not_counted

    from prometheus_observatory import portraits as portraits_module

    corpus = Corpus(name="Служебные события", language="ru")
    db_session.add(corpus)
    db_session.commit()
    payload = {"id": "joins", "name": "Клуб", "messages": _archive_with_join_events()}
    stored = ContentAddressedStore(tmp_path / "objects").put_bytes(
        json.dumps(payload, ensure_ascii=False).encode("utf-8")
    )
    snapshot_id = (
        ImportService(db_session)
        .import_object(corpus, stored, "joins.json", "application/json", "telegram")
        .snapshot_id
    )
    clear_all_read_caches()
    _assert_service_events_are_not_counted(db_session, corpus.id, snapshot_id)

    flush_pending_l2_writes()
    clear_all_read_caches()
    db_session.execute(text("DELETE FROM snapshot_read_cache"))
    db_session.commit()
    monkeypatch.setattr(portraits_module, "ensure_snapshot_facts", lambda *_a, **_k: False)
    _assert_service_events_are_not_counted(db_session, corpus.id, snapshot_id)
    clear_all_read_caches()

from __future__ import annotations

import gzip
import json
import sqlite3
import struct
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

import prometheus_observatory.read_cache as read_cache_mod
from prometheus_observatory.atlas import AtlasService
from prometheus_observatory.database import Base, create_configured_engine, get_session
from prometheus_observatory.facts_pack import (
    FACTS_PACK_MAGIC,
    FACTS_PACK_VERSION,
    FLAG_HAS_OTHER_RESOLVED_REPLY,
    FLAG_IS_QUESTION,
)
from prometheus_observatory.identity import ParticipantIdentityService
from prometheus_observatory.investigations import InvestigationService
from prometheus_observatory.main import app
from prometheus_observatory.models import (
    Conversation,
    Corpus,
    CorpusReadEpoch,
    CorpusSnapshot,
    Message,
    MessageRevision,
    Participant,
    ResponseRelation,
    SnapshotMessageFact,
    SnapshotMessageRevision,
    SnapshotReadCache,
)
from prometheus_observatory.portraits import PortraitService
from prometheus_observatory.read_cache import (
    SNAPSHOT_CONTEXT_CACHE,
    clear_all_read_caches,
    flush_pending_l2_writes,
)
from prometheus_observatory.read_epochs import read_corpus_epochs
from prometheus_observatory.slicing import CorpusSliceService
from prometheus_observatory.snapshot_facts import populate_snapshot_facts_in_session
from prometheus_observatory.workspace import WorkspaceService


def _make_client(session_factory: sessionmaker[Session]) -> TestClient:
    def _override_session():
        with session_factory() as s:
            yield s

    app.dependency_overrides[get_session] = _override_session
    return TestClient(app)


def _seed_corpus_with_snapshots(
    session: Session,
    *,
    name: str = "Phase3 Corpus",
    n_messages: int = 30,
    with_second_snapshot: bool = False,
) -> dict[str, str]:
    corpus = Corpus(name=name, source_type="telegram_json", language="ru")
    session.add(corpus)
    session.flush()

    conv = Conversation(
        corpus_id=corpus.id,
        platform="telegram",
        source_namespace="telegram:chat",
        external_id=f"chat-{corpus.id}",
        title="Основной чат",
    )
    session.add(conv)
    session.flush()

    p1 = Participant(corpus_id=corpus.id, display_name="Анна", pseudonym="P-001")
    p2 = Participant(corpus_id=corpus.id, display_name="Борис", pseudonym="P-002")
    p3 = Participant(corpus_id=corpus.id, display_name="Анна (второй)", pseudonym="P-003")
    session.add_all([p1, p2, p3])
    session.flush()

    s1 = CorpusSnapshot(
        corpus_id=corpus.id,
        source_hash=f"src1-{corpus.id}",
        manifest_hash=f"m1-{corpus.id}",
        message_count=n_messages,
        label="S1",
    )
    session.add(s1)
    session.flush()

    base_dt = datetime(2025, 1, 1, 10, 0, tzinfo=UTC)
    senders = [p1.id, p2.id, p3.id, None]
    msg_ids: list[str] = []
    rev_ids: list[str] = []
    for i in range(n_messages):
        sender_id = senders[i % len(senders)]
        reply_to = str(i) if i > 0 and i % 2 == 1 else None
        is_q = i % 3 == 0
        body = (
            f"Вопрос {i}: как изменится обсуждение?"
            if is_q
            else f"Утверждение {i}: развёрнутый ответ по теме архива с подробностями и контекстом."
        )
        ts = base_dt + timedelta(hours=i * 6)
        msg = Message(
            conversation_id=conv.id,
            external_id=str(i + 1),
            sender_id=sender_id,
            sent_at=ts,
            resolved_timestamp=ts,
            source_local_timestamp=ts.isoformat(),
            reply_to_external_id=reply_to,
            message_type="message",
            raw_metadata={},
        )
        session.add(msg)
        session.flush()
        rev = MessageRevision(
            message_id=msg.id,
            revision_number=1,
            text=body,
            text_hash=f"h-{msg.id}",
        )
        session.add(rev)
        session.flush()
        session.add(
            SnapshotMessageRevision(
                snapshot_id=s1.id,
                message_id=msg.id,
                revision_id=rev.id,
            )
        )
        msg_ids.append(msg.id)
        rev_ids.append(rev.id)

    populate_snapshot_facts_in_session(session, corpus.id, s1.id)

    s2_id = ""
    if with_second_snapshot:
        s2 = CorpusSnapshot(
            corpus_id=corpus.id,
            source_hash=f"src2-{corpus.id}",
            parent_snapshot_id=s1.id,
            manifest_hash=f"m2-{corpus.id}",
            message_count=n_messages,
            label="S2",
            created_at=base_dt + timedelta(days=30),
        )
        session.add(s2)
        session.flush()
        for mid, rid in zip(msg_ids, rev_ids, strict=True):
            session.add(
                SnapshotMessageRevision(snapshot_id=s2.id, message_id=mid, revision_id=rid)
            )
        populate_snapshot_facts_in_session(session, corpus.id, s2.id)
        s2_id = s2.id

    session.commit()
    return {
        "corpus_id": corpus.id,
        "conv_id": conv.id,
        "s1_id": s1.id,
        "s2_id": s2_id,
        "p1_id": p1.id,
        "p2_id": p2.id,
        "p3_id": p3.id,
        "msg0_id": msg_ids[0],
        "rev0_id": rev_ids[0],
    }


def test_savepoint_nested_release_and_rollback_preserve_root_epoch_and_isolation(
    tmp_path: Path,
) -> None:
    """Fixes Claude R2 #1 & Auditor A1-A3: nested savepoint release never steals root bumps
    and rolled-back savepoints never escalate into cross-corpus `all_lanes` invalidation."""
    clear_all_read_caches()
    engine = create_configured_engine(f"sqlite:///{tmp_path / 'sp.db'}")
    Base.metadata.create_all(engine)
    SessionFactory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    try:
        with SessionFactory() as s:
            a = _seed_corpus_with_snapshots(s, name="Corpus A", n_messages=6)
            b = _seed_corpus_with_snapshots(s, name="Corpus B", n_messages=6)

        with SessionFactory() as s:
            before_a = read_corpus_epochs(s, a["corpus_id"])
            before_b = read_corpus_epochs(s, b["corpus_id"])
            assert before_a is not None and before_b is not None

            # Warm roster cache for Corpus A before the savepoint mutation.
            roster_before = PortraitService(s).list_participants_roster(a["corpus_id"])
            names_before = {p["id"]: p["display_name"] for p in roster_before["participants"]}
            assert names_before[a["p1_id"]] == "Анна"

        with SessionFactory() as s:
            # 1. Outer root tx renames Participant in Corpus A and flushes.
            part_a = s.get(Participant, a["p1_id"])
            assert part_a is not None
            part_a.display_name = "Анна Обновлённая"
            s.flush()

            # 2. Outer savepoint wraps an inner savepoint that commits, then outer rolls back
            #    (including a flushed Message in Corpus A that disappears on rollback!).
            try:
                with s.begin_nested():
                    ghost_ts = datetime(2025, 2, 1, tzinfo=UTC)
                    ghost_msg = Message(
                        conversation_id=a["conv_id"],
                        external_id="ghost-999",
                        sender_id=a["p1_id"],
                        sent_at=ghost_ts,
                        resolved_timestamp=ghost_ts,
                        source_local_timestamp=ghost_ts.isoformat(),
                        message_type="message",
                        raw_metadata={},
                    )
                    s.add(ghost_msg)
                    s.flush()
                    with s.begin_nested():
                        s.add(
                            MessageRevision(
                                message_id=ghost_msg.id,
                                revision_number=1,
                                text="rolled back text",
                                text_hash="ghost-hash",
                            )
                        )
                    raise RuntimeError("abort outer savepoint")
            except RuntimeError:
                pass

            # 3. Root commits Corpus A's rename.
            s.commit()

        with SessionFactory() as s:
            after_a = read_corpus_epochs(s, a["corpus_id"])
            after_b = read_corpus_epochs(s, b["corpus_id"])
            assert after_a is not None and after_b is not None
            # Corpus A MUST have bumped (not stolen by inner savepoint release!).
            assert after_a.base_seq > before_a.base_seq
            # Corpus B MUST NOT have been bumped by the rolled-back savepoint in Corpus A!
            assert after_b.base_seq == before_b.base_seq
            assert after_b.claims_seq == before_b.claims_seq

            # Roster cache serves the committed new name immediately (zero stale cache).
            roster_after = PortraitService(s).list_participants_roster(a["corpus_id"])
            names_after = {p["id"]: p["display_name"] for p in roster_after["participants"]}
            assert names_after[a["p1_id"]] == "Анна Обновлённая"
    finally:
        engine.dispose()


def test_precompressed_gzip_cache_and_corrupt_l2_recovery(tmp_path: Path) -> None:
    """L1/L2 serve pre-compressed gzip bytes cleanly without double-gzip, and corrupt L2
    rows degrade gracefully to recomputation instead of HTTP 500."""
    clear_all_read_caches()
    engine = create_configured_engine(f"sqlite:///{tmp_path / 'gzip_l2.db'}")
    Base.metadata.create_all(engine)
    SessionFactory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    try:
        with SessionFactory() as s:
            seed = _seed_corpus_with_snapshots(s, n_messages=16)

        client = _make_client(SessionFactory)
        try:
            url = f"/api/corpora/{seed['corpus_id']}/group-portrait"
            r1 = client.get(url, headers={"Accept-Encoding": "gzip"})
            assert r1.status_code == 200
            etag = r1.headers["etag"]
            assert etag.startswith('W/"')
            assert r1.headers.get("content-encoding") == "gzip"
            body1 = r1.json()
            assert body1["coverage"]["total_messages"] == 16
            assert flush_pending_l2_writes(timeout=5.0)

            # Warm L1 hit with gzip returns identical payload and 304 on If-None-Match.
            r2 = client.get(url, headers={"Accept-Encoding": "gzip"})
            assert r2.status_code == 200
            assert r2.headers.get("content-encoding") == "gzip"
            assert r2.json() == body1

            r304 = client.get(url, headers={"If-None-Match": etag})
            assert r304.status_code == 304

            # Corrupt L2 gzip blob on disk and wipe L1: endpoint MUST recover with HTTP 200.
            with SessionFactory() as s:
                rows = list(s.scalars(select(SnapshotReadCache)))
                assert len(rows) >= 1
                for row in rows:
                    row.payload_gzip = b"\x1f\x8btruncated-corrupt-garbage"
                s.commit()

            clear_all_read_caches()
            r_recovered = client.get(url, headers={"Accept-Encoding": "gzip"})
            assert r_recovered.status_code == 200
            assert r_recovered.json() == body1
            assert flush_pending_l2_writes(timeout=5.0)

            # Verify corrupt L2 row self-healed via ON CONFLICT DO UPDATE (F9).
            with SessionFactory() as s:
                healed_rows = list(s.scalars(select(SnapshotReadCache)))
                assert len(healed_rows) >= 1
                for row in healed_rows:
                    parsed = json.loads(gzip.decompress(row.payload_gzip).decode("utf-8"))
                    assert parsed["coverage"]["total_messages"] == 16

            # Zero-length L2 blob (b"") and empty-payload gzip stream must also recover &
            # self-heal (N3).
            for bad_blob in (b"", gzip.compress(b"")):
                with SessionFactory() as s:
                    for row in s.scalars(select(SnapshotReadCache)):
                        row.payload_gzip = bad_blob
                        row.payload_size = 0
                    s.commit()
                clear_all_read_caches()
                r_zero = client.get(url, headers={"Accept-Encoding": "gzip"})
                assert r_zero.status_code == 200
                assert r_zero.json() == body1
                assert flush_pending_l2_writes(timeout=5.0)
                with SessionFactory() as s:
                    for row in s.scalars(select(SnapshotReadCache)):
                        parsed = json.loads(gzip.decompress(row.payload_gzip).decode("utf-8"))
                        assert parsed["coverage"]["total_messages"] == 16
        finally:
            app.dependency_overrides.clear()
    finally:
        engine.dispose()


def test_l2_worker_auto_restarts_after_unexpected_base_exception(
    tmp_path: Path, monkeypatch
) -> None:
    """Fixes Claude R2 low #2: even an unexpected BaseException (e.g. MemoryError) inside the
    L2 writer thread resets `_L2_WORKER_STARTED` so subsequent writes automatically respawn."""
    clear_all_read_caches()
    engine = create_configured_engine(f"sqlite:///{tmp_path / 'l2_restart.db'}")
    Base.metadata.create_all(engine)
    SessionFactory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    try:
        with SessionFactory() as s:
            seed = _seed_corpus_with_snapshots(s, n_messages=10)

        real_exec = read_cache_mod._execute_l2_write_task
        injected = {"boom": True}

        def _flaky_exec(task):
            if injected["boom"]:
                injected["boom"] = False
                raise MemoryError("simulated fatal worker crash")
            return real_exec(task)

        monkeypatch.setattr(read_cache_mod, "_execute_l2_write_task", _flaky_exec)

        # First write triggers the fatal worker exit.
        with SessionFactory() as s:
            PortraitService(s).get_group_portrait(seed["corpus_id"])
        assert flush_pending_l2_writes(timeout=5.0)

        # Second write on a different endpoint MUST spawn a new healthy worker and persist L2!
        clear_all_read_caches()
        with SessionFactory() as s:
            PortraitService(s).list_participants_roster(seed["corpus_id"])
        assert flush_pending_l2_writes(timeout=5.0)

        with SessionFactory() as s:
            l2_namespaces = set(s.scalars(select(SnapshotReadCache.namespace)))
            assert "participants-roster-v4" in l2_namespaces
    finally:
        engine.dispose()


def test_single_flight_releases_db_connections_for_waiters_beyond_pool_limit(
    tmp_path: Path,
) -> None:
    """20 concurrent cold reads on an 8+8=16 pool file-SQLite DB finish with 0 pool deadlocks."""
    clear_all_read_caches()
    engine = create_configured_engine(f"sqlite:///{tmp_path / 'pool_burst.db'}")
    Base.metadata.create_all(engine)
    SessionFactory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    try:
        with SessionFactory() as s:
            seed = _seed_corpus_with_snapshots(s, n_messages=24)
            # Clear facts so the leader also exercises isolated backfill on a second connection.
            s.execute(SnapshotMessageFact.__table__.delete())
            s.commit()

        def _worker(_idx: int) -> int:
            with SessionFactory() as s:
                data = PortraitService(s).get_group_portrait(seed["corpus_id"])
                return int(data["coverage"]["total_messages"])

        with ThreadPoolExecutor(max_workers=20) as pool:
            results = list(pool.map(_worker, range(20)))
        assert results == [24] * 20
        assert flush_pending_l2_writes(timeout=5.0)
    finally:
        engine.dispose()


def test_atlas_historical_pair_claims_do_not_leak_future_snapshot(tmp_path: Path) -> None:
    """Publishing a pair interpretation on S2 MUST NOT leak into S1 pair list or S1 pair atlas."""
    clear_all_read_caches()
    engine = create_configured_engine(f"sqlite:///{tmp_path / 'atlas_iso.db'}")
    Base.metadata.create_all(engine)
    SessionFactory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    try:
        with SessionFactory() as s:
            seed = _seed_corpus_with_snapshots(s, n_messages=12, with_second_snapshot=True)
            a_id, b_id = sorted([seed["p1_id"], seed["p2_id"]])
            pair_key = f"{a_id}:{b_id}"

            inv = InvestigationService(s)
            ev = inv.create_evidence_set(
                seed["corpus_id"],
                snapshot_id=seed["s2_id"],
                title="S2 pair evidence",
                items=[
                    {
                        "message_id": seed["msg0_id"],
                        "revision_id": seed["rev0_id"],
                        "role": "support",
                    }
                ],
            )
            inv.create_interpretation(
                seed["corpus_id"],
                interpretation_key="pair-s2-only",
                snapshot_id=seed["s2_id"],
                evidence_set_id=ev["id"],
                lens="social",
                subject_type="pair",
                subject_id=pair_key,
                claim="Наблюдение только в S2",
                scope_statement="Только снимок S2",
                placements=[{"view_type": "pair", "subject_id": pair_key, "lens": "social"}],
            )
            s.commit()

        with SessionFactory() as s:
            atlas = AtlasService(s)
            pairs_s1 = atlas.list_pairs(seed["corpus_id"], snapshot_id=seed["s1_id"])
            pairs_s2 = atlas.list_pairs(seed["corpus_id"], snapshot_id=seed["s2_id"])
            row_s1 = next(p for p in pairs_s1["pairs"] if p["pair_key"] == pair_key)
            row_s2 = next(p for p in pairs_s2["pairs"] if p["pair_key"] == pair_key)
            assert row_s1["live_claim_count"] == 0
            assert row_s2["live_claim_count"] == 1

            detail_s1 = atlas.get_pair_atlas(
                seed["corpus_id"], a_id, b_id, snapshot_id=seed["s1_id"]
            )
            detail_s2 = atlas.get_pair_atlas(
                seed["corpus_id"], a_id, b_id, snapshot_id=seed["s2_id"]
            )
            assert len(detail_s1["live_claims"]["items"]) == 0
            assert detail_s1["live_claims"]["available_lenses"] == []
            assert detail_s1["live_claims"]["lens_counts"] == {}
            assert len(detail_s2["live_claims"]["items"]) == 1
            assert detail_s2["live_claims"]["available_lenses"] == ["social"]
            assert detail_s2["live_claims"]["lens_counts"] == {"social": 1}

            # Filtering by another lens preserves S2's scoped available_lenses/lens_counts while
            # keeping S1 completely empty.
            detail_s2_filtered = atlas.get_pair_atlas(
                seed["corpus_id"], a_id, b_id, snapshot_id=seed["s2_id"], lens="cultural"
            )
            assert detail_s2_filtered["live_claims"]["items"] == []
            assert detail_s2_filtered["live_claims"]["available_lenses"] == ["social"]
            assert detail_s2_filtered["live_claims"]["lens_counts"] == {"social": 1}
    finally:
        engine.dispose()


def test_participant_compare_supports_include_linked_accounts_and_censor_cache_sharing(
    tmp_path: Path,
) -> None:
    """Linked-account clusters work consistently in `/compare`, and varying censor windows
    shares 1 SNAPSHOT_CONTEXT_CACHE entry without duplicating full-snapshot RAM."""
    clear_all_read_caches()
    engine = create_configured_engine(f"sqlite:///{tmp_path / 'linked_cmp.db'}")
    Base.metadata.create_all(engine)
    SessionFactory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    try:
        with SessionFactory() as s:
            seed = _seed_corpus_with_snapshots(s, n_messages=24)
            ParticipantIdentityService(s).create_account_link(
                seed["corpus_id"],
                participant_a_id=seed["p1_id"],
                participant_b_id=seed["p3_id"],
                relation_kind="same_person_confirmed",
                reason="Verified secondary account",
                snapshot_id=seed["s1_id"],
            )
            s.commit()

        with SessionFactory() as s:
            portraits = PortraitService(s)
            single = portraits.compare_participant_slices(
                seed["corpus_id"],
                seed["p1_id"],
                dimension="purpose",
                include_linked_accounts=False,
            )
            cluster = portraits.compare_participant_slices(
                seed["corpus_id"],
                seed["p1_id"],
                dimension="purpose",
                include_linked_accounts=True,
            )
            single_total = (
                single["slice_a"]["eligible_messages"] + single["slice_b"]["eligible_messages"]
            )
            cluster_total = (
                cluster["slice_a"]["eligible_messages"] + cluster["slice_b"]["eligible_messages"]
            )
            assert cluster_total > single_total

            # Varying censor_window_hours across 5 values MUST reuse 1 SNAPSHOT_CONTEXT_CACHE slot.
            SNAPSHOT_CONTEXT_CACHE.clear()
            for hours in (6.0, 12.0, 24.0, 72.0, 168.0):
                portraits.get_group_portrait(seed["corpus_id"], censor_window_hours=hours)
            assert SNAPSHOT_CONTEXT_CACHE.misses == 1
            assert SNAPSHOT_CONTEXT_CACHE.hits >= 4
    finally:
        engine.dispose()


def test_facts_pack_binary_layout_etag_isolation_and_delete_corpus_cleanup(
    tmp_path: Path,
) -> None:
    """Verifies Phase 3 `HFP1` binary columnar pack layout, ETag/304, gzip, cross-corpus
    isolation, bootstrap ETag/304, messages(limit=200) facts path, and clean corpus deletion."""
    clear_all_read_caches()
    engine = create_configured_engine(f"sqlite:///{tmp_path / 'facts_pack.db'}")
    Base.metadata.create_all(engine)
    SessionFactory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    try:
        with SessionFactory() as s:
            seed_a = _seed_corpus_with_snapshots(s, name="Pack A", n_messages=20)
            seed_b = _seed_corpus_with_snapshots(s, name="Pack B", n_messages=8)

        client = _make_client(SessionFactory)
        try:
            # 1. Bootstrap ETag & 304
            b1 = client.get(f"/api/bootstrap?corpus_id={seed_a['corpus_id']}")
            assert b1.status_code == 200
            b_etag = b1.headers["etag"]
            b2 = client.get(
                f"/api/bootstrap?corpus_id={seed_a['corpus_id']}",
                headers={"If-None-Match": b_etag},
            )
            assert b2.status_code == 304

            # 2. Messages endpoint uses snapshot_message_facts + per-conv reply counts cleanly
            with SessionFactory() as s:
                msgs = WorkspaceService(s).messages(seed_a["corpus_id"], limit=10)
                assert len(msgs) == 10
                assert any(m.reply_count > 0 for m in msgs)

            # 3. Facts-pack endpoint returns aligned HFP1 binary payload + ETag + 304
            pack_url = f"/api/corpora/{seed_a['corpus_id']}/snapshots/{seed_a['s1_id']}/facts-pack"
            r_pack = client.get(pack_url, headers={"Accept-Encoding": "gzip"})
            assert r_pack.status_code == 200
            assert r_pack.headers.get("content-type") == "application/octet-stream"
            assert r_pack.headers.get("x-hetaira-facts-pack-version") == str(FACTS_PACK_VERSION)
            pack_etag = r_pack.headers["etag"]
            raw = r_pack.content
            if raw[:2] == b"\x1f\x8b":
                raw = gzip.decompress(raw)

            magic, version, n_msgs, n_edges, n_th, meta_len, _, _ = struct.unpack_from(
                "<4sIIIIIII", raw, 0
            )
            assert magic == FACTS_PACK_MAGIC
            assert version == FACTS_PACK_VERSION
            assert n_msgs == 20
            assert n_edges >= 9
            assert n_th == 0
            assert (32 + meta_len) % 8 == 0

            meta = json.loads(raw[32 : 32 + meta_len].decode("utf-8").strip())
            assert meta["corpus_id"] == seed_a["corpus_id"]
            assert meta["snapshot_id"] == seed_a["s1_id"]
            assert len(meta["participants"]) == 3

            # Verify flags contain both questions and confirmed replies
            flags_off = 32 + meta_len + n_msgs * (8 + 4 + 4 + 4)
            flags = raw[flags_off : flags_off + n_msgs]
            assert any(f & FLAG_IS_QUESTION for f in flags)
            assert any(f & FLAG_HAS_OTHER_RESOLVED_REPLY for f in flags)

            # 304 short-circuit
            r_304 = client.get(pack_url, headers={"If-None-Match": pack_etag})
            assert r_304.status_code == 304

            # Strict cross-corpus snapshot isolation: Corpus A cannot fetch Corpus B's snapshot!
            r_cross = client.get(
                f"/api/corpora/{seed_a['corpus_id']}/snapshots/{seed_b['s1_id']}/facts-pack"
            )
            assert r_cross.status_code == 404

            assert flush_pending_l2_writes(timeout=5.0)
        finally:
            app.dependency_overrides.clear()

        # 4. Deleting Corpus A cleans Corpus A's epochs/facts/L2 without bumping Corpus B!
        with SessionFactory() as s:
            epoch_b_before = read_corpus_epochs(s, seed_b["corpus_id"])
            assert epoch_b_before is not None
            CorpusSliceService(s).delete_corpus(seed_a["corpus_id"], confirm=True)

        with SessionFactory() as s:
            assert s.get(CorpusReadEpoch, seed_a["corpus_id"]) is None
            assert (
                s.scalar(
                    select(SnapshotMessageFact.message_id).where(
                        SnapshotMessageFact.snapshot_id == seed_a["s1_id"]
                    )
                )
                is None
            )
            assert (
                s.scalar(
                    select(SnapshotReadCache.cache_key).where(
                        SnapshotReadCache.corpus_id == seed_a["corpus_id"]
                    )
                )
                is None
            )
            epoch_b_after = read_corpus_epochs(s, seed_b["corpus_id"])
            assert epoch_b_after == epoch_b_before
    finally:
        engine.dispose()


def test_explicit_response_relation_uses_sqlite_partial_index_and_facts_pack_edges(
    tmp_path: Path,
) -> None:
    """Explicit ResponseRelation edges absent from reply_to_external_id are preserved in HFP1."""
    clear_all_read_caches()
    engine = create_configured_engine(f"sqlite:///{tmp_path / 'explicit_rr.db'}")
    Base.metadata.create_all(engine)
    SessionFactory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    try:
        with SessionFactory() as s:
            seed = _seed_corpus_with_snapshots(s, n_messages=6)
            mids = list(
                s.scalars(
                    select(Message.id)
                    .where(Message.conversation_id == seed["conv_id"])
                    .order_by(Message.sent_at.asc())
                )
            )
            # Add an explicit ResponseRelation between two non-replied messages.
            s.add(
                ResponseRelation(
                    snapshot_id=seed["s1_id"],
                    source_message_id=mids[4],
                    target_message_id=mids[0],
                    explicit=True,
                    scoring_method="manual_test",
                )
            )
            s.commit()

        client = _make_client(SessionFactory)
        try:
            r = client.get(
                f"/api/corpora/{seed['corpus_id']}/snapshots/{seed['s1_id']}/facts-pack"
            )
            assert r.status_code == 200
            raw = gzip.decompress(r.content) if r.content[:2] == b"\x1f\x8b" else r.content
            _, _, n_msgs, n_edges, _, meta_len, _, _ = struct.unpack_from("<4sIIIIIII", raw, 0)
            flags_pad = ((n_msgs + 3) // 4) * 4
            src_off = 32 + meta_len + n_msgs * 20 + flags_pad
            tgt_off = src_off + n_edges * 4
            srcs = struct.unpack_from(f"<{n_edges}I", raw, src_off)
            tgts = struct.unpack_from(f"<{n_edges}I", raw, tgt_off)
            assert (4, 0) in set(zip(srcs, tgts, strict=True))
        finally:
            app.dependency_overrides.clear()
    finally:
        engine.dispose()


def test_fresh_sqlite_engine_reads_immediately_while_external_writer_holds_lock(
    tmp_path: Path,
) -> None:
    """Fixes Claude R1 F4: opening a fresh SQLite engine while another connection/process holds
    `BEGIN IMMEDIATE` MUST NOT attempt a write lock (`PRAGMA optimize`) or fail with locked DB."""
    clear_all_read_caches()
    db_path = tmp_path / "wal_concurrent_read.db"
    seed_engine = create_configured_engine(f"sqlite:///{db_path}")
    Base.metadata.create_all(seed_engine)
    SeedSession = sessionmaker(bind=seed_engine, autoflush=False, expire_on_commit=False)
    try:
        with SeedSession() as s:
            seed = _seed_corpus_with_snapshots(s, n_messages=10)
    finally:
        seed_engine.dispose()

    writer = sqlite3.connect(str(db_path), isolation_level=None)
    fresh_engine = None
    try:
        writer.execute("BEGIN IMMEDIATE")
        writer.execute(
            "UPDATE corpora SET name = 'Busy Writer Active' WHERE id = ?",
            (seed["corpus_id"],),
        )

        t0 = time.monotonic()
        fresh_engine = create_configured_engine(f"sqlite:///{db_path}")
        FreshSession = sessionmaker(bind=fresh_engine, autoflush=False, expire_on_commit=False)
        with FreshSession() as s:
            count = s.query(Message).count()
            assert count == 10
        elapsed = time.monotonic() - t0
        assert elapsed < 1.5, f"Fresh SQLite reader stalled {elapsed:.2f}s under active writer"
    finally:
        writer.execute("ROLLBACK")
        writer.close()
        if fresh_engine is not None:
            fresh_engine.dispose()

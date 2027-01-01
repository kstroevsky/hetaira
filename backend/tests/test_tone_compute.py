from __future__ import annotations

import time
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, update
from sqlalchemy.orm import Session
from tone_archive import build_tone_archive

from prometheus_observatory.analysis_resources import PROFILES
from prometheus_observatory.capabilities import capability_inventory
from prometheus_observatory.models import (
    AnalysisRun,
    AnalyticalArtifact,
    CorpusSnapshot,
    Message,
    MessageRevision,
    SnapshotMessageRevision,
    new_id,
)
from prometheus_observatory.models_tone import SnapshotToneFact
from prometheus_observatory.read_cache import (
    TONE_READ_CACHE_NAMESPACES,
    tone_cached_json_spec,
    tone_read_cache_key_parts,
)
from prometheus_observatory.recalculation import RECALCULABLE_RUN_ORDER
from prometheus_observatory.replay import REPLAYABLE_RUN_TYPES
from prometheus_observatory.text import text_hash
from prometheus_observatory.tone.compute import (
    RULES_VERSION_TONE_FACTS,
    TONE_ARTIFACT_KINDS,
    TONE_FOUNDATION_RUN,
    TONE_RUN_TYPES,
    ComputeOwnershipError,
    ToneRunConflict,
    advance_watermark,
    build_tone_facts_incremental,
    cancel_llm_jobs,
    claim_llm_job,
    complete_llm_job,
    degradation_plan,
    detect_hardware_tier,
    enqueue_llm_job,
    fail_llm_job,
    get_watermark,
    hardware_budget,
    incremental_tone_delta,
    llm_queue_consumer,
    replay_tone_run,
    resume_llm_jobs,
    start_tone_run,
)
from prometheus_observatory.tone.cues import CODEBOOK_VERSION, CUE_VERSION
from prometheus_observatory.tone.tokens import SIGN_VERSION


def test_watermark_idempotent_advance_and_delta(db_session: Session) -> None:
    archive = build_tone_archive(db_session)
    first = advance_watermark(
        db_session,
        archive.corpus.id,
        archive.snapshot.id,
        "tone_facts",
        RULES_VERSION_TONE_FACTS,
        last_message_id=archive.messages["1"].id,
        last_sent_at=archive.messages["1"].resolved_timestamp,
        status="running",
        checkpoint={"step": 1},
        hardware_tier="cpu_only",
    )
    again = advance_watermark(
        db_session,
        archive.corpus.id,
        archive.snapshot.id,
        "tone_facts",
        RULES_VERSION_TONE_FACTS,
        last_message_id=archive.messages["1"].id,
        last_sent_at=archive.messages["1"].resolved_timestamp,
        status="running",
        checkpoint={"step": 1},
        hardware_tier="cpu_only",
    )
    assert again.id == first.id
    advanced = advance_watermark(
        db_session,
        archive.corpus.id,
        archive.snapshot.id,
        "tone_facts",
        RULES_VERSION_TONE_FACTS,
        last_message_id=archive.messages["10"].id,
        last_sent_at=archive.messages["10"].resolved_timestamp,
        status="done",
        checkpoint={"step": 10},
        hardware_tier="cpu_only",
    )
    assert advanced.id == first.id
    assert advanced.last_message_id == archive.messages["10"].id
    assert advanced.status == "done"
    loaded = get_watermark(
        db_session,
        archive.corpus.id,
        archive.snapshot.id,
        "tone_facts",
        RULES_VERSION_TONE_FACTS,
    )
    assert loaded is not None
    assert loaded.id == first.id


def test_incremental_tone_facts_reuse_unchanged_rows(db_session: Session) -> None:
    archive = build_tone_archive(db_session)
    first = build_tone_facts_incremental(
        db_session, archive.corpus.id, archive.snapshot.id, hardware_tier="cpu_only"
    )
    db_session.commit()
    assert first["status"] == "done"
    assert first["written"] == archive.snapshot.message_count
    delta = incremental_tone_delta(db_session, archive.corpus.id, archive.snapshot.id)
    assert delta["pending"] == []
    assert len(delta["unchanged"]) == archive.snapshot.message_count
    second = build_tone_facts_incremental(
        db_session, archive.corpus.id, archive.snapshot.id, hardware_tier="cpu_only"
    )
    assert second["written"] == 0
    assert second["reused"] == archive.snapshot.message_count
    assert second["status"] == "done"


def test_llm_job_queue_enqueue_claim_resume_retry_cancel(db_session: Session) -> None:
    archive = build_tone_archive(db_session)
    message = archive.messages["2"]
    revision = archive.revisions["2"]
    job = enqueue_llm_job(
        db_session,
        archive.corpus.id,
        archive.snapshot.id,
        "llm_tone",
        message.id,
        revision.id,
    )
    again = enqueue_llm_job(
        db_session,
        archive.corpus.id,
        archive.snapshot.id,
        "llm_tone",
        message.id,
        revision.id,
    )
    assert again.id == job.id
    assert job.status == "pending"
    claimed = claim_llm_job(
        db_session,
        archive.corpus.id,
        archive.snapshot.id,
        "llm_tone",
        force_llm=True,
        hardware_tier="cpu_only",
    )
    assert claimed is not None
    assert claimed.id == job.id
    assert claimed.status == "running"
    assert claimed.attempt == 1
    resumed = resume_llm_jobs(db_session, archive.corpus.id, archive.snapshot.id, "llm_tone")
    assert resumed == 1
    db_session.refresh(job)
    assert job.status == "pending"
    claimed = claim_llm_job(
        db_session,
        archive.corpus.id,
        archive.snapshot.id,
        "llm_tone",
        force_llm=True,
        hardware_tier="cpu_only",
    )
    assert claimed is not None
    failed = fail_llm_job(
        db_session,
        archive.corpus.id,
        archive.snapshot.id,
        claimed.id,
        error_code="timeout",
    )
    assert failed.status == "pending"
    claimed = claim_llm_job(
        db_session,
        archive.corpus.id,
        archive.snapshot.id,
        "llm_tone",
        force_llm=True,
        hardware_tier="cpu_only",
    )
    assert claimed is not None
    terminal = fail_llm_job(
        db_session,
        archive.corpus.id,
        archive.snapshot.id,
        claimed.id,
        error_code="timeout",
        retry_cap=3,
    )
    assert terminal.status == "failed"
    exhausted = claim_llm_job(
        db_session,
        archive.corpus.id,
        archive.snapshot.id,
        "llm_tone",
        force_llm=True,
        hardware_tier="cpu_only",
    )
    assert exhausted is None
    other = enqueue_llm_job(
        db_session,
        archive.corpus.id,
        archive.snapshot.id,
        "llm_profile",
        archive.messages["3"].id,
        archive.revisions["3"].id,
    )
    cancelled = cancel_llm_jobs(
        db_session, archive.corpus.id, archive.snapshot.id, "llm_profile"
    )
    assert cancelled == 1
    db_session.refresh(other)
    assert other.status == "skipped"
    assert other.error_code == "cancelled"
    done_job = enqueue_llm_job(
        db_session,
        archive.corpus.id,
        archive.snapshot.id,
        "llm_psych",
        archive.messages["4"].id,
        archive.revisions["4"].id,
    )
    claimed_done = claim_llm_job(
        db_session,
        archive.corpus.id,
        archive.snapshot.id,
        "llm_psych",
        force_llm=True,
        hardware_tier="apple_silicon_metal",
    )
    assert claimed_done is not None
    complete_llm_job(
        db_session,
        archive.corpus.id,
        archive.snapshot.id,
        done_job.id,
        checkpoint={"ok": True},
    )
    db_session.refresh(done_job)
    assert done_job.status == "done"
    with pytest.raises(ComputeOwnershipError):
        complete_llm_job(
            db_session,
            archive.corpus.id,
            "missing-snapshot",
            done_job.id,
            checkpoint={"ok": True},
        )


def test_cpu_only_keeps_t2_off_unless_forced(db_session: Session) -> None:
    archive = build_tone_archive(db_session)
    enqueue_llm_job(
        db_session,
        archive.corpus.id,
        archive.snapshot.id,
        "llm_tone",
        archive.messages["1"].id,
        archive.revisions["1"].id,
    )
    blocked = claim_llm_job(
        db_session,
        archive.corpus.id,
        archive.snapshot.id,
        "llm_tone",
        force_llm=False,
        hardware_tier="cpu_only",
    )
    assert blocked is None
    cpu = hardware_budget("cpu_only")
    metal = hardware_budget("apple_silicon_metal")
    assert cpu.t2_enabled_by_default is False
    assert cpu.n_gpu_layers == 0
    assert cpu.llm_workers == 1
    assert cpu.llm_item_timeout_seconds == 30
    assert metal.hardware_tier == "apple_silicon_metal"
    assert metal.t2_enabled_by_default is True
    detected = detect_hardware_tier(override="cpu_only")
    assert detected == "cpu_only"


def test_scale_degradation_keeps_previous_done_and_never_egresses() -> None:
    small = degradation_plan(20_000, llm_available=True)
    assert small["status"] == "done"
    assert small["keep_t0"] is True
    assert small["remote_egress"] is False
    mid = degradation_plan(1_000_000, llm_available=True)
    assert mid["status"] == "partial"
    assert mid["drop_llm"] is True
    hard = degradation_plan(2_000_000, llm_available=False)
    assert hard["status"] == "bounded"
    assert hard["keep_t0"] is True
    assert hard["order"][0] == "drop_llm"


def test_cross_corpus_watermark_and_queue_isolation(db_session: Session) -> None:
    first = build_tone_archive(db_session, chat_id="chat-a")
    second = build_tone_archive(db_session, name="Другой", chat_id="chat-b")
    advance_watermark(
        db_session,
        first.corpus.id,
        first.snapshot.id,
        "profile_facts",
        "profile-facts@0.1.0",
        last_message_id=first.messages["1"].id,
        last_sent_at=first.messages["1"].resolved_timestamp,
        status="done",
        hardware_tier="cpu_only",
    )
    with pytest.raises(ComputeOwnershipError):
        get_watermark(
            db_session,
            first.corpus.id,
            second.snapshot.id,
            "profile_facts",
            "profile-facts@0.1.0",
        )
    enqueue_llm_job(
        db_session,
        first.corpus.id,
        first.snapshot.id,
        "llm_tone",
        first.messages["1"].id,
        first.revisions["1"].id,
    )
    foreign = claim_llm_job(
        db_session,
        second.corpus.id,
        second.snapshot.id,
        "llm_tone",
        force_llm=True,
        hardware_tier="cpu_only",
    )
    assert foreign is None
    with pytest.raises(ComputeOwnershipError):
        enqueue_llm_job(
            db_session,
            first.corpus.id,
            first.snapshot.id,
            "llm_tone",
            second.messages["1"].id,
            second.revisions["1"].id,
        )


def test_tone_run_kinds_wired_into_profiles_cache_capabilities_replay(
    db_session: Session,
) -> None:
    for run_type in TONE_RUN_TYPES:
        assert run_type in PROFILES
        assert PROFILES[run_type].execution_class.value == "STREAMING"
        assert run_type in RECALCULABLE_RUN_ORDER
        assert run_type in REPLAYABLE_RUN_TYPES
    for kind in TONE_ARTIFACT_KINDS:
        assert kind in TONE_READ_CACHE_NAMESPACES
    parts = tone_read_cache_key_parts(
        corpus_id="c1",
        snapshot_id="s1",
        cue_version=CUE_VERSION,
        sign_version=SIGN_VERSION,
        codebook_version=CODEBOOK_VERSION,
        census_set_ids=("set-b", "set-a"),
        seed="seed-1",
        exclusion_epoch=4,
    )
    bumped = tone_read_cache_key_parts(
        corpus_id="c1",
        snapshot_id="s1",
        cue_version="tone-cues-ru@0.3.0",
        sign_version=SIGN_VERSION,
        codebook_version=CODEBOOK_VERSION,
        census_set_ids=("set-b", "set-a"),
        seed="seed-1",
        exclusion_epoch=4,
    )
    assert parts != bumped
    spec = tone_cached_json_spec(
        artifact_kind="tone-census",
        corpus_id="c1",
        snapshot_id="s1",
        cue_version=CUE_VERSION,
        sign_version=SIGN_VERSION,
        codebook_version=CODEBOOK_VERSION,
        producer=lambda: {"ok": True},
        census_set_ids=("set-a",),
        seed="seed-1",
        exclusion_epoch=4,
    )
    assert spec.l2_namespace == "tone-census-v1"
    assert spec.l2_corpus_id == "c1"
    inventory = capability_inventory()
    evidence = " ".join(
        item for record in inventory.children for item in record.implementation_evidence
    )
    tests = " ".join(item for record in inventory.children for item in record.tests)
    assert "tone/compute.py" in evidence
    assert "test_tone_compute.py" in tests
    archive = build_tone_archive(db_session)
    run = start_tone_run(
        db_session, archive.corpus.id, archive.snapshot.id, TONE_FOUNDATION_RUN
    )
    assert run.status == "completed"
    db_session.add(
        AnalysisRun(
            id=new_id(),
            snapshot_id=archive.snapshot.id,
            run_type="tone-census",
            status="running",
            progress=0,
            started_at=datetime.now(UTC),
            configuration={},
        )
    )
    db_session.flush()
    with pytest.raises(ToneRunConflict):
        start_tone_run(db_session, archive.corpus.id, archive.snapshot.id, "tone-census")


def test_llm_queue_consumer_records_local_handler_result(db_session: Session) -> None:
    archive = build_tone_archive(db_session)
    enqueue_llm_job(
        db_session,
        archive.corpus.id,
        archive.snapshot.id,
        "llm_cpie",
        archive.messages["8"].id,
        archive.revisions["8"].id,
    )
    counts = llm_queue_consumer(
        db_session,
        archive.corpus.id,
        archive.snapshot.id,
        "llm_cpie",
        lambda job: {"message_id": job.message_id, "local_only": True},
        force_llm=True,
        limit=5,
    )
    assert counts == {"done": 1, "failed": 0, "skipped": 0}


def _prefix_snapshot(session: Session, archive, extra_text: str) -> CorpusSnapshot:
    snapshot = CorpusSnapshot(
        corpus_id=archive.corpus.id,
        source_hash="c" * 64,
        parent_snapshot_id=archive.snapshot.id,
        manifest_hash="d" * 64,
        message_count=archive.snapshot.message_count + 1,
        label="tone-prefix",
    )
    session.add(snapshot)
    session.flush()
    for membership in session.scalars(
        select(SnapshotMessageRevision).where(
            SnapshotMessageRevision.snapshot_id == archive.snapshot.id
        )
    ):
        session.add(
            SnapshotMessageRevision(
                snapshot_id=snapshot.id,
                message_id=membership.message_id,
                revision_id=membership.revision_id,
            )
        )
    sent_at = datetime(2024, 3, 1, 12, 20, tzinfo=UTC)
    message = Message(
        id=new_id(),
        conversation_id=archive.conversation.id,
        external_id="11",
        sender_id=archive.participants["Вера"].id,
        sent_at=sent_at,
        source_local_timestamp=sent_at.strftime("%Y-%m-%dT%H:%M:%S"),
        resolved_timestamp=sent_at,
        reply_to_external_id="10",
        message_type="message",
        raw_metadata={},
    )
    revision = MessageRevision(
        message_id=message.id,
        text=extra_text,
        text_hash=text_hash(extra_text),
        language="ru",
    )
    session.add_all([message, revision])
    session.flush()
    session.add(
        SnapshotMessageRevision(
            snapshot_id=snapshot.id,
            message_id=message.id,
            revision_id=revision.id,
        )
    )
    session.commit()
    return snapshot


def test_prefix_superset_copies_unchanged_rows_and_recomputes_neighbors(
    db_session: Session,
) -> None:
    archive = build_tone_archive(db_session)
    first = build_tone_facts_incremental(
        db_session, archive.corpus.id, archive.snapshot.id, hardware_tier="cpu_only"
    )
    db_session.commit()
    assert first["status"] == "done"
    donor_facts = {
        row.message_id: row
        for row in db_session.scalars(
            select(SnapshotToneFact).where(
                SnapshotToneFact.corpus_id == archive.corpus.id,
                SnapshotToneFact.snapshot_id == archive.snapshot.id,
            )
        )
    }
    later = _prefix_snapshot(db_session, archive, "Да, стенд уже готов.")
    second = build_tone_facts_incremental(
        db_session, archive.corpus.id, later.id, hardware_tier="cpu_only"
    )
    db_session.commit()
    assert second["status"] == "done"
    assert second["donor_snapshot_id"] == archive.snapshot.id
    assert second["reused"] > 0
    assert second["written"] > 0
    assert second["written"] + second["reused"] == later.message_count
    copied = {
        row.message_id: row
        for row in db_session.scalars(
            select(SnapshotToneFact).where(
                SnapshotToneFact.corpus_id == archive.corpus.id,
                SnapshotToneFact.snapshot_id == later.id,
            )
        )
    }
    unchanged_id = archive.messages["1"].id
    neighbor_id = archive.messages["10"].id
    new_id_value = next(
        message_id for message_id in copied if message_id not in donor_facts
    )
    assert copied[unchanged_id].cue_class == donor_facts[unchanged_id].cue_class
    assert copied[unchanged_id].talk_id == donor_facts[unchanged_id].talk_id
    assert copied[unchanged_id].after_class == donor_facts[unchanged_id].after_class
    assert copied[neighbor_id].next_message_id == new_id_value
    assert donor_facts[neighbor_id].next_turn_missing is True
    assert copied[neighbor_id].next_turn_missing is False
    assert copied[new_id_value].revision_id is not None


def test_claim_llm_job_is_exclusive_until_lease_expires(db_session: Session) -> None:
    archive = build_tone_archive(db_session)
    enqueue_llm_job(
        db_session,
        archive.corpus.id,
        archive.snapshot.id,
        "llm_tone",
        archive.messages["2"].id,
        archive.revisions["2"].id,
    )
    first = claim_llm_job(
        db_session,
        archive.corpus.id,
        archive.snapshot.id,
        "llm_tone",
        force_llm=True,
        hardware_tier="cpu_only",
        lease_seconds=30,
    )
    assert first is not None
    second = claim_llm_job(
        db_session,
        archive.corpus.id,
        archive.snapshot.id,
        "llm_tone",
        force_llm=True,
        hardware_tier="cpu_only",
        lease_seconds=30,
    )
    assert second is None
    first.updated_at = datetime.now(UTC) - timedelta(seconds=31)
    db_session.flush()
    reclaimed = claim_llm_job(
        db_session,
        archive.corpus.id,
        archive.snapshot.id,
        "llm_tone",
        force_llm=True,
        hardware_tier="cpu_only",
        lease_seconds=30,
    )
    assert reclaimed is not None
    assert reclaimed.id == first.id


def test_llm_queue_consumer_times_out_slow_handler(db_session: Session) -> None:
    archive = build_tone_archive(db_session)
    job = enqueue_llm_job(
        db_session,
        archive.corpus.id,
        archive.snapshot.id,
        "llm_tone",
        archive.messages["3"].id,
        archive.revisions["3"].id,
    )

    def slow(_job: object) -> dict[str, bool]:
        time.sleep(0.2)
        return {"late": True}

    counts = llm_queue_consumer(
        db_session,
        archive.corpus.id,
        archive.snapshot.id,
        "llm_tone",
        slow,
        force_llm=True,
        limit=1,
        timeout_seconds=0.05,
        hardware_tier="cpu_only",
    )
    assert counts == {"done": 0, "failed": 1, "skipped": 0}
    db_session.refresh(job)
    assert job.error_code == "timeout"
    assert job.status == "pending"


def test_tone_artifact_run_persists_and_replay_recomputes(db_session: Session) -> None:
    archive = build_tone_archive(db_session)
    run = start_tone_run(
        db_session, archive.corpus.id, archive.snapshot.id, "tone-census", seed="census-1"
    )
    assert run.status == "completed"
    artifact = db_session.scalar(
        select(AnalyticalArtifact).where(AnalyticalArtifact.run_id == run.id)
    )
    assert artifact is not None
    assert artifact.artifact_type == "tone-census"
    assert artifact.payload["status"] == "done"
    assert artifact.payload["units"]
    replayed = replay_tone_run(db_session, run)
    assert replayed["recomputed"] is True
    assert replayed["payload"]["diagnostics"]["seed"] == "census-1"
    assert replayed["content_hash"] == artifact.content_hash
    phrases = start_tone_run(
        db_session, archive.corpus.id, archive.snapshot.id, "tone-phrases"
    )
    phrase_artifact = db_session.scalar(
        select(AnalyticalArtifact).where(AnalyticalArtifact.run_id == phrases.id)
    )
    assert phrase_artifact is not None
    assert "catchphrases" in phrase_artifact.payload
    missing = start_tone_run(
        db_session, archive.corpus.id, archive.snapshot.id, "tone-arcs"
    )
    missing_artifact = db_session.scalar(
        select(AnalyticalArtifact).where(AnalyticalArtifact.run_id == missing.id)
    )
    assert missing_artifact is not None
    assert missing_artifact.payload["status"] == "unavailable"


def test_sender_rewrite_invalidates_incremental_tone_facts(db_session: Session) -> None:
    archive = build_tone_archive(db_session)
    first = build_tone_facts_incremental(
        db_session, archive.corpus.id, archive.snapshot.id, hardware_tier="cpu_only"
    )
    db_session.commit()
    assert first["status"] == "done"
    db_session.execute(
        update(Message)
        .where(Message.id == archive.messages["1"].id)
        .values(sender_id=archive.participants["Борис"].id)
    )
    db_session.commit()
    db_session.expire_all()
    second = build_tone_facts_incremental(
        db_session, archive.corpus.id, archive.snapshot.id, hardware_tier="cpu_only"
    )
    db_session.commit()
    assert second["written"] > 0
    watermark = get_watermark(
        db_session,
        archive.corpus.id,
        archive.snapshot.id,
        "tone_facts",
        RULES_VERSION_TONE_FACTS,
    )
    assert watermark is not None
    assert watermark.checkpoint is not None
    assert watermark.checkpoint.get("sender_digest")


def test_prefix_copy_rebuilds_when_quietest_hour_changes(db_session: Session) -> None:
    archive = build_tone_archive(db_session)
    first = build_tone_facts_incremental(
        db_session, archive.corpus.id, archive.snapshot.id, hardware_tier="cpu_only"
    )
    db_session.commit()
    assert first["status"] == "done"
    later = CorpusSnapshot(
        corpus_id=archive.corpus.id,
        source_hash="e" * 64,
        parent_snapshot_id=archive.snapshot.id,
        manifest_hash="f" * 64,
        message_count=archive.snapshot.message_count + 1,
        label="tone-h0-shift",
    )
    db_session.add(later)
    db_session.flush()
    for membership in db_session.scalars(
        select(SnapshotMessageRevision).where(
            SnapshotMessageRevision.snapshot_id == archive.snapshot.id
        )
    ):
        db_session.add(
            SnapshotMessageRevision(
                snapshot_id=later.id,
                message_id=membership.message_id,
                revision_id=membership.revision_id,
            )
        )
    sent_at = datetime(2024, 3, 2, 0, 15, tzinfo=UTC)
    message = Message(
        id=new_id(),
        conversation_id=archive.conversation.id,
        external_id="11",
        sender_id=archive.participants["Вера"].id,
        sent_at=sent_at,
        source_local_timestamp=sent_at.strftime("%Y-%m-%dT%H:%M:%S"),
        resolved_timestamp=sent_at,
        reply_to_external_id="10",
        message_type="message",
        raw_metadata={},
    )
    revision = MessageRevision(
        message_id=message.id,
        text="Ночная проверка стенда.",
        text_hash=text_hash("Ночная проверка стенда."),
        language="ru",
    )
    db_session.add_all([message, revision])
    db_session.flush()
    db_session.add(
        SnapshotMessageRevision(
            snapshot_id=later.id,
            message_id=message.id,
            revision_id=revision.id,
        )
    )
    db_session.commit()
    second = build_tone_facts_incremental(
        db_session, archive.corpus.id, later.id, hardware_tier="cpu_only"
    )
    db_session.commit()
    assert second["status"] == "done"
    assert second["donor_snapshot_id"] is None
    assert second["reused"] == 0
    assert second["written"] == later.message_count


def test_start_tone_run_require_allowed_refuses_oversized_streaming_batch(
    db_session: Session,
) -> None:
    archive = build_tone_archive(db_session)
    run = start_tone_run(
        db_session, archive.corpus.id, archive.snapshot.id, TONE_FOUNDATION_RUN
    )
    preflight = run.configuration["resource_preflight"]
    assert preflight["execution_class"] == "STREAMING"
    assert preflight["allowed"] is True
    assert run.configuration["batch_size"] == PROFILES[TONE_FOUNDATION_RUN].bounded_state[
        "tone_batch_messages"
    ]

    with pytest.raises(ValueError, match="batch_size=2,001"):
        start_tone_run(
            db_session,
            archive.corpus.id,
            archive.snapshot.id,
            "tone-census",
            batch_size=2_001,
        )
    refused = db_session.scalar(
        select(AnalysisRun).where(
            AnalysisRun.snapshot_id == archive.snapshot.id,
            AnalysisRun.run_type == "tone-census",
        )
    )
    assert refused is None

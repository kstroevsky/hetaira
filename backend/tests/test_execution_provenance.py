from __future__ import annotations

from datetime import UTC, datetime

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from prometheus_observatory.execution_provenance import ExecutionProvenanceService
from prometheus_observatory.models import (
    AnalysisExecutionAttempt,
    AnalysisRun,
    Corpus,
    CorpusSnapshot,
    ExecutionEnvironmentManifest,
    new_id,
)


def make_snapshot(session: Session) -> CorpusSnapshot:
    corpus = Corpus(name="Execution provenance", privacy_policy="LOCAL_ONLY")
    session.add(corpus)
    session.flush()
    snapshot = CorpusSnapshot(
        id=new_id(),
        corpus_id=corpus.id,
        source_hash="a" * 64,
        parent_snapshot_id=None,
        manifest_hash="b" * 64,
        message_count=0,
        label="test",
    )
    session.add(snapshot)
    session.flush()
    return snapshot


def fake_environment(
    *,
    threads: int = 1,
    lock_hash: str | None = None,
    numpy_version: str = "2.3.0",
    blas: str = "test-blas",
) -> dict:
    missing = {}
    if lock_hash is None:
        missing["dependency_lock_hash"] = "no dependency lock file was found"
    return {
        "git_commit": "c" * 40,
        "uncommitted_changes_hash": None,
        "dependency_lock_hash": lock_hash,
        "dependency_inventory_hash": (
            "d" * 64 if numpy_version == "2.3.0" else "e" * 64
        ),
        "dependency_inventory": {"numpy": numpy_version, "scipy": "1.16.0"},
        "python_version": "3.13.1",
        "os": {"system": "TestOS", "release": "1", "version": "1"},
        "architecture": "arm64",
        "numeric_backend": {
            "packages": {"numpy": numpy_version, "scipy": "1.16.0"},
            "blas": blas,
        },
        "thread_configuration": {"environment": {"OMP_NUM_THREADS": str(threads)}},
        "hardware": {"cpu": "test-cpu", "machine": "arm64", "gpu": None},
        "model_runtime_versions": {},
        "missing_provenance": missing,
    }


def test_running_and_terminal_transitions_capture_one_execution_attempt(
    db_session: Session,
) -> None:
    snapshot = make_snapshot(db_session)
    run = AnalysisRun(
        id=new_id(),
        snapshot_id=snapshot.id,
        run_type="provenance-test",
        status="pending",
        progress=0,
        configuration={"fingerprint": "logical-identity"},
    )
    db_session.add(run)
    db_session.commit()
    assert db_session.scalar(
        select(AnalysisExecutionAttempt).where(AnalysisExecutionAttempt.run_id == run.id)
    ) is None

    run.status = "running"
    run.started_at = datetime.now(UTC)
    db_session.commit()
    attempt = db_session.scalar(
        select(AnalysisExecutionAttempt).where(AnalysisExecutionAttempt.run_id == run.id)
    )
    assert attempt is not None
    assert attempt.attempt_number == 1
    assert attempt.status == "running"

    run.status = "completed"
    run.progress = 1
    run.completed_at = datetime.now(UTC)
    db_session.commit()
    db_session.refresh(attempt)
    assert attempt.status == "completed"
    assert attempt.completed_at is not None
    assert run.configuration["fingerprint"] == "logical-identity"


def test_resume_creates_a_new_attempt_without_changing_logical_identity(
    db_session: Session,
) -> None:
    snapshot = make_snapshot(db_session)
    run = AnalysisRun(
        id=new_id(),
        snapshot_id=snapshot.id,
        run_type="resume-test",
        status="running",
        progress=0,
        started_at=datetime.now(UTC),
        configuration={"fingerprint": "same-logical-run"},
    )
    db_session.add(run)
    db_session.commit()
    run.status = "failed"
    db_session.commit()
    run.status = "running"
    db_session.commit()

    attempts = list(
        db_session.scalars(
            select(AnalysisExecutionAttempt)
            .where(AnalysisExecutionAttempt.run_id == run.id)
            .order_by(AnalysisExecutionAttempt.attempt_number)
        )
    )
    assert [attempt.attempt_number for attempt in attempts] == [1, 2]
    assert attempts[0].status == "failed"
    assert attempts[1].status == "running"
    assert attempts[1].started_at >= attempts[0].started_at
    assert run.configuration["fingerprint"] == "same-logical-run"


def test_changed_thread_environment_changes_provenance_not_run_identity(
    db_session: Session,
) -> None:
    snapshot = make_snapshot(db_session)
    run = AnalysisRun(
        id=new_id(),
        snapshot_id=snapshot.id,
        run_type="compatibility-test",
        status="pending",
        progress=0,
        configuration={"fingerprint": "fixed"},
    )
    db_session.add(run)
    db_session.flush()
    service = ExecutionProvenanceService(db_session)
    first = service.start_attempt(
        run, environment_override=fake_environment(threads=1)
    )
    second = service.start_attempt(
        run, environment_override=fake_environment(threads=4)
    )
    db_session.flush()
    first_manifest = db_session.get(
        ExecutionEnvironmentManifest, first.environment_manifest_id
    )
    second_manifest = db_session.get(
        ExecutionEnvironmentManifest, second.environment_manifest_id
    )

    assert first_manifest is not None and second_manifest is not None
    assert first_manifest.content_hash != second_manifest.content_hash
    assert first_manifest.dependency_lock_hash is None
    assert first_manifest.missing_provenance["dependency_lock_hash"]
    assert run.configuration["fingerprint"] == "fixed"
    assert first.environment_policy["logical_identity_includes_environment"] is False
    assert "predeclared_tolerance" in first.environment_policy["numerical_equivalence"]
    assert first.environment_policy["environment_compatibility"].startswith(
        "comparison_withheld"
    )


def test_dependency_and_numeric_backend_changes_are_distinct_execution_provenance(
    db_session: Session,
) -> None:
    snapshot = make_snapshot(db_session)
    run = AnalysisRun(
        id=new_id(),
        snapshot_id=snapshot.id,
        run_type="dependency-change-test",
        status="pending",
        progress=0,
        configuration={"fingerprint": "logical-inputs-stay-fixed"},
    )
    db_session.add(run)
    db_session.flush()
    service = ExecutionProvenanceService(db_session)
    first = service.start_attempt(
        run,
        environment_override=fake_environment(
            lock_hash="1" * 64, numpy_version="2.3.0", blas="accelerate"
        ),
    )
    second = service.start_attempt(
        run,
        environment_override=fake_environment(
            lock_hash="2" * 64, numpy_version="2.4.0", blas="openblas"
        ),
    )
    db_session.flush()
    first_manifest = db_session.get(
        ExecutionEnvironmentManifest, first.environment_manifest_id
    )
    second_manifest = db_session.get(
        ExecutionEnvironmentManifest, second.environment_manifest_id
    )

    assert first_manifest is not None and second_manifest is not None
    assert first_manifest.content_hash != second_manifest.content_hash
    assert first_manifest.dependency_lock_hash != second_manifest.dependency_lock_hash
    assert first_manifest.numeric_backend != second_manifest.numeric_backend
    assert run.configuration["fingerprint"] == "logical-inputs-stay-fixed"


def test_two_new_runs_share_one_pending_environment_manifest(
    db_session: Session,
) -> None:
    snapshot = make_snapshot(db_session)
    first = AnalysisRun(
        id=new_id(),
        snapshot_id=snapshot.id,
        run_type="parallel-a",
        status="running",
        progress=0,
        configuration={},
    )
    second = AnalysisRun(
        id=new_id(),
        snapshot_id=snapshot.id,
        run_type="parallel-b",
        status="running",
        progress=0,
        configuration={},
    )
    db_session.add_all([first, second])
    db_session.commit()

    attempts = list(
        db_session.scalars(
            select(AnalysisExecutionAttempt).where(
                AnalysisExecutionAttempt.run_id.in_([first.id, second.id])
            )
        )
    )
    assert len(attempts) == 2
    assert len({attempt.environment_manifest_id for attempt in attempts}) == 1


def test_environment_manifest_is_immutable(db_session: Session) -> None:
    service = ExecutionProvenanceService(db_session)
    manifest = service.capture_manifest(
        deterministic_expected=False,
        determinism_notes="test",
        environment_override=fake_environment(),
    )
    db_session.commit()
    manifest.architecture = "x86_64"

    with pytest.raises(ValueError, match="ExecutionEnvironmentManifest is immutable"):
        db_session.commit()
    db_session.rollback()

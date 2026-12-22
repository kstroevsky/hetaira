from __future__ import annotations

import os
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import MetaData, Table, create_engine, select

ROOT = Path(__file__).parents[2]
ALEMBIC_CONFIG = ROOT / "backend" / "alembic.ini"
PRE_RETRIEVAL_IDENTITY_REVISION = "a6b7c8d9e0f1"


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


def _seed_pre_identity_traces(database_url: str) -> None:
    engine = create_engine(database_url)
    metadata = MetaData()
    corpora = Table("corpora", metadata, autoload_with=engine)
    snapshots = Table("corpus_snapshots", metadata, autoload_with=engine)
    traces = Table("retrieval_traces", metadata, autoload_with=engine)
    created_at = datetime(2026, 9, 1, tzinfo=UTC)
    corpus_id = "migration-corpus"
    snapshot_id = "migration-snapshot"
    with engine.begin() as connection:
        connection.execute(
            corpora.insert().values(
                id=corpus_id,
                name="Migration fixture",
                language="ru",
                source_type="synthetic",
                privacy_policy="LOCAL_ONLY",
                is_validated_language=True,
                created_at=created_at,
            )
        )
        connection.execute(
            snapshots.insert().values(
                id=snapshot_id,
                corpus_id=corpus_id,
                source_hash="1" * 64,
                parent_snapshot_id=None,
                manifest_hash="2" * 64,
                message_count=0,
                label="migration-fixture",
                created_at=created_at,
            )
        )
        common = {
            "corpus_id": corpus_id,
            "snapshot_id": snapshot_id,
            "query": "fixture",
            "strategy": "lexical-v1",
            "language": "ru",
            "candidate_count": 0,
            "returned_count": 0,
            "coverage": 0.0,
            "result_refs": [],
            "created_at": created_at,
        }
        connection.execute(
            traces.insert(),
            [
                {"id": "legacy-trace", "filters": {}, **common},
                {
                    "id": "explicit-trace",
                    "filters": {"snapshot_id": snapshot_id},
                    **common,
                },
            ],
        )
    engine.dispose()


def _identity_rows(database_url: str) -> dict[str, dict]:
    engine = create_engine(database_url)
    metadata = MetaData()
    traces = Table("retrieval_traces", metadata, autoload_with=engine)
    with engine.connect() as connection:
        rows = connection.execute(
            select(
                traces.c.id,
                traces.c.snapshot_id,
                traces.c.snapshot_identity_status,
                traces.c.snapshot_identity_provenance,
            ).order_by(traces.c.id)
        ).mappings()
        result = {row["id"]: dict(row) for row in rows}
    engine.dispose()
    return result


def _assert_retrieval_identity_round_trip(database_url: str) -> None:
    _alembic(database_url, "upgrade", PRE_RETRIEVAL_IDENTITY_REVISION)
    _seed_pre_identity_traces(database_url)

    _alembic(database_url, "upgrade", "head")
    first = _identity_rows(database_url)
    assert first["legacy-trace"]["snapshot_identity_status"] == "UNKNOWN"
    assert first["legacy-trace"]["snapshot_identity_provenance"] == {
        "basis": "legacy_pre_snapshot_retrieval_trace",
        "reason": "historical_retrieval_did_not_record_snapshot_identity",
        "compatibility_snapshot_id": "migration-snapshot",
        "compatibility_snapshot_role": "legacy_migration_anchor_not_historical_identity",
    }
    assert first["explicit-trace"]["snapshot_identity_status"] == "EXPLICIT"
    assert first["explicit-trace"]["snapshot_identity_provenance"] == {
        "basis": "persisted_retrieval_filter_snapshot_id",
        "snapshot_id": "migration-snapshot",
        "backfill": "derived_from_existing_trace_filter",
    }

    _alembic(database_url, "downgrade", PRE_RETRIEVAL_IDENTITY_REVISION)
    _alembic(database_url, "upgrade", "head")
    assert _identity_rows(database_url) == first

    engine = create_engine(database_url)
    metadata = MetaData()
    candidates = Table("semantic_identity_candidates", metadata, autoload_with=engine)
    attempts = Table("analysis_execution_attempts", metadata, autoload_with=engine)
    candidate_state_length = getattr(candidates.c.candidate_state.type, "length", None)
    attempt_columns = set(attempts.c.keys())
    engine.dispose()
    assert candidate_state_length is not None and candidate_state_length >= len(
        "PROVISIONAL_SEMANTIC_NEIGHBORHOOD"
    )
    assert candidate_state_length == 48
    assert {
        "logical_specification_hash",
        "output_content_hash",
        "output_object_path",
        "replay_comparison",
    } <= attempt_columns


def test_retrieval_snapshot_identity_backfill_stays_honest_across_sqlite_replay(
    tmp_path: Path,
) -> None:
    _assert_retrieval_identity_round_trip(f"sqlite:///{tmp_path / 'migration.db'}")


def test_retrieval_snapshot_identity_backfill_stays_honest_across_postgres_replay() -> None:
    database_url = os.environ.get("HETAIRA_POSTGRES_MIGRATION_TEST_URL")
    if not database_url:
        pytest.skip("PostgreSQL migration test URL is not configured")
    _assert_retrieval_identity_round_trip(database_url)

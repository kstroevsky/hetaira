from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import resource
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

BENCHMARK_SCHEMA = "hetaira.analysis-scale-gate.v1"
DATASET_SCHEMA = "hetaira.analysis-scale-fixture.v1"
BENCHMARK_SEED = 20_260_927
DEFAULT_BATCH_SIZE = 2_000
DEFAULT_BURST_PERIOD = 1_000
DEFAULT_BURST_MESSAGES = 50
CORPUS_ID = "c00000000000000000000000000000000000"
CONVERSATION_ID = "v00000000000000000000000000000000000"
SNAPSHOT_ID = "s00000000000000000000000000000000000"
PARTICIPANT_IDS = tuple(f"p{index:035d}" for index in range(3))
TEXT_TEMPLATES = (
    "проверяем исходные данные",
    "сравниваем результаты",
    "уточняем решение",
    "проверяем выборку",
    "фиксируем результат",
)


def stable_id(prefix: str, index: int) -> str:
    value = f"{prefix}{index:035d}"
    if len(value) != 36:
        raise ValueError("stable benchmark ids must be 36 characters")
    return value


def canonical_hash(value: dict[str, Any]) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def database_schema_hash(metadata: Any) -> str:
    from sqlalchemy.dialects import sqlite
    from sqlalchemy.schema import CreateIndex, CreateTable

    dialect = sqlite.dialect()
    statements: list[str] = []
    for table in sorted(metadata.tables.values(), key=lambda item: item.name):
        statements.append(str(CreateTable(table).compile(dialect=dialect)))
        statements.extend(
            str(CreateIndex(index).compile(dialect=dialect))
            for index in sorted(table.indexes, key=lambda item: item.name or "")
        )
    return hashlib.sha256("\n".join(statements).encode()).hexdigest()


def dataset_spec(count: int) -> dict[str, Any]:
    return {
        "schema": DATASET_SCHEMA,
        "seed": BENCHMARK_SEED,
        "messages": count,
        "conversations": 1,
        "participants": len(PARTICIPANT_IDS),
        "timestamp_start": "2024-01-01T00:00:00+00:00",
        "timestamp_step_seconds": 1,
        "text_burst_period": DEFAULT_BURST_PERIOD,
        "text_burst_messages": DEFAULT_BURST_MESSAGES,
        "text_templates": list(TEXT_TEMPLATES),
        "reply_targets": "none",
        "purpose": (
            "resource-envelope fixture; sparse text limits output volume while recurring "
            "50-message bursts fill the conversation-graph candidate window"
        ),
    }


def _prepare_database(path: Path, count: int) -> dict[str, Any]:
    from sqlalchemy import func, insert, select, text
    from sqlalchemy.orm import sessionmaker

    from prometheus_observatory.database import Base, create_configured_engine
    from prometheus_observatory.models import (
        Conversation,
        Corpus,
        CorpusSnapshot,
        Message,
        MessageRevision,
        Participant,
        SnapshotMessageRevision,
    )

    spec = dataset_spec(count)
    manifest_hash = canonical_hash(spec)
    fixture_spec = {
        "dataset_spec": spec,
        "database_schema_hash": database_schema_hash(Base.metadata),
    }
    sidecar = path.with_suffix(".dataset.json")
    if path.exists() and sidecar.exists():
        existing = json.loads(sidecar.read_text(encoding="utf-8"))
        if (
            existing.get("fixture_spec") == fixture_spec
            and existing.get("manifest_hash") == manifest_hash
        ):
            return existing

    path.parent.mkdir(parents=True, exist_ok=True)
    path.unlink(missing_ok=True)
    sidecar.unlink(missing_ok=True)
    engine = create_configured_engine(f"sqlite:///{path}")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    created_at = datetime(2024, 1, 1, tzinfo=UTC)
    with factory() as session:
        session.execute(
            insert(Corpus),
            [
                {
                    "id": CORPUS_ID,
                    "name": f"Analysis scale fixture {count}",
                    "language": "ru",
                    "source_type": "synthetic",
                    "privacy_policy": "LOCAL_ONLY",
                    "is_validated_language": True,
                    "created_at": created_at,
                }
            ],
        )
        session.execute(
            insert(Conversation),
            [
                {
                    "id": CONVERSATION_ID,
                    "corpus_id": CORPUS_ID,
                    "platform": "synthetic",
                    "source_namespace": DATASET_SCHEMA,
                    "external_id": "scale-conversation",
                    "title": "Analysis scale conversation",
                    "goal": "informal_social",
                    "created_at": created_at,
                }
            ],
        )
        session.execute(
            insert(Participant),
            [
                {
                    "id": participant_id,
                    "corpus_id": CORPUS_ID,
                    "display_name": f"Участник {index + 1}",
                    "pseudonym": f"scale-{index + 1}",
                    "created_at": created_at,
                }
                for index, participant_id in enumerate(PARTICIPANT_IDS)
            ],
        )
        session.execute(
            insert(CorpusSnapshot),
            [
                {
                    "id": SNAPSHOT_ID,
                    "corpus_id": CORPUS_ID,
                    "source_hash": manifest_hash,
                    "parent_snapshot_id": None,
                    "manifest_hash": manifest_hash,
                    "message_count": count,
                    "label": "analysis-scale-gate",
                    "created_at": created_at,
                }
            ],
        )
        session.commit()

        text_hashes = {
            value: hashlib.sha256(value.encode()).hexdigest()
            for value in ("", *TEXT_TEMPLATES)
        }
        chunk_size = 10_000
        start_at = datetime(2024, 1, 1, tzinfo=UTC)
        for chunk_start in range(0, count, chunk_size):
            messages: list[dict[str, Any]] = []
            revisions: list[dict[str, Any]] = []
            memberships: list[dict[str, Any]] = []
            for index in range(chunk_start, min(count, chunk_start + chunk_size)):
                message_id = stable_id("m", index)
                revision_id = stable_id("r", index)
                timestamp = start_at + timedelta(seconds=index)
                in_burst = index % DEFAULT_BURST_PERIOD < DEFAULT_BURST_MESSAGES
                message_text = TEXT_TEMPLATES[index % len(TEXT_TEMPLATES)] if in_burst else ""
                messages.append(
                    {
                        "id": message_id,
                        "conversation_id": CONVERSATION_ID,
                        "external_id": str(index + 1),
                        "sender_id": PARTICIPANT_IDS[index % len(PARTICIPANT_IDS)],
                        "sent_at": timestamp,
                        "source_local_timestamp": str(index),
                        "source_timezone_assumption": "UTC synthetic",
                        "resolved_timestamp": timestamp,
                        "resolution_confidence": 1.0,
                        "reply_to_external_id": None,
                        "message_type": "message",
                        "source_tombstone": False,
                        "raw_metadata": {},
                        "created_at": created_at,
                    }
                )
                revisions.append(
                    {
                        "id": revision_id,
                        "message_id": message_id,
                        "revision_number": 1,
                        "text": message_text,
                        "text_hash": text_hashes[message_text],
                        "language": "ru",
                        "edited_at": None,
                        "revision_kind": "original",
                        "created_at": created_at,
                    }
                )
                memberships.append(
                    {
                        "id": stable_id("s", index + 1),
                        "snapshot_id": SNAPSHOT_ID,
                        "message_id": message_id,
                        "revision_id": revision_id,
                        "created_at": created_at,
                    }
                )
            session.execute(insert(Message), messages)
            session.execute(insert(MessageRevision), revisions)
            session.execute(insert(SnapshotMessageRevision), memberships)
            session.commit()

        observed = session.scalar(
            select(func.count())
            .select_from(SnapshotMessageRevision)
            .where(SnapshotMessageRevision.snapshot_id == SNAPSHOT_ID)
        )
        if observed != count:
            raise AssertionError(f"fixture membership count mismatch: {observed} != {count}")
        if session.execute(text("PRAGMA foreign_key_check")).first() is not None:
            raise AssertionError("synthetic fixture failed SQLite foreign-key validation")
        session.execute(text("PRAGMA optimize"))
        session.commit()
    engine.dispose()

    report = {
        "dataset_spec": spec,
        "fixture_spec": fixture_spec,
        "corpus_id": CORPUS_ID,
        "snapshot_id": SNAPSHOT_ID,
        "manifest_hash": manifest_hash,
        "database_bytes": path.stat().st_size,
    }
    sidecar.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


@dataclass
class StatementCounts:
    select: int = 0
    insert: int = 0
    update: int = 0
    delete: int = 0
    other: int = 0

    def observe(self, statement: str) -> None:
        head = statement.lstrip().split(None, 1)[0].upper() if statement.strip() else ""
        if head == "SELECT":
            self.select += 1
        elif head == "INSERT":
            self.insert += 1
        elif head == "UPDATE":
            self.update += 1
        elif head == "DELETE":
            self.delete += 1
        else:
            self.other += 1

    def payload(self) -> dict[str, int]:
        return {
            "select_statements": self.select,
            "insert_statements": self.insert,
            "update_statements": self.update,
            "delete_statements": self.delete,
            "other_statements": self.other,
        }


def _process_max_rss_bytes() -> int:
    raw = int(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
    return raw if platform.system() == "Darwin" else raw * 1024


def _sqlite_used_bytes(session: Any) -> int:
    from sqlalchemy import text

    page_count = int(session.execute(text("PRAGMA page_count")).scalar_one())
    free_pages = int(session.execute(text("PRAGMA freelist_count")).scalar_one())
    page_size = int(session.execute(text("PRAGMA page_size")).scalar_one())
    return (page_count - free_pages) * page_size


def _directory_file_bytes(root: Path) -> int:
    if not root.exists():
        return 0
    return sum(path.stat().st_size for path in root.rglob("*") if path.is_file())


def _output_counts(session: Any, run_id: str) -> dict[str, int]:
    from sqlalchemy import func, select

    from prometheus_observatory.models import (
        Annotation,
        DerivationEdge,
        DiscourseRelation,
        FeatureSetManifest,
        MessageFeature,
        ResponseRelation,
    )

    models = {
        "annotations": Annotation,
        "response_relations": ResponseRelation,
        "discourse_relations": DiscourseRelation,
        "derivation_edges": DerivationEdge,
        "message_features": MessageFeature,
        "feature_set_manifests": FeatureSetManifest,
    }
    return {
        name: int(
            session.scalar(select(func.count()).select_from(model).where(model.run_id == run_id))
            or 0
        )
        for name, model in models.items()
    }


def _environment_summary(environment: dict[str, Any]) -> dict[str, Any]:
    keys = (
        "content_hash",
        "git_commit",
        "uncommitted_changes_hash",
        "dependency_lock_hash",
        "dependency_inventory_hash",
        "python_version",
        "os",
        "architecture",
        "numeric_backend",
        "thread_configuration",
        "hardware",
        "model_runtime_versions",
        "deterministic_expected",
        "determinism_notes",
        "missing_provenance",
    )
    return {key: environment.get(key) for key in keys}


def _streaming_violations(
    preflight: dict[str, Any], *, rss_bytes: int, elapsed_seconds: float, result_bytes: int
) -> list[str]:
    if preflight.get("execution_class") != "STREAMING":
        return [f"advertised class is {preflight.get('execution_class')}, expected STREAMING"]
    caps = preflight["configured_resource_caps"]
    checks = (
        (rss_bytes, int(caps["max_rss_mib"]) * 1024 * 1024, "process RSS bytes"),
        (elapsed_seconds, float(caps["max_elapsed_seconds"]), "elapsed seconds"),
        (result_bytes, int(caps["max_result_bytes"]), "result bytes"),
    )
    return [
        f"{name} {actual} exceeds cap {limit}"
        for actual, limit, name in checks
        if actual > limit
    ]


def _run_worker(
    *,
    database: Path,
    analysis: str,
    count: int,
    batch_size: int,
    interrupt_after: int,
) -> dict[str, Any]:
    object_root = database.with_suffix(".objects")
    os.environ["PROMETHEUS_DATABASE_URL"] = f"sqlite:///{database}"
    os.environ["PROMETHEUS_OBJECT_STORE"] = str(object_root)
    os.environ["PROMETHEUS_SEED_DEMO"] = "false"
    os.environ["PROMETHEUS_LINGUISTIC_ANALYSIS_BATCH_SIZE"] = str(batch_size)
    os.environ["PROMETHEUS_CONVERSATION_GRAPH_BATCH_SIZE"] = str(batch_size)

    from sqlalchemy import event, func, select
    from sqlalchemy.orm import sessionmaker

    from prometheus_observatory.config import get_settings
    from prometheus_observatory.conversation_graph import ConversationGraphService
    from prometheus_observatory.database import create_configured_engine
    from prometheus_observatory.execution_provenance import ExecutionProvenanceService
    from prometheus_observatory.linguistic_analysis import LinguisticAnalysisService
    from prometheus_observatory.models import AnalysisTask, CorpusSnapshot

    get_settings.cache_clear()
    engine = create_configured_engine(f"sqlite:///{database}")
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    statements = StatementCounts()

    def observe_statement(
        _connection: Any,
        _cursor: Any,
        statement: str,
        _parameters: Any,
        _context: Any,
        _executemany: bool,
    ) -> None:
        statements.observe(statement)

    with factory() as session:
        snapshot = session.get(CorpusSnapshot, SNAPSHOT_ID)
        if snapshot is None or snapshot.message_count != count:
            raise AssertionError("worker database does not match requested frozen dataset")
        before_bytes = _sqlite_used_bytes(session)
        event.listen(engine, "before_cursor_execute", observe_statement)
        started = time.monotonic()
        if analysis == "linguistic-analysis":
            service: Any = LinguisticAnalysisService(session)
            run = service.create(CORPUS_ID, include_local_parser=False, execute=False)
            checkpoint_task = "morphosyntax"
        elif analysis == "conversation-graph":
            service = ConversationGraphService(session)
            run = service.create(CORPUS_ID, include_encoder=False, execute=False)
            checkpoint_task = "candidate_generation"
        else:
            raise ValueError(f"unsupported analysis: {analysis}")

        original_is_cancelled = service._is_cancelled
        interruption: dict[str, Any] = {"triggered": False, "processed": None}

        def cancel_at_checkpoint(run_id: str) -> bool:
            if original_is_cancelled(run_id):
                return True
            task = service._tasks(run_id)[checkpoint_task]
            processed = int((task.checkpoint or {}).get("scan", {}).get("processed", 0))
            if not interruption["triggered"] and processed >= interrupt_after:
                service.cancel(run_id)
                interruption["triggered"] = True
                interruption["processed"] = processed
                return True
            return False

        service._is_cancelled = cancel_at_checkpoint
        partial = service.execute(run.id)
        if partial.status != "cancelled" or not interruption["triggered"]:
            raise AssertionError("analysis scale gate did not exercise durable cancellation")
        service._is_cancelled = original_is_cancelled
        completed = service.resume(run.id)
        elapsed = time.monotonic() - started
        event.remove(engine, "before_cursor_execute", observe_statement)

        if completed.status != "completed":
            raise AssertionError(f"analysis did not complete after resume: {completed.status}")
        task = session.scalar(
            select(AnalysisTask).where(
                AnalysisTask.run_id == completed.id,
                AnalysisTask.task_key == checkpoint_task,
            )
        )
        if task is None:
            raise AssertionError("checkpoint task disappeared")
        processed = int((task.checkpoint or {}).get("scan", {}).get("processed", 0))
        if processed != count:
            raise AssertionError(f"final checkpoint processed {processed} rows, expected {count}")

        output_counts = _output_counts(session, completed.id)
        result_rows = sum(output_counts.values())
        task_rows = int(
            session.scalar(
                select(func.count())
                .select_from(AnalysisTask)
                .where(AnalysisTask.run_id == completed.id)
            )
            or 0
        )
        provenance_service = ExecutionProvenanceService(session)
        attempts = provenance_service.attempts(completed.id)
        after_bytes = _sqlite_used_bytes(session)
        preflight = completed.configuration["resource_preflight"]

    engine.dispose()
    rss_bytes = _process_max_rss_bytes()
    database_result_bytes = max(0, after_bytes - before_bytes)
    object_result_bytes = _directory_file_bytes(object_root)
    result_bytes = database_result_bytes + object_result_bytes
    violations = _streaming_violations(
        preflight,
        rss_bytes=rss_bytes,
        elapsed_seconds=elapsed,
        result_bytes=result_bytes,
    )
    return {
        "analysis": analysis,
        "analysis_version": completed.configuration["analysis_version"],
        "run_id": completed.id,
        "status": completed.status,
        "passed": not violations,
        "violations": violations,
        "preflight": preflight,
        "durability": {
            "cancelled_after_processed": interruption["processed"],
            "resumed_to_processed": processed,
            "execution_attempts": len(attempts),
            "attempt_statuses": [attempt["status"] for attempt in attempts],
        },
        "metrics": {
            "elapsed_seconds": round(elapsed, 3),
            "messages_per_second": round(count / elapsed, 2),
            "process_max_rss_bytes": rss_bytes,
            "process_max_rss_mib": round(rss_bytes / 1024 / 1024, 3),
            "database_activity": {
                **statements.payload(),
                "snapshot_rows_processed": processed,
                "row_accounting_basis": (
                    "exact durable scan checkpoint plus SQL statement counts; "
                    "metadata SELECT result rows are not materialized solely for instrumentation"
                ),
            },
            "output_rows": output_counts,
            "output_rows_total": result_rows,
            "analysis_task_rows": task_rows,
            "result_bytes": result_bytes,
            "database_result_bytes": database_result_bytes,
            "object_store_result_bytes": object_result_bytes,
            "result_size_basis": (
                "SQLite used-page growth plus content-addressed object bytes produced by the worker"
            ),
        },
        "execution_environment": _environment_summary(attempts[-1]["environment"]),
        "benchmark_seed": BENCHMARK_SEED,
    }


def _worker_main(arguments: list[str]) -> int:
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--analysis", required=True)
    parser.add_argument("--count", type=int, required=True)
    parser.add_argument("--batch-size", type=int, required=True)
    parser.add_argument("--interrupt-after", type=int, required=True)
    args = parser.parse_args(arguments)
    report = _run_worker(
        database=args.database,
        analysis=args.analysis,
        count=args.count,
        batch_size=args.batch_size,
        interrupt_after=args.interrupt_after,
    )
    print(json.dumps(report, ensure_ascii=False))
    return 0 if report["passed"] else 2


def _run_child(
    *,
    database: Path,
    analysis: str,
    count: int,
    batch_size: int,
    interrupt_after: int,
) -> dict[str, Any]:
    command = [
        sys.executable,
        str(Path(__file__).resolve()),
        "_worker",
        "--database",
        str(database),
        "--analysis",
        analysis,
        "--count",
        str(count),
        "--batch-size",
        str(batch_size),
        "--interrupt-after",
        str(interrupt_after),
    ]
    completed = subprocess.run(command, capture_output=True, text=True, check=False)
    if not completed.stdout.strip():
        raise RuntimeError(
            f"{analysis} worker produced no report (exit {completed.returncode}): "
            f"{completed.stderr.strip()}"
        )
    report = json.loads(completed.stdout.strip().splitlines()[-1])
    if completed.returncode not in {0, 2}:
        raise RuntimeError(
            f"{analysis} worker failed (exit {completed.returncode}): {completed.stderr.strip()}"
        )
    return report


def main(arguments: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run production analysis services against a frozen synthetic scale fixture"
    )
    parser.add_argument("--count", type=int, default=1_000_000)
    parser.add_argument(
        "--analysis",
        action="append",
        choices=("linguistic-analysis", "conversation-graph"),
        dest="analyses",
    )
    parser.add_argument("--batch-size", type=int, default=DEFAULT_BATCH_SIZE)
    parser.add_argument("--interrupt-after", type=int)
    parser.add_argument(
        "--workdir",
        type=Path,
        default=Path("/tmp/hetaira-analysis-scale-gate"),
    )
    parser.add_argument("--output", type=Path)
    parser.add_argument("--keep-worker-databases", action="store_true")
    args = parser.parse_args(arguments)
    if args.count < 1:
        parser.error("--count must be positive")
    if not 10 <= args.batch_size <= 2_000:
        parser.error("--batch-size must be between 10 and the default STREAMING cap of 2000")
    analyses = args.analyses or ["linguistic-analysis", "conversation-graph"]
    interrupt_after = args.interrupt_after or max(args.batch_size, args.count // 3)
    if not 1 <= interrupt_after < args.count:
        parser.error("--interrupt-after must be between 1 and count - 1")

    args.workdir.mkdir(parents=True, exist_ok=True)
    base_database = args.workdir / f"analysis-scale-{args.count}-base.db"
    dataset = _prepare_database(base_database, args.count)
    reports: list[dict[str, Any]] = []
    for analysis in analyses:
        worker_database = args.workdir / f"analysis-scale-{args.count}-{analysis}.db"
        worker_database.unlink(missing_ok=True)
        shutil.copy2(base_database, worker_database)
        try:
            reports.append(
                _run_child(
                    database=worker_database,
                    analysis=analysis,
                    count=args.count,
                    batch_size=args.batch_size,
                    interrupt_after=interrupt_after,
                )
            )
        finally:
            if not args.keep_worker_databases:
                worker_database.unlink(missing_ok=True)
                shutil.rmtree(worker_database.with_suffix(".objects"), ignore_errors=True)

    result = {
        "schema": BENCHMARK_SCHEMA,
        "dataset": dataset,
        "benchmark_configuration": {
            "batch_size": args.batch_size,
            "interrupt_after": interrupt_after,
            "analyses": analyses,
            "seed": BENCHMARK_SEED,
        },
        "runs": reports,
        "passed": all(report["passed"] for report in reports),
    }
    rendered = json.dumps(result, ensure_ascii=False, indent=2)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered + "\n", encoding="utf-8")
    print(rendered)
    return 0 if result["passed"] else 2


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "_worker":
        raise SystemExit(_worker_main(sys.argv[2:]))
    raise SystemExit(main())

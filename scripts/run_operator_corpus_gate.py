from __future__ import annotations

import argparse
import json
import platform
import resource
import time
from pathlib import Path
from typing import Any

GATE_SCHEMA = "hetaira.operator-corpus-gate.v1"
SUPPORTED_ANALYSES = ("linguistic-analysis", "conversation-graph")


def _process_max_rss_bytes() -> int:
    raw = int(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
    return raw if platform.system() == "Darwin" else raw * 1024


def _resource_violations(
    preflight: dict[str, Any], *, elapsed_seconds: float, max_rss_bytes: int
) -> list[str]:
    caps = preflight.get("configured_resource_caps", {})
    violations: list[str] = []
    rss_limit_mib = caps.get("max_rss_mib")
    if isinstance(rss_limit_mib, int) and max_rss_bytes > rss_limit_mib * 1024 * 1024:
        violations.append(
            f"process RSS bytes {max_rss_bytes} exceeds cap {rss_limit_mib * 1024 * 1024}"
        )
    elapsed_limit = caps.get("max_elapsed_seconds")
    if isinstance(elapsed_limit, int) and elapsed_seconds > elapsed_limit:
        violations.append(
            f"elapsed seconds {elapsed_seconds:.3f} exceeds cap {elapsed_limit}"
        )
    return violations


def _execution_summary(execution: dict[str, Any] | None) -> dict[str, Any] | None:
    if execution is None:
        return None
    environment = execution.get("environment")
    if not isinstance(environment, dict):
        return None
    return {
        "attempt_id": execution.get("attempt_id"),
        "attempt_number": execution.get("attempt_number"),
        "status": execution.get("status"),
        "environment_policy": execution.get("environment_policy"),
        "environment": environment,
    }


def run_gate(
    corpus_id: str,
    analyses: list[str],
    *,
    include_local_model: bool,
    require_new_execution: bool,
) -> dict[str, Any]:
    from prometheus_observatory.conversation_graph import ConversationGraphService
    from prometheus_observatory.database import (
        SessionLocal,
        assert_postgres_migration_current,
        engine,
    )
    from prometheus_observatory.execution_provenance import ExecutionProvenanceService
    from prometheus_observatory.linguistic_analysis import LinguisticAnalysisService
    from prometheus_observatory.models import AnalysisRun, Corpus, CorpusSnapshot
    from sqlalchemy import select

    assert_postgres_migration_current(engine)
    with SessionLocal() as session:
        corpus = session.get(Corpus, corpus_id)
        if corpus is None:
            raise LookupError("corpus not found")
        latest_snapshot = session.scalar(
            select(CorpusSnapshot)
            .where(CorpusSnapshot.corpus_id == corpus_id)
            .order_by(CorpusSnapshot.created_at.desc(), CorpusSnapshot.id.desc())
        )
        if latest_snapshot is None:
            raise LookupError("corpus has no snapshot")

        existing_ids = set(
            session.scalars(
                select(AnalysisRun.id).where(AnalysisRun.snapshot_id == latest_snapshot.id)
            )
        )
        reports: list[dict[str, Any]] = []
        for analysis in analyses:
            started = time.monotonic()
            if analysis == "linguistic-analysis":
                run = LinguisticAnalysisService(session).create(
                    corpus_id,
                    include_local_parser=include_local_model,
                )
            elif analysis == "conversation-graph":
                run = ConversationGraphService(session).create(
                    corpus_id,
                    include_encoder=include_local_model,
                )
            else:
                raise ValueError(f"unsupported analysis: {analysis}")
            elapsed = time.monotonic() - started
            if run.snapshot_id != latest_snapshot.id:
                raise RuntimeError("analysis did not bind the latest corpus snapshot")
            if run.status != "completed":
                raise RuntimeError(f"{analysis} did not complete: {run.status}")

            execution = ExecutionProvenanceService(session).producing_execution(run.id)
            execution_summary = _execution_summary(execution)
            preflight = run.configuration.get("resource_preflight")
            if not isinstance(preflight, dict):
                raise TypeError(f"{analysis} run lacks resource preflight")
            max_rss_bytes = _process_max_rss_bytes()
            violations = _resource_violations(
                preflight,
                elapsed_seconds=elapsed,
                max_rss_bytes=max_rss_bytes,
            )
            is_new = run.id not in existing_ids
            reports.append(
                {
                    "analysis": analysis,
                    "analysis_run_id": run.id,
                    "analysis_version": run.configuration.get("analysis_version"),
                    "status": run.status,
                    "execution_origin": (
                        "new_execution" if is_new else "reused_existing_logical_run"
                    ),
                    "include_local_model": include_local_model,
                    "resource_preflight": preflight,
                    "observed_resources": {
                        "elapsed_seconds": round(elapsed, 3),
                        "process_max_rss_bytes": max_rss_bytes,
                        "portable_result_bytes": {
                            "status": "unavailable",
                            "reason": (
                                "cross-database persisted-result byte accounting is not defined "
                                "for operator corpus gates"
                            ),
                        },
                    },
                    "resource_violations": violations,
                    "execution": execution_summary,
                    "passed": (
                        not violations
                        and execution_summary is not None
                        and execution_summary.get("status") == "completed"
                        and (is_new or not require_new_execution)
                    ),
                    "failure_reasons": [
                        *violations,
                        *(
                            ["execution provenance is unavailable"]
                            if execution_summary is None
                            else []
                        ),
                        *(
                            ["gate required a new execution but the logical run was reused"]
                            if require_new_execution and not is_new
                            else []
                        ),
                    ],
                }
            )

        return {
            "schema": GATE_SCHEMA,
            "corpus": {
                "id": corpus.id,
                "source_type": corpus.source_type,
                "privacy_policy": corpus.privacy_policy,
            },
            "snapshot": {
                "id": latest_snapshot.id,
                "manifest_hash": latest_snapshot.manifest_hash,
                "message_count": latest_snapshot.message_count,
            },
            "configuration": {
                "analyses": analyses,
                "include_local_model": include_local_model,
                "require_new_execution": require_new_execution,
                "data_source": "already_provisioned_database_only",
                "model_provisioning": "operator_managed_loopback_only",
            },
            "reports": reports,
            "passed": all(item["passed"] for item in reports),
            "claim_scope": (
                "execution/reliability gate only; does not establish scientific validity, "
                "generalization, or promotion"
            ),
        }


def main(arguments: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Run explicit full-corpus/local-model reliability checks against an already "
            "provisioned database"
        )
    )
    parser.add_argument("--corpus-id", required=True)
    parser.add_argument(
        "--analysis",
        action="append",
        choices=SUPPORTED_ANALYSES,
        dest="analyses",
    )
    parser.add_argument("--include-local-model", action="store_true")
    parser.add_argument("--require-new-execution", action="store_true")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(arguments)
    analyses = list(dict.fromkeys(args.analyses or SUPPORTED_ANALYSES))

    result = run_gate(
        args.corpus_id,
        analyses,
        include_local_model=args.include_local_model,
        require_new_execution=args.require_new_execution,
    )
    rendered = json.dumps(result, ensure_ascii=False, indent=2, default=str)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered + "\n", encoding="utf-8")
    print(rendered)
    return 0 if result["passed"] else 2


if __name__ == "__main__":
    raise SystemExit(main())

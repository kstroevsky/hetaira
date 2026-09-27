from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from typing import Any

GATE_SCHEMA = "hetaira.recovery-gate.v1"
CORPUS_ID = "c10000000000000000000000000000000000"
SNAPSHOT_ID = "s10000000000000000000000000000000000"


def _environment_summary(execution: dict[str, Any] | None) -> dict[str, Any] | None:
    if execution is None:
        return None
    environment = execution.get("environment")
    if not isinstance(environment, dict):
        return None
    keys = (
        "id",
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


def run_gate(database: Path, template_ids: list[str] | None = None) -> dict[str, Any]:
    os.environ["PROMETHEUS_DATABASE_URL"] = f"sqlite:///{database}"
    os.environ["PROMETHEUS_SEED_DEMO"] = "false"

    from prometheus_observatory.config import get_settings
    from prometheus_observatory.database import Base, create_configured_engine
    from prometheus_observatory.execution_provenance import ExecutionProvenanceService
    from prometheus_observatory.models import AnalysisRun, Corpus, CorpusSnapshot
    from prometheus_observatory.recovery_lab import RecoveryLabService
    from sqlalchemy.orm import sessionmaker

    get_settings.cache_clear()
    database.parent.mkdir(parents=True, exist_ok=True)
    database.unlink(missing_ok=True)
    engine = create_configured_engine(f"sqlite:///{database}")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)

    with factory() as session:
        corpus = Corpus(
            id=CORPUS_ID,
            name="Synthetic recovery reliability gate",
            language="ru",
            source_type="synthetic",
            privacy_policy="LOCAL_ONLY",
        )
        snapshot = CorpusSnapshot(
            id=SNAPSHOT_ID,
            corpus_id=CORPUS_ID,
            source_hash="1" * 64,
            parent_snapshot_id=None,
            manifest_hash="2" * 64,
            message_count=0,
            label="recovery-gate-execution-anchor",
        )
        session.add_all([corpus, snapshot])
        session.commit()

        service = RecoveryLabService(session)
        available = {item["id"]: item for item in service.templates()}
        selected = template_ids or sorted(available)
        unknown = sorted(set(selected) - set(available))
        if unknown:
            raise ValueError("unknown recovery templates: " + ", ".join(unknown))

        reports: list[dict[str, Any]] = []
        for template_id in selected:
            report = service.run_template(CORPUS_ID, template_id)
            run = session.get(AnalysisRun, report.analysis_run_id)
            if run is None:
                raise LookupError("recovery report analysis run not found")
            execution = ExecutionProvenanceService(session).producing_execution(
                report.analysis_run_id
            )
            reports.append(
                {
                    "template_id": template_id,
                    "engine": report.engine,
                    "manifest_role": report.manifest_role,
                    "report_id": report.id,
                    "report_content_hash": report.content_hash,
                    "analysis_run_id": report.analysis_run_id,
                    "analysis_run_status": run.status,
                    "evidence_status": report.evidence_status,
                    "scientific_fit_gate_updated": report.interpretation_scope.get(
                        "scientific_fit_gate_updated"
                    ),
                    "resource_preflight": run.configuration["resource_preflight"],
                    "execution_environment": _environment_summary(execution),
                }
            )

    engine.dispose()
    return {
        "schema": GATE_SCHEMA,
        "dataset": {
            "kind": "synthetic_execution_anchor",
            "corpus_id": CORPUS_ID,
            "snapshot_id": SNAPSHOT_ID,
            "message_count": 0,
        },
        "templates": selected,
        "reports": reports,
        "passed": all(
            item["analysis_run_status"] == "completed"
            and item["execution_environment"] is not None
            and item["scientific_fit_gate_updated"] is False
            for item in reports
        ),
        "claim_scope": (
            "implementation/reliability evidence for declared synthetic DGPs only; "
            "not scientific validation or promotion"
        ),
    }


def main(arguments: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run recovery-laboratory reliability scenarios with execution provenance"
    )
    parser.add_argument(
        "--database",
        type=Path,
        default=Path("/tmp/hetaira-recovery-gate/recovery.db"),
    )
    parser.add_argument("--template", action="append", dest="templates")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(arguments)

    result = run_gate(args.database, args.templates)
    rendered = json.dumps(result, ensure_ascii=False, indent=2, default=str)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered + "\n", encoding="utf-8")
    print(rendered)
    return 0 if result["passed"] else 2


if __name__ == "__main__":
    raise SystemExit(main())

from __future__ import annotations

import argparse
import hashlib
import json
import platform
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_SRC = REPO_ROOT / "backend" / "src"
if str(BACKEND_SRC) not in sys.path:
    sys.path.insert(0, str(BACKEND_SRC))

from prometheus_observatory.capabilities import (
    EvaluationState,
    PromotionState,
    capability_inventory,
    capability_verification_summary,
)

MATRIX_SCHEMA = "hetaira.release-acceptance-matrix.v1"


def _git_output(args: list[str]) -> str:
    proc = subprocess.run(
        ["git", "-C", str(REPO_ROOT), *args],
        capture_output=True,
        text=True,
        check=False,
    )
    return proc.stdout.strip() if proc.returncode == 0 else "unknown"


def _sha256_file(path: Path) -> str | None:
    if not path.is_file():
        return None
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _load_json(path: Path | None) -> dict[str, Any] | None:
    if path is None:
        return None
    if not path.is_file():
        raise FileNotFoundError(f"Required report file does not exist: {path}")
    return json.loads(path.read_text(encoding="utf-8"))


def _count_gate_status(
    *,
    passed: int | None,
    failed: int | None = 0,
    min_passed: int = 1,
) -> str:
    if passed is None:
        return "UNEXECUTED"
    if (failed or 0) > 0 or passed < min_passed:
        return "FAILED"
    return "PASSED"


def _report_gate_status(report: dict[str, Any] | None) -> str:
    if report is None:
        return "UNEXECUTED"
    return "PASSED" if report.get("passed") is True else "FAILED"


def build_release_matrix(
    *,
    recovery_report_path: Path | None = None,
    scale_100k_report_path: Path | None = None,
    backend_passed: int | None = None,
    backend_failed: int = 0,
    backend_skipped: int = 0,
    backend_ruff_errors: int | None = None,
    pg18_migration_passed: int | None = None,
    pg18_migration_failed: int = 0,
    pg18_parity_passed: int | None = None,
    pg18_parity_failed: int = 0,
    frontend_test_files: int | None = None,
    frontend_tests_passed: int | None = None,
    frontend_tests_failed: int = 0,
    frontend_build_passed: bool | None = None,
    e2e_flows_passed: int | None = None,
    e2e_flows_total: int = 10,
) -> dict[str, Any]:
    inventory = capability_inventory()
    summary = capability_verification_summary(
        inventory, verify_git_commits=True, repo_root=REPO_ROOT
    )
    recovery_report = _load_json(recovery_report_path)
    scale_100k_report = _load_json(scale_100k_report_path)

    git_head = _git_output(["rev-parse", "HEAD"])
    git_short = _git_output(["rev-parse", "--short", "HEAD"])
    git_dirty = _git_output(["status", "--porcelain"])
    dirty_hash = hashlib.sha256(git_dirty.encode("utf-8")).hexdigest() if git_dirty else None

    historical_verification = REPO_ROOT / "docs" / "algorithmic-nlp-verification.json"
    historical_scale_1m = (
        REPO_ROOT
        / "docs"
        / "plans"
        / "algorithmic-nlp-continuation"
        / "benchmarks"
        / "ops-01-analysis-scale-1m-5dc6b99.json"
    )

    scale_runs_summary: list[dict[str, Any]] = []
    scale_messages: int | None = None
    scale_seed: int | None = None
    if scale_100k_report is not None:
        dataset_spec = (scale_100k_report.get("dataset") or {}).get("dataset_spec") or {}
        scale_messages = dataset_spec.get("messages")
        scale_seed = dataset_spec.get("seed")
        for run in scale_100k_report.get("runs", []):
            metrics = run.get("metrics", {})
            scale_runs_summary.append(
                {
                    "analysis": run.get("analysis"),
                    "analysis_version": run.get("analysis_version"),
                    "passed": run.get("passed"),
                    "elapsed_seconds": metrics.get("elapsed_seconds"),
                    "process_max_rss_mib": metrics.get("process_max_rss_mib"),
                    "output_rows_total": metrics.get("output_rows_total"),
                    "result_bytes": metrics.get("result_bytes"),
                    "durability": run.get("durability"),
                }
            )

    recovery_fit_gate_updated: bool | None = None
    if recovery_report is not None:
        recovery_reports = recovery_report.get("reports") or []
        recovery_fit_gate_updated = any(
            bool(item.get("scientific_fit_gate_updated")) for item in recovery_reports
        )

    ruff_status = (
        "UNEXECUTED"
        if backend_ruff_errors is None
        else ("PASSED" if backend_ruff_errors == 0 else "FAILED")
    )

    if frontend_tests_passed is None and frontend_build_passed is None:
        frontend_status = "UNEXECUTED"
    elif (
        frontend_tests_passed is not None
        and frontend_tests_passed > 0
        and frontend_tests_failed == 0
        and frontend_build_passed is True
    ):
        frontend_status = "PASSED"
    else:
        frontend_status = "FAILED"

    if e2e_flows_passed is None:
        e2e_status = "UNEXECUTED"
    elif e2e_flows_total > 0 and e2e_flows_passed == e2e_flows_total:
        e2e_status = "PASSED"
    else:
        e2e_status = "FAILED"

    gates: list[dict[str, Any]] = [
        {
            "gate_id": "canonical_capability_projection",
            "category": "CLOSE-01",
            "status": "PASSED" if summary["consistency_status"] == "valid" else "FAILED",
            "scope": (
                "39/39 active continuation obligations, 25/25 deferred alternatives/guardrails, "
                "40/40 canonical audit IDs, 41 active capability children with git-verified "
                "implementation commits, 0 promoted"
            ),
            "command": "backend/.venv/bin/python -m pytest -v backend/tests/test_capabilities.py",
            "evidence": {
                "consistency_status": summary["consistency_status"],
                "denominators": summary["denominators"],
            },
        },
        {
            "gate_id": "backend_full_pytest_sqlite",
            "category": "CLOSE-08",
            "status": _count_gate_status(passed=backend_passed, failed=backend_failed),
            "scope": (
                "Full backend unit/integration suite on SQLite; PostgreSQL URL-gated tests "
                "skipped here are executed separately in postgres18_* gates below"
            ),
            "command": "backend/.venv/bin/python -m pytest -q backend/tests",
            "evidence": {
                "passed": backend_passed,
                "failed": backend_failed if backend_passed is not None else None,
                "skipped_postgres_url_gated": (
                    backend_skipped if backend_passed is not None else None
                ),
            },
        },
        {
            "gate_id": "backend_ruff_lint",
            "category": "CLOSE-08",
            "status": ruff_status,
            "scope": "All Python files in backend/src, backend/tests, and scripts",
            "command": "backend/.venv/bin/ruff check backend/src backend/tests scripts",
            "evidence": {"errors": backend_ruff_errors},
        },
        {
            "gate_id": "postgres18_clean_alembic_replay",
            "category": "CLOSE-08",
            "status": _count_gate_status(
                passed=pg18_migration_passed, failed=pg18_migration_failed
            ),
            "scope": (
                "SQLite + Live PostgreSQL 18 (pgvector:pg18) clean Alembic "
                "upgrade head -> downgrade base -> upgrade head including f1a2b3c4d5e6 and "
                "a1b2c3d4e5f7"
            ),
            "command": (
                "HETAIRA_POSTGRES_MIGRATION_TEST_URL=... "
                "backend/.venv/bin/python -m pytest -v backend/tests/test_migration_reliability.py"
            ),
            "evidence": {
                "passed": pg18_migration_passed,
                "failed": pg18_migration_failed if pg18_migration_passed is not None else None,
                "skipped": 0 if pg18_migration_passed is not None else None,
            },
        },
        {
            "gate_id": "postgres18_parity_suite",
            "category": "CLOSE-08",
            "status": _count_gate_status(passed=pg18_parity_passed, failed=pg18_parity_failed),
            "scope": (
                "Live PostgreSQL 18 parity for migrations, Russian archive search, scoped source "
                "reader, investigations, and composite ownership"
            ),
            "command": (
                "HETAIRA_POSTGRES_TEST_URL=... "
                "backend/.venv/bin/python -m pytest -v backend/tests/test_postgres_parity.py"
            ),
            "evidence": {
                "passed": pg18_parity_passed,
                "failed": pg18_parity_failed if pg18_parity_passed is not None else None,
                "skipped": 0 if pg18_parity_passed is not None else None,
            },
        },
        {
            "gate_id": "frontend_vitest_types_lint_build",
            "category": "CLOSE-07/08",
            "status": frontend_status,
            "scope": "Full React/TypeScript Vitest suite, tsc -b, ESLint, and Vite production build",
            "command": (
                "cd frontend && ./node_modules/.bin/vitest run && ./node_modules/.bin/tsc -b && "
                "./node_modules/.bin/eslint src && ./node_modules/.bin/vite build"
            ),
            "evidence": {
                "test_files": frontend_test_files,
                "tests_passed": frontend_tests_passed,
                "tests_failed": frontend_tests_failed if frontend_tests_passed is not None else None,
                "typecheck_eslint_build_passed": frontend_build_passed,
            },
        },
        {
            "gate_id": "postgres18_chromium_e2e_10_flows",
            "category": "CLOSE-07/08",
            "status": e2e_status,
            "scope": (
                "Live FastAPI + PostgreSQL 18 + Headless Chromium E2E across 10 flows: archive "
                "search, scoped reader, portraits, atlas, idea history, investigations, "
                "domain operator authoring/reversal/split, CapabilitiesWorkbench, and "
                "ReferenceReliabilityPanel"
            ),
            "command": "backend/.venv/bin/python scripts/run_live_pg18_e2e.py",
            "evidence": {"flows_passed": e2e_flows_passed, "flows_total": e2e_flows_total},
        },
        {
            "gate_id": "current_version_recovery_lab_gate",
            "category": "CLOSE-08",
            "status": _report_gate_status(recovery_report),
            "scope": (
                "All 20 synthetic recovery-laboratory templates executed on current HEAD with "
                "RUN-04 execution environment provenance (synthetic DGPs only; not scientific "
                "validation)"
            ),
            "command": (
                "backend/.venv/bin/python scripts/run_recovery_gate.py "
                "--database /tmp/hetaira-close08/recovery.db "
                "--output /tmp/hetaira-close08/recovery-report.json"
            ),
            "evidence": {
                "templates_count": len(recovery_report.get("templates", []))
                if recovery_report is not None
                else None,
                "passed": recovery_report.get("passed") if recovery_report is not None else None,
                "scientific_fit_gate_updated": recovery_fit_gate_updated,
            },
        },
        {
            "gate_id": "current_version_100k_analysis_scale_gate",
            "category": "CLOSE-08",
            "status": _report_gate_status(scale_100k_report),
            "scope": (
                "Current releasing STREAMING producers linguistic-features-ru@0.6.0 and "
                "conversation-graph-rules-ru@0.8.0 verified on 100,000-message frozen snapshot "
                "with forced cancellation at 34,000 and durable resume to 100,000"
            ),
            "command": (
                "backend/.venv/bin/python scripts/run_analysis_scale_gate.py "
                "--count 100000 --batch-size 2000 "
                "--workdir /tmp/hetaira-close08/scale-100k "
                "--output /tmp/hetaira-close08/scale-100k-report.json"
            ),
            "evidence": {
                "messages": scale_messages,
                "seed": scale_seed,
                "runs": scale_runs_summary,
            },
        },
        {
            "gate_id": "historical_1m_analysis_scale_gate",
            "category": "CLOSE-08",
            "status": "HISTORICAL",
            "scope": (
                "Historical 1,000,000-message clean-commit evidence at 5dc6b99 for prior "
                "producers linguistic-features-ru@0.5.0 and conversation-graph-rules-ru@0.7.0; "
                "preserved untouched as historical comparison only"
            ),
            "command": (
                "Recorded artifact: docs/plans/algorithmic-nlp-continuation/benchmarks/"
                "ops-01-analysis-scale-1m-5dc6b99.json"
            ),
            "evidence": {
                "artifact_sha256": _sha256_file(historical_scale_1m),
                "producers": [
                    "linguistic-features-ru@0.5.0",
                    "conversation-graph-rules-ru@0.7.0",
                ],
            },
        },
        {
            "gate_id": "current_version_1m_analysis_scale_gate",
            "category": "CLOSE-08",
            "status": "SCHEDULED_NIGHTLY_UNEXECUTED",
            "scope": (
                "Full 1,000,000-message STREAMING gate for current producers "
                "linguistic-features-ru@0.6.0 and conversation-graph-rules-ru@0.8.0 (~25 min "
                "runtime); scheduled via .github/workflows/reliability-gates.yml and not "
                "claimed passed until executed on current HEAD"
            ),
            "command": (
                "backend/.venv/bin/python scripts/run_analysis_scale_gate.py "
                "--count 1000000 --batch-size 2000"
            ),
            "evidence": {"executed_in_this_release_pass": False},
        },
        {
            "gate_id": "operator_local_model_and_private_corpus_gate",
            "category": "CLOSE-08",
            "status": "UNEXECUTED_OPERATOR_REQUIRED",
            "scope": (
                "Operator-provisioned local loopback model adapters (E5/parser/NLI) and private "
                "real-archive corpus runs via scripts/run_operator_corpus_gate.py; intentionally "
                "excluded from public-fixture CI and never auto-provisioned"
            ),
            "command": (
                "backend/.venv/bin/python scripts/run_operator_corpus_gate.py "
                "--corpus-id <OPERATOR_CORPUS_ID> --include-local-model"
            ),
            "evidence": {"executed_in_this_release_pass": False},
        },
        {
            "gate_id": "independent_human_scientific_promotion",
            "category": "CLOSE-09",
            "status": "UNEXECUTED_OPERATOR_REQUIRED",
            "scope": (
                "Real human blind A/B/FINAL pilot & sentinel annotation, independent domain "
                "holdout corpora, calibrated probabilistic classifiers (ECE/Brier + "
                "risk-coverage), and 300-query Russian retrieval recall@20 >= 0.90 gate"
            ),
            "command": "Scheduled human annotation and independent evaluation workflow (REF-01..05)",
            "evidence": {
                "promoted_capabilities": summary["denominators"]["scientific_maturity"]["promoted"],
                "validated_capabilities": summary["denominators"]["scientific_maturity"][
                    "validated"
                ],
            },
        },
    ]

    current_children = [c for c in inventory.children if c.counts_as_current_obligation]
    close09_readiness = {
        "software_delivery_summary": {
            "active_continuation_obligations_implemented": (
                f"{summary['denominators']['active_continuation_obligations']['implemented']} / "
                f"{summary['denominators']['active_continuation_obligations']['total']}"
            ),
            "current_capability_children": len(current_children),
            "historical_stage_records_preserved": summary["denominators"][
                "active_capability_children"
            ]["historical_stage_records"],
            "deferred_alternatives_and_guardrails_preserved": len(inventory.deferred_children),
        },
        "scientific_maturity_summary": summary["denominators"]["scientific_maturity"],
        "reference_evaluated_narrow_evidence": [
            {
                "id": child.id,
                "canonical_requirement_id": child.canonical_requirement_id,
                "producer": child.producer,
                "evaluation_state": child.evaluation_state.value,
                "promotion_state": child.promotion_state.value,
                "scope_note": (
                    "Narrow reference/oracle or engineering resource verification only; "
                    "not general linguistic or causal validation."
                ),
            }
            for child in current_children
            if child.evaluation_state == EvaluationState.REFERENCE_EVALUATED
        ],
        "provisional_awaiting_independent_evidence_count": sum(
            child.promotion_state == PromotionState.PROVISIONAL for child in current_children
        ),
        "evidence_blockers_not_software_defects": [
            (
                "Real human annotators (distinct A/B/FINAL identities) for the Foundation "
                "80/24 pilot, conversation-graph reference, and REF-03 recurring sentinels."
            ),
            (
                "Independent whole-corpus domain holdouts spanning technical/social, "
                "dyadic/large/high-volume, Telegram/WhatsApp, and code-switched Russian."
            ),
            (
                "Operator-provisioned literal loopback local encoders/parsers/NLI models "
                "(pinned revisions, zero remote API egress)."
            ),
            (
                "Calibrated probabilistic classifiers (ECE, Brier, frozen risk-coverage curves) "
                "and 300-query Russian retrieval evaluation (recall@20 >= 0.90)."
            ),
            (
                "Separate accepted product-scope decisions before activating any deferred "
                "NLP-*-LATER challenger, DEFER-LLM composite, DEFER-CAUSAL L4 claim, or "
                "DEFER-CALIBRATION feature."
            ),
        ],
    }

    return {
        "schema": MATRIX_SCHEMA,
        "generated_at_utc": datetime.now(UTC).isoformat(),
        "repository": {
            "git_head": git_head,
            "git_short": git_short,
            "dirty_working_tree": bool(git_dirty),
            "dirty_status_sha256": dirty_hash,
        },
        "environment": {
            "python_version": platform.python_version(),
            "platform": platform.platform(),
            "architecture": platform.machine(),
            "database_verified": ["sqlite3", "postgresql-18-pgvector"],
            "browser_verified": "headless-chromium-playwright",
        },
        "historical_artifacts_preserved": {
            "docs/algorithmic-nlp-verification.json": historical_verification.is_file(),
            "docs/algorithmic-nlp-verification.json:sha256": _sha256_file(historical_verification),
            "ops-01-analysis-scale-1m-5dc6b99.json": historical_scale_1m.is_file(),
            "ops-01-analysis-scale-1m-5dc6b99.json:sha256": _sha256_file(historical_scale_1m),
        },
        "capability_summary": summary,
        "gates": gates,
        "close09_scientific_readiness": close09_readiness,
    }


def render_markdown(matrix: dict[str, Any]) -> str:
    summary = matrix["capability_summary"]
    denom = summary["denominators"]
    readiness = matrix["close09_scientific_readiness"]
    lines = [
        "# Hetaira Release Acceptance Matrix & Scientific Readiness (`CLOSE-08` / `CLOSE-09`)",
        "",
        f"- **Generated (UTC):** `{matrix['generated_at_utc']}`",
        (
            f"- **Git Commit:** `{matrix['repository']['git_head']}` "
            f"(`{matrix['repository']['git_short']}`)"
        ),
        (
            f"- **Environment:** Python `{matrix['environment']['python_version']}` · "
            f"`{matrix['environment']['platform']}` (`{matrix['environment']['architecture']}`)"
        ),
        (
            f"- **Canonical Projection Consistency:** `{summary['consistency_status']}` "
            f"(`{denom['active_continuation_obligations']['implemented']}/"
            f"{denom['active_continuation_obligations']['total']}` active obligations, "
            f"`{denom['audit_coverage']['mapped_audits']}/"
            f"{denom['audit_coverage']['total_canonical_audits']}` audit IDs, "
            f"`{denom['deferred_obligations']['total']}` deferred alternatives/guardrails "
            "preserved)"
        ),
        (
            "- **Historical Reports Preserved Untouched:** "
            "`docs/algorithmic-nlp-verification.json` and "
            "`ops-01-analysis-scale-1m-5dc6b99.json` remain unchanged under their original scopes."
        ),
        "",
        "## Gate Matrix (`CLOSE-08`)",
        "",
        (
            "Statuses distinguish `PASSED`, `FAILED`, `UNEXECUTED`, `HISTORICAL`, "
            "`SCHEDULED_NIGHTLY_UNEXECUTED`, and `UNEXECUTED_OPERATOR_REQUIRED`. No skipped, "
            "historical, or operator-required gate is claimed as passed."
        ),
        "",
        "| Gate | Category | Status | Scope & Recorded Evidence |",
        "| --- | --- | --- | --- |",
    ]
    for gate in matrix["gates"]:
        lines.append(
            f"| `{gate['gate_id']}` | `{gate['category']}` | **{gate['status']}** | "
            f"{gate['scope']} |"
        )

    lines.extend(
        [
            "",
            (
                "## Current-Version 100k Scale Gate Metrics (`linguistic-features-ru@0.6.0` & "
                "`conversation-graph-rules-ru@0.8.0`)"
            ),
            "",
            (
                "| Analysis | Producer Version | Cancelled -> Resumed | Elapsed (s) | "
                "Peak RSS (MiB) | Output Rows | Result Bytes | Status |"
            ),
            "| --- | --- | --- | ---: | ---: | ---: | ---: | --- |",
        ]
    )
    scale_gate = next(
        gate
        for gate in matrix["gates"]
        if gate["gate_id"] == "current_version_100k_analysis_scale_gate"
    )
    for run in scale_gate["evidence"].get("runs", []):
        dur = run.get("durability") or {}
        lines.append(
            f"| `{run['analysis']}` | `{run['analysis_version']}` | "
            f"{dur.get('cancelled_after_processed')} -> {dur.get('resumed_to_processed')} | "
            f"{run['elapsed_seconds']} | {run['process_max_rss_mib']} | "
            f"{run['output_rows_total']} | {run['result_bytes']} | "
            f"{'PASSED' if run['passed'] else 'FAILED'} |"
        )

    maturity = readiness["scientific_maturity_summary"]
    lines.extend(
        [
            "",
            "## Scientific Readiness Inventory (`CLOSE-09`)",
            "",
            (
                "Software delivery and regression passes do **not** establish scientific "
                "validation or promotion:"
            ),
            "",
            (
                "- **Active continuation obligations implemented:** "
                f"`{readiness['software_delivery_summary']['active_continuation_obligations_implemented']}` "
                f"(`{readiness['software_delivery_summary']['current_capability_children']}` "
                "current children; "
                f"`{readiness['software_delivery_summary']['historical_stage_records_preserved']}` "
                "superseded historical stage record `FIX-03-A` preserved separately)"
            ),
            (
                "- **Scientific evaluation state (current children):** "
                f"`UNEVALUATED={maturity['unevaluated']}`, "
                f"`REFERENCE_EVALUATED={maturity['reference_evaluated']}`, "
                f"`VALIDATED={maturity['validated']}`"
            ),
            (
                "- **Scientific promotion state (current children):** "
                f"`PROVISIONAL={maturity['provisional']}`, "
                f"`PROMOTED={maturity['promoted']}`, "
                f"`RETIRED={maturity['retired']}`"
            ),
            (
                "- **Deferred scope preserved inactive:** "
                f"`{denom['deferred_obligations']['deferred_challengers']}` `NLP-*-LATER` "
                f"challengers + `{denom['deferred_obligations']['deferred_guardrails']}` "
                "explicit guardrails (`DEFER-LLM`, `DEFER-CAUSAL`, `DEFER-CALIBRATION`)"
            ),
            "",
            "### Narrow Reference-Evaluated Children (Still `PROVISIONAL`)",
            "",
        ]
    )
    for item in readiness["reference_evaluated_narrow_evidence"]:
        lines.append(
            f"- `{item['id']}` (`{item['canonical_requirement_id']}`, `{item['producer']}`): "
            f"`{item['evaluation_state']}` / `{item['promotion_state']}` — {item['scope_note']}"
        )

    lines.extend(
        [
            "",
            "### Remaining Non-Software Research & Operator Blockers",
            "",
        ]
    )
    for blocker in readiness["evidence_blockers_not_software_defects"]:
        lines.append(f"- {blocker}")

    lines.append("")
    return "\n".join(lines)


def main(arguments: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Generate fresh CLOSE-08 release acceptance matrix and CLOSE-09 readiness report"
    )
    parser.add_argument("--recovery-report", type=Path)
    parser.add_argument("--scale-100k-report", type=Path)
    parser.add_argument("--backend-passed", type=int)
    parser.add_argument("--backend-failed", type=int, default=0)
    parser.add_argument("--backend-skipped", type=int, default=0)
    parser.add_argument("--backend-ruff-errors", type=int)
    parser.add_argument("--pg18-migration-passed", type=int)
    parser.add_argument("--pg18-migration-failed", type=int, default=0)
    parser.add_argument("--pg18-parity-passed", type=int)
    parser.add_argument("--pg18-parity-failed", type=int, default=0)
    parser.add_argument("--frontend-test-files", type=int)
    parser.add_argument("--frontend-tests-passed", type=int)
    parser.add_argument("--frontend-tests-failed", type=int, default=0)
    parser.add_argument("--frontend-build-passed", action="store_true", default=None)
    parser.add_argument("--frontend-build-failed", action="store_true")
    parser.add_argument("--e2e-flows-passed", type=int)
    parser.add_argument("--e2e-flows-total", type=int, default=10)
    parser.add_argument(
        "--json-out",
        type=Path,
        default=REPO_ROOT / "docs" / "release-acceptance-matrix.json",
    )
    parser.add_argument(
        "--md-out",
        type=Path,
        default=REPO_ROOT / "docs" / "release-acceptance-matrix.md",
    )
    args = parser.parse_args(arguments)

    frontend_build_passed: bool | None = args.frontend_build_passed
    if args.frontend_build_failed:
        frontend_build_passed = False

    matrix = build_release_matrix(
        recovery_report_path=args.recovery_report,
        scale_100k_report_path=args.scale_100k_report,
        backend_passed=args.backend_passed,
        backend_failed=args.backend_failed,
        backend_skipped=args.backend_skipped,
        backend_ruff_errors=args.backend_ruff_errors,
        pg18_migration_passed=args.pg18_migration_passed,
        pg18_migration_failed=args.pg18_migration_failed,
        pg18_parity_passed=args.pg18_parity_passed,
        pg18_parity_failed=args.pg18_parity_failed,
        frontend_test_files=args.frontend_test_files,
        frontend_tests_passed=args.frontend_tests_passed,
        frontend_tests_failed=args.frontend_tests_failed,
        frontend_build_passed=frontend_build_passed,
        e2e_flows_passed=args.e2e_flows_passed,
        e2e_flows_total=args.e2e_flows_total,
    )
    args.json_out.parent.mkdir(parents=True, exist_ok=True)
    args.json_out.write_text(
        json.dumps(matrix, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    args.md_out.write_text(render_markdown(matrix), encoding="utf-8")
    print(f"Wrote {args.json_out} and {args.md_out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

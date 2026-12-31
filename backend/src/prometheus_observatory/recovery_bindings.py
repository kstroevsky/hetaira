from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from .fit_eligibility import LAB_01_RECOVERY_REASON
from .models import RecoveryReport


def unavailable_engine_recovery_binding(engine: str) -> dict[str, Any]:
    return {
        "schema": "hetaira.production-recovery-binding.v1",
        "status": "unavailable",
        "engine": engine,
        "required_contract": "LAB-01",
        "reason": LAB_01_RECOVERY_REASON,
    }


def validated_engine_recovery_binding(
    session: Session,
    corpus_id: str,
    recovery_report_id: str | None,
    *,
    engine: str,
) -> dict[str, Any]:
    if recovery_report_id is None:
        return unavailable_engine_recovery_binding(engine)
    report = session.get(RecoveryReport, recovery_report_id)
    if report is None:
        raise LookupError(f"{engine} recovery report not found")
    if report.corpus_id != corpus_id:
        raise ValueError(f"{engine} recovery report belongs to a different corpus")
    if report.engine != engine:
        raise ValueError(f"{engine} recovery report targets a different engine")
    if report.report_kind != "held_out_manifest_evaluation":
        raise ValueError(
            f"{engine} recovery binding requires a held_out_manifest_evaluation report"
        )
    if report.manifest_role != "HELD_OUT_EVALUATION":
        raise ValueError(f"{engine} recovery report is not held-out evidence")
    if (
        report.evidence_status != "held_out_manifest_passed"
        or report.contract_evaluation.get("status") != "passed_for_held_out_manifest"
    ):
        raise ValueError(f"{engine} recovery report did not pass its held-out manifest")

    development_grid = report.interpretation_scope.get("development_grid")
    if (
        not isinstance(development_grid, dict)
        or development_grid.get("coverage_status") != "complete"
    ):
        raise ValueError(f"{engine} recovery report requires a complete development grid")
    contract_id = report.contract_evaluation.get("recovery_contract_report_id")
    contract_hash = report.contract_evaluation.get("recovery_contract_hash")
    held_out_manifest_hash = report.contract_evaluation.get("held_out_manifest_hash")
    if not all(
        isinstance(value, str) and value
        for value in (contract_id, contract_hash, held_out_manifest_hash)
    ):
        raise ValueError(f"{engine} recovery report is missing frozen contract identity")

    contract = session.get(RecoveryReport, contract_id)
    if contract is None:
        raise LookupError(f"{engine} recovery contract report not found")
    if (
        contract.corpus_id != corpus_id
        or contract.report_kind != "recovery_contract"
        or contract.engine != engine
        or contract.evidence_status != "frozen_development_contract"
    ):
        raise ValueError(f"{engine} recovery contract is not valid frozen development evidence")
    if contract.content_hash != contract_hash or contract.id not in report.source_report_ids:
        raise ValueError(f"{engine} recovery contract identity does not match held-out evidence")

    contract_grid = contract.interpretation_scope.get("development_grid")
    if (
        not isinstance(contract_grid, dict)
        or contract_grid.get("content_hash") != development_grid.get("content_hash")
    ):
        raise ValueError(f"{engine} held-out development grid does not match its contract")
    contract_manifest = contract.interpretation_scope.get("held_out_manifest")
    if (
        not isinstance(contract_manifest, dict)
        or contract_manifest.get("content_hash") != held_out_manifest_hash
    ):
        raise ValueError(f"{engine} held-out manifest identity does not match its contract")
    if contract.sample_eligibility_rules != report.sample_eligibility_rules:
        raise ValueError(f"{engine} held-out report changed frozen sample eligibility rules")
    if contract.recovery_tolerances != report.recovery_tolerances:
        raise ValueError(f"{engine} held-out report changed frozen recovery tolerances")

    production_parameters = contract.interpretation_scope.get("production_parameters", {})
    if not isinstance(production_parameters, dict):
        raise ValueError(f"{engine} recovery contract has invalid production parameters")
    report_parameters = report.interpretation_scope.get("production_parameters", {})
    if report_parameters != production_parameters:
        raise ValueError(f"{engine} held-out report changed frozen production parameters")

    return {
        "schema": "hetaira.production-recovery-binding.v1",
        "status": "bound",
        "engine": engine,
        "required_contract": "LAB-01",
        "reason": None,
        "recovery_report_id": report.id,
        "recovery_report_hash": report.content_hash,
        "recovery_contract_report_id": contract.id,
        "recovery_contract_hash": contract.content_hash,
        "held_out_manifest_hash": held_out_manifest_hash,
        "development_grid_hash": development_grid.get("content_hash"),
        "sample_eligibility_rules": report.sample_eligibility_rules,
        "recovery_tolerances": report.recovery_tolerances,
        "production_parameters": production_parameters,
        "validated_domain": report.interpretation_scope.get("validated_domain"),
        "interpretation_scope": "statistical_engine_under_frozen_synthetic_DGP_contract_only",
    }

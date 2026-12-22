from __future__ import annotations

from typing import Any

FIT_ELIGIBILITY_SCHEMA = "hetaira.fit-eligibility.v2"
LAB_01_RECOVERY_REASON = "LAB-01_recovery_contract_not_evaluated"
STRUCTURAL_ELIGIBILITY_REASON = "failed_variation_or_identifiability_checks"


def eligibility_check(
    name: str,
    passed: bool | None,
    *,
    observed: Any = None,
    requirement: Any = None,
    reason: str | None = None,
) -> dict[str, Any]:
    status = "unavailable" if passed is None else "passed" if passed else "failed"
    return {
        "name": name,
        "status": status,
        "observed": observed,
        "requirement": requirement,
        "reason": reason,
    }


def computational_guard(
    policy: str,
    *,
    passed: bool,
    requirements: dict[str, Any],
    observed: dict[str, Any],
    reason: str | None = None,
    policy_version: str = "legacy-computational-guard-v1",
) -> dict[str, Any]:
    return {
        "policy": policy,
        "policy_version": policy_version,
        "status": "passed" if passed else "failed",
        "requirements": requirements,
        "observed": observed,
        "reason": reason,
        "scientific_adequacy": "not_established",
    }


def optimization_diagnostics(
    method: str,
    *,
    attempted: bool,
    converged: bool | None,
    status: str,
    message: str | None = None,
    iterations: int | None = None,
) -> dict[str, Any]:
    return {
        "method": method,
        "attempted": attempted,
        "converged": converged,
        "status": status,
        "message": message,
        "iterations": iterations,
    }


def recovery_gated_fit_eligibility(
    *,
    computational_guard_payload: dict[str, Any],
    parameter_count: int,
    parameter_count_basis: str,
    effective_information: dict[str, Any],
    variation_checks: list[dict[str, Any]],
    identifiability_checks: list[dict[str, Any]],
    optimization: dict[str, Any],
    fit_available: bool,
    unavailable_reason: str | None = None,
    recovery_eligibility: dict[str, Any] | None = None,
) -> dict[str, Any]:
    recovery = recovery_eligibility or {
        "status": "unavailable",
        "required_contract": "LAB-01",
        "reason": LAB_01_RECOVERY_REASON,
    }
    blocking_checks = [
        {
            "category": category,
            "name": check["name"],
            "reason": check.get("reason"),
        }
        for category, checks in (
            ("variation", variation_checks),
            ("identifiability", identifiability_checks),
        )
        for check in checks
        if check.get("status") == "failed"
    ]
    if not fit_available:
        scientific_status = "unavailable"
        scientific_reason = unavailable_reason
    elif blocking_checks:
        scientific_status = "unavailable"
        scientific_reason = STRUCTURAL_ELIGIBILITY_REASON
    elif recovery.get("status") == "passed":
        scientific_status = "eligible"
        scientific_reason = None
    else:
        scientific_status = "diagnostic_only"
        scientific_reason = recovery.get("reason") or LAB_01_RECOVERY_REASON
    return {
        "schema": FIT_ELIGIBILITY_SCHEMA,
        "computational_guard": computational_guard_payload,
        "parameter_count": {
            "count": parameter_count,
            "basis": parameter_count_basis,
        },
        "effective_information": effective_information,
        "variation": variation_checks,
        "identifiability": identifiability_checks,
        "optimization": optimization,
        "recovery_eligibility": recovery,
        "scientific_eligibility": {
            "status": scientific_status,
            "reason": scientific_reason,
            "blocking_checks": blocking_checks,
        },
    }

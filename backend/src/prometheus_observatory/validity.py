from __future__ import annotations

from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class ValidityState(StrEnum):
    PASSED = "passed"
    FAILED = "failed"
    UNAVAILABLE = "unavailable"
    UNASSESSED = "unassessed"
    NOT_APPLICABLE = "not_applicable"


class ValidityCheck(BaseModel):
    name: str
    state: ValidityState
    reason: str | None = None
    evidence_refs: list[dict[str, Any]] = Field(default_factory=list)
    run_refs: list[str] = Field(default_factory=list)


class ValidityReport(BaseModel):
    """Scientific-validity metadata, intentionally separate from execution status."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    schema_id: str = Field(default="hetaira.validity-report.v1", alias="schema")
    execution_status: str
    source_review_status: str = "unassessed"
    scientific_validity: Literal["unassessed", "provisional", "validated"] = "unassessed"
    input_provenance_checks: list[ValidityCheck] = Field(default_factory=list)
    statistical_eligibility: ValidityCheck
    temporal_eligibility: ValidityCheck
    generalization_domains: list[str] = Field(default_factory=list)
    effective_sample_size: int | None = Field(default=None, ge=0)
    effective_cluster_count: int | None = Field(default=None, ge=0)
    missing_controls: list[str] = Field(default_factory=list)
    uncertainty: ValidityCheck
    multiplicity: ValidityCheck
    stability: ValidityCheck
    sensitivity: ValidityCheck
    promotion_disposition: str = "provisional"
    evidence_refs: list[dict[str, Any]] = Field(default_factory=list)
    run_refs: list[str] = Field(default_factory=list)
    unavailable_reasons: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def validated_report_cannot_contain_failed_checks(self) -> ValidityReport:
        checks = [
            *self.input_provenance_checks,
            self.statistical_eligibility,
            self.temporal_eligibility,
            self.uncertainty,
            self.multiplicity,
            self.stability,
            self.sensitivity,
        ]
        if self.scientific_validity == "validated" and any(
            check.state == ValidityState.FAILED for check in checks
        ):
            raise ValueError("validated scientific state cannot contain failed validity checks")
        return self


def unassessed_validity_report(
    *, run_id: str | None = None, execution_status: str = "unknown"
) -> dict[str, Any]:
    reason = "legacy_or_unassessed_result"

    def check(name: str) -> ValidityCheck:
        return ValidityCheck(name=name, state=ValidityState.UNASSESSED, reason=reason)

    return ValidityReport(
        execution_status=execution_status,
        statistical_eligibility=check("statistical_eligibility"),
        temporal_eligibility=check("temporal_eligibility"),
        uncertainty=check("uncertainty"),
        multiplicity=check("multiplicity"),
        stability=check("stability"),
        sensitivity=check("sensitivity"),
        run_refs=[run_id] if run_id else [],
        unavailable_reasons=[reason],
    ).model_dump(mode="json", by_alias=True)


def provisional_validity_report(
    *,
    run_id: str,
    execution_status: str,
    sample_size: int | None = None,
    uncertainty_available: bool = False,
    unavailable_reasons: list[str] | None = None,
) -> dict[str, Any]:
    reasons = list(unavailable_reasons or [])
    uncertainty = ValidityCheck(
        name="uncertainty",
        state=ValidityState.PASSED if uncertainty_available else ValidityState.UNAVAILABLE,
        reason=None if uncertainty_available else "interval_or_calibrated_uncertainty_unavailable",
        run_refs=[run_id],
    )
    if uncertainty.reason and uncertainty.reason not in reasons:
        reasons.append(uncertainty.reason)

    def unassessed(name: str) -> ValidityCheck:
        return ValidityCheck(
            name=name,
            state=ValidityState.UNASSESSED,
            reason="not_assessed_in_tranche_a",
            run_refs=[run_id],
        )

    return ValidityReport(
        execution_status=execution_status,
        scientific_validity="provisional",
        input_provenance_checks=[
            ValidityCheck(
                name="run_identity_recorded",
                state=ValidityState.PASSED,
                run_refs=[run_id],
            )
        ],
        statistical_eligibility=unassessed("statistical_eligibility"),
        temporal_eligibility=unassessed("temporal_eligibility"),
        effective_sample_size=sample_size,
        uncertainty=uncertainty,
        multiplicity=unassessed("multiplicity"),
        stability=unassessed("stability"),
        sensitivity=unassessed("sensitivity"),
        run_refs=[run_id],
        unavailable_reasons=reasons,
    ).model_dump(mode="json", by_alias=True)


def resolved_validity_report(
    stored: dict[str, Any] | None, *, run_id: str, execution_status: str
) -> dict[str, Any]:
    if stored:
        report = ValidityReport.model_validate(stored).model_copy(
            update={"execution_status": execution_status}
        )
        return report.model_dump(mode="json", by_alias=True)
    return unassessed_validity_report(run_id=run_id, execution_status=execution_status)

import pytest
from pydantic import ValidationError

from prometheus_observatory.validity import (
    ValidityCheck,
    ValidityReport,
    ValidityState,
    provisional_validity_report,
    resolved_validity_report,
    unassessed_validity_report,
)


def test_legacy_result_gets_explicit_unassessed_validity() -> None:
    report = resolved_validity_report(None, run_id="legacy-run", execution_status="completed")

    assert report["execution_status"] == "completed"
    assert report["scientific_validity"] == "unassessed"
    assert report["unavailable_reasons"] == ["legacy_or_unassessed_result"]
    assert report["run_refs"] == ["legacy-run"]


def test_validity_report_rejects_unknown_contract_fields() -> None:
    payload = unassessed_validity_report()
    payload["scientifically_validated"] = True

    with pytest.raises(ValidationError):
        ValidityReport.model_validate(payload)


def test_resolved_validity_uses_current_execution_status_without_promoting_science() -> None:
    stored = provisional_validity_report(
        run_id="run-1",
        execution_status="running",
        sample_size=12,
    )

    resolved = resolved_validity_report(
        stored,
        run_id="run-1",
        execution_status="completed",
    )

    assert resolved["execution_status"] == "completed"
    assert resolved["scientific_validity"] == "provisional"
    assert resolved["promotion_disposition"] == "provisional"


def test_validated_report_rejects_failed_optional_dimension() -> None:
    payload = provisional_validity_report(
        run_id="run-1",
        execution_status="completed",
        uncertainty_available=True,
    )
    payload["scientific_validity"] = "validated"
    payload["sensitivity"] = ValidityCheck(
        name="optional_sensitivity_model",
        state=ValidityState.FAILED,
        reason="recovery_gate_failed",
        run_refs=["run-1"],
    ).model_dump(mode="json")

    with pytest.raises(
        ValidationError,
        match="validated scientific state cannot contain failed validity checks",
    ):
        ValidityReport.model_validate(payload)

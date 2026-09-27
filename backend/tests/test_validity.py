import pytest
from pydantic import ValidationError

from prometheus_observatory.validity import (
    ValidityReport,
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

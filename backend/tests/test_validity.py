import pytest
from pydantic import ValidationError

from prometheus_observatory.validity import (
    ValidityReport,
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

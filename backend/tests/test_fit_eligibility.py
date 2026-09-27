from prometheus_observatory.fit_eligibility import (
    LAB_01_RECOVERY_REASON,
    computational_guard,
    eligibility_check,
    optimization_diagnostics,
    recovery_gated_fit_eligibility,
)


def _eligibility(
    *,
    variation: list[dict[str, object]],
    identifiability: list[dict[str, object]],
    fit_available: bool = True,
    unavailable_reason: str | None = None,
) -> dict[str, object]:
    return recovery_gated_fit_eligibility(
        computational_guard_payload=computational_guard(
            "test_guard",
            passed=True,
            requirements={"minimum": 1},
            observed={"count": 10},
        ),
        parameter_count=2,
        parameter_count_basis="test_parameterization",
        effective_information={"independent_units": 10},
        variation_checks=variation,
        identifiability_checks=identifiability,
        optimization=optimization_diagnostics(
            "BFGS",
            attempted=True,
            converged=fit_available,
            status="converged" if fit_available else "nonconverged",
        ),
        fit_available=fit_available,
        unavailable_reason=unavailable_reason,
    )


def test_failed_structural_check_blocks_scientific_eligibility_after_convergence() -> None:
    result = _eligibility(
        variation=[
            eligibility_check(
                "feature_variation:x",
                False,
                reason="feature_has_no_observed_variation",
            )
        ],
        identifiability=[eligibility_check("design_rank", True)],
    )

    assert result["schema"] == "hetaira.fit-eligibility.v2"
    assert result["optimization"]["status"] == "converged"
    assert result["scientific_eligibility"] == {
        "status": "unavailable",
        "reason": "failed_variation_or_identifiability_checks",
        "blocking_checks": [
            {
                "category": "variation",
                "name": "feature_variation:x",
                "reason": "feature_has_no_observed_variation",
            }
        ],
    }
    assert result["recovery_eligibility"]["reason"] == LAB_01_RECOVERY_REASON


def test_unavailable_nonblocking_check_preserves_diagnostic_only_recovery_gate() -> None:
    result = _eligibility(
        variation=[eligibility_check("feature_variation:x", True)],
        identifiability=[
            eligibility_check(
                "state_label_identity",
                None,
                reason="latent_state_labels_are_exchangeable",
            )
        ],
    )

    assert result["scientific_eligibility"] == {
        "status": "diagnostic_only",
        "reason": LAB_01_RECOVERY_REASON,
        "blocking_checks": [],
    }


def test_numerically_unavailable_fit_keeps_fit_failure_reason_and_structural_diagnostics() -> None:
    result = _eligibility(
        variation=[
            eligibility_check(
                "feature_variation:x",
                False,
                reason="feature_has_no_observed_variation",
            )
        ],
        identifiability=[eligibility_check("design_rank", True)],
        fit_available=False,
        unavailable_reason="optimizer_nonconvergence",
    )

    assert result["scientific_eligibility"] == {
        "status": "unavailable",
        "reason": "optimizer_nonconvergence",
        "blocking_checks": [
            {
                "category": "variation",
                "name": "feature_variation:x",
                "reason": "feature_has_no_observed_variation",
            }
        ],
    }

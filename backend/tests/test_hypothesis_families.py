import pytest

from prometheus_observatory.hypothesis_families import (
    CorrectionSpec,
    HypothesisMember,
    adjust_family_p_values,
    correction_spec,
    discovery_only_family,
    make_hypothesis_family,
    monte_carlo_plan,
)


def _family(method: str):
    if method == "bh_fdr":
        correction = correction_spec(
            "bh_fdr",
            dependence_assumption="independent_or_positive_regression_dependence",
            dependence_assessment="fixture_reference_family_satisfies_declared_assumption",
        )
    elif method == "none":
        correction = correction_spec("none", justification="fixture carries no discovery claim")
    else:
        correction = correction_spec("holm")
    return make_hypothesis_family(
        family_key=f"trusted-{method}",
        population={"kind": "fixture"},
        test_universe=[
            HypothesisMember(id=f"h{index}", label=f"H{index}")
            for index in range(1, 5)
        ],
        selection_rule="predeclared_fixture",
        statistic="fixture_statistic",
        direction="greater",
        estimand="fixture_estimand",
        null_sampler_version="fixture-null-v1",
        correction=correction,
    )


def test_holm_matches_trusted_reference_values() -> None:
    family = _family("holm")
    adjusted, status = adjust_family_p_values(
        {"h1": 0.01, "h2": 0.04, "h3": 0.03, "h4": 0.002},
        family,
    )

    assert status == "complete"
    assert adjusted["h1"]["adjusted_p"] == pytest.approx(0.03)
    assert adjusted["h2"]["adjusted_p"] == pytest.approx(0.06)
    assert adjusted["h3"]["adjusted_p"] == pytest.approx(0.06)
    assert adjusted["h4"]["adjusted_p"] == pytest.approx(0.008)
    assert all("q_value" not in item for item in adjusted.values())


def test_bh_fdr_matches_trusted_reference_values_and_exposes_q_values() -> None:
    family = _family("bh_fdr")
    adjusted, status = adjust_family_p_values(
        {"h1": 0.01, "h2": 0.04, "h3": 0.03, "h4": 0.002},
        family,
    )

    assert status == "complete"
    assert adjusted["h1"]["q_value"] == pytest.approx(0.02)
    assert adjusted["h2"]["q_value"] == pytest.approx(0.04)
    assert adjusted["h3"]["q_value"] == pytest.approx(0.04)
    assert adjusted["h4"]["q_value"] == pytest.approx(0.008)


def test_unavailable_member_stays_in_holm_multiplicity_denominator() -> None:
    family = _family("holm")
    adjusted, status = adjust_family_p_values(
        {"h1": 0.01, "h2": None, "h3": 0.03, "h4": 0.002},
        family,
    )

    assert status == "unavailable_members_retained_in_family_size"
    assert adjusted["h2"] == {
        "raw_p": None,
        "adjusted_p": None,
        "correction": "holm",
    }
    assert adjusted["h4"]["adjusted_p"] == pytest.approx(0.008)
    assert adjusted["h1"]["adjusted_p"] == pytest.approx(0.03)
    assert adjusted["h3"]["adjusted_p"] == pytest.approx(0.06)


def test_unavailable_member_stays_in_bh_multiplicity_denominator() -> None:
    family = _family("bh_fdr")
    adjusted, status = adjust_family_p_values(
        {"h1": 0.01, "h2": None, "h3": 0.03, "h4": 0.002},
        family,
    )

    assert status == "unavailable_members_retained_in_family_size"
    assert adjusted["h2"]["q_value"] is None
    assert adjusted["h4"]["q_value"] == pytest.approx(0.008)
    assert adjusted["h1"]["q_value"] == pytest.approx(0.02)
    assert adjusted["h3"]["q_value"] == pytest.approx(0.04)


def test_none_correction_disables_discovery_and_promotion_flags() -> None:
    with pytest.raises(ValueError, match="requires an explicit justification"):
        correction_spec("none")
    spec = correction_spec("none", justification="fixture carries no discovery claim")
    assert spec.discovery_flag_policy == "disabled"
    assert spec.promotion_flag_policy == "disabled"

    with pytest.raises(ValueError, match="cannot carry discovery or promotion flags"):
        CorrectionSpec(
            method="none",
            rationale="fixture",
            discovery_flag_policy="eligible",
        )


def test_bh_fdr_requires_recorded_dependence_assessment() -> None:
    with pytest.raises(ValueError, match="dependence assumption and assessment"):
        correction_spec("bh_fdr")


def test_discovery_only_family_is_empty_and_cannot_promote_discoveries() -> None:
    family = discovery_only_family(
        family_key="selected-ranking@1",
        population={"snapshot_id": "snapshot-1"},
        selection_rule="rank observed effects and display the largest",
        blocked_by="selection_aware_null_not_implemented",
    )

    assert family.test_universe == []
    assert family.population["inferential_blocker"] == "selection_aware_null_not_implemented"
    assert family.correction.method == "none"
    assert family.correction.discovery_flag_policy == "disabled"
    assert family.correction.promotion_flag_policy == "disabled"
    assert family.monte_carlo.precision_status == "unavailable"
    assert family.monte_carlo.precision_reason == "empty_hypothesis_family"


def test_monte_carlo_draws_scale_with_family_threshold_and_refuse_silent_cap_weakening() -> None:
    small = monte_carlo_plan(4)
    assert small.execution_draws == 200
    assert small.minimum_attainable_p is not None
    assert small.minimum_attainable_p < 0.005

    larger = monte_carlo_plan(100)
    assert larger.execution_draws == 2000
    assert larger.family_first_step_threshold == pytest.approx(0.0005)
    assert larger.minimum_attainable_p is not None
    assert larger.minimum_attainable_p < larger.family_first_step_threshold

    over_cap = monte_carlo_plan(3000)
    assert over_cap.execution_draws is None
    assert over_cap.precision_status == "unavailable"
    assert over_cap.precision_reason == "requested_precision_exceeds_frozen_draw_cap"

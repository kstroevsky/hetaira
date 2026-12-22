from __future__ import annotations

import pytest

from prometheus_observatory.measurement_uncertainty import (
    REPLY_EDGE_SENSITIVITY_SPECIFICATIONS,
    SensitivitySpecificationResult,
    compare_measurement_specifications,
    domain_record_uncertainty_input,
    probability_status,
    sampling_eligibility,
    uncertainty_contract_payload,
)
from prometheus_observatory.ontology import (
    MeasurementAlternative,
    MeasurementSamplingContract,
    MeasurementSourceIdentity,
    MeasurementUncertaintyInput,
)


def source() -> MeasurementSourceIdentity:
    return MeasurementSourceIdentity(
        object_type="response_candidate",
        object_id="edge-1",
        revision_id="revision-1",
        analysis_run_id="run-1",
    )


@pytest.mark.parametrize(
    "score_semantics",
    [
        "uncalibrated_similarity",
        "pymorphy_rank_score_not_calibrated_probability",
        "rule_evidence_not_probability",
        "source_markup_certainty",
        "human_confirmation_not_probability",
    ],
)
def test_uncalibrated_evidence_never_becomes_probability(score_semantics: str) -> None:
    item = MeasurementUncertaintyInput(
        source=source(),
        validity_state="PROVISIONAL",
        score_semantics=score_semantics,
        raw_score=0.91,
        endpoint_state="ALTERNATIVE_SET",
    )

    assert probability_status(item) == {
        "status": "unavailable",
        "reason": "no_calibrated_probability",
        "score_semantics": score_semantics,
        "raw_score_is_probability": False,
    }
    assert sampling_eligibility(item)["status"] == "unavailable"


def test_calibrated_probability_requires_calibration_identity() -> None:
    with pytest.raises(ValueError, match="calibrated probabilities require"):
        MeasurementUncertaintyInput(
            source=source(),
            validity_state="PROVISIONAL",
            score_semantics="uncalibrated_similarity",
            raw_score=0.75,
            calibrated_probability=0.6,
            endpoint_state="ALTERNATIVE_SET",
        )


def test_domain_review_contract_never_turns_human_confirmation_into_probability() -> None:
    item = domain_record_uncertainty_input(
        source_object_type="outcome_event",
        source_object_id="event-1",
        source_revision_id="revision-1",
        analysis_run_id="run-1",
        artifact_hash="hash-1",
        review={
            "state": "CONFIRMED",
            "reviewer": "reviewer-a",
            "reviewed_at": "2026-01-01T09:00:00+00:00",
            "human_reviewed": True,
        },
        alternatives=[{"status": "rejected", "score": 0.9}],
    )

    assert item.validity_state == "REVIEWED"
    assert item.endpoint_state == "RESOLVED"
    assert item.score_semantics == "human_confirmation_not_probability"
    assert item.calibrated_probability is None
    assert item.alternatives[0].raw_score == pytest.approx(0.9)
    assert item.alternatives[0].calibrated_probability is None
    contract = uncertainty_contract_payload(item)
    assert contract["probability_status"]["status"] == "unavailable"
    assert contract["sampling_eligibility"] == {
        "status": "unavailable",
        "reason": "calibrated_joint_or_conditional_model_unavailable",
    }


def test_domain_dispute_preserves_alternatives_without_sampling_claim() -> None:
    item = domain_record_uncertainty_input(
        source_object_type="knowledge_event",
        source_object_id="event-2",
        review={
            "state": "DISPUTED",
            "reviewer": "reviewer-a",
            "reviewed_at": "2026-01-01T09:00:00+00:00",
            "human_reviewed": True,
        },
        alternatives=[
            {"kind": "POSSIBLE_PRIOR_SOURCE", "message_id": "m1"},
            {"kind": "INDEPENDENT_REINVENTION"},
        ],
    )

    assert item.validity_state == "DISPUTED"
    assert item.endpoint_state == "DISPUTED"
    assert len(item.alternatives) == 2
    assert len({alternative.alternative_id for alternative in item.alternatives}) == 2
    assert sampling_eligibility(item)["status"] == "unavailable"


def test_sampling_requires_legal_correlated_joint_or_conditional_contract() -> None:
    contract = MeasurementSamplingContract(
        model_id="reply-calibration",
        model_version="1.0.0",
        model_kind="conditional",
        legal_state_space_explicit=True,
        mutual_exclusions_explicit=True,
        retains_correlated_choices=True,
        possible_no_link_state_explicit=True,
    )
    item = MeasurementUncertaintyInput(
        source=source(),
        validity_state="PROVISIONAL",
        score_semantics="uncalibrated_similarity",
        raw_score=0.75,
        calibration_identity="reply-calibration@1.0.0",
        alternatives=[
            MeasurementAlternative(
                alternative_id="edge-a",
                value={"target_message_id": "a"},
                calibrated_probability=0.55,
                mutual_exclusion_group="reply-target",
            ),
            MeasurementAlternative(
                alternative_id="edge-b",
                value={"target_message_id": "b"},
                calibrated_probability=0.25,
                mutual_exclusion_group="reply-target",
            ),
            MeasurementAlternative(
                alternative_id="no-link",
                value=None,
                calibrated_probability=0.20,
                mutual_exclusion_group="reply-target",
                no_link_state=True,
            ),
        ],
        endpoint_state="NO_LINK_ALLOWED",
        sampling_contract=contract,
    )

    assert probability_status(item)["status"] == "available"
    eligibility = sampling_eligibility(item)
    assert eligibility["status"] == "eligible"
    assert eligibility["retains_correlated_choices"] is True
    assert eligibility["possible_no_link_state_explicit"] is True


def test_sampling_contract_rejects_independent_edge_style_sampling() -> None:
    with pytest.raises(ValueError, match="sampling contract must preserve"):
        MeasurementUncertaintyInput(
            source=source(),
            validity_state="PROVISIONAL",
            score_semantics="uncalibrated_similarity",
            calibration_identity="reply-calibration@1.0.0",
            calibrated_probability=0.6,
            endpoint_state="ALTERNATIVE_SET",
            sampling_contract=MeasurementSamplingContract(
                model_id="bad-edge-bernoulli",
                model_version="1.0.0",
                model_kind="conditional",
                legal_state_space_explicit=False,
                mutual_exclusions_explicit=False,
                retains_correlated_choices=False,
                possible_no_link_state_explicit=False,
            ),
        )


@pytest.mark.parametrize(
    ("alternatives", "message"),
    [
        (
            [
                MeasurementAlternative(
                    alternative_id="edge-a",
                    value={"target_message_id": "a"},
                    calibrated_probability=0.8,
                    mutual_exclusion_group="reply-target",
                ),
                MeasurementAlternative(
                    alternative_id="no-link",
                    value=None,
                    calibrated_probability=None,
                    mutual_exclusion_group="reply-target",
                    no_link_state=True,
                ),
            ],
            "calibrated probability for every alternative state",
        ),
        (
            [
                MeasurementAlternative(
                    alternative_id="edge-a",
                    value={"target_message_id": "a"},
                    calibrated_probability=0.8,
                ),
                MeasurementAlternative(
                    alternative_id="no-link",
                    value=None,
                    calibrated_probability=0.2,
                    no_link_state=True,
                ),
            ],
            "mutual-exclusion groups",
        ),
        (
            [
                MeasurementAlternative(
                    alternative_id="edge-a",
                    value={"target_message_id": "a"},
                    calibrated_probability=1.0,
                    mutual_exclusion_group="reply-target",
                )
            ],
            "possible no-link alternative",
        ),
    ],
)
def test_sampling_contract_is_verified_against_actual_alternative_states(
    alternatives: list[MeasurementAlternative], message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        MeasurementUncertaintyInput(
            source=source(),
            validity_state="PROVISIONAL",
            score_semantics="calibrated_candidate_model",
            calibration_identity="reply-calibration@1.0.0",
            alternatives=alternatives,
            endpoint_state="NO_LINK_ALLOWED",
            sampling_contract=MeasurementSamplingContract(
                model_id="reply-calibration",
                model_version="1.0.0",
                model_kind="conditional",
                legal_state_space_explicit=True,
                mutual_exclusions_explicit=True,
                retains_correlated_choices=True,
                possible_no_link_state_explicit=True,
            ),
        )


def test_measurement_alternative_ids_are_unique() -> None:
    with pytest.raises(ValueError, match="unique alternative_id"):
        MeasurementUncertaintyInput(
            source=source(),
            validity_state="PROVISIONAL",
            score_semantics="uncalibrated_similarity",
            alternatives=[
                MeasurementAlternative(alternative_id="same", value={"rank": 1}),
                MeasurementAlternative(alternative_id="same", value={"rank": 2}),
            ],
            endpoint_state="ALTERNATIVE_SET",
        )


def test_sensitivity_report_does_not_invent_materiality_or_posterior_interval() -> None:
    report = compare_measurement_specifications(
        [
            SensitivitySpecificationResult(
                specification_id="explicit_native_only",
                status="available",
                metrics={"receiver_reciprocity": 0.18},
            ),
            SensitivitySpecificationResult(
                specification_id="reviewed_edges",
                status="available",
                metrics={"receiver_reciprocity": 0.21},
            ),
            SensitivitySpecificationResult(
                specification_id="alternative_ranking_threshold",
                status="available",
                metrics={"receiver_reciprocity": 0.37},
            ),
            SensitivitySpecificationResult(
                specification_id="disputed_endpoint_sensitivity",
                status="unavailable",
                reason="no_disputed_reviewed_endpoints",
            ),
        ],
        baseline_specification_id="explicit_native_only",
        required_specification_ids=REPLY_EDGE_SENSITIVITY_SPECIFICATIONS,
    )

    comparison = report.metric_comparisons[0]
    assert comparison.minimum == 0.18
    assert comparison.maximum == 0.37
    assert comparison.max_absolute_delta_from_baseline == pytest.approx(0.19)
    assert comparison.material_change is None
    assert comparison.materiality_status == (
        "unavailable_materiality_threshold_not_predeclared"
    )
    assert report.interpretation == "sensitivity_across_alternatives_not_posterior"
    assert report.pooling_policy == "none"
    assert report.uncertainty_components["specification"] == {
        "status": "available",
        "available": 3,
        "failed": 0,
        "unavailable": 1,
        "denominator": 4,
        "required_specifications": [
            "explicit_native_only",
            "reviewed_edges",
            "alternative_ranking_threshold",
            "disputed_endpoint_sensitivity",
        ],
    }


def test_materiality_is_only_evaluated_against_supplied_threshold() -> None:
    report = compare_measurement_specifications(
        [
            SensitivitySpecificationResult(
                specification_id="explicit_native_only",
                status="available",
                metrics={"effect": 0.18},
            ),
            SensitivitySpecificationResult(
                specification_id="reviewed_edges",
                status="available",
                metrics={"effect": 0.21},
            ),
        ],
        baseline_specification_id="explicit_native_only",
        materiality_thresholds={"effect": 0.02},
    )

    comparison = report.metric_comparisons[0]
    assert comparison.material_change is True
    assert comparison.materiality_threshold == 0.02
    assert comparison.materiality_status == "evaluated_against_predeclared_threshold"
    assert report.uncertainty_components["specification"]["required_specifications"] == []


def test_required_sensitivity_specifications_cannot_be_silently_omitted() -> None:
    with pytest.raises(ValueError, match="missing required specifications"):
        compare_measurement_specifications(
            [
                SensitivitySpecificationResult(
                    specification_id="explicit_native_only",
                    status="available",
                    metrics={"effect": 0.18},
                ),
                SensitivitySpecificationResult(
                    specification_id="alternative_ranking_threshold",
                    status="available",
                    metrics={"effect": 0.21},
                ),
            ],
            baseline_specification_id="explicit_native_only",
            required_specification_ids=REPLY_EDGE_SENSITIVITY_SPECIFICATIONS,
        )

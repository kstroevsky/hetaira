from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

from .ontology import MeasurementUncertaintyInput

NON_PROBABILITY_SCORE_SEMANTICS = {
    "uncalibrated_similarity",
    "uncalibrated_heuristic",
    "pymorphy_rank_score_not_calibrated_probability",
    "rule_evidence_not_probability",
    "source_markup_certainty",
    "human_confirmation_not_probability",
}

REPLY_EDGE_SENSITIVITY_SPECIFICATIONS = (
    "explicit_native_only",
    "reviewed_edges",
    "alternative_ranking_threshold",
    "disputed_endpoint_sensitivity",
)


class SensitivitySpecificationResult(BaseModel):
    specification_id: str
    status: Literal["available", "unavailable", "failed"]
    metrics: dict[str, float] = Field(default_factory=dict)
    reason: str | None = None
    uncertainty_input_ids: list[str] = Field(default_factory=list)


class SensitivityMetricComparison(BaseModel):
    metric: str
    baseline_value: float
    available_values: dict[str, float]
    minimum: float
    maximum: float
    max_absolute_delta_from_baseline: float
    materiality_threshold: float | None
    material_change: bool | None
    materiality_status: str


class MeasurementSensitivityReport(BaseModel):
    schema_version: Literal["measurement-sensitivity-report@0.1.0"] = (
        "measurement-sensitivity-report@0.1.0"
    )
    baseline_specification_id: str
    results: list[SensitivitySpecificationResult]
    metric_comparisons: list[SensitivityMetricComparison]
    uncertainty_components: dict[str, Any]
    pooling_policy: Literal["none"] = "none"
    interpretation: Literal["sensitivity_across_alternatives_not_posterior"] = (
        "sensitivity_across_alternatives_not_posterior"
    )


def probability_status(item: MeasurementUncertaintyInput) -> dict[str, Any]:
    has_probability = item.calibrated_probability is not None or any(
        alternative.calibrated_probability is not None for alternative in item.alternatives
    )
    if not has_probability:
        return {
            "status": "unavailable",
            "reason": "no_calibrated_probability",
            "score_semantics": item.score_semantics,
            "raw_score_is_probability": False,
        }
    return {
        "status": "available",
        "calibration_identity": item.calibration_identity,
        "score_semantics": item.score_semantics,
        "raw_score_is_probability": False,
    }


def sampling_eligibility(item: MeasurementUncertaintyInput) -> dict[str, Any]:
    probability = probability_status(item)
    if probability["status"] != "available":
        return {
            "status": "unavailable",
            "reason": "calibrated_joint_or_conditional_model_unavailable",
        }
    contract = item.sampling_contract
    if contract is None:
        return {
            "status": "unavailable",
            "reason": "joint_or_conditional_sampling_contract_unavailable",
        }
    return {
        "status": "eligible",
        "model_id": contract.model_id,
        "model_version": contract.model_version,
        "model_kind": contract.model_kind,
        "legal_state_space_explicit": contract.legal_state_space_explicit,
        "mutual_exclusions_explicit": contract.mutual_exclusions_explicit,
        "retains_correlated_choices": contract.retains_correlated_choices,
        "possible_no_link_state_explicit": contract.possible_no_link_state_explicit,
    }


def compare_measurement_specifications(
    results: list[SensitivitySpecificationResult],
    *,
    baseline_specification_id: str,
    materiality_thresholds: dict[str, float] | None = None,
    uncertainty_inputs: list[MeasurementUncertaintyInput] | None = None,
) -> MeasurementSensitivityReport:
    if not results:
        raise ValueError("at least one sensitivity specification result is required")
    result_ids = [result.specification_id for result in results]
    if len(result_ids) != len(set(result_ids)):
        raise ValueError("sensitivity specification ids must be unique")
    baseline = next(
        (result for result in results if result.specification_id == baseline_specification_id),
        None,
    )
    if baseline is None or baseline.status != "available":
        raise ValueError("baseline sensitivity specification must be available")
    thresholds = materiality_thresholds or {}
    for metric, threshold in thresholds.items():
        if threshold < 0:
            raise ValueError(f"materiality threshold for {metric} must be non-negative")

    comparisons: list[SensitivityMetricComparison] = []
    for metric, baseline_value in sorted(baseline.metrics.items()):
        values = {
            result.specification_id: result.metrics[metric]
            for result in results
            if result.status == "available" and metric in result.metrics
        }
        if not values:
            continue
        threshold = thresholds.get(metric)
        max_delta = max(abs(value - baseline_value) for value in values.values())
        comparisons.append(
            SensitivityMetricComparison(
                metric=metric,
                baseline_value=baseline_value,
                available_values=values,
                minimum=min(values.values()),
                maximum=max(values.values()),
                max_absolute_delta_from_baseline=max_delta,
                materiality_threshold=threshold,
                material_change=max_delta >= threshold if threshold is not None else None,
                materiality_status=(
                    "evaluated_against_predeclared_threshold"
                    if threshold is not None
                    else "unavailable_materiality_threshold_not_predeclared"
                ),
            )
        )

    inputs = uncertainty_inputs or []
    sampling_states = [sampling_eligibility(item) for item in inputs]
    sampling_available = bool(sampling_states) and all(
        state["status"] == "eligible" for state in sampling_states
    )
    return MeasurementSensitivityReport(
        baseline_specification_id=baseline_specification_id,
        results=results,
        metric_comparisons=comparisons,
        uncertainty_components={
            "source_measurement": {
                "status": "available" if inputs else "unavailable",
                "input_count": len(inputs),
                "validity_states": sorted({item.validity_state for item in inputs}),
                "disputed_or_abstained_count": sum(
                    item.validity_state in {"DISPUTED", "ABSTAIN"} for item in inputs
                ),
            },
            "sampling": {
                "status": "available" if sampling_available else "unavailable",
                "reason": (
                    None
                    if sampling_available
                    else "calibrated_joint_or_conditional_sampling_not_available_for_all_inputs"
                ),
                "input_states": sampling_states,
            },
            "specification": {
                "status": "available",
                "available": sum(result.status == "available" for result in results),
                "failed": sum(result.status == "failed" for result in results),
                "unavailable": sum(result.status == "unavailable" for result in results),
                "denominator": len(results),
                "required_reply_edge_specifications": list(
                    REPLY_EDGE_SENSITIVITY_SPECIFICATIONS
                ),
            },
        },
    )

from __future__ import annotations

import hashlib
import json
from typing import Any, Literal

from pydantic import BaseModel, Field

from .models import Annotation, ResponseRelation
from .ontology import (
    MeasurementAlternative,
    MeasurementReviewIdentity,
    MeasurementSourceIdentity,
    MeasurementUncertaintyInput,
)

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


def domain_record_uncertainty_input(
    *,
    source_object_type: str,
    source_object_id: str,
    review: dict[str, Any] | None,
    alternatives: list[dict[str, Any]] | None = None,
    dependencies: list[MeasurementSourceIdentity] | None = None,
    source_revision_id: str | None = None,
    analysis_run_id: str | None = None,
    artifact_hash: str | None = None,
    endpoint_available: bool = True,
    score_semantics: str | None = None,
    raw_score: float | None = None,
) -> MeasurementUncertaintyInput:
    """Map immutable domain-event evidence into the horizontal LAB-03 contract.

    This intentionally does not infer probabilities from human review, deterministic rules,
    alternative ordering, or producer confidence. Calibrated sampling remains unavailable unless
    a separate calibrated joint/conditional model is supplied through the core ontology.
    """

    review_payload = review or {}
    review_state = str(review_payload.get("state", "PROVISIONAL")).upper()
    validity_by_review = {
        "CONFIRMED": "REVIEWED",
        "PROVISIONAL": "PROVISIONAL",
        "DISPUTED": "DISPUTED",
        "REJECTED": "REJECTED",
        "ABSTAIN": "ABSTAIN",
    }
    validity_state = validity_by_review.get(review_state, "PROVISIONAL")
    if review_state == "DISPUTED":
        endpoint_state = "DISPUTED"
    elif review_state == "ABSTAIN":
        endpoint_state = "ABSTAIN"
    elif review_state == "REJECTED" or not endpoint_available:
        endpoint_state = "UNAVAILABLE"
    elif validity_state == "PROVISIONAL" and alternatives:
        endpoint_state = "ALTERNATIVE_SET"
    else:
        endpoint_state = "RESOLVED"

    review_identity = None
    if review_payload.get("human_reviewed"):
        review_identity = MeasurementReviewIdentity(
            review_type=f"embedded_{source_object_type}_review",
            review_id=str(review_payload.get("id") or f"{source_object_id}:review"),
            decision=review_state,
            reviewer=review_payload.get("reviewer"),
            reviewed_at=review_payload.get("reviewed_at"),
        )

    alternative_models: list[MeasurementAlternative] = []
    for index, alternative in enumerate(alternatives or []):
        encoded = json.dumps(
            alternative,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            default=str,
        )
        explicit_id = alternative.get("alternative_id") or alternative.get("id")
        alternative_id = str(explicit_id) if explicit_id else (
            f"{source_object_id}:alternative:{index}:"
            f"{hashlib.sha256(encoded.encode('utf-8')).hexdigest()[:16]}"
        )
        alternative_raw_score = next(
            (
                float(alternative[key])
                for key in ("raw_score", "raw_similarity", "score", "weight")
                if isinstance(alternative.get(key), (int, float))
                and not isinstance(alternative.get(key), bool)
            ),
            None,
        )
        alternative_models.append(
            MeasurementAlternative(
                alternative_id=alternative_id,
                value=alternative,
                raw_score=alternative_raw_score,
                calibrated_probability=None,
                mutual_exclusion_group=(
                    str(alternative["mutual_exclusion_group"])
                    if alternative.get("mutual_exclusion_group")
                    else None
                ),
                no_link_state=bool(alternative.get("no_link_state", False)),
            )
        )

    human_reviewed = bool(review_payload.get("human_reviewed"))
    return MeasurementUncertaintyInput(
        source=MeasurementSourceIdentity(
            object_type=source_object_type,
            object_id=source_object_id,
            revision_id=source_revision_id,
            analysis_run_id=analysis_run_id,
            artifact_hash=artifact_hash,
        ),
        review=review_identity,
        validity_state=validity_state,
        score_semantics=(
            score_semantics
            or (
                "human_confirmation_not_probability"
                if human_reviewed
                else "rule_evidence_not_probability"
            )
        ),
        raw_score=raw_score,
        calibrated_probability=None,
        calibration_identity=None,
        alternatives=alternative_models,
        endpoint_state=endpoint_state,
        dependencies=dependencies or [],
        sampling_contract=None,
    )


def source_native_reply_uncertainty_input(
    *,
    source_message_id: str,
    target_message_id: str,
    source_revision_id: str,
    target_revision_id: str,
    analysis_run_id: str,
) -> MeasurementUncertaintyInput:
    return MeasurementUncertaintyInput(
        source=MeasurementSourceIdentity(
            object_type="source_native_reply_markup",
            object_id=f"{source_message_id}->{target_message_id}",
            revision_id=source_revision_id,
            analysis_run_id=analysis_run_id,
        ),
        validity_state="SOURCE_NATIVE",
        score_semantics="source_markup_certainty",
        raw_score=1.0,
        calibrated_probability=None,
        alternatives=[
            MeasurementAlternative(
                alternative_id=target_message_id,
                value={
                    "target_message_id": target_message_id,
                    "target_revision_id": target_revision_id,
                },
                raw_score=1.0,
            )
        ],
        endpoint_state="RESOLVED",
        dependencies=[
            MeasurementSourceIdentity(
                object_type="message_revision",
                object_id=target_message_id,
                revision_id=target_revision_id,
            )
        ],
    )


def response_candidate_uncertainty_input(
    relation: ResponseRelation,
    annotation: Annotation | None,
    review: dict[str, Any] | None,
) -> MeasurementUncertaintyInput:
    score_semantics = (
        str(annotation.value.get("score_semantics", "uncalibrated_similarity"))
        if annotation is not None
        else "uncalibrated_similarity"
    )
    alternatives: list[MeasurementAlternative] = []
    if annotation is not None:
        for item in annotation.alternatives:
            value = item.get("value", {})
            target_message_id = value.get("target_message_id")
            if not target_message_id:
                continue
            alternatives.append(
                MeasurementAlternative(
                    alternative_id=str(target_message_id),
                    value={
                        "target_message_id": target_message_id,
                        "target_revision_id": value.get("target_revision_id"),
                        "rank": value.get("rank"),
                    },
                    raw_score=(
                        float(value["raw_score"])
                        if isinstance(value.get("raw_score"), (int, float))
                        else None
                    ),
                    calibrated_probability=None,
                    mutual_exclusion_group=f"reply-target:{relation.source_message_id}",
                )
            )
    if not alternatives:
        alternatives.append(
            MeasurementAlternative(
                alternative_id=relation.target_message_id,
                value={
                    "target_message_id": relation.target_message_id,
                    "target_revision_id": relation.target_revision_id,
                    "rank": relation.rank,
                },
                raw_score=relation.confidence,
                mutual_exclusion_group=f"reply-target:{relation.source_message_id}",
            )
        )

    review_identity = None
    if review is not None:
        review_identity = MeasurementReviewIdentity(
            review_type="annotation_review_of_candidate_ranking",
            review_id=str(review["id"]),
            decision=str(review["decision"]),
            reviewer=review.get("reviewer"),
            reviewed_at=review.get("reviewed_at"),
        )

    decision = str(review.get("decision")) if review is not None else None
    if (annotation is not None and annotation.status == "disputed") or decision == "disputed":
        validity_state = "DISPUTED"
        endpoint_state = "DISPUTED"
    elif decision == "rejected":
        validity_state = "REJECTED"
        endpoint_state = "UNAVAILABLE"
    elif decision == "confirmed":
        validity_state = "REVIEWED"
        endpoint_state = "NO_LINK_ALLOWED"
    else:
        validity_state = "PROVISIONAL"
        endpoint_state = "NO_LINK_ALLOWED"

    dependencies = [
        MeasurementSourceIdentity(
            object_type="message_revision",
            object_id=str(alternative.value["target_message_id"]),
            revision_id=alternative.value.get("target_revision_id"),
        )
        for alternative in alternatives
    ]
    return MeasurementUncertaintyInput(
        source=MeasurementSourceIdentity(
            object_type="response_candidate",
            object_id=relation.id,
            revision_id=relation.source_revision_id,
            analysis_run_id=relation.run_id,
        ),
        review=review_identity,
        validity_state=validity_state,
        score_semantics=score_semantics,
        raw_score=relation.confidence,
        calibrated_probability=None,
        alternatives=alternatives,
        endpoint_state=endpoint_state,
        dependencies=dependencies,
        sampling_contract=None,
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
    schema_version: Literal["measurement-sensitivity-report@0.2.0"] = (
        "measurement-sensitivity-report@0.2.0"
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


def uncertainty_contract_payload(item: MeasurementUncertaintyInput) -> dict[str, Any]:
    return {
        "measurement_uncertainty": item.model_dump(mode="json"),
        "probability_status": probability_status(item),
        "sampling_eligibility": sampling_eligibility(item),
    }


def compare_measurement_specifications(
    results: list[SensitivitySpecificationResult],
    *,
    baseline_specification_id: str,
    materiality_thresholds: dict[str, float] | None = None,
    uncertainty_inputs: list[MeasurementUncertaintyInput] | None = None,
    required_specification_ids: tuple[str, ...] | None = None,
) -> MeasurementSensitivityReport:
    if not results:
        raise ValueError("at least one sensitivity specification result is required")
    result_ids = [result.specification_id for result in results]
    if len(result_ids) != len(set(result_ids)):
        raise ValueError("sensitivity specification ids must be unique")
    required_ids = required_specification_ids or ()
    missing_required = sorted(set(required_ids) - set(result_ids))
    if missing_required:
        raise ValueError(
            "sensitivity comparison is missing required specifications: "
            + ", ".join(missing_required)
        )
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
                "required_specifications": list(required_ids),
            },
        },
    )

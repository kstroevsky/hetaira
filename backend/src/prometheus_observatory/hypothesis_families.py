from __future__ import annotations

import hashlib
import json
import math
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator

HYPOTHESIS_FAMILY_SCHEMA = "hetaira.hypothesis-family.v1"
DEFAULT_DECISION_LEVEL = 0.05
DEFAULT_REQUESTED_P_RESOLUTION = 0.005
DEFAULT_MIN_DRAWS = 200
DEFAULT_MAX_DRAWS = 50_000
DEFAULT_BASE_SEED = 42
DEFAULT_PROPOSAL_MULTIPLIER = 100
DEFAULT_MIN_PROPOSAL_CAP = 100_000


class HypothesisMember(BaseModel):
    id: str
    label: str
    metadata: dict[str, Any] = Field(default_factory=dict)


class CorrectionSpec(BaseModel):
    method: Literal["holm", "bh_fdr", "none"]
    rationale: str
    dependence_assumption: str | None = None
    dependence_assessment: str | None = None
    discovery_flag_policy: Literal["eligible", "disabled"] = "disabled"
    promotion_flag_policy: Literal["eligible", "disabled"] = "disabled"

    @model_validator(mode="after")
    def validate_contract(self) -> CorrectionSpec:
        if self.method == "bh_fdr" and (
            not self.dependence_assumption or not self.dependence_assessment
        ):
            raise ValueError("bh_fdr requires dependence assumption and assessment")
        if self.method == "none" and (
            self.discovery_flag_policy != "disabled"
            or self.promotion_flag_policy != "disabled"
        ):
            raise ValueError("uncorrected families cannot carry discovery or promotion flags")
        if self.method == "none" and not self.rationale.strip():
            raise ValueError("uncorrected families require a justification")
        return self


class MonteCarloPlan(BaseModel):
    decision_level: float
    requested_p_resolution: float
    family_first_step_threshold: float | None
    target_min_attainable_p: float | None
    requested_draws: int
    execution_draws: int | None
    draw_cap: int
    minimum_attainable_p: float | None
    proposal_cap: int | None
    seed_schedule: list[int]
    precision_status: Literal["ready", "unavailable"]
    precision_reason: str | None = None


class HypothesisFamily(BaseModel):
    schema_version: str = HYPOTHESIS_FAMILY_SCHEMA
    id: str
    family_key: str
    population: dict[str, Any]
    test_universe: list[HypothesisMember]
    selection_rule: str
    statistic: str
    direction: str
    estimand: str
    null_sampler_version: str
    monte_carlo: MonteCarloPlan
    correction: CorrectionSpec


def correction_spec(
    method: Literal["holm", "bh_fdr", "none"],
    *,
    justification: str | None = None,
    dependence_assumption: str | None = None,
    dependence_assessment: str | None = None,
) -> CorrectionSpec:
    if method == "holm":
        return CorrectionSpec(
            method="holm",
            rationale=(
                "Dependent tests share events and receiver totals; Holm controls familywise error "
                "without requiring independence or positive dependence."
            ),
            dependence_assumption="arbitrary_dependence_supported",
            dependence_assessment="tests_share_events_and_null_worlds",
        )
    if method == "bh_fdr":
        if not dependence_assumption or not dependence_assessment:
            raise ValueError("bh_fdr requires an explicit dependence assumption and assessment")
        return CorrectionSpec(
            method="bh_fdr",
            rationale=(
                justification
                or "Exploratory FDR control under the explicitly assessed dependence contract."
            ),
            dependence_assumption=dependence_assumption,
            dependence_assessment=dependence_assessment,
            discovery_flag_policy="eligible",
        )
    if not justification or not justification.strip():
        raise ValueError("none correction requires an explicit justification")
    return CorrectionSpec(
        method="none",
        rationale=justification,
    )


def monte_carlo_plan(
    family_size: int,
    *,
    decision_level: float = DEFAULT_DECISION_LEVEL,
    requested_p_resolution: float = DEFAULT_REQUESTED_P_RESOLUTION,
    min_draws: int = DEFAULT_MIN_DRAWS,
    max_draws: int = DEFAULT_MAX_DRAWS,
    base_seed: int = DEFAULT_BASE_SEED,
) -> MonteCarloPlan:
    if family_size < 0:
        raise ValueError("family_size cannot be negative")
    if not 0 < decision_level < 1:
        raise ValueError("decision_level must be between 0 and 1")
    if not 0 < requested_p_resolution < 1:
        raise ValueError("requested_p_resolution must be between 0 and 1")
    if min_draws < 1 or max_draws < min_draws:
        raise ValueError("draw bounds are invalid")

    if family_size == 0:
        return MonteCarloPlan(
            decision_level=decision_level,
            requested_p_resolution=requested_p_resolution,
            family_first_step_threshold=None,
            target_min_attainable_p=None,
            requested_draws=0,
            execution_draws=None,
            draw_cap=max_draws,
            minimum_attainable_p=None,
            proposal_cap=None,
            seed_schedule=[base_seed],
            precision_status="unavailable",
            precision_reason="empty_hypothesis_family",
        )

    first_step_threshold = decision_level / family_size
    target_resolution = min(requested_p_resolution, first_step_threshold)
    requested_draws = max(min_draws, math.ceil(1 / target_resolution))
    minimum_attainable_p = 1 / (requested_draws + 1)
    if requested_draws > max_draws:
        return MonteCarloPlan(
            decision_level=decision_level,
            requested_p_resolution=requested_p_resolution,
            family_first_step_threshold=first_step_threshold,
            target_min_attainable_p=target_resolution,
            requested_draws=requested_draws,
            execution_draws=None,
            draw_cap=max_draws,
            minimum_attainable_p=minimum_attainable_p,
            proposal_cap=None,
            seed_schedule=[base_seed],
            precision_status="unavailable",
            precision_reason="requested_precision_exceeds_frozen_draw_cap",
        )

    return MonteCarloPlan(
        decision_level=decision_level,
        requested_p_resolution=requested_p_resolution,
        family_first_step_threshold=first_step_threshold,
        target_min_attainable_p=target_resolution,
        requested_draws=requested_draws,
        execution_draws=requested_draws,
        draw_cap=max_draws,
        minimum_attainable_p=minimum_attainable_p,
        proposal_cap=max(
            DEFAULT_MIN_PROPOSAL_CAP,
            requested_draws * DEFAULT_PROPOSAL_MULTIPLIER,
        ),
        seed_schedule=[base_seed],
        precision_status="ready",
    )


def make_hypothesis_family(
    *,
    family_key: str,
    population: dict[str, Any],
    test_universe: list[HypothesisMember],
    selection_rule: str,
    statistic: str,
    direction: str,
    estimand: str,
    null_sampler_version: str,
    correction: CorrectionSpec,
    decision_level: float = DEFAULT_DECISION_LEVEL,
    requested_p_resolution: float = DEFAULT_REQUESTED_P_RESOLUTION,
) -> HypothesisFamily:
    ordered_universe = sorted(test_universe, key=lambda item: item.id)
    monte_carlo = monte_carlo_plan(
        len(ordered_universe),
        decision_level=decision_level,
        requested_p_resolution=requested_p_resolution,
    )
    identity_payload = {
        "schema_version": HYPOTHESIS_FAMILY_SCHEMA,
        "family_key": family_key,
        "population": population,
        "test_universe": [item.model_dump(mode="json") for item in ordered_universe],
        "selection_rule": selection_rule,
        "statistic": statistic,
        "direction": direction,
        "estimand": estimand,
        "null_sampler_version": null_sampler_version,
        "monte_carlo": monte_carlo.model_dump(mode="json"),
        "correction": correction.model_dump(mode="json"),
    }
    encoded = json.dumps(
        identity_payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode()
    return HypothesisFamily(
        id=hashlib.sha256(encoded).hexdigest(),
        **identity_payload,
    )


def discovery_only_family(
    *,
    family_key: str,
    population: dict[str, Any],
    selection_rule: str,
    blocked_by: str,
    statistic: str = "not_evaluated_until_selection_aware_family_is_registered",
    direction: str = "not_applicable",
    estimand: str = "not_registered",
    justification: str = (
        "Current output is outcome-selected descriptive discovery only; no raw or adjusted "
        "significance claim, discovery flag, or promotion flag is permitted."
    ),
) -> HypothesisFamily:
    """Declare an empty inferential family for an outcome-selected discovery surface."""
    return make_hypothesis_family(
        family_key=family_key,
        population={**population, "inferential_blocker": blocked_by},
        test_universe=[],
        selection_rule=selection_rule,
        statistic=statistic,
        direction=direction,
        estimand=estimand,
        null_sampler_version=blocked_by,
        correction=correction_spec("none", justification=justification),
    )


def adjust_family_p_values(
    raw_p_by_member: dict[str, float | None],
    family: HypothesisFamily,
) -> tuple[dict[str, dict[str, Any]], str]:
    member_ids = [member.id for member in family.test_universe]
    unknown = set(raw_p_by_member) - set(member_ids)
    if unknown:
        raise ValueError(f"p-values supplied for unknown family members: {sorted(unknown)}")

    raw = {member_id: raw_p_by_member.get(member_id) for member_id in member_ids}
    for value in raw.values():
        if value is not None and not 0 <= value <= 1:
            raise ValueError("p-values must be between 0 and 1")

    family_size = len(member_ids)
    valid = sorted(
        ((member_id, value) for member_id, value in raw.items() if value is not None),
        key=lambda item: (item[1], item[0]),
    )
    adjusted: dict[str, float] = {}
    method = family.correction.method
    if method == "holm":
        running = 0.0
        for rank, (member_id, value) in enumerate(valid, start=1):
            running = max(running, min(1.0, value * (family_size - rank + 1)))
            adjusted[member_id] = running
    elif method == "bh_fdr":
        running = 1.0
        for rank in range(len(valid), 0, -1):
            member_id, value = valid[rank - 1]
            running = min(running, min(1.0, value * family_size / rank))
            adjusted[member_id] = running
    else:
        adjusted = {member_id: value for member_id, value in valid}

    correction_status = (
        "complete"
        if len(valid) == family_size
        else "unavailable_members_retained_in_family_size"
    )
    output: dict[str, dict[str, Any]] = {}
    for member_id in member_ids:
        value = raw[member_id]
        fields: dict[str, Any] = {
            "raw_p": value,
            "adjusted_p": adjusted.get(member_id),
            "correction": method,
        }
        if method == "bh_fdr":
            fields["q_value"] = adjusted.get(member_id)
        output[member_id] = fields
    return output, correction_status

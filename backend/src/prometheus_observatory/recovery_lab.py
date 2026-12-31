from __future__ import annotations

import hashlib
import json
import math
import time
from collections import Counter
from datetime import UTC, datetime, timedelta
from typing import Any

import numpy as np
from scipy.optimize import linear_sum_assignment
from sklearn.metrics import adjusted_rand_score
from sqlalchemy import select
from sqlalchemy.orm import Session

from .analysis_resources import AnalysisResourceService
from .hypothesis_families import DEFAULT_DECISION_LEVEL
from .interaction_dynamics import (
    ANALYSIS_VERSION as INTERACTION_ANALYSIS_VERSION,
)
from .interaction_dynamics import (
    InteractionDynamicsService,
)
from .models import (
    AnalysisRun,
    AnalysisTask,
    Corpus,
    CorpusSnapshot,
    DependencyFingerprint,
    DerivationEdge,
    OpportunitySet,
    RecoveryReport,
    RiskSet,
    SimulationRun,
    SimulationScenario,
    new_id,
    now_utc,
)
from .network_sequence import (
    ANALYSIS_VERSION as NETWORK_ANALYSIS_VERSION,
)
from .network_sequence import (
    NetworkSequenceService,
)
from .null_models import RECEIVER_NULL_VERSION
from .semantic_state import (
    ANALYSIS_VERSION as SEMANTIC_ANALYSIS_VERSION,
)
from .semantic_state import (
    SEMANTIC_WINDOW_RECOVERY_ENGINE,
    STATE_FEATURES,
    SemanticStateService,
)
from .statistical_synthesis import (
    ANALYSIS_VERSION as STATISTICAL_ANALYSIS_VERSION,
)
from .statistical_synthesis import (
    StatisticalSynthesisService,
)

LABORATORY_VERSION = "recovery-lab@0.3.0"
SCENARIO_VERSION = "recovery-scenario@0.2.0"
COMMUNITY_SCENARIO_VERSION = "community-recovery-scenario@0.3.0"
REPORT_VERSION = "recovery-report@0.2.0"
CONTRACT_VERSION = "recovery-contract@0.3.0"
DEVELOPMENT_GRID_VERSION = "recovery-development-grid@0.1.0"
HELD_OUT_MANIFEST_VERSION = "recovery-held-out-manifest@0.1.0"
DEVELOPMENT = "DEVELOPMENT"
HELD_OUT_EVALUATION = "HELD_OUT_EVALUATION"


def _template(
    engine: str,
    *,
    conditions: list[str],
    dgp: dict[str, Any],
    observation: dict[str, Any],
    estimator: dict[str, Any],
    truth: dict[str, Any],
    repetitions: int = 8,
    scenario_version: str = SCENARIO_VERSION,
) -> dict[str, Any]:
    return {
        "engine": engine,
        "scenario_version": scenario_version,
        "conditions": conditions,
        "dgp_parameters": dgp,
        "observation_process": observation,
        "estimator_configuration": estimator,
        "truth": truth,
        "repetitions": repetitions,
    }


def _effective_input_from_dgp(
    dgp_parameters: dict[str, Any], repetitions: int
) -> tuple[int, str]:
    left_messages = dgp_parameters.get("left_distinct_messages")
    right_messages = dgp_parameters.get("right_distinct_messages")
    if (
        isinstance(left_messages, int)
        and not isinstance(left_messages, bool)
        and left_messages > 0
        and isinstance(right_messages, int)
        and not isinstance(right_messages, bool)
        and right_messages > 0
    ):
        return (
            (left_messages + right_messages) * repetitions,
            "synthetic_left_right_distinct_messages_times_declared_repetitions",
        )
    for key in (
        "event_count",
        "sample_size",
        "time_points",
        "actors",
    ):
        value = dgp_parameters.get(key)
        if isinstance(value, int) and not isinstance(value, bool) and value > 0:
            return (
                value * repetitions,
                f"synthetic_{key}_times_declared_repetitions",
            )
    return repetitions, "declared_repetitions_without_materialized_dgp_count"


def _scenario_effective_input(scenario: SimulationScenario) -> tuple[int, str]:
    return _effective_input_from_dgp(scenario.dgp_parameters, scenario.repetitions)


REFERENCE_SCENARIOS: dict[str, dict[str, Any]] = {
    "receiver-choice-stationary": _template(
        "receiver_choice",
        conditions=["no_effect", "stationary", "irregular_gaps"],
        dgp={
            "actors": 4,
            "event_count": 72,
            "mean_gap_minutes": 37.0,
            "coefficients": {
                "repetition": 0.0,
                "reciprocity": 0.0,
                "receiver_popularity": 0.0,
                "dyad_recency_24h": 0.0,
            },
        },
        observation={
            "missed_event_probability": 0.0,
            "spurious_event_probability": 0.0,
            "actor_churn_after_event": None,
        },
        estimator={
            "method": "sender_conditioned_relational_event_receiver_choice_regularized_fit",
            "analysis_version": INTERACTION_ANALYSIS_VERSION,
        },
        truth={
            "coefficients": {
                "repetition": 0.0,
                "reciprocity": 0.0,
                "receiver_popularity": 0.0,
                "dyad_recency_24h": 0.0,
            }
        },
    ),
    "receiver-choice-weak-observation-error": _template(
        "receiver_choice",
        conditions=[
            "weak_effects",
            "actor_churn",
            "misspecification",
            "spurious_missed_relational_events",
        ],
        dgp={
            "actors": 5,
            "event_count": 96,
            "mean_gap_minutes": 31.0,
            "coefficients": {
                "repetition": 0.45,
                "reciprocity": 0.35,
                "receiver_popularity": 0.2,
                "dyad_recency_24h": 0.25,
            },
        },
        observation={
            "missed_event_probability": 0.08,
            "spurious_event_probability": 0.04,
            "actor_churn_after_event": 58,
        },
        estimator={
            "method": "sender_conditioned_relational_event_receiver_choice_regularized_fit",
            "analysis_version": INTERACTION_ANALYSIS_VERSION,
        },
        truth={
            "coefficients": {
                "repetition": 0.45,
                "reciprocity": 0.35,
                "receiver_popularity": 0.2,
                "dyad_recency_24h": 0.25,
            }
        },
    ),
    "receiver-choice-short-history": _template(
        "receiver_choice",
        conditions=["short_histories"],
        dgp={
            "actors": 4,
            "event_count": 8,
            "mean_gap_minutes": 20.0,
            "coefficients": {
                "repetition": 0.3,
                "reciprocity": 0.2,
                "receiver_popularity": 0.1,
                "dyad_recency_24h": 0.1,
            },
        },
        observation={
            "missed_event_probability": 0.0,
            "spurious_event_probability": 0.0,
            "actor_churn_after_event": None,
        },
        estimator={
            "method": "sender_conditioned_relational_event_receiver_choice_regularized_fit",
            "analysis_version": INTERACTION_ANALYSIS_VERSION,
        },
        truth={"expected_status": "withheld_by_legacy_computational_guard"},
        repetitions=4,
    ),
    "survival-independent-censoring": _template(
        "survival",
        conditions=["stationary", "irregular_gaps"],
        dgp={"sample_size": 120, "exponential_scale_minutes": 90.0},
        observation={
            "censoring": "independent_exponential",
            "censor_scale_minutes": 220.0,
            "informative_selection": False,
        },
        estimator={
            "method": "kaplan_meier_greenwood_log_log",
            "analysis_version": INTERACTION_ANALYSIS_VERSION,
        },
        truth={"median_minutes": 90.0 * math.log(2)},
    ),
    "survival-informative-truncation": _template(
        "survival",
        conditions=["informative_truncation_missingness", "misspecification"],
        dgp={"sample_size": 140, "exponential_scale_minutes": 90.0},
        observation={
            "censoring": "outcome_dependent",
            "censor_scale_minutes": 180.0,
            "informative_selection": True,
            "long_duration_keep_probability": 0.55,
        },
        estimator={
            "method": "kaplan_meier_greenwood_log_log",
            "analysis_version": INTERACTION_ANALYSIS_VERSION,
        },
        truth={"median_minutes": 90.0 * math.log(2)},
    ),
    "survival-short-history": _template(
        "survival",
        conditions=["short_histories"],
        dgp={"sample_size": 5, "exponential_scale_minutes": 90.0},
        observation={
            "censoring": "independent_exponential",
            "censor_scale_minutes": 120.0,
            "informative_selection": False,
        },
        estimator={
            "method": "kaplan_meier_greenwood_log_log",
            "analysis_version": INTERACTION_ANALYSIS_VERSION,
        },
        truth={"median_minutes": 90.0 * math.log(2)},
        repetitions=4,
    ),
    "change-point-stationary": _template(
        "change_point",
        conditions=["no_effect", "stationary"],
        dgp={"time_points": 24, "baseline": 20.0, "shift": 0.0, "noise_sd": 2.0},
        observation={"unknown_missing_indices": [], "calendar_gap_after_index": None},
        estimator={
            "methods": ["binary_segmentation_sse", "cusum_max_deviation"],
            "analysis_version": SEMANTIC_ANALYSIS_VERSION,
            "null_sampler": "calendar-block-permutation@0.1.0",
            "decision_level": DEFAULT_DECISION_LEVEL,
            "minimum_segment_length": 2,
        },
        truth={"change_index": None},
    ),
    "change-point-weak-shift": _template(
        "change_point",
        conditions=["weak_effects"],
        dgp={
            "time_points": 24,
            "baseline": 20.0,
            "shift": 2.0,
            "noise_sd": 2.5,
            "change_index": 12,
        },
        observation={"unknown_missing_indices": [], "calendar_gap_after_index": None},
        estimator={
            "methods": ["binary_segmentation_sse", "cusum_max_deviation"],
            "analysis_version": SEMANTIC_ANALYSIS_VERSION,
            "null_sampler": "calendar-block-permutation@0.1.0",
            "decision_level": DEFAULT_DECISION_LEVEL,
            "minimum_segment_length": 2,
        },
        truth={"change_index": 12},
    ),
    "change-point-calendar-gap": _template(
        "change_point",
        conditions=["irregular_gaps"],
        dgp={
            "time_points": 18,
            "baseline": 20.0,
            "shift": 3.0,
            "noise_sd": 2.0,
            "change_index": 9,
        },
        observation={"unknown_missing_indices": [], "calendar_gap_after_index": 8},
        estimator={
            "methods": ["binary_segmentation_sse", "cusum_max_deviation"],
            "analysis_version": SEMANTIC_ANALYSIS_VERSION,
            "null_sampler": "calendar-block-permutation@0.1.0",
            "decision_level": DEFAULT_DECISION_LEVEL,
            "minimum_segment_length": 2,
        },
        truth={"expected_status": "unavailable_with_explicit_calendar_gap"},
        repetitions=4,
    ),
    "change-point-unknown-missingness": _template(
        "change_point",
        conditions=["informative_truncation_missingness"],
        dgp={
            "time_points": 18,
            "baseline": 20.0,
            "shift": 3.0,
            "noise_sd": 2.0,
            "change_index": 9,
        },
        observation={"unknown_missing_indices": [8, 9], "calendar_gap_after_index": None},
        estimator={
            "methods": ["binary_segmentation_sse", "cusum_max_deviation"],
            "analysis_version": SEMANTIC_ANALYSIS_VERSION,
            "inferential_threshold": None,
        },
        truth={"change_index": 9},
        repetitions=4,
    ),
    "hmm-stationary-one-state": _template(
        "hmm",
        conditions=["no_effect", "stationary", "misspecification"],
        dgp={
            "time_points": 24,
            "state_count": 1,
            "noise_sd": 1.0,
            "mean_separation": 0.0,
            "transition_stay_probability": 1.0,
        },
        observation={"missing_time_points": []},
        estimator={
            "method": "one_two_three_state_diagonal_gaussian_comparison",
            "state_counts": [1, 2, 3],
            "multiple_initializations": True,
            "chronological_holdout": True,
            "block_bootstrap_label_alignment": True,
            "analysis_version": SEMANTIC_ANALYSIS_VERSION,
        },
        truth={"state_count": 1},
    ),
    "hmm-two-state-weak": _template(
        "hmm",
        conditions=["weak_effects"],
        dgp={
            "time_points": 36,
            "state_count": 2,
            "noise_sd": 1.0,
            "mean_separation": 0.65,
            "transition_stay_probability": 0.85,
        },
        observation={"missing_time_points": []},
        estimator={
            "method": "one_two_three_state_diagonal_gaussian_comparison",
            "state_counts": [1, 2, 3],
            "multiple_initializations": True,
            "chronological_holdout": True,
            "block_bootstrap_label_alignment": True,
            "analysis_version": SEMANTIC_ANALYSIS_VERSION,
        },
        truth={"state_count": 2},
    ),
    "hmm-short-history": _template(
        "hmm",
        conditions=["short_histories"],
        dgp={
            "time_points": 5,
            "state_count": 2,
            "noise_sd": 1.0,
            "mean_separation": 1.0,
            "transition_stay_probability": 0.8,
        },
        observation={"missing_time_points": []},
        estimator={
            "method": "one_two_three_state_diagonal_gaussian_comparison",
            "state_counts": [1, 2, 3],
            "multiple_initializations": True,
            "chronological_holdout": True,
            "block_bootstrap_label_alignment": True,
            "analysis_version": SEMANTIC_ANALYSIS_VERSION,
        },
        truth={"expected_status": "withheld_by_legacy_computational_guard"},
        repetitions=4,
    ),
    "receiver-null-exchangeable": _template(
        "receiver_null",
        conditions=["no_effect", "stationary"],
        dgp={"event_count": 48, "preferred_receiver_probability": 0.5},
        observation={"missed_event_probability": 0.0},
        estimator={
            "method": RECEIVER_NULL_VERSION,
            "analysis_version": STATISTICAL_ANALYSIS_VERSION,
            "familywise_decision_level": DEFAULT_DECISION_LEVEL,
        },
        truth={"effect": "none"},
    ),
    "receiver-null-sender-association": _template(
        "receiver_null",
        conditions=["weak_effects"],
        dgp={"event_count": 48, "preferred_receiver_probability": 0.72},
        observation={"missed_event_probability": 0.0},
        estimator={
            "method": RECEIVER_NULL_VERSION,
            "analysis_version": STATISTICAL_ANALYSIS_VERSION,
            "familywise_decision_level": DEFAULT_DECISION_LEVEL,
        },
        truth={
            "effect": "sender_receiver_association",
            "target_dyads": [["s1", "r1"], ["s2", "r2"]],
        },
    ),
    "community-planted-churn": _template(
        "community",
        conditions=["actor_churn", "weak_effects", "irregular_gaps"],
        dgp={
            "actors": 10,
            "communities": 2,
            "within_weight_mean": 4.5,
            "between_weight_mean": 0.8,
        },
        observation={"actor_dropout_probability": 0.12},
        estimator={
            "method": "leiden_modularity",
            "analysis_version": NETWORK_ANALYSIS_VERSION,
            "lineage_overlap_metric": "jaccard",
            "lineage_overlap_fraction_candidates": [0.25, 0.5, 0.75],
            "resolution_candidates": [0.5, 1.0, 1.5],
        },
        truth={"community_assignment": "first_half_vs_second_half"},
        scenario_version=COMMUNITY_SCENARIO_VERSION,
    ),
    "semantic-apd-stationary-adequate": _template(
        SEMANTIC_WINDOW_RECOVERY_ENGINE,
        conditions=["stationary", "no_effect"],
        dgp={
            "left_occurrences": 24,
            "right_occurrences": 24,
            "left_distinct_messages": 16,
            "right_distinct_messages": 16,
            "left_distinct_participants": 4,
            "right_distinct_participants": 4,
            "left_prototype_probabilities": [0.75, 0.25],
            "right_prototype_probabilities": [0.75, 0.25],
        },
        observation={"message_vectors_missing_probability": 0.0},
        estimator={
            "method": "bounded_exact_pairwise_cosine",
            "analysis_version": SEMANTIC_ANALYSIS_VERSION,
            "vector_unit": "distinct_message_containing_term",
        },
        truth={"expected_average_pairwise_cosine_distance": 0.375},
    ),
    "semantic-apd-shift-adequate": _template(
        SEMANTIC_WINDOW_RECOVERY_ENGINE,
        conditions=["weak_effects"],
        dgp={
            "left_occurrences": 24,
            "right_occurrences": 24,
            "left_distinct_messages": 16,
            "right_distinct_messages": 16,
            "left_distinct_participants": 4,
            "right_distinct_participants": 4,
            "left_prototype_probabilities": [0.8, 0.2],
            "right_prototype_probabilities": [0.3, 0.7],
        },
        observation={"message_vectors_missing_probability": 0.0},
        estimator={
            "method": "bounded_exact_pairwise_cosine",
            "analysis_version": SEMANTIC_ANALYSIS_VERSION,
            "vector_unit": "distinct_message_containing_term",
        },
        truth={"expected_average_pairwise_cosine_distance": 0.62},
    ),
    "semantic-apd-sparse-support": _template(
        SEMANTIC_WINDOW_RECOVERY_ENGINE,
        conditions=["short_histories"],
        dgp={
            "left_occurrences": 4,
            "right_occurrences": 3,
            "left_distinct_messages": 3,
            "right_distinct_messages": 2,
            "left_distinct_participants": 2,
            "right_distinct_participants": 1,
            "left_prototype_probabilities": [0.8, 0.2],
            "right_prototype_probabilities": [0.3, 0.7],
        },
        observation={"message_vectors_missing_probability": 0.0},
        estimator={
            "method": "bounded_exact_pairwise_cosine",
            "analysis_version": SEMANTIC_ANALYSIS_VERSION,
            "vector_unit": "distinct_message_containing_term",
        },
        truth={"expected_average_pairwise_cosine_distance": 0.62},
    ),
    "hawkes-fitted-model-required": _template(
        "hawkes_timing",
        conditions=["deferred_engine"],
        dgp={"timing_process": "not_executed_without_fitted_hawkes_estimator"},
        observation={"status": "not_applicable"},
        estimator={
            "method": "unavailable",
            "current_baseline": "exponential_excitation_moment_baseline",
            "analysis_version": NETWORK_ANALYSIS_VERSION,
        },
        truth={"status": "not_generated"},
        repetitions=1,
    ),
}


def _template_manifest_identity(template_id: str, template: dict[str, Any]) -> dict[str, Any]:
    return {
        "template_id": template_id,
        "scenario_version": template["scenario_version"],
        "engine": template["engine"],
        "conditions": template["conditions"],
        "dgp_parameters": template["dgp_parameters"],
        "observation_process": template["observation_process"],
        "estimator_configuration": template["estimator_configuration"],
        "truth": template["truth"],
        "repetitions": template["repetitions"],
    }


def _template_manifest_hash(template_id: str, template: dict[str, Any]) -> str:
    return _canonical_hash(_template_manifest_identity(template_id, template))


def _engine_reference_template_ids(engine: str) -> list[str]:
    return sorted(
        template_id
        for template_id, template in REFERENCE_SCENARIOS.items()
        if template["engine"] == engine
    )


class RecoveryLabService:
    def __init__(self, session: Session) -> None:
        self.session = session

    @staticmethod
    def templates() -> list[dict[str, Any]]:
        return [
            {
                "id": template_id,
                "engine": spec["engine"],
                "scenario_version": spec["scenario_version"],
                "conditions": spec["conditions"],
                "dgp_parameters": spec["dgp_parameters"],
                "observation_process": spec["observation_process"],
                "estimator_configuration": spec["estimator_configuration"],
                "truth": spec["truth"],
                "repetitions": spec["repetitions"],
                "template_manifest_hash": _template_manifest_hash(template_id, spec),
                "engine_reference_grid": _engine_reference_template_ids(spec["engine"]),
                "development_seed_schedule": _seed_schedule(
                    template_id, DEVELOPMENT, spec["scenario_version"], spec["repetitions"]
                ),
                "held_out_seed_schedule_hash": _canonical_hash(
                    _seed_schedule(
                        template_id,
                        HELD_OUT_EVALUATION,
                        spec["scenario_version"],
                        spec["repetitions"],
                    )
                ),
                "held_out_seed_values_exposed": False,
            }
            for template_id, spec in sorted(REFERENCE_SCENARIOS.items())
        ]

    def template_preflights(self, corpus_id: str) -> dict[str, dict[str, Any]]:
        snapshot = self._snapshot(corpus_id, None)
        resource_service = AnalysisResourceService(self.session)
        return {
            template_id: resource_service.preflight(
                snapshot,
                "recovery-laboratory",
                effective_input_count=effective_input_count,
                effective_input_unit="synthetic_work_units",
                effective_input_basis=effective_input_basis,
            )
            for template_id, template in sorted(REFERENCE_SCENARIOS.items())
            for effective_input_count, effective_input_basis in [
                _effective_input_from_dgp(
                    template["dgp_parameters"],
                    template["repetitions"],
                )
            ]
        }

    def run_template(
        self,
        corpus_id: str,
        template_id: str,
        *,
        manifest_role: str = DEVELOPMENT,
        snapshot_id: str | None = None,
    ) -> RecoveryReport:
        if manifest_role == HELD_OUT_EVALUATION:
            raise ValueError(
                "held-out recovery scenarios must be evaluated through the frozen engine manifest"
            )
        return self._run_template_member(
            corpus_id,
            template_id,
            manifest_role=manifest_role,
            snapshot_id=snapshot_id,
            recovery_contract_report_id=None,
            held_out_manifest_hash=None,
        )

    def _run_template_member(
        self,
        corpus_id: str,
        template_id: str,
        *,
        manifest_role: str,
        snapshot_id: str | None,
        recovery_contract_report_id: str | None,
        held_out_manifest_hash: str | None,
    ) -> RecoveryReport:
        if manifest_role not in {DEVELOPMENT, HELD_OUT_EVALUATION}:
            raise ValueError("manifest_role must be DEVELOPMENT or HELD_OUT_EVALUATION")
        if manifest_role == HELD_OUT_EVALUATION and not held_out_manifest_hash:
            raise ValueError("held-out member execution requires a frozen manifest identity")
        template = REFERENCE_SCENARIOS.get(template_id)
        if template is None:
            raise LookupError("recovery scenario template not found")
        snapshot = self._snapshot(corpus_id, snapshot_id)
        contract = self._validated_contract(
            corpus_id,
            template["engine"],
            manifest_role,
            recovery_contract_report_id,
        )
        scenario = self._register_template(snapshot, template_id, template, manifest_role)
        existing = self.session.scalar(
            select(SimulationRun).where(
                SimulationRun.scenario_id == scenario.id,
                SimulationRun.laboratory_version == LABORATORY_VERSION,
            )
        )
        if existing is not None:
            existing_analysis_run = self.session.get(AnalysisRun, existing.analysis_run_id)
            expected_contract_hash = contract.content_hash if contract is not None else None
            existing_contract_hash = (
                existing_analysis_run.configuration.get("recovery_contract_hash")
                if existing_analysis_run is not None
                else None
            )
            existing_manifest_hash = (
                existing_analysis_run.configuration.get("held_out_manifest_hash")
                if existing_analysis_run is not None
                else None
            )
            if (
                manifest_role == HELD_OUT_EVALUATION
                and (
                    existing_contract_hash != expected_contract_hash
                    or existing_manifest_hash != held_out_manifest_hash
                )
            ):
                raise ValueError(
                    "held-out scenario manifest was already evaluated against a different "
                    "frozen recovery contract"
                )
            report = self.session.scalar(
                select(RecoveryReport).where(
                    RecoveryReport.analysis_run_id == existing.analysis_run_id,
                    RecoveryReport.report_kind == "simulation_result",
                )
            )
            if report is None:
                raise RuntimeError("simulation run exists without its recovery report")
            return report

        contract_hash = contract.content_hash if contract is not None else None
        fingerprint = _canonical_hash(
            {
                "scenario_hash": scenario.content_hash,
                "laboratory_version": LABORATORY_VERSION,
                "recovery_contract_hash": contract_hash,
            }
        )
        effective_input_count, effective_input_basis = _scenario_effective_input(scenario)
        resource_preflight = AnalysisResourceService(self.session).require_allowed(
            snapshot,
            "recovery-laboratory",
            effective_input_count=effective_input_count,
            effective_input_unit="synthetic_work_units",
            effective_input_basis=effective_input_basis,
        )
        run = AnalysisRun(
            id=new_id(),
            snapshot_id=scenario.snapshot_id,
            run_type="recovery-laboratory",
            status="running",
            progress=0,
            started_at=now_utc(),
            configuration={
                "laboratory_version": LABORATORY_VERSION,
                "fingerprint": fingerprint,
                "simulation_scenario_id": scenario.id,
                "simulation_scenario_hash": scenario.content_hash,
                "engine": scenario.engine,
                "manifest_role": manifest_role,
                "recovery_contract_report_id": contract.id if contract else None,
                "recovery_contract_hash": contract_hash,
                "held_out_manifest_hash": held_out_manifest_hash,
                "snapshot_role": "execution_framework_anchor_not_simulation_input",
                "resource_preflight": resource_preflight,
                "deterministic_expected": scenario.engine != "community",
                "determinism_notes": (
                    "fixed seed schedule and deterministic production kernels are expected to "
                    "reproduce numerically"
                    if scenario.engine != "community"
                    else "Leiden implementation may use runtime-dependent randomized ordering"
                ),
            },
        )
        task = AnalysisTask(
            id=new_id(),
            run_id=run.id,
            task_key="recovery_simulation",
            status="running",
            progress=0,
            idempotency_key=fingerprint,
            checkpoint={"scenario_id": scenario.id},
        )
        self.session.add_all([run, task])
        self.session.flush()
        self.session.add(
            DependencyFingerprint(
                id=new_id(),
                task_id=task.id,
                dependency_type="simulation_scenario",
                dependency_key=scenario.id,
                fingerprint=scenario.content_hash,
            )
        )
        if contract is not None:
            self.session.add(
                DependencyFingerprint(
                    id=new_id(),
                    task_id=task.id,
                    dependency_type="recovery_contract",
                    dependency_key=contract.id,
                    fingerprint=contract.content_hash,
                )
            )
        try:
            started = time.perf_counter()
            repetitions: list[dict[str, Any]] = []
            costs_ms: list[float] = []
            production_parameters = (
                contract.interpretation_scope.get("production_parameters", {})
                if contract is not None
                else {}
            )
            for index, seed in enumerate(scenario.seed_schedule[: scenario.repetitions]):
                repetition_started = time.perf_counter()
                repetitions.append(
                    self._execute_engine(
                        scenario,
                        int(seed),
                        production_parameters=production_parameters,
                    )
                )
                costs_ms.append((time.perf_counter() - repetition_started) * 1000)
                task.progress = (index + 1) / scenario.repetitions
                task.checkpoint = {
                    "completed_repetitions": index + 1,
                    "repetitions": scenario.repetitions,
                }
                self.session.flush()
            metrics = self._aggregate_metrics(repetitions)
            eligibility_observations = self._eligibility_observations(
                scenario, repetitions, metrics
            )
            cost = {
                "wall_clock_ms": (time.perf_counter() - started) * 1000,
                "repetition_ms": costs_ms,
                "mean_repetition_ms": float(np.mean(costs_ms)) if costs_ms else 0.0,
            }
            result_payload = {
                "schema": "hetaira.simulation-run.v1",
                "laboratory_version": LABORATORY_VERSION,
                "scenario_id": scenario.id,
                "scenario_hash": scenario.content_hash,
                "engine": scenario.engine,
                "manifest_role": scenario.manifest_role,
                "repetitions": repetitions,
                "aggregate_metrics": metrics,
                "scope": {
                    "validates": "statistical_engine_under_declared_synthetic_DGP_only",
                    "production_parameters": production_parameters,
                    "does_not_validate": [
                        "russian_linguistic_labels",
                        "causal_interpretation",
                        "universal_sample_size_sufficiency",
                    ],
                },
            }
            simulation_run = SimulationRun(
                id=new_id(),
                corpus_id=scenario.corpus_id,
                snapshot_id=scenario.snapshot_id,
                scenario_id=scenario.id,
                analysis_run_id=run.id,
                laboratory_version=LABORATORY_VERSION,
                fingerprint=fingerprint,
                results=result_payload,
                computational_cost=cost,
                content_hash=_canonical_hash(result_payload),
            )
            contract_evaluation = self._contract_evaluation(
                metrics,
                eligibility_observations,
                contract,
            )
            evidence_status = self._evidence_status(
                scenario.manifest_role, repetitions, contract_evaluation
            )
            report_payload = {
                "report_kind": "simulation_result",
                "report_version": REPORT_VERSION,
                "engine": scenario.engine,
                "manifest_role": scenario.manifest_role,
                "simulation_run_hash": simulation_run.content_hash,
                "metrics": metrics,
                "eligibility_observations": eligibility_observations,
                "recovery_tolerances": contract.recovery_tolerances if contract else {},
                "sample_eligibility_rules": (contract.sample_eligibility_rules if contract else {}),
                "contract_evaluation": contract_evaluation,
                "evidence_status": evidence_status,
                "interpretation_scope": {
                    "validated_domain": "declared_synthetic_scenario_only",
                    "scientific_fit_gate_updated": False,
                    "production_parameters": production_parameters,
                    "reason": (
                        "LAB-01 evidence is inspectable but production fit gates remain unchanged "
                        "until a reviewed recovery contract is explicitly wired to the estimator"
                    ),
                },
            }
            report = RecoveryReport(
                id=new_id(),
                corpus_id=scenario.corpus_id,
                snapshot_id=scenario.snapshot_id,
                analysis_run_id=run.id,
                report_kind="simulation_result",
                report_version=REPORT_VERSION,
                engine=scenario.engine,
                manifest_role=scenario.manifest_role,
                simulation_run_ids=[simulation_run.id],
                source_report_ids=[contract.id] if contract else [],
                metrics=metrics,
                eligibility_observations=eligibility_observations,
                recovery_tolerances=contract.recovery_tolerances if contract else {},
                sample_eligibility_rules=(contract.sample_eligibility_rules if contract else {}),
                contract_evaluation=contract_evaluation,
                evidence_status=evidence_status,
                interpretation_scope=report_payload["interpretation_scope"],
                content_hash=_canonical_hash(report_payload),
            )
            self.session.add_all([simulation_run, report])
            self.session.flush()
            self.session.add_all(
                [
                    DerivationEdge(
                        id=new_id(),
                        source_type="simulation_scenario",
                        source_id=scenario.id,
                        target_type="simulation_run",
                        target_id=simulation_run.id,
                        relation="GENERATES",
                        run_id=run.id,
                    ),
                    DerivationEdge(
                        id=new_id(),
                        source_type="simulation_run",
                        source_id=simulation_run.id,
                        target_type="recovery_report",
                        target_id=report.id,
                        relation="SUMMARIZED_BY",
                        run_id=run.id,
                    ),
                ]
            )
            task.status = "completed"
            task.progress = 1
            task.checkpoint = {
                "simulation_run_id": simulation_run.id,
                "recovery_report_id": report.id,
            }
            run.status = "completed"
            run.progress = 1
            run.completed_at = now_utc()
            self.session.commit()
            return report
        except Exception as error:
            task.status = "failed"
            task.error = str(error)
            run.status = "failed"
            run.error = str(error)
            run.completed_at = now_utc()
            self.session.commit()
            raise

    def _scenario_from_report(self, report: RecoveryReport) -> SimulationScenario:
        if len(report.simulation_run_ids) != 1:
            raise ValueError(
                "development simulation reports must reference exactly one simulation run"
            )
        simulation_run = self.session.get(SimulationRun, report.simulation_run_ids[0])
        if simulation_run is None:
            raise LookupError("development simulation run not found")
        scenario = self.session.get(SimulationScenario, simulation_run.scenario_id)
        if scenario is None:
            raise LookupError("development simulation scenario not found")
        if scenario.manifest_role != DEVELOPMENT:
            raise ValueError("development recovery reports must reference DEVELOPMENT scenarios")
        return scenario

    @staticmethod
    def _development_grid_manifest(
        engine: str,
        scenarios: list[SimulationScenario],
    ) -> dict[str, Any]:
        scenario_keys = [scenario.scenario_key for scenario in scenarios]
        duplicates = sorted(
            key for key, count in Counter(scenario_keys).items() if count > 1
        )
        if duplicates:
            raise ValueError(
                "development grid contains duplicate scenario templates: " + ", ".join(duplicates)
            )
        reference_ids = _engine_reference_template_ids(engine)
        selected_ids = sorted(scenario_keys)
        unexpected = sorted(set(selected_ids) - set(reference_ids))
        if unexpected:
            raise ValueError(
                "development grid contains scenarios outside the frozen engine grid: "
                + ", ".join(unexpected)
            )
        members = []
        condition_coverage: set[str] = set()
        for scenario in sorted(scenarios, key=lambda item: item.scenario_key):
            template = REFERENCE_SCENARIOS.get(scenario.scenario_key)
            if template is None or template["engine"] != engine:
                raise ValueError("development scenario does not match a current frozen template")
            if scenario.scenario_version != template["scenario_version"]:
                raise ValueError(
                    "development scenario version is stale relative to the frozen engine grid"
                )
            expected_template_hash = _template_manifest_hash(scenario.scenario_key, template)
            observed_estimator = dict(scenario.estimator_configuration)
            observed_estimator.pop("conditions", None)
            observed_estimator.pop("scenario_template_id", None)
            observed_estimator.pop("laboratory_version", None)
            observed_template_identity = {
                "template_id": scenario.scenario_key,
                "scenario_version": scenario.scenario_version,
                "engine": scenario.engine,
                "conditions": list(scenario.estimator_configuration.get("conditions", [])),
                "dgp_parameters": scenario.dgp_parameters,
                "observation_process": scenario.observation_process,
                "estimator_configuration": observed_estimator,
                "truth": scenario.truth,
                "repetitions": scenario.repetitions,
            }
            if _canonical_hash(observed_template_identity) != expected_template_hash:
                raise ValueError(
                    "development scenario content is stale relative to the frozen engine grid"
                )
            conditions = list(scenario.estimator_configuration.get("conditions", []))
            condition_coverage.update(conditions)
            members.append(
                {
                    "template_id": scenario.scenario_key,
                    "scenario_id": scenario.id,
                    "scenario_content_hash": scenario.content_hash,
                    "scenario_version": scenario.scenario_version,
                    "template_manifest_hash": expected_template_hash,
                    "conditions": conditions,
                }
            )
        identity = {
            "schema": "hetaira.recovery-development-grid.v1",
            "version": DEVELOPMENT_GRID_VERSION,
            "engine": engine,
            "scenario_template_ids": selected_ids,
            "members": members,
            "engine_reference_scenario_ids": reference_ids,
            "missing_reference_scenario_ids": sorted(set(reference_ids) - set(selected_ids)),
            "coverage_status": "complete" if selected_ids == reference_ids else "partial",
            "covered_conditions": sorted(condition_coverage),
        }
        return {**identity, "content_hash": _canonical_hash(identity)}

    @staticmethod
    def _held_out_manifest(
        engine: str,
        development_grid: dict[str, Any],
    ) -> dict[str, Any]:
        members = []
        for template_id in development_grid["scenario_template_ids"]:
            template = REFERENCE_SCENARIOS.get(template_id)
            if template is None or template["engine"] != engine:
                raise ValueError("held-out manifest template no longer matches the frozen engine")
            seed_schedule = _seed_schedule(
                template_id,
                HELD_OUT_EVALUATION,
                template["scenario_version"],
                template["repetitions"],
            )
            members.append(
                {
                    "template_id": template_id,
                    "scenario_version": template["scenario_version"],
                    "template_manifest_hash": _template_manifest_hash(template_id, template),
                    "seed_schedule_hash": _canonical_hash(seed_schedule),
                    "repetitions": template["repetitions"],
                }
            )
        identity = {
            "schema": "hetaira.recovery-held-out-manifest.v1",
            "version": HELD_OUT_MANIFEST_VERSION,
            "engine": engine,
            "development_grid_hash": development_grid["content_hash"],
            "scenario_template_ids": list(development_grid["scenario_template_ids"]),
            "members": members,
            "seed_values_exposed": False,
        }
        return {**identity, "content_hash": _canonical_hash(identity)}

    def freeze_contract(
        self,
        corpus_id: str,
        *,
        development_report_ids: list[str],
        recovery_tolerances: dict[str, dict[str, Any]],
        sample_eligibility_rules: dict[str, dict[str, Any]],
        production_parameters: dict[str, Any] | None = None,
    ) -> RecoveryReport:
        if not development_report_ids:
            raise ValueError("at least one development recovery report is required")
        if not recovery_tolerances:
            raise ValueError("recovery tolerances must be explicitly supplied")
        if not sample_eligibility_rules:
            raise ValueError("sample eligibility rules must be explicitly supplied")
        reports = [
            self.session.get(RecoveryReport, report_id) for report_id in development_report_ids
        ]
        if any(report is None for report in reports):
            raise LookupError("development recovery report not found")
        resolved = [report for report in reports if report is not None]
        if any(report.corpus_id != corpus_id for report in resolved):
            raise ValueError("all development reports must belong to the requested corpus")
        if any(
            report.report_kind != "simulation_result" or report.manifest_role != DEVELOPMENT
            for report in resolved
        ):
            raise ValueError(
                "recovery contracts can only derive from DEVELOPMENT simulation reports"
            )
        engines = {report.engine for report in resolved}
        if len(engines) != 1:
            raise ValueError("a recovery contract must target exactly one engine")
        engine = next(iter(engines))
        scenarios = [self._scenario_from_report(report) for report in resolved]
        frozen_production_parameters = dict(production_parameters or {})
        if engine == "community":
            if not frozen_production_parameters:
                raise ValueError(
                    "community recovery contracts require explicit frozen production_parameters"
                )
            frozen_production_parameters = (
                NetworkSequenceService.validate_community_lineage_production_parameters(
                    frozen_production_parameters
                )
            )
            candidate_thresholds = {
                float(value)
                for scenario in scenarios
                for value in scenario.estimator_configuration.get(
                    "lineage_overlap_fraction_candidates", []
                )
            }
            candidate_resolutions = {
                float(value)
                for scenario in scenarios
                for value in scenario.estimator_configuration.get("resolution_candidates", [])
            }
            if frozen_production_parameters["minimum_overlap_fraction"] not in candidate_thresholds:
                raise ValueError(
                    "community minimum_overlap_fraction must be selected from the development "
                    "simulation candidate grid"
                )
            selected_resolutions = {
                frozen_production_parameters["leiden_resolution"],
                *frozen_production_parameters["resolution_sensitivity_values"],
            }
            if not selected_resolutions <= candidate_resolutions:
                raise ValueError(
                    "community resolution settings must be selected from the development "
                    "simulation candidate grid"
                )
        scenario_snapshot_ids = {scenario.snapshot_id for scenario in scenarios}
        if len(scenario_snapshot_ids) != 1:
            raise ValueError(
                "all development grid scenarios must share one execution snapshot anchor"
            )
        snapshot_id = next(iter(scenario_snapshot_ids))
        snapshot = self._snapshot(corpus_id, snapshot_id)
        development_grid = self._development_grid_manifest(engine, scenarios)
        held_out_manifest = self._held_out_manifest(engine, development_grid)
        contract_identity = {
            "report_version": CONTRACT_VERSION,
            "engine": engine,
            "development_grid": development_grid,
            "held_out_manifest": held_out_manifest,
            "source_reports": [
                {"id": report.id, "content_hash": report.content_hash}
                for report in sorted(resolved, key=lambda item: item.id)
            ],
            "recovery_tolerances": recovery_tolerances,
            "sample_eligibility_rules": sample_eligibility_rules,
            "production_parameters": frozen_production_parameters,
        }
        content_hash = _canonical_hash(contract_identity)
        existing = self.session.scalar(
            select(RecoveryReport).where(RecoveryReport.content_hash == content_hash)
        )
        if existing is not None:
            return existing
        fingerprint = _canonical_hash({"contract": contract_identity, "snapshot_id": snapshot.id})
        resource_preflight = AnalysisResourceService(self.session).require_allowed(
            snapshot,
            "recovery-contract-freeze",
            effective_input_count=len(resolved),
            effective_input_unit="development_recovery_reports",
            effective_input_basis="explicit_development_report_set",
        )
        run = AnalysisRun(
            id=new_id(),
            snapshot_id=snapshot.id,
            run_type="recovery-contract-freeze",
            status="running",
            progress=0,
            started_at=now_utc(),
            configuration={
                "contract_version": CONTRACT_VERSION,
                "fingerprint": fingerprint,
                "engine": engine,
                "source_report_ids": development_report_ids,
                "development_grid_hash": development_grid["content_hash"],
                "held_out_manifest_hash": held_out_manifest["content_hash"],
                "resource_preflight": resource_preflight,
                "deterministic_expected": True,
                "determinism_notes": "contract freezing is canonical serialization only",
            },
        )
        task = AnalysisTask(
            id=new_id(),
            run_id=run.id,
            task_key="freeze_recovery_contract",
            status="running",
            progress=0,
            idempotency_key=fingerprint,
            checkpoint={},
        )
        self.session.add_all([run, task])
        self.session.flush()
        for report in sorted(resolved, key=lambda item: item.id):
            self.session.add(
                DependencyFingerprint(
                    id=new_id(),
                    task_id=task.id,
                    dependency_type="development_recovery_report",
                    dependency_key=report.id,
                    fingerprint=report.content_hash,
                )
            )
        source_metrics = {report.id: report.metrics for report in resolved}
        source_observations = {report.id: report.eligibility_observations for report in resolved}
        contract = RecoveryReport(
            id=new_id(),
            corpus_id=corpus_id,
            snapshot_id=snapshot.id,
            analysis_run_id=run.id,
            report_kind="recovery_contract",
            report_version=CONTRACT_VERSION,
            engine=engine,
            manifest_role=DEVELOPMENT,
            simulation_run_ids=sorted(
                {run_id for report in resolved for run_id in report.simulation_run_ids}
            ),
            source_report_ids=sorted(report.id for report in resolved),
            metrics={"development_reports": source_metrics},
            eligibility_observations={"development_reports": source_observations},
            recovery_tolerances=recovery_tolerances,
            sample_eligibility_rules=sample_eligibility_rules,
            contract_evaluation={
                "status": "not_evaluated_on_development_sources",
                "reason": "thresholds_are_frozen_for_future_held_out_evaluation",
            },
            evidence_status="frozen_development_contract",
            interpretation_scope={
                "selection_data_role": DEVELOPMENT,
                "held_out_evaluation_required": True,
                "development_grid": development_grid,
                "held_out_manifest": held_out_manifest,
                "development_grid_coverage": development_grid["coverage_status"],
                "production_fit_gate_updated": False,
                "threshold_origin": "explicit_user_or_reviewer_selection_from_development_evidence",
                "production_parameters": frozen_production_parameters,
            },
            content_hash=content_hash,
        )
        self.session.add(contract)
        self.session.flush()
        self.session.add_all(
            DerivationEdge(
                id=new_id(),
                source_type="recovery_report",
                source_id=report.id,
                target_type="recovery_report",
                target_id=contract.id,
                relation="FREEZES_POLICY_FROM",
                run_id=run.id,
            )
            for report in resolved
        )
        task.status = "completed"
        task.progress = 1
        task.checkpoint = {"recovery_contract_report_id": contract.id}
        run.status = "completed"
        run.progress = 1
        run.completed_at = now_utc()
        self.session.commit()
        return contract

    def evaluate_held_out_manifest(
        self,
        corpus_id: str,
        recovery_contract_report_id: str,
    ) -> RecoveryReport:
        contract = self.session.get(RecoveryReport, recovery_contract_report_id)
        if contract is None:
            raise LookupError("recovery contract report not found")
        contract = self._validated_contract(
            corpus_id,
            contract.engine,
            HELD_OUT_EVALUATION,
            recovery_contract_report_id,
        )
        if contract is None:  # pragma: no cover - HELD_OUT validation always returns the contract
            raise RuntimeError("held-out manifest evaluation requires a recovery contract")
        manifest = contract.interpretation_scope.get("held_out_manifest")
        if not isinstance(manifest, dict) or not manifest.get("content_hash"):
            raise ValueError("recovery contract does not contain a frozen held-out manifest")
        manifest_hash = str(manifest["content_hash"])
        manifest_identity = {key: value for key, value in manifest.items() if key != "content_hash"}
        if _canonical_hash(manifest_identity) != manifest_hash:
            raise ValueError("frozen held-out manifest content hash does not match its payload")
        existing_reports = self.session.scalars(
            select(RecoveryReport).where(
                RecoveryReport.corpus_id == corpus_id,
                RecoveryReport.report_kind == "held_out_manifest_evaluation",
            )
        )
        for existing in existing_reports:
            if (
                contract.id in existing.source_report_ids
                and existing.contract_evaluation.get("held_out_manifest_hash") == manifest_hash
            ):
                return existing

        member_specs = manifest.get("members")
        if not isinstance(member_specs, list) or not member_specs:
            raise ValueError("frozen held-out manifest has no scenario members")
        member_template_ids = [
            member.get("template_id") for member in member_specs if isinstance(member, dict)
        ]
        declared_template_ids = manifest.get("scenario_template_ids")
        if (
            not isinstance(declared_template_ids, list)
            or member_template_ids != declared_template_ids
            or len(set(member_template_ids)) != len(member_template_ids)
        ):
            raise ValueError("frozen held-out manifest member set does not match its declaration")
        member_reports: list[RecoveryReport] = []
        for member in member_specs:
            if not isinstance(member, dict) or not isinstance(member.get("template_id"), str):
                raise ValueError("frozen held-out manifest contains an invalid scenario member")
            template_id = str(member["template_id"])
            template = REFERENCE_SCENARIOS.get(template_id)
            if template is None or template["engine"] != contract.engine:
                raise ValueError(
                    "frozen held-out manifest references an unavailable engine template"
                )
            current_template_hash = _template_manifest_hash(template_id, template)
            current_seed_hash = _canonical_hash(
                _seed_schedule(
                    template_id,
                    HELD_OUT_EVALUATION,
                    template["scenario_version"],
                    template["repetitions"],
                )
            )
            if current_template_hash != member.get("template_manifest_hash"):
                raise ValueError(
                    "held-out scenario template drifted after contract freeze; "
                    "freeze a new contract"
                )
            if current_seed_hash != member.get("seed_schedule_hash"):
                raise ValueError(
                    "held-out seed manifest drifted after contract freeze; freeze a new contract"
                )
            member_reports.append(
                self._run_template_member(
                    corpus_id,
                    template_id,
                    manifest_role=HELD_OUT_EVALUATION,
                    snapshot_id=contract.snapshot_id,
                    recovery_contract_report_id=contract.id,
                    held_out_manifest_hash=manifest_hash,
                )
            )

        member_evaluations = []
        for report in member_reports:
            simulation_run = self.session.get(SimulationRun, report.simulation_run_ids[0])
            scenario = (
                self.session.get(SimulationScenario, simulation_run.scenario_id)
                if simulation_run is not None
                else None
            )
            if scenario is None:
                raise RuntimeError("held-out member report is missing its simulation scenario")
            member_evaluations.append(
                {
                    "template_id": scenario.scenario_key,
                    "report_id": report.id,
                    "report_hash": report.content_hash,
                    "evidence_status": report.evidence_status,
                    "contract_evaluation_status": report.contract_evaluation.get("status"),
                }
            )
        statuses = {item["contract_evaluation_status"] for item in member_evaluations}
        if "failed_for_held_out_manifest" in statuses:
            overall_status = "failed_for_held_out_manifest"
            evidence_status = "held_out_manifest_failed"
        elif statuses <= {
            "passed_for_held_out_manifest",
            "ineligible_by_frozen_sample_rule",
        } and "passed_for_held_out_manifest" in statuses:
            overall_status = "passed_for_held_out_manifest"
            evidence_status = "held_out_manifest_passed"
        else:
            overall_status = "incomplete_for_held_out_manifest"
            evidence_status = "held_out_manifest_incomplete"

        snapshot = self._snapshot(corpus_id, contract.snapshot_id)
        fingerprint = _canonical_hash(
            {
                "laboratory_version": LABORATORY_VERSION,
                "contract_hash": contract.content_hash,
                "held_out_manifest_hash": manifest_hash,
                "member_report_hashes": sorted(report.content_hash for report in member_reports),
            }
        )
        resource_preflight = AnalysisResourceService(self.session).require_allowed(
            snapshot,
            "recovery-held-out-manifest-evaluation",
            effective_input_count=len(member_reports),
            effective_input_unit="held_out_scenario_reports",
            effective_input_basis="frozen_recovery_contract_manifest_members",
        )
        run = AnalysisRun(
            id=new_id(),
            snapshot_id=snapshot.id,
            run_type="recovery-held-out-manifest-evaluation",
            status="running",
            progress=0,
            started_at=now_utc(),
            configuration={
                "laboratory_version": LABORATORY_VERSION,
                "fingerprint": fingerprint,
                "engine": contract.engine,
                "recovery_contract_report_id": contract.id,
                "recovery_contract_hash": contract.content_hash,
                "held_out_manifest_hash": manifest_hash,
                "resource_preflight": resource_preflight,
                "deterministic_expected": True,
                "determinism_notes": (
                    "aggregation consumes already-persisted immutable member reports"
                ),
            },
        )
        task = AnalysisTask(
            id=new_id(),
            run_id=run.id,
            task_key="evaluate_held_out_recovery_manifest",
            status="running",
            progress=0,
            idempotency_key=fingerprint,
            checkpoint={},
        )
        self.session.add_all([run, task])
        self.session.flush()
        self.session.add(
            DependencyFingerprint(
                id=new_id(),
                task_id=task.id,
                dependency_type="recovery_contract",
                dependency_key=contract.id,
                fingerprint=contract.content_hash,
            )
        )
        for report in member_reports:
            self.session.add(
                DependencyFingerprint(
                    id=new_id(),
                    task_id=task.id,
                    dependency_type="held_out_recovery_report",
                    dependency_key=report.id,
                    fingerprint=report.content_hash,
                )
            )
        metrics = {
            "manifest_member_count": len(member_reports),
            "passed_member_count": sum(
                item["contract_evaluation_status"] == "passed_for_held_out_manifest"
                for item in member_evaluations
            ),
            "failed_member_count": sum(
                item["contract_evaluation_status"] == "failed_for_held_out_manifest"
                for item in member_evaluations
            ),
            "sample_ineligible_member_count": sum(
                item["contract_evaluation_status"] == "ineligible_by_frozen_sample_rule"
                for item in member_evaluations
            ),
            "incomplete_member_count": sum(
                item["contract_evaluation_status"]
                not in {
                    "passed_for_held_out_manifest",
                    "failed_for_held_out_manifest",
                    "ineligible_by_frozen_sample_rule",
                }
                for item in member_evaluations
            ),
        }
        contract_evaluation = {
            "status": overall_status,
            "recovery_contract_report_id": contract.id,
            "recovery_contract_hash": contract.content_hash,
            "held_out_manifest_hash": manifest_hash,
            "member_evaluations": member_evaluations,
        }
        source_report_ids = [contract.id, *sorted(report.id for report in member_reports)]
        simulation_run_ids = sorted(
            {
                simulation_run_id
                for report in member_reports
                for simulation_run_id in report.simulation_run_ids
            }
        )
        report_identity = {
            "report_kind": "held_out_manifest_evaluation",
            "report_version": REPORT_VERSION,
            "engine": contract.engine,
            "manifest_role": HELD_OUT_EVALUATION,
            "simulation_run_ids": simulation_run_ids,
            "source_report_ids": source_report_ids,
            "metrics": metrics,
            "contract_evaluation": contract_evaluation,
            "evidence_status": evidence_status,
        }
        report = RecoveryReport(
            id=new_id(),
            corpus_id=corpus_id,
            snapshot_id=snapshot.id,
            analysis_run_id=run.id,
            report_kind="held_out_manifest_evaluation",
            report_version=REPORT_VERSION,
            engine=contract.engine,
            manifest_role=HELD_OUT_EVALUATION,
            simulation_run_ids=simulation_run_ids,
            source_report_ids=source_report_ids,
            metrics=metrics,
            eligibility_observations={
                "members": {
                    item["template_id"]: report.eligibility_observations
                    for item, report in zip(member_evaluations, member_reports, strict=True)
                }
            },
            recovery_tolerances=contract.recovery_tolerances,
            sample_eligibility_rules=contract.sample_eligibility_rules,
            contract_evaluation=contract_evaluation,
            evidence_status=evidence_status,
            interpretation_scope={
                "validated_domain": "frozen_held_out_scenario_manifest_only",
                "held_out_manifest": manifest,
                "development_grid": contract.interpretation_scope.get("development_grid"),
                "production_parameters": contract.interpretation_scope.get(
                    "production_parameters", {}
                ),
                "scientific_fit_gate_updated": False,
                "reason": (
                    "held-out recovery evidence is preserved as an engine diagnostic until a "
                    "reviewed contract is explicitly wired to production eligibility gates"
                ),
            },
            content_hash=_canonical_hash(report_identity),
        )
        self.session.add(report)
        self.session.flush()
        self.session.add_all(
            [
                DerivationEdge(
                    id=new_id(),
                    source_type="recovery_report",
                    source_id=source_id,
                    target_type="recovery_report",
                    target_id=report.id,
                    relation=(
                        "EVALUATES_FROZEN_POLICY"
                        if source_id == contract.id
                        else "MEMBER_OF_HELD_OUT_MANIFEST"
                    ),
                    run_id=run.id,
                )
                for source_id in source_report_ids
            ]
        )
        task.status = "completed"
        task.progress = 1
        task.checkpoint = {"held_out_manifest_report_id": report.id}
        run.status = "completed"
        run.progress = 1
        run.completed_at = now_utc()
        self.session.commit()
        return report

    def reports(self, corpus_id: str) -> list[dict[str, Any]]:
        if self.session.get(Corpus, corpus_id) is None:
            raise LookupError("corpus not found")
        reports = list(
            self.session.scalars(
                select(RecoveryReport)
                .where(RecoveryReport.corpus_id == corpus_id)
                .order_by(RecoveryReport.created_at.desc(), RecoveryReport.id.desc())
            )
        )
        return [self.report_payload(report) for report in reports]

    def report_payload(self, report: RecoveryReport) -> dict[str, Any]:
        scenarios = []
        for simulation_run_id in report.simulation_run_ids:
            simulation_run = self.session.get(SimulationRun, simulation_run_id)
            if simulation_run is None:
                continue
            scenario = self.session.get(SimulationScenario, simulation_run.scenario_id)
            if scenario is None:
                continue
            scenarios.append(
                {
                    "id": scenario.id,
                    "scenario_key": scenario.scenario_key,
                    "scenario_version": scenario.scenario_version,
                    "engine": scenario.engine,
                    "manifest_role": scenario.manifest_role,
                    "conditions": scenario.estimator_configuration.get("conditions", []),
                    "dgp_parameters": scenario.dgp_parameters,
                    "observation_process": scenario.observation_process,
                    "seed_schedule": (
                        scenario.seed_schedule if scenario.manifest_role == DEVELOPMENT else []
                    ),
                    "seed_schedule_hash": _canonical_hash(scenario.seed_schedule),
                    "repetitions": scenario.repetitions,
                    "estimator_configuration": scenario.estimator_configuration,
                    "truth": scenario.truth,
                    "content_hash": scenario.content_hash,
                    "simulation_run_id": simulation_run.id,
                    "simulation_run_hash": simulation_run.content_hash,
                    "computational_cost": simulation_run.computational_cost,
                    "result_summary": {
                        "aggregate_metrics": simulation_run.results.get("aggregate_metrics", {}),
                        "scope": simulation_run.results.get("scope", {}),
                        "repetition_outcomes": [
                            {key: value for key, value in repetition.items() if key != "seed"}
                            for repetition in simulation_run.results.get("repetitions", [])
                        ],
                    },
                }
            )
        return {
            "id": report.id,
            "corpus_id": report.corpus_id,
            "snapshot_id": report.snapshot_id,
            "analysis_run_id": report.analysis_run_id,
            "report_kind": report.report_kind,
            "report_version": report.report_version,
            "engine": report.engine,
            "manifest_role": report.manifest_role,
            "simulation_run_ids": report.simulation_run_ids,
            "source_report_ids": report.source_report_ids,
            "metrics": report.metrics,
            "eligibility_observations": report.eligibility_observations,
            "recovery_tolerances": report.recovery_tolerances,
            "sample_eligibility_rules": report.sample_eligibility_rules,
            "contract_evaluation": report.contract_evaluation,
            "evidence_status": report.evidence_status,
            "interpretation_scope": report.interpretation_scope,
            "content_hash": report.content_hash,
            "scenarios": scenarios,
            "created_at": report.created_at,
        }

    def _snapshot(self, corpus_id: str, snapshot_id: str | None) -> CorpusSnapshot:
        if self.session.get(Corpus, corpus_id) is None:
            raise LookupError("corpus not found")
        snapshot = (
            self.session.get(CorpusSnapshot, snapshot_id)
            if snapshot_id
            else self.session.scalar(
                select(CorpusSnapshot)
                .where(CorpusSnapshot.corpus_id == corpus_id)
                .order_by(CorpusSnapshot.created_at.desc(), CorpusSnapshot.id.desc())
            )
        )
        if snapshot is None:
            raise LookupError("corpus snapshot not found")
        if snapshot.corpus_id != corpus_id:
            raise ValueError("selected snapshot does not belong to the corpus")
        return snapshot

    def _register_template(
        self,
        snapshot: CorpusSnapshot,
        template_id: str,
        template: dict[str, Any],
        manifest_role: str,
    ) -> SimulationScenario:
        seed_schedule = _seed_schedule(
            template_id,
            manifest_role,
            template["scenario_version"],
            template["repetitions"],
        )
        estimator_configuration = {
            **template["estimator_configuration"],
            "conditions": template["conditions"],
            "scenario_template_id": template_id,
            "laboratory_version": LABORATORY_VERSION,
        }
        identity = {
            "corpus_id": snapshot.corpus_id,
            "snapshot_id": snapshot.id,
            "snapshot_role": "execution_framework_anchor_not_simulation_input",
            "scenario_key": template_id,
            "scenario_version": template["scenario_version"],
            "engine": template["engine"],
            "manifest_role": manifest_role,
            "dgp_parameters": template["dgp_parameters"],
            "observation_process": template["observation_process"],
            "seed_schedule": seed_schedule,
            "repetitions": template["repetitions"],
            "estimator_configuration": estimator_configuration,
            "truth": template["truth"],
        }
        content_hash = _canonical_hash(identity)
        existing = self.session.scalar(
            select(SimulationScenario).where(
                SimulationScenario.snapshot_id == snapshot.id,
                SimulationScenario.scenario_key == template_id,
                SimulationScenario.scenario_version == template["scenario_version"],
                SimulationScenario.manifest_role == manifest_role,
            )
        )
        if existing is not None:
            if existing.content_hash != content_hash:
                raise ValueError(
                    "simulation scenario version collision; bump the scenario version before "
                    "changing a frozen manifest"
                )
            return existing
        scenario = SimulationScenario(
            id=new_id(),
            corpus_id=snapshot.corpus_id,
            snapshot_id=snapshot.id,
            scenario_key=template_id,
            scenario_version=template["scenario_version"],
            engine=template["engine"],
            manifest_role=manifest_role,
            dgp_parameters=template["dgp_parameters"],
            observation_process=template["observation_process"],
            seed_schedule=seed_schedule,
            repetitions=template["repetitions"],
            estimator_configuration=estimator_configuration,
            truth=template["truth"],
            content_hash=content_hash,
        )
        self.session.add(scenario)
        self.session.flush()
        return scenario

    def _validated_contract(
        self,
        corpus_id: str,
        engine: str,
        manifest_role: str,
        report_id: str | None,
    ) -> RecoveryReport | None:
        if manifest_role == DEVELOPMENT:
            if report_id is not None:
                raise ValueError("DEVELOPMENT runs must not consume a recovery contract")
            return None
        if report_id is None:
            raise ValueError("HELD_OUT_EVALUATION requires a frozen development recovery contract")
        report = self.session.get(RecoveryReport, report_id)
        if report is None:
            raise LookupError("recovery contract report not found")
        if report.corpus_id != corpus_id:
            raise ValueError("recovery contract belongs to a different corpus")
        if report.report_kind != "recovery_contract":
            raise ValueError("held-out evaluation requires a recovery_contract report")
        if report.engine != engine:
            raise ValueError("recovery contract targets a different engine")
        if report.evidence_status != "frozen_development_contract":
            raise ValueError("recovery contract is not frozen development evidence")
        return report

    def _execute_engine(
        self,
        scenario: SimulationScenario,
        seed: int,
        *,
        production_parameters: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if scenario.engine == "receiver_choice":
            return self._receiver_choice(scenario, seed)
        if scenario.engine == "survival":
            return self._survival(scenario, seed)
        if scenario.engine == "change_point":
            return self._change_point(scenario, seed)
        if scenario.engine == "hmm":
            return self._hmm(scenario, seed)
        if scenario.engine == "receiver_null":
            return self._receiver_null(scenario, seed)
        if scenario.engine == "community":
            return self._community(
                scenario,
                seed,
                production_parameters=production_parameters,
            )
        if scenario.engine == SEMANTIC_WINDOW_RECOVERY_ENGINE:
            return self._semantic_change_apd(scenario, seed)
        if scenario.engine == "hawkes_timing":
            return {
                "seed": seed,
                "status": "unavailable",
                "reason": "fitted_hawkes_timing_model_not_available",
                "metrics": {},
                "limitations": [
                    "exponential_excitation_moment_baseline_is_not_a_fitted_hawkes_model",
                    "timing_recovery_and_time_rescaling_GOF_are_not_claimed",
                ],
            }
        raise ValueError(f"unsupported recovery engine: {scenario.engine}")

    @staticmethod
    def _semantic_change_apd(scenario: SimulationScenario, seed: int) -> dict[str, Any]:
        rng = np.random.default_rng(seed)
        dgp = scenario.dgp_parameters
        observation = scenario.observation_process
        left_probabilities = np.asarray(dgp["left_prototype_probabilities"], dtype=float)
        right_probabilities = np.asarray(dgp["right_prototype_probabilities"], dtype=float)
        if (
            left_probabilities.shape != (2,)
            or right_probabilities.shape != (2,)
            or not np.isclose(left_probabilities.sum(), 1.0)
            or not np.isclose(right_probabilities.sum(), 1.0)
        ):
            return {
                "seed": seed,
                "status": "unavailable",
                "reason": "semantic_apd_requires_two_normalized_prototype_probabilities_per_window",
                "metrics": {},
            }
        left_messages = int(dgp["left_distinct_messages"])
        right_messages = int(dgp["right_distinct_messages"])
        if left_messages < 1 or right_messages < 1:
            return {
                "seed": seed,
                "status": "unavailable",
                "reason": "semantic_apd_requires_messages_in_both_windows",
                "metrics": {},
            }
        prototypes = np.asarray([[1.0, 0.0], [0.0, 1.0]], dtype=float)
        left_indices = rng.choice(2, size=left_messages, p=left_probabilities)
        right_indices = rng.choice(2, size=right_messages, p=right_probabilities)
        missing_probability = float(observation.get("message_vectors_missing_probability", 0.0))
        left_vectors = [
            prototypes[index]
            for index in left_indices
            if rng.random() >= missing_probability
        ]
        right_vectors = [
            prototypes[index]
            for index in right_indices
            if rng.random() >= missing_probability
        ]
        if not left_vectors or not right_vectors:
            return {
                "seed": seed,
                "status": "unavailable",
                "reason": "semantic_apd_message_vectors_missing_in_one_or_both_windows",
                "metrics": {},
                "sample_size": min(len(left_vectors), len(right_vectors)),
            }
        estimated = SemanticStateService._bounded_exact_apd(left_vectors, right_vectors)
        truth = float(scenario.truth["expected_average_pairwise_cosine_distance"])
        return {
            "seed": seed,
            "status": "available",
            "converged": True,
            "sample_size": min(len(left_vectors), len(right_vectors)),
            "metrics": {
                "estimated_apd": estimated,
                "apd_bias": estimated - truth,
                "apd_absolute_error": abs(estimated - truth),
            },
            "support": {
                "left": {
                    "occurrences": int(dgp["left_occurrences"]),
                    "distinct_messages": left_messages,
                    "distinct_participants": int(dgp["left_distinct_participants"]),
                },
                "right": {
                    "occurrences": int(dgp["right_occurrences"]),
                    "distinct_messages": right_messages,
                    "distinct_participants": int(dgp["right_distinct_participants"]),
                },
            },
            "truth": {"average_pairwise_cosine_distance": truth},
        }

    @staticmethod
    def _receiver_choice(scenario: SimulationScenario, seed: int) -> dict[str, Any]:
        rng = np.random.default_rng(seed)
        dgp = scenario.dgp_parameters
        observation = scenario.observation_process
        names = ["repetition", "reciprocity", "receiver_popularity", "dyad_recency_24h"]
        beta = np.asarray([float(dgp["coefficients"][name]) for name in names])
        actors = [f"actor_{index}" for index in range(int(dgp["actors"]))]
        dyad: Counter[tuple[str, str]] = Counter()
        incoming: Counter[str] = Counter()
        last: dict[tuple[str, str], datetime] = {}
        event_at = datetime(2025, 1, 1, tzinfo=UTC)
        observed_events: list[dict[str, Any]] = []
        observed_specs: list[tuple[str, datetime, str, str, list[str]]] = []
        churn_after = observation.get("actor_churn_after_event")
        for ordinal in range(int(dgp["event_count"])):
            active = (
                actors[:-1] if churn_after is not None and ordinal >= int(churn_after) else actors
            )
            sender = active[ordinal % len(active)]
            choices = [actor for actor in active if actor != sender]
            matrix = []
            for candidate in choices:
                previous = last.get((sender, candidate))
                hours = (
                    (event_at - previous).total_seconds() / 3600 if previous is not None else None
                )
                matrix.append(
                    [
                        math.log1p(dyad[(sender, candidate)]),
                        math.log1p(dyad[(candidate, sender)]),
                        math.log1p(incoming[candidate]),
                        math.exp(-hours / 24) if hours is not None and hours >= 0 else 0.0,
                    ]
                )
            scores = np.asarray(matrix) @ beta
            probabilities = np.exp(scores - scores.max())
            probabilities /= probabilities.sum()
            receiver = str(rng.choice(choices, p=probabilities))
            event_at += timedelta(
                minutes=max(float(rng.exponential(float(dgp["mean_gap_minutes"]))), 0.01)
            )
            dyad[(sender, receiver)] += 1
            incoming[receiver] += 1
            last[(sender, receiver)] = event_at
            if rng.random() < float(observation.get("missed_event_probability", 0.0)):
                continue
            source_id = f"event-{ordinal}"
            observed_events.append(
                {
                    "source": {
                        "id": source_id,
                        "conversation_id": "simulation-conversation",
                        "sent_at": event_at,
                        "sender_id": sender,
                    },
                    "target": {"id": f"target-{ordinal}", "sender_id": receiver},
                }
            )
            observed_specs.append((source_id, event_at, sender, receiver, list(choices)))
            if rng.random() < float(observation.get("spurious_event_probability", 0.0)):
                spurious_receiver = str(rng.choice(choices))
                spurious_id = f"event-{ordinal}-spurious"
                spurious_at = event_at + timedelta(seconds=1)
                observed_events.append(
                    {
                        "source": {
                            "id": spurious_id,
                            "conversation_id": "simulation-conversation",
                            "sent_at": spurious_at,
                            "sender_id": sender,
                        },
                        "target": {
                            "id": f"target-{ordinal}-spurious",
                            "sender_id": spurious_receiver,
                        },
                    }
                )
                observed_specs.append(
                    (spurious_id, spurious_at, sender, spurious_receiver, list(choices))
                )
        opportunity, risk_sets = _synthetic_opportunity(observed_specs)
        result = InteractionDynamicsService._relational_event(
            object(), {}, observed_events, opportunity, risk_sets
        )
        metrics: dict[str, float | None] = {"coefficient_rmse": None}
        if result["status"] == "available":
            estimated = result["estimate"]["coefficients"]
            truth = scenario.truth.get("coefficients", dgp.get("coefficients", {}))
            comparable = [name for name in names if name in truth]
            if comparable:
                for name in comparable:
                    metrics[f"coefficient_bias_{name}"] = float(estimated[name]) - float(
                        truth[name]
                    )
                metrics["coefficient_rmse"] = math.sqrt(
                    sum((float(estimated[name]) - float(truth[name])) ** 2 for name in comparable)
                    / len(comparable)
                )
            metrics["maximum_absolute_coefficient"] = max(
                abs(float(estimated[name])) for name in names
            )
        return {
            "seed": seed,
            "status": result["status"],
            "reason": result.get("reason") or result.get("uncertainty", {}).get("reason"),
            "converged": result.get("estimate", {}).get("converged"),
            "sample_size": result.get("sample_size"),
            "metrics": metrics,
            "fit_eligibility": result.get("fit_eligibility"),
        }

    @staticmethod
    def _survival(scenario: SimulationScenario, seed: int) -> dict[str, Any]:
        rng = np.random.default_rng(seed)
        dgp = scenario.dgp_parameters
        observation = scenario.observation_process
        scale = float(dgp["exponential_scale_minutes"])
        event_times = rng.exponential(scale, size=int(dgp["sample_size"]))
        selected: list[float] = []
        observations: list[tuple[float, bool]] = []
        for event_time in event_times:
            if (
                observation.get("informative_selection")
                and event_time > scale
                and rng.random() > float(observation.get("long_duration_keep_probability", 1.0))
            ):
                continue
            selected.append(float(event_time))
            censor = float(
                rng.exponential(float(observation.get("censor_scale_minutes", scale * 2)))
            )
            if observation.get("censoring") == "outcome_dependent" and event_time > scale:
                censor = min(censor, float(event_time) * 0.55)
            observed = bool(event_time <= censor)
            observations.append((float(event_time if observed else censor), observed))
        result = InteractionDynamicsService._survival_summary(observations)
        estimated_median = result["estimate"]["median_minutes"]
        true_median = float(scenario.truth.get("median_minutes", scale * math.log(2)))
        interval_checks: list[bool] = []
        for point in result["estimate"]["survival_curve"]:
            if point["interval_status"] != "available":
                continue
            true_survival = math.exp(-float(point["minutes"]) / scale)
            interval_checks.append(float(point["lower"]) <= true_survival <= float(point["upper"]))
        return {
            "seed": seed,
            "status": "available" if observations else "unavailable",
            "reason": None if observations else "empty_observed_sample_after_selection",
            "sample_size": len(observations),
            "metrics": {
                "median_bias_minutes": (
                    float(estimated_median) - true_median
                    if estimated_median is not None
                    else None
                ),
                "median_relative_bias": (
                    (float(estimated_median) - true_median) / true_median
                    if estimated_median is not None and true_median > 0
                    else None
                ),
                "median_relative_error": (
                    abs(float(estimated_median) - true_median) / true_median
                    if estimated_median is not None and true_median > 0
                    else None
                ),
                "interval_coverage_fraction": (
                    sum(interval_checks) / len(interval_checks) if interval_checks else None
                ),
                "interval_point_count": float(len(interval_checks)),
                "event_fraction": (
                    result["numerator"] / result["denominator"] if result["denominator"] else None
                ),
                "selection_fraction": len(selected) / len(event_times)
                if len(event_times)
                else None,
            },
            "uncertainty": result["uncertainty"],
        }

    @staticmethod
    def _change_point(scenario: SimulationScenario, seed: int) -> dict[str, Any]:
        missing = list(scenario.observation_process.get("unknown_missing_indices", []))
        if missing:
            return {
                "seed": seed,
                "status": "unavailable",
                "reason": "unknown_missing_time_points_cannot_be_coerced_to_observed_zero",
                "metrics": {},
            }
        rng = np.random.default_rng(seed)
        dgp = scenario.dgp_parameters
        count = int(dgp["time_points"])
        if count < 6:
            return {
                "seed": seed,
                "status": "unavailable",
                "reason": "fewer_than_6_time_points",
                "metrics": {},
            }
        change_index = dgp.get("change_index")
        values = rng.normal(float(dgp["baseline"]), float(dgp["noise_sd"]), size=count)
        if change_index is not None:
            values[int(change_index) :] += float(dgp.get("shift", 0.0))
        labels = [f"t{index:03d}" for index in range(count)]
        observed_values: list[float | None] = values.tolist()
        gap_after = scenario.observation_process.get("calendar_gap_after_index")
        if gap_after is not None:
            gap_index = int(gap_after) + 1
            labels.insert(gap_index, f"t{gap_index:03d}:calendar-gap")
            observed_values.insert(gap_index, None)

        inference = SemanticStateService._search_aware_change_point_test(
            observed_values,
            labels,
            requested_draws=199,
            seed=seed,
        )
        candidates = SemanticStateService._change_points(observed_values, labels)
        if inference["status"] != "available":
            return {
                "seed": seed,
                "status": "unavailable",
                "reason": inference["reason"],
                "metrics": {},
                "candidates": candidates,
                "inference_status": "unavailable",
                "inference": inference,
            }

        truth_index = scenario.truth.get("change_index")
        location_error = None
        if truth_index is not None:
            location_error = float(
                abs(int(inference["observed"]["split_index"]) - int(truth_index))
            )
        location_bias = (
            float(int(inference["observed"]["split_index"]) - int(truth_index))
            if truth_index is not None
            else None
        )
        detected = float(float(inference["raw_p"]) <= DEFAULT_DECISION_LEVEL)
        metrics: dict[str, float | None] = {
            "changepoint_location_error": location_error,
            "changepoint_location_bias": location_bias,
            "candidate_count": float(len(candidates)),
        }
        if truth_index is None:
            metrics["false_discovery_indicator"] = detected
        else:
            metrics["detection_indicator"] = detected
        return {
            "seed": seed,
            "status": "available",
            "reason": None,
            "metrics": metrics,
            "candidates": candidates,
            "inference_status": "available",
            "inference": inference,
            "decision": "change_candidate" if detected else "no_change",
        }

    @staticmethod
    def _hmm(scenario: SimulationScenario, seed: int) -> dict[str, Any]:
        rng = np.random.default_rng(seed)
        dgp = scenario.dgp_parameters
        count = int(dgp["time_points"])
        state_count = int(dgp["state_count"])
        states = np.zeros(count, dtype=int)
        if state_count == 2:
            stay = float(dgp["transition_stay_probability"])
            for index in range(1, count):
                states[index] = states[index - 1] if rng.random() < stay else 1 - states[index - 1]
        separation = float(dgp["mean_separation"])
        observations = []
        for index, state in enumerate(states):
            center = (float(state) - 0.5) * 2 * separation if state_count == 2 else 0.0
            values = rng.normal(center, float(dgp["noise_sd"]), size=len(STATE_FEATURES))
            observations.append(
                {"month": f"t{index:03d}", **dict(zip(STATE_FEATURES, values, strict=True))}
            )
        state_model_comparison = SemanticStateService._state_reliability_report(observations)
        fitted = SemanticStateService._fit_state_parameters(observations)
        if fitted is None:
            return {
                "seed": seed,
                "status": "unavailable",
                "reason": "fewer_than_6_time_points",
                "converged": None,
                "metrics": {},
                "state_model_comparison": state_model_comparison,
            }
        inferred = [int(value) for value in fitted["labels"]]
        metrics: dict[str, float | None] = {}
        alignment: dict[str, Any] | None = None
        if state_count == 2:
            alignment = _align_labels(states.tolist(), inferred)
            metrics["state_recovery_accuracy"] = alignment["accuracy"]
        else:
            metrics["spurious_two_state_partition"] = float(len(set(inferred)) > 1)
            metrics["state_recovery_accuracy"] = None
        for comparison_state_count in (1, 2, 3):
            model = state_model_comparison.get("models", {}).get(str(comparison_state_count), {})
            held_out = model.get("held_out_likelihood", {})
            if held_out.get("status") == "available":
                metrics[f"state_{comparison_state_count}_held_out_mean_log_likelihood"] = float(
                    held_out["mean_log_likelihood_per_time_point"]
                )
        two_state_bootstrap = (
            state_model_comparison.get("models", {}).get("2", {}).get("bootstrap_stability", {})
        )
        if two_state_bootstrap.get("status") in {"available", "partial"}:
            metrics["two_state_bootstrap_assignment_agreement"] = float(
                two_state_bootstrap["mean_aligned_assignment_agreement"]
            )
        return {
            "seed": seed,
            "status": "available" if fitted["converged"] else "unavailable",
            "reason": None if fitted["converged"] else "hard_em_iteration_limit_reached",
            "converged": bool(fitted["converged"]),
            "metrics": metrics,
            "label_alignment": alignment,
            "iterations": int(fitted["iterations"]),
            "state_model_comparison": state_model_comparison,
        }

    @staticmethod
    def _receiver_null(scenario: SimulationScenario, seed: int) -> dict[str, Any]:
        rng = np.random.default_rng(seed)
        dgp = scenario.dgp_parameters
        preferred = float(dgp["preferred_receiver_probability"])
        observed_specs: list[tuple[str, datetime, str, str, list[str]]] = []
        events: list[dict[str, Any]] = []
        event_at = datetime(2025, 1, 1, tzinfo=UTC)
        for ordinal in range(int(dgp["event_count"])):
            sender = "s1" if ordinal % 2 == 0 else "s2"
            target = "r1" if sender == "s1" else "r2"
            other = "r2" if target == "r1" else "r1"
            receiver = target if rng.random() < preferred else other
            event_at += timedelta(minutes=15 + float(rng.exponential(20)))
            source_id = f"null-event-{ordinal}"
            events.append(
                {
                    "source": {
                        "id": source_id,
                        "conversation_id": "simulation-conversation",
                        "sent_at": event_at,
                        "sender_id": sender,
                    },
                    "target": {"id": f"null-target-{ordinal}", "sender_id": receiver},
                }
            )
            observed_specs.append((source_id, event_at, sender, receiver, ["r1", "r2"]))
        opportunity, risk_sets = _synthetic_opportunity(observed_specs)
        family = StatisticalSynthesisService._dyad_family(events, risk_sets, opportunity)
        result = StatisticalSynthesisService._dyad_nulls(events, risk_sets, opportunity, family)
        if result["status"] != "available":
            return {
                "seed": seed,
                "status": "unavailable",
                "reason": result.get("reason"),
                "metrics": {},
                "null_metadata": {
                    key: result.get(key)
                    for key in ("requested_draws", "accepted_draws", "distinct_worlds")
                },
            }
        rejected = [
            test
            for test in result["tests"]
            if test.get("adjusted_p") is not None
            and float(test["adjusted_p"]) <= DEFAULT_DECISION_LEVEL
        ]
        effect = scenario.truth.get("effect")
        if effect == "none":
            metrics = {
                "false_discovery_indicator": float(bool(rejected)),
                "detection_indicator": None,
            }
        else:
            targets = {tuple(item) for item in scenario.truth.get("target_dyads", [])}
            detected = {
                (test["source_id"], test["target_id"])
                for test in rejected
                if (test["source_id"], test["target_id"]) in targets
            }
            metrics = {
                "false_discovery_indicator": float(
                    any((test["source_id"], test["target_id"]) not in targets for test in rejected)
                ),
                "detection_indicator": float(bool(detected)),
            }
        return {
            "seed": seed,
            "status": "available",
            "reason": None,
            "metrics": metrics,
            "valid_null_draws": result.get("valid_null_draws"),
            "family_size": result.get("family_size"),
        }

    @staticmethod
    def _community(
        scenario: SimulationScenario,
        seed: int,
        *,
        production_parameters: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        rng = np.random.default_rng(seed)
        dgp = scenario.dgp_parameters
        count = int(dgp["actors"])
        actors = [f"actor_{index}" for index in range(count)]
        truth = {actor: int(index >= count // 2) for index, actor in enumerate(actors)}
        dropout = float(scenario.observation_process.get("actor_dropout_probability", 0.0))
        names = {actor: actor for actor in actors}

        def simulate_month() -> tuple[list[str], list[tuple[str, str, float]], str | None]:
            observed = [actor for actor in actors if rng.random() >= dropout]
            if len(observed) < 2:
                return observed, [], "fewer_than_two_observed_actors_after_churn"
            edges: list[tuple[str, str, float]] = []
            for left_index, left in enumerate(observed):
                for right in observed[left_index + 1 :]:
                    mean = (
                        float(dgp["within_weight_mean"])
                        if truth[left] == truth[right]
                        else float(dgp["between_weight_mean"])
                    )
                    weight = float(rng.poisson(mean))
                    if weight > 0:
                        edges.append((left, right, weight))
            if not edges:
                return observed, [], "no_edges_after_actor_churn"
            return observed, edges, None

        observed, edges, reason = simulate_month()
        next_observed, next_edges, next_reason = simulate_month()
        if reason is not None or next_reason is not None:
            return {
                "seed": seed,
                "status": "unavailable",
                "reason": reason or next_reason,
                "metrics": {},
            }

        estimator = scenario.estimator_configuration
        if production_parameters:
            selected_parameters = (
                NetworkSequenceService.validate_community_lineage_production_parameters(
                    production_parameters
                )
            )
            thresholds = [selected_parameters["minimum_overlap_fraction"]]
            resolutions = selected_parameters["resolution_sensitivity_values"]
            selected_resolution = selected_parameters["leiden_resolution"]
            selected_threshold: float | None = selected_parameters["minimum_overlap_fraction"]
            sensitivity_mode = "held_out_frozen_production_policy"
        else:
            selected_parameters = None
            thresholds = [
                float(value)
                for value in estimator.get("lineage_overlap_fraction_candidates", [])
            ]
            resolutions = [float(value) for value in estimator.get("resolution_candidates", [])]
            if not thresholds or not resolutions:
                return {
                    "seed": seed,
                    "status": "unavailable",
                    "reason": "community_sensitivity_grid_not_declared",
                    "metrics": {},
                }
            selected_resolution = 1.0 if 1.0 in resolutions else resolutions[0]
            selected_threshold = None
            sensitivity_mode = "development_candidate_grid"

        partitions: dict[float, tuple[dict[str, Any], dict[str, Any]]] = {}
        for resolution in resolutions:
            result = NetworkSequenceService._communities(
                edges,
                names,
                resolution=resolution,
            )
            next_result = NetworkSequenceService._communities(
                next_edges,
                names,
                resolution=resolution,
            )
            partitions[resolution] = (result, next_result)

        def community_alignment(
            observed_actors: list[str], result: dict[str, Any]
        ) -> tuple[dict[str, Any], float, int]:
            inferred: dict[str, int] = {}
            for community in result["communities"]:
                for participant in community["participants"]:
                    inferred[str(participant["id"])] = int(community["community_id"])
            shared = sorted(set(observed_actors) & set(inferred))
            true_labels = [truth[actor] for actor in shared]
            predicted_labels = [inferred[actor] for actor in shared]
            alignment = _align_labels(true_labels, predicted_labels)
            ari = float(adjusted_rand_score(true_labels, predicted_labels))
            return alignment, ari, len(shared)

        def evaluate_specification(
            resolution: float,
            minimum_overlap_fraction: float | None,
        ) -> dict[str, Any]:
            result, next_result = partitions[resolution]
            unavailable = next(
                (
                    item
                    for item in (result, next_result)
                    if item["status"] != "available"
                ),
                None,
            )
            if unavailable is not None:
                return {
                    "status": "unavailable",
                    "resolution": resolution,
                    "minimum_overlap_fraction": minimum_overlap_fraction,
                    "reason": unavailable.get("reason"),
                }
            alignment, ari, shared_count = community_alignment(observed, result)
            next_alignment, next_ari, next_shared_count = community_alignment(
                next_observed, next_result
            )
            lineage = NetworkSequenceService._community_lineage(
                [
                    {"month": "2026-01", **result},
                    {"month": "2026-02", **next_result},
                ],
                minimum_overlap_fraction=minimum_overlap_fraction,
            )
            transition = lineage["transitions"][0]
            previous_lineage = {
                actor: community["lineage_id"]
                for community in transition["previous_communities"]
                for actor in community["members"]
            }
            current_lineage = {
                actor: community["lineage_id"]
                for community in transition["current_communities"]
                for actor in community["members"]
            }
            persistent_actors = sorted(set(previous_lineage) & set(current_lineage))
            lineage_accuracy = (
                sum(
                    previous_lineage[actor] == current_lineage[actor]
                    for actor in persistent_actors
                )
                / len(persistent_actors)
                if persistent_actors
                else None
            )
            ambiguous_events = [
                event for event in lineage["events"] if event["type"] == "ambiguous_lineage"
            ]
            threshold_rejections = [
                event
                for event in lineage["events"]
                if event["type"] == "lineage_threshold_rejection"
            ]
            return {
                "status": "available",
                "resolution": resolution,
                "minimum_overlap_fraction": minimum_overlap_fraction,
                "community_recovery_accuracy": alignment["accuracy"],
                "adjusted_rand_index": ari,
                "observed_actor_count": shared_count,
                "next_community_recovery_accuracy": next_alignment["accuracy"],
                "next_adjusted_rand_index": next_ari,
                "next_observed_actor_count": next_shared_count,
                "lineage_actor_continuity_accuracy": lineage_accuracy,
                "lineage_ambiguity_event_count": len(ambiguous_events),
                "lineage_threshold_rejection_count": len(threshold_rejections),
                "lineage_persistent_actor_count": len(persistent_actors),
                "variation_of_information": transition["diagnostics"][
                    "variation_of_information"
                ],
                "label_alignment": alignment,
                "next_label_alignment": next_alignment,
                "lineage": lineage,
            }

        if selected_threshold is None:
            selected = evaluate_specification(selected_resolution, None)
        else:
            selected = evaluate_specification(selected_resolution, selected_threshold)
        if selected["status"] != "available":
            return {
                "seed": seed,
                "status": "unavailable",
                "reason": selected.get("reason"),
                "metrics": {},
            }

        sensitivity_rows = [
            evaluate_specification(resolution, threshold)
            for threshold in thresholds
            for resolution in resolutions
        ]
        metrics: dict[str, Any] = {
            "community_recovery_accuracy": selected["community_recovery_accuracy"],
            "adjusted_rand_index": selected["adjusted_rand_index"],
            "observed_actor_fraction": selected["observed_actor_count"] / len(actors),
            "next_community_recovery_accuracy": selected[
                "next_community_recovery_accuracy"
            ],
            "next_adjusted_rand_index": selected["next_adjusted_rand_index"],
            "lineage_actor_continuity_accuracy": selected[
                "lineage_actor_continuity_accuracy"
            ],
            "lineage_ambiguity_event_count": float(
                selected["lineage_ambiguity_event_count"]
            ),
            "lineage_threshold_rejection_count": float(
                selected["lineage_threshold_rejection_count"]
            ),
            "lineage_persistent_actor_count": float(selected["lineage_persistent_actor_count"]),
            "next_observed_actor_fraction": selected["next_observed_actor_count"] / len(actors),
        }
        if selected_parameters is not None:
            continuity_values = [
                float(row["lineage_actor_continuity_accuracy"])
                for row in sensitivity_rows
                if row.get("status") == "available"
                and row.get("lineage_actor_continuity_accuracy") is not None
            ]
            if continuity_values:
                metrics["lineage_resolution_sensitivity_min_continuity_accuracy"] = min(
                    continuity_values
                )
                metrics["lineage_resolution_sensitivity_continuity_range"] = max(
                    continuity_values
                ) - min(continuity_values)
                metrics["lineage_resolution_sensitivity_available_resolution_count"] = float(
                    len(continuity_values)
                )

        return {
            "seed": seed,
            "status": "available",
            "reason": None,
            "metrics": metrics,
            "label_alignment": selected["label_alignment"],
            "lineage_recovery": {
                "status": "available",
                "truth": "stable_two_community_identity_across_adjacent_months_under_actor_churn",
                "persistent_actor_count": selected["lineage_persistent_actor_count"],
                "actor_continuity_accuracy": selected[
                    "lineage_actor_continuity_accuracy"
                ],
                "ambiguity_event_count": selected["lineage_ambiguity_event_count"],
                "threshold_rejection_count": selected[
                    "lineage_threshold_rejection_count"
                ],
                "lineage": selected["lineage"],
            },
            "lineage_sensitivity": {
                "status": "available",
                "mode": sensitivity_mode,
                "overlap_metric": "jaccard",
                "selected_parameters": selected_parameters,
                "rows": sensitivity_rows,
            },
        }

    @staticmethod
    def _aggregate_metrics(repetitions: list[dict[str, Any]]) -> dict[str, Any]:
        available = [item for item in repetitions if item.get("status") == "available"]
        convergence = [
            item.get("converged") for item in repetitions if item.get("converged") is not None
        ]
        metric_names = sorted(
            {
                name
                for item in repetitions
                for name, value in item.get("metrics", {}).items()
                if value is not None
                and isinstance(value, (int, float))
                and not isinstance(value, bool)
            }
        )
        metrics: dict[str, Any] = {
            "repetitions": len(repetitions),
            "available_repetitions": len(available),
            "availability_rate": len(available) / len(repetitions) if repetitions else 0.0,
            "convergence_rate": (
                sum(bool(value) for value in convergence) / len(convergence)
                if convergence
                else None
            ),
        }
        for name in metric_names:
            values = [
                float(item["metrics"][name])
                for item in repetitions
                if item.get("metrics", {}).get(name) is not None
            ]
            metrics[f"{name}_mean"] = float(np.mean(values))
            metrics[f"{name}_sd"] = float(np.std(values, ddof=1)) if len(values) > 1 else 0.0
            metrics[f"{name}_n"] = len(values)
        if "false_discovery_indicator_mean" in metrics:
            metrics["false_discovery_rate"] = metrics["false_discovery_indicator_mean"]
        if "detection_indicator_mean" in metrics:
            metrics["detection_power"] = metrics["detection_indicator_mean"]
        if "interval_coverage_fraction_mean" in metrics:
            metrics["interval_coverage_95"] = metrics["interval_coverage_fraction_mean"]
        return metrics

    @staticmethod
    def _eligibility_observations(
        scenario: SimulationScenario,
        repetitions: list[dict[str, Any]],
        metrics: dict[str, Any],
    ) -> dict[str, Any]:
        observations: dict[str, Any] = {
            "repetitions": scenario.repetitions,
            "available_repetitions": metrics.get("available_repetitions"),
        }
        for key in (
            "event_count",
            "sample_size",
            "time_points",
            "actors",
            "communities",
        ):
            value = scenario.dgp_parameters.get(key)
            if isinstance(value, (int, float)):
                observations[key] = value
        semantic_support_pairs = {
            "minimum_occurrences": ("left_occurrences", "right_occurrences"),
            "minimum_distinct_messages": (
                "left_distinct_messages",
                "right_distinct_messages",
            ),
            "minimum_distinct_participants": (
                "left_distinct_participants",
                "right_distinct_participants",
            ),
        }
        for observation_key, (left_key, right_key) in semantic_support_pairs.items():
            left_value = scenario.dgp_parameters.get(left_key)
            right_value = scenario.dgp_parameters.get(right_key)
            if isinstance(left_value, (int, float)) and isinstance(right_value, (int, float)):
                observations[observation_key] = min(left_value, right_value)
        sample_sizes = [
            item["sample_size"]
            for item in repetitions
            if isinstance(item.get("sample_size"), (int, float))
        ]
        if sample_sizes:
            observations["observed_sample_size_min"] = min(sample_sizes)
            observations["observed_sample_size_mean"] = float(np.mean(sample_sizes))
        return observations

    @staticmethod
    def _contract_evaluation(
        metrics: dict[str, Any],
        eligibility_observations: dict[str, Any],
        contract: RecoveryReport | None,
    ) -> dict[str, Any]:
        if contract is None:
            return {
                "status": "unavailable",
                "reason": "no_frozen_development_contract_for_development_run",
                "tolerance_checks": {},
                "sample_eligibility_checks": {},
            }
        sample_checks = _evaluate_thresholds(
            eligibility_observations, contract.sample_eligibility_rules
        )
        sample_results = list(sample_checks.values())
        if not sample_results or any(item["status"] == "unavailable" for item in sample_results):
            status = "unavailable"
            tolerance_checks: dict[str, dict[str, Any]] = {}
        elif any(item["status"] == "failed" for item in sample_results):
            status = "ineligible_by_frozen_sample_rule"
            tolerance_checks = {}
        else:
            tolerance_checks = _evaluate_thresholds(metrics, contract.recovery_tolerances)
            tolerance_results = list(tolerance_checks.values())
            if not tolerance_results or any(
                item["status"] == "unavailable" for item in tolerance_results
            ):
                status = "unavailable"
            elif all(item["status"] == "passed" for item in tolerance_results):
                status = "passed_for_held_out_manifest"
            else:
                status = "failed_for_held_out_manifest"
        return {
            "status": status,
            "recovery_contract_report_id": contract.id,
            "recovery_contract_hash": contract.content_hash,
            "tolerance_checks": tolerance_checks,
            "sample_eligibility_checks": sample_checks,
        }

    @staticmethod
    def _evidence_status(
        manifest_role: str,
        repetitions: list[dict[str, Any]],
        contract_evaluation: dict[str, Any],
    ) -> str:
        if all(item.get("status") == "unavailable" for item in repetitions):
            return "engine_unavailable"
        if manifest_role == DEVELOPMENT:
            return "development_measurement_only"
        status = contract_evaluation.get("status")
        if status == "passed_for_held_out_manifest":
            return "held_out_contract_passed"
        if status == "failed_for_held_out_manifest":
            return "held_out_contract_failed"
        if status == "ineligible_by_frozen_sample_rule":
            return "held_out_sample_ineligible"
        return "held_out_contract_incomplete"


def _canonical_hash(value: Any) -> str:
    return hashlib.sha256(
        json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def _seed_schedule(template_id: str, role: str, version: str, repetitions: int) -> list[int]:
    digest = hashlib.sha256(f"{template_id}\0{role}\0{version}".encode()).digest()
    base = int.from_bytes(digest[:8], "big") % 2_000_000_000
    return [((base + 104_729 * index) % 2_147_483_646) + 1 for index in range(repetitions)]


def _synthetic_opportunity(
    specs: list[tuple[str, datetime, str, str, list[str]]],
) -> tuple[OpportunitySet, dict[str, RiskSet]]:
    opportunity_id = (
        f"synthetic-{_canonical_hash([(item[0], item[2], item[3]) for item in specs])[:24]}"
    )
    opportunity = OpportunitySet(
        id=opportunity_id,
        snapshot_id="synthetic-snapshot",
        estimand="synthetic_receiver_choice",
        policy="synthetic_frozen_risk_sets",
        policy_version="recovery-lab-risk-set@0.1.0",
        configuration={"source": "LAB-01", "synthetic": True},
        observation_profile_ids={},
        observation_profile_hashes={},
        risk_set_count=len(specs),
        resolved_sender_event_count=len(specs),
        response_opportunity_count=len(specs),
        choice_informative_count=sum(len(set(item[4])) > 1 for item in specs),
        observed_receiver_mismatch_count=0,
        excluded_observed_event_count=0,
        status="completed",
        content_hash=_canonical_hash(
            [(item[0], item[2], item[3], sorted(item[4])) for item in specs]
        ),
    )
    risk_sets = {}
    for ordinal, (source_id, event_at, sender, receiver, choices) in enumerate(specs):
        risk_sets[source_id] = RiskSet(
            id=f"risk-{ordinal}-{source_id}",
            opportunity_set_id=opportunity.id,
            ordinal=ordinal,
            event_message_id=source_id,
            conversation_id="simulation-conversation",
            event_at=event_at,
            sender_id=sender,
            observed_relation_id=None,
            observed_target_message_id=f"target-{source_id}",
            observed_receiver_id=receiver,
            eligible_receiver_ids=choices,
            eligible_receiver_count=len(choices),
            eligibility_basis="synthetic_frozen_risk_set",
            event_status="eligible",
            exclusion_reason=None,
            observed_receiver_mismatch=False,
            response_opportunity=bool(choices),
            choice_informative=len(set(choices)) > 1,
            stable_order_key={"ordinal": ordinal},
            uncertainty={"status": "synthetic_truth_known"},
        )
    return opportunity, risk_sets


def _align_labels(truth: list[int], predicted: list[int]) -> dict[str, Any]:
    if len(truth) != len(predicted) or not truth:
        return {"status": "unavailable", "mapping": {}, "accuracy": None}
    truth_labels = sorted(set(truth))
    predicted_labels = sorted(set(predicted))
    matrix = np.zeros((len(truth_labels), len(predicted_labels)), dtype=int)
    truth_index = {label: index for index, label in enumerate(truth_labels)}
    predicted_index = {label: index for index, label in enumerate(predicted_labels)}
    for truth_label, predicted_label in zip(truth, predicted, strict=True):
        matrix[truth_index[truth_label], predicted_index[predicted_label]] += 1
    rows, columns = linear_sum_assignment(-matrix)
    mapping = {
        predicted_labels[column]: truth_labels[row]
        for row, column in zip(rows, columns, strict=True)
    }
    matched = sum(
        mapping.get(predicted_label) == truth_label
        for truth_label, predicted_label in zip(truth, predicted, strict=True)
    )
    return {
        "status": "available",
        "mapping": {str(key): value for key, value in mapping.items()},
        "accuracy": matched / len(truth),
        "overlap_matrix": matrix.tolist(),
    }


def _evaluate_thresholds(
    observed: dict[str, Any], thresholds: dict[str, dict[str, Any]]
) -> dict[str, dict[str, Any]]:
    output = {}
    for metric, specification in sorted(thresholds.items()):
        value = observed.get(metric)
        operator = specification.get("operator")
        requirement = specification.get("value")
        if not isinstance(value, (int, float)) or not isinstance(requirement, (int, float)):
            output[metric] = {
                "status": "unavailable",
                "observed": value,
                "operator": operator,
                "requirement": requirement,
                "reason": "numeric_observation_or_requirement_unavailable",
            }
            continue
        if operator == "<=":
            passed = float(value) <= float(requirement)
        elif operator == ">=":
            passed = float(value) >= float(requirement)
        else:
            output[metric] = {
                "status": "unavailable",
                "observed": value,
                "operator": operator,
                "requirement": requirement,
                "reason": "unsupported_threshold_operator",
            }
            continue
        output[metric] = {
            "status": "passed" if passed else "failed",
            "observed": float(value),
            "operator": operator,
            "requirement": float(requirement),
            "reason": None,
        }
    return output

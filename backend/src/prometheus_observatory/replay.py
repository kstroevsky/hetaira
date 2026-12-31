from __future__ import annotations

import math
from collections.abc import Callable
from typing import Any

from sqlalchemy.orm import Session

from .execution_provenance import ExecutionProvenanceService
from .experimental_dynamics import ExperimentalDynamicsService
from .interaction_dynamics import (
    RETROSPECTIVE_COORDINATION_DEFINITION,
    SURVIVAL_DEFINITION,
    InteractionDynamicsService,
)
from .models import AnalysisRun, now_utc
from .object_store import ContentAddressedStore
from .observatory import ObservatoryBuilder
from .statistical_synthesis import StatisticalSynthesisService

REPLAYABLE_RUN_TYPES = frozenset(
    {
        "statistical-synthesis",
        "experimental-information-affect",
        "observatory-overview",
        "interaction-dynamics",
        "tone-foundation",
        "tone-census",
        "tone-signs",
        "tone-phrases",
        "tone-arcs",
        "tone-follow-ups",
        "tone-change",
        "tone-reactions",
        "tone-lsm",
        "tone-lifecycle",
        "tone-voices",
        "tone-frames",
        "tone-chills",
        "tone-shapes",
        "tone-shifts",
        "tone-stickers",
        "tone-cascades",
    }
)


class ExecutionReplayService:
    """Explicit repeat-execution and output comparison seam under frozen logical identity."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def replay(
        self,
        run_id: str,
        *,
        force_replay: bool = False,
        baseline_attempt_id: str | None = None,
        environment_override: dict[str, Any] | None = None,
        compute_override: Callable[[AnalysisRun], dict[str, Any]] | None = None,
        store: ContentAddressedStore | None = None,
    ) -> dict[str, Any]:
        run = self.session.get(AnalysisRun, run_id)
        if run is None:
            raise LookupError("analysis run not found")
        if run.status != "completed":
            raise ValueError("only completed analysis runs can be replayed")
        logical_spec_hash = run.configuration.get("fingerprint")
        if not isinstance(logical_spec_hash, str) or not logical_spec_hash:
            return {
                "status": "unavailable",
                "reason": "logical_specification_fingerprint_not_recorded",
                "replayed": False,
                "run_id": run.id,
                "logical_identity_unchanged": True,
                "logical_specification_hash": None,
            }
        if compute_override is None and run.run_type not in REPLAYABLE_RUN_TYPES:
            return {
                "status": "unavailable",
                "reason": f"method_replay_not_implemented_for_{run.run_type}",
                "replayed": False,
                "run_id": run.id,
                "logical_identity_unchanged": True,
                "logical_specification_hash": logical_spec_hash,
            }

        provenance = ExecutionProvenanceService(self.session)
        compatibility = provenance.evaluate_environment_compatibility(
            run.id,
            baseline_attempt_id=baseline_attempt_id,
            environment_override=environment_override,
        )
        baseline_attempt = compatibility["baseline_attempt"]
        if compatibility["status"] == "unavailable" or baseline_attempt is None:
            return {
                "status": "unavailable",
                "reason": compatibility["reason"],
                "replayed": False,
                "run_id": run.id,
                "logical_identity_unchanged": True,
                "logical_specification_hash": logical_spec_hash,
            }
        if not baseline_attempt.output_content_hash or not baseline_attempt.output_object_path:
            return {
                "status": "unavailable",
                "reason": "baseline_execution_output_provenance_unavailable",
                "replayed": False,
                "run_id": run.id,
                "logical_identity_unchanged": True,
                "logical_specification_hash": logical_spec_hash,
                "baseline_attempt": provenance._attempt_payload(baseline_attempt),
            }

        if compatibility["status"] == "compatible" and not force_replay:
            return {
                "status": "reused_compatible_execution",
                "replayed": False,
                "run_id": run.id,
                "logical_identity_unchanged": True,
                "logical_specification_hash": logical_spec_hash,
                "producing_attempt": provenance._attempt_payload(baseline_attempt),
                "environment": compatibility["environment"],
            }

        baseline_retained = provenance.read_attempt_output(
            run.id, baseline_attempt.id, store=store
        )
        try:
            candidate_output = (
                compute_override(run)
                if compute_override is not None
                else self._compute_for_run(run)
            )
            candidate_attempt = provenance.start_attempt(
                run,
                status="running",
                environment_override=environment_override,
            )
            self.session.flush()
            candidate_hash = provenance.record_attempt_output(
                candidate_attempt,
                logical_specification_hash=logical_spec_hash,
                canonical_output=candidate_output,
                store=store,
            )
            candidate_attempt.status = "completed"
            candidate_attempt.completed_at = now_utc()
            self.session.flush()
            candidate_retained = provenance.read_attempt_output(
                run.id, candidate_attempt.id, store=store
            )
            policy = baseline_attempt.environment_policy.get("compatibility_contract", {})
            declared_metrics = set((policy.get("numerical_tolerances") or {}).keys())
            numerical_pairs = _numerical_comparison_pairs(
                run.run_type,
                baseline_retained["output"],
                candidate_retained["output"],
                declared_metrics=declared_metrics,
            )
            comparison = provenance.compare_attempts(
                run.id,
                baseline_attempt_id=baseline_attempt.id,
                candidate_attempt_id=candidate_attempt.id,
                baseline_output_hash=baseline_attempt.output_content_hash,
                candidate_output_hash=candidate_hash,
                numerical_comparisons=numerical_pairs,
            )
            candidate_attempt.replay_comparison = {
                "baseline_attempt_id": baseline_attempt.id,
                "baseline_output_hash": baseline_attempt.output_content_hash,
                "candidate_output_hash": candidate_hash,
                "force_replay": force_replay,
                "comparison": comparison,
            }
            self.session.commit()
        except Exception:
            self.session.rollback()
            raise
        return {
            "status": "replayed",
            "replayed": True,
            "run_id": run.id,
            "logical_identity_unchanged": True,
            "logical_specification_hash": logical_spec_hash,
            "baseline_attempt": provenance._attempt_payload(baseline_attempt),
            "candidate_attempt": provenance._attempt_payload(candidate_attempt),
            "comparison": comparison,
        }

    def _compute_for_run(self, run: AnalysisRun) -> dict[str, Any]:
        if run.run_type == "statistical-synthesis":
            return StatisticalSynthesisService(self.session).replay_compute(run)
        if run.run_type == "experimental-information-affect":
            return ExperimentalDynamicsService(self.session).replay_compute(run)
        if run.run_type == "observatory-overview":
            return ObservatoryBuilder(self.session).replay_compute(run)
        if run.run_type == "interaction-dynamics":
            return InteractionDynamicsService(self.session).replay_compute(run)
        if run.run_type in REPLAYABLE_RUN_TYPES and str(run.run_type).startswith("tone-"):
            from .tone.compute import replay_tone_run

            return replay_tone_run(self.session, run)
        raise ValueError(f"unsupported replay run type: {run.run_type}")


def _finite_number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    numeric = float(value)
    return numeric if math.isfinite(numeric) else None


def _extract_numerical_metrics(run_type: str, output: dict[str, Any]) -> dict[str, float]:
    metrics: dict[str, float] = {}
    if run_type == "statistical-synthesis":
        nulls = output.get("null_models") or {}
        tests = nulls.get("tests") or []
        if isinstance(tests, list):
            event_counts = [
                count
                for item in tests
                if isinstance(item, dict)
                and (count := _finite_number(item.get("event_count"))) is not None
            ]
            metrics["reply_event_count"] = float(sum(event_counts))
            z_scores = [
                z
                for item in tests
                if isinstance(item, dict) and (z := _finite_number(item.get("z_score"))) is not None
            ]
            if z_scores:
                metrics["mean_dyad_z_score"] = sum(z_scores) / len(z_scores)
        raw_valid_draws = (
            nulls.get("accepted_draws")
            if nulls.get("accepted_draws") is not None
            else nulls.get("valid_draws")
        )
        valid_draws = _finite_number(raw_valid_draws)
        if valid_draws is not None:
            metrics["null_valid_draws"] = valid_draws
        group_model = output.get("regularized_group_effects_reply_model") or {}
        fixed_effects = group_model.get("fixed_effects") or {}
        intercept = fixed_effects.get("intercept") if isinstance(fixed_effects, dict) else None
        if isinstance(intercept, dict):
            log_odds = _finite_number(intercept.get("log_odds"))
            if log_odds is not None:
                metrics["group_effects_intercept"] = log_odds
    elif run_type == "experimental-information-affect":
        affect = output.get("linguistic_affect_dynamics") or {}
        if (messages := _finite_number(affect.get("messages"))) is not None:
            metrics["message_count"] = messages
        if affect.get("status") != "retired":
            if (
                nonzero := _finite_number(affect.get("messages_with_nonzero_signal"))
            ) is not None:
                metrics["messages_with_affect_signal"] = nonzero
            trajectory = affect.get("monthly_trajectory") or []
            if isinstance(trajectory, list):
                weighted_sum = 0.0
                total_weight = 0.0
                for item in trajectory:
                    if not isinstance(item, dict):
                        continue
                    val = _finite_number(item.get("valence"))
                    weight = _finite_number(item.get("messages"))
                    if val is not None and weight is not None and weight > 0:
                        weighted_sum += val * weight
                        total_weight += weight
                if total_weight > 0:
                    metrics["mean_affect_valence"] = weighted_sum / total_weight
    elif str(run_type).startswith("tone-"):
        if (fact_count := _finite_number(output.get("fact_count"))) is not None:
            metrics["tone_fact_count"] = fact_count
    elif run_type == "observatory-overview":
        snapshot = output.get("snapshot") or {}
        dimensions = output.get("dimensions") or {}
        source = dimensions.get("source") or {}
        if (
            msg_count := _finite_number(
                source.get("messages")
                if source.get("messages") is not None
                else snapshot.get("message_count")
            )
        ) is not None:
            metrics["message_count"] = msg_count
        if (p_count := _finite_number(source.get("participants"))) is not None:
            metrics["participant_count"] = p_count
        reply = dimensions.get("reply_structure") or {}
        if (reply_count := _finite_number(reply.get("resolved_reply_relations"))) is not None:
            metrics["reply_edge_count"] = reply_count
    elif run_type == "interaction-dynamics":
        measurements = output.get("measurements") or {}
        survival = measurements.get(SURVIVAL_DEFINITION) or {}
        if (sample_size := _finite_number(survival.get("sample_size"))) is not None:
            metrics["explicit_reply_events"] = sample_size
        if (surv_events := _finite_number(survival.get("numerator"))) is not None:
            metrics["survival_event_count"] = surv_events
        coord = measurements.get("directional-coordination@0.3.0") or {}
        retro = measurements.get(RETROSPECTIVE_COORDINATION_DEFINITION) or {}
        estimate_pairs = (
            coord.get("estimate")
            if isinstance(coord.get("estimate"), list)
            else retro.get("estimate")
        )
        if isinstance(estimate_pairs, list):
            metrics["coordination_dyad_count"] = float(len(estimate_pairs))
        rem = measurements.get("relational-event-choice@0.3.0") or {}
        rem_estimate = rem.get("estimate") if isinstance(rem.get("estimate"), dict) else {}
        coefficients = (
            rem_estimate.get("coefficients")
            if isinstance(rem_estimate.get("coefficients"), dict)
            else {}
        )
        finite_coeffs = [
            val
            for raw_val in coefficients.values()
            if (val := _finite_number(raw_val)) is not None
        ]
        if finite_coeffs:
            metrics["receiver_choice_mean_coefficient"] = sum(finite_coeffs) / len(finite_coeffs)
    return metrics


def _numerical_comparison_pairs(
    run_type: str,
    baseline_output: dict[str, Any],
    candidate_output: dict[str, Any],
    *,
    declared_metrics: set[str],
) -> dict[str, dict[str, float]]:
    baseline_metrics = _extract_numerical_metrics(run_type, baseline_output)
    candidate_metrics = _extract_numerical_metrics(run_type, candidate_output)
    shared = sorted(
        metric
        for metric in (set(baseline_metrics) & set(candidate_metrics))
        if not declared_metrics or metric in declared_metrics
    )
    return {
        metric: {
            "baseline": baseline_metrics[metric],
            "candidate": candidate_metrics[metric],
        }
        for metric in shared
    }

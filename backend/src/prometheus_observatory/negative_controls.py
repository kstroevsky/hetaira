from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from .analysis_resources import AnalysisResourceService
from .availability import (
    KNOWN,
    UNKNOWN,
    retrospective_fit_scope,
    revision_availability,
    snapshot_availability,
    utc,
)
from .config import get_settings
from .models import (
    AnalysisRun,
    AnalysisTask,
    AnalyticalArtifact,
    Corpus,
    CorpusSnapshot,
    DependencyFingerprint,
    KnowledgeEvent,
    PopulationManifest,
    PropositionCluster,
    new_id,
)
from .object_store import ContentAddressedStore
from .populations import SNAPSHOT_MESSAGE_SELECTOR, PopulationManifestService
from .validity import provisional_validity_report

ANALYSIS_VERSION = "negative-control@0.1.0"
RUN_TYPE = "negative-control"
ARTIFACT_TYPE = "negative-control"

CONTROL_TYPES = {
    "temporal_reversal",
    "dyad_shuffle",
    "topic_shuffle",
    "unrelated_concept_uptake",
    "pseudo_reply_target",
    "time_reversed_point_process",
}
EXECUTED_CONTROL_TYPES = {
    "temporal_reversal",
    "unrelated_concept_uptake",
    "dyad_shuffle",
    "pseudo_reply_target",
}

NULL_HYPOTHESES = {
    "temporal_reversal": (
        "future confirmed exposure should not explain an already-observed uptake or stance state"
    ),
    "dyad_shuffle": (
        "receiver association should disappear under the production legal dyad-label null"
    ),
    "topic_shuffle": (
        "the claimed effect should not persist after topic labels are shuffled within legal blocks"
    ),
    "unrelated_concept_uptake": (
        "exposure to the source concept should not predict later uptake of a predeclared unrelated "
        "control concept"
    ),
    "pseudo_reply_target": (
        "the claimed receiver structure should not persist under production pseudo-reply targets"
    ),
    "time_reversed_point_process": (
        "a fitted directional timing process should not retain its claimed direction after event "
        "time reversal"
    ),
}

DIAGNOSTIC_TRANSFORMATIONS = {
    "temporal_reversal": "future_exposure_tested_against_prior_state",
    "unrelated_concept_uptake": (
        "source_exposure_tested_against_unrelated_control_concept_uptake"
    ),
    "dyad_shuffle": "within_block_receiver_label_permutation_null",
    "topic_shuffle": "within_block_topic_label_permutation_null",
    "pseudo_reply_target": "production_pseudo_reply_target_null",
    "time_reversed_point_process": "event_time_reversed_directional_timing_null",
}


def _canonical_hash(payload: Any) -> str:
    raw = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
        default=str,
    ).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _identity_key(reference: dict[str, Any]) -> str:
    scope = reference.get("scope", "UNKNOWN")
    cluster_id = reference.get("cluster_id")
    version = reference.get("cluster_version")
    if cluster_id is not None:
        return f"{scope}:{cluster_id}:v{version}"
    return f"{scope}:{_canonical_hash(reference)}"


def _aware(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


class NegativeControlService:
    def __init__(
        self,
        session: Session,
        *,
        population_store: ContentAddressedStore | None = None,
    ) -> None:
        self.session = session
        self.population_store = population_store

    def execute(
        self,
        corpus_id: str,
        *,
        baseline_run_id: str,
        population_manifest_id: str,
        control_type: str,
        parameters: dict[str, Any] | None = None,
    ) -> AnalyticalArtifact:
        if control_type not in CONTROL_TYPES:
            raise ValueError(f"unsupported negative control type: {control_type}")
        corpus = self.session.get(Corpus, corpus_id)
        if corpus is None:
            raise LookupError("corpus not found")
        baseline = self.session.get(AnalysisRun, baseline_run_id)
        if baseline is None:
            raise LookupError("baseline analysis run not found")
        if baseline.status != "completed" or baseline.completed_at is None:
            raise ValueError("negative controls require a completed baseline analysis run")
        snapshot = self.session.get(CorpusSnapshot, baseline.snapshot_id)
        if snapshot is None or snapshot.corpus_id != corpus_id:
            raise ValueError("baseline analysis run does not belong to the requested corpus")
        population = self.session.get(PopulationManifest, population_manifest_id)
        if population is None:
            raise LookupError("population manifest not found")
        if population.snapshot_id != snapshot.id:
            raise ValueError("population manifest must use the baseline snapshot")
        if population.status != "completed":
            raise ValueError("negative controls require a completed population manifest")

        normalized_parameters = dict(parameters or {})
        resource_preflight = AnalysisResourceService(self.session).require_allowed(
            snapshot,
            RUN_TYPE,
            effective_input_count=population.population_count,
            effective_input_unit="population_members",
            effective_input_basis="frozen_population_manifest",
        )
        if control_type in EXECUTED_CONTROL_TYPES:
            self._require_full_snapshot_population(population)
            message_ids = self._population_message_ids(population)
        else:
            message_ids = set()
        source_runs = self._source_runs(
            baseline,
            control_type,
            normalized_parameters,
        )
        application = self._application(
            control_type,
            population,
            normalized_parameters,
        )
        baseline_identity = self._baseline_identity(baseline)
        source_run_identities = [self._baseline_identity(run) for run in source_runs]
        source_bindings = self._source_bindings(
            baseline,
            control_type,
            source_runs,
        )
        fingerprint = _canonical_hash(
            {
                "analysis_version": ANALYSIS_VERSION,
                "baseline_identity": baseline_identity,
                "source_run_identities": source_run_identities,
                "source_bindings": source_bindings,
                "population_manifest_id": population.id,
                "population_content_hash": population.content_hash,
                "negative_control": application,
                "parameters": normalized_parameters,
            }
        )
        existing = self.session.scalar(
            select(AnalyticalArtifact).where(
                AnalyticalArtifact.artifact_type == ARTIFACT_TYPE,
                AnalyticalArtifact.fingerprint == fingerprint,
            )
        )
        if existing is not None:
            return existing

        measurement = self._measure(
            baseline,
            control_type,
            normalized_parameters,
            message_ids,
            source_runs,
        )
        run = AnalysisRun(
            id=new_id(),
            snapshot_id=snapshot.id,
            run_type=RUN_TYPE,
            status="running",
            progress=0,
            started_at=datetime.now(UTC),
            configuration={
                "analysis_version": ANALYSIS_VERSION,
                "fingerprint": fingerprint,
                "baseline_run_id": baseline.id,
                "baseline_run_identity": baseline_identity,
                "source_run_identities": source_run_identities,
                "source_bindings": source_bindings,
                "population_manifest_id": population.id,
                "population_content_hash": population.content_hash,
                "negative_control": application,
                "parameters": normalized_parameters,
                "resource_preflight": resource_preflight,
                "deterministic_expected": True,
                "determinism_notes": (
                    "control execution is deterministic for pinned source artifacts, frozen "
                    "population membership, and explicitly supplied control parameters"
                ),
            },
        )
        task = AnalysisTask(
            id=new_id(),
            run_id=run.id,
            task_key="execute_negative_control",
            status="running",
            progress=0,
            idempotency_key=f"{RUN_TYPE}:{fingerprint}",
            checkpoint={},
        )
        self.session.add_all([run, task])
        self.session.flush()
        self.session.add_all(
            [
                DependencyFingerprint(
                    id=new_id(),
                    task_id=task.id,
                    dependency_type="baseline_analysis_run",
                    dependency_key=baseline.id,
                    fingerprint=baseline_identity["content_hash"],
                ),
                DependencyFingerprint(
                    id=new_id(),
                    task_id=task.id,
                    dependency_type="population_manifest",
                    dependency_key=population.id,
                    fingerprint=population.content_hash,
                ),
            ]
        )
        for source_run, source_identity in zip(
            source_runs, source_run_identities, strict=True
        ):
            self.session.add(
                DependencyFingerprint(
                    id=new_id(),
                    task_id=task.id,
                    dependency_type="negative_control_source_run",
                    dependency_key=source_run.id,
                    fingerprint=source_identity["content_hash"],
                )
            )
        for binding in source_bindings:
            self.session.add(
                DependencyFingerprint(
                    id=new_id(),
                    task_id=task.id,
                    dependency_type=str(binding["dependency_type"]),
                    dependency_key=str(binding["dependency_key"]),
                    fingerprint=str(binding["fingerprint"]),
                )
            )

        consumption_manifest_body = {
            "schema": "hetaira.negative-control-consumption.v1",
            "baseline_run_id": baseline.id,
            "baseline_identity_hash": baseline_identity["content_hash"],
            "population_manifest_id": population.id,
            "population_content_hash": population.content_hash,
            "source_run_identities": source_run_identities,
            "source_bindings": source_bindings,
        }
        consumption_manifest = {
            **consumption_manifest_body,
            "content_hash": _canonical_hash(consumption_manifest_body),
        }
        temporal_scope = self._temporal_scope(
            snapshot,
            baseline,
            control_type,
            source_runs,
            computed_at=datetime.now(UTC),
        )

        payload = {
            "schema": "hetaira.negative-control.v1",
            "analysis_version": ANALYSIS_VERSION,
            "corpus_id": corpus_id,
            "snapshot_id": snapshot.id,
            "baseline_run_id": baseline.id,
            "population_manifest_id": population.id,
            "population_hash": population.population_hash,
            "temporal_scope": temporal_scope,
            "consumption_manifest": consumption_manifest,
            "negative_control": {
                key: value for key, value in application.items() if key != "source_population_hash"
            },
            "source_constraints": {
                "population_manifest_id": population.id,
                "population_content_hash": population.content_hash,
                "population_hash": population.population_hash,
                "population_count": population.population_count,
            },
            "measurement": measurement,
            "control_outcome": "unavailable",
            "control_outcome_reason": (
                "no universal pass/fail threshold is defined; a decision rule must be frozen in "
                "the specification family before interpreting this diagnostic"
            ),
            "scientific_status": "diagnostic_only",
            "failure_semantics": (
                "diagnostic_against_claimed_interpretation_not_proof_of_negation"
            ),
        }
        encoded = json.dumps(
            payload,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
            default=str,
        ).encode("utf-8")
        effective_sample_size = measurement.get("denominator")
        validity_unavailable_reasons = [
            "negative_control_is_diagnostic_not_scientific_validation",
            "control_pass_fail_rule_not_frozen",
            *(
                [str(measurement["reason"])]
                if measurement.get("status") == "unavailable"
                and measurement.get("reason")
                else []
            ),
            *(
                temporal_scope["unknown_reasons"]
                if temporal_scope["availability_status"] != KNOWN
                else []
            ),
        ]
        artifact = AnalyticalArtifact(
            id=new_id(),
            corpus_id=corpus_id,
            snapshot_id=snapshot.id,
            run_id=run.id,
            artifact_type=ARTIFACT_TYPE,
            analysis_version=ANALYSIS_VERSION,
            fingerprint=fingerprint,
            content_hash=hashlib.sha256(encoded).hexdigest(),
            payload=payload,
            validity_report=provisional_validity_report(
                run_id=run.id,
                execution_status="completed",
                sample_size=(
                    int(effective_sample_size)
                    if isinstance(effective_sample_size, int)
                    and effective_sample_size >= 0
                    else None
                ),
                unavailable_reasons=list(dict.fromkeys(validity_unavailable_reasons)),
            ),
        )
        self.session.add(artifact)
        task.status = "completed"
        task.progress = 1
        task.checkpoint = {
            "artifact_id": artifact.id,
            "measurement_status": measurement.get("status"),
        }
        run.status = "completed"
        run.progress = 1
        run.completed_at = datetime.now(UTC)
        self.session.commit()
        return artifact

    def artifact(
        self,
        corpus_id: str,
        *,
        run_id: str | None = None,
    ) -> AnalyticalArtifact:
        query = select(AnalyticalArtifact).where(
            AnalyticalArtifact.corpus_id == corpus_id,
            AnalyticalArtifact.artifact_type == ARTIFACT_TYPE,
        )
        if run_id is not None:
            query = query.where(AnalyticalArtifact.run_id == run_id)
        artifact = self.session.scalar(
            query.order_by(AnalyticalArtifact.created_at.desc(), AnalyticalArtifact.id.desc())
        )
        if artifact is None:
            raise LookupError("negative-control artifact not found")
        return artifact

    def _measure(
        self,
        baseline: AnalysisRun,
        control_type: str,
        parameters: dict[str, Any],
        message_ids: set[str],
        source_runs: list[AnalysisRun],
    ) -> dict[str, Any]:
        if control_type == "temporal_reversal":
            return self._temporal_reversal(baseline, message_ids, source_runs)
        if control_type == "unrelated_concept_uptake":
            return self._unrelated_concept_uptake(baseline, parameters, message_ids)
        if control_type == "dyad_shuffle":
            artifact = self._baseline_artifact(baseline, "statistical-synthesis")
            result = artifact.payload.get("null_models")
            if not isinstance(result, dict):
                raise ValueError(
                    "statistical-synthesis artifact has no production dyad null output"
                )
            return {
                "status": result.get("status", "unavailable"),
                "execution_mode": "bound_existing_production_control",
                "producer": artifact.analysis_version,
                "baseline_artifact_id": artifact.id,
                "baseline_artifact_hash": artifact.content_hash,
                "result": result,
            }
        if control_type == "pseudo_reply_target":
            artifact = self._baseline_artifact(baseline, "network-sequence-dynamics")
            result = artifact.payload.get("receiver_choice_gof")
            if not isinstance(result, dict):
                raise ValueError(
                    "network-sequence artifact has no production pseudo-reply receiver control"
                )
            return {
                "status": result.get("status", "unavailable"),
                "execution_mode": "bound_existing_production_control",
                "producer": artifact.analysis_version,
                "baseline_artifact_id": artifact.id,
                "baseline_artifact_hash": artifact.content_hash,
                "result": result,
            }
        if control_type == "topic_shuffle":
            self._require_baseline_type(baseline, "semantic-state-dynamics")
            return {
                "status": "unavailable",
                "reason": "pinned_per_message_topic_control_contract_not_defined",
                "required_contract": (
                    "versioned per-message topic assignments plus a frozen legal-block shuffle "
                    "policy"
                ),
                "execution_mode": "withheld_instead_of_weak_fallback",
            }
        if control_type == "time_reversed_point_process":
            self._require_baseline_type(baseline, "network-sequence-dynamics")
            return {
                "status": "unavailable",
                "reason": "fitted_point_process_timing_model_not_available",
                "required_model": (
                    "fitted REM or Hawkes timing model with simulated temporal histories"
                ),
                "execution_mode": "withheld_instead_of_moment_baseline_substitution",
            }
        raise AssertionError(f"unreachable negative control type: {control_type}")

    def _temporal_reversal(
        self,
        baseline: AnalysisRun,
        message_ids: set[str],
        source_runs: list[AnalysisRun],
    ) -> dict[str, Any]:
        if baseline.run_type == "stance-trajectories":
            if len(source_runs) != 1:
                raise ValueError(
                    "stance temporal reversal requires one pinned knowledge-flow exposure run"
                )
            return self._stance_temporal_reversal(
                baseline,
                source_runs[0],
                message_ids,
            )
        self._require_baseline_type(baseline, "knowledge-flow")
        if source_runs:
            raise ValueError("knowledge-flow temporal reversal does not accept source runs")
        events = self._knowledge_events(baseline, message_ids)
        exposures = [
            item
            for item in events
            if item.event_type == "EXPOSED"
            and item.actor_id is not None
            and item.review.get("state") == "CONFIRMED"
        ]
        reuses = [
            item
            for item in events
            if item.event_type == "REUSED"
            and item.actor_id is not None
            and item.review.get("state") in {"PROVISIONAL", "CONFIRMED"}
        ]
        first_exposure: dict[tuple[str, str], KnowledgeEvent] = {}
        for item in exposures:
            key = (str(item.actor_id), _identity_key(item.identity_reference))
            current = first_exposure.get(key)
            if current is None or _aware(item.event_at) < _aware(current.event_at):
                first_exposure[key] = item
        prior_uptake = 0
        rows: list[dict[str, Any]] = []
        for (actor_id, identity_key), exposure in sorted(first_exposure.items()):
            matching = [
                item
                for item in reuses
                if str(item.actor_id) == actor_id
                and _identity_key(item.identity_reference) == identity_key
                and _aware(item.event_at) < _aware(exposure.event_at)
            ]
            has_prior = bool(matching)
            prior_uptake += int(has_prior)
            rows.append(
                {
                    "actor_id": actor_id,
                    "identity_key": identity_key,
                    "future_exposure_event_id": exposure.id,
                    "future_exposure_at": _aware(exposure.event_at).isoformat(),
                    "prior_uptake": has_prior,
                    "prior_uptake_event_ids": [item.id for item in matching],
                }
            )
        denominator = len(rows)
        if denominator == 0:
            return {
                "status": "unavailable",
                "reason": "no_confirmed_concept_specific_exposure_pairs",
                "denominator": 0,
                "effect_value": None,
                "effect_scale": "rate",
                "unit": "actor_identity_pair",
            }
        return {
            "status": "available",
            "estimand": (
                "rate of actor×identity pairs whose first confirmed exposure occurs after already "
                "observed reuse of the same identity"
            ),
            "unit": "actor_identity_pair",
            "denominator": denominator,
            "prior_uptake_count": prior_uptake,
            "effect_value": prior_uptake / denominator,
            "effect_scale": "rate",
            "rows": rows,
        }

    def _stance_temporal_reversal(
        self,
        baseline: AnalysisRun,
        exposure_run: AnalysisRun,
        message_ids: set[str],
    ) -> dict[str, Any]:
        artifact = self._baseline_artifact(baseline, "stance-trajectories")
        exposures = [
            item
            for item in self._knowledge_events(exposure_run, message_ids)
            if item.event_type == "EXPOSED"
            and item.actor_id is not None
            and item.review.get("state") == "CONFIRMED"
            and item.identity_reference.get("scope") == "PROPOSITION"
        ]
        first_exposure: dict[tuple[str, str], KnowledgeEvent] = {}
        for item in exposures:
            key = (str(item.actor_id), _identity_key(item.identity_reference))
            current = first_exposure.get(key)
            if current is None or _aware(item.event_at) < _aware(current.event_at):
                first_exposure[key] = item

        eligible_stance: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
        observed_stance_target_keys: set[str] = set()
        observed_stance_cluster_ids: set[str] = set()
        for event in artifact.payload.get("stance_events", []):
            if not isinstance(event, dict):
                continue
            target = event.get("target")
            reference = target.get("identity_reference") if isinstance(target, dict) else None
            if not isinstance(reference, dict) or reference.get("cluster_id") is None:
                continue
            cluster_id = str(reference["cluster_id"])
            stance_key = f"PROPOSITION:{cluster_id}:v{reference.get('cluster_version')}"
            observed_stance_target_keys.add(stance_key)
            observed_stance_cluster_ids.add(cluster_id)
            if (
                event.get("speaker_position_eligible") is True
                and str(event.get("source_message_id") or "") in message_ids
            ):
                eligible_stance[(str(event.get("holder_id")), stance_key)].append(event)
        for event in artifact.payload.get("epistemic_events", []):
            if not isinstance(event, dict):
                continue
            target = event.get("target")
            reference = target.get("identity_reference") if isinstance(target, dict) else None
            if not isinstance(reference, dict) or reference.get("cluster_id") is None:
                continue
            cluster_id = str(reference["cluster_id"])
            stance_key = f"PROPOSITION:{cluster_id}:v{reference.get('cluster_version')}"
            observed_stance_target_keys.add(stance_key)
            observed_stance_cluster_ids.add(cluster_id)

        identity_run_id = baseline.configuration.get("semantic_identity_run_id")
        clusters = (
            list(
                self.session.scalars(
                    select(PropositionCluster).where(
                        PropositionCluster.run_id == str(identity_run_id)
                    )
                )
            )
            if identity_run_id
            else []
        )
        clusters_by_id_ver = {(cluster.id, cluster.version): cluster for cluster in clusters}
        lineage_adj: dict[str, set[str]] = defaultdict(set)
        clusters_by_key: dict[str, list[str]] = defaultdict(list)
        for cluster in clusters:
            clusters_by_key[cluster.cluster_key].append(cluster.id)
            for pred_id in cluster.predecessor_ids or []:
                pred_str = str(pred_id)
                lineage_adj[cluster.id].add(pred_str)
                lineage_adj[pred_str].add(cluster.id)
        for key_ids in clusters_by_key.values():
            if len(key_ids) > 1:
                for left in key_ids:
                    for right in key_ids:
                        if left != right:
                            lineage_adj[left].add(right)
        observed_lineage_cluster_ids: set[str] = set(observed_stance_cluster_ids)
        queue = list(observed_stance_cluster_ids)
        while queue:
            current_id = queue.pop()
            for neighbor in lineage_adj.get(current_id, ()):
                if neighbor not in observed_lineage_cluster_ids:
                    observed_lineage_cluster_ids.add(neighbor)
                    queue.append(neighbor)
        stance_cutoff = _aware(baseline.completed_at or artifact.created_at)
        superseded_before_cutoff = {
            str(pred_id)
            for cluster in clusters
            if _aware(cluster.created_at) <= stance_cutoff
            for pred_id in (cluster.predecessor_ids or [])
        }

        prior_stance_count = 0
        rows: list[dict[str, Any]] = []
        unmatched_exclusions: list[dict[str, Any]] = []
        for (actor_id, identity_key), exposure in sorted(first_exposure.items()):
            exp_cluster_id = str(exposure.identity_reference.get("cluster_id") or "")
            exp_cluster_version = exposure.identity_reference.get("cluster_version")
            incompatibility_reason: str | None = None
            if identity_key not in observed_stance_target_keys:
                cluster = clusters_by_id_ver.get((exp_cluster_id, exp_cluster_version))
                if cluster is not None:
                    if exp_cluster_id in observed_lineage_cluster_ids:
                        incompatibility_reason = "stance_artifact_targets_different_cluster_version"
                    elif exp_cluster_id in superseded_before_cutoff:
                        incompatibility_reason = (
                            "exposure_cluster_version_superseded_before_stance_freeze"
                        )
                    elif _aware(cluster.created_at) > stance_cutoff:
                        incompatibility_reason = (
                            "exposure_cluster_version_created_after_stance_freeze"
                        )
                elif clusters_by_id_ver:
                    incompatibility_reason = "exposure_cluster_version_not_in_stance_identity_run"
            if incompatibility_reason is not None:
                unmatched_exclusions.append(
                    {
                        "actor_id": actor_id,
                        "identity_key": identity_key,
                        "future_exposure_event_id": exposure.id,
                        "reason": incompatibility_reason,
                    }
                )
                continue

            prior = [
                event
                for event in eligible_stance.get((actor_id, identity_key), [])
                if _aware(datetime.fromisoformat(str(event["occurred_at"])))
                < _aware(exposure.event_at)
            ]
            has_prior = bool(prior)
            prior_stance_count += int(has_prior)
            rows.append(
                {
                    "actor_id": actor_id,
                    "identity_key": identity_key,
                    "future_exposure_event_id": exposure.id,
                    "future_exposure_at": _aware(exposure.event_at).isoformat(),
                    "prior_stance_observed": has_prior,
                    "prior_stance_event_ids": [str(event["id"]) for event in prior],
                    "prior_positions": [event.get("position") for event in prior],
                }
            )
        denominator = len(rows)
        if denominator == 0:
            return {
                "status": "unavailable",
                "reason": (
                    "incompatible_identity_versions_between_stance_and_exposure"
                    if unmatched_exclusions
                    else "no_confirmed_proposition_exposure_pairs_for_stance_control"
                ),
                "denominator": 0,
                "effect_value": None,
                "effect_scale": "rate",
                "unit": "actor_proposition_identity_pair",
                "unmatched_identity_version_count": len(unmatched_exclusions),
                "unmatched_identity_version_exclusions": unmatched_exclusions,
            }
        return {
            "status": "available",
            "estimand": (
                "rate of actor×proposition-identity pairs whose first confirmed exposure occurs "
                "after an already-observed eligible stance toward the same identity"
            ),
            "unit": "actor_proposition_identity_pair",
            "denominator": denominator,
            "prior_stance_count": prior_stance_count,
            "effect_value": prior_stance_count / denominator,
            "effect_scale": "rate",
            "exposure_run_id": exposure_run.id,
            "unmatched_identity_version_count": len(unmatched_exclusions),
            "unmatched_identity_version_exclusions": unmatched_exclusions,
            "rows": rows,
        }

    def _unrelated_concept_uptake(
        self,
        baseline: AnalysisRun,
        parameters: dict[str, Any],
        message_ids: set[str],
    ) -> dict[str, Any]:
        self._require_baseline_type(baseline, "knowledge-flow")
        pairs = self._unrelated_pairs(parameters)
        events = self._knowledge_events(baseline, message_ids)
        exposures = [
            item
            for item in events
            if item.event_type == "EXPOSED"
            and item.actor_id is not None
            and item.review.get("state") == "CONFIRMED"
        ]
        reuses = [
            item
            for item in events
            if item.event_type == "REUSED"
            and item.actor_id is not None
            and item.review.get("state") in {"PROVISIONAL", "CONFIRMED"}
        ]
        exposure_by_source: dict[str, dict[str, KnowledgeEvent]] = defaultdict(dict)
        for exposure in exposures:
            source_key = _identity_key(exposure.identity_reference)
            actor_id = str(exposure.actor_id)
            current = exposure_by_source[source_key].get(actor_id)
            if current is None or _aware(exposure.event_at) < _aware(current.event_at):
                exposure_by_source[source_key][actor_id] = exposure

        denominator = 0
        unrelated_uptake = 0
        prior_target_uptake_excluded = 0
        rows: list[dict[str, Any]] = []
        for pair in pairs:
            source_key = pair["source_identity_key"]
            target_key = pair["target_identity_key"]
            for actor_id, exposure in sorted(exposure_by_source.get(source_key, {}).items()):
                prior_target = [
                    item
                    for item in reuses
                    if str(item.actor_id) == actor_id
                    and _identity_key(item.identity_reference) == target_key
                    and _aware(item.event_at) <= _aware(exposure.event_at)
                ]
                if prior_target:
                    prior_target_uptake_excluded += 1
                    continue
                matching = [
                    item
                    for item in reuses
                    if str(item.actor_id) == actor_id
                    and _identity_key(item.identity_reference) == target_key
                    and _aware(item.event_at) > _aware(exposure.event_at)
                ]
                denominator += 1
                has_uptake = bool(matching)
                unrelated_uptake += int(has_uptake)
                rows.append(
                    {
                        **pair,
                        "actor_id": actor_id,
                        "source_exposure_event_id": exposure.id,
                        "source_exposure_at": _aware(exposure.event_at).isoformat(),
                        "target_uptake": has_uptake,
                        "target_uptake_event_ids": [item.id for item in matching],
                    }
                )
        if denominator == 0:
            return {
                "status": "unavailable",
                "reason": "no_confirmed_exposure_for_predeclared_unrelated_pairs",
                "denominator": 0,
                "effect_value": None,
                "effect_scale": "rate",
                "unit": "actor_source_target_pair",
                "pair_count": len(pairs),
                "prior_target_uptake_excluded_count": prior_target_uptake_excluded,
            }
        return {
            "status": "available",
            "estimand": (
                "rate of actor×predeclared-source/target pairs with target-identity reuse after a "
                "confirmed source-identity exposure"
            ),
            "unit": "actor_source_target_pair",
            "denominator": denominator,
            "unrelated_uptake_count": unrelated_uptake,
            "effect_value": unrelated_uptake / denominator,
            "effect_scale": "rate",
            "pair_count": len(pairs),
            "prior_target_uptake_excluded_count": prior_target_uptake_excluded,
            "rows": rows,
        }

    def _knowledge_events(
        self,
        baseline: AnalysisRun,
        message_ids: set[str],
    ) -> list[KnowledgeEvent]:
        return [
            item
            for item in self.session.scalars(
                select(KnowledgeEvent)
                .where(KnowledgeEvent.analysis_run_id == baseline.id)
                .order_by(KnowledgeEvent.event_at, KnowledgeEvent.id)
            )
            if item.source_message_id is not None
            and str(item.source_message_id) in message_ids
        ]

    @staticmethod
    def _unrelated_pairs(parameters: dict[str, Any]) -> list[dict[str, str]]:
        raw_pairs = parameters.get("unrelated_identity_pairs")
        if not isinstance(raw_pairs, list) or not raw_pairs:
            raise ValueError(
                "unrelated_concept_uptake requires predeclared unrelated_identity_pairs"
            )
        normalized: list[dict[str, str]] = []
        seen: set[tuple[str, str]] = set()
        for raw in raw_pairs:
            if not isinstance(raw, dict):
                raise ValueError("unrelated_identity_pairs entries must be objects")
            source = str(raw.get("source_identity_key", "")).strip()
            target = str(raw.get("target_identity_key", "")).strip()
            basis = str(raw.get("unrelatedness_basis", "")).strip()
            if not source or not target or not basis:
                raise ValueError(
                    "unrelated identity pairs require source_identity_key, target_identity_key, "
                    "and unrelatedness_basis"
                )
            if source == target:
                raise ValueError("unrelated control identities must be distinct")
            key = (source, target)
            if key in seen:
                raise ValueError("unrelated_identity_pairs must not contain duplicates")
            seen.add(key)
            normalized.append(
                {
                    "source_identity_key": source,
                    "target_identity_key": target,
                    "unrelatedness_basis": basis,
                }
            )
        return normalized

    def _baseline_artifact(
        self,
        baseline: AnalysisRun,
        artifact_type: str,
    ) -> AnalyticalArtifact:
        self._require_baseline_type(baseline, artifact_type)
        artifact = self.session.scalar(
            select(AnalyticalArtifact).where(
                AnalyticalArtifact.run_id == baseline.id,
                AnalyticalArtifact.artifact_type == artifact_type,
            )
        )
        if artifact is None:
            raise LookupError(f"{artifact_type} baseline artifact not found")
        return artifact

    def _source_bindings(
        self,
        baseline: AnalysisRun,
        control_type: str,
        source_runs: list[AnalysisRun],
    ) -> list[dict[str, Any]]:
        if control_type == "temporal_reversal":
            if baseline.run_type == "knowledge-flow":
                return self._knowledge_run_bindings(baseline)
            if baseline.run_type == "stance-trajectories":
                if len(source_runs) != 1:
                    raise ValueError(
                        "stance temporal reversal requires one pinned knowledge-flow exposure run"
                    )
                stance_artifact = self._baseline_artifact(baseline, "stance-trajectories")
                bindings = [
                    self._artifact_binding(stance_artifact),
                    *self._knowledge_run_bindings(source_runs[0]),
                ]
                identity_run_id = baseline.configuration.get("semantic_identity_run_id")
                if identity_run_id:
                    bindings.append(
                        self._proposition_cluster_lineage_binding(
                            baseline, str(identity_run_id)
                        )
                    )
                return bindings
            self._require_baseline_type(baseline, "knowledge-flow")
        if control_type == "unrelated_concept_uptake":
            self._require_baseline_type(baseline, "knowledge-flow")
            return self._knowledge_run_bindings(baseline)
        if control_type == "dyad_shuffle":
            return [
                self._artifact_binding(
                    self._baseline_artifact(baseline, "statistical-synthesis")
                )
            ]
        if control_type == "pseudo_reply_target":
            return [
                self._artifact_binding(
                    self._baseline_artifact(baseline, "network-sequence-dynamics")
                )
            ]
        return []

    def _knowledge_run_bindings(self, run: AnalysisRun) -> list[dict[str, Any]]:
        bindings = [self._knowledge_event_binding(run)]
        outcome_run_id = run.configuration.get("outcome_run_id")
        if outcome_run_id:
            outcome_run = self.session.get(AnalysisRun, str(outcome_run_id))
            if (
                outcome_run is None
                or outcome_run.run_type != "outcome-events"
                or outcome_run.snapshot_id != run.snapshot_id
            ):
                raise ValueError(
                    "pinned outcome run does not belong to the knowledge-flow snapshot"
                )
            bindings.append(self._outcome_state_binding(outcome_run))
        return bindings

    def _proposition_cluster_lineage_binding(
        self,
        baseline: AnalysisRun,
        semantic_identity_run_id: str,
    ) -> dict[str, Any]:
        identity_run = self.session.get(AnalysisRun, semantic_identity_run_id)
        if (
            identity_run is None
            or identity_run.run_type != "semantic-identity"
            or identity_run.snapshot_id != baseline.snapshot_id
        ):
            raise ValueError(
                "semantic identity run does not belong to the stance/exposure snapshot"
            )
        clusters = list(
            self.session.scalars(
                select(PropositionCluster)
                .where(PropositionCluster.run_id == identity_run.id)
                .order_by(PropositionCluster.id)
            )
        )
        lineage_identity = [
            {
                "id": item.id,
                "cluster_key": item.cluster_key,
                "version": item.version,
                "predecessor_ids": list(item.predecessor_ids or []),
                "decision_type": item.decision_type,
                "status": item.status,
                "content_hash": item.content_hash,
            }
            for item in clusters
        ]
        return {
            "dependency_type": "proposition_cluster_lineage",
            "dependency_key": semantic_identity_run_id,
            "fingerprint": _canonical_hash(lineage_identity),
            "cluster_count": len(lineage_identity),
        }

    def _outcome_state_binding(self, outcome_run: AnalysisRun) -> dict[str, Any]:
        from .outcomes import OutcomeService

        manifest = OutcomeService(self.session).consumption_manifest_for_run(outcome_run)
        return {
            "dependency_type": "outcome_state_set",
            "dependency_key": outcome_run.id,
            "fingerprint": manifest["content_hash"],
            "object_count": manifest["object_count"],
            "event_count": manifest["event_count"],
            "episode_goal_count": manifest["episode_goal_count"],
        }

    @staticmethod
    def _optional_datetime(value: Any) -> datetime | None:
        if value is None:
            return None
        if isinstance(value, datetime):
            return utc(value)
        try:
            return utc(datetime.fromisoformat(str(value)))
        except ValueError:
            return None

    def _temporal_scope(
        self,
        snapshot: CorpusSnapshot,
        baseline: AnalysisRun,
        control_type: str,
        source_runs: list[AnalysisRun],
        *,
        computed_at: datetime,
    ) -> dict[str, Any]:
        from .knowledge_flow import KnowledgeFlowService
        from .outcomes import OutcomeService

        source_avail = snapshot_availability(self.session, snapshot.id)
        scope = retrospective_fit_scope(
            source_avail,
            computed_at=computed_at,
            fit_applicable=False,
        )
        unknown_reasons: list[str] = []
        dependency_times: list[datetime] = []
        source_time = self._optional_datetime(scope.get("max_input_available_at"))
        snapshot_inputs_known = (
            scope.get("input_availability_status") == KNOWN and source_time is not None
        )
        dependencies_known = snapshot_inputs_known
        if snapshot_inputs_known and source_time is not None:
            dependency_times.append(source_time)
        elif scope.get("input_availability_status") != KNOWN:
            unknown_reasons.append("source_revision_availability_unknown")
        else:
            unknown_reasons.append("empty_snapshot_no_event_availability")

        checked_runs = [baseline, *source_runs]
        source_run_availability: list[dict[str, Any]] = []
        kf_service = KnowledgeFlowService(self.session)
        outcome_service = OutcomeService(self.session)

        for run in checked_runs:
            if run.run_type == "knowledge-flow":
                events = list(
                    self.session.scalars(
                        select(KnowledgeEvent)
                        .where(
                            KnowledgeEvent.analysis_run_id == run.id,
                            KnowledgeEvent.snapshot_id == snapshot.id,
                            KnowledgeEvent.corpus_id == snapshot.corpus_id,
                        )
                        .order_by(KnowledgeEvent.id)
                    )
                )
                run_known = snapshot_inputs_known
                run_times: list[datetime] = (
                    [source_time] if (snapshot_inputs_known and source_time) else []
                )
                run_reasons: list[str] = []
                if not snapshot_inputs_known:
                    run_reasons.append(
                        "source_revision_availability_unknown"
                        if scope.get("input_availability_status") != KNOWN
                        else "empty_snapshot_no_event_availability"
                    )
                for event in events:
                    observed = utc(event.observed_at)
                    reviewed = (
                        self._optional_datetime(event.review.get("reviewed_at"))
                        if isinstance(event.review, dict)
                        else None
                    )
                    for stamp in (observed, reviewed):
                        if stamp is not None:
                            run_times.append(stamp)
                    if event.source_revision_id is not None:
                        try:
                            rev_avail = revision_availability(
                                self.session, event.source_revision_id
                            )
                        except (LookupError, ValueError):
                            run_known = False
                            run_reasons.append("source_revision_availability_unknown")
                            continue
                        if rev_avail.status != KNOWN or rev_avail.evidence_available_at is None:
                            run_known = False
                            run_reasons.append("source_revision_availability_unknown")
                        else:
                            run_times.append(rev_avail.evidence_available_at)

                # Propagate consumed semantic-identity availability (when pinned)
                if run.configuration.get("semantic_identity_run_id"):
                    id_scope = kf_service._semantic_identity_scope(
                        run, source_avail, events=events
                    )
                    id_time = self._optional_datetime(id_scope.get("available_at"))
                    if id_scope.get("availability_status") == KNOWN and id_time is not None:
                        run_times.append(id_time)
                    else:
                        run_known = False
                        run_reasons.append(
                            str(id_scope.get("reason") or "semantic_identity_availability_unknown")
                        )

                # Propagate pinned outcome_run_id availability (when pinned)
                pinned_outcome_id = run.configuration.get("outcome_run_id")
                if pinned_outcome_id:
                    outcome_run = self.session.get(AnalysisRun, str(pinned_outcome_id))
                    if (
                        outcome_run is None
                        or outcome_run.run_type != "outcome-events"
                        or outcome_run.snapshot_id != snapshot.id
                    ):
                        run_known = False
                        run_reasons.append("pinned_outcome_run_scope_mismatch")
                    else:
                        out_scope = outcome_service.availability_summary_for_run(outcome_run)
                        out_time = self._optional_datetime(out_scope.get("available_at"))
                        if (
                            out_scope.get("availability_status") == KNOWN
                            and out_time is not None
                        ):
                            run_times.append(out_time)
                        else:
                            run_known = False
                            run_reasons.extend(
                                out_scope.get("unknown_reasons")
                                or ["outcome_availability_unknown"]
                            )

                max_run_time = max(run_times) if run_known and run_times else None
                if run_known and max_run_time is not None:
                    dependency_times.append(max_run_time)
                else:
                    dependencies_known = False
                    unknown_reasons.extend(run_reasons or ["knowledge_flow_availability_unknown"])
                source_run_availability.append(
                    {
                        "run_id": run.id,
                        "run_type": run.run_type,
                        "availability_status": KNOWN if max_run_time is not None else UNKNOWN,
                        "available_at": max_run_time.isoformat() if max_run_time else None,
                    }
                )
            elif run.run_type == "stance-trajectories":
                artifact = self.session.scalar(
                    select(AnalyticalArtifact).where(
                        AnalyticalArtifact.run_id == run.id,
                        AnalyticalArtifact.artifact_type == "stance-trajectories",
                    )
                )
                stance_scope = (
                    artifact.payload.get("temporal_scope")
                    if artifact is not None and isinstance(artifact.payload, dict)
                    else None
                )
                if isinstance(stance_scope, dict):
                    stance_status = stance_scope.get("availability_status")
                    stance_time = self._optional_datetime(stance_scope.get("available_at"))
                    if (
                        stance_status == KNOWN
                        and stance_time is not None
                        and snapshot_inputs_known
                    ):
                        dependency_times.append(stance_time)
                        source_run_availability.append(
                            {
                                "run_id": run.id,
                                "run_type": run.run_type,
                                "availability_status": KNOWN,
                                "available_at": stance_time.isoformat(),
                            }
                        )
                    else:
                        dependencies_known = False
                        unknown_reasons.append("stance_trajectory_availability_unknown")
                        extra = stance_scope.get("unknown_reasons")
                        if isinstance(extra, list):
                            unknown_reasons.extend(str(item) for item in extra)
                        source_run_availability.append(
                            {
                                "run_id": run.id,
                                "run_type": run.run_type,
                                "availability_status": UNKNOWN,
                                "available_at": None,
                            }
                        )
                else:
                    dependencies_known = False
                    unknown_reasons.append("legacy_stance_availability_unknown")
                    source_run_availability.append(
                        {
                            "run_id": run.id,
                            "run_type": run.run_type,
                            "availability_status": UNKNOWN,
                            "available_at": None,
                        }
                    )
            else:
                # Never substitute wall-clock run.completed_at for evidence availability:
                # inspect baseline artifact's temporal_scope when present, else snapshot input time.
                artifact = self.session.scalar(
                    select(AnalyticalArtifact)
                    .where(AnalyticalArtifact.run_id == run.id)
                    .order_by(AnalyticalArtifact.created_at.desc(), AnalyticalArtifact.id.desc())
                )
                artifact_scope = (
                    artifact.payload.get("temporal_scope")
                    if artifact is not None and isinstance(artifact.payload, dict)
                    else None
                )
                if isinstance(artifact_scope, dict):
                    art_status = artifact_scope.get("availability_status")
                    if art_status is None:
                        art_status = artifact_scope.get("input_availability_status")
                    art_time = self._optional_datetime(
                        artifact_scope.get("available_at")
                        or artifact_scope.get("max_dependency_available_at")
                        or artifact_scope.get("max_input_available_at")
                    )
                    if art_status == KNOWN and art_time is not None and snapshot_inputs_known:
                        dependency_times.append(art_time)
                        source_run_availability.append(
                            {
                                "run_id": run.id,
                                "run_type": run.run_type,
                                "availability_status": KNOWN,
                                "available_at": art_time.isoformat(),
                            }
                        )
                    else:
                        dependencies_known = False
                        unknown_reasons.append(f"{run.run_type}_availability_unknown")
                        extra = artifact_scope.get("unknown_reasons")
                        if isinstance(extra, list):
                            unknown_reasons.extend(str(item) for item in extra)
                        source_run_availability.append(
                            {
                                "run_id": run.id,
                                "run_type": run.run_type,
                                "availability_status": UNKNOWN,
                                "available_at": None,
                            }
                        )
                elif snapshot_inputs_known and source_time is not None:
                    source_run_availability.append(
                        {
                            "run_id": run.id,
                            "run_type": run.run_type,
                            "availability_status": KNOWN,
                            "available_at": source_time.isoformat(),
                        }
                    )
                else:
                    dependencies_known = False
                    source_run_availability.append(
                        {
                            "run_id": run.id,
                            "run_type": run.run_type,
                            "availability_status": UNKNOWN,
                            "available_at": None,
                        }
                    )

        available_at = max(dependency_times) if dependencies_known and dependency_times else None
        dedup_reasons = sorted(set(unknown_reasons))
        return {
            **scope,
            "mode": "DIAGNOSTIC_NEGATIVE_CONTROL",
            "control_type": control_type,
            "diagnostic_transformation": DIAGNOSTIC_TRANSFORMATIONS[control_type],
            "availability_status": KNOWN if available_at is not None else UNKNOWN,
            "available_at": available_at.isoformat() if available_at else None,
            "max_dependency_available_at": available_at.isoformat() if available_at else None,
            "source_availability": source_run_availability,
            "unknown_reasons": dedup_reasons,
            "predictive_eligible": False,
            "predictive_reason": (
                "negative_control_diagnostic_transformation_is_not_an_eligible_predictor"
            ),
        }

    @staticmethod
    def _artifact_binding(artifact: AnalyticalArtifact) -> dict[str, Any]:
        return {
            "dependency_type": "negative_control_source_artifact",
            "dependency_key": artifact.id,
            "fingerprint": artifact.content_hash,
            "artifact_type": artifact.artifact_type,
            "analysis_version": artifact.analysis_version,
        }

    def _knowledge_event_binding(self, run: AnalysisRun) -> dict[str, Any]:
        snapshot = self.session.get(CorpusSnapshot, run.snapshot_id)
        if snapshot is None:
            raise LookupError("knowledge-flow snapshot not found")
        events = list(
            self.session.scalars(
                select(KnowledgeEvent)
                .where(
                    KnowledgeEvent.analysis_run_id == run.id,
                    KnowledgeEvent.snapshot_id == run.snapshot_id,
                    KnowledgeEvent.corpus_id == snapshot.corpus_id,
                )
                .order_by(KnowledgeEvent.id)
            )
        )
        event_identity = [
            {"event_id": item.id, "content_hash": item.content_hash} for item in events
        ]
        return {
            "dependency_type": "knowledge_event_set",
            "dependency_key": run.id,
            "fingerprint": _canonical_hash(event_identity),
            "event_count": len(event_identity),
        }

    def _source_runs(
        self,
        baseline: AnalysisRun,
        control_type: str,
        parameters: dict[str, Any],
    ) -> list[AnalysisRun]:
        if control_type != "temporal_reversal" or baseline.run_type != "stance-trajectories":
            if "exposure_run_id" in parameters:
                raise ValueError(
                    "exposure_run_id is only valid for stance temporal-reversal controls"
                )
            return []
        exposure_run_id = str(parameters.get("exposure_run_id", "")).strip()
        if not exposure_run_id:
            raise ValueError(
                "stance temporal reversal requires a pinned knowledge-flow exposure_run_id"
            )
        exposure_run = self.session.get(AnalysisRun, exposure_run_id)
        if exposure_run is None:
            raise LookupError("knowledge-flow exposure run not found")
        if exposure_run.run_type != "knowledge-flow":
            raise ValueError("exposure_run_id must identify a knowledge-flow run")
        if exposure_run.status != "completed" or exposure_run.completed_at is None:
            raise ValueError("knowledge-flow exposure run must be completed")
        if exposure_run.snapshot_id != baseline.snapshot_id:
            raise ValueError("stance and exposure runs must use the same snapshot")
        stance_identity_run = baseline.configuration.get("semantic_identity_run_id")
        exposure_identity_run = exposure_run.configuration.get("semantic_identity_run_id")
        if not stance_identity_run or stance_identity_run != exposure_identity_run:
            raise ValueError(
                "stance and exposure runs must share the same semantic identity dependency"
            )
        identity_run = self.session.get(AnalysisRun, str(stance_identity_run))
        if (
            identity_run is None
            or identity_run.run_type != "semantic-identity"
            or identity_run.snapshot_id != baseline.snapshot_id
        ):
            raise ValueError(
                "semantic identity run does not belong to the stance/exposure snapshot"
            )
        return [exposure_run]

    @staticmethod
    def _require_baseline_type(baseline: AnalysisRun, run_type: str) -> None:
        if baseline.run_type != run_type:
            raise ValueError(f"negative control requires a completed {run_type} baseline run")

    def _population_service(self) -> PopulationManifestService:
        if self.population_store is None:
            self.population_store = ContentAddressedStore(get_settings().object_store)
        return PopulationManifestService(self.session, self.population_store)

    def _population_message_ids(self, population: PopulationManifest) -> set[str]:
        service = self._population_service()
        message_ids: set[str] = set()
        cursor: int | None = None
        while True:
            page = service.page_members(population.id, after_ordinal=cursor, limit=200)
            for item in page["items"]:
                if item.get("object_type") != "message_revision":
                    raise ValueError(
                        "negative controls currently require message_revision population members"
                    )
                message_ids.add(str(item["object_id"]))
            cursor = page["next_cursor"]
            if cursor is None:
                break
        return message_ids

    def _require_full_snapshot_population(self, population: PopulationManifest) -> None:
        if population.selector != SNAPSHOT_MESSAGE_SELECTOR:
            raise ValueError(
                "executed negative controls currently require the complete snapshot-message "
                "population"
            )
        verification = self._population_service().verify_snapshot_membership(population.id)
        if not verification["matches"] or not verification["population_hash_matches"]:
            raise ValueError(
                "executed negative controls currently require the complete verified snapshot "
                "population"
            )

    @staticmethod
    def _baseline_identity(run: AnalysisRun) -> dict[str, Any]:
        identity = {
            "analysis_run_id": run.id,
            "snapshot_id": run.snapshot_id,
            "run_type": run.run_type,
            "status": run.status,
            "completed_at": run.completed_at.isoformat() if run.completed_at is not None else None,
            "configuration": run.configuration,
        }
        return {**identity, "content_hash": _canonical_hash(identity)}

    @staticmethod
    def _application(
        control_type: str,
        population: PopulationManifest,
        parameters: dict[str, Any],
    ) -> dict[str, Any]:
        application: dict[str, Any] = {
            "control_type": control_type,
            "null_hypothesis": NULL_HYPOTHESES[control_type],
            "source_population_hash": population.population_hash,
            "execution_version": ANALYSIS_VERSION,
            "source_constraint_policy": (
                "verified_complete_snapshot_population"
                if control_type in EXECUTED_CONTROL_TYPES
                else "frozen_population_manifest_unexecuted_control"
            ),
        }
        if control_type == "dyad_shuffle":
            application["legal_block_keys"] = ["conversation_id"]
            application["legal_block_policy"] = "full_conversation_observation_block-v1"
        elif control_type == "topic_shuffle":
            block_keys = parameters.get("legal_block_keys")
            if not isinstance(block_keys, list) or not block_keys or not all(
                isinstance(item, str) and item.strip() for item in block_keys
            ):
                raise ValueError("topic_shuffle requires predeclared legal_block_keys")
            application["legal_block_keys"] = [str(item) for item in block_keys]
        elif control_type == "unrelated_concept_uptake":
            application["pairing_policy"] = "explicit_predeclared_unrelated_pairs-v1"
        elif control_type == "pseudo_reply_target":
            application["opportunity_policy"] = (
                "event_time_eligible_receiver_sets_from_production_receiver_choice_gof"
            )
        elif control_type == "time_reversed_point_process":
            application["required_timing_model"] = "fitted_REM_or_Hawkes"
        elif control_type == "temporal_reversal":
            application["direction"] = "future_to_past"
        return application

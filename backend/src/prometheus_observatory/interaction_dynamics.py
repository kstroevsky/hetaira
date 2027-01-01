from __future__ import annotations

import hashlib
import itertools
import json
import math
import re
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from datetime import UTC, datetime
from statistics import NormalDist
from typing import Any

import numpy as np
from scipy.optimize import minimize
from sqlalchemy import insert, select
from sqlalchemy.orm import Session, aliased

from .analysis_resources import AnalysisResourceService
from .availability import retrospective_fit_scope, snapshot_availability
from .config import get_settings
from .execution_provenance import DEFAULT_COMPATIBILITY_FIELDS, ExecutionProvenanceService
from .fit_eligibility import (
    computational_guard,
    eligibility_check,
    optimization_diagnostics,
    recovery_gated_fit_eligibility,
)
from .measurement_uncertainty import (
    REPLY_EDGE_SENSITIVITY_SPECIFICATIONS,
    SensitivitySpecificationResult,
    compare_measurement_specifications,
    source_native_reply_uncertainty_input,
)
from .models import (
    AnalysisRun,
    Annotation,
    Conversation,
    CorpusSnapshot,
    DerivationEdge,
    MeasurementDefinition,
    MeasurementResult,
    Message,
    MessageRevision,
    ObservationWindow,
    OpportunitySet,
    ResponseRelation,
    RiskSet,
    SegmentationMembership,
    SegmentationRun,
    SnapshotMessageRevision,
    SourceCompletenessProfile,
    Span,
    new_id,
    now_utc,
)
from .object_store import ContentAddressedStore
from .opportunities import OpportunityService
from .populations import PopulationExclusion, PopulationManifestService, PopulationMember
from .selectors import (
    resolve_completed_dependency_run,
    resolve_corpus_snapshot,
    resolve_opportunity_set,
    resolve_segmentation_run,
)
from .validity import provisional_validity_report, resolved_validity_report

ANALYSIS_VERSION = "interaction-dynamics@0.12.0"
EXPLICIT_REPLY_POPULATION_SELECTOR_VERSION = "interaction-explicit-reply-population@1"
SURVIVAL_DEFINITION = "response-survival@0.6.0"
RETROSPECTIVE_COORDINATION_DEFINITION = "retrospective-whole-snapshot-coordination@0.1.0"
COORDINATION_CONFIGURATION: dict[str, Any] = {
    "version": "pre-event-matched-coordination-v1",
    "history_lookback": "all_strict_prior_same_conversation_history",
    "minimum_prior_responder_messages": 1,
    "matched_control_count": 1,
    "matched_control_time_basis": "nearest_responder_message_strictly_before_target",
    "matched_control_reply_policy": "exclude_source_native_explicit_reply_messages",
    "dialogue_act_match_policy": "exact_label_set_when_pinned_annotations_available",
    "topic_match_policy": "unavailable_without_pinned_as_of_topic_annotations",
    "cluster_unit": "frozen_segmentation_episode_within_conversation",
    "bootstrap_repetitions": 1000,
    "bootstrap_seed": 43117,
}
SURVIVAL_CONFIGURATION: dict[str, Any] = {
    "version": "response-survival-cluster-sensitivity-v1",
    "cluster_unit": "frozen_segmentation_episode_within_conversation",
    "bootstrap_repetitions": 1000,
    "bootstrap_seed": 73129,
}
FUNCTION_WORDS = {"и", "а", "но", "что", "как", "если", "то", "же", "ли", "бы", "не"}
PRONOUNS = {"я", "ты", "он", "она", "мы", "вы", "они", "это", "тот", "эта"}
PARTICLES = {"же", "ли", "бы", "ведь", "вот", "даже", "только", "именно"}
TOKEN = re.compile(r"\w+", re.UNICODE)
EMOJI = re.compile("[\U0001f300-\U0001faff]")
SCAN_BATCH = 1000
INSERT_BATCH = 1000


def _fetch_scalar_rows(
    session: Session, statement: Any, *, batch_size: int = SCAN_BATCH
) -> list[Any]:
    result = session.execute(statement.execution_options(yield_per=batch_size))
    rows: list[Any] = []
    while True:
        chunk = result.fetchmany(batch_size)
        if not chunk:
            break
        rows.extend(chunk)
    return rows


def _core_insert(session: Session, model: Any, rows: list[dict[str, Any]]) -> None:
    for start in range(0, len(rows), INSERT_BATCH):
        session.execute(insert(model), rows[start : start + INSERT_BATCH])


class InteractionDynamicsService:
    def __init__(
        self,
        session: Session,
        *,
        population_store: ContentAddressedStore | None = None,
    ) -> None:
        self.session = session
        self.population_store = population_store

    def _population_service(self) -> PopulationManifestService:
        if self.population_store is None:
            self.population_store = ContentAddressedStore(get_settings().object_store)
        return PopulationManifestService(self.session, self.population_store)

    def create(
        self,
        corpus_id: str,
        *,
        snapshot_id: str | None = None,
        segmentation_run_id: str | None = None,
        opportunity_set_id: str | None = None,
        foundation_run_id: str | None = None,
        conversation_graph_run_id: str | None = None,
    ) -> AnalysisRun:
        _corpus, snapshot = resolve_corpus_snapshot(self.session, corpus_id, snapshot_id)
        resource_preflight = AnalysisResourceService(self.session).require_allowed(
            snapshot, "interaction-dynamics"
        )
        source_availability = snapshot_availability(self.session, snapshot.id)
        opportunity_service = OpportunityService(self.session)
        opportunity_set = resolve_opportunity_set(
            self.session, snapshot.id, opportunity_set_id
        )
        segmentation_run = resolve_segmentation_run(
            self.session, snapshot.id, segmentation_run_id
        )
        foundation_run = (
            resolve_completed_dependency_run(
                self.session,
                snapshot_id=snapshot.id,
                run_type="deterministic-foundation",
                run_id=foundation_run_id,
            )
            if foundation_run_id is not None
            else None
        )
        conversation_run = (
            resolve_completed_dependency_run(
                self.session,
                snapshot_id=snapshot.id,
                run_type="conversation-graph",
                run_id=conversation_graph_run_id,
            )
            if conversation_graph_run_id is not None
            else None
        )
        coordination_dependencies = self._coordination_dependencies(
            snapshot.id, segmentation_run, foundation_run=foundation_run
        )
        survival_population_dependencies = self._survival_population_dependencies(
            snapshot.id, foundation_run=foundation_run
        )
        reply_uncertainty_dependency = self._reply_uncertainty_dependency(
            snapshot.id, conversation_run=conversation_run
        )
        messages = self._messages(snapshot.id)
        events = self._events(snapshot.id, messages)
        population_service = self._population_service()
        event_population = population_service.commit(
            snapshot_id=snapshot.id,
            selector="interaction_dynamics_explicit_reply_relations",
            selector_version=EXPLICIT_REPLY_POPULATION_SELECTOR_VERSION,
            members=[
                PopulationMember(
                    object_type="response_relation",
                    object_id=event["relation_id"],
                    conversation_id=event["source"]["conversation_id"],
                )
                for event in events
            ],
            exclusions=[],
            resolved_dependency_runs={},
            selector_metadata={
                "relation_type": "REPLIES_TO",
                "explicit": True,
                "event_source": "source_native",
            },
        )
        event_population_dependency = population_service.payload(event_population.id)
        population_dependency_fingerprint = json.dumps(
            survival_population_dependencies,
            sort_keys=True,
            separators=(",", ":"),
        )
        reply_uncertainty_fingerprint = json.dumps(
            reply_uncertainty_dependency,
            sort_keys=True,
            separators=(",", ":"),
        )
        fingerprint = hashlib.sha256(
            (
                f"{snapshot.id}:{snapshot.manifest_hash}:{ANALYSIS_VERSION}:explicit-replies:"
                f"{opportunity_set.content_hash}:"
                f"{event_population.content_hash}:"
                f"{population_dependency_fingerprint}:"
                f"{json.dumps(coordination_dependencies, sort_keys=True, separators=(',', ':'))}:"
                f"{reply_uncertainty_fingerprint}:"
                f"{json.dumps(COORDINATION_CONFIGURATION, sort_keys=True, separators=(',', ':'))}:"
                f"{json.dumps(SURVIVAL_CONFIGURATION, sort_keys=True, separators=(',', ':'))}"
            ).encode()
        ).hexdigest()
        existing = next(
            (
                run
                for run in self.session.scalars(
                    select(AnalysisRun).where(
                        AnalysisRun.snapshot_id == snapshot.id,
                        AnalysisRun.run_type == "interaction-dynamics",
                        AnalysisRun.status == "completed",
                    )
                )
                if run.configuration.get("fingerprint") == fingerprint
            ),
            None,
        )
        if existing:
            return existing
        compatibility_policy = {
            "version": "interaction-dynamics-compatibility@1",
            "required_equal_fields": list(DEFAULT_COMPATIBILITY_FIELDS),
            "allowed_difference_fields": [],
            "numerical_tolerances": {
                "explicit_reply_events": {"absolute": 0.0},
                "survival_event_count": {"absolute": 0.0},
                "coordination_dyad_count": {"absolute": 0.0},
                "receiver_choice_mean_coefficient": {"absolute": 1e-5, "relative": 1e-5},
            },
        }
        run = AnalysisRun(
            id=new_id(),
            snapshot_id=snapshot.id,
            run_type="interaction-dynamics",
            status="running",
            progress=0,
            started_at=datetime.now(UTC),
            configuration={
                "analysis_version": ANALYSIS_VERSION,
                "event_source": "source_native_REPLIES_TO_only",
                "event_population_manifest": event_population_dependency,
                "opportunity_set_id": opportunity_set.id,
                "opportunity_set_hash": opportunity_set.content_hash,
                "opportunity_policy": opportunity_set.configuration,
                "coordination_dependencies": coordination_dependencies,
                "coordination_configuration": COORDINATION_CONFIGURATION,
                "survival_segmentation_run_id": segmentation_run.id,
                "survival_segmentation_fingerprint": segmentation_run.fingerprint,
                "survival_configuration": SURVIVAL_CONFIGURATION,
                "survival_population_dependencies": survival_population_dependencies,
                "reply_uncertainty_dependency": reply_uncertainty_dependency,
                "deterministic_expected": True,
                "determinism_notes": (
                    "fixed-seed deterministic survival, episode bootstrap, and receiver-choice fit"
                ),
                "environment_compatibility_policy": compatibility_policy,
                "fingerprint": fingerprint,
                "resource_preflight": resource_preflight,
            },
        )
        self.session.add(run)
        self.session.flush()
        risk_sets = opportunity_service.risk_sets_by_message(opportunity_set.id)
        outputs = {
            RETROSPECTIVE_COORDINATION_DEFINITION: self._retrospective_coordination(
                messages,
                events,
            ),
            "directional-coordination@0.3.0": self._coordination(
                messages,
                events,
                segmentation_run,
                coordination_dependencies,
            ),
            SURVIVAL_DEFINITION: self._survival(
                messages,
                events,
                opportunity_set,
                risk_sets,
                survival_population_dependencies,
                segmentation_run,
            ),
            "relational-event-choice@0.3.0": self._relational_event(
                messages, events, opportunity_set, risk_sets
            ),
        }
        outputs["relational-event-choice@0.3.0"]["measurement_sensitivity"] = (
            self._receiver_choice_measurement_sensitivity(
                snapshot.id,
                messages,
                events,
                outputs["relational-event-choice@0.3.0"],
                opportunity_set,
                risk_sets,
                reply_uncertainty_dependency,
            )
        )
        computed_at = datetime.now(UTC)
        aggregate_scope = retrospective_fit_scope(
            source_availability,
            computed_at=computed_at,
            fit_applicable=False,
        )
        fitted_scope = retrospective_fit_scope(
            source_availability,
            computed_at=computed_at,
        )
        outputs[RETROSPECTIVE_COORDINATION_DEFINITION]["temporal_scope"] = aggregate_scope
        outputs["directional-coordination@0.3.0"]["temporal_scope"] = aggregate_scope
        outputs[SURVIVAL_DEFINITION]["temporal_scope"] = aggregate_scope
        outputs["relational-event-choice@0.3.0"]["temporal_scope"] = fitted_scope
        run.configuration = {
            **run.configuration,
            "temporal_scope": aggregate_scope,
            "snapshot_fit_temporal_scope": fitted_scope,
        }
        for definition_id, payload in outputs.items():
            self._persist(
                run,
                corpus_id,
                definition_id,
                payload,
                event_population.id,
            )
        run.status = "completed"
        run.progress = 1
        run.completed_at = datetime.now(UTC)
        ExecutionProvenanceService(self.session).record_completed_run_output(
            run,
            logical_specification_hash=fingerprint,
            canonical_output={"measurements": outputs},
        )
        self.session.commit()
        return run

    def replay_compute(self, run: AnalysisRun) -> dict[str, Any]:
        snapshot_id = run.snapshot_id
        opportunity_set_id = run.configuration.get("opportunity_set_id")
        segmentation_run_id = run.configuration.get("survival_segmentation_run_id")
        if not isinstance(opportunity_set_id, str) or not isinstance(segmentation_run_id, str):
            raise ValueError(
                "interaction dynamics run lacks pinned dependency selectors for replay"
            )
        opportunity_service = OpportunityService(self.session)
        opportunity_set = resolve_opportunity_set(self.session, snapshot_id, opportunity_set_id)
        segmentation_run = resolve_segmentation_run(self.session, snapshot_id, segmentation_run_id)
        coordination_dependencies = run.configuration.get("coordination_dependencies")
        survival_population_dependencies = run.configuration.get(
            "survival_population_dependencies"
        )
        reply_uncertainty_dependency = run.configuration.get("reply_uncertainty_dependency")
        if (
            not isinstance(coordination_dependencies, dict)
            or not isinstance(survival_population_dependencies, dict)
            or not isinstance(reply_uncertainty_dependency, dict)
        ):
            raise ValueError(
                "interaction dynamics run lacks pinned dependency manifests for replay"
            )
        source_availability = snapshot_availability(self.session, snapshot_id)
        messages = self._messages(snapshot_id)
        events = self._events(snapshot_id, messages)
        risk_sets = opportunity_service.risk_sets_by_message(opportunity_set.id)
        outputs = {
            RETROSPECTIVE_COORDINATION_DEFINITION: self._retrospective_coordination(
                messages,
                events,
            ),
            "directional-coordination@0.3.0": self._coordination(
                messages,
                events,
                segmentation_run,
                coordination_dependencies,
            ),
            SURVIVAL_DEFINITION: self._survival(
                messages,
                events,
                opportunity_set,
                risk_sets,
                survival_population_dependencies,
                segmentation_run,
            ),
            "relational-event-choice@0.3.0": self._relational_event(
                messages, events, opportunity_set, risk_sets
            ),
        }
        outputs["relational-event-choice@0.3.0"]["measurement_sensitivity"] = (
            self._receiver_choice_measurement_sensitivity(
                snapshot_id,
                messages,
                events,
                outputs["relational-event-choice@0.3.0"],
                opportunity_set,
                risk_sets,
                reply_uncertainty_dependency,
            )
        )
        computed_at = datetime.now(UTC)
        aggregate_scope = retrospective_fit_scope(
            source_availability,
            computed_at=computed_at,
            fit_applicable=False,
        )
        fitted_scope = retrospective_fit_scope(
            source_availability,
            computed_at=computed_at,
        )
        outputs[RETROSPECTIVE_COORDINATION_DEFINITION]["temporal_scope"] = aggregate_scope
        outputs["directional-coordination@0.3.0"]["temporal_scope"] = aggregate_scope
        outputs[SURVIVAL_DEFINITION]["temporal_scope"] = aggregate_scope
        outputs["relational-event-choice@0.3.0"]["temporal_scope"] = fitted_scope
        return {"measurements": outputs}

    def result(
        self,
        corpus_id: str,
        run_id: str | None = None,
        snapshot_id: str | None = None,
    ) -> dict[str, Any]:
        if snapshot_id is not None:
            _corpus, resolved_snapshot = resolve_corpus_snapshot(
                self.session, corpus_id, snapshot_id
            )
            statement = select(AnalysisRun).where(
                AnalysisRun.snapshot_id == resolved_snapshot.id,
                AnalysisRun.run_type == "interaction-dynamics",
            )
        else:
            snapshot_ids = select(CorpusSnapshot.id).where(CorpusSnapshot.corpus_id == corpus_id)
            statement = select(AnalysisRun).where(
                AnalysisRun.snapshot_id.in_(snapshot_ids),
                AnalysisRun.run_type == "interaction-dynamics",
            )
        if run_id:
            statement = statement.where(AnalysisRun.id == run_id)
        run = self.session.scalar(
            statement.order_by(AnalysisRun.created_at.desc(), AnalysisRun.id.desc())
        )
        if run is None:
            raise LookupError("interaction dynamics run not found")
        results = list(
            self.session.scalars(
                select(MeasurementResult).where(MeasurementResult.run_id == run.id)
            )
        )
        return {
            "run": {
                "id": run.id,
                "snapshot_id": run.snapshot_id,
                "status": run.status,
                "progress": run.progress,
                "configuration": run.configuration,
                "execution_provenance": ExecutionProvenanceService(
                    self.session
                ).producing_execution(run.id),
            },
            "measurements": {result.definition_id: result.result for result in results},
            "validity_reports": {
                result.definition_id: resolved_validity_report(
                    result.validity_report,
                    run_id=run.id,
                    execution_status=run.status,
                )
                for result in results
            },
            "guardrail": (
                "Outputs are descriptive or associational and do not establish "
                "influence or causality."
            ),
        }

    def _messages(self, snapshot_id: str) -> dict[str, dict[str, Any]]:
        snapshot = self.session.get(CorpusSnapshot, snapshot_id)
        statement = (
            select(
                Message.id,
                Message.conversation_id,
                Message.external_id,
                Message.reply_to_external_id,
                Message.sender_id,
                Message.resolved_timestamp,
                MessageRevision.text,
                MessageRevision.id.label("revision_id"),
            )
            .join(SnapshotMessageRevision, SnapshotMessageRevision.message_id == Message.id)
            .join(MessageRevision, MessageRevision.id == SnapshotMessageRevision.revision_id)
            .join(Conversation, Conversation.id == Message.conversation_id)
            .where(SnapshotMessageRevision.snapshot_id == snapshot_id)
            .order_by(Message.resolved_timestamp, Message.id)
        )
        if snapshot is not None:
            statement = statement.where(Conversation.corpus_id == snapshot.corpus_id)
        return {
            row.id: {
                "id": row.id,
                "conversation_id": row.conversation_id,
                "external_id": row.external_id,
                "reply_to_external_id": row.reply_to_external_id,
                "sender_id": row.sender_id,
                "sent_at": row.resolved_timestamp,
                "text": row.text,
                "revision_id": row.revision_id,
            }
            for row in _fetch_scalar_rows(self.session, statement)
        }

    def _reply_uncertainty_dependency(
        self,
        snapshot_id: str,
        *,
        conversation_run: AnalysisRun | None = None,
    ) -> dict[str, Any]:
        if conversation_run is not None:
            runs = [conversation_run]
        else:
            runs = list(
                self.session.scalars(
                    select(AnalysisRun)
                    .where(
                        AnalysisRun.snapshot_id == snapshot_id,
                        AnalysisRun.run_type == "conversation-graph",
                        AnalysisRun.status == "completed",
                    )
                    .order_by(AnalysisRun.id)
                )
            )
        if not runs:
            return {
                "status": "unavailable",
                "reason": "pinned_conversation_graph_run_not_found",
            }
        if len(runs) > 1:
            return {
                "status": "unavailable",
                "reason": "conversation_graph_run_resolves_ambiguously",
                "candidate_run_ids": [run.id for run in runs],
            }
        run = runs[0]
        candidate_policy = run.configuration.get("candidate_policy")
        if not isinstance(candidate_policy, dict):
            return {
                "status": "unavailable",
                "reason": "conversation_graph_candidate_policy_not_recorded",
                "run_id": run.id,
            }
        proposal_policy = candidate_policy.get("proposal_eligibility")
        if not isinstance(proposal_policy, dict):
            return {
                "status": "unavailable",
                "reason": "candidate_proposal_eligibility_policy_not_recorded",
                "run_id": run.id,
            }
        return {
            "status": "resolved",
            "run_id": run.id,
            "run_fingerprint": run.configuration.get("fingerprint"),
            "candidate_policy": candidate_policy,
        }

    def _receiver_choice_measurement_sensitivity(
        self,
        snapshot_id: str,
        messages: dict[str, dict[str, Any]],
        baseline_events: list[dict[str, Any]],
        baseline_result: dict[str, Any],
        opportunity_set: OpportunitySet,
        risk_sets: dict[str, RiskSet],
        dependency: dict[str, Any],
    ) -> dict[str, Any]:
        results = [self._sensitivity_result("explicit_native_only", baseline_result)]
        alternative_events = self._candidate_sensitivity_events(
            snapshot_id,
            messages,
            baseline_events,
            dependency,
        )
        if isinstance(alternative_events, list):
            alternative_result = self._relational_event(
                messages,
                alternative_events,
                opportunity_set,
                risk_sets,
            )
            results.append(
                self._sensitivity_result(
                    "alternative_ranking_threshold",
                    alternative_result,
                )
            )
        else:
            results.append(
                SensitivitySpecificationResult(
                    specification_id="alternative_ranking_threshold",
                    status="unavailable",
                    reason=alternative_events["reason"],
                )
            )
        results.extend(
            [
                SensitivitySpecificationResult(
                    specification_id="reviewed_edges",
                    status="unavailable",
                    reason="endpoint_specific_review_contract_not_available",
                ),
                SensitivitySpecificationResult(
                    specification_id="disputed_endpoint_sensitivity",
                    status="unavailable",
                    reason="endpoint_specific_disputed_alternatives_not_available",
                ),
            ]
        )
        baseline_spec = results[0]
        result_payloads = [result.model_dump(mode="json") for result in results]
        if baseline_spec.status != "available":
            return {
                "status": "unavailable",
                "reason": "explicit_native_receiver_choice_baseline_unavailable",
                "results": result_payloads,
                "materiality_thresholds": None,
                "interpretation": "sensitivity_across_alternatives_not_posterior",
                "pooling_policy": "none",
            }

        uncertainty_inputs = [
            source_native_reply_uncertainty_input(
                source_message_id=event["source"]["id"],
                target_message_id=event["target"]["id"],
                source_revision_id=event["source"]["revision_id"],
                target_revision_id=event["target"]["revision_id"],
                analysis_run_id=str(dependency.get("run_id") or "source-native"),
            )
            for event in baseline_events
        ]
        report = compare_measurement_specifications(
            results,
            baseline_specification_id="explicit_native_only",
            materiality_thresholds=None,
            uncertainty_inputs=uncertainty_inputs,
            required_specification_ids=REPLY_EDGE_SENSITIVITY_SPECIFICATIONS,
        ).model_dump(mode="json")
        return {
            "status": "available",
            **report,
            "materiality_thresholds": None,
            "materiality_guardrail": (
                "material change is not classified until a threshold is predeclared"
            ),
        }

    @staticmethod
    def _sensitivity_result(
        specification_id: str,
        result: dict[str, Any],
    ) -> SensitivitySpecificationResult:
        if result.get("status") != "available":
            return SensitivitySpecificationResult(
                specification_id=specification_id,
                status="unavailable",
                reason=str(
                    result.get("uncertainty", {}).get("reason")
                    or result.get("fit_eligibility", {}).get("reason")
                    or "receiver_choice_result_unavailable"
                ),
            )
        coefficients = result.get("estimate", {}).get("coefficients", {})
        metrics = {
            f"coefficient:{name}": float(value)
            for name, value in coefficients.items()
            if isinstance(value, (int, float))
        }
        metrics["event_denominator"] = float(result.get("denominator", 0))
        return SensitivitySpecificationResult(
            specification_id=specification_id,
            status="available",
            metrics=metrics,
        )

    def _candidate_sensitivity_events(
        self,
        snapshot_id: str,
        messages: dict[str, dict[str, Any]],
        baseline_events: list[dict[str, Any]],
        dependency: dict[str, Any],
    ) -> list[dict[str, Any]] | dict[str, str]:
        if dependency.get("status") != "resolved":
            return {
                "reason": str(
                    dependency.get("reason") or "conversation_graph_dependency_unavailable"
                )
            }
        candidate_policy = dependency["candidate_policy"]
        proposal_policy = candidate_policy["proposal_eligibility"]
        if proposal_policy.get("score_semantics") != "operational_threshold_not_probability":
            return {"reason": "candidate_threshold_score_semantics_not_explicit"}
        rank = proposal_policy.get("inferred_rank")
        minimum_score = proposal_policy.get("minimum_lexical_similarity")
        ranking_method = candidate_policy.get("ranking")
        if rank is None or minimum_score is None or not ranking_method:
            return {"reason": "candidate_threshold_policy_incomplete"}

        baseline_by_source = {
            event["source"]["id"]: event for event in baseline_events
        }
        combined = list(baseline_events)
        candidates = list(
            self.session.scalars(
                select(ResponseRelation).where(
                    ResponseRelation.run_id == dependency["run_id"],
                    ResponseRelation.scoring_method == ranking_method,
                    ResponseRelation.rank == int(rank),
                    ResponseRelation.confidence >= float(minimum_score),
                    ResponseRelation.explicit.is_(False),
                )
            )
        )
        for relation in candidates:
            if relation.source_message_id in baseline_by_source:
                continue
            source = messages.get(relation.source_message_id)
            target = messages.get(relation.target_message_id)
            if source is None or target is None:
                continue
            if source["conversation_id"] != target["conversation_id"]:
                continue
            combined.append(
                {
                    "relation_id": relation.id,
                    "source": source,
                    "target": target,
                }
            )
        return sorted(
            combined,
            key=lambda event: (
                event["source"]["sent_at"],
                event["source"]["id"],
                event["target"]["id"],
            ),
        )

    def _events(
        self, snapshot_id: str, messages: dict[str, dict[str, Any]]
    ) -> list[dict[str, Any]]:
        source_membership = aliased(SnapshotMessageRevision)
        target_membership = aliased(SnapshotMessageRevision)
        events = [
            {
                "relation_id": relation.id,
                "source": messages[relation.source_message_id],
                "target": messages[relation.target_message_id],
            }
            for relation in self.session.scalars(
                select(ResponseRelation)
                .join(
                    source_membership,
                    source_membership.message_id == ResponseRelation.source_message_id,
                )
                .join(
                    target_membership,
                    target_membership.message_id == ResponseRelation.target_message_id,
                )
                .where(
                    source_membership.snapshot_id == snapshot_id,
                    target_membership.snapshot_id == snapshot_id,
                    ResponseRelation.explicit.is_(True),
                    ResponseRelation.relation_type == "REPLIES_TO",
                )
            )
            if relation.source_message_id in messages and relation.target_message_id in messages
        ]
        return sorted(
            events,
            key=lambda event: (
                event["source"]["sent_at"],
                event["source"]["id"],
                event["target"]["id"],
                event["relation_id"],
            ),
        )

    def _coordination_dependencies(
        self,
        snapshot_id: str,
        segmentation_run: SegmentationRun,
        *,
        foundation_run: AnalysisRun | None = None,
    ) -> dict[str, Any]:
        if foundation_run is not None:
            foundation_runs = [foundation_run]
        else:
            foundation_runs = list(
                self.session.scalars(
                    select(AnalysisRun)
                    .where(
                        AnalysisRun.snapshot_id == snapshot_id,
                        AnalysisRun.run_type == "deterministic-foundation",
                        AnalysisRun.status == "completed",
                    )
                    .order_by(AnalysisRun.id)
                )
            )
        if len(foundation_runs) == 1 and foundation_runs[0].configuration.get("codebook"):
            foundation = foundation_runs[0]
            dialogue_act: dict[str, Any] = {
                "status": "resolved",
                "run_id": foundation.id,
                "annotation_kind": "dialogue_act",
                "annotation_version": foundation.configuration["codebook"],
            }
        elif len(foundation_runs) == 1:
            dialogue_act = {
                "status": "unavailable",
                "reason": "dialogue_act_annotation_version_not_recorded",
                "run_id": foundation_runs[0].id,
                "annotation_kind": "dialogue_act",
            }
        elif not foundation_runs:
            dialogue_act = {
                "status": "unavailable",
                "reason": "pinned_dialogue_act_annotation_run_not_found",
                "annotation_kind": "dialogue_act",
            }
        else:
            dialogue_act = {
                "status": "unavailable",
                "reason": "dialogue_act_annotation_run_resolves_ambiguously",
                "candidate_run_ids": [run.id for run in foundation_runs],
                "annotation_kind": "dialogue_act",
            }
        return {
            "segmentation": {
                "status": "resolved",
                "run_id": segmentation_run.id,
                "algorithm": segmentation_run.algorithm,
                "configuration": segmentation_run.configuration,
                "fingerprint": segmentation_run.fingerprint,
            },
            "dialogue_act": dialogue_act,
            "topic": {
                "status": "unavailable",
                "reason": "pinned_as_of_topic_annotation_dependency_not_available",
            },
        }

    def _coordination(
        self,
        messages: dict[str, dict[str, Any]],
        events: list[dict[str, Any]],
        segmentation_run: SegmentationRun,
        dependencies: dict[str, Any],
    ) -> dict[str, Any]:
        style_cache = self._style_cache(messages)
        baselines = self._prior_style_baselines(messages, style_cache)
        episode_by_message = self._episode_membership(segmentation_run.id)
        explicit_reply_source_ids = {event["source"]["id"] for event in events}
        dialogue_acts = self._coordination_dialogue_acts(dependencies["dialogue_act"])
        nonresponse_index = self._nonresponse_index(messages, explicit_reply_source_ids)
        by_pair: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
        excluded = Counter()
        matching_missingness = Counter()
        for event in events:
            reply, target = event["source"], event["target"]
            if not reply["sender_id"] or not target["sender_id"]:
                excluded["missing_sender"] += 1
                continue
            if reply["sender_id"] == target["sender_id"]:
                excluded["self_reply"] += 1
                continue
            baseline_vector = baselines.get(reply["id"])
            if baseline_vector is None:
                excluded["no_prior_responder_baseline"] += 1
                continue
            target_style = style_cache[target["id"]]
            reply_style = style_cache[reply["id"]]
            reply_similarity = self._similarity(target_style, reply_style)
            baseline_similarity = self._similarity(target_style, baseline_vector)
            matched, matched_reason = self._matched_nonresponse(
                messages,
                target=target,
                responder_id=reply["sender_id"],
                explicit_reply_source_ids=explicit_reply_source_ids,
                dialogue_acts=dialogue_acts,
                dialogue_act_dependency=dependencies["dialogue_act"],
                nonresponse_index=nonresponse_index,
            )
            matched_similarity = (
                self._similarity(target_style, style_cache[matched["id"]])
                if matched is not None
                else None
            )
            if matched is None:
                matching_missingness[matched_reason or "no_pre_event_matched_nonresponse"] += 1
            episode = episode_by_message.get(reply["id"])
            if episode is None:
                excluded["missing_frozen_episode_membership"] += 1
                continue
            by_pair[(target["sender_id"], reply["sender_id"])].append(
                {
                    "reply_similarity": reply_similarity,
                    "baseline_similarity": baseline_similarity,
                    "accommodation_delta": reply_similarity - baseline_similarity,
                    "matched_similarity": matched_similarity,
                    "matched_adjusted_delta": (
                        reply_similarity - matched_similarity
                        if matched_similarity is not None
                        else None
                    ),
                    "matched_message_id": matched["id"] if matched is not None else None,
                    "matched_control_status": "available" if matched is not None else "unavailable",
                    "matched_control_reason": matched_reason,
                    "conversation_id": reply["conversation_id"],
                    "episode_id": episode,
                }
            )
        estimates = []
        total_matched = 0
        available_intervals = 0
        for (initiator, responder), rows in sorted(by_pair.items()):
            values = [float(row["accommodation_delta"]) for row in rows]
            matched_values = [
                float(row["matched_adjusted_delta"])
                for row in rows
                if row["matched_adjusted_delta"] is not None
            ]
            total_matched += len(matched_values)
            interval = self._episode_cluster_interval(rows, initiator, responder)
            if interval["status"] == "available":
                available_intervals += 1
            estimates.append(
                {
                    "initiator_id": initiator,
                    "responder_id": responder,
                    "events": len(rows),
                    "raw_reply_similarity": sum(
                        float(row["reply_similarity"]) for row in rows
                    )
                    / len(rows),
                    "pre_event_baseline_similarity": sum(
                        float(row["baseline_similarity"]) for row in rows
                    )
                    / len(rows),
                    "accommodation_delta": sum(values) / len(values),
                    "matched_adjusted_delta": (
                        sum(matched_values) / len(matched_values) if matched_values else None
                    ),
                    "matched_events": len(matched_values),
                    "matching_coverage": len(matched_values) / len(rows),
                    "matched_control_status": (
                        "available"
                        if len(matched_values) == len(rows)
                        else "partial"
                        if matched_values
                        else "unavailable"
                    ),
                    "matched_control_unavailable_reasons": dict(
                        Counter(
                            str(row["matched_control_reason"])
                            for row in rows
                            if row["matched_control_reason"] is not None
                        )
                    ),
                    "episode_cluster_count": len({row["episode_id"] for row in rows}),
                    "conversation_cluster_count": len(
                        {row["conversation_id"] for row in rows}
                    ),
                    "lower": interval["lower"],
                    "upper": interval["upper"],
                    "interval_status": interval["status"],
                    "interval_reason": interval.get("reason"),
                    "interval_method": interval["method"],
                }
            )
        sample_size = sum(len(rows) for rows in by_pair.values())
        if sample_size == 0:
            uncertainty = {
                "status": "unavailable",
                "method": "episode_cluster_bootstrap_percentile",
                "confidence_level": 0.95,
                "reason": "empty_eligible_population",
            }
        elif available_intervals == 0:
            uncertainty = {
                "status": "unavailable",
                "method": "episode_cluster_bootstrap_percentile",
                "confidence_level": 0.95,
                "reason": "no_dyad_has_sufficient_episode_clusters",
            }
        else:
            uncertainty = {
                "status": "available",
                "method": "episode_cluster_bootstrap_percentile",
                "confidence_level": 0.95,
                "available_dyad_count": available_intervals,
                "unavailable_dyad_count": len(estimates) - available_intervals,
            }
        return {
            "estimate": estimates,
            "sample_size": sample_size,
            "denominator": len(events),
            "numerator": None,
            "uncertainty": uncertainty,
            "missingness": {**dict(excluded), **dict(matching_missingness)},
            "matching": {
                "matched_events": total_matched,
                "eligible_events": sample_size,
                "coverage": total_matched / sample_size if sample_size else 0.0,
                "time_policy": COORDINATION_CONFIGURATION["matched_control_time_basis"],
                "reply_policy": COORDINATION_CONFIGURATION["matched_control_reply_policy"],
                "dialogue_act_dependency": dependencies["dialogue_act"],
                "topic_dependency": dependencies["topic"],
                "unavailable_control_reasons": dict(matching_missingness),
            },
            "cluster_design": {
                "segmentation_run_id": segmentation_run.id,
                "segmentation_fingerprint": segmentation_run.fingerprint,
                "unit": COORDINATION_CONFIGURATION["cluster_unit"],
                "bootstrap_repetitions": COORDINATION_CONFIGURATION["bootstrap_repetitions"],
                "seed": COORDINATION_CONFIGURATION["bootstrap_seed"],
            },
            "sensitivity": {
                "pooled_dyad_participant_cluster_design": {
                    "status": "not_applicable",
                    "reason": "no_pooled_dyadic_effect_is_emitted",
                }
            },
            "controls": [
                "responder_strict_prior_conversation_baseline",
                "equal_timestamp_messages_excluded_from_prior_history",
                "ordered_pair",
                "immediately_replied_message",
                "matched_nonresponse_strictly_before_target",
                "matched_nonresponse_excludes_explicit_reply_sources",
                "frozen_episode_cluster_bootstrap",
            ],
            "null_model": None,
            "causal_status": "descriptive",
            "feature_inventory": [
                "function_words",
                "pronouns",
                "particles",
                "punctuation",
                "emoji",
                "length",
            ],
            "configuration": COORDINATION_CONFIGURATION,
        }

    def _retrospective_coordination(
        self,
        messages: dict[str, dict[str, Any]],
        events: list[dict[str, Any]],
    ) -> dict[str, Any]:
        style_cache = self._style_cache(messages)
        vectors_by_sender: dict[str, list[dict[str, float]]] = defaultdict(list)
        for message in messages.values():
            if message["sender_id"] and message["text"]:
                vectors_by_sender[message["sender_id"]].append(style_cache[message["id"]])
        baselines = {
            sender: self._mean_vectors(vectors)
            for sender, vectors in vectors_by_sender.items()
            if vectors
        }
        by_pair: dict[tuple[str, str], list[dict[str, float]]] = defaultdict(list)
        excluded = Counter()
        for event in events:
            reply, target = event["source"], event["target"]
            if not reply["sender_id"] or not target["sender_id"]:
                excluded["missing_sender"] += 1
                continue
            if reply["sender_id"] == target["sender_id"]:
                excluded["self_reply"] += 1
                continue
            baseline_vector = baselines.get(reply["sender_id"])
            if baseline_vector is None:
                excluded["missing_responder_snapshot_baseline"] += 1
                continue
            target_style = style_cache[target["id"]]
            reply_similarity = self._similarity(target_style, style_cache[reply["id"]])
            baseline_similarity = self._similarity(target_style, baseline_vector)
            by_pair[(target["sender_id"], reply["sender_id"])].append(
                {
                    "reply_similarity": reply_similarity,
                    "baseline_similarity": baseline_similarity,
                    "accommodation_delta": reply_similarity - baseline_similarity,
                }
            )
        estimates = []
        for (initiator, responder), rows in sorted(by_pair.items()):
            estimates.append(
                {
                    "initiator_id": initiator,
                    "responder_id": responder,
                    "events": len(rows),
                    "raw_reply_similarity": sum(row["reply_similarity"] for row in rows)
                    / len(rows),
                    "whole_snapshot_baseline_similarity": sum(
                        row["baseline_similarity"] for row in rows
                    )
                    / len(rows),
                    "accommodation_delta": sum(
                        row["accommodation_delta"] for row in rows
                    )
                    / len(rows),
                    "lower": None,
                    "upper": None,
                    "interval_status": "unavailable",
                    "interval_reason": "legacy_retrospective_artifact_no_inferential_interval",
                }
            )
        return {
            "estimate": estimates,
            "sample_size": sum(len(rows) for rows in by_pair.values()),
            "denominator": len(events),
            "numerator": None,
            "uncertainty": {
                "status": "unavailable",
                "method": None,
                "reason": "legacy_retrospective_artifact_no_inferential_interval",
            },
            "missingness": dict(excluded),
            "controls": [
                "responder_whole_snapshot_baseline",
                "ordered_pair",
                "immediately_replied_message",
            ],
            "null_model": None,
            "causal_status": "retrospective_descriptive",
            "retrospective": True,
            "uses_future_data_relative_to_event": True,
            "baseline_scope": "all_snapshot_messages_by_responder_across_conversations",
            "baseline_includes_evaluated_reply": True,
            "baseline_may_include_post_event_messages": True,
            "feature_inventory": [
                "function_words",
                "pronouns",
                "particles",
                "punctuation",
                "emoji",
                "length",
            ],
        }

    def _episode_membership(self, segmentation_run_id: str) -> dict[str, str]:
        return {
            message_id: episode_id
            for message_id, episode_id in self.session.execute(
                select(
                    SegmentationMembership.message_id,
                    SegmentationMembership.episode_id,
                ).where(SegmentationMembership.segmentation_run_id == segmentation_run_id)
            )
        }

    def _coordination_dialogue_acts(
        self, dependency: dict[str, Any]
    ) -> dict[str, frozenset[str]]:
        if dependency.get("status") != "resolved":
            return {}
        labels: dict[str, set[str]] = defaultdict(set)
        for message_id, value in _fetch_scalar_rows(
            self.session,
            select(MessageRevision.message_id, Annotation.value)
            .join(Span, Span.revision_id == MessageRevision.id)
            .join(
                Annotation,
                (Annotation.object_type == "span") & (Annotation.object_id == Span.id),
            )
            .where(
                Annotation.run_id == dependency["run_id"],
                Annotation.kind == "dialogue_act",
            ),
        ):
            label = value.get("label")
            if label:
                labels[message_id].add(str(label))
        return {message_id: frozenset(values) for message_id, values in labels.items()}

    @staticmethod
    def _nonresponse_index(
        messages: dict[str, dict[str, Any]],
        explicit_reply_source_ids: set[str],
    ) -> dict[tuple[str, str], list[dict[str, Any]]]:
        grouped: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
        for message in messages.values():
            sender_id = message["sender_id"]
            if (
                not sender_id
                or not message["text"]
                or message["id"] in explicit_reply_source_ids
            ):
                continue
            grouped[(message["conversation_id"], sender_id)].append(message)
        for rows in grouped.values():
            rows.sort(key=lambda item: (item["sent_at"], item["id"]))
        return grouped

    @staticmethod
    def _matched_nonresponse(
        messages: dict[str, dict[str, Any]],
        *,
        target: dict[str, Any],
        responder_id: str,
        explicit_reply_source_ids: set[str],
        dialogue_acts: dict[str, frozenset[str]],
        dialogue_act_dependency: dict[str, Any],
        nonresponse_index: dict[tuple[str, str], list[dict[str, Any]]] | None = None,
    ) -> tuple[dict[str, Any] | None, str | None]:
        target_acts = dialogue_acts.get(target["id"])
        require_dialogue_act = dialogue_act_dependency.get("status") == "resolved"
        if require_dialogue_act and target_acts is None:
            return None, "target_dialogue_act_unavailable"
        index = nonresponse_index or InteractionDynamicsService._nonresponse_index(
            messages, explicit_reply_source_ids
        )
        rows = index.get((target["conversation_id"], responder_id), [])
        sent_ats = [row["sent_at"] for row in rows]
        cut = bisect_left(sent_ats, target["sent_at"])
        pre_event_nonresponses = cut
        matched: dict[str, Any] | None = None
        for message in reversed(rows[:cut]):
            if require_dialogue_act:
                candidate_acts = dialogue_acts.get(message["id"])
                if target_acts is None or candidate_acts != target_acts:
                    continue
            matched = message
            break
        if matched is None:
            if require_dialogue_act and pre_event_nonresponses:
                return None, "no_pre_event_dialogue_act_match"
            return None, "no_pre_event_responder_nonresponse"
        return matched, None

    @staticmethod
    def _episode_cluster_interval(
        rows: list[dict[str, Any]], initiator_id: str, responder_id: str
    ) -> dict[str, Any]:
        method = "episode_cluster_bootstrap_percentile"
        clusters_by_conversation: dict[str, dict[str, list[float]]] = defaultdict(
            lambda: defaultdict(list)
        )
        for row in rows:
            clusters_by_conversation[str(row["conversation_id"])][
                str(row["episode_id"])
            ].append(float(row["accommodation_delta"]))
        cluster_count = sum(len(clusters) for clusters in clusters_by_conversation.values())
        if cluster_count < 2:
            return {
                "status": "unavailable",
                "method": method,
                "lower": None,
                "upper": None,
                "reason": "fewer_than_2_episode_clusters",
            }
        seed_material = hashlib.sha256(f"{initiator_id}:{responder_id}".encode()).digest()
        pair_offset = int.from_bytes(seed_material[:8], "big")
        rng = np.random.default_rng(
            (int(COORDINATION_CONFIGURATION["bootstrap_seed"]) + pair_offset) % (2**63 - 1)
        )
        draws: list[float] = []
        for _ in range(int(COORDINATION_CONFIGURATION["bootstrap_repetitions"])):
            sampled_values: list[float] = []
            for conversation_id in sorted(clusters_by_conversation):
                clusters = clusters_by_conversation[conversation_id]
                episode_values = [clusters[episode_id] for episode_id in sorted(clusters)]
                sampled_indices = rng.integers(0, len(episode_values), size=len(episode_values))
                for index in sampled_indices:
                    sampled_values.extend(episode_values[int(index)])
            draws.append(sum(sampled_values) / len(sampled_values))
        lower, upper = np.quantile(np.asarray(draws), [0.025, 0.975]).tolist()
        if math.isclose(lower, upper, rel_tol=0.0, abs_tol=1e-15):
            return {
                "status": "unavailable",
                "method": method,
                "lower": None,
                "upper": None,
                "reason": "bootstrap_distribution_degenerate",
            }
        return {
            "status": "available",
            "method": method,
            "lower": float(lower),
            "upper": float(upper),
            "reason": None,
        }

    def _style_cache(self, messages: dict[str, dict[str, Any]]) -> dict[str, dict[str, float]]:
        return {
            message_id: self._style(message["text"] or "")
            for message_id, message in messages.items()
        }

    def _prior_style_baselines(
        self,
        messages: dict[str, dict[str, Any]],
        style_cache: dict[str, dict[str, float]] | None = None,
    ) -> dict[str, dict[str, float]]:
        cache = style_cache or self._style_cache(messages)
        by_conversation: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for message in messages.values():
            by_conversation[message["conversation_id"]].append(message)

        baselines: dict[str, dict[str, float]] = {}
        for conversation_messages in by_conversation.values():
            ordered = sorted(
                conversation_messages,
                key=lambda item: (item["sent_at"], item["id"]),
            )
            totals: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
            counts: Counter[str] = Counter()
            index = 0
            while index < len(ordered):
                timestamp = ordered[index]["sent_at"]
                end = index
                while end < len(ordered) and ordered[end]["sent_at"] == timestamp:
                    end += 1
                for message in ordered[index:end]:
                    sender_id = message["sender_id"]
                    if not sender_id or not message["text"] or counts[sender_id] == 0:
                        continue
                    baselines[message["id"]] = {
                        key: value / counts[sender_id]
                        for key, value in totals[sender_id].items()
                    }
                for message in ordered[index:end]:
                    sender_id = message["sender_id"]
                    if not sender_id or not message["text"]:
                        continue
                    for key, value in cache[message["id"]].items():
                        totals[sender_id][key] += value
                    counts[sender_id] += 1
                index = end
        return baselines

    def _survival_population_dependencies(
        self,
        snapshot_id: str,
        *,
        foundation_run: AnalysisRun | None = None,
    ) -> dict[str, Any]:
        if foundation_run is not None:
            foundation_runs = [foundation_run]
        else:
            foundation_runs = list(
                self.session.scalars(
                    select(AnalysisRun)
                    .where(
                        AnalysisRun.snapshot_id == snapshot_id,
                        AnalysisRun.run_type == "deterministic-foundation",
                        AnalysisRun.status == "completed",
                    )
                    .order_by(AnalysisRun.id)
                )
            )
        if len(foundation_runs) == 1 and foundation_runs[0].configuration.get("codebook"):
            foundation = foundation_runs[0]
            proposal: dict[str, Any] = {
                "status": "resolved",
                "run_id": foundation.id,
                "selector": "dialogue_act_label",
                "selector_version": "foundation-dialogue-act-propose-v1",
                "annotation_kind": "dialogue_act",
                "annotation_label": "PROPOSE",
                "annotation_version": foundation.configuration.get("codebook"),
            }
        elif len(foundation_runs) == 1:
            foundation = foundation_runs[0]
            proposal = {
                "status": "unavailable",
                "reason": "proposal_annotation_version_not_recorded",
                "run_id": foundation.id,
                "selector": "dialogue_act_label",
                "selector_version": "foundation-dialogue-act-propose-v1",
                "annotation_kind": "dialogue_act",
                "annotation_label": "PROPOSE",
            }
        elif not foundation_runs:
            proposal = {
                "status": "unavailable",
                "reason": "pinned_proposal_annotation_run_not_found",
                "selector": "dialogue_act_label",
                "selector_version": "foundation-dialogue-act-propose-v1",
                "annotation_kind": "dialogue_act",
                "annotation_label": "PROPOSE",
            }
        else:
            proposal = {
                "status": "unavailable",
                "reason": "proposal_annotation_run_resolves_ambiguously",
                "selector": "dialogue_act_label",
                "selector_version": "foundation-dialogue-act-propose-v1",
                "candidate_run_ids": [run.id for run in foundation_runs],
                "annotation_kind": "dialogue_act",
                "annotation_label": "PROPOSE",
            }
        return {
            "all_messages": {
                "status": "resolved",
                "selector": "all_snapshot_messages",
                "selector_version": "response-survival-all-messages-v1",
            },
            "questions": {
                "status": "resolved",
                "selector": "source_text_contains_question_mark",
                "selector_version": "response-survival-question-mark-v1",
            },
            "directly_addressed": {
                "status": "unavailable",
                "reason": "direct_addressee_annotation_dependency_not_available",
                "selector": "direct_addressee_annotation",
                "selector_version": "direct-addressee-annotation-v1",
                "required_annotation": "direct_addressee",
            },
            "proposals": proposal,
        }

    def _survival(
        self,
        messages: dict[str, dict[str, Any]],
        events: list[dict[str, Any]],
        opportunity_set: OpportunitySet,
        risk_sets: dict[str, RiskSet],
        population_dependencies: dict[str, Any],
        segmentation_run: SegmentationRun,
    ) -> dict[str, Any]:
        observation_artifacts = self._observation_artifacts(opportunity_set)
        episode_by_message = self._episode_membership(segmentation_run.id)
        first_reply: dict[str, datetime] = {}
        replies_outside_opportunity = 0
        self_replies_excluded = 0
        for event in events:
            target_id = event["target"]["id"]
            timestamp = event["source"]["sent_at"]
            responder_id = event["source"]["sender_id"]
            target_sender_id = event["target"]["sender_id"]
            if responder_id and target_sender_id and responder_id == target_sender_id:
                self_replies_excluded += 1
                continue
            target_risk_set = risk_sets.get(target_id)
            responder_was_eligible = bool(
                responder_id
                and target_risk_set
                and responder_id in target_risk_set.eligible_receiver_ids
            )
            if timestamp >= event["target"]["sent_at"] and responder_was_eligible:
                first_reply[target_id] = min(timestamp, first_reply.get(target_id, timestamp))
            elif timestamp >= event["target"]["sent_at"]:
                replies_outside_opportunity += 1
        observations: list[tuple[float, bool]] = []
        clustered_observations: list[dict[str, Any]] = []
        observations_by_message: dict[str, tuple[float, bool]] = {}
        exclusion_reasons: dict[str, str] = {}
        sender_text_messages = 0
        excluded_no_opportunity = 0
        excluded_invalid_censor_boundary = 0
        for message in messages.values():
            if not message["sender_id"] or not message["text"]:
                exclusion_reasons[message["id"]] = "missing_sender_or_text"
                continue
            sender_text_messages += 1
            risk_set = risk_sets.get(message["id"])
            if risk_set is None or not risk_set.response_opportunity:
                excluded_no_opportunity += 1
                exclusion_reasons[message["id"]] = "no_response_opportunity"
                continue
            _profile, window = observation_artifacts[message["conversation_id"]]
            censor_at = window.censor_at
            if censor_at is None or censor_at < message["sent_at"]:
                excluded_invalid_censor_boundary += 1
                exclusion_reasons[message["id"]] = "invalid_observation_censor_boundary"
                continue
            end = first_reply.get(message["id"], censor_at)
            observation = (
                max(0, (end - message["sent_at"]).total_seconds() / 60),
                message["id"] in first_reply,
            )
            observations.append(observation)
            observations_by_message[message["id"]] = observation
            clustered_observations.append(
                {
                    "message_id": message["id"],
                    "conversation_id": message["conversation_id"],
                    "episode_id": episode_by_message.get(message["id"]),
                    "duration": observation[0],
                    "observed": observation[1],
                }
            )
        summary = self._survival_summary(observations)
        populations = self._survival_populations(
            opportunity_set,
            messages,
            observations_by_message,
            exclusion_reasons,
            population_dependencies,
        )
        return {
            "estimate": summary["estimate"],
            "estimand": "time_to_first_source_native_interpersonal_reply",
            "sample_size": summary["sample_size"],
            "denominator": summary["denominator"],
            "numerator": summary["numerator"],
            "uncertainty": summary["uncertainty"],
            "missingness": {
                "messages_without_sender_or_text": len(messages) - sender_text_messages,
                "messages_without_response_opportunity": excluded_no_opportunity,
                "observed_replies_outside_estimand": replies_outside_opportunity,
                "self_replies_excluded": self_replies_excluded,
                "invalid_observation_censor_boundary": excluded_invalid_censor_boundary,
            },
            "opportunity_set_id": opportunity_set.id,
            "opportunity_set_hash": opportunity_set.content_hash,
            "opportunity_policy": opportunity_set.configuration,
            "response_opportunity_denominator": opportunity_set.response_opportunity_count,
            "populations": populations,
            "censoring": {
                "source": "ObservationWindow.censor_at",
                "observation_profile_ids": opportunity_set.observation_profile_ids,
                "observation_profile_hashes": opportunity_set.observation_profile_hashes,
                "observation_window_ids": {
                    conversation_id: window.id
                    for conversation_id, (_profile, window) in observation_artifacts.items()
                },
                "observation_window_hashes": {
                    conversation_id: window.content_hash
                    for conversation_id, (_profile, window) in observation_artifacts.items()
                },
                "censor_bases": sorted(
                    {window.censor_basis for _profile, window in observation_artifacts.values()}
                ),
            },
            "population_policy": {
                "time_unit": "minutes",
                "endpoint": "first_observed_source_native_explicit_reply",
                "self_reply_policy": "excluded_from_interpersonal_estimand",
                "missing_target_policy": (
                    "reply_targets_absent_from_snapshot_cannot_form_observed_endpoints; "
                    "source_completeness_profile_retains_missing-target evidence"
                ),
                "response_opportunity_policy": "shared_frozen_opportunity_set",
            },
            "controls": [
                "right_censor_at_pinned_observation_window",
                "first_explicit_reply_only",
                "shared_observed_history_opportunity_service",
                "frozen_episode_cluster_survival_sensitivity",
            ],
            "sensitivity": {
                "clustered_episode_or_conversation_bootstrap": (
                    self._clustered_survival_sensitivity(
                        clustered_observations,
                        segmentation_run_id=segmentation_run.id,
                        segmentation_fingerprint=segmentation_run.fingerprint,
                    )
                )
            },
            "null_model": None,
            "causal_status": "descriptive",
        }

    def _observation_artifacts(
        self, opportunity_set: OpportunitySet
    ) -> dict[str, tuple[SourceCompletenessProfile, ObservationWindow]]:
        artifacts: dict[str, tuple[SourceCompletenessProfile, ObservationWindow]] = {}
        for conversation_id, profile_id in opportunity_set.observation_profile_ids.items():
            profile = self.session.get(SourceCompletenessProfile, profile_id)
            if profile is None:
                raise RuntimeError("opportunity set references a missing observation profile")
            expected_hash = opportunity_set.observation_profile_hashes.get(conversation_id)
            if (
                profile.snapshot_id != opportunity_set.snapshot_id
                or profile.conversation_id != conversation_id
                or profile.content_hash != expected_hash
            ):
                raise RuntimeError("opportunity observation profile identity mismatch")
            window = self.session.get(ObservationWindow, profile.observation_window_id)
            if window is None:
                raise RuntimeError("observation profile references a missing observation window")
            if (
                window.snapshot_id != opportunity_set.snapshot_id
                or window.conversation_id != conversation_id
            ):
                raise RuntimeError("observation window identity mismatch")
            artifacts[conversation_id] = (profile, window)
        return artifacts

    def _survival_populations(
        self,
        opportunity_set: OpportunitySet,
        messages: dict[str, dict[str, Any]],
        observations_by_message: dict[str, tuple[float, bool]],
        exclusion_reasons: dict[str, str],
        dependencies: dict[str, Any],
    ) -> dict[str, Any]:
        all_message_ids = list(messages)
        question_ids = [
            message_id
            for message_id, message in messages.items()
            if "?" in message["text"]
        ]
        populations: dict[str, Any] = {
            "all_messages": self._persist_survival_population(
                opportunity_set,
                messages,
                observations_by_message,
                exclusion_reasons,
                selected_message_ids=all_message_ids,
                dependency=dependencies["all_messages"],
            ),
            "questions": self._persist_survival_population(
                opportunity_set,
                messages,
                observations_by_message,
                exclusion_reasons,
                selected_message_ids=question_ids,
                dependency=dependencies["questions"],
            ),
            "directly_addressed": self._unavailable_survival_population(
                dependencies["directly_addressed"]
            ),
        }
        proposal_dependency = dependencies["proposals"]
        if proposal_dependency["status"] == "resolved":
            proposal_ids = self._proposal_message_ids(str(proposal_dependency["run_id"]))
            populations["proposals"] = self._persist_survival_population(
                opportunity_set,
                messages,
                observations_by_message,
                exclusion_reasons,
                selected_message_ids=[
                    message_id for message_id in messages if message_id in proposal_ids
                ],
                dependency=proposal_dependency,
            )
        else:
            populations["proposals"] = self._unavailable_survival_population(
                proposal_dependency
            )
        return populations

    def _proposal_message_ids(self, run_id: str) -> set[str]:
        rows = self.session.execute(
            select(MessageRevision.message_id, Annotation.value)
            .join(Span, Span.revision_id == MessageRevision.id)
            .join(
                Annotation,
                (Annotation.object_type == "span") & (Annotation.object_id == Span.id),
            )
            .where(
                Annotation.run_id == run_id,
                Annotation.kind == "dialogue_act",
            )
        )
        return {
            message_id
            for message_id, value in rows
            if value.get("label") == "PROPOSE"
        }

    def _persist_survival_population(
        self,
        opportunity_set: OpportunitySet,
        messages: dict[str, dict[str, Any]],
        observations_by_message: dict[str, tuple[float, bool]],
        exclusion_reasons: dict[str, str],
        *,
        selected_message_ids: list[str],
        dependency: dict[str, Any],
    ) -> dict[str, Any]:
        selected = set(selected_message_ids)
        members: list[PopulationMember] = []
        exclusions: list[PopulationExclusion] = []
        missingness: Counter[str] = Counter()
        observations: list[tuple[float, bool]] = []
        for message_id, message in messages.items():
            if message_id not in selected:
                continue
            if message_id in observations_by_message:
                members.append(
                    PopulationMember(
                        object_type="message_revision",
                        object_id=message_id,
                        revision_id=message["revision_id"],
                        conversation_id=message["conversation_id"],
                    )
                )
                observations.append(observations_by_message[message_id])
                continue
            reason = exclusion_reasons.get(message_id, "not_eligible_for_survival_estimand")
            missingness[reason] += 1
            exclusions.append(
                PopulationExclusion(
                    object_type="message_revision",
                    object_id=message_id,
                    revision_id=message["revision_id"],
                    reason=reason,
                )
            )

        dependency_runs = (
            {"proposal_annotations": str(dependency["run_id"])}
            if dependency.get("run_id")
            else {}
        )
        manifest = self._population_service().commit(
            snapshot_id=opportunity_set.snapshot_id,
            selector=str(dependency["selector"]),
            selector_version=str(dependency["selector_version"]),
            members=members,
            exclusions=exclusions,
            resolved_dependency_runs=dependency_runs,
        )
        summary = self._survival_summary(observations)
        return {
            "status": "available",
            "selector": dependency["selector"],
            "selector_version": dependency["selector_version"],
            "annotation_dependency": {
                key: value
                for key, value in dependency.items()
                if key not in {"status", "selector", "selector_version"}
            },
            "manifest_id": manifest.id,
            "manifest_content_hash": manifest.content_hash,
            "population_hash": manifest.population_hash,
            "selected_count": len(selected_message_ids),
            "population_count": manifest.population_count,
            "exclusion_count": manifest.exclusion_count,
            "denominator": summary["denominator"],
            "numerator": summary["numerator"],
            "missingness": dict(missingness),
            "estimate": summary["estimate"],
            "uncertainty": summary["uncertainty"],
            "opportunity_set_id": opportunity_set.id,
            "opportunity_set_hash": opportunity_set.content_hash,
        }

    @staticmethod
    def _unavailable_survival_population(dependency: dict[str, Any]) -> dict[str, Any]:
        return {
            "status": "unavailable",
            "reason": dependency.get("reason", "population_dependency_unavailable"),
            "selector": dependency.get("selector"),
            "selector_version": dependency.get("selector_version"),
            "annotation_dependency": {
                key: value
                for key, value in dependency.items()
                if key not in {"status", "reason", "selector", "selector_version"}
            },
            "denominator": None,
            "numerator": None,
            "missingness": {},
            "estimate": None,
            "uncertainty": {
                "status": "unavailable",
                "reason": dependency.get("reason", "population_dependency_unavailable"),
            },
        }

    def _relational_event(
        self,
        messages: dict[str, dict[str, Any]],
        events: list[dict[str, Any]],
        opportunity_set,
        risk_sets_by_message: dict[str, RiskSet],
    ) -> dict[str, Any]:
        dyad = Counter()
        incoming = Counter()
        last: dict[tuple[str, str, str], datetime] = {}
        risk_sets = []
        excluded = Counter()
        mismatch_risk_set_ids: list[str] = []
        ordered_events = sorted(
            events,
            key=lambda item: (
                item["source"]["conversation_id"],
                item["source"]["sent_at"],
                item["source"]["id"],
            ),
        )
        for (_conversation_id, _event_at), group_iter in itertools.groupby(
            ordered_events,
            key=lambda item: (
                item["source"]["conversation_id"],
                item["source"]["sent_at"],
            ),
        ):
            tied_group = list(group_iter)
            for event in tied_group:
                source, target = event["source"], event["target"]
                conversation_id = source["conversation_id"]
                sender, receiver = source["sender_id"], target["sender_id"]
                risk_set = risk_sets_by_message.get(source["id"])
                if risk_set is None:
                    excluded["missing_shared_risk_set"] += 1
                    continue
                if risk_set.observed_receiver_mismatch:
                    excluded["observed_receiver_outside_proxy_risk_set"] += 1
                    mismatch_risk_set_ids.append(risk_set.id)
                    continue
                if risk_set.exclusion_reason is not None:
                    excluded[risk_set.exclusion_reason.casefold()] += 1
                    continue
                if not sender or not receiver:
                    excluded["unresolved_actor"] += 1
                    continue
                choices = list(risk_set.eligible_receiver_ids)
                if receiver not in choices:
                    excluded["observed_receiver_not_eligible"] += 1
                    continue
                if len(choices) <= 1:
                    excluded["uninformative_choice_set"] += 1
                    continue
                matrix = []
                for candidate in choices:
                    previous = last.get((conversation_id, sender, candidate))
                    hours = (
                        (source["sent_at"] - previous).total_seconds() / 3600
                        if previous
                        else None
                    )
                    matrix.append(
                        [
                            math.log1p(dyad[(conversation_id, sender, candidate)]),
                            math.log1p(dyad[(conversation_id, candidate, sender)]),
                            math.log1p(incoming[(conversation_id, candidate)]),
                            math.exp(-hours / 24) if hours is not None and hours >= 0 else 0,
                        ]
                    )
                risk_sets.append(
                    (np.asarray(matrix), choices.index(receiver), conversation_id)
                )

            # Apply event history only after all events at this conversation/time
            # have been scored. Stable ordering is for reproducibility, not causality.
            for event in tied_group:
                source, target = event["source"], event["target"]
                conversation_id = source["conversation_id"]
                sender, receiver = source["sender_id"], target["sender_id"]
                if sender and receiver and sender != receiver:
                    dyad[(conversation_id, sender, receiver)] += 1
                    incoming[(conversation_id, receiver)] += 1
                    last[(conversation_id, sender, receiver)] = source["sent_at"]
        names = ["repetition", "reciprocity", "receiver_popularity", "dyad_recency_24h"]
        opportunity = {
            "opportunity_set_id": opportunity_set.id,
            "opportunity_set_hash": opportunity_set.content_hash,
            "policy": opportunity_set.policy,
            "policy_version": opportunity_set.policy_version,
            "configuration": opportunity_set.configuration,
            "risk_set_count": opportunity_set.risk_set_count,
            "choice_informative_count": opportunity_set.choice_informative_count,
            "observed_receiver_mismatch_count": (
                opportunity_set.observed_receiver_mismatch_count
            ),
            "mismatch_risk_set_ids": mismatch_risk_set_ids,
        }
        controls = [
            "sender",
            "shared_conversation_risk_set",
            "conversation_local_event_history",
            "strictly_prior_timestamp_history",
        ]
        parameter_count = len(names)
        centered_designs = [
            matrix - matrix.mean(axis=0, keepdims=True)
            for matrix, _chosen, _conversation_id in risk_sets
        ]
        centered_design = (
            np.vstack(centered_designs)
            if centered_designs
            else np.empty((0, parameter_count), dtype=float)
        )
        design_rank = int(np.linalg.matrix_rank(centered_design)) if centered_design.size else 0
        feature_variation = {
            name: bool(centered_design.size and np.any(np.abs(centered_design[:, index]) > 1e-12))
            for index, name in enumerate(names)
        }
        guard_passed = len(risk_sets) >= 10
        guard = computational_guard(
            "receiver_choice_minimum_informative_risk_sets",
            passed=guard_passed,
            requirements={"informative_risk_sets_minimum": 10},
            observed={"informative_risk_sets": len(risk_sets)},
            reason=None if guard_passed else "fewer_than_10_informative_risk_sets",
        )
        effective_information = {
            "informative_risk_sets": len(risk_sets),
            "conversation_clusters": len(
                {conversation_id for _matrix, _chosen, conversation_id in risk_sets}
            ),
            "choice_comparisons": sum(
                max(matrix.shape[0] - 1, 0)
                for matrix, _chosen, _conversation_id in risk_sets
            ),
            "observed_reply_events": len(events),
        }
        variation_checks = [
            eligibility_check(
                f"within_risk_set_variation:{name}",
                varies,
                observed=varies,
                requirement="at_least_one_nonzero_within_risk_set_contrast",
                reason=None if varies else "feature_has_no_within_risk_set_variation",
            )
            for name, varies in feature_variation.items()
        ]
        identifiability_checks = [
            eligibility_check(
                "within_risk_set_design_rank",
                design_rank == parameter_count,
                observed=design_rank,
                requirement=parameter_count,
                reason=(
                    None
                    if design_rank == parameter_count
                    else "within_risk_set_design_rank_below_parameter_count"
                ),
            ),
            eligibility_check(
                "observed_receivers_within_shared_risk_sets",
                not mismatch_risk_set_ids,
                observed=len(mismatch_risk_set_ids),
                requirement=0,
                reason=(
                    None
                    if not mismatch_risk_set_ids
                    else "observed_receiver_outside_proxy_risk_set"
                ),
            ),
        ]

        def fit_eligibility(
            *,
            optimization: dict[str, Any],
            fit_available: bool,
            unavailable_reason: str | None = None,
        ) -> dict[str, Any]:
            return recovery_gated_fit_eligibility(
                computational_guard_payload=guard,
                parameter_count=parameter_count,
                parameter_count_basis="four_predeclared_receiver_choice_covariates",
                effective_information=effective_information,
                variation_checks=variation_checks,
                identifiability_checks=identifiability_checks,
                optimization=optimization,
                fit_available=fit_available,
                unavailable_reason=unavailable_reason,
            )

        if mismatch_risk_set_ids:
            return {
                "status": "unavailable",
                "method": "sender_conditioned_relational_event_receiver_choice_regularized_fit",
                "estimate": {},
                "sample_size": len(risk_sets),
                "denominator": len(events),
                "numerator": None,
                "uncertainty": {
                    "method": "not_estimated",
                    "reason": "observed_receiver_outside_proxy_risk_set",
                },
                "missingness": dict(excluded),
                "controls": controls,
                "opportunity": opportunity,
                "null_model": None,
                "causal_status": "associational",
                "fit_eligibility": fit_eligibility(
                    optimization=optimization_diagnostics(
                        "BFGS",
                        attempted=False,
                        converged=None,
                        status="not_attempted",
                        message="observed_receiver_outside_proxy_risk_set",
                    ),
                    fit_available=False,
                    unavailable_reason="observed_receiver_outside_proxy_risk_set",
                ),
            }
        if len(risk_sets) < 10:
            return {
                "status": "unavailable",
                "method": "sender_conditioned_relational_event_receiver_choice_regularized_fit",
                "estimate": {},
                "sample_size": len(risk_sets),
                "denominator": len(events),
                "numerator": None,
                "uncertainty": {
                    "method": "not_estimated",
                    "reason": "fewer_than_10_informative_risk_sets",
                },
                "missingness": dict(excluded),
                "controls": controls,
                "opportunity": opportunity,
                "null_model": None,
                "causal_status": "associational",
                "fit_eligibility": fit_eligibility(
                    optimization=optimization_diagnostics(
                        "BFGS",
                        attempted=False,
                        converged=None,
                        status="not_attempted",
                        message="fewer_than_10_informative_risk_sets",
                    ),
                    fit_available=False,
                    unavailable_reason="fewer_than_10_informative_risk_sets",
                ),
            }

        def objective(beta: np.ndarray) -> float:
            value = 0.0
            for matrix, chosen, _conversation_id in risk_sets:
                scores = matrix @ beta
                maximum = float(np.max(scores))
                value -= float(scores[chosen] - maximum - np.log(np.exp(scores - maximum).sum()))
            return value + 0.5 * float(beta @ beta) * 0.01

        fit = minimize(objective, np.zeros(4), method="BFGS")
        optimization = optimization_diagnostics(
            "BFGS",
            attempted=True,
            converged=bool(fit.success),
            status="converged" if fit.success else "nonconverged",
            message=str(fit.message),
            iterations=int(fit.nit) if getattr(fit, "nit", None) is not None else None,
        )
        if not fit.success:
            return {
                "status": "unavailable",
                "method": "sender_conditioned_relational_event_receiver_choice_regularized_fit",
                "estimate": {},
                "sample_size": len(risk_sets),
                "denominator": len(events),
                "numerator": None,
                "uncertainty": {
                    "method": "not_estimated",
                    "reason": "optimizer_nonconvergence",
                },
                "missingness": dict(excluded),
                "controls": controls,
                "opportunity": opportunity,
                "null_model": None,
                "causal_status": "associational",
                "fit_eligibility": fit_eligibility(
                    optimization=optimization,
                    fit_available=False,
                    unavailable_reason="optimizer_nonconvergence",
                ),
            }
        coefficients = {name: float(value) for name, value in zip(names, fit.x, strict=True)}
        return {
            "status": "available",
            "method": "sender_conditioned_relational_event_receiver_choice_regularized_fit",
            "estimate": {
                "coefficients": coefficients,
                "relative_choice_odds": {
                    name: math.exp(value) for name, value in coefficients.items()
                },
                "converged": bool(fit.success),
            },
            "sample_size": len(risk_sets),
            "denominator": len(events),
            "numerator": None,
            "uncertainty": {
                "method": "regularized_conditional_choice_likelihood",
                "optimizer": "BFGS",
            },
            "missingness": dict(excluded),
            "controls": controls,
            "opportunity": opportunity,
            "null_model": None,
            "causal_status": "associational",
            "fit_eligibility": fit_eligibility(
                optimization=optimization,
                fit_available=True,
            ),
        }

    @staticmethod
    def _style(text: str) -> dict[str, float]:
        words = [word.casefold() for word in TOKEN.findall(text)]
        total = max(len(words), 1)
        if words:
            word_array = np.asarray(words)
            function_words = float(np.isin(word_array, list(FUNCTION_WORDS)).sum()) / total
            pronouns = float(np.isin(word_array, list(PRONOUNS)).sum()) / total
            particles = float(np.isin(word_array, list(PARTICLES)).sum()) / total
        else:
            function_words = 0.0
            pronouns = 0.0
            particles = 0.0
        return {
            "function_words": function_words,
            "pronouns": pronouns,
            "particles": particles,
            "punctuation": sum(text.count(mark) for mark in ".,!?;:") / max(len(text), 1),
            "emoji": len(EMOJI.findall(text)) / max(len(text), 1),
            "length": min(len(words), 100) / 100,
        }

    @staticmethod
    def _mean_vectors(vectors: list[dict[str, float]]) -> dict[str, float]:
        keys = list(vectors[0])
        matrix = np.asarray([[item[key] for key in keys] for item in vectors], dtype=float)
        means = matrix.mean(axis=0)
        return {key: float(means[index]) for index, key in enumerate(keys)}

    @staticmethod
    def _similarity(left: dict[str, float], right: dict[str, float]) -> float:
        keys = list(left)
        left_values = np.asarray([left[key] for key in keys], dtype=float)
        right_values = np.asarray([right[key] for key in keys], dtype=float)
        scores = 1.0 - np.minimum(np.abs(left_values - right_values), 1.0)
        return float(scores.sum() / len(keys))

    @staticmethod
    def _standard_error(values: list[float]) -> float:
        if len(values) < 2:
            return 0
        mean = sum(values) / len(values)
        return math.sqrt(
            sum((value - mean) ** 2 for value in values) / (len(values) - 1)
        ) / math.sqrt(len(values))

    @staticmethod
    def _kaplan_meier(observations: list[tuple[float, bool]]) -> list[dict[str, Any]]:
        at_risk = len(observations)
        survival = 1.0
        greenwood_sum = 0.0
        z_value = NormalDist().inv_cdf(0.975)
        output: list[dict[str, Any]] = []
        if not observations:
            return output
        durations = np.fromiter(
            (duration for duration, _observed in observations),
            dtype=float,
            count=len(observations),
        )
        observed_flags = np.fromiter(
            (observed for _duration, observed in observations),
            dtype=bool,
            count=len(observations),
        )
        for time in sorted({duration for duration, _observed in observations}):
            at_time = durations == time
            deaths = int(np.count_nonzero(at_time & observed_flags))
            censored = int(np.count_nonzero(at_time & ~observed_flags))
            if deaths and at_risk:
                survival *= 1 - deaths / at_risk
                if deaths < at_risk:
                    greenwood_sum += deaths / (at_risk * (at_risk - deaths))

            lower: float | None = None
            upper: float | None = None
            interval_status = "unavailable"
            if survival <= 0:
                variance: float | None = None
                interval_reason = "greenwood_undefined_at_survival_zero"
            else:
                variance = survival * survival * greenwood_sum
                if survival >= 1:
                    interval_reason = "log_log_interval_undefined_at_survival_one"
                else:
                    log_survival = math.log(survival)
                    log_log_survival = math.log(-log_survival)
                    standard_error = math.sqrt(greenwood_sum) / abs(log_survival)
                    lower = math.exp(
                        -math.exp(log_log_survival + z_value * standard_error)
                    )
                    upper = math.exp(
                        -math.exp(log_log_survival - z_value * standard_error)
                    )
                    interval_status = "available"
                    interval_reason = None

            output.append(
                {
                    "minutes": time,
                    "survival": survival,
                    "variance": variance,
                    "lower": lower,
                    "upper": upper,
                    "interval_status": interval_status,
                    "interval_reason": interval_reason,
                    "at_risk": at_risk,
                    "events": deaths,
                    "replies": deaths,
                    "censored": censored,
                }
            )
            at_risk -= deaths + censored
        return output

    @classmethod
    def _survival_summary(cls, observations: list[tuple[float, bool]]) -> dict[str, Any]:
        curve = cls._kaplan_meier(observations)
        median = next((point["minutes"] for point in curve if point["survival"] <= 0.5), None)
        if not observations:
            median_status = "unavailable"
            median_reason = "empty_eligible_population"
        elif median is None:
            median_status = "unavailable"
            median_reason = "survival_did_not_reach_half"
        else:
            median_status = "available"
            median_reason = None
        interval_points = sum(point["interval_status"] == "available" for point in curve)
        if not observations:
            uncertainty = {
                "status": "unavailable",
                "method": "greenwood_log_log_pointwise",
                "confidence_level": 0.95,
                "reason": "empty_eligible_population",
            }
        elif interval_points == 0:
            uncertainty = {
                "status": "unavailable",
                "method": "greenwood_log_log_pointwise",
                "confidence_level": 0.95,
                "reason": "no_interior_survival_probability_for_log_log_interval",
            }
        else:
            uncertainty = {
                "status": "available",
                "method": "greenwood_log_log_pointwise",
                "confidence_level": 0.95,
                "available_point_count": interval_points,
                "unavailable_boundary_point_count": len(curve) - interval_points,
                "independence_assumption": "observations_treated_as_independent",
            }
        return {
            "estimate": {
                "median_minutes": median,
                "median_status": median_status,
                "median_reason": median_reason,
                "survival_curve": curve,
            },
            "sample_size": len(observations),
            "denominator": len(observations),
            "numerator": sum(observed for _duration, observed in observations),
            "uncertainty": uncertainty,
        }

    @classmethod
    def _clustered_survival_sensitivity(
        cls,
        observations: list[dict[str, Any]],
        *,
        segmentation_run_id: str,
        segmentation_fingerprint: str,
    ) -> dict[str, Any]:
        method = "episode_cluster_bootstrap_percentile"
        repetitions = int(SURVIVAL_CONFIGURATION["bootstrap_repetitions"])
        seed = int(SURVIVAL_CONFIGURATION["bootstrap_seed"])
        clustered: dict[str, dict[str, list[tuple[float, bool]]]] = defaultdict(
            lambda: defaultdict(list)
        )
        missing_membership = 0
        for row in observations:
            episode_id = row.get("episode_id")
            if episode_id is None:
                missing_membership += 1
                continue
            clustered[str(row["conversation_id"])][str(episode_id)].append(
                (float(row["duration"]), bool(row["observed"]))
            )

        cluster_count = sum(len(episodes) for episodes in clustered.values())
        clustered_sample_size = sum(
            len(values)
            for episodes in clustered.values()
            for values in episodes.values()
        )
        cluster_design = {
            "segmentation_run_id": segmentation_run_id,
            "segmentation_fingerprint": segmentation_fingerprint,
            "unit": SURVIVAL_CONFIGURATION["cluster_unit"],
            "conversation_count": len(clustered),
            "episode_cluster_count": cluster_count,
            "clustered_sample_size": clustered_sample_size,
            "bootstrap_repetitions": repetitions,
            "seed": seed,
            "resampling_policy": "sample_episode_clusters_with_replacement_within_conversation",
        }
        base = {
            "method": method,
            "confidence_level": 0.95,
            "cluster_design": cluster_design,
            "missingness": {
                "eligible_observations_without_episode_membership": missing_membership,
            },
            "interpretation": (
                "dependence_sensitivity_separate_from_primary_greenwood_log_log_intervals"
            ),
        }
        if missing_membership:
            return {
                **base,
                "status": "unavailable",
                "reason": "incomplete_episode_cluster_membership",
                "survival_curve": [],
                "median": {
                    "status": "unavailable",
                    "reason": "incomplete_episode_cluster_membership",
                    "lower_minutes": None,
                    "upper_minutes": None,
                },
            }
        if clustered_sample_size == 0:
            return {
                **base,
                "status": "unavailable",
                "reason": "no_clustered_survival_observations",
                "survival_curve": [],
                "median": {
                    "status": "unavailable",
                    "reason": "no_clustered_survival_observations",
                    "lower_minutes": None,
                    "upper_minutes": None,
                },
            }
        if cluster_count < 2:
            return {
                **base,
                "status": "unavailable",
                "reason": "fewer_than_2_episode_clusters",
                "survival_curve": [],
                "median": {
                    "status": "unavailable",
                    "reason": "fewer_than_2_episode_clusters",
                    "lower_minutes": None,
                    "upper_minutes": None,
                },
            }

        baseline_observations = [
            observation
            for conversation_id in sorted(clustered)
            for episode_id in sorted(clustered[conversation_id])
            for observation in clustered[conversation_id][episode_id]
        ]
        baseline_times = [
            float(point["minutes"])
            for point in cls._kaplan_meier(baseline_observations)
        ]
        survival_draws: dict[float, list[float]] = {
            time: [] for time in baseline_times
        }
        median_draws: list[float] = []
        unattained_median_draws = 0
        rng = np.random.default_rng(seed)

        for _ in range(repetitions):
            sampled: list[tuple[float, bool]] = []
            for conversation_id in sorted(clustered):
                episodes = clustered[conversation_id]
                episode_ids = sorted(episodes)
                sampled_indices = rng.integers(0, len(episode_ids), size=len(episode_ids))
                for index in sampled_indices:
                    sampled.extend(episodes[episode_ids[int(index)]])
            draw_curve = cls._kaplan_meier(sampled)
            for time in baseline_times:
                survival_draws[time].append(cls._survival_at(draw_curve, time))
            median = next(
                (
                    float(point["minutes"])
                    for point in draw_curve
                    if float(point["survival"]) <= 0.5
                ),
                None,
            )
            if median is None:
                unattained_median_draws += 1
            else:
                median_draws.append(median)

        curve_intervals: list[dict[str, Any]] = []
        available_points = 0
        for time in baseline_times:
            lower, upper = np.quantile(
                np.asarray(survival_draws[time], dtype=float),
                [0.025, 0.975],
            ).tolist()
            if math.isclose(lower, upper, rel_tol=0.0, abs_tol=1e-15):
                curve_intervals.append(
                    {
                        "minutes": time,
                        "lower": None,
                        "upper": None,
                        "interval_status": "unavailable",
                        "interval_reason": "bootstrap_distribution_degenerate",
                    }
                )
            else:
                available_points += 1
                curve_intervals.append(
                    {
                        "minutes": time,
                        "lower": float(lower),
                        "upper": float(upper),
                        "interval_status": "available",
                        "interval_reason": None,
                    }
                )

        if unattained_median_draws:
            median_payload: dict[str, Any] = {
                "status": "unavailable",
                "reason": "bootstrap_draws_with_unattained_median",
                "lower_minutes": None,
                "upper_minutes": None,
                "attained_draws": len(median_draws),
                "unattained_draws": unattained_median_draws,
            }
        else:
            median_lower, median_upper = np.quantile(
                np.asarray(median_draws, dtype=float),
                [0.025, 0.975],
            ).tolist()
            if math.isclose(median_lower, median_upper, rel_tol=0.0, abs_tol=1e-15):
                median_payload = {
                    "status": "unavailable",
                    "reason": "bootstrap_distribution_degenerate",
                    "lower_minutes": None,
                    "upper_minutes": None,
                    "attained_draws": len(median_draws),
                    "unattained_draws": 0,
                }
            else:
                median_payload = {
                    "status": "available",
                    "reason": None,
                    "lower_minutes": float(median_lower),
                    "upper_minutes": float(median_upper),
                    "attained_draws": len(median_draws),
                    "unattained_draws": 0,
                }

        status = "available" if available_points else "unavailable"
        return {
            **base,
            "status": status,
            "reason": None if available_points else "bootstrap_distribution_degenerate",
            "available_curve_point_count": available_points,
            "unavailable_curve_point_count": len(curve_intervals) - available_points,
            "survival_curve": curve_intervals,
            "median": median_payload,
        }

    @staticmethod
    def _survival_at(curve: list[dict[str, Any]], time: float) -> float:
        if not curve:
            return 1.0
        times = [float(point["minutes"]) for point in curve]
        index = bisect_right(times, time) - 1
        if index < 0:
            return 1.0
        return float(curve[index]["survival"])

    def _persist(
        self,
        run: AnalysisRun,
        corpus_id: str,
        definition_id: str,
        payload: dict[str, Any],
        event_population_manifest_id: str,
    ) -> None:
        if self.session.get(MeasurementDefinition, definition_id) is None:
            self.session.add(
                MeasurementDefinition(
                    id=definition_id,
                    version=definition_id.split("@", 1)[-1],
                    title=definition_id,
                    description="Provisional interaction-dynamics measurement",
                    unit_of_analysis="reply_event",
                    manifest={"causal": False, "event_source": "explicit_replies"},
                )
            )
        result_id = new_id()
        created_at = now_utc()
        validity_report = provisional_validity_report(
            run_id=run.id,
            execution_status="completed",
            sample_size=payload.get("sample_size"),
            uncertainty_available=bool(
                payload.get("uncertainty", {}).get("status") == "available"
            ),
            unavailable_reasons=(
                [str(payload["uncertainty"]["reason"])]
                if payload.get("uncertainty", {}).get("reason")
                else []
            ),
        )
        _core_insert(
            self.session,
            MeasurementResult,
            [
                {
                    "id": result_id,
                    "definition_id": definition_id,
                    "run_id": run.id,
                    "subject_type": "corpus",
                    "subject_id": corpus_id,
                    "result": payload,
                    "provenance": {
                        "snapshot_id": run.snapshot_id,
                        "run_id": run.id,
                        "analysis_version": ANALYSIS_VERSION,
                        "population_manifest_id": event_population_manifest_id,
                    },
                    "validity_report": validity_report,
                    "created_at": created_at,
                }
            ],
        )
        self.session.flush()
        edge_rows = [
            {
                "id": new_id(),
                "source_type": "population_manifest",
                "source_id": event_population_manifest_id,
                "target_type": "measurement",
                "target_id": result_id,
                "relation": "USES_POPULATION_MANIFEST",
                "run_id": run.id,
                "created_at": created_at,
            }
        ]
        opportunity_set_id = payload.get("opportunity_set_id") or payload.get(
            "opportunity", {}
        ).get("opportunity_set_id")
        if opportunity_set_id:
            edge_rows.append(
                {
                    "id": new_id(),
                    "source_type": "opportunity_set",
                    "source_id": str(opportunity_set_id),
                    "target_type": "measurement",
                    "target_id": result_id,
                    "relation": "USES_OPPORTUNITY_SET",
                    "run_id": run.id,
                    "created_at": created_at,
                }
            )
        _core_insert(self.session, DerivationEdge, edge_rows)

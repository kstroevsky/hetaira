from __future__ import annotations

import hashlib
import json
import math
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from .analysis_resources import AnalysisResourceService
from .execution_provenance import ExecutionProvenanceService
from .models import (
    AnalysisRun,
    AnalysisTask,
    ConceptCluster,
    ConceptClusterMembership,
    CorpusSnapshot,
    DependencyFingerprint,
    PopulationManifest,
    PropositionCluster,
    PropositionClusterMembership,
    SemanticIdentityCandidate,
    SemanticIdentityRelation,
    SemanticIdentityReview,
    SpecificationEvaluation,
    SpecificationFamily,
    new_id,
    now_utc,
)

SPECIFICATION_FAMILY_VERSION = "specification-family@0.2.0"
SPECIFICATION_EVALUATION_VERSION = "specification-evaluation@0.2.0"

DEVELOPMENT = "DEVELOPMENT"
CHALLENGE = "CHALLENGE"
FROZEN_EVALUATION = "FROZEN_EVALUATION"
MANIFEST_ROLES = {DEVELOPMENT, CHALLENGE, FROZEN_EVALUATION}

NEGATIVE_CONTROL_TYPES = {
    "temporal_reversal",
    "dyad_shuffle",
    "topic_shuffle",
    "unrelated_concept_uptake",
    "pseudo_reply_target",
    "time_reversed_point_process",
}
BLOCK_PRESERVING_CONTROL_TYPES = {"dyad_shuffle", "topic_shuffle"}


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


def _run_identity(
    run: AnalysisRun,
    *,
    consumed_state_binding: dict[str, Any] | None = None,
) -> dict[str, Any]:
    identity: dict[str, Any] = {
        "analysis_run_id": run.id,
        "snapshot_id": run.snapshot_id,
        "run_type": run.run_type,
        "configuration": run.configuration,
    }
    if consumed_state_binding is not None:
        identity["consumed_state_binding"] = consumed_state_binding
    return {**identity, "content_hash": _canonical_hash(identity)}


def _declaration_signature(member: dict[str, Any]) -> dict[str, Any]:
    control = member.get("negative_control")
    declared_control = None
    if control is not None:
        declared_control = {
            key: value
            for key, value in control.items()
            if key not in {"source_constraints", "failure_semantics"}
        }
    return {
        "member_id": member["member_id"],
        "specification": member["specification"],
        "effect_scale": member.get("effect_scale"),
        "effect_group": member.get("effect_group", "primary"),
        "negative_control": declared_control,
    }


class SpecificationFamilyService:
    def __init__(self, session: Session) -> None:
        self.session = session

    def register_family(
        self,
        corpus_id: str,
        *,
        population_manifest_id: str,
        family_key: str,
        family_version: str,
        manifest_role: str,
        estimand: str,
        budget: int,
        dimensions: dict[str, Any],
        members: list[dict[str, Any]],
        selection_policy: dict[str, Any],
        dependence_policy: dict[str, Any],
        negative_control_policy: dict[str, Any],
        source_family_id: str | None = None,
    ) -> SpecificationFamily:
        if manifest_role not in MANIFEST_ROLES:
            raise ValueError(
                "manifest_role must be DEVELOPMENT, CHALLENGE, or FROZEN_EVALUATION"
            )
        if not family_key.strip() or not family_version.strip() or not estimand.strip():
            raise ValueError("family key, version, and estimand must be non-empty")
        if budget <= 0:
            raise ValueError("specification family budget must be positive")
        if not members:
            raise ValueError("specification family must declare at least one member")
        if len(members) > budget:
            raise ValueError("specification family exceeds its predeclared budget")

        population = self._population(population_manifest_id)
        snapshot = self.session.get(CorpusSnapshot, population.snapshot_id)
        if snapshot is None:
            raise LookupError("population snapshot not found")
        if snapshot.corpus_id != corpus_id:
            raise ValueError("population manifest does not belong to the requested corpus")

        source_family: SpecificationFamily | None = None
        if source_family_id is not None:
            source_family = self._family(source_family_id)
            if source_family.corpus_id != corpus_id:
                raise ValueError("source family does not belong to the requested corpus")
        if manifest_role == FROZEN_EVALUATION and source_family is None:
            raise ValueError("frozen evaluation families require a source family")
        if manifest_role != FROZEN_EVALUATION and source_family is not None:
            raise ValueError("source_family_id is reserved for frozen evaluation families")

        normalized_members = [
            self._normalize_member(member, population) for member in members
        ]
        member_ids = [member["member_id"] for member in normalized_members]
        if len(member_ids) != len(set(member_ids)):
            raise ValueError("specification family member_id values must be unique")

        normalized_selection = {
            **selection_policy,
            "predeclared_finite_family": True,
            "best_result_selection": "forbidden",
        }
        normalized_dependence = {
            **dependence_policy,
            "correlated_specifications_are_independent_replications": False,
        }
        normalized_controls = {
            **negative_control_policy,
            "same_source_constraints_required": True,
            "placebo_failure_semantics": (
                "diagnostic_against_claimed_interpretation_not_proof_of_negation"
            ),
        }

        if source_family is not None:
            self._validate_frozen_derivation(
                source_family,
                population,
                estimand=estimand,
                budget=budget,
                dimensions=dimensions,
                members=normalized_members,
                selection_policy=normalized_selection,
                dependence_policy=normalized_dependence,
                negative_control_policy=normalized_controls,
            )

        identity = {
            "schema": SPECIFICATION_FAMILY_VERSION,
            "corpus_id": corpus_id,
            "snapshot_id": population.snapshot_id,
            "population_manifest_id": population.id,
            "population_content_hash": population.content_hash,
            "population_hash": population.population_hash,
            "source_family_id": source_family.id if source_family else None,
            "source_family_hash": source_family.content_hash if source_family else None,
            "family_key": family_key,
            "family_version": family_version,
            "manifest_role": manifest_role,
            "estimand": estimand,
            "budget": budget,
            "dimensions": dimensions,
            "members": normalized_members,
            "selection_policy": normalized_selection,
            "dependence_policy": normalized_dependence,
            "negative_control_policy": normalized_controls,
        }
        content_hash = _canonical_hash(identity)
        existing = self.session.scalar(
            select(SpecificationFamily).where(SpecificationFamily.content_hash == content_hash)
        )
        if existing is not None:
            return existing

        family = SpecificationFamily(
            id=new_id(),
            corpus_id=corpus_id,
            snapshot_id=population.snapshot_id,
            population_manifest_id=population.id,
            source_family_id=source_family.id if source_family else None,
            family_key=family_key,
            family_version=family_version,
            manifest_role=manifest_role,
            estimand=estimand,
            budget=budget,
            dimensions=dimensions,
            members=normalized_members,
            selection_policy=normalized_selection,
            dependence_policy=normalized_dependence,
            negative_control_policy=normalized_controls,
            population_hash=population.population_hash,
            content_hash=content_hash,
        )
        self.session.add(family)
        self.session.flush()
        return family

    def freeze_family(
        self,
        source_family_id: str,
        *,
        population_manifest_id: str,
        members: list[dict[str, Any]],
    ) -> SpecificationFamily:
        source = self._family(source_family_id)
        if source.manifest_role not in {DEVELOPMENT, CHALLENGE}:
            raise ValueError("only development or challenge families can be frozen")

        existing = self.session.scalar(
            select(SpecificationFamily).where(
                SpecificationFamily.source_family_id == source.id,
                SpecificationFamily.manifest_role == FROZEN_EVALUATION,
            )
        )
        if existing is not None:
            if existing.population_manifest_id != population_manifest_id:
                raise ValueError("source family already has a frozen evaluation manifest")
            candidate = [
                self._normalize_member(member, self._population(population_manifest_id))
                for member in members
            ]
            if [_declaration_signature(item) for item in candidate] != [
                _declaration_signature(item) for item in existing.members
            ]:
                raise ValueError("frozen evaluation family cannot be iteratively redefined")
            candidate_bindings = [
                (
                    item.get("status"),
                    item.get("analysis_run_id"),
                    item.get("run_identity_hash"),
                    item.get("requested_run_identity_hash"),
                )
                for item in candidate
            ]
            existing_bindings = [
                (
                    item.get("status"),
                    item.get("analysis_run_id"),
                    item.get("run_identity_hash"),
                    item.get("requested_run_identity_hash"),
                )
                for item in existing.members
            ]
            if candidate_bindings != existing_bindings:
                raise ValueError("frozen evaluation family cannot be iteratively redefined")
            return existing

        return self.register_family(
            source.corpus_id,
            population_manifest_id=population_manifest_id,
            family_key=source.family_key,
            family_version=source.family_version,
            manifest_role=FROZEN_EVALUATION,
            estimand=source.estimand,
            budget=source.budget,
            dimensions=source.dimensions,
            members=members,
            selection_policy=source.selection_policy,
            dependence_policy=source.dependence_policy,
            negative_control_policy=source.negative_control_policy,
            source_family_id=source.id,
        )

    def evaluate_family(
        self,
        family_id: str,
        *,
        member_results: list[dict[str, Any]],
    ) -> SpecificationEvaluation:
        family = self._family(family_id)
        existing = self.session.scalar(
            select(SpecificationEvaluation).where(
                SpecificationEvaluation.family_id == family.id,
                SpecificationEvaluation.evaluation_version
                == SPECIFICATION_EVALUATION_VERSION,
            )
        )
        normalized_results = self._normalize_results(
            family,
            member_results,
            allow_live_consumption_drift=existing is not None,
        )
        summary = self._summarize(family, normalized_results)
        identity = {
            "evaluation_version": SPECIFICATION_EVALUATION_VERSION,
            "family_id": family.id,
            "family_content_hash": family.content_hash,
            "member_results": normalized_results,
            "summary": summary,
        }
        content_hash = _canonical_hash(identity)
        if existing is not None:
            if existing.content_hash != content_hash:
                raise ValueError(
                    "specification family was already evaluated; iterative tuning is forbidden"
                )
            return existing

        fingerprint = _canonical_hash(
            {
                "family_hash": family.content_hash,
                "evaluation_version": SPECIFICATION_EVALUATION_VERSION,
            }
        )
        snapshot = self.session.get(CorpusSnapshot, family.snapshot_id)
        if snapshot is None:
            raise LookupError("specification family snapshot not found")
        resource_preflight = AnalysisResourceService(self.session).require_allowed(
            snapshot,
            "specification-family-evaluation",
            effective_input_count=len(family.members),
            effective_input_unit="specification_family_members",
            effective_input_basis="predeclared_specification_family_members",
        )
        run = AnalysisRun(
            id=new_id(),
            snapshot_id=family.snapshot_id,
            run_type="specification-family-evaluation",
            status="running",
            progress=0,
            started_at=now_utc(),
            configuration={
                "specification_family_id": family.id,
                "specification_family_hash": family.content_hash,
                "evaluation_version": SPECIFICATION_EVALUATION_VERSION,
                "fingerprint": fingerprint,
                "resource_preflight": resource_preflight,
                "deterministic_expected": True,
                "determinism_notes": (
                    "evaluation is a deterministic summary of pinned run identities and supplied "
                    "member outcomes"
                ),
            },
        )
        task = AnalysisTask(
            id=new_id(),
            run_id=run.id,
            task_key="evaluate_specification_family",
            status="running",
            progress=0,
            idempotency_key=fingerprint,
            checkpoint={"family_id": family.id},
        )
        self.session.add_all([run, task])
        self.session.flush()
        self.session.add(
            DependencyFingerprint(
                id=new_id(),
                task_id=task.id,
                dependency_type="specification_family",
                dependency_key=family.id,
                fingerprint=family.content_hash,
            )
        )
        for member in family.members:
            if member.get("analysis_run_id"):
                self.session.add(
                    DependencyFingerprint(
                        id=new_id(),
                        task_id=task.id,
                        dependency_type="specification_member_run",
                        dependency_key=member["analysis_run_id"],
                        fingerprint=member["run_identity_hash"],
                    )
                )
            binding = member.get("consumed_state_binding")
            if isinstance(binding, dict) and binding.get("state_hash"):
                self.session.add(
                    DependencyFingerprint(
                        id=new_id(),
                        task_id=task.id,
                        dependency_type=str(binding["dependency_type"]),
                        dependency_key=str(binding["dependency_key"]),
                        fingerprint=str(binding["state_hash"]),
                    )
                )

        evaluation = SpecificationEvaluation(
            id=new_id(),
            corpus_id=family.corpus_id,
            snapshot_id=family.snapshot_id,
            family_id=family.id,
            analysis_run_id=run.id,
            evaluation_version=SPECIFICATION_EVALUATION_VERSION,
            member_results=normalized_results,
            summary=summary,
            content_hash=content_hash,
        )
        self.session.add(evaluation)
        run.status = "completed"
        run.progress = 1
        run.completed_at = now_utc()
        task.status = "completed"
        task.progress = 1
        self.session.flush()
        return evaluation

    def family_payload(self, family: SpecificationFamily) -> dict[str, Any]:
        evaluation = self.session.scalar(
            select(SpecificationEvaluation).where(
                SpecificationEvaluation.family_id == family.id
            )
        )
        return {
            "id": family.id,
            "corpus_id": family.corpus_id,
            "snapshot_id": family.snapshot_id,
            "population_manifest_id": family.population_manifest_id,
            "source_family_id": family.source_family_id,
            "family_key": family.family_key,
            "family_version": family.family_version,
            "manifest_role": family.manifest_role,
            "estimand": family.estimand,
            "budget": family.budget,
            "dimensions": family.dimensions,
            "members": family.members,
            "selection_policy": family.selection_policy,
            "dependence_policy": family.dependence_policy,
            "negative_control_policy": family.negative_control_policy,
            "population_hash": family.population_hash,
            "content_hash": family.content_hash,
            "evaluation": (
                {
                    "id": evaluation.id,
                    "analysis_run_id": evaluation.analysis_run_id,
                    "evaluation_version": evaluation.evaluation_version,
                    "member_results": evaluation.member_results,
                    "summary": evaluation.summary,
                    "content_hash": evaluation.content_hash,
                }
                if evaluation is not None
                else None
            ),
        }

    def list_families(self, corpus_id: str) -> list[dict[str, Any]]:
        families = list(
            self.session.scalars(
                select(SpecificationFamily)
                .where(SpecificationFamily.corpus_id == corpus_id)
                .order_by(SpecificationFamily.created_at, SpecificationFamily.id)
            )
        )
        return [self.family_payload(family) for family in families]

    def get_family(self, family_id: str) -> SpecificationFamily:
        return self._family(family_id)

    def _consumed_domain_state_binding(
        self, run: AnalysisRun
    ) -> dict[str, Any] | None:
        if run.run_type == "outcome-events":
            from .outcomes import OutcomeService

            manifest = OutcomeService(self.session).consumption_manifest_for_run(run)
            return {
                "dependency_type": "outcome_consumption_manifest",
                "dependency_key": run.id,
                "state_hash": manifest["content_hash"],
                "counts": {
                    "objects": manifest["object_count"],
                    "participants": manifest["participant_count"],
                    "events": manifest["event_count"],
                    "episode_goals": manifest["episode_goal_count"],
                },
            }
        if run.run_type == "knowledge-flow":
            from .knowledge_flow import KnowledgeFlowService

            manifest = KnowledgeFlowService(self.session).consumption_manifest_for_run(run)
            return {
                "dependency_type": "knowledge_consumption_manifest",
                "dependency_key": run.id,
                "state_hash": manifest["content_hash"],
                "counts": {
                    "events": manifest["event_count"],
                    "decision_incorporations": len(
                        manifest["decision_incorporation_bindings"]
                    ),
                },
                "outcome_consumption_hash": manifest["outcome_consumption_hash"],
            }
        if run.run_type == "semantic-identity":
            candidates = list(
                self.session.scalars(
                    select(SemanticIdentityCandidate)
                    .where(SemanticIdentityCandidate.run_id == run.id)
                    .order_by(SemanticIdentityCandidate.id)
                )
            )
            candidate_ids = [item.id for item in candidates]
            reviews = (
                list(
                    self.session.scalars(
                        select(SemanticIdentityReview)
                        .where(SemanticIdentityReview.candidate_id.in_(candidate_ids))
                        .order_by(
                            SemanticIdentityReview.candidate_id,
                            SemanticIdentityReview.review_sequence,
                            SemanticIdentityReview.id,
                        )
                    )
                )
                if candidate_ids
                else []
            )
            prop_clusters = list(
                self.session.scalars(
                    select(PropositionCluster)
                    .where(PropositionCluster.run_id == run.id)
                    .order_by(PropositionCluster.id)
                )
            )
            prop_cluster_ids = [item.id for item in prop_clusters]
            prop_memberships = (
                list(
                    self.session.scalars(
                        select(PropositionClusterMembership)
                        .where(PropositionClusterMembership.cluster_id.in_(prop_cluster_ids))
                        .order_by(
                            PropositionClusterMembership.cluster_id,
                            PropositionClusterMembership.proposition_id,
                            PropositionClusterMembership.id,
                        )
                    )
                )
                if prop_cluster_ids
                else []
            )
            concept_clusters = list(
                self.session.scalars(
                    select(ConceptCluster)
                    .where(ConceptCluster.run_id == run.id)
                    .order_by(ConceptCluster.id)
                )
            )
            concept_cluster_ids = [item.id for item in concept_clusters]
            concept_memberships = (
                list(
                    self.session.scalars(
                        select(ConceptClusterMembership)
                        .where(ConceptClusterMembership.cluster_id.in_(concept_cluster_ids))
                        .order_by(
                            ConceptClusterMembership.cluster_id,
                            ConceptClusterMembership.mention_id,
                            ConceptClusterMembership.id,
                        )
                    )
                )
                if concept_cluster_ids
                else []
            )
            relations = list(
                self.session.scalars(
                    select(SemanticIdentityRelation)
                    .where(SemanticIdentityRelation.run_id == run.id)
                    .order_by(SemanticIdentityRelation.id)
                )
            )
            state_payload = {
                "schema": "hetaira.semantic-identity-consumption.v1",
                "semantic_identity_run_id": run.id,
                "snapshot_id": run.snapshot_id,
                "candidates": [
                    {
                        "id": item.id,
                        "candidate_state": item.candidate_state,
                        "content_hash": item.content_hash,
                    }
                    for item in candidates
                ],
                "reviews": [
                    {
                        "id": item.id,
                        "candidate_id": item.candidate_id,
                        "review_sequence": item.review_sequence,
                        "content_hash": item.content_hash,
                    }
                    for item in reviews
                ],
                "proposition_clusters": [
                    {
                        "id": item.id,
                        "status": item.status,
                        "content_hash": item.content_hash,
                    }
                    for item in prop_clusters
                ],
                "proposition_cluster_memberships": [
                    {
                        "id": item.id,
                        "cluster_id": item.cluster_id,
                        "proposition_id": item.proposition_id,
                        "membership_basis": item.membership_basis,
                        "exact_identity_key": item.exact_identity_key,
                        "review_id": item.review_id,
                        "content_hash": item.content_hash,
                    }
                    for item in prop_memberships
                ],
                "concept_clusters": [
                    {
                        "id": item.id,
                        "status": item.status,
                        "content_hash": item.content_hash,
                    }
                    for item in concept_clusters
                ],
                "concept_cluster_memberships": [
                    {
                        "id": item.id,
                        "cluster_id": item.cluster_id,
                        "mention_id": item.mention_id,
                        "membership_basis": item.membership_basis,
                        "exact_identity_key": item.exact_identity_key,
                        "review_id": item.review_id,
                        "content_hash": item.content_hash,
                    }
                    for item in concept_memberships
                ],
                "relations": [
                    {"id": item.id, "content_hash": item.content_hash}
                    for item in relations
                ],
            }
            return {
                "dependency_type": "semantic_identity_consumption_manifest",
                "dependency_key": run.id,
                "state_hash": _canonical_hash(state_payload),
                "counts": {
                    "candidates": len(candidates),
                    "reviews": len(reviews),
                    "proposition_clusters": len(prop_clusters),
                    "proposition_cluster_memberships": len(prop_memberships),
                    "concept_clusters": len(concept_clusters),
                    "concept_cluster_memberships": len(concept_memberships),
                    "relations": len(relations),
                },
            }
        return None

    def _normalize_member(
        self, member: dict[str, Any], population: PopulationManifest
    ) -> dict[str, Any]:
        member_id = str(member.get("member_id", "")).strip()
        specification = member.get("specification")
        if not member_id:
            raise ValueError("every specification member requires a stable member_id")
        if not isinstance(specification, dict) or not specification:
            raise ValueError("every specification member requires a non-empty specification")

        effect_group = str(member.get("effect_group", "primary")).strip()
        if not effect_group:
            raise ValueError("effect_group must be non-empty")
        normalized: dict[str, Any] = {
            "member_id": member_id,
            "specification": specification,
            "effect_scale": member.get("effect_scale"),
            "effect_group": effect_group,
        }
        run_configuration: dict[str, Any]
        run_id = member.get("analysis_run_id")
        if run_id:
            run = self.session.get(AnalysisRun, str(run_id))
            if run is None:
                raise LookupError(f"analysis run not found for member {member_id}")
            if run.snapshot_id != population.snapshot_id:
                raise ValueError(
                    f"member {member_id} run snapshot does not match population snapshot"
                )
            consumed_binding = self._consumed_domain_state_binding(run)
            run_identity = _run_identity(
                run,
                consumed_state_binding=consumed_binding,
            )
            normalized.update(
                {
                    "status": "bound",
                    "analysis_run_id": run.id,
                    "run_identity": run_identity,
                    "run_identity_hash": run_identity["content_hash"],
                    **(
                        {"consumed_state_binding": consumed_binding}
                        if consumed_binding is not None
                        else {}
                    ),
                }
            )
            run_configuration = run.configuration
        else:
            requested = member.get("requested_run_identity")
            if member.get("status") != "unavailable":
                raise ValueError(
                    f"member {member_id} without an analysis run must be explicitly unavailable"
                )
            if not isinstance(requested, dict):
                raise ValueError(
                    f"unavailable member {member_id} requires a complete requested_run_identity"
                )
            required = {"snapshot_id", "run_type", "configuration"}
            if not required <= set(requested):
                raise ValueError(
                    f"unavailable member {member_id} requested_run_identity is incomplete"
                )
            if requested["snapshot_id"] != population.snapshot_id:
                raise ValueError(
                    f"member {member_id} requested snapshot does not match population snapshot"
                )
            requested_identity = {
                "snapshot_id": requested["snapshot_id"],
                "run_type": requested["run_type"],
                "configuration": requested["configuration"],
            }
            normalized.update(
                {
                    "status": "unavailable",
                    "reason": str(member.get("reason", "unspecified_unavailability")),
                    "requested_run_identity": requested_identity,
                    "requested_run_identity_hash": _canonical_hash(requested_identity),
                }
            )
            run_configuration = requested_identity["configuration"]

        control = member.get("negative_control")
        if control is not None:
            if not isinstance(control, dict):
                raise ValueError("negative_control must be an object")
            control_type = control.get("control_type")
            if control_type not in NEGATIVE_CONTROL_TYPES:
                raise ValueError(f"unsupported negative control type: {control_type}")
            claim = str(control.get("claim_under_test", "")).strip()
            if not claim:
                raise ValueError("negative controls require claim_under_test")
            application = self._negative_control_application(
                member_id,
                control_type=str(control_type),
                run_configuration=run_configuration,
                population=population,
            )
            normalized["negative_control"] = {
                **control,
                "claim_under_test": claim,
                "application": application,
                "source_constraints": {
                    "population_manifest_id": population.id,
                    "population_content_hash": population.content_hash,
                    "population_hash": population.population_hash,
                },
                "failure_semantics": (
                    "diagnostic_against_claimed_interpretation_not_proof_of_negation"
                ),
            }
        else:
            normalized["negative_control"] = None
        return normalized

    @staticmethod
    def _negative_control_application(
        member_id: str,
        *,
        control_type: str,
        run_configuration: dict[str, Any],
        population: PopulationManifest,
    ) -> dict[str, Any]:
        application = run_configuration.get("negative_control")
        if not isinstance(application, dict):
            raise ValueError(
                f"negative-control member {member_id} requires run configuration.negative_control"
            )
        if application.get("control_type") != control_type:
            raise ValueError(
                f"negative-control member {member_id} run configuration control_type does not "
                "match its declaration"
            )
        null_hypothesis = str(application.get("null_hypothesis", "")).strip()
        if not null_hypothesis:
            raise ValueError(
                f"negative-control member {member_id} requires an explicit null_hypothesis"
            )
        if application.get("source_population_hash") != population.population_hash:
            raise ValueError(
                f"negative-control member {member_id} must use the family population source "
                "constraints"
            )
        if control_type in BLOCK_PRESERVING_CONTROL_TYPES:
            block_keys = application.get("legal_block_keys")
            if not isinstance(block_keys, list) or not block_keys or not all(
                isinstance(key, str) and key.strip() for key in block_keys
            ):
                raise ValueError(
                    f"negative-control member {member_id} requires non-empty legal_block_keys"
                )
        return {
            key: value
            for key, value in application.items()
            if key != "source_population_hash"
        }

    def _normalize_results(
        self,
        family: SpecificationFamily,
        member_results: list[dict[str, Any]],
        *,
        allow_live_consumption_drift: bool = False,
    ) -> list[dict[str, Any]]:
        expected = {member["member_id"]: member for member in family.members}
        supplied_ids = [str(result.get("member_id", "")) for result in member_results]
        if len(supplied_ids) != len(set(supplied_ids)):
            raise ValueError("member results contain duplicate member_id values")
        if set(supplied_ids) != set(expected):
            raise ValueError(
                "evaluation must report every specification family member exactly once"
            )

        normalized: list[dict[str, Any]] = []
        for member in family.members:
            raw = next(
                result
                for result in member_results
                if result.get("member_id") == member["member_id"]
            )
            status = raw.get("status")
            if status not in {"available", "failed", "unavailable"}:
                raise ValueError("member result status must be available, failed, or unavailable")

            result: dict[str, Any] = {
                "member_id": member["member_id"],
                "status": status,
                "effect_value": raw.get("effect_value"),
                "reason": raw.get("reason"),
                "control_outcome": raw.get("control_outcome"),
            }
            run_id = member.get("analysis_run_id")
            if run_id is None:
                if status != "unavailable":
                    raise ValueError(
                        f"unbound member {member['member_id']} can only be reported unavailable"
                    )
                result["run_identity_verified"] = False
            else:
                run = self.session.get(AnalysisRun, run_id)
                if run is None:
                    raise LookupError(f"analysis run disappeared for member {member['member_id']}")
                frozen_binding = member.get("consumed_state_binding")
                current_binding = (
                    frozen_binding
                    if allow_live_consumption_drift
                    else self._consumed_domain_state_binding(run)
                )
                current_identity = _run_identity(
                    run,
                    consumed_state_binding=current_binding,
                )
                if current_identity["content_hash"] != member["run_identity_hash"]:
                    raise ValueError(
                        f"analysis run identity changed for member {member['member_id']}"
                    )
                if status == "available" and run.status != "completed":
                    raise ValueError(
                        f"available member {member['member_id']} requires a completed analysis run"
                    )
                result["analysis_run_id"] = run.id
                result["run_identity_hash"] = member["run_identity_hash"]
                result["run_identity_verified"] = True
                execution = ExecutionProvenanceService(self.session).producing_execution(run.id)
                result["execution_environment_hash"] = (
                    execution["environment"]["content_hash"] if execution is not None else None
                )

            effect = result["effect_value"]
            if effect is not None:
                if not isinstance(effect, (int, float)) or isinstance(effect, bool):
                    raise ValueError("effect_value must be numeric when supplied")
                if not math.isfinite(float(effect)):
                    raise ValueError("effect_value must be finite")
                result["effect_value"] = float(effect)
            if status == "available" and member.get("effect_scale") and effect is None:
                raise ValueError(
                    f"available member {member['member_id']} requires effect_value on its "
                    "declared scale"
                )
            if status != "available" and not result["reason"]:
                raise ValueError("failed and unavailable member results require a reason")
            if (
                member.get("negative_control") is not None
                and result["control_outcome"] not in {"passed", "failed", "unavailable"}
            ):
                raise ValueError(
                    "negative-control results require passed, failed, or unavailable "
                    "control_outcome"
                )
            normalized.append(result)
        return normalized

    def _summarize(
        self, family: SpecificationFamily, results: list[dict[str, Any]]
    ) -> dict[str, Any]:
        counts = {
            status: sum(result["status"] == status for result in results)
            for status in ("available", "failed", "unavailable")
        }
        members_by_id = {member["member_id"]: member for member in family.members}
        primary = [
            result
            for result in results
            if members_by_id[result["member_id"]].get("negative_control") is None
        ]
        primary_groups = sorted(
            {
                members_by_id[result["member_id"]].get("effect_group", "primary")
                for result in primary
            }
        )
        grouped_effects = {
            group: self._effect_group_summary(
                group,
                [
                    result
                    for result in primary
                    if members_by_id[result["member_id"]].get("effect_group", "primary") == group
                ],
                members_by_id,
            )
            for group in primary_groups
        }
        if len(grouped_effects) == 1:
            effect_summary = next(iter(grouped_effects.values()))
        else:
            effect_summary = {
                "status": "grouped",
                "groups": grouped_effects,
                "group_count": len(grouped_effects),
                "primary_member_denominator": len(primary),
                "reason": "effect_groups_are_reported_separately",
            }

        placebo_diagnostics = []
        for result in results:
            member = members_by_id[result["member_id"]]
            control = member.get("negative_control")
            if control is None or result["control_outcome"] != "failed":
                continue
            placebo_diagnostics.append(
                {
                    "member_id": result["member_id"],
                    "control_type": control["control_type"],
                    "claim_under_test": control["claim_under_test"],
                    "interpretation": (
                        "diagnostic_against_claimed_interpretation_not_proof_of_negation"
                    ),
                }
            )

        return {
            "family_member_denominator": len(family.members),
            "status_counts": counts,
            "effect_range_and_sign": effect_summary,
            "failed_member_ids": [
                result["member_id"] for result in results if result["status"] == "failed"
            ],
            "unavailable_member_ids": [
                result["member_id"]
                for result in results
                if result["status"] == "unavailable"
            ],
            "independent_replications_claimed": False,
            "winner_selected": False,
            "placebo_diagnostics": placebo_diagnostics,
        }

    @staticmethod
    def _effect_group_summary(
        group: str,
        results: list[dict[str, Any]],
        members_by_id: dict[str, dict[str, Any]],
    ) -> dict[str, Any]:
        effect_rows = [
            result
            for result in results
            if result["status"] == "available" and result["effect_value"] is not None
        ]
        effect_scales = {
            members_by_id[result["member_id"]].get("effect_scale") for result in effect_rows
        }
        if not effect_rows or len(effect_scales) != 1:
            return {
                "status": "unavailable",
                "effect_group": group,
                "reason": (
                    "no_available_comparable_effects"
                    if not effect_rows
                    else "mixed_effect_scales"
                ),
                "effect_denominator": len(effect_rows),
                "primary_member_denominator": len(results),
            }
        values = [float(result["effect_value"]) for result in effect_rows]
        positive = sum(value > 0 for value in values)
        negative = sum(value < 0 for value in values)
        zero = sum(value == 0 for value in values)
        if positive == len(values):
            sign = "positive"
        elif negative == len(values):
            sign = "negative"
        elif zero == len(values):
            sign = "zero"
        else:
            sign = "mixed"
        return {
            "status": "available",
            "effect_group": group,
            "effect_scale": next(iter(effect_scales)),
            "minimum": min(values),
            "maximum": max(values),
            "positive": positive,
            "negative": negative,
            "zero": zero,
            "sign_consistency": sign,
            "effect_denominator": len(values),
            "primary_member_denominator": len(results),
        }

    def _validate_frozen_derivation(
        self,
        source: SpecificationFamily,
        population: PopulationManifest,
        *,
        estimand: str,
        budget: int,
        dimensions: dict[str, Any],
        members: list[dict[str, Any]],
        selection_policy: dict[str, Any],
        dependence_policy: dict[str, Any],
        negative_control_policy: dict[str, Any],
    ) -> None:
        if source.manifest_role not in {DEVELOPMENT, CHALLENGE}:
            raise ValueError("frozen family source must be development or challenge")
        source_population = self._population(source.population_manifest_id)
        if (
            source_population.selector != population.selector
            or source_population.selector_version != population.selector_version
        ):
            raise ValueError(
                "frozen evaluation population must use the same selector contract as exploration"
            )
        if (
            estimand != source.estimand
            or budget != source.budget
            or dimensions != source.dimensions
        ):
            raise ValueError("frozen evaluation family changed its declared estimand or dimensions")
        if selection_policy != source.selection_policy:
            raise ValueError("frozen evaluation family changed its selection policy")
        if dependence_policy != source.dependence_policy:
            raise ValueError("frozen evaluation family changed its dependence policy")
        if negative_control_policy != source.negative_control_policy:
            raise ValueError("frozen evaluation family changed its negative-control policy")
        if [_declaration_signature(member) for member in members] != [
            _declaration_signature(member) for member in source.members
        ]:
            raise ValueError("frozen evaluation family changed its predeclared specification set")

    def _population(self, population_manifest_id: str) -> PopulationManifest:
        population = self.session.get(PopulationManifest, population_manifest_id)
        if population is None:
            raise LookupError("population manifest not found")
        return population

    def _family(self, family_id: str) -> SpecificationFamily:
        family = self.session.get(SpecificationFamily, family_id)
        if family is None:
            raise LookupError("specification family not found")
        return family

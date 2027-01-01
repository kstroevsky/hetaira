from __future__ import annotations

import hashlib
import json
import math
import re
import unicodedata
from collections import defaultdict
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any

import numpy as np
from sqlalchemy import and_, func, insert, select
from sqlalchemy.orm import Session

from .analysis_resources import AnalysisResourceService
from .analyzer import DeterministicAnalyzer
from .availability import KNOWN, retrospective_fit_scope, snapshot_availability, utc
from .feature_dependencies import FeatureDependencyRegistry, FeatureRequirement, FeatureResolution
from .linguistic_analysis import PRONOUNS, LinguisticAnalysisService
from .measurement_uncertainty import (
    domain_record_uncertainty_input,
    uncertainty_contract_payload,
)
from .models import (
    AnalysisRun,
    AnalysisTask,
    Annotation,
    ConceptCluster,
    ConceptClusterMembership,
    ConceptMention,
    Conversation,
    Corpus,
    CorpusSnapshot,
    EpistemicObservation,
    FeatureSetManifest,
    Message,
    MessageFeature,
    MessageRevision,
    PropositionCluster,
    PropositionClusterMembership,
    PropositionMention,
    SemanticIdentityCandidate,
    SemanticIdentityRelation,
    SemanticIdentityReview,
    SnapshotMessageRevision,
    Span,
    Utterance,
    new_id,
)
from .ontology import (
    MeasurementSourceIdentity,
    SemanticIdentityLevel,
    SemanticIdentityReference,
    SemanticRelationType,
)
from .payload_storage import ImmutablePayloadStorage
from .validity import provisional_validity_report

ANALYSIS_VERSION = "semantic-identity@0.4.0"
PROPOSITION_EXACT_KEY_VERSION = "proposition-exact-identity@0.2.0"
CONCEPT_EXACT_KEY_VERSION = "concept-exact-identity@0.1.0"
CANDIDATE_POLICY_VERSION = "semantic-neighborhood-candidates@0.2.0"
MAX_PRIOR_PROPOSITIONS = 50
MAX_CANDIDATES_PER_PROPOSITION = 5
MAX_PRIOR_CONCEPTS = 50
MAX_CANDIDATES_PER_CONCEPT = 5
STREAM_BATCH = 250
INSERT_BATCH = 1000

EXACT = SemanticIdentityLevel.EXACT_IDENTITY.value
REVIEWED = SemanticIdentityLevel.REVIEWED_SEMANTIC_IDENTITY.value
PROVISIONAL = SemanticIdentityLevel.PROVISIONAL_SEMANTIC_NEIGHBORHOOD.value

ALLOWED_RELATIONS = {item.value for item in SemanticRelationType}
IDENTITY_UNION_RELATIONS = {SemanticRelationType.SEMANTICALLY_EQUIVALENT.value}

WORD = re.compile(r"(?u)[\w-]+")
NUMBER = re.compile(r"(?<!\w)[+-]?(?:\d+(?:[.,]\d+)?|\d{1,3}(?:[ .]\d{3})+)(?!\w)")
TIME = re.compile(
    r"(?iu)(?:\b\d{1,2}[:.]\d{2}\b|\b\d{1,2}[./-]\d{1,2}(?:[./-]\d{2,4})?\b)"
)
ATTRIBUTION = re.compile(r"(?iu)\b(по словам|считает|утверждает|говорит|говорят|якобы)\b")
TEMPORAL_LEMMAS = {
    "сегодня",
    "завтра",
    "вчера",
    "позавчера",
    "послезавтра",
    "сейчас",
    "позже",
    "раньше",
    "утро",
    "день",
    "вечер",
    "неделя",
    "месяц",
    "год",
}
DEICTIC_DAY_OFFSETS: dict[str, int] = {
    "позавчера": -2,
    "позавчерашний": -2,
    "вчера": -1,
    "вчерашний": -1,
    "сегодня": 0,
    "сегодняшний": 0,
    "завтра": 1,
    "завтрашний": 1,
    "послезавтра": 2,
    "послезавтрашний": 2,
}
UNRESOLVABLE_DEICTIC_TOKENS = {
    "сейчас",
    "теперь",
    "позже",
    "попозже",
    "раньше",
    "пораньше",
    "потом",
    "скоро",
    "вскоре",
    "недавно",
    "давеча",
    "нынче",
    "ныне",
    "утром",
    "днём",
    "днем",
    "вечером",
    "ночью",
}
RELATIVE_TIME_MODIFIERS = {
    "прошлый",
    "прошлое",
    "следующий",
    "текущий",
    "будущий",
    "будущее",
    "минувший",
    "грядущий",
    "этот",
    "этом",
    "этого",
    "этим",
    "этой",
    "тот",
    "назад",
    "через",
}
RELATIVE_TIME_UNITS = {
    "неделя",
    "месяц",
    "год",
    "день",
    "утро",
    "вечер",
    "ночь",
    "квартал",
    "сезон",
}


def _canonical_hash(value: Any) -> str:
    return hashlib.sha256(
        json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    ).hexdigest()


@dataclass(frozen=True, slots=True)
class _PropositionRef:
    id: str
    normalized_text: str
    language: str
    proposition_type: str


@dataclass(frozen=True, slots=True)
class _AnnotationRef:
    id: str
    evidence: list[dict[str, Any]]
    provenance: dict[str, Any]
    run_id: str


@dataclass(frozen=True, slots=True)
class _SpanRef:
    start_codepoint: int
    end_codepoint: int


@dataclass(frozen=True, slots=True)
class _RevisionRef:
    id: str
    text: str
    language: str
    message_id: str


@dataclass(frozen=True, slots=True)
class _MessageRef:
    id: str
    conversation_id: str
    resolved_timestamp: datetime
    source_timezone_assumption: str | None
    source_local_timestamp: str
    resolution_confidence: float


def _chunks(values: Sequence[Any], size: int) -> Iterator[Sequence[Any]]:
    for start in range(0, len(values), size):
        yield values[start : start + size]


def _bulk_insert(session: Session, model: type[Any], rows: list[dict[str, Any]]) -> None:
    if not rows:
        return
    stamped = datetime.now(UTC)
    prepared: list[dict[str, Any]] = []
    for row in rows:
        item = dict(row)
        item.setdefault("id", new_id())
        item.setdefault("created_at", stamped)
        prepared.append(item)
    for chunk in _chunks(prepared, INSERT_BATCH):
        session.execute(insert(model), list(chunk))


def normalize_identity_text(text: str) -> str:
    normalized = unicodedata.normalize("NFKC", text).casefold()
    normalized = " ".join(normalized.split())
    return normalized.rstrip(".!?… ")


@dataclass(frozen=True, slots=True)
class ExactIdentityResult:
    status: str
    identity_key: str | None
    key_version: str
    structure: dict[str, Any]
    unavailable_reasons: tuple[str, ...]

    def payload(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "identity_level": EXACT if self.identity_key else None,
            "identity_key": self.identity_key,
            "key_version": self.key_version,
            "structure": self.structure,
            "unavailable_reasons": list(self.unavailable_reasons),
            "scientific_status": "provisional_until_independent_identity_validation",
        }


def build_exact_proposition_identity(
    *,
    text: str,
    language: str,
    predicate_arguments: list[dict[str, Any]] | None,
    resolved_referents: list[dict[str, Any]],
    attribution: dict[str, Any],
    negation: list[dict[str, Any]],
    modality: list[dict[str, Any]],
    temporal_qualifiers: list[dict[str, Any]],
    numeric_qualifiers: list[dict[str, Any]],
    unresolved_context: Iterable[str] = (),
) -> ExactIdentityResult:
    def canonical_items(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return sorted(
            items,
            key=lambda item: json.dumps(item, ensure_ascii=False, sort_keys=True),
        )

    reasons = list(dict.fromkeys(unresolved_context))
    if predicate_arguments is None:
        reasons.append("predicate_arguments_unresolved")
    structure = {
        "normalized_proposition": normalize_identity_text(text),
        "language": language,
        "predicate_arguments": (
            canonical_items(predicate_arguments) if predicate_arguments is not None else None
        ),
        "resolved_referents": canonical_items(resolved_referents),
        "attribution": attribution,
        "negation": canonical_items(negation),
        "modality": canonical_items(modality),
        "temporal_qualifiers": canonical_items(temporal_qualifiers),
        "numeric_qualifiers": canonical_items(numeric_qualifiers),
    }
    if reasons:
        return ExactIdentityResult(
            status="unavailable",
            identity_key=None,
            key_version=PROPOSITION_EXACT_KEY_VERSION,
            structure=structure,
            unavailable_reasons=tuple(dict.fromkeys(reasons)),
        )
    return ExactIdentityResult(
        status="available",
        identity_key=_canonical_hash(
            {"key_version": PROPOSITION_EXACT_KEY_VERSION, **structure}
        ),
        key_version=PROPOSITION_EXACT_KEY_VERSION,
        structure=structure,
        unavailable_reasons=(),
    )


class SemanticIdentityService:
    """Reversible concept/proposition identity with explicit evidence and review boundaries."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def create(
        self,
        corpus_id: str,
        *,
        snapshot_id: str | None = None,
        foundation_run_id: str | None = None,
        linguistic_run_id: str | None = None,
        feature_requirement: FeatureRequirement | None = None,
    ) -> AnalysisRun:
        corpus = self.session.get(Corpus, corpus_id)
        if corpus is None:
            raise LookupError("corpus not found")
        latest_snapshot = self._latest_snapshot(corpus_id)
        snapshot = (
            self._snapshot_for_corpus(corpus_id, snapshot_id)
            if snapshot_id is not None
            else latest_snapshot
        )
        resource_preflight = AnalysisResourceService(self.session).require_allowed(
            snapshot,
            "semantic-identity",
            window_size=MAX_PRIOR_PROPOSITIONS,
        )
        source_availability = snapshot_availability(self.session, snapshot.id)
        foundation = self._dependency_run(
            snapshot.id,
            "deterministic-foundation",
            foundation_run_id,
        )
        if foundation is None:
            if snapshot.id != latest_snapshot.id:
                raise ValueError(
                    "selected historical snapshot requires an explicit completed foundation run"
                )
            foundation = DeterministicAnalyzer(self.session).analyze(corpus_id)
        linguistic = self._dependency_run(
            snapshot.id,
            "linguistic-analysis",
            linguistic_run_id,
        )
        if linguistic is None:
            if snapshot.id != latest_snapshot.id:
                raise ValueError(
                    "selected historical snapshot requires an explicit completed linguistic run"
                )
            linguistic = LinguisticAnalysisService(self.session).create(
                corpus_id,
                include_local_parser=False,
            )
        propositions = self._propositions(foundation.id)
        required_revisions = sorted({item["revision"].id for item in propositions})
        encoder_resolution = (
            FeatureDependencyRegistry(self.session).resolve(
                snapshot.id,
                feature_requirement,
                required_revision_ids=required_revisions,
            )
            if feature_requirement is not None
            else None
        )
        encoder_dependency = self._encoder_dependency(feature_requirement, encoder_resolution)
        configuration = {
            "analysis_version": ANALYSIS_VERSION,
            "snapshot_manifest_hash": snapshot.manifest_hash,
            "foundation_run_id": foundation.id,
            "linguistic_run_id": linguistic.id,
            "proposition_exact_key_version": PROPOSITION_EXACT_KEY_VERSION,
            "concept_exact_key_version": CONCEPT_EXACT_KEY_VERSION,
            "candidate_policy": {
                "version": CANDIDATE_POLICY_VERSION,
                "prior_proposition_window": MAX_PRIOR_PROPOSITIONS,
                "maximum_candidates_per_proposition": MAX_CANDIDATES_PER_PROPOSITION,
                "prior_concept_window": MAX_PRIOR_CONCEPTS,
                "maximum_candidates_per_concept": MAX_CANDIDATES_PER_CONCEPT,
                "ranking": "mean_of_available_similarity_signals",
                "score_semantics": "operational_similarity_evidence_not_probability",
                "transitivity": "forbidden_for_provisional_similarity",
            },
            "encoder_dependency": encoder_dependency,
            "resource_preflight": resource_preflight,
        }
        fingerprint = _canonical_hash({"snapshot_id": snapshot.id, **configuration})
        matching_runs = [
            run
            for run in self.session.scalars(
                select(AnalysisRun)
                .where(
                    AnalysisRun.snapshot_id == snapshot.id,
                    AnalysisRun.run_type == "semantic-identity",
                )
                .order_by(
                    AnalysisRun.completed_at.desc().nulls_last(),
                    AnalysisRun.created_at.desc(),
                    AnalysisRun.id.desc(),
                )
            )
            if run.configuration.get("fingerprint") == fingerprint
        ]
        completed_existing = next(
            (run for run in matching_runs if run.status == "completed"),
            None,
        )
        if completed_existing is not None:
            return completed_existing
        running_existing = next(
            (run for run in matching_runs if run.status == "running"),
            None,
        )
        if running_existing is not None:
            raise ValueError(
                "semantic identity run is already in progress for this snapshot and configuration"
            )
        failed_attempts = sorted(
            [run for run in matching_runs if run.status == "failed"],
            key=lambda run: (utc(run.started_at or run.created_at), run.id),
        )
        computed_at = datetime.now(UTC)
        temporal_scope = self._temporal_scope(
            source_availability,
            encoder_resolution,
            computed_at=computed_at,
        )
        run = AnalysisRun(
            id=new_id(),
            snapshot_id=snapshot.id,
            run_type="semantic-identity",
            status="running",
            progress=0,
            configuration={
                **configuration,
                "fingerprint": fingerprint,
                "temporal_scope": temporal_scope,
                "attempt_number": len(failed_attempts) + 1,
                "recovered_from_failed_run_ids": [item.id for item in failed_attempts],
            },
            started_at=computed_at,
        )
        self.session.add(run)
        self.session.flush()
        for task_key in ("concept_mentions", "exact_identity_keys", "candidate_neighborhoods"):
            self.session.add(
                AnalysisTask(
                    id=new_id(),
                    run_id=run.id,
                    task_key=task_key,
                    status="pending",
                    progress=0,
                    idempotency_key=f"{run.id}:{task_key}",
                    checkpoint={},
                )
            )
        self.session.commit()
        try:
            evidence = self._linguistic_evidence(linguistic.id)
            concept_mentions = self._commit_concept_mentions(run, corpus, evidence)
            exact_keys = self._commit_exact_proposition_keys(run, propositions, evidence)
            self._commit_exact_proposition_clusters(run, exact_keys)
            self._commit_exact_concept_clusters(run, concept_mentions)
            vectors = self._encoder_vectors(snapshot.id, encoder_resolution)
            self._commit_candidate_neighborhoods(
                run,
                propositions,
                concept_mentions,
                evidence,
                vectors,
            )
            run = self._run(run.id)
            run.status = "completed"
            run.progress = 1
            run.completed_at = datetime.now(UTC)
            self.session.commit()
            return run
        except Exception as error:
            self.session.rollback()
            run = self.session.get(AnalysisRun, run.id)
            if run is not None:
                run.status = "failed"
                run.error = str(error)
                self.session.commit()
            raise

    def review_candidate(
        self,
        candidate_id: str,
        *,
        reviewer: str,
        decision: str,
        relation_type: str | None = None,
        evidence: list[dict[str, Any]] | None = None,
    ) -> SemanticIdentityReview:
        candidate = self.session.get(SemanticIdentityCandidate, candidate_id)
        if candidate is None:
            raise LookupError("semantic identity candidate not found")
        reviewer = reviewer.strip()
        if not reviewer:
            raise ValueError("reviewer is required")
        decision = decision.upper()
        if decision not in {"CONFIRMED", "REJECTED", "DISPUTED", "ABSTAIN"}:
            raise ValueError("unsupported semantic identity review decision")
        if relation_type is not None:
            relation_type = relation_type.upper()
            if relation_type not in ALLOWED_RELATIONS:
                raise ValueError("unsupported semantic identity relation type")
        if decision == "CONFIRMED" and relation_type is None:
            raise ValueError("confirmed semantic review requires a typed relation")
        if decision != "CONFIRMED" and relation_type is not None:
            raise ValueError("only confirmed semantic reviews can assign a typed relation")
        sequence = (
            self.session.scalar(
                select(func.max(SemanticIdentityReview.review_sequence)).where(
                    SemanticIdentityReview.candidate_id == candidate.id
                )
            )
            or 0
        ) + 1
        reviewed_at = datetime.now(UTC)
        review_payload = {
            "candidate_id": candidate.id,
            "review_sequence": sequence,
            "reviewer": reviewer,
            "decision": decision,
            "relation_type": relation_type,
            "evidence": evidence or [],
            "reviewed_at": reviewed_at.isoformat(),
        }
        review = SemanticIdentityReview(
            id=new_id(),
            candidate_id=candidate.id,
            review_sequence=sequence,
            reviewer=reviewer,
            decision=decision,
            relation_type=relation_type,
            evidence=evidence or [],
            reviewed_at=reviewed_at,
            content_hash=_canonical_hash(review_payload),
        )
        self.session.add(review)
        self.session.flush()
        if decision == "CONFIRMED" and relation_type is not None:
            self._commit_reviewed_relation(candidate, review, relation_type)
            if relation_type in IDENTITY_UNION_RELATIONS:
                self._apply_reviewed_equivalence(candidate, review)
        self.session.commit()
        return review

    def list_runs(self, corpus_id: str) -> list[dict[str, Any]]:
        corpus = self.session.get(Corpus, corpus_id)
        if corpus is None:
            raise LookupError("corpus not found")
        runs = list(
            self.session.scalars(
                select(AnalysisRun)
                .join(CorpusSnapshot, CorpusSnapshot.id == AnalysisRun.snapshot_id)
                .where(
                    CorpusSnapshot.corpus_id == corpus_id,
                    AnalysisRun.run_type == "semantic-identity",
                    AnalysisRun.status == "completed",
                )
                .order_by(
                    AnalysisRun.completed_at.desc().nulls_last(),
                    AnalysisRun.created_at.desc(),
                    AnalysisRun.id.desc(),
                )
            )
        )
        return [
            {
                "id": run.id,
                "snapshot_id": run.snapshot_id,
                "run_type": run.run_type,
                "status": run.status,
                "analysis_version": run.configuration.get("analysis_version"),
                "started_at": run.started_at,
                "completed_at": run.completed_at,
                "configuration": run.configuration,
            }
            for run in runs
        ]

    def _validate_run_review_id(
        self,
        run_id: str,
        review_id: str | None,
        *,
        expected_scope: str | None = None,
        allowed_member_ids: set[str] | None = None,
        require_contesting: bool = False,
    ) -> SemanticIdentityReview | None:
        if review_id is None:
            return None
        review = self.session.get(SemanticIdentityReview, review_id)
        if review is None:
            raise ValueError("semantic identity review not found")
        candidate = self.session.get(SemanticIdentityCandidate, review.candidate_id)
        if candidate is None or candidate.run_id != run_id:
            raise ValueError("review does not belong to this semantic identity run")
        if expected_scope is not None and (
            candidate.source_scope != expected_scope
            or candidate.target_scope != expected_scope
        ):
            raise ValueError(
                f"review candidate scope does not match expected {expected_scope}"
            )
        if allowed_member_ids is not None and not (
            {candidate.source_id, candidate.target_id} <= allowed_member_ids
        ):
            raise ValueError(
                "contesting_review_id candidate endpoints must belong to the cluster being split"
            )
        if require_contesting and review.decision not in {"REJECTED", "DISPUTED"}:
            raise ValueError(
                "contesting_review_id must reference a REJECTED or DISPUTED candidate review"
            )
        return review

    def split_proposition_cluster(
        self,
        corpus_id: str,
        cluster_id: str,
        *,
        reviewer: str,
        rationale: str,
        partitions: list[list[str]] | None = None,
        contesting_review_id: str | None = None,
    ) -> tuple[AnalysisRun, list[PropositionCluster]]:
        if self.session.get(Corpus, corpus_id) is None:
            raise LookupError("corpus not found")
        cluster = self.session.get(PropositionCluster, cluster_id)
        if cluster is None:
            raise LookupError("proposition cluster not found")
        run = self._run(cluster.run_id, expected_type="semantic-identity")
        self._snapshot_for_corpus(corpus_id, run.snapshot_id)
        if run.status != "completed":
            raise ValueError("cannot split a cluster in an incomplete semantic identity run")
        reviewer = reviewer.strip()
        rationale = rationale.strip()
        if not reviewer:
            raise ValueError("reviewer is required")
        if not rationale:
            raise ValueError("rationale is required")
        run_clusters = list(
            self.session.scalars(
                select(PropositionCluster).where(PropositionCluster.run_id == run.id)
            )
        )
        superseded_ids = {
            pid for item in run_clusters for pid in (item.predecessor_ids or [])
        }
        if cluster.id in superseded_ids:
            raise ValueError("proposition cluster has already been superseded")
        memberships = list(
            self.session.scalars(
                select(PropositionClusterMembership).where(
                    PropositionClusterMembership.cluster_id == cluster.id
                )
            )
        )
        by_member = {m.proposition_id: m for m in memberships}
        self._validate_run_review_id(
            run.id,
            contesting_review_id,
            expected_scope="PROPOSITION_MENTION",
            allowed_member_ids=set(by_member),
            require_contesting=True,
        )
        current_members = sorted(by_member)
        if len(current_members) < 2:
            raise ValueError("cannot split a singleton proposition cluster")
        resolved_partitions = (
            [[member_id] for member_id in current_members]
            if partitions is None
            else partitions
        )
        if len(resolved_partitions) < 2:
            raise ValueError("cluster split requires at least two partitions")
        seen: set[str] = set()
        normalized_partitions: list[list[str]] = []
        for group in resolved_partitions:
            if not group:
                raise ValueError("cluster split partitions must be non-empty")
            group_set = set(group)
            if len(group_set) != len(group):
                raise ValueError("cluster split partition contains duplicate members")
            if seen & group_set:
                raise ValueError("cluster split partitions must be disjoint")
            seen |= group_set
            normalized_partitions.append(sorted(group_set))
        if seen != set(current_members):
            raise ValueError(
                "cluster split partitions must cover the exact member set of the predecessor"
            )
        other_active_cluster_ids = [
            item.id
            for item in run_clusters
            if item.id != cluster.id and item.id not in superseded_ids
        ]
        other_active_exact_keys = (
            set(
                self.session.scalars(
                    select(PropositionClusterMembership.exact_identity_key).where(
                        PropositionClusterMembership.cluster_id.in_(other_active_cluster_ids),
                        PropositionClusterMembership.exact_identity_key.is_not(None),
                    )
                )
            )
            if other_active_cluster_ids
            else set()
        )
        key_partition_counts: dict[str, int] = defaultdict(int)
        for group in normalized_partitions:
            for key in {by_member[pid].exact_identity_key for pid in group} - {None}:
                key_partition_counts[str(key)] += 1

        recorded_at = datetime.now(UTC).isoformat()
        split_provenance = {
            "reviewer": reviewer,
            "rationale": rationale,
            "contesting_review_id": contesting_review_id,
            "predecessor_cluster_id": cluster.id,
            "recorded_at": recorded_at,
        }
        created: list[PropositionCluster] = []
        for group in normalized_partitions:
            exact_keys = {by_member[pid].exact_identity_key for pid in group}
            sole_key = next(iter(exact_keys)) if len(exact_keys) == 1 else None
            can_stay_exact = (
                sole_key is not None
                and key_partition_counts.get(str(sole_key), 0) == 1
                and str(sole_key) not in other_active_exact_keys
            )
            identity_level = EXACT if can_stay_exact else REVIEWED
            basis_map = {
                pid: (
                    EXACT if can_stay_exact else REVIEWED,
                    by_member[pid].exact_identity_key,
                    contesting_review_id or by_member[pid].review_id,
                )
                for pid in group
            }
            created.append(
                self.append_proposition_cluster_version(
                    run_id=run.id,
                    predecessor_ids=[cluster.id],
                    proposition_ids=group,
                    decision_type="SPLIT",
                    identity_level=identity_level,
                    review_id=contesting_review_id,
                    membership_basis=basis_map,
                    split_provenance=split_provenance,
                )
            )
        self.session.commit()
        return run, created

    def split_concept_cluster(
        self,
        corpus_id: str,
        cluster_id: str,
        *,
        reviewer: str,
        rationale: str,
        partitions: list[list[str]] | None = None,
        contesting_review_id: str | None = None,
    ) -> tuple[AnalysisRun, list[ConceptCluster]]:
        if self.session.get(Corpus, corpus_id) is None:
            raise LookupError("corpus not found")
        cluster = self.session.get(ConceptCluster, cluster_id)
        if cluster is None:
            raise LookupError("concept cluster not found")
        run = self._run(cluster.run_id, expected_type="semantic-identity")
        self._snapshot_for_corpus(corpus_id, run.snapshot_id)
        if run.status != "completed":
            raise ValueError("cannot split a cluster in an incomplete semantic identity run")
        reviewer = reviewer.strip()
        rationale = rationale.strip()
        if not reviewer:
            raise ValueError("reviewer is required")
        if not rationale:
            raise ValueError("rationale is required")
        run_clusters = list(
            self.session.scalars(
                select(ConceptCluster).where(ConceptCluster.run_id == run.id)
            )
        )
        superseded_ids = {
            pid for item in run_clusters for pid in (item.predecessor_ids or [])
        }
        if cluster.id in superseded_ids:
            raise ValueError("concept cluster has already been superseded")
        memberships = list(
            self.session.scalars(
                select(ConceptClusterMembership).where(
                    ConceptClusterMembership.cluster_id == cluster.id
                )
            )
        )
        by_member = {m.mention_id: m for m in memberships}
        self._validate_run_review_id(
            run.id,
            contesting_review_id,
            expected_scope="CONCEPT_MENTION",
            allowed_member_ids=set(by_member),
            require_contesting=True,
        )
        current_members = sorted(by_member)
        if len(current_members) < 2:
            raise ValueError("cannot split a singleton concept cluster")
        resolved_partitions = (
            [[member_id] for member_id in current_members]
            if partitions is None
            else partitions
        )
        if len(resolved_partitions) < 2:
            raise ValueError("cluster split requires at least two partitions")
        seen: set[str] = set()
        normalized_partitions: list[list[str]] = []
        for group in resolved_partitions:
            if not group:
                raise ValueError("cluster split partitions must be non-empty")
            group_set = set(group)
            if len(group_set) != len(group):
                raise ValueError("cluster split partition contains duplicate members")
            if seen & group_set:
                raise ValueError("cluster split partitions must be disjoint")
            seen |= group_set
            normalized_partitions.append(sorted(group_set))
        if seen != set(current_members):
            raise ValueError(
                "cluster split partitions must cover the exact member set of the predecessor"
            )
        other_active_cluster_ids = [
            item.id
            for item in run_clusters
            if item.id != cluster.id and item.id not in superseded_ids
        ]
        other_active_exact_keys = (
            set(
                self.session.scalars(
                    select(ConceptClusterMembership.exact_identity_key).where(
                        ConceptClusterMembership.cluster_id.in_(other_active_cluster_ids),
                        ConceptClusterMembership.exact_identity_key.is_not(None),
                    )
                )
            )
            if other_active_cluster_ids
            else set()
        )
        key_partition_counts: dict[str, int] = defaultdict(int)
        for group in normalized_partitions:
            for key in {by_member[mid].exact_identity_key for mid in group} - {None}:
                key_partition_counts[str(key)] += 1

        recorded_at = datetime.now(UTC).isoformat()
        split_provenance = {
            "reviewer": reviewer,
            "rationale": rationale,
            "contesting_review_id": contesting_review_id,
            "predecessor_cluster_id": cluster.id,
            "recorded_at": recorded_at,
        }
        created: list[ConceptCluster] = []
        for group in normalized_partitions:
            exact_keys = {by_member[mid].exact_identity_key for mid in group}
            sole_key = next(iter(exact_keys)) if len(exact_keys) == 1 else None
            can_stay_exact = (
                sole_key is not None
                and key_partition_counts.get(str(sole_key), 0) == 1
                and str(sole_key) not in other_active_exact_keys
            )
            identity_level = EXACT if can_stay_exact else REVIEWED
            basis_map = {
                mid: (
                    EXACT if can_stay_exact else REVIEWED,
                    by_member[mid].exact_identity_key,
                    contesting_review_id or by_member[mid].review_id,
                )
                for mid in group
            }
            created.append(
                self.append_concept_cluster_version(
                    run_id=run.id,
                    predecessor_ids=[cluster.id],
                    mention_ids=group,
                    decision_type="SPLIT",
                    identity_level=identity_level,
                    review_id=contesting_review_id,
                    membership_basis=basis_map,
                    split_provenance=split_provenance,
                )
            )
        self.session.commit()
        return run, created

    def append_proposition_cluster_version(
        self,
        *,
        run_id: str,
        predecessor_ids: list[str],
        proposition_ids: list[str],
        decision_type: str,
        identity_level: str,
        review_id: str | None = None,
        membership_basis: dict[str, tuple[str, str | None, str | None]] | None = None,
        split_provenance: dict[str, Any] | None = None,
    ) -> PropositionCluster:
        run = self._run(run_id, expected_type="semantic-identity")
        decision_type = decision_type.upper()
        if decision_type not in {"CREATE", "REVISE", "MERGE", "SPLIT"}:
            raise ValueError("unsupported proposition cluster decision type")
        if identity_level == PROVISIONAL:
            raise ValueError("provisional semantic neighborhoods cannot become accepted clusters")
        if identity_level not in {EXACT, REVIEWED}:
            raise ValueError("unsupported accepted proposition identity level")
        members = sorted(set(proposition_ids))
        if not members:
            raise ValueError("proposition cluster requires at least one member")
        foundation_run_id = run.configuration.get("foundation_run_id")
        if not isinstance(foundation_run_id, str) or not foundation_run_id:
            raise ValueError("semantic identity run has no pinned foundation run")
        valid_members = set(
            self.session.scalars(
                select(PropositionMention.id)
                .join(Annotation, Annotation.id == PropositionMention.annotation_id)
                .join(Utterance, Utterance.id == PropositionMention.utterance_id)
                .join(MessageRevision, MessageRevision.id == Utterance.revision_id)
                .join(
                    SnapshotMessageRevision,
                    SnapshotMessageRevision.revision_id == MessageRevision.id,
                )
                .where(
                    PropositionMention.id.in_(members),
                    Annotation.run_id == foundation_run_id,
                    SnapshotMessageRevision.snapshot_id == run.snapshot_id,
                    SnapshotMessageRevision.message_id == MessageRevision.message_id,
                )
            )
        )
        if valid_members != set(members):
            raise ValueError(
                "proposition cluster contains a member outside the pinned foundation or snapshot"
            )
        self._validate_run_review_id(
            run.id, review_id, expected_scope="PROPOSITION_MENTION"
        )
        for _pid, (_basis, _ek, member_review_id) in (membership_basis or {}).items():
            self._validate_run_review_id(
                run.id, member_review_id, expected_scope="PROPOSITION_MENTION"
            )
        predecessors = [self.session.get(PropositionCluster, item) for item in predecessor_ids]
        if any(item is None for item in predecessors):
            raise ValueError("proposition cluster predecessor not found")
        predecessor_rows = [item for item in predecessors if item is not None]
        if any(item.run_id != run.id for item in predecessor_rows):
            raise ValueError("proposition cluster predecessors must belong to the same run")
        if decision_type == "MERGE" and len(predecessor_rows) < 2:
            raise ValueError("MERGE requires at least two predecessor clusters")
        if decision_type == "SPLIT" and len(predecessor_rows) != 1:
            raise ValueError("SPLIT requires exactly one predecessor cluster")
        if decision_type == "REVISE" and len(predecessor_rows) != 1:
            raise ValueError("REVISE requires exactly one predecessor cluster")
        if decision_type == "CREATE" and predecessor_rows:
            raise ValueError("CREATE cannot have predecessor clusters")
        if decision_type == "REVISE":
            cluster_key = predecessor_rows[0].cluster_key
            version = (
                self.session.scalar(
                    select(func.max(PropositionCluster.version)).where(
                        PropositionCluster.cluster_key == cluster_key
                    )
                )
                or 0
            ) + 1
        else:
            cluster_key = _canonical_hash(
                {
                    "run_id": run.id,
                    "decision_type": decision_type,
                    "predecessor_ids": sorted(predecessor_ids),
                    "members": members,
                    "review_id": review_id,
                }
            )
            version = 1
        validation_evidence: dict[str, Any] = {
            "human_review_does_not_establish_scientific_validation": True,
            "required_independent_gates": [
                "endpoint_pair_evaluation",
                "cluster_level_evaluation",
            ],
        }
        if split_provenance is not None:
            validation_evidence["split_provenance"] = split_provenance
        payload = {
            "run_id": run.id,
            "cluster_key": cluster_key,
            "version": version,
            "predecessor_ids": sorted(predecessor_ids),
            "decision_type": decision_type,
            "identity_level": identity_level,
            "identity_key_version": PROPOSITION_EXACT_KEY_VERSION,
            "validation_status": "UNEVALUATED",
            "validation_evidence": validation_evidence,
            "members": members,
        }
        cluster = PropositionCluster(
            id=new_id(),
            run_id=run.id,
            cluster_key=cluster_key,
            version=version,
            predecessor_ids=sorted(predecessor_ids),
            decision_type=decision_type,
            identity_level=identity_level,
            identity_key_version=PROPOSITION_EXACT_KEY_VERSION,
            validation_status="UNEVALUATED",
            validation_evidence=payload["validation_evidence"],
            status="RECORDED",
            content_hash=_canonical_hash(payload),
        )
        self.session.add(cluster)
        self.session.flush()
        basis_map = membership_basis or {}
        for proposition_id in members:
            basis, exact_key, source_review_id = basis_map.get(
                proposition_id,
                (identity_level, None, review_id),
            )
            membership_payload = {
                "cluster_id": cluster.id,
                "proposition_id": proposition_id,
                "membership_basis": basis,
                "exact_identity_key": exact_key,
                "review_id": source_review_id,
            }
            self.session.add(
                PropositionClusterMembership(
                    id=new_id(),
                    cluster_id=cluster.id,
                    proposition_id=proposition_id,
                    membership_basis=basis,
                    exact_identity_key=exact_key,
                    review_id=source_review_id,
                    content_hash=_canonical_hash(membership_payload),
                )
            )
        self.session.flush()
        return cluster

    def append_concept_cluster_version(
        self,
        *,
        run_id: str,
        predecessor_ids: list[str],
        mention_ids: list[str],
        decision_type: str,
        identity_level: str,
        review_id: str | None = None,
        membership_basis: dict[str, tuple[str, str | None, str | None]] | None = None,
        split_provenance: dict[str, Any] | None = None,
    ) -> ConceptCluster:
        run = self._run(run_id, expected_type="semantic-identity")
        decision_type = decision_type.upper()
        if decision_type not in {"CREATE", "REVISE", "MERGE", "SPLIT"}:
            raise ValueError("unsupported concept cluster decision type")
        if identity_level == PROVISIONAL:
            raise ValueError("provisional semantic neighborhoods cannot become accepted clusters")
        if identity_level not in {EXACT, REVIEWED}:
            raise ValueError("unsupported accepted concept identity level")
        members = sorted(set(mention_ids))
        if not members:
            raise ValueError("concept cluster requires at least one member")
        valid_members = set(
            self.session.scalars(
                select(ConceptMention.id)
                .join(
                    SnapshotMessageRevision,
                    SnapshotMessageRevision.revision_id == ConceptMention.revision_id,
                )
                .where(
                    ConceptMention.id.in_(members),
                    ConceptMention.run_id == run.id,
                    ConceptMention.snapshot_id == run.snapshot_id,
                    SnapshotMessageRevision.snapshot_id == run.snapshot_id,
                    SnapshotMessageRevision.message_id == ConceptMention.message_id,
                )
            )
        )
        if valid_members != set(members):
            raise ValueError(
                "concept cluster contains a member outside the semantic identity run or snapshot"
            )
        self._validate_run_review_id(
            run.id, review_id, expected_scope="CONCEPT_MENTION"
        )
        for _mid, (_basis, _ek, member_review_id) in (membership_basis or {}).items():
            self._validate_run_review_id(
                run.id, member_review_id, expected_scope="CONCEPT_MENTION"
            )
        predecessors = [self.session.get(ConceptCluster, item) for item in predecessor_ids]
        if any(item is None for item in predecessors):
            raise ValueError("concept cluster predecessor not found")
        predecessor_rows = [item for item in predecessors if item is not None]
        if any(item.run_id != run.id for item in predecessor_rows):
            raise ValueError("concept cluster predecessors must belong to the same run")
        if decision_type == "MERGE" and len(predecessor_rows) < 2:
            raise ValueError("MERGE requires at least two predecessor clusters")
        if decision_type == "SPLIT" and len(predecessor_rows) != 1:
            raise ValueError("SPLIT requires exactly one predecessor cluster")
        if decision_type == "REVISE" and len(predecessor_rows) != 1:
            raise ValueError("REVISE requires exactly one predecessor cluster")
        if decision_type == "CREATE" and predecessor_rows:
            raise ValueError("CREATE cannot have predecessor clusters")
        if decision_type == "REVISE":
            cluster_key = predecessor_rows[0].cluster_key
            version = (
                self.session.scalar(
                    select(func.max(ConceptCluster.version)).where(
                        ConceptCluster.cluster_key == cluster_key
                    )
                )
                or 0
            ) + 1
        else:
            cluster_key = _canonical_hash(
                {
                    "scope": "CONCEPT",
                    "run_id": run.id,
                    "decision_type": decision_type,
                    "predecessor_ids": sorted(predecessor_ids),
                    "members": members,
                    "review_id": review_id,
                }
            )
            version = 1
        validation_evidence: dict[str, Any] = {
            "human_review_does_not_establish_scientific_validation": True,
            "required_independent_gates": [
                "endpoint_pair_evaluation",
                "cluster_level_evaluation",
            ],
        }
        if split_provenance is not None:
            validation_evidence["split_provenance"] = split_provenance
        payload = {
            "run_id": run.id,
            "cluster_key": cluster_key,
            "version": version,
            "predecessor_ids": sorted(predecessor_ids),
            "decision_type": decision_type,
            "identity_level": identity_level,
            "identity_key_version": CONCEPT_EXACT_KEY_VERSION,
            "validation_status": "UNEVALUATED",
            "validation_evidence": validation_evidence,
            "members": members,
        }
        cluster = ConceptCluster(
            id=new_id(),
            run_id=run.id,
            cluster_key=cluster_key,
            version=version,
            predecessor_ids=sorted(predecessor_ids),
            decision_type=decision_type,
            identity_level=identity_level,
            identity_key_version=CONCEPT_EXACT_KEY_VERSION,
            validation_status="UNEVALUATED",
            validation_evidence=payload["validation_evidence"],
            status="RECORDED",
            content_hash=_canonical_hash(payload),
        )
        self.session.add(cluster)
        self.session.flush()
        basis_map = membership_basis or {}
        for mention_id in members:
            basis, exact_key, source_review_id = basis_map.get(
                mention_id,
                (identity_level, None, review_id),
            )
            membership_payload = {
                "cluster_id": cluster.id,
                "mention_id": mention_id,
                "membership_basis": basis,
                "exact_identity_key": exact_key,
                "review_id": source_review_id,
            }
            self.session.add(
                ConceptClusterMembership(
                    id=new_id(),
                    cluster_id=cluster.id,
                    mention_id=mention_id,
                    membership_basis=basis,
                    exact_identity_key=exact_key,
                    review_id=source_review_id,
                    content_hash=_canonical_hash(membership_payload),
                )
            )
        self.session.flush()
        return cluster

    def payload(self, corpus_id: str, *, run_id: str | None = None) -> dict[str, Any]:
        if run_id is not None:
            run = self._run(run_id, expected_type="semantic-identity")
            snapshot = self._snapshot_for_corpus(corpus_id, run.snapshot_id)
        else:
            snapshot = self._latest_snapshot(corpus_id)
            run = self._latest_run(snapshot.id, "semantic-identity")
        if run is None:
            raise LookupError("semantic identity run not found")
        proposition_rows = self._propositions(run.configuration["foundation_run_id"])
        key_annotations = list(
            self.session.scalars(
                select(Annotation).where(
                    Annotation.run_id == run.id,
                    Annotation.kind == "proposition_identity_key",
                )
            )
        )
        keys = {item.object_id: item.value for item in key_annotations}
        candidates = list(
            self.session.scalars(
                select(SemanticIdentityCandidate)
                .where(SemanticIdentityCandidate.run_id == run.id)
                .order_by(SemanticIdentityCandidate.created_at, SemanticIdentityCandidate.id)
            )
        )
        reviews = list(
            self.session.scalars(
                select(SemanticIdentityReview)
                .join(
                    SemanticIdentityCandidate,
                    SemanticIdentityCandidate.id == SemanticIdentityReview.candidate_id,
                )
                .where(SemanticIdentityCandidate.run_id == run.id)
                .order_by(
                    SemanticIdentityReview.candidate_id,
                    SemanticIdentityReview.review_sequence,
                )
            )
        )
        reviews_by_candidate: dict[str, list[SemanticIdentityReview]] = defaultdict(list)
        for review in reviews:
            reviews_by_candidate[review.candidate_id].append(review)
        reviews_by_id = {review.id: review for review in reviews}
        clusters = list(
            self.session.scalars(
                select(PropositionCluster)
                .where(PropositionCluster.run_id == run.id)
                .order_by(PropositionCluster.created_at, PropositionCluster.id)
            )
        )
        cluster_memberships = list(
            self.session.scalars(
                select(PropositionClusterMembership)
                .join(
                    PropositionCluster,
                    PropositionCluster.id == PropositionClusterMembership.cluster_id,
                )
                .where(PropositionCluster.run_id == run.id)
            )
        )
        members_by_cluster: dict[str, list[PropositionClusterMembership]] = defaultdict(list)
        for membership in cluster_memberships:
            members_by_cluster[membership.cluster_id].append(membership)
        latest_cluster_by_member = self._latest_cluster_by_member(clusters, members_by_cluster)
        cluster_availability_by_id = {
            cluster.id: self._cluster_availability(
                cluster,
                members_by_cluster[cluster.id],
                run,
                reviews_by_id,
            )
            for cluster in clusters
        }
        concepts = list(
            self.session.scalars(
                select(ConceptMention)
                .where(ConceptMention.run_id == run.id)
                .order_by(ConceptMention.created_at, ConceptMention.id)
            )
        )
        concept_clusters = list(
            self.session.scalars(
                select(ConceptCluster)
                .where(ConceptCluster.run_id == run.id)
                .order_by(ConceptCluster.created_at, ConceptCluster.id)
            )
        )
        concept_memberships = list(
            self.session.scalars(
                select(ConceptClusterMembership)
                .join(ConceptCluster, ConceptCluster.id == ConceptClusterMembership.cluster_id)
                .where(ConceptCluster.run_id == run.id)
            )
        )
        concept_members_by_cluster: dict[str, list[ConceptClusterMembership]] = defaultdict(list)
        for membership in concept_memberships:
            concept_members_by_cluster[membership.cluster_id].append(membership)
        latest_concept_cluster_by_member = self._latest_concept_cluster_by_member(
            concept_clusters,
            concept_members_by_cluster,
        )
        concept_cluster_availability_by_id = {
            cluster.id: self._cluster_availability(
                cluster,
                concept_members_by_cluster[cluster.id],
                run,
                reviews_by_id,
            )
            for cluster in concept_clusters
        }
        current_temporal_scope = self._current_temporal_scope(
            run,
            reviews,
            [
                *cluster_availability_by_id.values(),
                *concept_cluster_availability_by_id.values(),
            ],
        )
        relations = list(
            self.session.scalars(
                select(SemanticIdentityRelation)
                .where(SemanticIdentityRelation.run_id == run.id)
                .order_by(SemanticIdentityRelation.created_at, SemanticIdentityRelation.id)
            )
        )
        superseded_prop_cluster_ids = {
            predecessor_id
            for cluster in clusters
            for predecessor_id in (cluster.predecessor_ids or [])
        }
        superseded_concept_cluster_ids = {
            predecessor_id
            for cluster in concept_clusters
            for predecessor_id in (cluster.predecessor_ids or [])
        }
        return {
            "run": {
                "id": run.id,
                "snapshot_id": run.snapshot_id,
                "run_type": run.run_type,
                "status": run.status,
                "progress": run.progress,
                "configuration": run.configuration,
                "started_at": run.started_at,
                "completed_at": run.completed_at,
                "error": run.error,
            },
            "validity_report": provisional_validity_report(
                run_id=run.id,
                execution_status=run.status,
                sample_size=len(proposition_rows),
                unavailable_reasons=[
                    "semantic_identity_is_provisional_until_independent_endpoint_pair_and_cluster_evaluation"
                ],
            ),
            "temporal_scope": current_temporal_scope,
            "identity_contract": {
                "levels": [EXACT, REVIEWED, PROVISIONAL],
                "accepted_grouping_levels": [EXACT, REVIEWED],
                "provisional_neighborhoods_are_clusters": False,
                "similarity_is_transitive": False,
                "identity_union_relations": sorted(IDENTITY_UNION_RELATIONS),
                "non_union_relations": sorted(ALLOWED_RELATIONS - IDENTITY_UNION_RELATIONS),
                "human_confirmation_is_scientific_validation": False,
                "review_conflict_policy": (
                    "competing_judgments_require_explicit_cluster_retraction_or_split"
                ),
                "automatic_global_split_on_pair_rejection": False,
            },
            "proposition_mentions": [
                self._proposition_payload(
                    item,
                    keys.get(item["proposition"].id),
                    latest_cluster_by_member.get(item["proposition"].id),
                    cluster_availability_by_id,
                )
                for item in proposition_rows
            ],
            "concept_mentions": [
                self._concept_payload(
                    item,
                    latest_concept_cluster_by_member.get(item.id),
                    concept_cluster_availability_by_id,
                )
                for item in concepts
            ],
            "candidate_pairs": [
                self._candidate_payload(candidate, reviews_by_candidate.get(candidate.id, []))
                for candidate in candidates
            ],
            "proposition_clusters": [
                self._proposition_cluster_payload(
                    cluster,
                    members_by_cluster[cluster.id],
                    run,
                    reviews_by_id,
                    is_active=cluster.id not in superseded_prop_cluster_ids,
                    candidates=candidates,
                    reviews_by_candidate=reviews_by_candidate,
                )
                for cluster in clusters
            ],
            "concept_clusters": [
                self._concept_cluster_payload(
                    cluster,
                    concept_members_by_cluster[cluster.id],
                    run,
                    reviews_by_id,
                    is_active=cluster.id not in superseded_concept_cluster_ids,
                    candidates=candidates,
                    reviews_by_candidate=reviews_by_candidate,
                )
                for cluster in concept_clusters
            ],
            "relations": [
                self._relation_payload(relation, run, reviews_by_id)
                for relation in relations
            ],
            "chronological_mentions": sorted(
                [
                    self._proposition_payload(
                        item,
                        keys.get(item["proposition"].id),
                        latest_cluster_by_member.get(item["proposition"].id),
                        cluster_availability_by_id,
                    )
                    for item in proposition_rows
                ],
                key=lambda item: (item["occurred_at"], item["message_id"], item["start_codepoint"]),
            ),
            "chronological_concept_mentions": sorted(
                [
                    self._concept_payload(
                        item,
                        latest_concept_cluster_by_member.get(item.id),
                        concept_cluster_availability_by_id,
                    )
                    for item in concepts
                ],
                key=lambda item: (
                    item["occurred_at"],
                    item["message_id"],
                    item["start_codepoint"],
                ),
            ),
            "guardrails": [
                "candidate similarity is ranking evidence, not a calibrated probability",
                "nearest-neighbor chains never merge accepted identity clusters",
                "REFINES/SPECIALIZES/REVISES/CONTRADICTS/RELATED never union identity",
                (
                    "human-confirmed equivalence remains scientifically provisional until "
                    "independent validation"
                ),
            ],
        }

    def _commit_concept_mentions(
        self,
        run: AnalysisRun,
        corpus: Corpus,
        evidence: dict[str, dict[str, Any]],
    ) -> list[ConceptMention]:
        task = self._tasks(run.id)["concept_mentions"]
        task.status = "running"
        created: list[ConceptMention] = []
        seen: set[tuple[str, int, int, str]] = set()
        revision_ids = list(evidence)
        revisions: dict[str, _RevisionRef] = {}
        messages: dict[str, _MessageRef] = {}
        for chunk in _chunks(revision_ids, INSERT_BATCH):
            for (
                revision_id,
                revision_text,
                revision_language,
                message_id,
                conversation_id,
                resolved_timestamp,
                source_timezone_assumption,
                source_local_timestamp,
                resolution_confidence,
            ) in self.session.execute(
                select(
                    MessageRevision.id,
                    MessageRevision.text,
                    MessageRevision.language,
                    Message.id,
                    Message.conversation_id,
                    Message.resolved_timestamp,
                    Message.source_timezone_assumption,
                    Message.source_local_timestamp,
                    Message.resolution_confidence,
                )
                .join(Message, Message.id == MessageRevision.message_id)
                .join(Conversation, Conversation.id == Message.conversation_id)
                .join(
                    SnapshotMessageRevision,
                    and_(
                        SnapshotMessageRevision.revision_id == MessageRevision.id,
                        SnapshotMessageRevision.message_id == Message.id,
                        SnapshotMessageRevision.snapshot_id == run.snapshot_id,
                    ),
                )
                .where(
                    MessageRevision.id.in_(list(chunk)),
                    Conversation.corpus_id == corpus.id,
                )
            ):
                revisions[revision_id] = _RevisionRef(
                    id=revision_id,
                    text=revision_text,
                    language=revision_language,
                    message_id=message_id,
                )
                messages[message_id] = _MessageRef(
                    id=message_id,
                    conversation_id=conversation_id,
                    resolved_timestamp=resolved_timestamp,
                    source_timezone_assumption=source_timezone_assumption,
                    source_local_timestamp=source_local_timestamp,
                    resolution_confidence=resolution_confidence,
                )
        for revision_id, item in evidence.items():
            revision = revisions.get(revision_id)
            if revision is None:
                continue
            message = messages.get(revision.message_id)
            if message is None:
                continue
            features = item.get("features") or {}
            for noun_phrase in features.get("noun_phrases", []):
                start = int(noun_phrase["start_codepoint"])
                end = int(noun_phrase["end_codepoint"])
                key = (revision.id, start, end, "NOUN_PHRASE")
                if key in seen:
                    continue
                seen.add(key)
                created.append(
                    self._concept_mention(
                        run,
                        corpus,
                        message,
                        revision,
                        start,
                        end,
                        mention_kind="NOUN_PHRASE",
                        producer="linguistic-noun-phrase-baseline",
                        source_annotation_id=item.get("features_annotation_id"),
                        evidence=[{"token_ids": noun_phrase.get("token_ids", [])}],
                    )
                )
            for annotation, mention in item.get("entity_mentions", []):
                start = int(mention["start_codepoint"])
                end = int(mention["end_codepoint"])
                key = (revision.id, start, end, "ENTITY")
                if key in seen:
                    continue
                seen.add(key)
                mention_evidence = {
                    "entity_type": mention.get("entity_type"),
                    "participant_id": mention.get("participant_id"),
                    "source_mention_id": mention.get("mention_id"),
                    "resolution_status": (
                        "RESOLVED" if mention.get("participant_id") else "UNRESOLVED"
                    ),
                }
                created.append(
                    self._concept_mention(
                        run,
                        corpus,
                        message,
                        revision,
                        start,
                        end,
                        mention_kind="ENTITY",
                        producer=annotation.provenance.get("model", "linguistic-entity-baseline"),
                        source_annotation_id=annotation.id,
                        evidence=[mention_evidence],
                    )
                )
        persisted_ids = {
            mention_id
            for mention_id in self.session.scalars(
                select(ConceptMention.id).where(ConceptMention.run_id == run.id)
            )
        }
        _bulk_insert(
            self.session,
            ConceptMention,
            [
                {
                    "id": mention.id,
                    "snapshot_id": mention.snapshot_id,
                    "run_id": mention.run_id,
                    "source_annotation_id": mention.source_annotation_id,
                    "message_id": mention.message_id,
                    "revision_id": mention.revision_id,
                    "start_codepoint": mention.start_codepoint,
                    "end_codepoint": mention.end_codepoint,
                    "exact_text": mention.exact_text,
                    "exact_text_hash": mention.exact_text_hash,
                    "normalized_text": mention.normalized_text,
                    "mention_kind": mention.mention_kind,
                    "language": mention.language,
                    "producer": mention.producer,
                    "evidence": mention.evidence,
                    "content_hash": mention.content_hash,
                }
                for mention in created
                if mention.id not in persisted_ids
            ],
        )
        task.status = "completed"
        task.progress = 1
        task.checkpoint = {"concept_mentions": len(created)}
        self.session.commit()
        return created

    def _concept_mention(
        self,
        run: AnalysisRun,
        corpus: Corpus,
        message: Message | _MessageRef,
        revision: MessageRevision | _RevisionRef,
        start: int,
        end: int,
        *,
        mention_kind: str,
        producer: str,
        source_annotation_id: str | None,
        evidence: list[dict[str, Any]],
    ) -> ConceptMention:
        if not 0 <= start < end <= len(revision.text):
            raise ValueError("concept mention offsets are outside the source revision")
        exact_text = revision.text[start:end]
        payload = {
            "snapshot_id": run.snapshot_id,
            "run_id": run.id,
            "message_id": message.id,
            "revision_id": revision.id,
            "start_codepoint": start,
            "end_codepoint": end,
            "exact_text_hash": hashlib.sha256(exact_text.encode()).hexdigest(),
            "normalized_text": normalize_identity_text(exact_text),
            "mention_kind": mention_kind,
            "language": revision.language or corpus.language,
            "producer": producer,
            "source_annotation_id": source_annotation_id,
            "evidence": evidence,
        }
        existing = self.session.scalar(
            select(ConceptMention).where(ConceptMention.content_hash == _canonical_hash(payload))
        )
        if existing is not None:
            return existing
        mention = ConceptMention(
            id=new_id(),
            snapshot_id=run.snapshot_id,
            run_id=run.id,
            source_annotation_id=source_annotation_id,
            message_id=message.id,
            revision_id=revision.id,
            start_codepoint=start,
            end_codepoint=end,
            exact_text=exact_text,
            exact_text_hash=payload["exact_text_hash"],
            normalized_text=payload["normalized_text"],
            mention_kind=mention_kind,
            language=payload["language"],
            producer=producer,
            evidence=evidence,
            content_hash=_canonical_hash(payload),
        )
        return mention

    def _commit_exact_proposition_keys(
        self,
        run: AnalysisRun,
        propositions: list[dict[str, Any]],
        evidence: dict[str, dict[str, Any]],
    ) -> dict[str, ExactIdentityResult]:
        task = self._tasks(run.id)["exact_identity_keys"]
        task.status = "running"
        results: dict[str, ExactIdentityResult] = {}
        annotation_rows: list[dict[str, Any]] = []
        for index, item in enumerate(propositions, start=1):
            result = self._exact_proposition_identity(item, evidence.get(item["revision"].id, {}))
            proposition = item["proposition"]
            results[proposition.id] = result
            annotation_rows.append(
                {
                    "id": new_id(),
                    "snapshot_id": run.snapshot_id,
                    "run_id": run.id,
                    "object_type": "proposition",
                    "object_id": proposition.id,
                    "kind": "proposition_identity_key",
                    "value": result.payload(),
                    "evidence": item["annotation"].evidence,
                    "status": "provisional",
                    "raw_confidence": None,
                    "calibrated_confidence": None,
                    "alternatives": [],
                    "provenance": {
                        "analysis_version": ANALYSIS_VERSION,
                        "producer": PROPOSITION_EXACT_KEY_VERSION,
                        "analysis_run_id": run.id,
                        "created_at": datetime.now(UTC).isoformat(),
                    },
                }
            )
            task.progress = index / len(propositions) if propositions else 1
            if len(annotation_rows) >= INSERT_BATCH:
                _bulk_insert(self.session, Annotation, annotation_rows)
                annotation_rows = []
        _bulk_insert(self.session, Annotation, annotation_rows)
        task.status = "completed"
        task.progress = 1
        task.checkpoint = {
            "available": sum(result.identity_key is not None for result in results.values()),
            "unavailable": sum(result.identity_key is None for result in results.values()),
        }
        self.session.commit()
        return results

    def _exact_proposition_identity(
        self,
        item: dict[str, Any],
        evidence: dict[str, Any],
    ) -> ExactIdentityResult:
        proposition: PropositionMention = item["proposition"]
        span: Span = item["span"]
        text = item["revision"].text[span.start_codepoint : span.end_codepoint]
        features = evidence.get("features") or {}
        parser = evidence.get("parser")
        tokens = [
            token
            for token in features.get("tokens", [])
            if span.start_codepoint <= int(token["start_codepoint"])
            and int(token["end_codepoint"]) <= span.end_codepoint
        ]
        token_ids = {token.get("id") for token in tokens}
        token_by_id = {token.get("id"): token for token in features.get("tokens", [])}
        has_predicate = any(token.get("upos") == "VERB" for token in tokens)
        predicate_arguments: list[dict[str, Any]] | None = []
        unresolved: list[str] = []
        if has_predicate:
            if not parser:
                predicate_arguments = None
            else:
                parser_tokens = {token.get("id"): token for token in parser.get("tokens", [])}
                parser_ids_in_span = {
                    token_id
                    for token_id, token in parser_tokens.items()
                    if span.start_codepoint <= int(token.get("start_codepoint", -1))
                    and int(token.get("end_codepoint", len(item["revision"].text) + 1))
                    <= span.end_codepoint
                }
                frames = [
                    frame
                    for frame in parser.get("semantic_roles", [])
                    if frame.get("predicate_token_id") in parser_ids_in_span
                ]
                if not frames:
                    predicate_arguments = None
                else:
                    predicate_arguments = [
                        {
                            "predicate": self._parser_token_signature(
                                parser_tokens.get(frame.get("predicate_token_id"))
                            ),
                            "arguments": sorted(
                                [
                                    {
                                        "role": argument.get("role"),
                                        "token": self._parser_token_signature(
                                            parser_tokens.get(argument.get("token_id"))
                                        ),
                                    }
                                    for argument in frame.get("arguments", [])
                                ],
                                key=lambda value: (
                                    str(value.get("role")),
                                    json.dumps(
                                        value.get("token"),
                                        ensure_ascii=False,
                                        sort_keys=True,
                                    ),
                                ),
                            ),
                        }
                        for frame in frames
                    ]
        entity_mentions = [
            mention
            for _annotation, mention in evidence.get("entity_mentions", [])
            if span.start_codepoint <= int(mention["start_codepoint"])
            and int(mention["end_codepoint"]) <= span.end_codepoint
        ]
        coreference = {
            annotation.value.get("mention_id"): annotation
            for annotation in evidence.get("coreference", [])
        }
        resolved_referents: list[dict[str, Any]] = []
        for mention in entity_mentions:
            participant_id = mention.get("participant_id")
            if participant_id:
                resolved_referents.append(
                    {
                        "mention_id": mention.get("mention_id"),
                        "referent_type": "participant",
                        "referent_id": participant_id,
                    }
                )
                continue
            mention_id = mention.get("mention_id")
            reference = coreference.get(mention_id)
            accepted = reference.value.get("accepted_target") if reference is not None else None
            if accepted:
                resolved_referents.append(
                    {
                        "mention_id": mention_id,
                        "referent_type": accepted.get("target_type", "mention"),
                        "referent_id": (
                            accepted.get("target_id") or accepted.get("target_mention_id")
                        ),
                    }
                )
            elif mention.get("entity_type") in {
                "PERSON",
                "ORGANIZATION",
                "LOCATION",
                "PRODUCT",
                "PRONOUN",
            }:
                unresolved.append("unresolved_referent")
        if any(token.get("lemma") in PRONOUNS for token in tokens) and not entity_mentions:
            unresolved.append("unresolved_referent")
        epistemic = self.session.scalar(
            select(EpistemicObservation).where(
                EpistemicObservation.proposition_id == proposition.id
            )
        )
        attributed_source = epistemic.attributed_source_id if epistemic is not None else None
        if ATTRIBUTION.search(text) and not attributed_source:
            unresolved.append("attribution_unresolved")
        attribution = {
            "status": "resolved" if attributed_source else "none_observed",
            "source_id": attributed_source,
        }
        negation = []
        for scope in features.get("negation_scopes", []):
            if scope.get("marker_token_id") not in token_ids:
                continue
            negation.append(
                {
                    "marker": self._token_signature(token_by_id.get(scope.get("marker_token_id"))),
                    "governed": self._token_signature(
                        token_by_id.get(scope.get("governed_token_id"))
                    ),
                    "scope_status": scope.get("status"),
                }
            )
        modality = [
            {
                "token": self._token_signature(token_by_id.get(modal.get("token_id"))),
                "lemma": modal.get("lemma"),
            }
            for modal in features.get("modals", [])
            if modal.get("token_id") in token_ids
        ]
        message: _MessageRef = item["message"]
        local_date, date_resolution_status = self._resolve_message_local_date(message)
        span_lemmas = {str(token.get("lemma") or "").casefold() for token in tokens}
        span_surfaces = {str(token.get("text") or "").casefold() for token in tokens}
        has_relative_modifier = bool(
            (span_lemmas | span_surfaces) & RELATIVE_TIME_MODIFIERS
        )
        temporal: list[dict[str, Any]] = []
        for token in tokens:
            lemma = str(token.get("lemma") or "").casefold()
            text_val = str(token.get("text") or "")
            surface = text_val.casefold()
            day_offset_key = (
                lemma
                if lemma in DEICTIC_DAY_OFFSETS
                else (surface if surface in DEICTIC_DAY_OFFSETS else None)
            )
            is_unresolvable_deictic = (
                lemma in UNRESOLVABLE_DEICTIC_TOKENS
                or surface in UNRESOLVABLE_DEICTIC_TOKENS
            )
            is_relative_unit = has_relative_modifier and (
                lemma in RELATIVE_TIME_UNITS or surface in RELATIVE_TIME_UNITS
            )
            if (
                day_offset_key is None
                and not is_unresolvable_deictic
                and not is_relative_unit
                and lemma not in TEMPORAL_LEMMAS
                and not TIME.fullmatch(text_val)
            ):
                continue
            sig = self._token_signature(token)
            if sig is None:
                continue
            if day_offset_key is not None:
                if local_date is not None:
                    sig["resolved_reference_date"] = (
                        local_date + timedelta(days=DEICTIC_DAY_OFFSETS[day_offset_key])
                    ).isoformat()
                    sig["deictic_resolution_status"] = date_resolution_status
                else:
                    sig["resolved_reference_date"] = None
                    sig["deictic_resolution_status"] = "unresolved_unknown_timezone"
                    unresolved.append("unresolved_deictic_time_unknown_timezone")
            elif is_unresolvable_deictic or is_relative_unit:
                sig["resolved_reference_date"] = None
                sig["deictic_resolution_status"] = "unresolved_relative_time"
                unresolved.append("unresolved_deictic_time")
            temporal.append(sig)
        if parser:
            temporal.extend(
                {
                    "text": entity.get("text"),
                    "entity_type": entity.get("entity_type"),
                }
                for entity in parser.get("entities", [])
                if entity.get("entity_type") in {"DATE", "TIME"}
                and span.start_codepoint <= int(entity.get("start_codepoint", -1))
                and int(entity.get("end_codepoint", len(item["revision"].text) + 1))
                <= span.end_codepoint
            )
        numeric = [
            self._token_signature(token) for token in tokens if token.get("upos") == "NUM"
        ]
        represented_numeric = {str(item.get("text")) for item in numeric}
        for match in NUMBER.finditer(text):
            if match.group() not in represented_numeric:
                numeric.append({"text": match.group()})
        return build_exact_proposition_identity(
            text=proposition.normalized_text,
            language=proposition.language,
            predicate_arguments=predicate_arguments,
            resolved_referents=resolved_referents,
            attribution=attribution,
            negation=negation,
            modality=modality,
            temporal_qualifiers=temporal,
            numeric_qualifiers=numeric,
            unresolved_context=unresolved,
        )

    def _commit_exact_proposition_clusters(
        self,
        run: AnalysisRun,
        exact_keys: dict[str, ExactIdentityResult],
    ) -> None:
        groups: dict[str, list[str]] = defaultdict(list)
        for proposition_id, result in exact_keys.items():
            if result.identity_key is not None:
                groups[result.identity_key].append(proposition_id)
        for identity_key, proposition_ids in sorted(groups.items()):
            self.append_proposition_cluster_version(
                run_id=run.id,
                predecessor_ids=[],
                proposition_ids=proposition_ids,
                decision_type="CREATE",
                identity_level=EXACT,
                membership_basis={
                    proposition_id: (EXACT, identity_key, None)
                    for proposition_id in proposition_ids
                },
            )
        self.session.commit()

    def _commit_exact_concept_clusters(
        self,
        run: AnalysisRun,
        concepts: list[ConceptMention],
    ) -> None:
        groups: dict[str, list[ConceptMention]] = defaultdict(list)
        for mention in concepts:
            if mention.mention_kind != "ENTITY":
                continue
            referent = next(
                (
                    item
                    for item in mention.evidence
                    if item.get("resolution_status") == "RESOLVED" and item.get("participant_id")
                ),
                None,
            )
            if referent is None:
                continue
            identity_key = _canonical_hash(
                {
                    "key_version": CONCEPT_EXACT_KEY_VERSION,
                    "normalized_text": mention.normalized_text,
                    "language": mention.language,
                    "entity_type": referent.get("entity_type"),
                    "participant_id": referent["participant_id"],
                }
            )
            groups[identity_key].append(mention)
        for identity_key, mentions in sorted(groups.items()):
            self.append_concept_cluster_version(
                run_id=run.id,
                predecessor_ids=[],
                mention_ids=[item.id for item in mentions],
                decision_type="CREATE",
                identity_level=EXACT,
                membership_basis={
                    mention.id: (EXACT, identity_key, None) for mention in mentions
                },
            )
        self.session.commit()

    def _commit_candidate_neighborhoods(
        self,
        run: AnalysisRun,
        propositions: list[dict[str, Any]],
        concepts: list[ConceptMention],
        evidence: dict[str, dict[str, Any]],
        vectors: dict[str, np.ndarray],
    ) -> None:
        task = self._tasks(run.id)["candidate_neighborhoods"]
        task.status = "running"
        by_conversation: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for item in propositions:
            by_conversation[item["message"].conversation_id].append(item)
        total = len(propositions) + len(concepts)
        processed = 0
        candidate_rows: list[dict[str, Any]] = []
        for rows in by_conversation.values():
            rows.sort(
                key=lambda item: (
                    item["message"].resolved_timestamp,
                    item["message"].id,
                    item["span"].start_codepoint,
                )
            )
            for index, source in enumerate(rows):
                pool = rows[max(0, index - MAX_PRIOR_PROPOSITIONS) : index]
                scored = [
                    self._candidate_signals(source, target, evidence, vectors)
                    for target in pool
                    if target["proposition"].language == source["proposition"].language
                ]
                scored = [item for item in scored if item["raw_similarity"] is not None]
                scored.sort(
                    key=lambda item: (
                        -float(item["raw_similarity"]),
                        item["target"]["proposition"].id,
                    )
                )
                top = scored[:MAX_CANDIDATES_PER_PROPOSITION]
                alternative_manifest = [
                    {
                        "target_id": item["target"]["proposition"].id,
                        "rank": rank,
                        "raw_similarity": item["raw_similarity"],
                    }
                    for rank, item in enumerate(top, start=1)
                ]
                for rank, item in enumerate(top, start=1):
                    source_id = source["proposition"].id
                    target_id = item["target"]["proposition"].id
                    payload = {
                        "run_id": run.id,
                        "source_scope": "PROPOSITION_MENTION",
                        "source_id": source_id,
                        "target_scope": "PROPOSITION_MENTION",
                        "target_id": target_id,
                        "signals": item["signals"],
                        "raw_similarity": item["raw_similarity"],
                        "score_semantics": "operational_similarity_evidence_not_probability",
                        "rank": rank,
                        "alternatives": alternative_manifest,
                    }
                    candidate_rows.append(
                        {
                            "id": new_id(),
                            "run_id": run.id,
                            "source_scope": "PROPOSITION_MENTION",
                            "source_id": source_id,
                            "target_scope": "PROPOSITION_MENTION",
                            "target_id": target_id,
                            "lexical_signal": item["signals"]["lexical"],
                            "lemma_signal": item["signals"]["lemma"],
                            "entity_signal": item["signals"]["entity"],
                            "srl_signal": item["signals"]["srl"],
                            "encoder_signal": item["signals"]["encoder"],
                            "raw_similarity": item["raw_similarity"],
                            "calibrated_probability": None,
                            "score_semantics": (
                                "operational_similarity_evidence_not_probability"
                            ),
                            "candidate_state": PROVISIONAL,
                            "alternatives": alternative_manifest,
                            "content_hash": _canonical_hash(payload),
                        }
                    )
                processed += 1
                task.progress = processed / total if total else 1
        _bulk_insert(self.session, SemanticIdentityCandidate, candidate_rows)
        self._add_concept_candidates(run, concepts, evidence, vectors)
        task.status = "completed"
        task.progress = 1
        task.checkpoint = {
            "identity_mentions": total,
            "propositions": len(propositions),
            "proposition_mentions": len(propositions),
            "concept_mentions": len(concepts),
            "candidates": self.session.scalar(
                select(func.count(SemanticIdentityCandidate.id)).where(
                    SemanticIdentityCandidate.run_id == run.id
                )
            )
            or 0,
        }
        self.session.commit()

    def _add_concept_candidates(
        self,
        run: AnalysisRun,
        concepts: list[ConceptMention],
        evidence: dict[str, dict[str, Any]],
        vectors: dict[str, np.ndarray],
    ) -> None:
        if not concepts:
            return
        message_ids = sorted({mention.message_id for mention in concepts})
        messages = {
            message_id: _MessageRef(
                id=message_id,
                conversation_id=conversation_id,
                resolved_timestamp=resolved_timestamp,
                source_timezone_assumption=source_timezone_assumption,
                source_local_timestamp=source_local_timestamp,
                resolution_confidence=resolution_confidence,
            )
            for (
                message_id,
                conversation_id,
                resolved_timestamp,
                source_timezone_assumption,
                source_local_timestamp,
                resolution_confidence,
            ) in self.session.execute(
                select(
                    Message.id,
                    Message.conversation_id,
                    Message.resolved_timestamp,
                    Message.source_timezone_assumption,
                    Message.source_local_timestamp,
                    Message.resolution_confidence,
                ).where(Message.id.in_(message_ids or [""]))
            )
        }
        by_conversation: dict[str, list[tuple[ConceptMention, _MessageRef]]] = defaultdict(list)
        for mention in concepts:
            message = messages.get(mention.message_id)
            if message is not None:
                by_conversation[message.conversation_id].append((mention, message))
        candidate_rows: list[dict[str, Any]] = []
        for rows in by_conversation.values():
            rows.sort(
                key=lambda item: (
                    item[1].resolved_timestamp,
                    item[1].id,
                    item[0].start_codepoint,
                    item[0].id,
                )
            )
            for index, (source, _source_message) in enumerate(rows):
                pool = rows[max(0, index - MAX_PRIOR_CONCEPTS) : index]
                scored = [
                    self._concept_candidate_signals(source, target, evidence, vectors)
                    for target, _target_message in pool
                    if target.language == source.language
                ]
                scored = [item for item in scored if item["raw_similarity"] is not None]
                scored.sort(
                    key=lambda item: (
                        -float(item["raw_similarity"]),
                        item["target"].id,
                    )
                )
                top = scored[:MAX_CANDIDATES_PER_CONCEPT]
                alternative_manifest = [
                    {
                        "target_id": item["target"].id,
                        "rank": rank,
                        "raw_similarity": item["raw_similarity"],
                    }
                    for rank, item in enumerate(top, start=1)
                ]
                for rank, item in enumerate(top, start=1):
                    target = item["target"]
                    payload = {
                        "run_id": run.id,
                        "source_scope": "CONCEPT_MENTION",
                        "source_id": source.id,
                        "target_scope": "CONCEPT_MENTION",
                        "target_id": target.id,
                        "signals": item["signals"],
                        "raw_similarity": item["raw_similarity"],
                        "score_semantics": "operational_similarity_evidence_not_probability",
                        "rank": rank,
                        "alternatives": alternative_manifest,
                    }
                    candidate_rows.append(
                        {
                            "id": new_id(),
                            "run_id": run.id,
                            "source_scope": "CONCEPT_MENTION",
                            "source_id": source.id,
                            "target_scope": "CONCEPT_MENTION",
                            "target_id": target.id,
                            "lexical_signal": item["signals"]["lexical"],
                            "lemma_signal": item["signals"]["lemma"],
                            "entity_signal": item["signals"]["entity"],
                            "srl_signal": item["signals"]["srl"],
                            "encoder_signal": item["signals"]["encoder"],
                            "raw_similarity": item["raw_similarity"],
                            "calibrated_probability": None,
                            "score_semantics": (
                                "operational_similarity_evidence_not_probability"
                            ),
                            "candidate_state": PROVISIONAL,
                            "alternatives": alternative_manifest,
                            "content_hash": _canonical_hash(payload),
                        }
                    )
        _bulk_insert(self.session, SemanticIdentityCandidate, candidate_rows)

    def _concept_candidate_signals(
        self,
        source: ConceptMention,
        target: ConceptMention,
        evidence: dict[str, dict[str, Any]],
        vectors: dict[str, np.ndarray],
    ) -> dict[str, Any]:
        source_words = {word.casefold() for word in WORD.findall(source.normalized_text)}
        target_words = {word.casefold() for word in WORD.findall(target.normalized_text)}
        lexical_score = self._jaccard(source_words, target_words)
        source_lemmas = self._concept_span_lemmas(source, evidence.get(source.revision_id, {}))
        target_lemmas = self._concept_span_lemmas(target, evidence.get(target.revision_id, {}))
        lemma_score = (
            self._jaccard(source_lemmas, target_lemmas)
            if source_lemmas is not None and target_lemmas is not None
            else None
        )
        source_entities = self._concept_resolved_entities(source)
        target_entities = self._concept_resolved_entities(target)
        entity_score = (
            self._jaccard(source_entities, target_entities)
            if source_entities and target_entities
            else None
        )
        source_vector = vectors.get(source.revision_id)
        target_vector = vectors.get(target.revision_id)
        encoder_score = (
            self._cosine(source_vector, target_vector)
            if source_vector is not None and target_vector is not None
            else None
        )
        values = [
            value
            for value in (lexical_score, lemma_score, entity_score, encoder_score)
            if value is not None
        ]
        return {
            "target": target,
            "raw_similarity": sum(values) / len(values) if values else None,
            "signals": {
                "lexical": self._signal("bounded_token_jaccard", lexical_score),
                "lemma": self._signal("bounded_lemma_jaccard", lemma_score),
                "entity": self._signal("resolved_entity_overlap", entity_score),
                "srl": self._signal(
                    "semantic_role_signature_overlap",
                    None,
                    unavailable_reason="not_applicable_to_concept_mentions",
                ),
                "encoder": self._signal(
                    "pinned_message_embedding_cosine_context_proxy",
                    encoder_score,
                    unavailable_reason="pinned_encoder_feature_set_unavailable",
                ),
            },
        }

    def _candidate_signals(
        self,
        source: dict[str, Any],
        target: dict[str, Any],
        evidence: dict[str, dict[str, Any]],
        vectors: dict[str, np.ndarray],
    ) -> dict[str, Any]:
        source_text = source["proposition"].normalized_text
        target_text = target["proposition"].normalized_text
        source_words = {word.casefold() for word in WORD.findall(source_text)}
        target_words = {word.casefold() for word in WORD.findall(target_text)}
        lexical_score = self._jaccard(source_words, target_words)
        source_evidence = evidence.get(source["revision"].id, {})
        target_evidence = evidence.get(target["revision"].id, {})
        source_lemmas = self._span_lemmas(source, source_evidence)
        target_lemmas = self._span_lemmas(target, target_evidence)
        lemma_score = (
            self._jaccard(source_lemmas, target_lemmas)
            if source_lemmas is not None and target_lemmas is not None
            else None
        )
        source_entities = self._span_entities(source, source_evidence)
        target_entities = self._span_entities(target, target_evidence)
        entity_score = (
            self._jaccard(source_entities, target_entities)
            if source_entities is not None and target_entities is not None
            else None
        )
        source_srl = self._span_srl(source, source_evidence)
        target_srl = self._span_srl(target, target_evidence)
        srl_score = (
            self._jaccard(source_srl, target_srl)
            if source_srl is not None and target_srl is not None
            else None
        )
        source_vector = vectors.get(source["revision"].id)
        target_vector = vectors.get(target["revision"].id)
        encoder_score = (
            self._cosine(source_vector, target_vector)
            if source_vector is not None and target_vector is not None
            else None
        )
        values = [
            value
            for value in (lexical_score, lemma_score, entity_score, srl_score, encoder_score)
            if value is not None
        ]
        return {
            "target": target,
            "raw_similarity": sum(values) / len(values) if values else None,
            "signals": {
                "lexical": self._signal("bounded_token_jaccard", lexical_score),
                "lemma": self._signal("bounded_lemma_jaccard", lemma_score),
                "entity": self._signal("resolved_entity_overlap", entity_score),
                "srl": self._signal("semantic_role_signature_overlap", srl_score),
                "encoder": self._signal(
                    "pinned_message_embedding_cosine_context_proxy",
                    encoder_score,
                    unavailable_reason="pinned_encoder_feature_set_unavailable",
                ),
            },
        }

    @staticmethod
    def _signal(
        method: str,
        value: float | None,
        *,
        unavailable_reason: str = "required_structured_signal_unavailable",
    ) -> dict[str, Any]:
        return {
            "status": "available" if value is not None else "unavailable",
            "method": method,
            "raw_similarity": value,
            "calibrated_probability": None,
            "score_semantics": "similarity_evidence_not_probability",
            "reason": None if value is not None else unavailable_reason,
        }

    def _linguistic_evidence(self, run_id: str) -> dict[str, dict[str, Any]]:
        run = self._run(run_id, expected_type="linguistic-analysis")
        storage = ImmutablePayloadStorage(self.session)
        evidence: dict[str, dict[str, Any]] = defaultdict(
            lambda: {"entity_mentions": [], "coreference": []}
        )
        for annotation in self.session.scalars(
            select(Annotation).where(
                Annotation.run_id == run.id,
                Annotation.kind.in_(
                    [
                        "linguistic_features",
                        "linguistic_parser_output",
                        "entity_mention",
                        "coreference_candidates",
                    ]
                ),
            )
        ):
            revision_id = next(
                (
                    str(item["revision_id"])
                    for item in annotation.evidence
                    if item.get("revision_id")
                ),
                None,
            )
            if revision_id is None:
                continue
            bucket = evidence[revision_id]
            if annotation.kind == "linguistic_features":
                bucket["features"] = storage.read_annotation_value(annotation)
                bucket["features_annotation_id"] = annotation.id
            elif annotation.kind == "linguistic_parser_output":
                bucket["parser"] = storage.read_annotation_value(annotation)
                bucket["parser_annotation_id"] = annotation.id
            elif annotation.kind == "entity_mention":
                bucket["entity_mentions"].append((annotation, annotation.value))
            elif annotation.kind == "coreference_candidates":
                bucket["coreference"].append(annotation)
        return evidence

    def _encoder_dependency(
        self,
        requirement: FeatureRequirement | None,
        resolution: FeatureResolution | None,
    ) -> dict[str, Any]:
        if requirement is None:
            return {
                "status": "unavailable",
                "reason": "pinned_encoder_feature_set_not_requested",
                "requirement": None,
                "resolution": None,
            }
        return {
            "status": resolution.status if resolution is not None else "unavailable",
            "reason": resolution.reason if resolution is not None else "resolution_missing",
            "requirement": requirement.model_dump(mode="json"),
            "resolution": resolution.model_dump(mode="json") if resolution is not None else None,
        }

    def _encoder_vectors(
        self,
        snapshot_id: str,
        resolution: FeatureResolution | None,
    ) -> dict[str, np.ndarray]:
        if resolution is None or resolution.status != "resolved" or resolution.manifest_id is None:
            return {}
        manifest = self.session.get(FeatureSetManifest, resolution.manifest_id)
        if manifest is None or manifest.status != "completed":
            raise ValueError("resolved encoder feature set is not completed")
        if manifest.feature_type != "sentence_embedding":
            raise ValueError("semantic identity encoder dependency must be sentence_embedding")
        features = list(
            self.session.scalars(
                select(MessageFeature).where(
                    MessageFeature.snapshot_id == snapshot_id,
                    MessageFeature.feature_type == manifest.feature_type,
                    MessageFeature.producer_hash == manifest.producer_hash,
                    MessageFeature.revision_id.in_(manifest.revision_ids),
                    MessageFeature.run_id.in_(manifest.producer_run_ids),
                )
            )
        )
        if len(features) != manifest.coverage_count:
            raise ValueError("semantic identity encoder feature set membership is incomplete")
        vectors = ImmutablePayloadStorage(self.session).read_feature_vectors(features)
        return {
            revision_id: np.asarray(vector, dtype=float)
            for revision_id, vector in vectors.items()
        }

    def _commit_reviewed_relation(
        self,
        candidate: SemanticIdentityCandidate,
        review: SemanticIdentityReview,
        relation_type: str,
    ) -> SemanticIdentityRelation:
        payload = {
            "run_id": candidate.run_id,
            "source_scope": candidate.source_scope,
            "source_id": candidate.source_id,
            "target_scope": candidate.target_scope,
            "target_id": candidate.target_id,
            "relation_type": relation_type,
            "review_id": review.id,
        }
        relation = SemanticIdentityRelation(
            id=new_id(),
            run_id=candidate.run_id,
            source_scope=candidate.source_scope,
            source_id=candidate.source_id,
            target_scope=candidate.target_scope,
            target_id=candidate.target_id,
            relation_type=relation_type,
            identity_level=REVIEWED,
            review_id=review.id,
            evidence=review.evidence,
            content_hash=_canonical_hash(payload),
        )
        self.session.add(relation)
        self.session.flush()
        return relation

    def _apply_reviewed_equivalence(
        self,
        candidate: SemanticIdentityCandidate,
        review: SemanticIdentityReview,
    ) -> PropositionCluster | ConceptCluster:
        if candidate.source_scope != candidate.target_scope:
            raise ValueError("semantic equivalence requires matching candidate scopes")
        if candidate.source_scope == "CONCEPT_MENTION":
            return self._apply_reviewed_concept_equivalence(candidate, review)
        if candidate.source_scope != "PROPOSITION_MENTION":
            raise ValueError("unsupported semantic equivalence candidate scope")
        source_cluster = self._latest_cluster_for_member(candidate.run_id, candidate.source_id)
        target_cluster = self._latest_cluster_for_member(candidate.run_id, candidate.target_id)
        if (
            source_cluster is not None
            and target_cluster is not None
            and source_cluster.id == target_cluster.id
        ):
            return source_cluster
        predecessor_ids = sorted(
            {
                cluster.id
                for cluster in (source_cluster, target_cluster)
                if cluster is not None
            }
        )
        basis_map: dict[str, tuple[str, str | None, str | None]] = {}
        members = {candidate.source_id, candidate.target_id}
        for cluster in (source_cluster, target_cluster):
            if cluster is None:
                continue
            for membership in self.session.scalars(
                select(PropositionClusterMembership).where(
                    PropositionClusterMembership.cluster_id == cluster.id
                )
            ):
                members.add(membership.proposition_id)
                basis_map[membership.proposition_id] = (
                    membership.membership_basis,
                    membership.exact_identity_key,
                    membership.review_id,
                )
        for endpoint_id in (candidate.source_id, candidate.target_id):
            prev_basis, prev_exact_key, _prev_rev = basis_map.get(
                endpoint_id, (REVIEWED, None, None)
            )
            basis_map[endpoint_id] = (prev_basis, prev_exact_key, review.id)
        decision = (
            "MERGE"
            if len(predecessor_ids) >= 2
            else "REVISE"
            if predecessor_ids
            else "CREATE"
        )
        return self.append_proposition_cluster_version(
            run_id=candidate.run_id,
            predecessor_ids=predecessor_ids,
            proposition_ids=sorted(members),
            decision_type=decision,
            identity_level=REVIEWED,
            review_id=review.id,
            membership_basis=basis_map,
        )

    def _apply_reviewed_concept_equivalence(
        self,
        candidate: SemanticIdentityCandidate,
        review: SemanticIdentityReview,
    ) -> ConceptCluster:
        source_cluster = self._latest_concept_cluster_for_member(
            candidate.run_id,
            candidate.source_id,
        )
        target_cluster = self._latest_concept_cluster_for_member(
            candidate.run_id,
            candidate.target_id,
        )
        if (
            source_cluster is not None
            and target_cluster is not None
            and source_cluster.id == target_cluster.id
        ):
            return source_cluster
        predecessor_ids = sorted(
            {
                cluster.id
                for cluster in (source_cluster, target_cluster)
                if cluster is not None
            }
        )
        basis_map: dict[str, tuple[str, str | None, str | None]] = {}
        members = {candidate.source_id, candidate.target_id}
        for cluster in (source_cluster, target_cluster):
            if cluster is None:
                continue
            for membership in self.session.scalars(
                select(ConceptClusterMembership).where(
                    ConceptClusterMembership.cluster_id == cluster.id
                )
            ):
                members.add(membership.mention_id)
                basis_map[membership.mention_id] = (
                    membership.membership_basis,
                    membership.exact_identity_key,
                    membership.review_id,
                )
        for endpoint_id in (candidate.source_id, candidate.target_id):
            prev_basis, prev_exact_key, _prev_rev = basis_map.get(
                endpoint_id, (REVIEWED, None, None)
            )
            basis_map[endpoint_id] = (prev_basis, prev_exact_key, review.id)
        decision = (
            "MERGE"
            if len(predecessor_ids) >= 2
            else "REVISE"
            if predecessor_ids
            else "CREATE"
        )
        return self.append_concept_cluster_version(
            run_id=candidate.run_id,
            predecessor_ids=predecessor_ids,
            mention_ids=sorted(members),
            decision_type=decision,
            identity_level=REVIEWED,
            review_id=review.id,
            membership_basis=basis_map,
        )

    def _latest_cluster_for_member(
        self,
        run_id: str,
        proposition_id: str,
    ) -> PropositionCluster | None:
        memberships = list(
            self.session.execute(
                select(PropositionCluster, PropositionClusterMembership)
                .join(
                    PropositionClusterMembership,
                    PropositionClusterMembership.cluster_id == PropositionCluster.id,
                )
                .where(
                    PropositionCluster.run_id == run_id,
                    PropositionClusterMembership.proposition_id == proposition_id,
                )
                .order_by(PropositionCluster.created_at.desc(), PropositionCluster.id.desc())
            )
        )
        if not memberships:
            return None
        candidates = [cluster for cluster, _membership in memberships]
        predecessor_ids = {
            predecessor_id
            for cluster in self.session.scalars(
                select(PropositionCluster).where(PropositionCluster.run_id == run_id)
            )
            for predecessor_id in cluster.predecessor_ids
        }
        current = [cluster for cluster in candidates if cluster.id not in predecessor_ids]
        return current[0] if current else candidates[0]

    def _latest_concept_cluster_for_member(
        self,
        run_id: str,
        mention_id: str,
    ) -> ConceptCluster | None:
        memberships = list(
            self.session.execute(
                select(ConceptCluster, ConceptClusterMembership)
                .join(
                    ConceptClusterMembership,
                    ConceptClusterMembership.cluster_id == ConceptCluster.id,
                )
                .where(
                    ConceptCluster.run_id == run_id,
                    ConceptClusterMembership.mention_id == mention_id,
                )
                .order_by(ConceptCluster.created_at.desc(), ConceptCluster.id.desc())
            )
        )
        if not memberships:
            return None
        candidates = [cluster for cluster, _membership in memberships]
        predecessor_ids = {
            predecessor_id
            for cluster in self.session.scalars(
                select(ConceptCluster).where(ConceptCluster.run_id == run_id)
            )
            for predecessor_id in cluster.predecessor_ids
        }
        current = [cluster for cluster in candidates if cluster.id not in predecessor_ids]
        return current[0] if current else candidates[0]

    @staticmethod
    def _latest_concept_cluster_by_member(
        clusters: list[ConceptCluster],
        members_by_cluster: dict[str, list[ConceptClusterMembership]],
    ) -> dict[str, tuple[ConceptCluster, ConceptClusterMembership]]:
        predecessor_ids = {
            predecessor_id for cluster in clusters for predecessor_id in cluster.predecessor_ids
        }
        current = [cluster for cluster in clusters if cluster.id not in predecessor_ids]
        current.sort(key=lambda item: (utc(item.created_at), item.id), reverse=True)
        result: dict[str, tuple[ConceptCluster, ConceptClusterMembership]] = {}
        for cluster in current:
            for membership in members_by_cluster.get(cluster.id, []):
                result.setdefault(membership.mention_id, (cluster, membership))
        return result

    @staticmethod
    def _latest_cluster_by_member(
        clusters: list[PropositionCluster],
        members_by_cluster: dict[str, list[PropositionClusterMembership]],
    ) -> dict[str, tuple[PropositionCluster, PropositionClusterMembership]]:
        predecessor_ids = {
            predecessor_id for cluster in clusters for predecessor_id in cluster.predecessor_ids
        }
        current = [cluster for cluster in clusters if cluster.id not in predecessor_ids]
        current.sort(key=lambda item: (utc(item.created_at), item.id), reverse=True)
        result: dict[str, tuple[PropositionCluster, PropositionClusterMembership]] = {}
        for cluster in current:
            for membership in members_by_cluster.get(cluster.id, []):
                result.setdefault(membership.proposition_id, (cluster, membership))
        return result

    def _proposition_payload(
        self,
        item: dict[str, Any],
        exact_key: dict[str, Any] | None,
        cluster: tuple[PropositionCluster, PropositionClusterMembership] | None,
        cluster_availability_by_id: dict[str, dict[str, Any]],
    ) -> dict[str, Any]:
        identity_reference = None
        if cluster is not None:
            cluster_row, membership = cluster
            identity_reference = SemanticIdentityReference(
                identity_level=cluster_row.identity_level,
                cluster_id=cluster_row.id,
                cluster_key=cluster_row.cluster_key,
                cluster_version=cluster_row.version,
                identity_key_version=cluster_row.identity_key_version,
                exact_identity_key=membership.exact_identity_key,
                validation_status=cluster_row.validation_status,
            ).model_dump(mode="json")
            identity_reference["availability"] = cluster_availability_by_id[cluster_row.id]
        proposition = item["proposition"]
        annotation = item["annotation"]
        span = item["span"]
        message = item["message"]
        provenance = annotation.provenance or {}
        return {
            "id": proposition.id,
            "source_annotation_id": annotation.id,
            "message_id": message.id,
            "revision_id": item["revision"].id,
            "start_codepoint": span.start_codepoint,
            "end_codepoint": span.end_codepoint,
            "text": proposition.normalized_text,
            "language": proposition.language,
            "proposition_type": proposition.proposition_type,
            "producer": {
                "analysis_run_id": str(provenance.get("analysis_run_id") or annotation.run_id),
                "pipeline_version": provenance.get("pipeline_version"),
                "model_provider": provenance.get("model_provider"),
                "model": provenance.get("model"),
            },
            "occurred_at": message.resolved_timestamp.isoformat(),
            "exact_identity": exact_key,
            "identity_reference": identity_reference,
        }

    def _candidate_alternative_payload(
        self,
        candidate: SemanticIdentityCandidate,
        alternative: dict[str, Any],
    ) -> dict[str, Any]:
        target_id = alternative.get("target_id")
        return {
            **alternative,
            "target_text": (
                self._scope_text(candidate.target_scope, target_id)
                if isinstance(target_id, str)
                else None
            ),
        }

    def _candidate_payload(
        self,
        candidate: SemanticIdentityCandidate,
        reviews: list[SemanticIdentityReview],
    ) -> dict[str, Any]:
        latest_review = reviews[-1] if reviews else None
        review_payload = (
            {
                "id": latest_review.id,
                "state": latest_review.decision,
                "reviewer": latest_review.reviewer,
                "reviewed_at": latest_review.reviewed_at,
                "human_reviewed": True,
            }
            if latest_review is not None
            else None
        )
        uncertainty = domain_record_uncertainty_input(
            source_object_type="semantic_identity_candidate",
            source_object_id=candidate.id,
            analysis_run_id=candidate.run_id,
            artifact_hash=candidate.content_hash,
            review=review_payload,
            alternatives=candidate.alternatives,
            dependencies=[
                MeasurementSourceIdentity(
                    object_type=candidate.source_scope.casefold(),
                    object_id=candidate.source_id,
                ),
                MeasurementSourceIdentity(
                    object_type=candidate.target_scope.casefold(),
                    object_id=candidate.target_id,
                ),
            ],
            score_semantics=candidate.score_semantics,
            raw_score=candidate.raw_similarity,
        )
        return {
            "id": candidate.id,
            "source_scope": candidate.source_scope,
            "source_id": candidate.source_id,
            "source_text": self._scope_text(candidate.source_scope, candidate.source_id),
            "target_scope": candidate.target_scope,
            "target_id": candidate.target_id,
            "target_text": self._scope_text(candidate.target_scope, candidate.target_id),
            "lexical_signal": candidate.lexical_signal,
            "lemma_signal": candidate.lemma_signal,
            "entity_signal": candidate.entity_signal,
            "srl_signal": candidate.srl_signal,
            "encoder_signal": candidate.encoder_signal,
            "raw_similarity": candidate.raw_similarity,
            "calibrated_probability": candidate.calibrated_probability,
            "score_semantics": candidate.score_semantics,
            "candidate_state": candidate.candidate_state,
            "alternatives": [
                self._candidate_alternative_payload(candidate, alternative)
                for alternative in candidate.alternatives
            ],
            "reviews": [self._semantic_review_payload(review) for review in reviews],
            "review_conflict": self._candidate_review_conflict(reviews),
            **uncertainty_contract_payload(uncertainty),
        }

    @staticmethod
    def _candidate_review_conflict(
        reviews: list[SemanticIdentityReview],
    ) -> dict[str, Any]:
        confirmed_equiv = [
            r
            for r in reviews
            if r.decision == "CONFIRMED" and r.relation_type in IDENTITY_UNION_RELATIONS
        ]
        confirmed_non_union = [
            r
            for r in reviews
            if r.decision == "CONFIRMED"
            and r.relation_type is not None
            and r.relation_type not in IDENTITY_UNION_RELATIONS
        ]
        contesting = [r for r in reviews if r.decision in {"REJECTED", "DISPUTED"}]
        latest_by_reviewer: dict[str, SemanticIdentityReview] = {}
        for review in reviews:
            if review.decision == "ABSTAIN":
                continue
            latest_by_reviewer[review.reviewer] = review
        active_contesting = [
            r
            for r in latest_by_reviewer.values()
            if r.decision in {"REJECTED", "DISPUTED"}
        ]
        active_confirmed_equiv = [
            r
            for r in latest_by_reviewer.values()
            if r.decision == "CONFIRMED" and r.relation_type in IDENTITY_UNION_RELATIONS
        ]
        confirmed_reviewers = {r.reviewer for r in confirmed_equiv}
        contesting_reviewers = {r.reviewer for r in contesting}
        if confirmed_equiv and active_contesting:
            status = "CONTESTED"
        elif any(r.decision == "DISPUTED" for r in latest_by_reviewer.values()):
            status = "DISPUTED"
        else:
            status = "CLEAR"
        return {
            "status": status,
            "policy": "competing_judgments_require_explicit_cluster_retraction_or_split",
            "confirmed_equivalence_review_ids": [r.id for r in confirmed_equiv],
            "active_confirmed_equivalence_review_ids": [r.id for r in active_confirmed_equiv],
            "contesting_review_ids": [r.id for r in active_contesting],
            "has_non_union_confirmation_only": bool(confirmed_non_union and not confirmed_equiv),
            "same_reviewer_reversal": bool(confirmed_reviewers & contesting_reviewers),
        }

    @classmethod
    def _cluster_support_status(
        cls,
        *,
        scope: str,
        member_ids: set[str],
        is_active: bool,
        candidates: list[SemanticIdentityCandidate],
        reviews_by_candidate: dict[str, list[SemanticIdentityReview]],
    ) -> dict[str, Any]:
        if not is_active:
            return {
                "is_active": False,
                "support_status": "SUPERSEDED",
                "contesting_candidate_ids": [],
                "contesting_review_ids": [],
                "remediation_action": None,
            }
        contesting_candidate_ids: list[str] = []
        contesting_review_ids: list[str] = []
        for candidate in candidates:
            if candidate.source_scope != scope or candidate.target_scope != scope:
                continue
            if candidate.source_id not in member_ids or candidate.target_id not in member_ids:
                continue
            conflict = cls._candidate_review_conflict(
                reviews_by_candidate.get(candidate.id, [])
            )
            active_objections = conflict["contesting_review_ids"]
            is_contested_co_grouping = conflict["status"] == "CONTESTED" or (
                bool(active_objections)
                and not conflict["has_non_union_confirmation_only"]
            )
            if is_contested_co_grouping:
                contesting_candidate_ids.append(candidate.id)
                contesting_review_ids.extend(active_objections)
        if contesting_candidate_ids:
            return {
                "is_active": True,
                "support_status": "CONTESTED",
                "contesting_candidate_ids": contesting_candidate_ids,
                "contesting_review_ids": contesting_review_ids,
                "remediation_action": "explicit_split_or_retract_required",
            }
        return {
            "is_active": True,
            "support_status": "UNCONTESTED",
            "contesting_candidate_ids": [],
            "contesting_review_ids": [],
            "remediation_action": None,
        }

    @staticmethod
    def _semantic_review_payload(review: SemanticIdentityReview) -> dict[str, Any]:
        uncertainty = domain_record_uncertainty_input(
            source_object_type="semantic_identity_review",
            source_object_id=review.id,
            artifact_hash=review.content_hash,
            review={
                "id": review.id,
                "state": review.decision,
                "reviewer": review.reviewer,
                "reviewed_at": review.reviewed_at,
                "human_reviewed": True,
            },
            dependencies=[
                MeasurementSourceIdentity(
                    object_type="semantic_identity_candidate",
                    object_id=review.candidate_id,
                )
            ],
        )
        return {
            "id": review.id,
            "sequence": review.review_sequence,
            "reviewer": review.reviewer,
            "decision": review.decision,
            "relation_type": review.relation_type,
            "evidence": review.evidence,
            "reviewed_at": review.reviewed_at,
            "availability": SemanticIdentityService._review_availability(review),
            **uncertainty_contract_payload(uncertainty),
        }

    def _relation_payload(
        self,
        relation: SemanticIdentityRelation,
        run: AnalysisRun,
        reviews_by_id: dict[str, SemanticIdentityReview],
    ) -> dict[str, Any]:
        review = reviews_by_id.get(relation.review_id) if relation.review_id else None
        review_payload = (
            {
                "id": review.id,
                "state": review.decision,
                "reviewer": review.reviewer,
                "reviewed_at": review.reviewed_at,
                "human_reviewed": True,
            }
            if review is not None
            else None
        )
        dependencies = [
            MeasurementSourceIdentity(
                object_type=relation.source_scope.casefold(),
                object_id=relation.source_id,
            ),
            MeasurementSourceIdentity(
                object_type=relation.target_scope.casefold(),
                object_id=relation.target_id,
            ),
        ]
        if review is not None:
            dependencies.append(
                MeasurementSourceIdentity(
                    object_type="semantic_identity_review",
                    object_id=review.id,
                    artifact_hash=review.content_hash,
                )
            )
        uncertainty = domain_record_uncertainty_input(
            source_object_type="semantic_identity_relation",
            source_object_id=relation.id,
            analysis_run_id=relation.run_id,
            artifact_hash=relation.content_hash,
            review=review_payload,
            dependencies=dependencies,
        )
        return {
            "id": relation.id,
            "source_scope": relation.source_scope,
            "source_id": relation.source_id,
            "target_scope": relation.target_scope,
            "target_id": relation.target_id,
            "relation_type": relation.relation_type,
            "identity_level": relation.identity_level,
            "review_id": relation.review_id,
            "evidence": relation.evidence,
            "availability": self._relation_availability(relation, run, reviews_by_id),
            **uncertainty_contract_payload(uncertainty),
        }

    def _concept_payload(
        self,
        mention: ConceptMention,
        cluster: tuple[ConceptCluster, ConceptClusterMembership] | None,
        cluster_availability_by_id: dict[str, dict[str, Any]],
    ) -> dict[str, Any]:
        identity_reference = None
        if cluster is not None:
            cluster_row, membership = cluster
            identity_reference = SemanticIdentityReference(
                identity_level=cluster_row.identity_level,
                cluster_id=cluster_row.id,
                cluster_key=cluster_row.cluster_key,
                cluster_version=cluster_row.version,
                identity_key_version=cluster_row.identity_key_version,
                exact_identity_key=membership.exact_identity_key,
                validation_status=cluster_row.validation_status,
            ).model_dump(mode="json")
            identity_reference["availability"] = cluster_availability_by_id[cluster_row.id]
        message = self.session.get(Message, mention.message_id)
        if message is None:
            raise LookupError("concept mention source message not found")
        return {
            "id": mention.id,
            "message_id": mention.message_id,
            "revision_id": mention.revision_id,
            "start_codepoint": mention.start_codepoint,
            "end_codepoint": mention.end_codepoint,
            "exact_text": mention.exact_text,
            "normalized_text": mention.normalized_text,
            "mention_kind": mention.mention_kind,
            "language": mention.language,
            "producer": mention.producer,
            "evidence": mention.evidence,
            "occurred_at": message.resolved_timestamp.isoformat(),
            "identity_reference": identity_reference,
        }

    def _proposition_cluster_payload(
        self,
        cluster: PropositionCluster,
        memberships: list[PropositionClusterMembership],
        run: AnalysisRun,
        reviews_by_id: dict[str, SemanticIdentityReview],
        *,
        is_active: bool = True,
        candidates: list[SemanticIdentityCandidate] | None = None,
        reviews_by_candidate: dict[str, list[SemanticIdentityReview]] | None = None,
    ) -> dict[str, Any]:
        support = self._cluster_support_status(
            scope="PROPOSITION_MENTION",
            member_ids={membership.proposition_id for membership in memberships},
            is_active=is_active,
            candidates=candidates or [],
            reviews_by_candidate=reviews_by_candidate or {},
        )
        return {
            "id": cluster.id,
            "cluster_key": cluster.cluster_key,
            "version": cluster.version,
            "predecessor_ids": cluster.predecessor_ids,
            "decision_type": cluster.decision_type,
            "identity_level": cluster.identity_level,
            "identity_key_version": cluster.identity_key_version,
            "validation_status": cluster.validation_status,
            "validation_evidence": cluster.validation_evidence,
            **support,
            "availability": self._cluster_availability(
                cluster,
                memberships,
                run,
                reviews_by_id,
            ),
            "members": [
                {
                    "proposition_id": membership.proposition_id,
                    "membership_basis": membership.membership_basis,
                    "exact_identity_key": membership.exact_identity_key,
                    "review_id": membership.review_id,
                }
                for membership in memberships
            ],
        }

    def _concept_cluster_payload(
        self,
        cluster: ConceptCluster,
        memberships: list[ConceptClusterMembership],
        run: AnalysisRun,
        reviews_by_id: dict[str, SemanticIdentityReview],
        *,
        is_active: bool = True,
        candidates: list[SemanticIdentityCandidate] | None = None,
        reviews_by_candidate: dict[str, list[SemanticIdentityReview]] | None = None,
    ) -> dict[str, Any]:
        support = self._cluster_support_status(
            scope="CONCEPT_MENTION",
            member_ids={membership.mention_id for membership in memberships},
            is_active=is_active,
            candidates=candidates or [],
            reviews_by_candidate=reviews_by_candidate or {},
        )
        return {
            "id": cluster.id,
            "cluster_key": cluster.cluster_key,
            "version": cluster.version,
            "predecessor_ids": cluster.predecessor_ids,
            "decision_type": cluster.decision_type,
            "identity_level": cluster.identity_level,
            "identity_key_version": cluster.identity_key_version,
            "validation_status": cluster.validation_status,
            "validation_evidence": cluster.validation_evidence,
            **support,
            "availability": self._cluster_availability(
                cluster,
                memberships,
                run,
                reviews_by_id,
            ),
            "members": [
                {
                    "mention_id": membership.mention_id,
                    "membership_basis": membership.membership_basis,
                    "exact_identity_key": membership.exact_identity_key,
                    "review_id": membership.review_id,
                }
                for membership in memberships
            ],
        }

    @staticmethod
    def _payload_temporal_scope(run: AnalysisRun) -> dict[str, Any]:
        scope = run.configuration.get("temporal_scope")
        if isinstance(scope, dict):
            return scope
        return {
            "mode": "LEGACY_UNASSESSED",
            "prediction_time": None,
            "availability_status": "UNKNOWN",
            "available_at": None,
            "computed_at": run.completed_at.isoformat() if run.completed_at else None,
            "predictive_eligible": False,
            "predictive_reason": "legacy_run_has_no_temporal_availability_contract",
        }

    @classmethod
    def _temporal_scope(
        cls,
        source_availability: Any,
        encoder_resolution: FeatureResolution | None,
        *,
        computed_at: datetime,
    ) -> dict[str, Any]:
        scope = retrospective_fit_scope(
            source_availability,
            computed_at=computed_at,
            fit_applicable=False,
        )
        input_available = cls._parse_optional_datetime(scope.get("max_input_available_at"))
        input_known = (
            scope.get("input_availability_status") == KNOWN and input_available is not None
        )
        if encoder_resolution is None or encoder_resolution.status != "resolved":
            return {
                **scope,
                "availability_status": KNOWN if input_known else "UNKNOWN",
                "available_at": input_available.isoformat() if input_known else None,
                "feature_dependency_consumed": False,
            }

        feature_available = utc(encoder_resolution.available_at)
        feature_known = (
            encoder_resolution.availability_status == KNOWN and feature_available is not None
        )
        support_starts = [
            value
            for value in (
                cls._parse_optional_datetime(scope.get("support_start_at")),
                utc(encoder_resolution.support_start_at),
            )
            if value is not None
        ]
        support_ends = [
            value
            for value in (
                cls._parse_optional_datetime(scope.get("support_end_at")),
                utc(encoder_resolution.support_end_at),
            )
            if value is not None
        ]
        support_start = min(support_starts) if support_starts else None
        support_end = max(support_ends) if support_ends else None
        known = input_known and feature_known
        available_at = max(input_available, feature_available) if known else None
        return {
            **scope,
            "availability_status": KNOWN if known else "UNKNOWN",
            "available_at": available_at.isoformat() if available_at else None,
            "max_fit_available_at": (
                utc(encoder_resolution.max_fit_available_at).isoformat()
                if utc(encoder_resolution.max_fit_available_at)
                else None
            ),
            "fit_availability_status": encoder_resolution.fit_availability_status,
            "support_start_at": support_start.isoformat() if support_start else None,
            "support_end_at": support_end.isoformat() if support_end else None,
            "feature_dependency_consumed": True,
            "feature_set_id": encoder_resolution.manifest_id,
        }

    @staticmethod
    def _review_availability(review: SemanticIdentityReview) -> dict[str, Any]:
        reviewed_at = utc(review.reviewed_at)
        created_at = utc(review.created_at)
        available_at = max(value for value in (reviewed_at, created_at) if value is not None)
        return {
            "availability_status": KNOWN,
            "available_at": available_at.isoformat(),
            "reviewed_at": reviewed_at.isoformat() if reviewed_at else None,
            "computed_at": created_at.isoformat() if created_at else None,
            "basis": "human_review_event_and_system_observation",
        }

    @classmethod
    def _current_temporal_scope(
        cls,
        run: AnalysisRun,
        reviews: list[SemanticIdentityReview],
        cluster_availabilities: list[dict[str, Any]],
    ) -> dict[str, Any]:
        scope = cls._payload_temporal_scope(run)
        base_status = scope.get("availability_status", scope.get("input_availability_status"))
        base_available = cls._parse_optional_datetime(
            scope.get("available_at") or scope.get("max_input_available_at")
        )
        review_times = [
            max(
                value
                for value in (utc(review.reviewed_at), utc(review.created_at))
                if value is not None
            )
            for review in reviews
        ]
        learned_times = list(review_times)
        cluster_times = [
            cls._parse_optional_datetime(availability.get("available_at"))
            for availability in cluster_availabilities
            if availability.get("availability_status") == KNOWN
        ]
        learned_times.extend(value for value in cluster_times if value is not None)
        cluster_availability_known = all(
            availability.get("availability_status") == KNOWN
            and cls._parse_optional_datetime(availability.get("available_at")) is not None
            for availability in cluster_availabilities
        )
        if base_status != KNOWN or base_available is None:
            return {
                **scope,
                "availability_status": "UNKNOWN",
                "available_at": None,
                "current_state_review_count": len(reviews),
                "current_state_cluster_count": len(cluster_availabilities),
            }
        if not cluster_availability_known:
            return {
                **scope,
                "availability_status": "UNKNOWN",
                "available_at": None,
                "current_state_review_count": len(reviews),
                "current_state_cluster_count": len(cluster_availabilities),
                "predictive_eligible": False,
                "predictive_reason": "current_identity_cluster_availability_is_incomplete",
            }
        available_at = max([base_available, *learned_times])
        return {
            **scope,
            "availability_status": KNOWN,
            "available_at": available_at.isoformat(),
            "max_review_available_at": (
                max(review_times).isoformat() if review_times else None
            ),
            "current_state_review_count": len(reviews),
            "current_state_cluster_count": len(cluster_availabilities),
            "predictive_eligible": False,
            "predictive_reason": "current_identity_state_includes_full_snapshot_and_later_reviews",
        }

    def _cluster_availability(
        self,
        cluster: PropositionCluster | ConceptCluster,
        memberships: list[PropositionClusterMembership] | list[ConceptClusterMembership],
        run: AnalysisRun,
        reviews_by_id: dict[str, SemanticIdentityReview],
    ) -> dict[str, Any]:
        scope = self._payload_temporal_scope(run)
        split_prov = (cluster.validation_evidence or {}).get("split_provenance")
        review_ids = sorted(
            {
                membership.review_id
                for membership in memberships
                if membership.review_id is not None
            }
        )
        has_human_intervention = (
            cluster.identity_level == REVIEWED
            or bool(review_ids)
            or isinstance(split_prov, dict)
        )
        if has_human_intervention:
            base_status = scope.get("availability_status")
            base_available = self._parse_optional_datetime(scope.get("available_at"))
        else:
            base_status = scope.get("input_availability_status", scope.get("availability_status"))
            base_available = self._parse_optional_datetime(scope.get("max_input_available_at"))
        review_times = [
            self._parse_optional_datetime(
                self._review_availability(reviews_by_id[review_id])["available_at"]
            )
            for review_id in review_ids
            if review_id in reviews_by_id
        ]
        learned_at = None
        basis = "deterministic_full_snapshot_identity"
        status = base_status
        if has_human_intervention:
            basis = "full_snapshot_identity_plus_human_review"
            if review_ids and len(review_times) != len(review_ids):
                status = "UNKNOWN"
            else:
                candidates_times = [value for value in review_times if value is not None]
                if cluster.created_at is not None:
                    candidates_times.append(utc(cluster.created_at))
                if not review_times:
                    basis = "full_snapshot_identity_plus_manual_cluster_revision"
                if isinstance(split_prov, dict):
                    split_at = self._parse_optional_datetime(split_prov.get("recorded_at"))
                    if split_at is not None:
                        candidates_times.append(split_at)
                    basis = "full_snapshot_identity_plus_human_cluster_split"
                if candidates_times:
                    learned_at = max(candidates_times)
        if status != KNOWN or base_available is None:
            available_at = None
            status = "UNKNOWN"
        else:
            available_at = max(
                value for value in (base_available, learned_at) if value is not None
            )
        return {
            "availability_status": status,
            "available_at": available_at.isoformat() if available_at else None,
            "max_input_available_at": base_available.isoformat() if base_available else None,
            "support_start_at": scope.get("support_start_at"),
            "support_end_at": scope.get("support_end_at"),
            "review_ids": review_ids,
            "computed_at": utc(cluster.created_at).isoformat() if cluster.created_at else None,
            "basis": basis,
            "predictive_eligible": False,
            "predictive_reason": "identity_state_materialized_from_full_snapshot",
        }

    def _relation_availability(
        self,
        relation: SemanticIdentityRelation,
        run: AnalysisRun,
        reviews_by_id: dict[str, SemanticIdentityReview],
    ) -> dict[str, Any]:
        scope = self._payload_temporal_scope(run)
        base_available = self._parse_optional_datetime(scope.get("available_at"))
        if (
            scope.get("availability_status") != KNOWN
            or base_available is None
        ):
            return {
                "availability_status": "UNKNOWN",
                "available_at": None,
                "review_id": relation.review_id,
                "computed_at": utc(relation.created_at).isoformat(),
                "basis": "source_availability_unknown",
            }
        review = reviews_by_id.get(relation.review_id) if relation.review_id else None
        learned_at = (
            self._parse_optional_datetime(self._review_availability(review)["available_at"])
            if review is not None
            else utc(relation.created_at)
        )
        available_at = max(value for value in (base_available, learned_at) if value is not None)
        return {
            "availability_status": KNOWN,
            "available_at": available_at.isoformat(),
            "review_id": relation.review_id,
            "computed_at": utc(relation.created_at).isoformat(),
            "basis": "full_snapshot_identity_plus_relation_review",
        }

    @staticmethod
    def _parse_optional_datetime(value: Any) -> datetime | None:
        if value is None:
            return None
        if isinstance(value, datetime):
            return utc(value)
        return utc(datetime.fromisoformat(str(value)))

    def _scope_text(self, scope: str, object_id: str) -> str | None:
        if scope == "PROPOSITION_MENTION":
            proposition = self.session.get(PropositionMention, object_id)
            return proposition.normalized_text if proposition is not None else None
        if scope == "CONCEPT_MENTION":
            mention = self.session.get(ConceptMention, object_id)
            return mention.exact_text if mention is not None else None
        return None

    @staticmethod
    def _concept_resolved_entities(mention: ConceptMention) -> set[str]:
        return {
            f"participant:{item['participant_id']}"
            for item in mention.evidence
            if item.get("resolution_status") == "RESOLVED" and item.get("participant_id")
        }

    @staticmethod
    def _concept_span_lemmas(
        mention: ConceptMention,
        evidence: dict[str, Any],
    ) -> set[str] | None:
        features = evidence.get("features")
        if not features:
            return None
        return {
            str(token.get("lemma", "")).casefold()
            for token in features.get("tokens", [])
            if mention.start_codepoint <= int(token.get("start_codepoint", -1))
            and int(token.get("end_codepoint", mention.end_codepoint + 1))
            <= mention.end_codepoint
            and token.get("upos") != "PUNCT"
            and token.get("lemma")
        }

    def _span_lemmas(
        self,
        proposition: dict[str, Any],
        evidence: dict[str, Any],
    ) -> set[str] | None:
        features = evidence.get("features")
        if not features:
            return None
        span = proposition["span"]
        return {
            str(token.get("lemma", "")).casefold()
            for token in features.get("tokens", [])
            if span.start_codepoint <= int(token.get("start_codepoint", -1))
            and int(token.get("end_codepoint", span.end_codepoint + 1)) <= span.end_codepoint
            and token.get("upos") != "PUNCT"
            and token.get("lemma")
        }

    def _span_entities(
        self,
        proposition: dict[str, Any],
        evidence: dict[str, Any],
    ) -> set[str] | None:
        if "entity_mentions" not in evidence:
            return None
        span = proposition["span"]
        values = set()
        for _annotation, mention in evidence.get("entity_mentions", []):
            if not (
                span.start_codepoint <= int(mention["start_codepoint"])
                and int(mention["end_codepoint"]) <= span.end_codepoint
            ):
                continue
            if mention.get("participant_id"):
                values.add(f"participant:{mention['participant_id']}")
            else:
                normalized = normalize_identity_text(str(mention.get("text", "")))
                values.add(f"surface:{mention.get('entity_type')}:{normalized}")
        return values

    def _span_srl(
        self,
        proposition: dict[str, Any],
        evidence: dict[str, Any],
    ) -> set[str] | None:
        parser = evidence.get("parser")
        if not parser:
            return None
        span = proposition["span"]
        parser_tokens = {token.get("id"): token for token in parser.get("tokens", [])}
        ids = {
            token_id
            for token_id, token in parser_tokens.items()
            if span.start_codepoint <= int(token.get("start_codepoint", -1))
            and int(token.get("end_codepoint", span.end_codepoint + 1)) <= span.end_codepoint
        }
        signatures = set()
        for frame in parser.get("semantic_roles", []):
            if frame.get("predicate_token_id") not in ids:
                continue
            predicate = parser_tokens.get(frame.get("predicate_token_id"), {})
            for argument in frame.get("arguments", []):
                argument_token = parser_tokens.get(argument.get("token_id"), {})
                signatures.add(
                    f"{normalize_identity_text(str(predicate.get('text', '')))}:"
                    f"{argument.get('role')}:"
                    f"{normalize_identity_text(str(argument_token.get('text', '')))}"
                )
        return signatures

    @staticmethod
    def _jaccard(left: set[str], right: set[str]) -> float:
        if not left and not right:
            return 1.0
        union = left | right
        return len(left & right) / len(union) if union else 0.0

    @staticmethod
    def _cosine(left: np.ndarray, right: np.ndarray) -> float | None:
        if left.shape != right.shape or left.ndim != 1:
            return None
        denominator = float(np.linalg.norm(left) * np.linalg.norm(right))
        if denominator == 0 or not math.isfinite(denominator):
            return None
        value = float(np.dot(left, right) / denominator)
        return max(-1.0, min(1.0, value)) if math.isfinite(value) else None

    @staticmethod
    def _resolve_message_local_date(message: Message | _MessageRef) -> tuple[date | None, str]:
        if message.source_timezone_assumption is not None:
            return None, "unknown_timezone"
        raw_local = (message.source_local_timestamp or "").strip()
        if not raw_local or float(message.resolution_confidence or 0.0) < 1.0:
            return None, "unknown_timezone"
        try:
            parsed = datetime.fromisoformat(raw_local.replace("Z", "+00:00"))
        except ValueError:
            return None, "unknown_timezone"
        if parsed.tzinfo is None:
            return None, "unknown_timezone"
        return parsed.date(), "resolved_from_source_local_date"

    @staticmethod
    def _token_signature(token: dict[str, Any] | None) -> dict[str, Any] | None:
        if not token:
            return None
        return {
            "text": token.get("text"),
            "lemma": token.get("lemma"),
            "upos": token.get("upos"),
            "grammemes": sorted(token.get("grammemes", [])),
        }

    @staticmethod
    def _parser_token_signature(token: dict[str, Any] | None) -> dict[str, Any] | None:
        if not token:
            return None
        return {
            "text": token.get("text"),
            "lemma": token.get("lemma"),
            "upos": token.get("upos"),
        }

    def _propositions(self, foundation_run_id: str) -> list[dict[str, Any]]:
        foundation = self.session.get(AnalysisRun, foundation_run_id)
        if foundation is None:
            raise LookupError("deterministic foundation run not found")
        snapshot = self.session.get(CorpusSnapshot, foundation.snapshot_id)
        if snapshot is None:
            raise LookupError("corpus snapshot not found")
        statement = (
            select(
                PropositionMention.id,
                PropositionMention.normalized_text,
                PropositionMention.language,
                PropositionMention.proposition_type,
                Annotation.id,
                Annotation.evidence,
                Annotation.provenance,
                Annotation.run_id,
                Span.start_codepoint,
                Span.end_codepoint,
                MessageRevision.id,
                MessageRevision.text,
                MessageRevision.language,
                MessageRevision.message_id,
                Message.id,
                Message.conversation_id,
                Message.resolved_timestamp,
                Message.source_timezone_assumption,
                Message.source_local_timestamp,
                Message.resolution_confidence,
            )
            .join(Annotation, Annotation.id == PropositionMention.annotation_id)
            .join(Span, Span.id == PropositionMention.span_id)
            .join(Utterance, Utterance.id == PropositionMention.utterance_id)
            .join(MessageRevision, MessageRevision.id == Utterance.revision_id)
            .join(Message, Message.id == MessageRevision.message_id)
            .join(Conversation, Conversation.id == Message.conversation_id)
            .join(
                SnapshotMessageRevision,
                and_(
                    SnapshotMessageRevision.message_id == Message.id,
                    SnapshotMessageRevision.revision_id == MessageRevision.id,
                    SnapshotMessageRevision.snapshot_id == snapshot.id,
                ),
            )
            .where(
                Annotation.run_id == foundation_run_id,
                Annotation.snapshot_id == snapshot.id,
                Conversation.corpus_id == snapshot.corpus_id,
                MessageRevision.message_id == Message.id,
            )
            .order_by(
                Message.resolved_timestamp,
                Message.id,
                Span.start_codepoint,
                PropositionMention.id,
            )
            .execution_options(yield_per=STREAM_BATCH)
        )
        output: list[dict[str, Any]] = []
        for row in self.session.execute(statement):
            (
                proposition_id,
                normalized_text,
                proposition_language,
                proposition_type,
                annotation_id,
                annotation_evidence,
                annotation_provenance,
                annotation_run_id,
                start_codepoint,
                end_codepoint,
                revision_id,
                revision_text,
                revision_language,
                revision_message_id,
                message_id,
                conversation_id,
                resolved_timestamp,
                source_timezone_assumption,
                source_local_timestamp,
                resolution_confidence,
            ) = row
            output.append(
                {
                    "proposition": _PropositionRef(
                        id=proposition_id,
                        normalized_text=normalized_text,
                        language=proposition_language,
                        proposition_type=proposition_type,
                    ),
                    "annotation": _AnnotationRef(
                        id=annotation_id,
                        evidence=list(annotation_evidence or []),
                        provenance=dict(annotation_provenance or {}),
                        run_id=annotation_run_id,
                    ),
                    "span": _SpanRef(
                        start_codepoint=start_codepoint,
                        end_codepoint=end_codepoint,
                    ),
                    "revision": _RevisionRef(
                        id=revision_id,
                        text=revision_text,
                        language=revision_language,
                        message_id=revision_message_id,
                    ),
                    "message": _MessageRef(
                        id=message_id,
                        conversation_id=conversation_id,
                        resolved_timestamp=resolved_timestamp,
                        source_timezone_assumption=source_timezone_assumption,
                        source_local_timestamp=source_local_timestamp,
                        resolution_confidence=resolution_confidence,
                    ),
                }
            )
        return output

    def _tasks(self, run_id: str) -> dict[str, AnalysisTask]:
        return {
            task.task_key: task
            for task in self.session.scalars(
                select(AnalysisTask).where(AnalysisTask.run_id == run_id)
            )
        }

    def _run(self, run_id: str, *, expected_type: str | None = None) -> AnalysisRun:
        run = self.session.get(AnalysisRun, run_id)
        if run is None:
            raise LookupError("analysis run not found")
        if expected_type is not None and run.run_type != expected_type:
            raise ValueError(f"analysis run must be {expected_type}")
        return run

    def _latest_run(self, snapshot_id: str, run_type: str) -> AnalysisRun | None:
        return self.session.scalar(
            select(AnalysisRun)
            .where(
                AnalysisRun.snapshot_id == snapshot_id,
                AnalysisRun.run_type == run_type,
                AnalysisRun.status == "completed",
            )
            .order_by(
                AnalysisRun.completed_at.desc().nulls_last(),
                AnalysisRun.created_at.desc(),
                AnalysisRun.id.desc(),
            )
        )

    def _dependency_run(
        self,
        snapshot_id: str,
        run_type: str,
        requested_run_id: str | None,
    ) -> AnalysisRun | None:
        if requested_run_id is None:
            return self._latest_run(snapshot_id, run_type)
        run = self._run(requested_run_id, expected_type=run_type)
        if run.snapshot_id != snapshot_id:
            raise ValueError(f"{run_type} run does not belong to the selected snapshot")
        if run.status != "completed":
            raise ValueError(f"{run_type} run must be completed")
        return run

    def _snapshot_for_corpus(self, corpus_id: str, snapshot_id: str) -> CorpusSnapshot:
        snapshot = self.session.get(CorpusSnapshot, snapshot_id)
        if snapshot is None:
            raise LookupError("corpus snapshot not found")
        if snapshot.corpus_id != corpus_id:
            raise ValueError("snapshot does not belong to the selected corpus")
        return snapshot

    def _latest_snapshot(self, corpus_id: str) -> CorpusSnapshot:
        snapshot = self.session.scalar(
            select(CorpusSnapshot)
            .where(CorpusSnapshot.corpus_id == corpus_id)
            .order_by(CorpusSnapshot.created_at.desc(), CorpusSnapshot.id.desc())
        )
        if snapshot is None:
            raise LookupError("corpus snapshot not found")
        return snapshot

from __future__ import annotations

import hashlib
import json
import math
import re
from collections import Counter, defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from itertools import permutations
from typing import Any, Literal

import numpy as np
from pydantic import BaseModel, Field
from scipy import sparse
from sklearn.decomposition import (
    NMF,
    LatentDirichletAllocation,
    MiniBatchDictionaryLearning,
    MiniBatchNMF,
)
from sklearn.feature_extraction.text import CountVectorizer, TfidfVectorizer
from sklearn.metrics import adjusted_rand_score, pairwise_distances
from sqlalchemy import and_, insert, or_, select
from sqlalchemy.orm import Session

from .analysis_resources import AnalysisResourceService
from .availability import AsOfSnapshot, SnapshotAvailability, snapshot_as_of, snapshot_availability
from .config import get_settings
from .feature_dependencies import FeatureDependencyRegistry, FeatureRequirement, FeatureResolution
from .fit_eligibility import (
    LAB_01_RECOVERY_REASON,
    computational_guard,
    eligibility_check,
    optimization_diagnostics,
    recovery_gated_fit_eligibility,
)
from .hypothesis_families import (
    HypothesisFamily,
    HypothesisMember,
    adjust_family_p_values,
    correction_spec,
    discovery_only_family,
    make_hypothesis_family,
)
from .models import (
    AnalysisRun,
    AnalysisTask,
    AnalyticalArtifact,
    Conversation,
    Corpus,
    CorpusSnapshot,
    DependencyFingerprint,
    DerivationEdge,
    FeatureSetManifest,
    Message,
    MessageFeature,
    MessageRevision,
    Participant,
    RecoveryReport,
    SegmentationRun,
    SnapshotMessageRevision,
    new_id,
)
from .object_store import ContentAddressedStore
from .observation import ObservationArtifacts, ObservationCompletenessService
from .payload_storage import ImmutablePayloadStorage
from .populations import PopulationManifestService, PopulationMember
from .recovery_bindings import validated_engine_recovery_binding
from .segmentation import SnapshotSegmentationService
from .specification_families import CHALLENGE, SpecificationFamilyService
from .validity import provisional_validity_report

ANALYSIS_VERSION = "semantic-state-dynamics@0.19.0"
SEMANTIC_WINDOW_POLICY_VERSION = "adjacent-calendar-months@0.1.0"
SEMANTIC_WINDOW_ELIGIBILITY_VERSION = "semantic-window-eligibility@0.3.0"
SEMANTIC_WINDOW_RECOVERY_ENGINE = "semantic_change_apd"
LATENT_STATE_RECOVERY_ENGINE = "hmm"
SEMANTIC_WINDOW_ELIGIBILITY_KEYS = (
    "minimum_occurrences",
    "minimum_distinct_messages",
    "minimum_distinct_participants",
)
SEMANTIC_WINDOW_BOUNDARY_FAMILY_VERSION = "semantic-window-boundary-family@0.1.0"
SEMANTIC_SPECIFICATION_FAMILY_VERSION = "semantic-change-window-family@0.3.0"
SEMANTIC_SPECIFICATION_ARTIFACT_VERSION = "0.3.0"
SEMANTIC_POPULATION_SELECTOR_VERSION = "semantic-state-population@0.1.0"
MAX_EXACT_SEMANTIC_PAIRS = 100_000
CHANGE_POINT_MIN_SEGMENT_LENGTH = 2
CHANGE_POINT_NULL_VERSION = "calendar-block-permutation@0.1.0"
CHANGE_POINT_NULL_BLOCK_SIZE = 2
CHANGE_POINT_LOCATION_BOOTSTRAP_DRAWS = 199
CHANGE_POINT_LOCATION_SEED_OFFSET = 10_000
TOPIC_BASE_RANDOM_STATE = 42
TOPIC_SEED_STABILITY_SEEDS = (11, 29, 47)
TOPIC_BOOTSTRAP_SEEDS = (101, 211, 307)
STATE_COMPARISON_INITIALIZATION_SEEDS = (11, 29, 47, 83)
STATE_BOOTSTRAP_SEEDS = (401, 503, 607)
STATE_BOOTSTRAP_BLOCK_SIZE = 2
STATE_FEATURES = (
    "message_count",
    "question_rate",
    "reply_rate",
    "participant_entropy",
    "mean_length",
)
SEMANTIC_TOKEN_PATTERN = r"(?u)\b[а-яёa-z][а-яёa-z]+\b"
SCALAR_SCAN_BATCH = 500
CORE_INSERT_BATCH = 1000
ONLINE_TOPIC_VERSION = "minibatch-nmf-online-dictionary@0.1.0"


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


@dataclass(frozen=True, slots=True)
class SemanticScanMessage:
    id: str
    conversation_id: str
    sender_id: str | None
    resolved_timestamp: datetime
    source_timezone_assumption: str | None
    reply_to_external_id: str | None


@dataclass(frozen=True, slots=True)
class SemanticScanRevision:
    id: str
    text: str


SemanticScanRow = tuple[SemanticScanMessage, SemanticScanRevision]


def _core_insert(session: Session, model: Any, rows: list[dict[str, Any]]) -> None:
    if not rows:
        return
    stamped_at = datetime.now(UTC)
    prepared = []
    for row in rows:
        item = dict(row)
        item.setdefault("id", new_id())
        item.setdefault("created_at", stamped_at)
        prepared.append(item)
    for start in range(0, len(prepared), CORE_INSERT_BATCH):
        session.execute(insert(model), prepared[start : start + CORE_INSERT_BATCH])


def load_semantic_snapshot_rows(
    session: Session,
    *,
    corpus_id: str,
    snapshot_id: str,
    batch_size: int = SCALAR_SCAN_BATCH,
) -> list[SemanticScanRow]:
    """Batched scalar scan with composite ownership and zero raw_metadata reads."""
    if batch_size < 1:
        raise ValueError("batch_size must be positive")
    rows: list[SemanticScanRow] = []
    cursor_timestamp: datetime | None = None
    cursor_id: str | None = None
    while True:
        statement = (
            select(
                Message.id,
                Message.conversation_id,
                Participant.id,
                Message.resolved_timestamp,
                Message.source_timezone_assumption,
                Message.reply_to_external_id,
                MessageRevision.id,
                MessageRevision.text,
                MessageRevision.message_id,
            )
            .select_from(Message)
            .join(
                SnapshotMessageRevision,
                and_(
                    SnapshotMessageRevision.message_id == Message.id,
                    SnapshotMessageRevision.snapshot_id == snapshot_id,
                ),
            )
            .join(
                MessageRevision,
                MessageRevision.id == SnapshotMessageRevision.revision_id,
            )
            .join(Conversation, Conversation.id == Message.conversation_id)
            .outerjoin(
                Participant,
                and_(
                    Participant.id == Message.sender_id,
                    Participant.corpus_id == corpus_id,
                ),
            )
            .where(
                Conversation.corpus_id == corpus_id,
                MessageRevision.message_id == Message.id,
                MessageRevision.text != "",
            )
            .order_by(Message.resolved_timestamp, Message.id)
            .limit(batch_size)
        )
        if cursor_timestamp is not None and cursor_id is not None:
            statement = statement.where(
                or_(
                    Message.resolved_timestamp > cursor_timestamp,
                    and_(
                        Message.resolved_timestamp == cursor_timestamp,
                        Message.id > cursor_id,
                    ),
                )
            )
        batch = session.execute(statement).all()
        if not batch:
            break
        for (
            message_id,
            conversation_id,
            sender_id,
            resolved_timestamp,
            source_timezone_assumption,
            reply_to_external_id,
            revision_id,
            text,
            revision_message_id,
        ) in batch:
            if revision_message_id != message_id:
                continue
            rows.append(
                (
                    SemanticScanMessage(
                        id=message_id,
                        conversation_id=conversation_id,
                        sender_id=sender_id,
                        resolved_timestamp=_as_utc(resolved_timestamp),
                        source_timezone_assumption=source_timezone_assumption,
                        reply_to_external_id=reply_to_external_id,
                    ),
                    SemanticScanRevision(id=revision_id, text=text),
                )
            )
        last = batch[-1]
        cursor_timestamp = last[3]
        cursor_id = last[0]
        if len(batch) < batch_size:
            break
    return rows


def scalar_rows_from_orm(
    session: Session,
    corpus_id: str,
    orm_rows: Sequence[tuple[Message, MessageRevision]],
) -> list[SemanticScanRow]:
    """Project as-of ORM rows onto scalars without reading Message.raw_metadata."""
    participant_ids = set(
        session.scalars(select(Participant.id).where(Participant.corpus_id == corpus_id))
    )
    conversation_ids = set(
        session.scalars(select(Conversation.id).where(Conversation.corpus_id == corpus_id))
    )
    output: list[SemanticScanRow] = []
    for message, revision in orm_rows:
        if revision.message_id != message.id:
            continue
        if message.conversation_id not in conversation_ids:
            continue
        sender_id = message.sender_id if message.sender_id in participant_ids else None
        output.append(
            (
                SemanticScanMessage(
                    id=message.id,
                    conversation_id=message.conversation_id,
                    sender_id=sender_id,
                    resolved_timestamp=_as_utc(message.resolved_timestamp),
                    source_timezone_assumption=message.source_timezone_assumption,
                    reply_to_external_id=message.reply_to_external_id,
                ),
                SemanticScanRevision(id=revision.id, text=revision.text),
            )
        )
    return output


def exact_two_pass_document_frequency(
    documents: Sequence[str],
    *,
    min_df: int = 2,
    token_pattern: str = SEMANTIC_TOKEN_PATTERN,
) -> tuple[sparse.csr_matrix, dict[str, int], np.ndarray]:
    """Pass 1 counts DF; pass 2 keeps terms with DF >= min_df."""
    counter = CountVectorizer(token_pattern=token_pattern, min_df=1)
    raw_counts = counter.fit_transform(documents).tocsr()
    document_frequency = np.asarray((raw_counts > 0).sum(axis=0)).ravel()
    names = counter.get_feature_names_out()
    kept = [
        str(name)
        for name, frequency in zip(names, document_frequency, strict=True)
        if int(frequency) >= min_df
    ]
    if not kept:
        raise ValueError("empty vocabulary after min_df")
    vocabulary = {term: index for index, term in enumerate(kept)}
    filtered = CountVectorizer(token_pattern=token_pattern, vocabulary=vocabulary)
    matrix = filtered.fit_transform(documents).tocsr()
    kept_df = np.asarray((matrix > 0).sum(axis=0)).ravel()
    return matrix, vocabulary, kept_df


def _dense_vector_block(vectors: Sequence[Any]) -> np.ndarray:
    if not vectors:
        return np.zeros((0, 0), dtype=float)
    first = vectors[0]
    if sparse.issparse(first):
        return sparse.vstack([item.tocsr() for item in vectors], format="csr").toarray()
    return np.asarray(vectors, dtype=float)


def fit_sparse_tfidf_two_pass(
    documents: Sequence[str],
    *,
    min_df: int = 2,
    token_pattern: str = SEMANTIC_TOKEN_PATTERN,
) -> tuple[sparse.csr_matrix, TfidfVectorizer]:
    """Exact two-pass DF followed by sparse CSR TF-IDF on the frozen vocabulary."""
    _counts, vocabulary, _df = exact_two_pass_document_frequency(
        documents,
        min_df=min_df,
        token_pattern=token_pattern,
    )
    vectorizer = TfidfVectorizer(token_pattern=token_pattern, vocabulary=vocabulary)
    matrix = vectorizer.fit_transform(documents).tocsr()
    return matrix, vectorizer


def fit_online_nmf_topics(
    documents: Sequence[str],
    *,
    topic_count: int,
    batch_size: int = 256,
    random_state: int = TOPIC_BASE_RANDOM_STATE,
    method: Literal["minibatch_nmf", "online_dictionary"] = "minibatch_nmf",
) -> dict[str, Any]:
    """Opt-in large-N topic helper. Frequent Directions is never used for NMF."""
    if topic_count < 1:
        raise ValueError("topic_count must be positive")
    if batch_size < 1:
        raise ValueError("batch_size must be positive")
    try:
        matrix, vectorizer = fit_sparse_tfidf_two_pass(documents, min_df=2)
    except ValueError:
        return {
            "status": "unavailable",
            "reason": "insufficient_vocabulary",
            "version": ONLINE_TOPIC_VERSION,
            "method": method,
            "frequent_directions": "forbidden_for_nmf",
        }
    if matrix.shape[1] < topic_count or matrix.shape[0] < topic_count:
        return {
            "status": "unavailable",
            "reason": "insufficient_documents_or_vocabulary_for_topic_count",
            "version": ONLINE_TOPIC_VERSION,
            "method": method,
            "frequent_directions": "forbidden_for_nmf",
        }
    if method == "minibatch_nmf":
        model: MiniBatchNMF | MiniBatchDictionaryLearning = MiniBatchNMF(
            n_components=topic_count,
            random_state=random_state,
            batch_size=batch_size,
            max_iter=200,
        )
    elif method == "online_dictionary":
        model = MiniBatchDictionaryLearning(
            n_components=topic_count,
            random_state=random_state,
            batch_size=batch_size,
            shuffle=False,
            positive_dict=True,
            positive_code=True,
            max_iter=200,
        )
    else:
        raise ValueError("method must be minibatch_nmf or online_dictionary")
    for start in range(0, matrix.shape[0], batch_size):
        model.partial_fit(matrix[start : start + batch_size])
    components = np.asarray(model.components_, dtype=float)
    weights = np.asarray(model.transform(matrix), dtype=float)
    names = vectorizer.get_feature_names_out()
    topics = []
    for topic_id in range(topic_count):
        top = components[topic_id].argsort()[::-1][:8]
        topics.append(
            {
                "topic_id": topic_id,
                "terms": [str(names[index]) for index in top],
            }
        )
    return {
        "status": "available",
        "version": ONLINE_TOPIC_VERSION,
        "method": method,
        "topic_count": topic_count,
        "batch_size": batch_size,
        "random_state": random_state,
        "document_order": "input_chronological_or_caller_declared",
        "objective": (
            "stationary_point_of_nonconvex_objective_under_declared_order_and_seed"
        ),
        "frequent_directions": "forbidden_for_nmf",
        "registered_path": False,
        "topics": topics,
        "assignments": weights.argmax(axis=1).tolist(),
        "fit_document_count": int(matrix.shape[0]),
    }


class TopicReliabilityReport(BaseModel):
    schema_version: str = Field(
        default="hetaira.topic-reliability-report.v2",
        serialization_alias="schema",
    )
    status: Literal["available", "partial", "unavailable"]
    scientific_status: Literal["diagnostic_only"] = "diagnostic_only"
    scientific_reason: str = "LAB-01_recovery_contract_not_evaluated"
    training_history_policy: str
    seed_stability: dict[str, Any] = Field(default_factory=dict)
    bootstrap_stability: dict[str, Any] = Field(default_factory=dict)
    topic_count_sensitivity: dict[str, Any] = Field(default_factory=dict)
    preprocessing_sensitivity: dict[str, Any] = Field(default_factory=dict)
    method_disagreement: dict[str, Any] = Field(default_factory=dict)
    coverage: dict[str, int] = Field(default_factory=dict)
    failures: list[dict[str, Any]] = Field(default_factory=list)


class SemanticStateService:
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

    @staticmethod
    def _semantic_window_family_configuration(
        raw: dict[str, Any] | None,
    ) -> dict[str, Any]:
        raw = raw or {}
        rolling = raw.get("rolling_window_months")
        occurrence_target = raw.get("occurrence_balanced_target_occurrences")
        if rolling is not None and (
            isinstance(rolling, bool) or not isinstance(rolling, int) or rolling < 2
        ):
            raise ValueError("rolling_window_months must be an integer >= 2")
        if occurrence_target is not None and (
            isinstance(occurrence_target, bool)
            or not isinstance(occurrence_target, int)
            or occurrence_target < 1
        ):
            raise ValueError(
                "occurrence_balanced_target_occurrences must be a positive integer"
            )
        identity = {
            "schema": "hetaira.semantic-window-boundary-family.v1",
            "version": SEMANTIC_WINDOW_BOUNDARY_FAMILY_VERSION,
            "selection_stage": "pre_effect_evaluation",
            "automatic_fallback": False,
            "outcome_dependent_selection": "forbidden",
            "members": {
                "adjacent_calendar_months": {
                    "status": "enabled",
                    "construction": "adjacent_complete_calendar_month_labels",
                    "step_months": 1,
                },
                "calendar_quarters": {
                    "status": "enabled",
                    "construction": "calendar_year_quarters_from_resolved_month_labels",
                },
                "rolling_calendar_windows": {
                    "status": "enabled" if rolling is not None else "unavailable",
                    "construction": "contiguous_calendar_months_sliding_by_one_month",
                    "window_width_months": rolling,
                    "reason": (
                        None if rolling is not None else "rolling_window_width_not_predeclared"
                    ),
                },
                "occurrence_balanced_windows": {
                    "status": "enabled" if occurrence_target is not None else "unavailable",
                    "construction": (
                        "per_term_greedy_nonoverlapping_message_boundary_windows_closed_at_or_"
                        "after_frozen_occurrence_target"
                    ),
                    "target_occurrences_per_window": occurrence_target,
                    "boundary_granularity": "message",
                    "target_semantics": (
                        "minimum_occurrences_per_complete_window_at_message_boundary"
                    ),
                    "future_informed_balancing": "forbidden_for_predictive_as_of",
                    "reason": (
                        None
                        if occurrence_target is not None
                        else "occurrence_target_not_predeclared"
                    ),
                },
            },
        }
        content_hash = hashlib.sha256(
            json.dumps(identity, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        return {**identity, "content_hash": content_hash}

    @staticmethod
    def _unavailable_semantic_window_eligibility_policy() -> dict[str, Any]:
        return {
            "schema": "hetaira.semantic-window-eligibility.v3",
            "version": SEMANTIC_WINDOW_ELIGIBILITY_VERSION,
            "status": "unavailable",
            "required_contract": "LAB-01",
            "application_unit": "term_with_independent_left_and_right_window_checks",
            "independent_window_checks": True,
            "failure_policy": "term_specification_unavailable",
            "thresholds": {key: None for key in SEMANTIC_WINDOW_ELIGIBILITY_KEYS},
            "reason": "LAB-01_held_out_semantic_APD_recovery_not_bound",
        }

    def _semantic_window_eligibility_policy(
        self,
        corpus_id: str,
        recovery_report_id: str | None,
    ) -> dict[str, Any]:
        if recovery_report_id is None:
            return self._unavailable_semantic_window_eligibility_policy()
        report = self.session.get(RecoveryReport, recovery_report_id)
        if report is None:
            raise LookupError("semantic-window recovery report not found")
        if report.corpus_id != corpus_id:
            raise ValueError("semantic-window recovery report belongs to a different corpus")
        if report.engine != SEMANTIC_WINDOW_RECOVERY_ENGINE:
            raise ValueError("semantic-window recovery report targets a different engine")
        if report.report_kind != "held_out_manifest_evaluation":
            raise ValueError(
                "semantic-window eligibility requires a held_out_manifest_evaluation report"
            )
        if report.manifest_role != "HELD_OUT_EVALUATION":
            raise ValueError("semantic-window recovery report is not held-out evidence")
        if (
            report.evidence_status != "held_out_manifest_passed"
            or report.contract_evaluation.get("status") != "passed_for_held_out_manifest"
        ):
            raise ValueError("semantic-window recovery report did not pass its held-out manifest")
        development_grid = report.interpretation_scope.get("development_grid")
        if (
            not isinstance(development_grid, dict)
            or development_grid.get("coverage_status") != "complete"
        ):
            raise ValueError(
                "semantic-window recovery report requires a complete development scenario grid"
            )
        contract_id = report.contract_evaluation.get("recovery_contract_report_id")
        contract_hash = report.contract_evaluation.get("recovery_contract_hash")
        held_out_manifest_hash = report.contract_evaluation.get("held_out_manifest_hash")
        if not all(
            isinstance(value, str) and value
            for value in (contract_id, contract_hash, held_out_manifest_hash)
        ):
            raise ValueError("semantic-window recovery report is missing frozen contract identity")
        contract = self.session.get(RecoveryReport, contract_id)
        if contract is None:
            raise LookupError("semantic-window recovery contract report not found")
        if (
            contract.corpus_id != corpus_id
            or contract.report_kind != "recovery_contract"
            or contract.engine != SEMANTIC_WINDOW_RECOVERY_ENGINE
            or contract.evidence_status != "frozen_development_contract"
        ):
            raise ValueError(
                "semantic-window recovery contract is not valid frozen development evidence"
            )
        if contract.content_hash != contract_hash or contract.id not in report.source_report_ids:
            raise ValueError(
                "semantic-window recovery contract identity does not match held-out evidence"
            )
        contract_grid = contract.interpretation_scope.get("development_grid")
        if (
            not isinstance(contract_grid, dict)
            or contract_grid.get("content_hash") != development_grid.get("content_hash")
        ):
            raise ValueError(
                "semantic-window held-out report development grid does not match its contract"
            )
        contract_manifest = contract.interpretation_scope.get("held_out_manifest")
        if (
            not isinstance(contract_manifest, dict)
            or contract_manifest.get("content_hash") != held_out_manifest_hash
        ):
            raise ValueError(
                "semantic-window held-out manifest identity does not match its contract"
            )
        if contract.sample_eligibility_rules != report.sample_eligibility_rules:
            raise ValueError(
                "semantic-window held-out report changed frozen sample eligibility rules"
            )
        rules = report.sample_eligibility_rules
        if set(rules) != set(SEMANTIC_WINDOW_ELIGIBILITY_KEYS):
            raise ValueError(
                "semantic-window recovery contract must define exactly the three "
                "SEM-01 support minima"
            )
        thresholds: dict[str, int] = {}
        for key in SEMANTIC_WINDOW_ELIGIBILITY_KEYS:
            rule = rules.get(key)
            if not isinstance(rule, dict) or rule.get("operator") != ">=":
                raise ValueError(f"semantic-window support rule {key} must use >=")
            value = rule.get("value")
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not float(value).is_integer()
                or float(value) < 1
            ):
                raise ValueError(f"semantic-window support rule {key} must be a positive integer")
            thresholds[key] = int(value)
        return {
            "schema": "hetaira.semantic-window-eligibility.v3",
            "version": SEMANTIC_WINDOW_ELIGIBILITY_VERSION,
            "status": "available",
            "required_contract": "LAB-01",
            "application_unit": "term_with_independent_left_and_right_window_checks",
            "independent_window_checks": True,
            "failure_policy": "term_specification_unavailable",
            "thresholds": thresholds,
            "reason": None,
            "selection_data_role": contract.interpretation_scope.get("selection_data_role"),
            "threshold_origin": contract.interpretation_scope.get("threshold_origin"),
            "recovery_report_id": report.id,
            "recovery_report_hash": report.content_hash,
            "recovery_contract_report_id": contract.id,
            "recovery_contract_hash": contract.content_hash,
            "held_out_manifest_hash": held_out_manifest_hash,
            "held_out_evaluation_status": report.evidence_status,
            "development_grid_hash": development_grid.get("content_hash"),
        }

    def _engine_recovery_binding(
        self,
        corpus_id: str,
        recovery_report_id: str | None,
        *,
        engine: str,
    ) -> dict[str, Any]:
        return validated_engine_recovery_binding(
            self.session,
            corpus_id,
            recovery_report_id,
            engine=engine,
        )

    @staticmethod
    def _production_recovery_eligibility(
        binding: dict[str, Any],
        observations: dict[str, Any],
    ) -> dict[str, Any]:
        if binding.get("status") != "bound":
            return {
                "status": "unavailable",
                "required_contract": "LAB-01",
                "reason": binding.get("reason") or LAB_01_RECOVERY_REASON,
                "engine": binding.get("engine"),
                "sample_eligibility_checks": {},
            }
        rules = binding.get("sample_eligibility_rules")
        if not isinstance(rules, dict) or not rules:
            return {
                "status": "unavailable",
                "required_contract": "LAB-01",
                "reason": "frozen_sample_eligibility_rules_missing",
                "engine": binding.get("engine"),
                "sample_eligibility_checks": {},
            }
        checks: dict[str, dict[str, Any]] = {}
        for name, specification in sorted(rules.items()):
            observed = observations.get(name)
            operator = specification.get("operator") if isinstance(specification, dict) else None
            requirement = specification.get("value") if isinstance(specification, dict) else None
            if (
                isinstance(observed, bool)
                or not isinstance(observed, (int, float))
                or isinstance(requirement, bool)
                or not isinstance(requirement, (int, float))
            ):
                checks[name] = {
                    "status": "unavailable",
                    "observed": observed,
                    "operator": operator,
                    "requirement": requirement,
                    "reason": "numeric_production_observation_or_requirement_unavailable",
                }
                continue
            if operator == ">=":
                passed = float(observed) >= float(requirement)
            elif operator == "<=":
                passed = float(observed) <= float(requirement)
            else:
                checks[name] = {
                    "status": "unavailable",
                    "observed": float(observed),
                    "operator": operator,
                    "requirement": float(requirement),
                    "reason": "unsupported_threshold_operator",
                }
                continue
            checks[name] = {
                "status": "passed" if passed else "failed",
                "observed": float(observed),
                "operator": operator,
                "requirement": float(requirement),
                "reason": None,
            }
        statuses = {item["status"] for item in checks.values()}
        if "unavailable" in statuses:
            status = "unavailable"
            reason = "frozen_sample_eligibility_rules_not_observable_in_production"
        elif "failed" in statuses:
            status = "failed"
            reason = "frozen_sample_eligibility_rules_failed"
        else:
            status = "passed"
            reason = None
        return {
            "status": status,
            "required_contract": "LAB-01",
            "reason": reason,
            "engine": binding.get("engine"),
            "sample_eligibility_checks": checks,
            "recovery_report_id": binding.get("recovery_report_id"),
            "recovery_report_hash": binding.get("recovery_report_hash"),
            "recovery_contract_report_id": binding.get("recovery_contract_report_id"),
            "recovery_contract_hash": binding.get("recovery_contract_hash"),
            "held_out_manifest_hash": binding.get("held_out_manifest_hash"),
            "development_grid_hash": binding.get("development_grid_hash"),
            "interpretation_scope": binding.get("interpretation_scope"),
        }

    def build(
        self,
        corpus_id: str,
        *,
        snapshot_id: str | None = None,
        segmentation_run_id: str | None = None,
        feature_requirement: FeatureRequirement | None = None,
        prediction_time: datetime | None = None,
        semantic_window_recovery_report_id: str | None = None,
        latent_state_recovery_report_id: str | None = None,
        window_sensitivity: dict[str, Any] | None = None,
    ) -> AnalyticalArtifact:
        corpus = self.session.get(Corpus, corpus_id)
        if corpus is None:
            raise LookupError("corpus not found")
        selected_segmentation = (
            self.session.get(SegmentationRun, segmentation_run_id)
            if segmentation_run_id is not None
            else None
        )
        if segmentation_run_id is not None and selected_segmentation is None:
            raise LookupError("segmentation run not found")
        resolved_snapshot_id = snapshot_id or (
            selected_segmentation.snapshot_id if selected_segmentation is not None else None
        )
        snapshot = (
            self.session.get(CorpusSnapshot, resolved_snapshot_id)
            if resolved_snapshot_id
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
        segmentation = SnapshotSegmentationService(self.session).resolve(
            corpus_id,
            snapshot.id,
            run_id=segmentation_run_id,
        )
        segmentation_dependency = self._segmentation_dependency(segmentation)
        semantic_window_eligibility = self._semantic_window_eligibility_policy(
            corpus_id,
            semantic_window_recovery_report_id,
        )
        latent_state_recovery = self._engine_recovery_binding(
            corpus_id,
            latent_state_recovery_report_id,
            engine=LATENT_STATE_RECOVERY_ENGINE,
        )
        semantic_window_family = self._semantic_window_family_configuration(window_sensitivity)
        resource_preflight = AnalysisResourceService(self.session).require_allowed(
            snapshot, "semantic-state-dynamics"
        )
        source_availability = snapshot_availability(self.session, snapshot.id)
        as_of = (
            snapshot_as_of(self.session, snapshot.id, prediction_time)
            if prediction_time
            else None
        )
        rows = (
            scalar_rows_from_orm(self.session, corpus_id, as_of.rows)
            if as_of is not None
            else load_semantic_snapshot_rows(
                self.session,
                corpus_id=corpus_id,
                snapshot_id=snapshot.id,
            )
        )
        rows = [(message, revision) for message, revision in rows if revision.text != ""]
        temporal_scope = self._temporal_scope(rows, as_of, source_availability)
        effective_requirement = (
            feature_requirement.model_copy(update={"prediction_time": prediction_time})
            if feature_requirement is not None and prediction_time is not None
            else feature_requirement
        )
        resolution = (
            FeatureDependencyRegistry(self.session).resolve(
                snapshot.id,
                effective_requirement,
                required_revision_ids=(
                    [revision.id for _message, revision in rows]
                    if prediction_time is not None
                    else None
                ),
            )
            if effective_requirement
            else None
        )
        dependency_specification = (
            {
                "representation": "sentence_embedding",
                "requirement": effective_requirement.model_dump(mode="json"),
                "resolution": resolution.model_dump(mode="json"),
            }
            if effective_requirement
            else {"representation": "tfidf_context", "version": "sklearn-tfidf-v1"}
        )
        observation_artifacts = (
            {
                item.window.conversation_id: item
                for item in ObservationCompletenessService(self.session).build_snapshot(
                    corpus.id, snapshot_id=snapshot.id
                )
            }
            if prediction_time is None
            else {}
        )
        observation_dependency = {
            "mode": (
                "pinned_snapshot_observation_profiles"
                if prediction_time is None
                else "as_of_rows_only_full_snapshot_profiles_not_consumed"
            ),
            "profiles": {
                conversation_id: {
                    "profile_id": artifacts.profile.id,
                    "profile_hash": artifacts.profile.content_hash,
                    "observation_window_id": artifacts.window.id,
                    "observation_window_hash": artifacts.window.content_hash,
                }
                for conversation_id, artifacts in sorted(observation_artifacts.items())
            },
        }
        family_population = {
            "revision_ids": [revision.id for _message, revision in rows],
            "temporal_scope": temporal_scope,
            "feature_dependency": dependency_specification,
            "observation_coverage": observation_dependency,
        }
        documents = [revision.text for _message, revision in rows]
        months = [message.resolved_timestamp.strftime("%Y-%m") for message, _revision in rows]
        population_service = self._population_service()
        population_members = [
            PopulationMember(
                object_type="message_revision",
                object_id=message.id,
                revision_id=revision.id,
                conversation_id=message.conversation_id,
            )
            for message, revision in rows
        ]
        population_manifest = population_service.commit(
            snapshot_id=snapshot.id,
            selector=(
                "semantic_state_as_of_nonempty_message_revisions"
                if prediction_time is not None
                else "semantic_state_snapshot_nonempty_message_revisions"
            ),
            selector_version=SEMANTIC_POPULATION_SELECTOR_VERSION,
            members=population_members,
            exclusions=[],
            resolved_dependency_runs={},
        )
        population_dependency = {
            "id": population_manifest.id,
            "content_hash": population_manifest.content_hash,
            "population_hash": population_manifest.population_hash,
            "membership_object_hash": population_manifest.membership_object_hash,
            "exclusion_object_hash": population_manifest.exclusion_object_hash,
            "selector": population_manifest.selector,
            "selector_version": population_manifest.selector_version,
            "population_count": population_manifest.population_count,
            "exclusion_count": population_manifest.exclusion_count,
        }
        semantic_term_family = discovery_only_family(
            family_key="semantic-change-term-inference@2",
            population={
                **family_population,
                "descriptive_selector": "top_50_average_pairwise_cosine_distance",
                "window_policy": SEMANTIC_WINDOW_POLICY_VERSION,
            },
            selection_rule=(
                "no inferential semantic-term hypotheses are predeclared; displayed terms are "
                "selected after ranking observed context-distance effects"
            ),
            blocked_by=(
                "outcome_dependent_term_ranking_requires_registered_evaluation_family_or_"
                "selection_aware_null"
            ),
        )
        change_point_family = self._change_point_hypothesis_family(
            family_population,
            documents,
        )
        randomness_policy = {
            "topic_baseline_random_state": TOPIC_BASE_RANDOM_STATE,
            "topic_seed_stability": list(TOPIC_SEED_STABILITY_SEEDS),
            "topic_conversation_bootstrap": list(TOPIC_BOOTSTRAP_SEEDS),
            "change_point_monte_carlo": change_point_family.monte_carlo.model_dump(mode="json"),
            "change_point_location_bootstrap_draws": CHANGE_POINT_LOCATION_BOOTSTRAP_DRAWS,
            "change_point_location_seed_offset": CHANGE_POINT_LOCATION_SEED_OFFSET,
            "latent_state_initialization": list(STATE_COMPARISON_INITIALIZATION_SEEDS),
            "latent_state_bootstrap": list(STATE_BOOTSTRAP_SEEDS),
            "latent_state_bootstrap_block_size": STATE_BOOTSTRAP_BLOCK_SIZE,
        }
        representation_policy = {
            "representation": dependency_specification["representation"],
            "automatic_fallback": False,
            "requested_embedding_unavailable_policy": (
                "typed_unavailable_no_tfidf_substitution"
                if effective_requirement is not None
                else "not_applicable_explicit_tfidf_specification"
            ),
        }
        dependency_identity = {
            "schema": "hetaira.analysis-dependency-identity.v1",
            "snapshot": {
                "id": snapshot.id,
                "manifest_hash": snapshot.manifest_hash,
            },
            "feature": dependency_specification,
            "population": population_dependency,
            "segmentation": segmentation_dependency,
            "observation_coverage": observation_dependency,
            "semantic_window_eligibility": semantic_window_eligibility,
            "latent_state_recovery": latent_state_recovery,
            "codebook_dependency": None,
            "representation_policy": representation_policy,
            "randomness_policy": randomness_policy,
        }
        fingerprint = hashlib.sha256(
            json.dumps(
                {
                    "analysis_version": ANALYSIS_VERSION,
                    "dependency_identity": dependency_identity,
                    "semantic_window_policy": SEMANTIC_WINDOW_POLICY_VERSION,
                    "semantic_window_family": semantic_window_family,
                    "temporal_scope": temporal_scope,
                    "semantic_term_hypothesis_family_id": semantic_term_family.id,
                    "change_point_hypothesis_family_id": change_point_family.id,
                },
                sort_keys=True,
                separators=(",", ":"),
            ).encode()
        ).hexdigest()
        existing = self.session.scalar(
            select(AnalyticalArtifact).where(AnalyticalArtifact.fingerprint == fingerprint)
        )
        if existing:
            return existing
        temporal_scope = {
            **temporal_scope,
            "computed_at": datetime.now(UTC).isoformat(),
        }
        run = AnalysisRun(
            id=new_id(),
            snapshot_id=snapshot.id,
            run_type="semantic-state-dynamics",
            status="running",
            progress=0,
            started_at=datetime.now(UTC),
            configuration={
                "analysis_version": ANALYSIS_VERSION,
                "fingerprint": fingerprint,
                "dependency_identity": dependency_identity,
                "feature_dependency": dependency_specification,
                "observation_coverage": observation_dependency,
                "population_manifest": population_dependency,
                "segmentation_dependency": segmentation_dependency,
                "representation_policy": representation_policy,
                "randomness_policy": randomness_policy,
                "semantic_window_policy": SEMANTIC_WINDOW_POLICY_VERSION,
                "semantic_window_eligibility": semantic_window_eligibility,
                "latent_state_recovery": latent_state_recovery,
                "semantic_window_family": semantic_window_family,
                "temporal_scope": temporal_scope,
                "semantic_term_hypothesis_family": semantic_term_family.model_dump(mode="json"),
                "change_point_hypothesis_family": change_point_family.model_dump(mode="json"),
                "resource_preflight": resource_preflight,
            },
        )
        task = AnalysisTask(
            id=new_id(),
            run_id=run.id,
            task_key="semantic_state_models",
            status="running",
            progress=0,
            idempotency_key=fingerprint,
            checkpoint={},
        )
        self.session.add_all([run, task])
        self.session.flush()
        specification_family = self._register_semantic_window_family(
            corpus.id,
            run,
            population_manifest.id,
            semantic_window_eligibility,
            semantic_window_family,
        )
        fingerprint_rows = [
            {
                "id": new_id(),
                "task_id": task.id,
                "dependency_type": "snapshot_manifest",
                "dependency_key": snapshot.id,
                "fingerprint": snapshot.manifest_hash,
            },
            {
                "id": new_id(),
                "task_id": task.id,
                "dependency_type": "segmentation_run",
                "dependency_key": segmentation.id,
                "fingerprint": segmentation.fingerprint,
            },
        ]
        if semantic_window_eligibility["status"] == "available":
            fingerprint_rows.extend(
                [
                    {
                        "id": new_id(),
                        "task_id": task.id,
                        "dependency_type": "semantic_window_recovery_report",
                        "dependency_key": semantic_window_eligibility["recovery_report_id"],
                        "fingerprint": semantic_window_eligibility["recovery_report_hash"],
                    },
                    {
                        "id": new_id(),
                        "task_id": task.id,
                        "dependency_type": "semantic_window_recovery_contract",
                        "dependency_key": semantic_window_eligibility[
                            "recovery_contract_report_id"
                        ],
                        "fingerprint": semantic_window_eligibility["recovery_contract_hash"],
                    },
                ]
            )
        if latent_state_recovery["status"] == "bound":
            fingerprint_rows.extend(
                [
                    {
                        "id": new_id(),
                        "task_id": task.id,
                        "dependency_type": "latent_state_recovery_report",
                        "dependency_key": latent_state_recovery["recovery_report_id"],
                        "fingerprint": latent_state_recovery["recovery_report_hash"],
                    },
                    {
                        "id": new_id(),
                        "task_id": task.id,
                        "dependency_type": "latent_state_recovery_contract",
                        "dependency_key": latent_state_recovery["recovery_contract_report_id"],
                        "fingerprint": latent_state_recovery["recovery_contract_hash"],
                    },
                ]
            )
        fingerprint_rows.append(
            {
                "id": new_id(),
                "task_id": task.id,
                "dependency_type": "observation_coverage",
                "dependency_key": observation_dependency["mode"],
                "fingerprint": hashlib.sha256(
                    json.dumps(
                        observation_dependency, sort_keys=True, separators=(",", ":")
                    ).encode()
                ).hexdigest(),
            }
        )
        dependency_fingerprint = (
            resolution.content_hash
            if resolution and resolution.status == "resolved"
            else hashlib.sha256(
                json.dumps(
                    dependency_specification, sort_keys=True, separators=(",", ":")
                ).encode()
            ).hexdigest()
        )
        fingerprint_rows.append(
            {
                "id": new_id(),
                "task_id": task.id,
                "dependency_type": (
                    "feature_set_manifest"
                    if effective_requirement
                    else "representation_specification"
                ),
                "dependency_key": (
                    resolution.manifest_id
                    if resolution and resolution.manifest_id
                    else dependency_specification["representation"]
                ),
                "fingerprint": dependency_fingerprint,
            }
        )
        _core_insert(self.session, DependencyFingerprint, fingerprint_rows)
        topic = self._topic_challengers(
            documents,
            months,
            [message.conversation_id for message, _revision in rows],
        )
        topic["temporal_scope"] = self._fit_scope(temporal_scope)
        task.progress = 0.35
        task.checkpoint = {"stage": "topic_challengers", "documents": len(documents)}
        self.session.flush()
        semantic_change = self._semantic_change(
            snapshot.id,
            rows,
            documents,
            resolution,
            observation_artifacts=observation_artifacts,
            predictive_as_of=prediction_time is not None,
            eligibility_policy=semantic_window_eligibility,
            window_family=semantic_window_family,
        )
        semantic_change["specification_family"] = self._specification_family_payload(
            specification_family
        )
        semantic_change["temporal_scope"] = self._fit_scope(temporal_scope)
        semantic_change["hypothesis_family"] = semantic_term_family.model_dump(mode="json")
        semantic_change["inference_status"] = "unavailable"
        semantic_change["inference_reason"] = (
            "outcome_dependent_term_ranking_requires_registered_evaluation_family_or_"
            "selection_aware_null"
        )
        semantic_change["descriptive_only"] = True
        task.progress = 0.6
        temporal = self._temporal_observations(rows)
        calendar_temporal = self._temporal_observations(rows, include_calendar_gaps=True)
        change_points = self._change_point_report(
            calendar_temporal,
            topic,
            change_point_family,
        )
        change_points["temporal_scope"] = {
            **self._fit_scope(temporal_scope),
            "predictive_use": "RETROSPECTIVE_DETECTION_WITHIN_DECLARED_SUPPORT",
        }
        task.progress = 0.8
        state_model = (
            self._filtered_state_model(temporal, temporal_scope, latent_state_recovery)
            if prediction_time is not None
            else self._state_model(temporal, temporal_scope, latent_state_recovery)
        )
        payload = {
            "schema": "hetaira.semantic-state-dynamics.v1",
            "analysis_version": ANALYSIS_VERSION,
            "corpus_id": corpus.id,
            "snapshot_id": snapshot.id,
            "segmentation_dependency": segmentation_dependency,
            "temporal_scope": temporal_scope,
            "resolved_dependencies": dependency_specification,
            "dependency_identity": dependency_identity,
            "semantic_change": semantic_change,
            "specification_family_artifact": {
                "id": specification_family.id,
                "content_hash": specification_family.content_hash,
                "population_manifest_id": specification_family.population_manifest_id,
                "population_hash": specification_family.population_hash,
                "analysis_run_id": run.id,
                "baseline_run_identity_hash": specification_family.members[0][
                    "run_identity_hash"
                ],
            },
            "topic_challengers": topic,
            "change_points": change_points,
            "conversation_states": state_model,
            "epistemic_status": "descriptive_provisional",
            "guardrail": (
                "Themes, change points, semantic shifts, and latent states are competing "
                "analytical representations that require human interpretation and validation."
            ),
            "generated_at": datetime.now(UTC).isoformat(),
        }
        encoded = json.dumps(
            payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode()
        artifact = AnalyticalArtifact(
            id=new_id(),
            corpus_id=corpus.id,
            snapshot_id=snapshot.id,
            run_id=run.id,
            artifact_type="semantic-state-dynamics",
            analysis_version=ANALYSIS_VERSION,
            fingerprint=fingerprint,
            content_hash=hashlib.sha256(encoded).hexdigest(),
            payload=payload,
            validity_report=provisional_validity_report(
                run_id=run.id,
                execution_status="completed",
                unavailable_reasons=[
                    "semantic_state_artifact_not_independently_validated"
                ],
            ),
        )
        self.session.add(artifact)
        self.session.flush()
        _core_insert(
            self.session,
            DerivationEdge,
            [
                {
                    "id": new_id(),
                    "source_type": "population_manifest",
                    "source_id": population_manifest.id,
                    "target_type": "analytical_artifact",
                    "target_id": artifact.id,
                    "relation": "USES_POPULATION_MANIFEST",
                    "run_id": run.id,
                }
            ],
        )
        task.status = "completed"
        task.progress = 1
        task.checkpoint = {"artifact_id": artifact.id, "content_hash": artifact.content_hash}
        run.status = "completed"
        run.progress = 1
        run.completed_at = datetime.now(UTC)
        self.session.commit()
        return artifact

    @staticmethod
    def _segmentation_dependency(segmentation: SegmentationRun) -> dict[str, Any]:
        return {
            "run_id": segmentation.id,
            "fingerprint": segmentation.fingerprint,
            "algorithm": segmentation.algorithm,
            "configuration": segmentation.configuration,
            "legacy_provenance": segmentation.legacy_provenance,
            "status": segmentation.status,
        }

    def _register_semantic_window_family(
        self,
        corpus_id: str,
        run: AnalysisRun,
        population_manifest_id: str,
        eligibility_policy: dict[str, Any],
        window_family: dict[str, Any],
    ):
        requested_base = {
            "snapshot_id": run.snapshot_id,
            "run_type": run.run_type,
            "configuration": run.configuration,
        }
        family_members = window_family["members"]
        members = [
            {
                "member_id": "adjacent_calendar_months",
                "analysis_run_id": run.id,
                "specification": {
                    "window_policy": SEMANTIC_WINDOW_POLICY_VERSION,
                    "role": "baseline",
                    "fallback": False,
                    "boundary_family_hash": window_family["content_hash"],
                    "boundary_construction": family_members["adjacent_calendar_months"],
                    "output_path": "semantic_change.comparisons",
                },
                "effect_scale": "average_pairwise_cosine_distance",
            },
            {
                "member_id": "calendar_quarters",
                "analysis_run_id": run.id,
                "specification": {
                    "window_policy": "calendar-quarters",
                    "role": "sensitivity",
                    "fallback": False,
                    "boundary_family_hash": window_family["content_hash"],
                    "boundary_construction": family_members["calendar_quarters"],
                    "output_path": "semantic_change.sensitivity_specifications.calendar_quarters",
                },
                "effect_scale": "average_pairwise_cosine_distance",
            },
        ]
        rolling = family_members["rolling_calendar_windows"]
        if rolling["status"] == "enabled":
            members.append(
                {
                    "member_id": "rolling_calendar_windows",
                    "analysis_run_id": run.id,
                    "specification": {
                        "window_policy": "rolling-calendar-windows",
                        "role": "sensitivity",
                        "fallback": False,
                        "boundary_family_hash": window_family["content_hash"],
                        "boundary_construction": rolling,
                        "output_path": (
                            "semantic_change.sensitivity_specifications.rolling_calendar_windows"
                        ),
                    },
                    "effect_scale": "average_pairwise_cosine_distance",
                }
            )
        else:
            members.append(
                {
                    "member_id": "rolling_calendar_windows",
                    "status": "unavailable",
                    "reason": rolling["reason"],
                    "specification": {
                        "window_policy": "rolling-calendar-windows",
                        "role": "sensitivity",
                        "fallback": False,
                        "boundary_family_hash": window_family["content_hash"],
                        "boundary_construction": rolling,
                    },
                    "effect_scale": "average_pairwise_cosine_distance",
                    "requested_run_identity": requested_base,
                }
            )
        occurrence_balanced = family_members["occurrence_balanced_windows"]
        if occurrence_balanced["status"] == "enabled":
            members.append(
                {
                    "member_id": "occurrence_balanced_windows",
                    "analysis_run_id": run.id,
                    "specification": {
                        "window_policy": "occurrence-balanced-windows",
                        "role": "sensitivity",
                        "fallback": False,
                        "boundary_family_hash": window_family["content_hash"],
                        "boundary_construction": occurrence_balanced,
                        "output_path": (
                            "semantic_change.sensitivity_specifications."
                            "occurrence_balanced_windows"
                        ),
                    },
                    "effect_scale": "average_pairwise_cosine_distance",
                }
            )
        else:
            members.append(
                {
                    "member_id": "occurrence_balanced_windows",
                    "status": "unavailable",
                    "reason": occurrence_balanced["reason"],
                    "specification": {
                        "window_policy": "occurrence-balanced-windows",
                        "role": "sensitivity",
                        "fallback": False,
                        "boundary_family_hash": window_family["content_hash"],
                        "boundary_construction": occurrence_balanced,
                    },
                    "effect_scale": "average_pairwise_cosine_distance",
                    "requested_run_identity": requested_base,
                }
            )
        return SpecificationFamilyService(self.session).register_family(
            corpus_id,
            population_manifest_id=population_manifest_id,
            family_key="semantic-change-window-family",
            family_version=SEMANTIC_SPECIFICATION_ARTIFACT_VERSION,
            manifest_role=CHALLENGE,
            estimand=(
                "within-conversation contextual message-proxy semantic change across "
                "predeclared calendar-window constructions"
            ),
            budget=4,
            dimensions={
                "window_policy": [
                    "adjacent_calendar_months",
                    "calendar_quarters",
                    "rolling_calendar_windows",
                    "occurrence_balanced_windows",
                ]
            },
            members=members,
            selection_policy={
                "baseline": "adjacent_calendar_months",
                "automatic_fallback": False,
                "outcome_dependent_selection": "forbidden",
                "boundary_family_version": window_family["version"],
                "boundary_family_hash": window_family["content_hash"],
                "boundary_construction_frozen_before_effect_evaluation": True,
                "support_eligibility_contract": (
                    "LAB-01_held_out_recovery_passed"
                    if eligibility_policy["status"] == "available"
                    else "LAB-01_held_out_recovery_not_bound"
                ),
                "support_thresholds": eligibility_policy["thresholds"],
                "support_policy_version": eligibility_policy["version"],
                "recovery_report_id": eligibility_policy.get("recovery_report_id"),
                "recovery_report_hash": eligibility_policy.get("recovery_report_hash"),
            },
            dependence_policy={
                "interpretation": "correlated_sensitivity_specifications",
                "replication_claim": "forbidden",
            },
            negative_control_policy={
                "status": "no_control_declared_for_symmetric_APD_window_estimand",
                "reason": (
                    "temporal reversal does not define a directional null for symmetric APD"
                ),
            },
        )

    @staticmethod
    def _specification_family_payload(family) -> dict[str, Any]:
        return {
            "id": SEMANTIC_SPECIFICATION_FAMILY_VERSION,
            "formal_contract": "LAB-02_registered",
            "manifest_role": family.manifest_role,
            "budget": family.budget,
            "fallback_policy": "none",
            "selection_policy": family.selection_policy,
            "dependence_policy": family.dependence_policy,
            "negative_control_policy": family.negative_control_policy,
            "members": [
                {
                    "id": member["member_id"],
                    "role": member["specification"].get("role", "sensitivity"),
                    "status": "active" if member["status"] == "bound" else "unavailable",
                    "reason": member.get("reason"),
                    "specification": member["specification"],
                }
                for member in family.members
            ],
        }

    def latest(
        self,
        corpus_id: str,
        *,
        artifact_id: str | None = None,
        run_id: str | None = None,
    ) -> AnalyticalArtifact | None:
        statement = select(AnalyticalArtifact).where(
            AnalyticalArtifact.corpus_id == corpus_id,
            AnalyticalArtifact.artifact_type == "semantic-state-dynamics",
        )
        if artifact_id:
            statement = statement.where(AnalyticalArtifact.id == artifact_id)
        if run_id:
            statement = statement.where(AnalyticalArtifact.run_id == run_id)
        return self.session.scalar(statement.order_by(AnalyticalArtifact.created_at.desc()))

    @staticmethod
    def _temporal_scope(
        rows: list[SemanticScanRow],
        as_of: AsOfSnapshot | None,
        source_availability: SnapshotAvailability,
    ) -> dict[str, Any]:
        if as_of is not None:
            max_input = (
                as_of.max_input_available_at.isoformat()
                if as_of.max_input_available_at
                else None
            )
            return {
                "mode": "PREDICTIVE_AS_OF",
                "prediction_time": as_of.prediction_time.isoformat(),
                "input_availability_status": "KNOWN",
                "max_input_available_at": max_input,
                "fit_availability_status": "KNOWN",
                "max_fit_available_at": max_input,
                "availability_status": "KNOWN",
                "available_at": max_input,
                "support_start_at": (
                    as_of.support_start_at.isoformat() if as_of.support_start_at else None
                ),
                "support_end_at": (
                    as_of.support_end_at.isoformat() if as_of.support_end_at else None
                ),
                "message_count": len(rows),
                "revision_ids": [revision.id for _message, revision in rows],
                "unknown_revision_ids": [],
                "predictive_eligible": True,
                "historical_revision_policy": "LATEST_KNOWN_REVISION_AVAILABLE_BY_PREDICTION_TIME",
                "unknown_revision_policy": "BLOCK_FORWARD_TIME_CLAIM",
            }
        input_status = source_availability.input_availability_status
        max_input = (
            source_availability.max_input_available_at.isoformat()
            if source_availability.max_input_available_at
            else None
        )
        return {
            "mode": "RETROSPECTIVE_SNAPSHOT",
            "prediction_time": None,
            "input_availability_status": input_status,
            "max_input_available_at": max_input,
            "fit_availability_status": input_status,
            "max_fit_available_at": max_input,
            "availability_status": input_status,
            "available_at": max_input,
            "retrospective_observed_by": (
                source_availability.retrospective_observed_by.isoformat()
                if source_availability.retrospective_observed_by
                else None
            ),
            "support_start_at": (
                source_availability.support_start_at.isoformat()
                if source_availability.support_start_at
                else None
            ),
            "support_end_at": (
                source_availability.support_end_at.isoformat()
                if source_availability.support_end_at
                else None
            ),
            "message_count": len(rows),
            "revision_ids": [revision.id for _message, revision in rows],
            "unknown_revision_ids": source_availability.unknown_revision_ids,
            "predictive_eligible": False,
            "historical_revision_policy": "SNAPSHOT_SELECTED_REVISION",
            "unknown_revision_policy": "ALLOWED_ONLY_FOR_BOUNDED_RETROSPECTIVE_ANALYSIS",
        }

    @staticmethod
    def _fit_scope(temporal_scope: dict[str, Any]) -> dict[str, Any]:
        predictive = temporal_scope["mode"] == "PREDICTIVE_AS_OF"
        return {
            "mode": "FIT_ON_AS_OF_HISTORY" if predictive else "FIT_ON_FULL_SNAPSHOT",
            "input_availability_status": temporal_scope["input_availability_status"],
            "fit_availability_status": temporal_scope["fit_availability_status"],
            "availability_status": temporal_scope["availability_status"],
            "support_start_at": temporal_scope["support_start_at"],
            "support_end_at": temporal_scope["support_end_at"],
            "max_input_available_at": temporal_scope["max_input_available_at"],
            "max_fit_available_at": temporal_scope["max_fit_available_at"],
            "available_at": temporal_scope["available_at"],
            "computed_at": temporal_scope["computed_at"],
            "prediction_time": temporal_scope["prediction_time"],
            "predictive_eligible": predictive,
            "predictive_use": (
                "VALID_ONLY_AT_DECLARED_PREDICTION_TIME"
                if predictive
                else "NOT_VALID_FOR_FORWARD_TIME_INPUTS"
            ),
        }

    @staticmethod
    def _planned_topic_count(documents: list[str]) -> int | None:
        if len(documents) < 6:
            return None
        try:
            matrix, _vocabulary, _df = exact_two_pass_document_frequency(
                documents,
                min_df=2,
            )
        except ValueError:
            return None
        if matrix.shape[1] < 2:
            return None
        return min(5, max(2, round(math.sqrt(len(documents) / 2))), matrix.shape[1])

    @classmethod
    def _change_point_hypothesis_family(
        cls,
        population: dict[str, Any],
        documents: list[str],
    ) -> HypothesisFamily:
        topic_count = cls._planned_topic_count(documents)
        members = [
            HypothesisMember(
                id="message_activity",
                label="Monthly message activity",
                metadata={"series": "message_activity"},
            )
        ]
        if topic_count is not None:
            for method in ("nmf", "lda"):
                for topic_id in range(topic_count):
                    members.append(
                        HypothesisMember(
                            id=f"topic_prevalence:{method}:{topic_id}",
                            label=f"Monthly {method.upper()} topic {topic_id} prevalence",
                            metadata={
                                "series": "topic_prevalence",
                                "method": method,
                                "topic_id": topic_id,
                            },
                        )
                    )
        return make_hypothesis_family(
            family_key="change-point-inference@2",
            population={
                **population,
                "series": ["message_activity", "topic_prevalence"],
                "planned_topic_count": topic_count,
                "candidate_methods": ["binary_segmentation_sse", "cusum_max_deviation"],
                "inferential_statistic": "maximum_binary_segmentation_sse_gain",
                "minimum_segment_length": CHANGE_POINT_MIN_SEGMENT_LENGTH,
                "calendar_gap_policy": "explicit_unavailable_not_compressed",
            },
            test_universe=members,
            selection_rule=(
                "series identities are fixed from the admitted document population and "
                "deterministic "
                "topic-count plan before any change-point statistic or null draw is evaluated"
            ),
            statistic="maximum_binary_segmentation_sse_gain_over_admissible_splits",
            direction="greater_than_stationary_block_permutation_null",
            estimand=(
                "evidence for at least one mean-level change in each predeclared monthly series "
                "within the declared support"
            ),
            null_sampler_version=CHANGE_POINT_NULL_VERSION,
            correction=correction_spec("holm"),
        )

    @staticmethod
    def _fit_topic_method(
        documents: list[str],
        months: list[str],
        *,
        method: Literal["nmf", "lda"],
        topic_count: int,
        min_df: int,
        random_state: int,
        nmf_init: Literal["nndsvda", "random"] = "nndsvda",
        evaluation_documents: list[str] | None = None,
        evaluation_months: list[str] | None = None,
    ) -> dict[str, Any]:
        evaluation_documents = evaluation_documents or documents
        evaluation_months = evaluation_months or months
        try:
            count_matrix, vocabulary, _df = exact_two_pass_document_frequency(
                documents,
                min_df=min_df,
            )
        except ValueError:
            return {"status": "unavailable", "reason": "insufficient_vocabulary"}
        if count_matrix.shape[1] < topic_count or count_matrix.shape[0] < topic_count:
            return {
                "status": "unavailable",
                "reason": "insufficient_documents_or_vocabulary_for_topic_count",
            }

        count_vectorizer = CountVectorizer(
            token_pattern=SEMANTIC_TOKEN_PATTERN,
            vocabulary=vocabulary,
        )
        count_vectorizer.fit(documents)
        evaluation_count = count_vectorizer.transform(evaluation_documents)
        names = np.asarray(sorted(vocabulary, key=vocabulary.get))
        if method == "nmf":
            tfidf = TfidfVectorizer(
                token_pattern=SEMANTIC_TOKEN_PATTERN,
                vocabulary=vocabulary,
            )
            training_matrix = tfidf.fit_transform(documents).tocsr()
            evaluation_matrix = tfidf.transform(evaluation_documents).tocsr()
            model = NMF(
                n_components=topic_count,
                init=nmf_init,
                random_state=random_state,
                max_iter=400,
            ).fit(training_matrix)
            components = model.components_
            weights = model.transform(evaluation_matrix)
            method_name = "tfidf_nmf"
        else:
            model = LatentDirichletAllocation(
                n_components=topic_count,
                random_state=random_state,
                learning_method="batch",
            ).fit(count_matrix)
            components = model.components_
            weights = model.transform(evaluation_count)
            method_name = "count_lda"

        labels = weights.argmax(axis=1)
        unique_months = sorted(set(evaluation_months))
        topics = []
        for topic_id in range(topic_count):
            top = components[topic_id].argsort()[::-1][:8]
            topics.append(
                {
                    "topic_id": topic_id,
                    "terms": [str(names[index]) for index in top],
                    "trajectory": [
                        {
                            "month": month,
                            "documents": int(
                                sum(
                                    labels[index] == topic_id
                                    and evaluation_months[index] == month
                                    for index in range(len(labels))
                                )
                            ),
                            "share": float(
                                sum(
                                    labels[index] == topic_id
                                    and evaluation_months[index] == month
                                    for index in range(len(labels))
                                )
                                / max(1, evaluation_months.count(month))
                            ),
                        }
                        for month in unique_months
                    ],
                }
            )
        return {
            "status": "available",
            "method": method_name,
            "topic_count": topic_count,
            "topics": topics,
            "assignments": labels.tolist(),
            "fit_document_count": len(documents),
            "evaluation_document_count": len(evaluation_documents),
            "preprocessing": {"min_df": min_df},
            "random_state": random_state,
            "initialization": nmf_init if method == "nmf" else "sklearn_batch_default",
        }

    @staticmethod
    def _topic_alignment_metrics(
        reference: dict[str, Any],
        candidate: dict[str, Any],
    ) -> dict[str, Any]:
        if reference.get("status") != "available" or candidate.get("status") != "available":
            return {"status": "unavailable", "reason": "one_or_more_topic_fits_unavailable"}
        reference_assignments = list(reference.get("assignments", []))
        candidate_assignments = list(candidate.get("assignments", []))
        if len(reference_assignments) != len(candidate_assignments):
            return {"status": "unavailable", "reason": "evaluation_populations_differ"}

        reference_topics = {
            int(topic["topic_id"]): set(topic.get("terms", []))
            for topic in reference.get("topics", [])
        }
        candidate_topics = {
            int(topic["topic_id"]): set(topic.get("terms", []))
            for topic in candidate.get("topics", [])
        }
        reference_ids = sorted(reference_topics)
        candidate_ids = sorted(candidate_topics)
        if not reference_ids or not candidate_ids:
            return {"status": "unavailable", "reason": "topics_missing_from_fit"}

        def similarity(reference_id: int, candidate_id: int) -> float:
            left = reference_topics[reference_id]
            right = candidate_topics[candidate_id]
            union = left | right
            return len(left & right) / len(union) if union else 1.0

        if len(reference_ids) <= len(candidate_ids):
            best_pairs = max(
                (
                    list(zip(reference_ids, permutation, strict=True))
                    for permutation in permutations(candidate_ids, len(reference_ids))
                ),
                key=lambda pairs: (
                    sum(
                        similarity(reference_id, candidate_id)
                        for reference_id, candidate_id in pairs
                    ),
                    tuple(-candidate_id for _reference_id, candidate_id in pairs),
                ),
            )
        else:
            best_pairs = max(
                (
                    list(zip(permutation, candidate_ids, strict=True))
                    for permutation in permutations(reference_ids, len(candidate_ids))
                ),
                key=lambda pairs: (
                    sum(
                        similarity(reference_id, candidate_id)
                        for reference_id, candidate_id in pairs
                    ),
                    tuple(-reference_id for reference_id, _candidate_id in pairs),
                ),
            )

        candidate_to_reference = {
            candidate_id: reference_id for reference_id, candidate_id in best_pairs
        }
        unmatched_base = max(reference_ids) + 1
        aligned_candidate = [
            candidate_to_reference.get(label, unmatched_base + int(label))
            for label in candidate_assignments
        ]
        assignment_agreement = float(
            np.mean(np.asarray(reference_assignments) == np.asarray(aligned_candidate))
        )
        top_term_scores = [
            similarity(reference_id, candidate_id)
            for reference_id, candidate_id in best_pairs
        ]
        return {
            "status": "available",
            "alignment": [
                {
                    "reference_topic_id": reference_id,
                    "candidate_topic_id": candidate_id,
                    "top_term_jaccard": similarity(reference_id, candidate_id),
                }
                for reference_id, candidate_id in best_pairs
            ],
            "mean_top_term_jaccard": float(np.mean(top_term_scores)),
            "document_assignment_agreement": assignment_agreement,
            "adjusted_rand_index": float(
                adjusted_rand_score(reference_assignments, candidate_assignments)
            ),
        }

    @classmethod
    def _topic_reliability_report(
        cls,
        documents: list[str],
        months: list[str],
        block_ids: list[str] | None,
        baseline_models: dict[str, dict[str, Any]],
        topic_count: int,
    ) -> TopicReliabilityReport:
        requested_fits = len(baseline_models)
        successful_fits = sum(
            model.get("status") == "available" for model in baseline_models.values()
        )
        failures: list[dict[str, Any]] = [
            {
                "section": "baseline",
                "method": method,
                "reason": model.get("reason", "fit_failed"),
            }
            for method, model in baseline_models.items()
            if model.get("status") != "available"
        ]
        if successful_fits != len(baseline_models):
            unavailable_section = {
                "status": "unavailable",
                "reason": "one_or_more_baseline_topic_fits_unavailable",
            }
            return TopicReliabilityReport(
                status="partial" if successful_fits else "unavailable",
                training_history_policy=(
                    "baseline topic fits use only rows admitted by the enclosing temporal scope; "
                    "reliability challengers are withheld when the baseline method set is "
                    "incomplete"
                ),
                seed_stability={
                    method: dict(unavailable_section) for method in ("nmf", "lda")
                },
                bootstrap_stability={
                    **unavailable_section,
                    "resampling_unit": "conversation",
                    "unique_resampling_units": len(set(block_ids or [])),
                    "methods": {},
                },
                topic_count_sensitivity=dict(unavailable_section),
                preprocessing_sensitivity=dict(unavailable_section),
                method_disagreement=dict(unavailable_section),
                coverage={
                    "requested_fits": requested_fits,
                    "successful_fits": successful_fits,
                    "failed_or_unavailable_fits": requested_fits - successful_fits,
                },
                failures=failures,
            )

        seed_schedule = list(TOPIC_SEED_STABILITY_SEEDS)
        seed_stability: dict[str, Any] = {}
        for method in ("nmf", "lda"):
            fits: list[tuple[int, dict[str, Any]]] = []
            for seed in seed_schedule:
                requested_fits += 1
                fit = cls._fit_topic_method(
                    documents,
                    months,
                    method=method,
                    topic_count=topic_count,
                    min_df=2,
                    random_state=seed,
                    nmf_init="random" if method == "nmf" else "nndsvda",
                )
                if fit.get("status") == "available":
                    successful_fits += 1
                    fits.append((seed, fit))
                else:
                    failures.append(
                        {
                            "section": "seed_stability",
                            "method": method,
                            "seed": seed,
                            "reason": fit.get("reason", "fit_failed"),
                        }
                    )
            comparisons = [
                cls._topic_alignment_metrics(fits[0][1], fit)
                for _seed, fit in fits[1:]
            ] if len(fits) >= 2 else []
            available = [item for item in comparisons if item.get("status") == "available"]
            seed_stability[method] = (
                {
                    "status": "available",
                    "initialization_policy": (
                        "random_initialization_seed_sensitivity"
                        if method == "nmf"
                        else "batch_lda_seed_sensitivity"
                    ),
                    "seed_schedule": seed_schedule,
                    "successful_fits": len(fits),
                    "comparison_count": len(available),
                    "mean_top_term_jaccard": float(
                        np.mean([item["mean_top_term_jaccard"] for item in available])
                    ),
                    "mean_document_assignment_agreement": float(
                        np.mean([item["document_assignment_agreement"] for item in available])
                    ),
                    "mean_adjusted_rand_index": float(
                        np.mean([item["adjusted_rand_index"] for item in available])
                    ),
                    "comparisons": available,
                }
                if available
                else {
                    "status": "unavailable",
                    "reason": "fewer_than_two_successful_seeded_fits",
                    "seed_schedule": seed_schedule,
                    "successful_fits": len(fits),
                }
            )

        bootstrap_seeds = list(TOPIC_BOOTSTRAP_SEEDS)
        valid_blocks = (
            block_ids is not None
            and len(block_ids) == len(documents)
            and len(set(block_ids)) >= 2
        )
        bootstrap_stability: dict[str, Any] = {
            "resampling_unit": "conversation",
            "seed_schedule": bootstrap_seeds,
            "unique_resampling_units": len(set(block_ids or [])),
        }
        if not valid_blocks:
            bootstrap_stability.update(
                {
                    "status": "unavailable",
                    "reason": "fewer_than_two_conversation_resampling_units",
                    "methods": {},
                }
            )
        else:
            unique_blocks = sorted(set(block_ids or []))
            draw_results: dict[str, list[dict[str, Any]]] = {"nmf": [], "lda": []}
            draw_metadata: list[dict[str, Any]] = []
            for seed in bootstrap_seeds:
                rng = np.random.default_rng(seed)
                sampled_blocks = rng.choice(
                    unique_blocks,
                    size=len(unique_blocks),
                    replace=True,
                ).tolist()
                sampled_indices = [
                    index
                    for sampled_block in sampled_blocks
                    for index, block_id in enumerate(block_ids or [])
                    if block_id == sampled_block
                ]
                draw_metadata.append(
                    {
                        "seed": seed,
                        "sampled_units": sampled_blocks,
                        "sampled_document_count": len(sampled_indices),
                    }
                )
                sampled_documents = [documents[index] for index in sampled_indices]
                sampled_months = [months[index] for index in sampled_indices]
                for method in ("nmf", "lda"):
                    requested_fits += 1
                    fit = cls._fit_topic_method(
                        sampled_documents,
                        sampled_months,
                        method=method,
                        topic_count=topic_count,
                        min_df=2,
                        random_state=TOPIC_BASE_RANDOM_STATE,
                        evaluation_documents=documents,
                        evaluation_months=months,
                    )
                    if fit.get("status") != "available":
                        failures.append(
                            {
                                "section": "bootstrap_stability",
                                "method": method,
                                "seed": seed,
                                "reason": fit.get("reason", "fit_failed"),
                            }
                        )
                        continue
                    successful_fits += 1
                    metrics = cls._topic_alignment_metrics(baseline_models[method], fit)
                    if metrics.get("status") == "available":
                        draw_results[method].append({"seed": seed, **metrics})
                    else:
                        failures.append(
                            {
                                "section": "bootstrap_alignment",
                                "method": method,
                                "seed": seed,
                                "reason": metrics.get("reason", "alignment_failed"),
                            }
                        )
            methods = {}
            for method, results in draw_results.items():
                methods[method] = (
                    {
                        "status": "available",
                        "successful_draws": len(results),
                        "requested_draws": len(bootstrap_seeds),
                        "mean_top_term_jaccard": float(
                            np.mean([item["mean_top_term_jaccard"] for item in results])
                        ),
                        "mean_document_assignment_agreement": float(
                            np.mean([item["document_assignment_agreement"] for item in results])
                        ),
                        "mean_adjusted_rand_index": float(
                            np.mean([item["adjusted_rand_index"] for item in results])
                        ),
                        "draws": results,
                    }
                    if results
                    else {
                        "status": "unavailable",
                        "successful_draws": 0,
                        "requested_draws": len(bootstrap_seeds),
                        "reason": "no_successful_block_bootstrap_fit",
                    }
                )
            bootstrap_stability.update(
                {
                    "status": (
                        "available"
                        if all(item["status"] == "available" for item in methods.values())
                        else "partial"
                    ),
                    "methods": methods,
                    "draws": draw_metadata,
                }
            )

        candidate_topic_counts = sorted(
            {
                count
                for count in (topic_count - 1, topic_count + 1)
                if count >= 2 and count <= 6
            }
        )
        topic_count_results: dict[str, list[dict[str, Any]]] = {"nmf": [], "lda": []}
        for method in ("nmf", "lda"):
            for candidate_count in candidate_topic_counts:
                requested_fits += 1
                fit = cls._fit_topic_method(
                    documents,
                    months,
                    method=method,
                    topic_count=candidate_count,
                    min_df=2,
                    random_state=TOPIC_BASE_RANDOM_STATE,
                )
                if fit.get("status") != "available":
                    failures.append(
                        {
                            "section": "topic_count_sensitivity",
                            "method": method,
                            "topic_count": candidate_count,
                            "reason": fit.get("reason", "fit_failed"),
                        }
                    )
                    continue
                successful_fits += 1
                metrics = cls._topic_alignment_metrics(baseline_models[method], fit)
                if metrics.get("status") == "available":
                    topic_count_results[method].append(
                        {"topic_count": candidate_count, **metrics}
                    )
        topic_count_sensitivity = {
            "status": (
                "available"
                if any(topic_count_results.values())
                else "unavailable"
            ),
            "baseline_topic_count": topic_count,
            "candidate_topic_counts": candidate_topic_counts,
            "methods": topic_count_results,
        }
        if topic_count_sensitivity["status"] == "unavailable":
            topic_count_sensitivity["reason"] = "no_valid_topic_count_challenger"

        preprocessing_results: dict[str, list[dict[str, Any]]] = {"nmf": [], "lda": []}
        for method in ("nmf", "lda"):
            requested_fits += 1
            fit = cls._fit_topic_method(
                documents,
                months,
                method=method,
                topic_count=topic_count,
                min_df=1,
                random_state=TOPIC_BASE_RANDOM_STATE,
            )
            if fit.get("status") != "available":
                failures.append(
                    {
                        "section": "preprocessing_sensitivity",
                        "method": method,
                        "specification": "min_df_1",
                        "reason": fit.get("reason", "fit_failed"),
                    }
                )
                continue
            successful_fits += 1
            metrics = cls._topic_alignment_metrics(baseline_models[method], fit)
            if metrics.get("status") == "available":
                preprocessing_results[method].append(
                    {"specification": "min_df_1", "min_df": 1, **metrics}
                )
        preprocessing_sensitivity = {
            "status": (
                "available"
                if any(preprocessing_results.values())
                else "unavailable"
            ),
            "baseline": {"min_df": 2},
            "methods": preprocessing_results,
        }
        if preprocessing_sensitivity["status"] == "unavailable":
            preprocessing_sensitivity["reason"] = "no_valid_preprocessing_challenger"

        method_disagreement = cls._topic_alignment_metrics(
            baseline_models["nmf"],
            baseline_models["lda"],
        )
        if method_disagreement.get("status") == "available":
            method_disagreement = {
                **method_disagreement,
                "methods": ["nmf", "lda"],
                "interpretation": "cross_method_disagreement_is_uncertainty",
            }
        else:
            failures.append(
                {
                    "section": "method_disagreement",
                    "methods": ["nmf", "lda"],
                    "reason": method_disagreement.get("reason", "alignment_failed"),
                }
            )

        required_sections_available = [
            all(item.get("status") == "available" for item in seed_stability.values()),
            bootstrap_stability.get("status") == "available",
            topic_count_sensitivity.get("status") == "available",
            preprocessing_sensitivity.get("status") == "available",
            method_disagreement.get("status") == "available",
        ]
        report_status: Literal["available", "partial", "unavailable"] = (
            "available"
            if all(required_sections_available)
            else "partial"
            if successful_fits
            else "unavailable"
        )
        return TopicReliabilityReport(
            status=report_status,
            training_history_policy=(
                "all topic transforms fit only on rows admitted by the enclosing temporal scope; "
                "bootstrap fits resample complete conversation blocks and evaluate on that same "
                "already-admitted history"
            ),
            seed_stability=seed_stability,
            bootstrap_stability=bootstrap_stability,
            topic_count_sensitivity=topic_count_sensitivity,
            preprocessing_sensitivity=preprocessing_sensitivity,
            method_disagreement=method_disagreement,
            coverage={
                "requested_fits": requested_fits,
                "successful_fits": successful_fits,
                "failed_or_unavailable_fits": requested_fits - successful_fits,
            },
            failures=failures,
        )

    @classmethod
    def _topic_challengers(
        cls,
        documents: list[str],
        months: list[str],
        block_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        if len(documents) != len(months):
            raise ValueError("topic documents and months must have equal length")
        if block_ids is not None and len(block_ids) != len(documents):
            raise ValueError("topic block ids must match the document population")
        if len(documents) < 6:
            unavailable = {"status": "unavailable", "reason": "fewer_than_6_documents"}
            return {
                "models": {"nmf": unavailable, "lda": unavailable},
                "agreement": None,
                "reliability": TopicReliabilityReport(
                    status="unavailable",
                    training_history_policy="no_fit_below_minimum_document_guard",
                    bootstrap_stability={
                        "status": "unavailable",
                        "resampling_unit": "conversation",
                        "reason": "fewer_than_6_documents",
                    },
                    topic_count_sensitivity={"status": "unavailable"},
                    preprocessing_sensitivity={"status": "unavailable"},
                    method_disagreement={
                        "status": "unavailable",
                        "reason": "fewer_than_6_documents",
                    },
                    coverage={
                        "requested_fits": 0,
                        "successful_fits": 0,
                        "failed_or_unavailable_fits": 0,
                    },
                ).model_dump(mode="json", by_alias=True),
            }
        try:
            count_matrix, _vocabulary, _df = exact_two_pass_document_frequency(
                documents,
                min_df=2,
            )
        except ValueError:
            unavailable = {"status": "unavailable", "reason": "insufficient_vocabulary"}
            return {
                "models": {"nmf": unavailable, "lda": unavailable},
                "agreement": None,
                "reliability": TopicReliabilityReport(
                    status="unavailable",
                    training_history_policy="fit_blocked_by_vocabulary_guard",
                    coverage={
                        "requested_fits": 0,
                        "successful_fits": 0,
                        "failed_or_unavailable_fits": 0,
                    },
                    failures=[{"section": "baseline", "reason": "insufficient_vocabulary"}],
                    method_disagreement={
                        "status": "unavailable",
                        "reason": "insufficient_vocabulary",
                    },
                ).model_dump(mode="json", by_alias=True),
            }
        if count_matrix.shape[1] < 2:
            unavailable = {"status": "unavailable", "reason": "insufficient_feature_variance"}
            return {
                "models": {"nmf": unavailable, "lda": unavailable},
                "agreement": None,
                "reliability": TopicReliabilityReport(
                    status="unavailable",
                    training_history_policy="fit_blocked_by_feature_variance_guard",
                    coverage={
                        "requested_fits": 0,
                        "successful_fits": 0,
                        "failed_or_unavailable_fits": 0,
                    },
                    failures=[
                        {"section": "baseline", "reason": "insufficient_feature_variance"}
                    ],
                    method_disagreement={
                        "status": "unavailable",
                        "reason": "insufficient_feature_variance",
                    },
                ).model_dump(mode="json", by_alias=True),
            }
        topic_count = min(
            5,
            max(2, round(math.sqrt(len(documents) / 2))),
            count_matrix.shape[1],
        )
        models = {
            method: cls._fit_topic_method(
                documents,
                months,
                method=method,
                topic_count=topic_count,
                min_df=2,
                random_state=TOPIC_BASE_RANDOM_STATE,
            )
            for method in ("nmf", "lda")
        }
        reliability = cls._topic_reliability_report(
            documents,
            months,
            block_ids,
            models,
            topic_count,
        )
        if any(model.get("status") != "available" for model in models.values()):
            return {
                "models": models,
                "agreement": None,
                "reliability": reliability.model_dump(mode="json", by_alias=True),
            }
        agreement = float(
            adjusted_rand_score(models["nmf"]["assignments"], models["lda"]["assignments"])
        )
        return {
            "models": models,
            "agreement": {
                "adjusted_rand_index": agreement,
                "interpretation": "method_disagreement_is_uncertainty",
            },
            "reliability": reliability.model_dump(mode="json", by_alias=True),
        }

    def _semantic_change(
        self,
        snapshot_id: str,
        rows: list[Any],
        documents: list[str],
        feature_resolution: FeatureResolution | None,
        *,
        observation_artifacts: dict[str, ObservationArtifacts],
        predictive_as_of: bool,
        eligibility_policy: dict[str, Any],
        window_family: dict[str, Any],
    ) -> dict[str, Any]:
        base = {
            "window_policy": {
                "policy": "per_conversation_adjacent_calendar_months",
                "version": SEMANTIC_WINDOW_POLICY_VERSION,
                "timezone_policy": (
                    "persisted_message.resolved_timestamp_with_recorded_source_timezone_assumption"
                ),
                "empty_month_policy": (
                    "retain_explicitly_without_converting_unknown_coverage_to_zero"
                ),
                "rolling_windows": "separate_predeclared_sensitivity_specification",
                "change_point_selected_windows": "exploratory_not_reused_for_this_baseline",
            },
            "boundary_family": window_family,
            "eligibility_policy": eligibility_policy,
            "occurrence_level_change": {
                "status": "unavailable",
                "required_contract": (
                    "pinned_local_encoder_exact_token_offsets_layer_and_pooling_metadata"
                ),
                "reason": "token_occurrence_encoder_contract_not_defined",
            },
            "primary_statistic": "average_pairwise_cosine_distance",
            "deferred_statistics": [
                "MMD",
                "Wasserstein",
                "energy_distance",
                "sense_distribution_clustering",
            ],
            "pairwise_policy": {
                "method": "bounded_exact_pairwise_cosine",
                "maximum_pairs_per_term_comparison": MAX_EXACT_SEMANTIC_PAIRS,
                "sampled_pair_manifest": None,
            },
            "terms": [],
            "terms_status": "no_cross_window_or_cross_conversation_pooling",
            "window_inventory": [],
            "comparisons": [],
            "sensitivity_specifications": {},
        }
        if feature_resolution is not None and feature_resolution.status == "unavailable":
            return {
                **base,
                "status": "unavailable",
                "reason": feature_resolution.reason,
                "representation": "requested_sentence_embedding",
            }
        if not rows:
            return {**base, "status": "unavailable", "reason": "no_message_contexts"}
        if feature_resolution is None:
            try:
                matrix, _vectorizer = fit_sparse_tfidf_two_pass(documents, min_df=2)
            except ValueError:
                return {
                    **base,
                    "status": "unavailable",
                    "reason": "tfidf_context_vocabulary_empty_after_min_df",
                    "representation": "tfidf_lexical_message_proxy",
                    "representation_role": "lexical_message_proxy",
                }
            vectors = {
                message.id: matrix.getrow(index)
                for index, (message, _revision) in enumerate(rows)
            }
            representation = "tfidf_lexical_message_proxy"
            representation_role = "lexical_message_proxy"
            feature_set_id = None
        else:
            manifest = self.session.get(FeatureSetManifest, feature_resolution.manifest_id)
            if manifest is None or manifest.status != "completed":
                return {
                    **base,
                    "status": "unavailable",
                    "reason": "resolved_feature_set_is_not_completed",
                    "representation": "requested_sentence_embedding",
                }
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
                return {
                    **base,
                    "status": "unavailable",
                    "reason": "feature_set_membership_incomplete",
                    "representation": "requested_sentence_embedding",
                    "feature_set_id": manifest.id,
                }
            vectors_by_revision = ImmutablePayloadStorage(self.session).read_feature_vectors(
                features
            )
            vectors = {
                item.message_id: np.asarray(vectors_by_revision[item.revision_id], dtype=float)
                for item in features
            }
            representation = "pinned_message_embeddings_context_proxy"
            representation_role = "contextual_message_proxy"
            feature_set_id = manifest.id

        by_conversation: dict[str, list[SemanticScanRow]] = defaultdict(list)
        for message, revision in rows:
            by_conversation[message.conversation_id].append((message, revision))
        inventory: list[dict[str, Any]] = []
        comparisons: list[dict[str, Any]] = []
        for conversation_id, conversation_rows in sorted(by_conversation.items()):
            conversation_rows.sort(
                key=lambda item: (item[0].resolved_timestamp, item[0].id)
            )
            grouped: dict[str, list[SemanticScanRow]] = defaultdict(list)
            for message, revision in conversation_rows:
                grouped[self._semantic_month(message.resolved_timestamp)].append(
                    (message, revision)
                )
            month_keys = self._calendar_months(min(grouped), max(grouped))
            month_windows = [
                self._semantic_month_window(
                    conversation_id,
                    month,
                    grouped.get(month, []),
                    observation_artifacts.get(conversation_id),
                    predictive_as_of=predictive_as_of,
                )
                for month in month_keys
            ]
            inventory.extend(month_windows)
            for left_window, right_window in zip(month_windows, month_windows[1:], strict=False):
                left_rows = grouped.get(left_window["month"], [])
                right_rows = grouped.get(right_window["month"], [])
                comparisons.append(
                    self._semantic_month_comparison(
                        conversation_id,
                        left_window,
                        right_window,
                        left_rows,
                        right_rows,
                        vectors,
                        eligibility_policy,
                    )
                )
        sensitivity_specifications = self._semantic_sensitivity_specifications(
            by_conversation,
            vectors,
            observation_artifacts=observation_artifacts,
            predictive_as_of=predictive_as_of,
            eligibility_policy=eligibility_policy,
            window_family=window_family,
        )
        if not comparisons:
            return {
                **base,
                "status": "unavailable",
                "reason": "fewer_than_2_calendar_months_within_each_conversation",
                "representation": representation,
                "representation_role": representation_role,
                "feature_set_id": feature_set_id,
                "window_inventory": inventory,
                "sensitivity_specifications": sensitivity_specifications,
            }
        return {
            **base,
            "status": "available",
            "representation": representation,
            "representation_role": representation_role,
            "feature_set_id": feature_set_id,
            "window_inventory": inventory,
            "comparisons": comparisons,
            "sensitivity_specifications": sensitivity_specifications,
        }

    @staticmethod
    def _semantic_month(value: datetime) -> str:
        return value.strftime("%Y-%m")

    @staticmethod
    def _calendar_months(first: str, last: str) -> list[str]:
        year, month = (int(part) for part in first.split("-"))
        last_year, last_month = (int(part) for part in last.split("-"))
        output: list[str] = []
        while (year, month) <= (last_year, last_month):
            output.append(f"{year:04d}-{month:02d}")
            month += 1
            if month == 13:
                year += 1
                month = 1
        return output

    @staticmethod
    def _semantic_month_window(
        conversation_id: str,
        month: str,
        rows: list[SemanticScanRow],
        observation: ObservationArtifacts | None,
        *,
        predictive_as_of: bool,
    ) -> dict[str, Any]:
        participants = sorted(
            {message.sender_id for message, _revision in rows if message.sender_id}
        )
        assumptions = sorted(
            {
                message.source_timezone_assumption
                or "SOURCE_TIMESTAMP_EXPLICIT_OR_UNSPECIFIED"
                for message, _revision in rows
            }
        )
        if predictive_as_of:
            coverage = {
                "status": "UNKNOWN",
                "reason": "full_snapshot_observation_profile_not_consumed_in_as_of_mode",
                "observation_window_id": None,
                "observation_window_hash": None,
            }
        elif observation is None:
            coverage = {
                "status": "UNKNOWN",
                "reason": "observation_profile_unavailable",
                "observation_window_id": None,
                "observation_window_hash": None,
            }
        else:
            coverage = {
                "status": "UNKNOWN",
                "reason": (
                    "continuous_message_coverage_not_established; absence_from_export_is_not_zero"
                ),
                "observation_window_id": observation.window.id,
                "observation_window_hash": observation.window.content_hash,
                "observed_start_at": observation.window.observed_start_at.isoformat()
                if observation.window.observed_start_at
                else None,
                "observed_end_at": observation.window.observed_end_at.isoformat()
                if observation.window.observed_end_at
                else None,
                "export_cutoff_status": observation.window.export_cutoff_status,
            }
        return {
            "conversation_id": conversation_id,
            "month": month,
            "observed_message_count": len(rows),
            "distinct_participants": len(participants),
            "activity_status": "OBSERVED_NONZERO" if rows else "NO_OBSERVED_MESSAGES",
            "source_timezone_assumptions": assumptions,
            "coverage": coverage,
        }

    @staticmethod
    def _semantic_boundary_hash(payload: dict[str, Any]) -> str:
        return hashlib.sha256(
            json.dumps(
                payload,
                sort_keys=True,
                separators=(",", ":"),
                ensure_ascii=False,
                allow_nan=False,
            ).encode("utf-8")
        ).hexdigest()

    @classmethod
    def _semantic_composite_window(
        cls,
        conversation_id: str,
        window_id: str,
        months: list[str],
        rows: list[SemanticScanRow],
        observation: ObservationArtifacts | None,
        *,
        predictive_as_of: bool,
    ) -> dict[str, Any]:
        grouped: dict[str, list[SemanticScanRow]] = defaultdict(list)
        for message, revision in rows:
            grouped[cls._semantic_month(message.resolved_timestamp)].append((message, revision))
        components = [
            cls._semantic_month_window(
                conversation_id,
                month,
                grouped.get(month, []),
                observation,
                predictive_as_of=predictive_as_of,
            )
            for month in months
        ]
        statuses = {component["coverage"]["status"] for component in components}
        coverage_status = next(iter(statuses)) if len(statuses) == 1 else "UNKNOWN"
        coverage = {
            "status": coverage_status,
            "reason": (
                None
                if coverage_status != "UNKNOWN"
                else "one_or_more_component_months_have_unknown_coverage"
            ),
            "components": [
                {"month": component["month"], **component["coverage"]}
                for component in components
            ],
        }
        participants = sorted(
            {message.sender_id for message, _revision in rows if message.sender_id}
        )
        assumptions = sorted(
            {
                message.source_timezone_assumption
                or "SOURCE_TIMESTAMP_EXPLICIT_OR_UNSPECIFIED"
                for message, _revision in rows
            }
        )
        return {
            "conversation_id": conversation_id,
            "window_id": window_id,
            "months": months,
            "start_month": months[0],
            "end_month": months[-1],
            "source_message_ids": [message.id for message, _revision in rows],
            "observed_message_count": len(rows),
            "distinct_participants": len(participants),
            "activity_status": "OBSERVED_NONZERO" if rows else "NO_OBSERVED_MESSAGES",
            "source_timezone_assumptions": assumptions,
            "coverage": coverage,
        }

    @classmethod
    def _semantic_calendar_sensitivity(
        cls,
        by_conversation: dict[str, list[SemanticScanRow]],
        vectors: dict[str, Any],
        *,
        observation_artifacts: dict[str, ObservationArtifacts],
        predictive_as_of: bool,
        eligibility_policy: dict[str, Any],
        policy: str,
        rolling_width_months: int | None = None,
    ) -> dict[str, Any]:
        inventory: list[dict[str, Any]] = []
        comparisons: list[dict[str, Any]] = []
        boundary_conversations: list[dict[str, Any]] = []
        for conversation_id, conversation_rows in sorted(by_conversation.items()):
            grouped: dict[str, list[SemanticScanRow]] = defaultdict(list)
            for message, revision in conversation_rows:
                grouped[cls._semantic_month(message.resolved_timestamp)].append(
                    (message, revision)
                )
            month_keys = cls._calendar_months(min(grouped), max(grouped))
            declared: list[tuple[str, list[str]]]
            if policy == "calendar_quarters":
                quarter_months: dict[str, list[str]] = {}
                for month in month_keys:
                    year, month_number = (int(value) for value in month.split("-"))
                    quarter = ((month_number - 1) // 3) + 1
                    quarter_months.setdefault(f"{year:04d}-Q{quarter}", []).append(month)
                declared = list(quarter_months.items())
            elif policy == "rolling_calendar_windows":
                if rolling_width_months is None:
                    raise ValueError("rolling sensitivity requires a frozen window width")
                declared = [
                    (
                        f"{months[0]}..{months[-1]}",
                        months,
                    )
                    for index in range(0, max(0, len(month_keys) - rolling_width_months + 1))
                    if (months := month_keys[index : index + rolling_width_months])
                ]
            else:
                raise ValueError(f"unsupported calendar sensitivity policy: {policy}")

            windows: list[tuple[dict[str, Any], list[SemanticScanRow]]] = []
            for window_id, months in declared:
                window_rows = [
                    item for month in months for item in grouped.get(month, [])
                ]
                window = cls._semantic_composite_window(
                    conversation_id,
                    window_id,
                    months,
                    window_rows,
                    observation_artifacts.get(conversation_id),
                    predictive_as_of=predictive_as_of,
                )
                inventory.append(window)
                windows.append((window, window_rows))
            boundary_conversations.append(
                {
                    "conversation_id": conversation_id,
                    "windows": [
                        {
                            "window_id": window["window_id"],
                            "months": window["months"],
                            "source_message_ids": window["source_message_ids"],
                        }
                        for window, _window_rows in windows
                    ],
                }
            )
            for (left_window, left_rows), (right_window, right_rows) in zip(
                windows, windows[1:], strict=False
            ):
                comparison = cls._semantic_month_comparison(
                    conversation_id,
                    left_window,
                    right_window,
                    left_rows,
                    right_rows,
                    vectors,
                    eligibility_policy,
                )
                left_months = set(left_window["months"])
                right_months = set(right_window["months"])
                left_message_ids = set(left_window["source_message_ids"])
                right_message_ids = set(right_window["source_message_ids"])
                comparison["boundary_overlap"] = {
                    "months": sorted(left_months & right_months),
                    "message_count": len(left_message_ids & right_message_ids),
                    "interpretation": (
                        "overlapping_sensitivity_windows_are_correlated_not_independent_replicates"
                    ),
                }
                comparisons.append(comparison)
        boundary_identity = {
            "version": SEMANTIC_WINDOW_BOUNDARY_FAMILY_VERSION,
            "policy": policy,
            "rolling_width_months": rolling_width_months,
            "conversations": boundary_conversations,
        }
        boundary_hash = cls._semantic_boundary_hash(boundary_identity)
        scientific_available = any(
            comparison["scientific_status"] == "available" for comparison in comparisons
        )
        return {
            "status": "available" if comparisons else "unavailable",
            "reason": None if comparisons else "fewer_than_two_realized_windows_per_conversation",
            "policy": policy,
            "role": "sensitivity",
            "automatic_fallback": False,
            "construction_frozen_before_effect_evaluation": True,
            "boundary_selection_uses_effect": False,
            "rolling_width_months": rolling_width_months,
            "realized_boundary_manifest_hash": boundary_hash,
            "window_inventory": inventory,
            "comparisons": comparisons,
            "scientific_status": "available" if scientific_available else "unavailable",
        }

    @classmethod
    def _semantic_occurrence_balanced_sensitivity(
        cls,
        by_conversation: dict[str, list[SemanticScanRow]],
        vectors: dict[str, Any],
        *,
        observation_artifacts: dict[str, ObservationArtifacts],
        predictive_as_of: bool,
        eligibility_policy: dict[str, Any],
        target_occurrences: int,
    ) -> dict[str, Any]:
        if predictive_as_of:
            return {
                "status": "unavailable",
                "reason": "retrospective_occurrence_balancing_not_admitted_for_predictive_as_of",
                "policy": "occurrence_balanced_windows",
                "role": "sensitivity",
                "automatic_fallback": False,
                "target_occurrences_per_window": target_occurrences,
                "predictive_use": "forbidden",
                "construction_frozen_before_effect_evaluation": True,
                "boundary_selection_uses_effect": False,
                "window_inventory": [],
                "comparisons": [],
                "scientific_status": "unavailable",
            }

        inventory: list[dict[str, Any]] = []
        comparisons: list[dict[str, Any]] = []
        boundary_terms: list[dict[str, Any]] = []
        excluded_term_count = 0
        for conversation_id, conversation_rows in sorted(by_conversation.items()):
            term_events: dict[str, list[tuple[int, int]]] = defaultdict(list)
            for index, (_message, revision) in enumerate(conversation_rows):
                counts = Counter(
                    re.findall(
                        r"(?iu)\b[а-яёa-z][а-яёa-z]+\b",
                        revision.text.casefold(),
                    )
                )
                for term, count in counts.items():
                    term_events[term].append((index, count))
            for term in sorted(term_events):
                events = term_events[term]
                total_occurrences = sum(count for _index, count in events)
                if total_occurrences < 2 * target_occurrences:
                    excluded_term_count += 1
                    continue
                term_inventory: list[dict[str, Any]] = []
                windows: list[
                    tuple[dict[str, Any], list[SemanticScanRow]]
                ] = []
                start_index = events[0][0]
                accumulated = 0
                term_window_index = 0
                last_occurrence_index = events[-1][0]
                for event_index, count in events:
                    if event_index < start_index:
                        continue
                    accumulated += count
                    if accumulated < target_occurrences:
                        continue
                    window_rows = conversation_rows[start_index : event_index + 1]
                    months = cls._calendar_months(
                        cls._semantic_month(window_rows[0][0].resolved_timestamp),
                        cls._semantic_month(window_rows[-1][0].resolved_timestamp),
                    )
                    window = cls._semantic_composite_window(
                        conversation_id,
                        f"{term}:{term_window_index}",
                        months,
                        window_rows,
                        observation_artifacts.get(conversation_id),
                        predictive_as_of=False,
                    )
                    window["target_term"] = term
                    window["target_occurrences"] = target_occurrences
                    window["realized_target_occurrences"] = accumulated
                    window["target_met"] = True
                    window["comparison_eligible"] = True
                    term_inventory.append(window)
                    windows.append((window, window_rows))
                    term_window_index += 1
                    start_index = event_index + 1
                    accumulated = 0
                if accumulated > 0 and start_index <= last_occurrence_index:
                    window_rows = conversation_rows[start_index : last_occurrence_index + 1]
                    months = cls._calendar_months(
                        cls._semantic_month(window_rows[0][0].resolved_timestamp),
                        cls._semantic_month(window_rows[-1][0].resolved_timestamp),
                    )
                    window = cls._semantic_composite_window(
                        conversation_id,
                        f"{term}:{term_window_index}",
                        months,
                        window_rows,
                        observation_artifacts.get(conversation_id),
                        predictive_as_of=False,
                    )
                    window["target_term"] = term
                    window["target_occurrences"] = target_occurrences
                    window["realized_target_occurrences"] = accumulated
                    window["target_met"] = False
                    window["comparison_eligible"] = False
                    window["comparison_exclusion_reason"] = (
                        "incomplete_occurrence_target_tail"
                    )
                    term_inventory.append(window)
                if len(windows) < 2:
                    excluded_term_count += 1
                    continue
                inventory.extend(term_inventory)
                boundary_terms.append(
                    {
                        "conversation_id": conversation_id,
                        "term": term,
                        "windows": [
                            {
                                "window_id": window["window_id"],
                                "source_message_ids": window["source_message_ids"],
                                "realized_target_occurrences": window[
                                    "realized_target_occurrences"
                                ],
                                "target_met": window["target_met"],
                                "comparison_eligible": window["target_met"],
                            }
                            for window in term_inventory
                        ],
                    }
                )
                for (left_window, left_rows), (right_window, right_rows) in zip(
                    windows, windows[1:], strict=False
                ):
                    comparison = cls._semantic_month_comparison(
                        conversation_id,
                        left_window,
                        right_window,
                        left_rows,
                        right_rows,
                        vectors,
                        eligibility_policy,
                        term_filter={term},
                    )
                    comparison["target_term"] = term
                    comparison["boundary_target_occurrences"] = target_occurrences
                    comparisons.append(comparison)
        boundary_identity = {
            "version": SEMANTIC_WINDOW_BOUNDARY_FAMILY_VERSION,
            "policy": "occurrence_balanced_windows",
            "target_occurrences_per_window": target_occurrences,
            "terms": boundary_terms,
        }
        boundary_hash = cls._semantic_boundary_hash(boundary_identity)
        scientific_available = any(
            comparison["scientific_status"] == "available" for comparison in comparisons
        )
        return {
            "status": "available" if comparisons else "unavailable",
            "reason": None if comparisons else "no_term_realized_two_occurrence_balanced_windows",
            "policy": "occurrence_balanced_windows",
            "role": "sensitivity",
            "automatic_fallback": False,
            "target_occurrences_per_window": target_occurrences,
            "boundary_granularity": "message",
            "target_semantics": "minimum_occurrences_per_complete_window_at_message_boundary",
            "incomplete_tail_policy": "retain_in_inventory_exclude_from_comparisons",
            "term_universe_policy": (
                "all_conversation_terms_with_at_least_two_frozen_target_occurrence_blocks"
            ),
            "excluded_term_count": excluded_term_count,
            "predictive_use": "forbidden",
            "construction_frozen_before_effect_evaluation": True,
            "boundary_selection_uses_effect": False,
            "realized_boundary_manifest_hash": boundary_hash,
            "window_inventory": inventory,
            "comparisons": comparisons,
            "scientific_status": "available" if scientific_available else "unavailable",
        }

    @classmethod
    def _semantic_sensitivity_specifications(
        cls,
        by_conversation: dict[str, list[SemanticScanRow]],
        vectors: dict[str, Any],
        *,
        observation_artifacts: dict[str, ObservationArtifacts],
        predictive_as_of: bool,
        eligibility_policy: dict[str, Any],
        window_family: dict[str, Any],
    ) -> dict[str, Any]:
        members = window_family["members"]
        output = {
            "calendar_quarters": cls._semantic_calendar_sensitivity(
                by_conversation,
                vectors,
                observation_artifacts=observation_artifacts,
                predictive_as_of=predictive_as_of,
                eligibility_policy=eligibility_policy,
                policy="calendar_quarters",
            )
        }
        rolling = members["rolling_calendar_windows"]
        if rolling["status"] == "enabled":
            output["rolling_calendar_windows"] = cls._semantic_calendar_sensitivity(
                by_conversation,
                vectors,
                observation_artifacts=observation_artifacts,
                predictive_as_of=predictive_as_of,
                eligibility_policy=eligibility_policy,
                policy="rolling_calendar_windows",
                rolling_width_months=int(rolling["window_width_months"]),
            )
        else:
            output["rolling_calendar_windows"] = {
                "status": "unavailable",
                "reason": rolling["reason"],
                "policy": "rolling_calendar_windows",
                "role": "sensitivity",
                "automatic_fallback": False,
                "construction_frozen_before_effect_evaluation": False,
                "window_inventory": [],
                "comparisons": [],
                "scientific_status": "unavailable",
            }
        occurrence = members["occurrence_balanced_windows"]
        if occurrence["status"] == "enabled":
            output["occurrence_balanced_windows"] = (
                cls._semantic_occurrence_balanced_sensitivity(
                    by_conversation,
                    vectors,
                    observation_artifacts=observation_artifacts,
                    predictive_as_of=predictive_as_of,
                    eligibility_policy=eligibility_policy,
                    target_occurrences=int(occurrence["target_occurrences_per_window"]),
                )
            )
        else:
            output["occurrence_balanced_windows"] = {
                "status": "unavailable",
                "reason": occurrence["reason"],
                "policy": "occurrence_balanced_windows",
                "role": "sensitivity",
                "automatic_fallback": False,
                "construction_frozen_before_effect_evaluation": False,
                "predictive_use": "forbidden",
                "window_inventory": [],
                "comparisons": [],
                "scientific_status": "unavailable",
            }
        return output

    @classmethod
    def _semantic_month_comparison(
        cls,
        conversation_id: str,
        left_window: dict[str, Any],
        right_window: dict[str, Any],
        left_rows: list[SemanticScanRow],
        right_rows: list[SemanticScanRow],
        vectors: dict[str, Any],
        eligibility_policy: dict[str, Any],
        term_filter: set[str] | None = None,
    ) -> dict[str, Any]:
        left_terms, left_tokens = cls._semantic_term_support(left_rows)
        right_terms, right_tokens = cls._semantic_term_support(right_rows)
        terms: list[dict[str, Any]] = []
        unavailable_terms: list[dict[str, Any]] = []
        candidate_terms = set(left_terms) | set(right_terms)
        if term_filter is not None:
            candidate_terms &= term_filter
        for term in sorted(candidate_terms):
            left = left_terms.get(term, cls._empty_semantic_term_support())
            right = right_terms.get(term, cls._empty_semantic_term_support())
            left_ids = sorted(
                message_id for message_id in left["message_ids"] if message_id in vectors
            )
            right_ids = sorted(
                message_id for message_id in right["message_ids"] if message_id in vectors
            )
            possible_pairs = len(left_ids) * len(right_ids)
            computational_status = "available"
            computational_reason = None
            apd: float | None = None
            if left["occurrences"] == 0 or right["occurrences"] == 0:
                computational_status = "unavailable"
                computational_reason = "term_absent_in_one_or_both_windows"
            elif not left_ids or not right_ids:
                computational_status = "unavailable"
                computational_reason = "message_proxy_vector_missing_in_one_or_both_windows"
            elif possible_pairs > MAX_EXACT_SEMANTIC_PAIRS:
                computational_status = "unavailable"
                computational_reason = "exact_pair_count_exceeds_bounded_computational_guard"
            else:
                apd = cls._bounded_exact_apd(
                    [vectors[message_id] for message_id in left_ids],
                    [vectors[message_id] for message_id in right_ids],
                )
            thresholds = eligibility_policy["thresholds"]
            left_eligibility = cls._semantic_window_support_eligibility(left, thresholds)
            right_eligibility = cls._semantic_window_support_eligibility(right, thresholds)
            window_statuses = {left_eligibility["status"], right_eligibility["status"]}
            if "unavailable" in window_statuses:
                eligibility_status = "unavailable"
            elif "failed" in window_statuses:
                eligibility_status = "failed"
            else:
                eligibility_status = "passed"
            failed_criteria = [
                f"left:{criterion}"
                for criterion in left_eligibility["failed_criteria"]
            ] + [
                f"right:{criterion}"
                for criterion in right_eligibility["failed_criteria"]
            ]
            if eligibility_status == "unavailable" and not failed_criteria:
                failed_criteria = ["LAB-01_thresholds_not_established"]
            eligibility = {
                "schema": "hetaira.semantic-window-eligibility.v3",
                "policy_version": SEMANTIC_WINDOW_ELIGIBILITY_VERSION,
                "status": eligibility_status,
                "required_contract": "LAB-01",
                "observed": {
                    "left_occurrences": left["occurrences"],
                    "right_occurrences": right["occurrences"],
                    "left_distinct_messages": len(left["message_ids"]),
                    "right_distinct_messages": len(right["message_ids"]),
                    "left_distinct_participants": len(left["participant_ids"]),
                    "right_distinct_participants": len(right["participant_ids"]),
                },
                "thresholds": thresholds,
                "windows": {
                    "left": left_eligibility,
                    "right": right_eligibility,
                },
                "failed_criteria": failed_criteria,
                "recovery_report_id": eligibility_policy.get("recovery_report_id"),
                "recovery_report_hash": eligibility_policy.get("recovery_report_hash"),
            }
            scientific_status = "available" if eligibility_status == "passed" else "unavailable"
            if eligibility_status == "passed":
                scientific_reason = None
            elif eligibility_status == "failed":
                scientific_reason = "frozen_window_support_eligibility_failed"
            else:
                scientific_reason = eligibility_policy.get("reason")
            item = {
                "term": term,
                "status": computational_status,
                "scientific_status": scientific_status,
                "scientific_reason": scientific_reason,
                "reason": computational_reason,
                "average_pairwise_cosine_distance": apd,
                "pair_count": possible_pairs if computational_status == "available" else 0,
                "possible_pair_count": possible_pairs,
                "vector_unit": "distinct_message_containing_term",
                "support": {
                    "left": {
                        "occurrences": left["occurrences"],
                        "distinct_messages": len(left["message_ids"]),
                        "distinct_participants": len(left["participant_ids"]),
                    },
                    "right": {
                        "occurrences": right["occurrences"],
                        "distinct_messages": len(right["message_ids"]),
                        "distinct_participants": len(right["participant_ids"]),
                    },
                },
                "coverage": {
                    "left": left_window["coverage"],
                    "right": right_window["coverage"],
                },
                "controls": {
                    "frequency": {
                        "status": "available",
                        "left_occurrence_rate": left["occurrences"] / left_tokens
                        if left_tokens
                        else None,
                        "right_occurrence_rate": right["occurrences"] / right_tokens
                        if right_tokens
                        else None,
                        "left_token_denominator": left_tokens,
                        "right_token_denominator": right_tokens,
                    },
                    "participant_composition": cls._participant_composition_control(left, right),
                    "topic": {
                        "status": "unavailable",
                        "reason": "pinned_per_message_topic_control_contract_not_defined",
                    },
                },
                "scientific_eligibility": eligibility,
            }
            if computational_status == "available":
                terms.append(item)
            else:
                unavailable_terms.append(item)
        terms.sort(
            key=lambda item: item["average_pairwise_cosine_distance"] or 0,
            reverse=True,
        )
        unavailable_terms.sort(key=lambda item: item["term"])
        scientifically_eligible = [
            item for item in terms if item["scientific_eligibility"]["status"] == "passed"
        ]
        scientific_status = (
            "available" if scientifically_eligible else "unavailable"
        )
        scientific_reason = (
            None
            if scientifically_eligible
            else (
                "no_term_passes_frozen_window_support_eligibility"
                if eligibility_policy["status"] == "available"
                else eligibility_policy["reason"]
            )
        )
        return {
            "conversation_id": conversation_id,
            "left": left_window,
            "right": right_window,
            "status": "available" if terms else "unavailable",
            "reason": None if terms else "no_terms_with_message_proxy_vector_support",
            "scientific_status": scientific_status,
            "scientific_reason": scientific_reason,
            "scientifically_eligible_term_count": len(scientifically_eligible),
            "terms": terms[:50],
            "unavailable_terms": unavailable_terms[:50],
            "unavailable_term_count": len(unavailable_terms),
            "composition": {
                "left_messages": len(left_rows),
                "right_messages": len(right_rows),
                "left_distinct_participants": left_window["distinct_participants"],
                "right_distinct_participants": right_window["distinct_participants"],
                "pooled_estimate": False,
            },
        }

    @staticmethod
    def _empty_semantic_term_support() -> dict[str, Any]:
        return {
            "occurrences": 0,
            "message_ids": set(),
            "participant_ids": set(),
            "participant_occurrences": Counter(),
            "unknown_participant_occurrences": 0,
        }

    @staticmethod
    def _semantic_window_support_eligibility(
        support: dict[str, Any], thresholds: dict[str, int | None]
    ) -> dict[str, Any]:
        observed = {
            "occurrences": int(support["occurrences"]),
            "distinct_messages": len(support["message_ids"]),
            "distinct_participants": len(support["participant_ids"]),
        }
        criteria = {
            "minimum_occurrences": "occurrences",
            "minimum_distinct_messages": "distinct_messages",
            "minimum_distinct_participants": "distinct_participants",
        }
        checks: dict[str, dict[str, Any]] = {}
        failed: list[str] = []
        unavailable = False
        for criterion, observed_key in criteria.items():
            threshold = thresholds.get(criterion)
            if threshold is None:
                checks[criterion] = {
                    "status": "unavailable",
                    "observed": observed[observed_key],
                    "threshold": None,
                    "reason": "LAB-01_threshold_not_established",
                }
                unavailable = True
                continue
            passed = observed[observed_key] >= threshold
            checks[criterion] = {
                "status": "passed" if passed else "failed",
                "observed": observed[observed_key],
                "threshold": threshold,
            }
            if not passed:
                failed.append(criterion)
        status = "unavailable" if unavailable else "failed" if failed else "passed"
        return {
            "status": status,
            "observed": observed,
            "checks": checks,
            "failed_criteria": failed,
        }

    @staticmethod
    def _participant_composition_control(
        left: dict[str, Any], right: dict[str, Any]
    ) -> dict[str, Any]:
        left_counts: Counter[str] = left["participant_occurrences"]
        right_counts: Counter[str] = right["participant_occurrences"]
        left_total = sum(left_counts.values())
        right_total = sum(right_counts.values())
        if not left_total or not right_total:
            return {
                "status": "unavailable",
                "reason": "participant_occurrence_distribution_missing_in_one_or_both_windows",
                "left_distinct_participants": len(left["participant_ids"]),
                "right_distinct_participants": len(right["participant_ids"]),
                "left_unknown_participant_occurrences": left[
                    "unknown_participant_occurrences"
                ],
                "right_unknown_participant_occurrences": right[
                    "unknown_participant_occurrences"
                ],
            }
        participants = set(left_counts) | set(right_counts)
        shared = set(left_counts) & set(right_counts)
        total_variation = 0.5 * sum(
            abs(left_counts[key] / left_total - right_counts[key] / right_total)
            for key in participants
        )
        left_unknown = left["unknown_participant_occurrences"]
        right_unknown = right["unknown_participant_occurrences"]
        status = "partial" if left_unknown or right_unknown else "available"
        return {
            "status": status,
            "reason": (
                "unknown_sender_occurrences_excluded_from_composition_distribution"
                if status == "partial"
                else None
            ),
            "left_distinct_participants": len(left["participant_ids"]),
            "right_distinct_participants": len(right["participant_ids"]),
            "shared_participants": len(shared),
            "union_participants": len(participants),
            "participant_jaccard": len(shared) / len(participants) if participants else None,
            "occurrence_share_total_variation": float(total_variation),
            "left_unknown_participant_occurrences": left_unknown,
            "right_unknown_participant_occurrences": right_unknown,
            "interpretation": "descriptive_composition_shift_control_not_effect_adjustment",
        }

    @staticmethod
    def _semantic_term_support(
        rows: list[SemanticScanRow],
    ) -> tuple[dict[str, dict[str, Any]], int]:
        terms: dict[str, dict[str, Any]] = defaultdict(
            lambda: {
                "occurrences": 0,
                "message_ids": set(),
                "participant_ids": set(),
                "participant_occurrences": Counter(),
                "unknown_participant_occurrences": 0,
            }
        )
        token_count = 0
        for message, revision in rows:
            tokens = re.findall(r"(?iu)\b[а-яёa-z][а-яёa-z]+\b", revision.text.casefold())
            token_count += len(tokens)
            counts = Counter(tokens)
            for term, count in counts.items():
                support = terms[term]
                support["occurrences"] += count
                support["message_ids"].add(message.id)
                if message.sender_id:
                    support["participant_ids"].add(message.sender_id)
                    support["participant_occurrences"][message.sender_id] += count
                else:
                    support["unknown_participant_occurrences"] += count
        return terms, token_count

    @staticmethod
    def _bounded_exact_apd(left: list[Any], right: list[Any]) -> float:
        left_matrix = _dense_vector_block(left)
        right_matrix = _dense_vector_block(right)
        total = 0.0
        count = 0
        for start in range(0, len(left_matrix), 256):
            distances = pairwise_distances(
                left_matrix[start : start + 256], right_matrix, metric="cosine"
            )
            total += float(distances.sum())
            count += int(distances.size)
        return total / count

    @staticmethod
    def _calendar_months(start: str, end: str) -> list[str]:
        start_year, start_month = (int(value) for value in start.split("-"))
        end_year, end_month = (int(value) for value in end.split("-"))
        output: list[str] = []
        year, month = start_year, start_month
        while (year, month) <= (end_year, end_month):
            output.append(f"{year:04d}-{month:02d}")
            month += 1
            if month == 13:
                year += 1
                month = 1
        return output

    @classmethod
    def _temporal_observations(
        cls,
        rows: list[Any],
        *,
        include_calendar_gaps: bool = False,
    ) -> list[dict[str, Any]]:
        grouped: dict[str, list[Any]] = defaultdict(list)
        for message, revision in rows:
            grouped[message.resolved_timestamp.strftime("%Y-%m")].append((message, revision))
        if not grouped:
            return []
        output = []
        months = (
            cls._calendar_months(min(grouped), max(grouped))
            if include_calendar_gaps
            else sorted(grouped)
        )
        for month in months:
            items = grouped.get(month, [])
            if not items:
                output.append(
                    {
                        "month": month,
                        "status": "calendar_gap",
                        "message_count": None,
                        "question_rate": None,
                        "reply_rate": None,
                        "participant_entropy": None,
                        "mean_length": None,
                    }
                )
                continue
            senders = Counter(
                message.sender_id for message, _revision in items if message.sender_id
            )
            total = sum(senders.values())
            shares = [count / total for count in senders.values()] if total else []
            output.append(
                {
                    "month": month,
                    "status": "observed_nonzero",
                    "message_count": len(items),
                    "question_rate": sum("?" in revision.text for _message, revision in items)
                    / len(items),
                    "reply_rate": sum(
                        message.reply_to_external_id is not None for message, _revision in items
                    )
                    / len(items),
                    "participant_entropy": -sum(
                        share * math.log2(share) for share in shares if share
                    ),
                    "mean_length": sum(len(revision.text) for _message, revision in items)
                    / len(items),
                }
            )
        return output

    @staticmethod
    def _max_sse_change(
        array: np.ndarray,
        *,
        minimum_segment_length: int = CHANGE_POINT_MIN_SEGMENT_LENGTH,
    ) -> dict[str, Any] | None:
        if len(array) < minimum_segment_length * 2:
            return None
        total_sse = float(((array - array.mean()) ** 2).sum())
        candidates: list[tuple[float, int]] = []
        for split in range(
            minimum_segment_length,
            len(array) - minimum_segment_length + 1,
        ):
            within = float(
                ((array[:split] - array[:split].mean()) ** 2).sum()
                + ((array[split:] - array[split:].mean()) ** 2).sum()
            )
            candidates.append((total_sse - within, split))
        if not candidates:
            return None
        score, split = max(candidates, key=lambda item: (item[0], -item[1]))
        left_mean = float(array[:split].mean())
        right_mean = float(array[split:].mean())
        absolute_mean_shift = abs(right_mean - left_mean)
        overall_sd = float(array.std())
        return {
            "score": float(score),
            "split_index": int(split),
            "left_mean": left_mean,
            "right_mean": right_mean,
            "absolute_mean_shift": float(absolute_mean_shift),
            "standardized_mean_shift": (
                float(absolute_mean_shift / overall_sd) if overall_sd > 1e-12 else 0.0
            ),
        }

    @staticmethod
    def _calendar_block_permutation(
        array: np.ndarray,
        rng: np.random.Generator,
        *,
        block_size: int,
    ) -> np.ndarray:
        if len(array) <= block_size:
            return array.copy()
        offset = int(rng.integers(0, len(array)))
        rotated = np.concatenate((array[offset:], array[:offset]))
        blocks = [
            rotated[start : start + block_size]
            for start in range(0, len(rotated), block_size)
        ]
        order = rng.permutation(len(blocks))
        return np.concatenate([blocks[int(index)] for index in order])[: len(array)]

    @staticmethod
    def _moving_block_resample(
        residuals: np.ndarray,
        rng: np.random.Generator,
        *,
        block_size: int,
    ) -> np.ndarray:
        if residuals.size == 0:
            return residuals.copy()
        block_size = max(1, min(block_size, len(residuals)))
        values: list[float] = []
        while len(values) < len(residuals):
            start = int(rng.integers(0, len(residuals)))
            values.extend(
                float(residuals[(start + offset) % len(residuals)])
                for offset in range(block_size)
            )
        return np.asarray(values[: len(residuals)], dtype=float)

    @classmethod
    def _change_point_location_uncertainty(
        cls,
        array: np.ndarray,
        labels: list[str],
        observed: dict[str, Any],
        *,
        seed: int,
        draws: int = CHANGE_POINT_LOCATION_BOOTSTRAP_DRAWS,
    ) -> dict[str, Any]:
        split = int(observed["split_index"])
        if (
            split < CHANGE_POINT_MIN_SEGMENT_LENGTH
            or len(array) - split < CHANGE_POINT_MIN_SEGMENT_LENGTH
        ):
            return {"status": "unavailable", "reason": "selected_split_below_minimum_segment"}
        rng = np.random.default_rng(seed)
        left = array[:split]
        right = array[split:]
        left_mean = float(left.mean())
        right_mean = float(right.mean())
        block_size = CHANGE_POINT_NULL_BLOCK_SIZE
        split_indices: list[int] = []
        for _draw in range(draws):
            sampled_left = left_mean + cls._moving_block_resample(
                left - left_mean,
                rng,
                block_size=block_size,
            )
            sampled_right = right_mean + cls._moving_block_resample(
                right - right_mean,
                rng,
                block_size=block_size,
            )
            candidate = cls._max_sse_change(np.concatenate((sampled_left, sampled_right)))
            if candidate is not None:
                split_indices.append(int(candidate["split_index"]))
        if not split_indices:
            return {"status": "unavailable", "reason": "no_bootstrap_candidate_locations"}
        lower = int(np.quantile(split_indices, 0.05, method="nearest"))
        upper = int(np.quantile(split_indices, 0.95, method="nearest"))
        frequencies = Counter(split_indices)
        return {
            "status": "available",
            "method": "segment_residual_moving_block_bootstrap_research_diagnostic",
            "draws": len(split_indices),
            "interval_level": 0.90,
            "lower_split_index": lower,
            "upper_split_index": upper,
            "lower_month": labels[lower],
            "upper_month": labels[upper],
            "selected_month_frequencies": [
                {
                    "month": labels[index],
                    "split_index": index,
                    "count": count,
                }
                for index, count in sorted(frequencies.items())
            ],
            "interpretation": (
                "search-repeated bootstrap location diagnostic; not a calibrated confidence "
                "interval until LAB-01 recovery coverage is evaluated"
            ),
        }

    @classmethod
    def _search_aware_change_point_test(
        cls,
        values: list[float | int | None],
        labels: list[str],
        *,
        requested_draws: int,
        seed: int,
    ) -> dict[str, Any]:
        if len(values) != len(labels):
            raise ValueError("change-point values and labels must have equal length")
        if any(value is None for value in values):
            return {
                "status": "unavailable",
                "reason": "calendar_gap_or_unobserved_month_in_series",
                "minimum_segment_length": CHANGE_POINT_MIN_SEGMENT_LENGTH,
            }
        if len(values) < CHANGE_POINT_MIN_SEGMENT_LENGTH * 2:
            return {
                "status": "unavailable",
                "reason": "fewer_than_minimum_change_point_time_points",
                "minimum_segment_length": CHANGE_POINT_MIN_SEGMENT_LENGTH,
            }
        if requested_draws < 1:
            return {
                "status": "unavailable",
                "reason": "monte_carlo_draw_schedule_unavailable",
                "minimum_segment_length": CHANGE_POINT_MIN_SEGMENT_LENGTH,
            }

        array = np.asarray(values, dtype=float)
        observed = cls._max_sse_change(array)
        if observed is None:
            return {
                "status": "unavailable",
                "reason": "no_admissible_change_point_split",
                "minimum_segment_length": CHANGE_POINT_MIN_SEGMENT_LENGTH,
            }
        observed = {**observed, "month": labels[int(observed["split_index"])]}
        block_size = CHANGE_POINT_NULL_BLOCK_SIZE
        rng = np.random.default_rng(seed)
        null_scores: list[float] = []
        distinct_worlds: set[tuple[float, ...]] = set()
        for _draw in range(requested_draws):
            permuted = cls._calendar_block_permutation(array, rng, block_size=block_size)
            distinct_worlds.add(tuple(float(value) for value in permuted))
            candidate = cls._max_sse_change(permuted)
            if candidate is not None:
                null_scores.append(float(candidate["score"]))
        if not null_scores:
            return {
                "status": "unavailable",
                "reason": "stationary_block_null_produced_no_valid_draws",
                "minimum_segment_length": CHANGE_POINT_MIN_SEGMENT_LENGTH,
            }
        exceedances = sum(score >= float(observed["score"]) for score in null_scores)
        raw_p = (exceedances + 1) / (len(null_scores) + 1)
        return {
            "status": "available",
            "minimum_segment_length": CHANGE_POINT_MIN_SEGMENT_LENGTH,
            "observed": observed,
            "raw_p": float(raw_p),
            "effect_threshold": {
                "status": "unavailable",
                "reason": "LAB-01_development_effect_threshold_not_frozen",
            },
            "null": {
                "version": CHANGE_POINT_NULL_VERSION,
                "method": "random_offset_contiguous_block_permutation",
                "search_aware": True,
                "stationary_null": True,
                "block_size": block_size,
                "requested_draws": requested_draws,
                "attempted_draws": requested_draws,
                "accepted_draws": len(null_scores),
                "distinct_worlds": len(distinct_worlds),
                "minimum_attainable_p": 1 / (len(null_scores) + 1),
                "seed": seed,
            },
            "location_uncertainty": cls._change_point_location_uncertainty(
                array,
                labels,
                observed,
                seed=seed + CHANGE_POINT_LOCATION_SEED_OFFSET,
            ),
        }

    @classmethod
    def _change_point_report(
        cls,
        temporal: list[dict[str, Any]],
        topic: dict[str, Any],
        family: HypothesisFamily,
    ) -> dict[str, Any]:
        labels = [str(item["month"]) for item in temporal]
        message_values: list[float | int | None] = [
            item.get("message_count") for item in temporal
        ]
        topic_series: dict[tuple[str, int], list[float | None]] = {}
        topic_prevalence: dict[str, list[dict[str, Any]]] = {}
        for method, model in topic.get("models", {}).items():
            if model.get("status") != "available":
                continue
            topic_prevalence[method] = []
            for item in model.get("topics", []):
                topic_id = int(item["topic_id"])
                by_month = {
                    str(point["month"]): float(point["share"])
                    for point in item.get("trajectory", [])
                }
                values = [by_month.get(month) for month in labels]
                topic_series[(method, topic_id)] = values
                topic_prevalence[method].append(
                    {
                        "topic_id": topic_id,
                        "series": [
                            {
                                "month": month,
                                "share": value,
                                "status": (
                                    "observed" if value is not None else "calendar_gap"
                                ),
                            }
                            for month, value in zip(labels, values, strict=True)
                        ],
                        "candidates": cls._change_points(values, labels),
                    }
                )

        requested_draws = family.monte_carlo.execution_draws or 0
        seed = family.monte_carlo.seed_schedule[0]
        tests: dict[str, dict[str, Any]] = {}
        raw_p_by_member: dict[str, float | None] = {}
        for member in family.test_universe:
            metadata = member.metadata
            if metadata.get("series") == "message_activity":
                values = message_values
            elif metadata.get("series") == "topic_prevalence":
                key = (str(metadata.get("method")), int(metadata.get("topic_id", -1)))
                values = topic_series.get(key)
                if values is None:
                    result = {
                        "status": "unavailable",
                        "reason": "planned_topic_series_unavailable",
                        "minimum_segment_length": CHANGE_POINT_MIN_SEGMENT_LENGTH,
                    }
                    tests[member.id] = result
                    raw_p_by_member[member.id] = None
                    continue
            else:
                result = {
                    "status": "unavailable",
                    "reason": "unknown_change_point_series",
                    "minimum_segment_length": CHANGE_POINT_MIN_SEGMENT_LENGTH,
                }
                tests[member.id] = result
                raw_p_by_member[member.id] = None
                continue
            result = cls._search_aware_change_point_test(
                values,
                labels,
                requested_draws=requested_draws,
                seed=seed,
            )
            tests[member.id] = result
            raw_p_by_member[member.id] = (
                float(result["raw_p"]) if result.get("status") == "available" else None
            )

        adjusted, correction_status = adjust_family_p_values(raw_p_by_member, family)
        alpha = float(family.monte_carlo.decision_level)
        available_count = 0
        unavailable_count = 0
        ordered_tests: list[dict[str, Any]] = []
        for member in family.test_universe:
            result = tests[member.id]
            if result.get("status") == "available":
                available_count += 1
                adjusted_p = adjusted[member.id]["adjusted_p"]
                decision = (
                    "change_candidate"
                    if adjusted_p is not None and float(adjusted_p) <= alpha
                    else "no_change"
                )
                result = {
                    **result,
                    **adjusted[member.id],
                    "decision": decision,
                    "decision_level": alpha,
                    "scientific_change_claim": {
                        "status": "unavailable",
                        "reason": "LAB-01_recovery_and_effect_threshold_contract_not_evaluated",
                    },
                }
            else:
                unavailable_count += 1
                result = {
                    **result,
                    **adjusted[member.id],
                    "decision": "unavailable",
                }
            ordered_tests.append(
                {
                    "member_id": member.id,
                    "label": member.label,
                    "metadata": member.metadata,
                    **result,
                }
            )

        if available_count == 0:
            inference_status = "unavailable"
            inference_reason = "no_change_point_family_member_has_valid_calendar_complete_input"
        elif unavailable_count:
            inference_status = "partial"
            inference_reason = "some_predeclared_family_members_are_unavailable"
        else:
            inference_status = "available"
            inference_reason = None
        return {
            "calendar_timeline": [
                {
                    "month": item["month"],
                    "status": item.get("status", "observed_nonzero"),
                    "message_activity": item.get("message_count"),
                }
                for item in temporal
            ],
            "message_activity": cls._change_points(message_values, labels),
            "topic_prevalence": topic_prevalence,
            "hypothesis_family": family.model_dump(mode="json"),
            "search_aware_inference": {
                "status": inference_status,
                "reason": inference_reason,
                "family_size": len(family.test_universe),
                "available_tests": available_count,
                "unavailable_tests": unavailable_count,
                "correction_status": correction_status,
                "tests": ordered_tests,
            },
            "inference_status": inference_status,
            "inference_reason": inference_reason,
            "descriptive_only": available_count == 0,
        }

    @staticmethod
    def _change_points(
        values: list[float | int | None],
        labels: list[str],
    ) -> list[dict[str, Any]]:
        if len(values) != len(labels) or len(values) < CHANGE_POINT_MIN_SEGMENT_LENGTH * 2:
            return []
        if any(value is None for value in values):
            return []
        array = np.asarray(values, dtype=float)
        binary = SemanticStateService._max_sse_change(array)
        if binary is None:
            return []
        centered = array - array.mean()
        cusum = np.cumsum(centered)
        admissible = range(
            CHANGE_POINT_MIN_SEGMENT_LENGTH,
            len(array) - CHANGE_POINT_MIN_SEGMENT_LENGTH + 1,
        )
        cusum_split = max(
            admissible,
            key=lambda split: (abs(float(cusum[split - 1])), -split),
        )
        return [
            {
                "method": "binary_segmentation_sse",
                "month": labels[int(binary["split_index"])],
                "score": float(binary["score"]),
            },
            {
                "method": "cusum_max_deviation",
                "month": labels[cusum_split],
                "score": float(abs(cusum[cusum_split - 1])),
            },
        ]

    @staticmethod
    def _state_log_emissions(
        values: np.ndarray,
        means: np.ndarray,
        variances: np.ndarray,
    ) -> np.ndarray:
        return np.asarray(
            [
                [
                    -0.5
                    * float(
                        (
                            np.log(2 * np.pi * variances[state])
                            + ((row - means[state]) ** 2) / variances[state]
                        ).sum()
                    )
                    for state in range(len(means))
                ]
                for row in values
            ]
        )

    @classmethod
    def _generic_state_parameters(
        cls,
        values: np.ndarray,
        labels: np.ndarray,
        state_count: int,
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        overall_mean = values.mean(axis=0)
        means = np.asarray(
            [
                values[labels == state].mean(axis=0)
                if np.any(labels == state)
                else overall_mean
                for state in range(state_count)
            ]
        )
        variances = np.asarray(
            [
                values[labels == state].var(axis=0) + 0.1
                if np.any(labels == state)
                else np.ones(values.shape[1])
                for state in range(state_count)
            ]
        )
        transitions = np.ones((state_count, state_count), dtype=float)
        for left, right in zip(labels[:-1], labels[1:], strict=True):
            transitions[int(left), int(right)] += 1
        transitions /= transitions.sum(axis=1, keepdims=True)
        return (
            means,
            variances,
            transitions,
            cls._state_log_emissions(values, means, variances),
        )

    @classmethod
    def _viterbi_labels(
        cls,
        log_emit: np.ndarray,
        transitions: np.ndarray,
    ) -> np.ndarray:
        state_count = log_emit.shape[1]
        dp = np.zeros_like(log_emit)
        back = np.zeros_like(log_emit, dtype=int)
        dp[0] = -math.log(state_count) + log_emit[0]
        log_transitions = np.log(transitions)
        for index in range(1, len(log_emit)):
            for state in range(state_count):
                candidates = dp[index - 1] + log_transitions[:, state]
                back[index, state] = int(np.argmax(candidates))
                dp[index, state] = candidates[back[index, state]] + log_emit[index, state]
        labels = np.zeros(len(log_emit), dtype=int)
        labels[-1] = int(np.argmax(dp[-1]))
        for index in range(len(log_emit) - 2, -1, -1):
            labels[index] = back[index + 1, labels[index + 1]]
        return labels

    @classmethod
    def _forward_log_probabilities(
        cls,
        log_emit: np.ndarray,
        transitions: np.ndarray,
        *,
        initial_probabilities: np.ndarray | None = None,
    ) -> tuple[np.ndarray, float]:
        state_count = log_emit.shape[1]
        initial = (
            np.asarray(initial_probabilities, dtype=float)
            if initial_probabilities is not None
            else np.full(state_count, 1 / state_count, dtype=float)
        )
        initial = np.clip(initial, 1e-12, None)
        initial /= initial.sum()
        log_alpha = np.full_like(log_emit, -np.inf, dtype=float)
        log_alpha[0] = np.log(initial) + log_emit[0]
        log_transitions = np.log(transitions)
        for index in range(1, len(log_emit)):
            for state in range(state_count):
                log_alpha[index, state] = (
                    cls._logsumexp(log_alpha[index - 1] + log_transitions[:, state])
                    + log_emit[index, state]
                )
        return log_alpha, cls._logsumexp(log_alpha[-1])

    @classmethod
    def _posterior_state_probabilities(
        cls,
        log_emit: np.ndarray,
        transitions: np.ndarray,
    ) -> np.ndarray:
        log_alpha, _log_likelihood = cls._forward_log_probabilities(log_emit, transitions)
        log_beta = np.zeros_like(log_emit, dtype=float)
        log_transitions = np.log(transitions)
        for index in range(len(log_emit) - 2, -1, -1):
            for state in range(log_emit.shape[1]):
                log_beta[index, state] = cls._logsumexp(
                    log_transitions[state]
                    + log_emit[index + 1]
                    + log_beta[index + 1]
                )
        posterior = np.zeros_like(log_emit, dtype=float)
        for index in range(len(log_emit)):
            log_joint = log_alpha[index] + log_beta[index]
            log_joint -= cls._logsumexp(log_joint)
            posterior[index] = np.exp(log_joint)
        return posterior

    @staticmethod
    def _initial_state_labels(
        values: np.ndarray,
        state_count: int,
        seed: int,
    ) -> np.ndarray:
        if state_count == 1:
            return np.zeros(len(values), dtype=int)
        rng = np.random.default_rng(seed)
        direction = rng.normal(size=values.shape[1])
        norm = float(np.linalg.norm(direction))
        if norm <= 1e-12:
            direction = np.ones(values.shape[1], dtype=float)
            norm = float(np.linalg.norm(direction))
        projection = values @ (direction / norm)
        order = np.argsort(projection, kind="stable")
        labels = np.zeros(len(values), dtype=int)
        for rank, index in enumerate(order):
            labels[int(index)] = min(state_count - 1, rank * state_count // len(values))
        return labels

    @classmethod
    def _fit_generic_state_model(
        cls,
        values: np.ndarray,
        state_count: int,
        seed: int,
    ) -> dict[str, Any]:
        if len(values) < max(2, state_count):
            return {
                "status": "unavailable",
                "reason": "fewer_observations_than_required_states",
                "state_count": state_count,
                "seed": seed,
            }
        labels = cls._initial_state_labels(values, state_count, seed)
        converged = state_count == 1
        iterations = 1 if state_count == 1 else 0
        if state_count > 1:
            for iteration in range(20):
                iterations = iteration + 1
                means, variances, transitions, log_emit = cls._generic_state_parameters(
                    values,
                    labels,
                    state_count,
                )
                updated = cls._viterbi_labels(log_emit, transitions)
                if np.array_equal(updated, labels):
                    converged = True
                    break
                labels = updated
        means, variances, transitions, log_emit = cls._generic_state_parameters(
            values,
            labels,
            state_count,
        )
        _log_alpha, log_likelihood = cls._forward_log_probabilities(log_emit, transitions)
        posterior = cls._posterior_state_probabilities(log_emit, transitions)
        return {
            "status": "available" if converged else "unavailable",
            "reason": None if converged else "hard_em_iteration_limit_reached",
            "state_count": state_count,
            "seed": seed,
            "converged": converged,
            "iterations": iterations,
            "labels": labels,
            "means": means,
            "variances": variances,
            "transitions": transitions,
            "log_emit": log_emit,
            "log_likelihood": float(log_likelihood),
            "posterior": posterior,
        }

    @classmethod
    def _fit_generic_state_multistart(
        cls,
        values: np.ndarray,
        state_count: int,
        *,
        seeds: tuple[int, ...] = STATE_COMPARISON_INITIALIZATION_SEEDS,
    ) -> dict[str, Any]:
        effective_seeds = (0,) if state_count == 1 else seeds
        fits = [cls._fit_generic_state_model(values, state_count, seed) for seed in effective_seeds]
        available = [fit for fit in fits if fit.get("status") == "available"]
        candidates = available or [fit for fit in fits if "log_likelihood" in fit]
        if not candidates:
            return {
                "status": "unavailable",
                "reason": "all_initializations_failed",
                "state_count": state_count,
                "initializations": fits,
            }
        selected = max(
            candidates,
            key=lambda fit: (float(fit["log_likelihood"]), -int(fit["seed"])),
        )
        return {
            **selected,
            "status": "available" if available else "unavailable",
            "reason": None if available else "no_converged_initialization",
            "initializations": [
                {
                    "seed": int(fit["seed"]),
                    "status": fit["status"],
                    "reason": fit.get("reason"),
                    "converged": bool(fit.get("converged", False)),
                    "iterations": fit.get("iterations"),
                    "log_likelihood": fit.get("log_likelihood"),
                }
                for fit in fits
            ],
            "selected_seed": int(selected["seed"]),
        }

    @staticmethod
    def _state_parameter_count(state_count: int, feature_count: int) -> int:
        return 2 * state_count * feature_count + state_count * (state_count - 1)

    @staticmethod
    def _state_transition_counts(labels: np.ndarray, state_count: int) -> np.ndarray:
        counts = np.zeros((state_count, state_count), dtype=int)
        for left, right in zip(labels[:-1], labels[1:], strict=True):
            counts[int(left), int(right)] += 1
        return counts

    @staticmethod
    def _state_label_alignment(
        reference: np.ndarray,
        candidate: np.ndarray,
        state_count: int,
    ) -> dict[str, Any]:
        if len(reference) != len(candidate):
            return {"status": "unavailable", "reason": "evaluation_populations_differ"}
        best_mapping: dict[int, int] | None = None
        best_agreement = -1.0
        for permutation in permutations(range(state_count)):
            mapping = {
                candidate_state: permutation[candidate_state]
                for candidate_state in range(state_count)
            }
            aligned = np.asarray([mapping[int(label)] for label in candidate], dtype=int)
            agreement = float(np.mean(reference == aligned))
            if agreement > best_agreement:
                best_agreement = agreement
                best_mapping = mapping
        assert best_mapping is not None
        aligned = np.asarray([best_mapping[int(label)] for label in candidate], dtype=int)
        return {
            "status": "available",
            "mapping": {f"state_{key}": f"state_{value}" for key, value in best_mapping.items()},
            "assignment_agreement": best_agreement,
            "adjusted_rand_index": float(adjusted_rand_score(reference, aligned)),
        }

    @staticmethod
    def _state_block_bootstrap_indices(
        count: int,
        rng: np.random.Generator,
        *,
        block_size: int = STATE_BOOTSTRAP_BLOCK_SIZE,
    ) -> np.ndarray:
        indices: list[int] = []
        while len(indices) < count:
            start = int(rng.integers(0, count))
            indices.extend((start + offset) % count for offset in range(block_size))
        return np.asarray(indices[:count], dtype=int)

    @classmethod
    def _state_held_out_likelihood(
        cls,
        matrix: np.ndarray,
        state_count: int,
    ) -> dict[str, Any]:
        if len(matrix) < 8:
            return {
                "status": "unavailable",
                "reason": "fewer_than_8_time_points_for_chronological_holdout",
                "fit_scope": "chronological_training_prefix",
            }
        train_count = max(6, int(math.floor(len(matrix) * 0.75)))
        if len(matrix) - train_count < 2:
            train_count = len(matrix) - 2
        if train_count < 6:
            return {
                "status": "unavailable",
                "reason": "training_prefix_below_6_time_points",
                "fit_scope": "chronological_training_prefix",
            }
        training = matrix[:train_count]
        holdout = matrix[train_count:]
        center = training.mean(axis=0)
        scale = training.std(axis=0)
        scale[scale == 0] = 1
        training_values = (training - center) / scale
        holdout_values = (holdout - center) / scale
        fitted = cls._fit_generic_state_multistart(training_values, state_count)
        if fitted.get("status") != "available":
            return {
                "status": "unavailable",
                "reason": fitted.get("reason", "training_fit_unavailable"),
                "fit_scope": "chronological_training_prefix",
                "train_time_points": train_count,
                "held_out_time_points": len(holdout),
            }
        train_log_alpha, _train_log_likelihood = cls._forward_log_probabilities(
            fitted["log_emit"],
            fitted["transitions"],
        )
        final_log = train_log_alpha[-1] - cls._logsumexp(train_log_alpha[-1])
        final_probabilities = np.exp(final_log)
        predictive_initial = final_probabilities @ fitted["transitions"]
        held_out_log_emit = cls._state_log_emissions(
            holdout_values,
            fitted["means"],
            fitted["variances"],
        )
        _held_out_alpha, held_out_log_likelihood = cls._forward_log_probabilities(
            held_out_log_emit,
            fitted["transitions"],
            initial_probabilities=predictive_initial,
        )
        return {
            "status": "available",
            "fit_scope": "chronological_training_prefix",
            "transform_scope": "center_and_scale_fit_on_training_prefix_only",
            "train_time_points": train_count,
            "held_out_time_points": len(holdout),
            "train_end_index": train_count - 1,
            "held_out_start_index": train_count,
            "log_likelihood": float(held_out_log_likelihood),
            "mean_log_likelihood_per_time_point": float(held_out_log_likelihood / len(holdout)),
            "selected_seed": fitted["selected_seed"],
            "initializations": fitted["initializations"],
        }

    @classmethod
    def _state_bootstrap_stability(
        cls,
        matrix: np.ndarray,
        state_count: int,
        reference_labels: np.ndarray,
    ) -> dict[str, Any]:
        if state_count == 1:
            return {
                "status": "not_applicable",
                "reason": "one_state_baseline_has_no_exchangeable_latent_labels",
            }
        results: list[dict[str, Any]] = []
        failures: list[dict[str, Any]] = []
        for seed in STATE_BOOTSTRAP_SEEDS:
            rng = np.random.default_rng(seed)
            indices = cls._state_block_bootstrap_indices(len(matrix), rng)
            sampled = matrix[indices]
            center = sampled.mean(axis=0)
            scale = sampled.std(axis=0)
            scale[scale == 0] = 1
            sampled_values = (sampled - center) / scale
            fitted = cls._fit_generic_state_multistart(
                sampled_values,
                state_count,
                seeds=(seed, seed + 1, seed + 2),
            )
            if fitted.get("status") != "available":
                failures.append(
                    {"seed": seed, "reason": fitted.get("reason", "bootstrap_fit_unavailable")}
                )
                continue
            evaluation_values = (matrix - center) / scale
            evaluation_log_emit = cls._state_log_emissions(
                evaluation_values,
                fitted["means"],
                fitted["variances"],
            )
            candidate_labels = cls._viterbi_labels(
                evaluation_log_emit,
                fitted["transitions"],
            )
            alignment = cls._state_label_alignment(
                reference_labels,
                candidate_labels,
                state_count,
            )
            if alignment.get("status") != "available":
                failures.append({"seed": seed, "reason": alignment.get("reason")})
                continue
            results.append(
                {
                    "seed": seed,
                    "sampled_indices": indices.tolist(),
                    "alignment": alignment,
                    "selected_initialization_seed": fitted["selected_seed"],
                }
            )
        if not results:
            return {
                "status": "unavailable",
                "reason": "no_successful_block_bootstrap_fit",
                "resampling_unit": "contiguous_time_block",
                "block_size": STATE_BOOTSTRAP_BLOCK_SIZE,
                "requested_draws": len(STATE_BOOTSTRAP_SEEDS),
                "successful_draws": 0,
                "failures": failures,
            }
        return {
            "status": "available" if len(results) == len(STATE_BOOTSTRAP_SEEDS) else "partial",
            "resampling_unit": "contiguous_time_block",
            "block_size": STATE_BOOTSTRAP_BLOCK_SIZE,
            "requested_draws": len(STATE_BOOTSTRAP_SEEDS),
            "successful_draws": len(results),
            "mean_aligned_assignment_agreement": float(
                np.mean([item["alignment"]["assignment_agreement"] for item in results])
            ),
            "mean_adjusted_rand_index": float(
                np.mean([item["alignment"]["adjusted_rand_index"] for item in results])
            ),
            "draws": results,
            "failures": failures,
        }

    @classmethod
    def _state_comparison_model(
        cls,
        observations: list[dict[str, Any]],
        matrix: np.ndarray,
        state_count: int,
    ) -> dict[str, Any]:
        if state_count > 1 and not bool(np.any(np.ptp(matrix, axis=0) > 1e-12)):
            return {
                "status": "unavailable",
                "reason": "insufficient_feature_variation_for_latent_state_challenger",
                "state_count": state_count,
                "role": "latent_state_challenger",
                "states_are_unlabeled": True,
                "initializations": [],
                "held_out_likelihood": {
                    "status": "unavailable",
                    "reason": "insufficient_feature_variation_for_latent_state_challenger",
                    "fit_scope": "chronological_training_prefix",
                },
                "bootstrap_stability": {
                    "status": "unavailable",
                    "reason": "insufficient_feature_variation_for_latent_state_challenger",
                },
            }
        center = matrix.mean(axis=0)
        scale = matrix.std(axis=0)
        scale[scale == 0] = 1
        values = (matrix - center) / scale
        fitted = cls._fit_generic_state_multistart(values, state_count)
        if fitted.get("status") != "available":
            return {
                "status": "unavailable",
                "reason": fitted.get("reason", "state_model_fit_unavailable"),
                "state_count": state_count,
                "role": (
                    "no_latent_structure_baseline"
                    if state_count == 1
                    else "latent_state_challenger"
                ),
                "initializations": fitted.get("initializations", []),
                "held_out_likelihood": cls._state_held_out_likelihood(matrix, state_count),
            }
        labels = np.asarray(fitted["labels"], dtype=int)
        posterior = np.asarray(fitted["posterior"], dtype=float)
        transition_counts = cls._state_transition_counts(labels, state_count)
        occupancy = {
            f"state_{state}": int(np.count_nonzero(labels == state))
            for state in range(state_count)
        }
        outgoing = transition_counts.sum(axis=1)
        parameter_count = cls._state_parameter_count(state_count, matrix.shape[1])
        log_likelihood = float(fitted["log_likelihood"])
        aic = 2 * parameter_count - 2 * log_likelihood
        bic = parameter_count * math.log(len(matrix)) - 2 * log_likelihood
        return {
            "status": "available",
            "state_count": state_count,
            "role": (
                "no_latent_structure_baseline"
                if state_count == 1
                else "latent_state_challenger"
            ),
            "states_are_unlabeled": state_count > 1,
            "fit_method": (
                "single_diagonal_gaussian_no_latent_structure"
                if state_count == 1
                else "diagonal_gaussian_hmm_hard_em_viterbi_diagnostic"
            ),
            "selected_initialization_seed": fitted["selected_seed"],
            "initializations": fitted["initializations"],
            "sequence": [
                {"month": item["month"], "state": f"state_{int(label)}"}
                for item, label in zip(observations, labels, strict=True)
            ],
            "posterior_probabilities": [
                {
                    "month": item["month"],
                    "probabilities": {
                        f"state_{state}": float(probabilities[state])
                        for state in range(state_count)
                    },
                }
                for item, probabilities in zip(observations, posterior, strict=True)
            ],
            "posterior_probability_semantics": (
                "forward_backward_smoothing_under_selected_hard_em_parameters; "
                "not_calibrated_probability_of_true_state_identity"
            ),
            "occupancy": occupancy,
            "transition_counts": transition_counts.tolist(),
            "outgoing_transition_support": {
                f"state_{state}": int(outgoing[state]) for state in range(state_count)
            },
            "transition_matrix": fitted["transitions"].tolist(),
            "state_means_standardized": fitted["means"].tolist(),
            "state_variances_standardized": fitted["variances"].tolist(),
            "log_likelihood": log_likelihood,
            "information_criteria": {
                "status": "diagnostic_hard_em_likelihood_approximation",
                "parameter_count": parameter_count,
                "parameter_count_basis": (
                    "diagonal_gaussian_means_and_variances_plus_free_transition_rows; "
                    "uniform_initial_distribution_fixed"
                ),
                "aic": float(aic),
                "bic": float(bic),
            },
            "held_out_likelihood": cls._state_held_out_likelihood(matrix, state_count),
            "bootstrap_stability": cls._state_bootstrap_stability(
                matrix,
                state_count,
                labels,
            ),
        }

    @classmethod
    def _state_reliability_report(
        cls,
        observations: list[dict[str, Any]],
        *,
        scientific_state_estimates: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        estimate_status = scientific_state_estimates or {
            "status": "unavailable",
            "reason": LAB_01_RECOVERY_REASON,
        }
        base = {
            "schema": "hetaira.latent-state-reliability.v1",
            "scientific_status": "diagnostic_only",
            "scientific_state_estimates": estimate_status,
            "comparison_policy": {
                "state_counts": [1, 2, 3],
                "initialization_seeds": list(STATE_COMPARISON_INITIALIZATION_SEEDS),
                "state_identity": "unlabeled_exchangeable_for_two_and_three_state_models",
                "model_selection_claim": "none_until_recovery_and_independent_evaluation",
            },
        }
        if len(observations) < 6:
            return {
                **base,
                "status": "unavailable",
                "reason": "fewer_than_6_time_points",
                "held_out_policy": {
                    "status": "unavailable",
                    "reason": "fewer_than_8_time_points_for_chronological_holdout",
                    "training_fraction": 0.75,
                    "minimum_training_time_points": 6,
                    "minimum_held_out_time_points": 2,
                },
                "models": {},
            }
        matrix = np.asarray(
            [[item[key] for key in STATE_FEATURES] for item in observations],
            dtype=float,
        )
        held_out_available = len(observations) >= 8
        models = {
            str(state_count): cls._state_comparison_model(
                observations,
                matrix,
                state_count,
            )
            for state_count in (1, 2, 3)
        }
        available_count = sum(model.get("status") == "available" for model in models.values())
        all_available = available_count == len(models)
        return {
            **base,
            "status": (
                "available"
                if all_available and held_out_available
                else "partial"
                if available_count
                else "unavailable"
            ),
            "reason": (
                None
                if all_available and held_out_available
                else "some_state_model_comparisons_or_holdout_diagnostics_unavailable"
                if available_count
                else "all_state_model_comparisons_unavailable"
            ),
            "features": list(STATE_FEATURES),
            "time_points": len(observations),
            "held_out_policy": {
                "status": "available" if held_out_available else "unavailable",
                "reason": (
                    None
                    if held_out_available
                    else "fewer_than_8_time_points_for_chronological_holdout"
                ),
                "training_fraction": 0.75,
                "minimum_training_time_points": 6,
                "minimum_held_out_time_points": 2,
                "future_rows_allowed_in_fit": False,
            },
            "models": models,
        }

    @classmethod
    def _state_model(
        cls,
        observations: list[dict[str, Any]],
        temporal_scope: dict[str, Any],
        recovery_binding: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        fitted = cls._fit_state_parameters(observations)
        fit_eligibility = cls._state_fit_eligibility(
            observations,
            fitted,
            recovery_binding=recovery_binding,
        )
        reliability = cls._state_reliability_report(observations)
        scientific_state_estimates = cls._scientific_state_estimates(
            fit_eligibility,
            reliability_status=reliability["status"],
        )
        reliability["scientific_state_estimates"] = scientific_state_estimates
        if fitted is None:
            return {
                "status": "unavailable",
                "reason": "fewer_than_6_time_points",
                "inference_mode": "FULL_SERIES_VITERBI_SMOOTHING",
                "predictive_eligible": False,
                "fit_eligibility": fit_eligibility,
                "scientific_state_estimates": scientific_state_estimates,
                "reliability": reliability,
                "temporal_scope": cls._fit_scope(temporal_scope),
            }
        labels = fitted["labels"]
        means = fitted["means"]
        variances = fitted["variances"]
        transitions = fitted["transitions"]
        return {
            "status": "available",
            "method": "two_state_diagonal_gaussian_hmm_hard_em_diagnostic",
            "inference_mode": "FULL_SERIES_VITERBI_SMOOTHING",
            "predictive_eligible": False,
            "features": fitted["keys"],
            "states_are_unlabeled": True,
            "sequence": [
                {"month": item["month"], "state": f"state_{int(state)}"}
                for item, state in zip(observations, labels, strict=True)
            ],
            "transition_matrix": transitions.tolist(),
            "state_means_standardized": means.tolist(),
            "state_variances_standardized": variances.tolist(),
            "fit_eligibility": fit_eligibility,
            "scientific_state_estimates": scientific_state_estimates,
            "reliability": reliability,
            "temporal_scope": cls._fit_scope(temporal_scope),
        }

    @classmethod
    def _filtered_state_model(
        cls,
        observations: list[dict[str, Any]],
        temporal_scope: dict[str, Any],
        recovery_binding: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        fitted = cls._fit_state_parameters(observations)
        fit_eligibility = cls._state_fit_eligibility(
            observations,
            fitted,
            recovery_binding=recovery_binding,
        )
        reliability = cls._state_reliability_report(observations)
        scientific_state_estimates = cls._scientific_state_estimates(
            fit_eligibility,
            reliability_status=reliability["status"],
        )
        reliability["scientific_state_estimates"] = scientific_state_estimates
        if fitted is None:
            return {
                "status": "unavailable",
                "reason": "fewer_than_6_time_points",
                "inference_mode": "FORWARD_FILTER_AT_PREDICTION_TIME",
                "predictive_eligible": True,
                "fit_eligibility": fit_eligibility,
                "scientific_state_estimates": scientific_state_estimates,
                "reliability": reliability,
                "temporal_scope": cls._fit_scope(temporal_scope),
            }
        means = fitted["means"]
        variances = fitted["variances"]
        transitions = fitted["transitions"]
        log_emit = fitted["log_emit"]
        log_alpha = np.full((len(observations), 2), -np.inf)
        log_alpha[0] = math.log(0.5) + log_emit[0]
        log_alpha[0] -= cls._logsumexp(log_alpha[0])
        log_transitions = np.log(transitions)
        for index in range(1, len(observations)):
            for state in range(2):
                log_alpha[index, state] = (
                    cls._logsumexp(log_alpha[index - 1] + log_transitions[:, state])
                    + log_emit[index, state]
                )
            log_alpha[index] -= cls._logsumexp(log_alpha[index])
        probabilities = np.exp(log_alpha[-1])
        state = int(np.argmax(probabilities))
        return {
            "status": "available",
            "method": "two_state_diagonal_gaussian_hmm_hard_em_forward_filter_diagnostic",
            "inference_mode": "FORWARD_FILTER_AT_PREDICTION_TIME",
            "predictive_eligible": True,
            "features": fitted["keys"],
            "states_are_unlabeled": True,
            "sequence": [
                {
                    "month": observations[-1]["month"],
                    "state": f"state_{state}",
                }
            ],
            "as_of_state": {
                "month": observations[-1]["month"],
                "state": f"state_{state}",
                "probabilities": {
                    "state_0": float(probabilities[0]),
                    "state_1": float(probabilities[1]),
                },
            },
            "transition_matrix": transitions.tolist(),
            "state_means_standardized": means.tolist(),
            "state_variances_standardized": variances.tolist(),
            "fit_eligibility": fit_eligibility,
            "scientific_state_estimates": scientific_state_estimates,
            "reliability": reliability,
            "temporal_scope": cls._fit_scope(temporal_scope),
        }

    @classmethod
    def _fit_state_parameters(
        cls, observations: list[dict[str, Any]]
    ) -> dict[str, Any] | None:
        if len(observations) < 6:
            return None
        keys = list(STATE_FEATURES)
        matrix = np.asarray([[item[key] for key in keys] for item in observations], dtype=float)
        scale = matrix.std(axis=0)
        scale[scale == 0] = 1
        values = (matrix - matrix.mean(axis=0)) / scale
        labels = (values[:, 0] > np.median(values[:, 0])).astype(int)
        converged = False
        iteration_count = 0
        for iteration in range(8):
            iteration_count = iteration + 1
            means, variances, transitions, log_emit = cls._state_parameters(values, labels)
            dp = np.zeros_like(log_emit)
            back = np.zeros_like(log_emit, dtype=int)
            dp[0] = math.log(0.5) + log_emit[0]
            for index in range(1, len(values)):
                for state in range(2):
                    candidates = dp[index - 1] + np.log(transitions[:, state])
                    back[index, state] = int(np.argmax(candidates))
                    dp[index, state] = candidates[back[index, state]] + log_emit[index, state]
            updated = np.zeros(len(values), dtype=int)
            updated[-1] = int(np.argmax(dp[-1]))
            for index in range(len(values) - 2, -1, -1):
                updated[index] = back[index + 1, updated[index + 1]]
            if np.array_equal(updated, labels):
                converged = True
                break
            labels = updated
        means, variances, transitions, log_emit = cls._state_parameters(values, labels)
        return {
            "keys": keys,
            "values": values,
            "labels": labels,
            "means": means,
            "variances": variances,
            "transitions": transitions,
            "log_emit": log_emit,
            "converged": converged,
            "iterations": iteration_count,
        }

    @classmethod
    def _state_fit_eligibility(
        cls,
        observations: list[dict[str, Any]],
        fitted: dict[str, Any] | None,
        *,
        recovery_binding: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        keys = list(STATE_FEATURES)
        matrix = (
            np.asarray([[item[key] for key in keys] for item in observations], dtype=float)
            if observations
            else np.empty((0, len(keys)), dtype=float)
        )
        guard_passed = len(observations) >= 6
        guard = computational_guard(
            "hmm_minimum_time_points",
            passed=guard_passed,
            requirements={"time_points_minimum": 6},
            observed={"time_points": len(observations)},
            reason=None if guard_passed else "fewer_than_6_time_points",
        )
        variation_checks = [
            eligibility_check(
                f"feature_variation:{name}",
                bool(len(observations) > 1 and np.ptp(matrix[:, index]) > 1e-12),
                observed=(
                    float(np.ptp(matrix[:, index])) if len(observations) > 1 else 0.0
                ),
                requirement="nonzero_observed_range",
                reason=(
                    None
                    if len(observations) > 1 and np.ptp(matrix[:, index]) > 1e-12
                    else "feature_has_no_observed_variation"
                ),
            )
            for index, name in enumerate(keys)
        ]
        parameter_count = 4 * len(keys) + 2
        effective_information: dict[str, Any] = {
            "time_points": len(observations),
            "feature_count": len(keys),
            "observed_transition_opportunities": max(len(observations) - 1, 0),
        }
        recovery_eligibility = cls._production_recovery_eligibility(
            recovery_binding
            or cls._unavailable_engine_recovery_binding(LATENT_STATE_RECOVERY_ENGINE),
            effective_information,
        )
        if fitted is None:
            return recovery_gated_fit_eligibility(
                computational_guard_payload=guard,
                parameter_count=parameter_count,
                parameter_count_basis=(
                    "two_states_times_diagonal_gaussian_means_and_variances_plus_"
                    "two_free_transition_probabilities; equal_initial_distribution_fixed"
                ),
                effective_information=effective_information,
                variation_checks=variation_checks,
                identifiability_checks=[
                    eligibility_check(
                        "state_occupancy_and_transition_support",
                        None,
                        reason="fit_not_attempted_below_legacy_computational_guard",
                    )
                ],
                optimization=optimization_diagnostics(
                    "hard_em_viterbi_reassignment",
                    attempted=False,
                    converged=None,
                    status="not_attempted",
                    message="fewer_than_6_time_points",
                ),
                fit_available=False,
                unavailable_reason="fewer_than_6_time_points",
                recovery_eligibility=recovery_eligibility,
            )

        labels = fitted["labels"]
        occupancy = {
            f"state_{state}": int(np.count_nonzero(labels == state)) for state in range(2)
        }
        transition_counts = np.zeros((2, 2), dtype=int)
        for left, right in zip(labels[:-1], labels[1:], strict=True):
            transition_counts[int(left), int(right)] += 1
        outgoing_transition_counts = transition_counts.sum(axis=1)
        centered = matrix - matrix.mean(axis=0, keepdims=True)
        feature_rank = int(np.linalg.matrix_rank(centered)) if centered.size else 0
        effective_information.update(
            {
                "state_occupancy": occupancy,
                "observed_transition_counts": transition_counts.tolist(),
            }
        )
        identifiability_checks = [
            eligibility_check(
                "both_states_occupied",
                all(count > 0 for count in occupancy.values()),
                observed=occupancy,
                requirement="positive_occupancy_for_each_state",
                reason=(
                    None
                    if all(count > 0 for count in occupancy.values())
                    else "one_or_more_states_have_zero_occupancy"
                ),
            ),
            eligibility_check(
                "observed_feature_rank",
                feature_rank == len(keys),
                observed=feature_rank,
                requirement=len(keys),
                reason=(
                    None
                    if feature_rank == len(keys)
                    else "observed_feature_rank_below_feature_count"
                ),
            ),
            eligibility_check(
                "outgoing_transition_support",
                all(
                    outgoing_transition_counts[state] > 0
                    for state in range(2)
                    if occupancy[f"state_{state}"] > 0
                ),
                observed=outgoing_transition_counts.tolist(),
                requirement="at_least_one_observed_outgoing_transition_per_occupied_state",
                reason=(
                    None
                    if all(
                        outgoing_transition_counts[state] > 0
                        for state in range(2)
                        if occupancy[f"state_{state}"] > 0
                    )
                    else "transition_row_supported_only_by_pseudocounts"
                ),
            ),
            eligibility_check(
                "state_label_identity",
                None,
                observed="unlabeled_exchangeable_states",
                requirement="label_alignment_for_cross_run_state_identity",
                reason="latent_state_labels_are_exchangeable",
            ),
        ]
        return recovery_gated_fit_eligibility(
            computational_guard_payload=guard,
            parameter_count=parameter_count,
            parameter_count_basis=(
                "two_states_times_diagonal_gaussian_means_and_variances_plus_"
                "two_free_transition_probabilities; equal_initial_distribution_fixed"
            ),
            effective_information=effective_information,
            variation_checks=variation_checks,
            identifiability_checks=identifiability_checks,
            optimization=optimization_diagnostics(
                "hard_em_viterbi_reassignment",
                attempted=True,
                converged=bool(fitted["converged"]),
                status="converged" if fitted["converged"] else "iteration_limit_reached",
                message=(
                    "label_sequence_stabilized"
                    if fitted["converged"]
                    else "hard_em_iteration_limit_reached"
                ),
                iterations=int(fitted["iterations"]),
            ),
            fit_available=bool(fitted["converged"]),
            unavailable_reason=(
                None if fitted["converged"] else "hard_em_iteration_limit_reached"
            ),
            recovery_eligibility=recovery_eligibility,
        )

    @staticmethod
    def _scientific_state_estimates(
        fit_eligibility: dict[str, Any],
        *,
        reliability_status: str = "available",
    ) -> dict[str, Any]:
        scientific = fit_eligibility["scientific_eligibility"]
        recovery = fit_eligibility["recovery_eligibility"]
        if scientific.get("status") != "eligible":
            return {
                "status": "unavailable",
                "reason": scientific.get("reason") or LAB_01_RECOVERY_REASON,
                "recovery_status": recovery.get("status"),
            }
        if reliability_status != "available":
            return {
                "status": "unavailable",
                "reason": "LAB-04_latent_state_reliability_incomplete",
                "recovery_status": "passed",
                "reliability_status": reliability_status,
            }
        return {
            "status": "eligible",
            "reason": None,
            "recovery_status": "passed",
            "interpretation_scope": (
                "unlabeled_two_state_baseline_under_frozen_HMM_recovery_contract_only"
            ),
            "model_selection_claim": "none",
            "promotion_claim": "none",
        }

    @staticmethod
    def _state_parameters(
        values: np.ndarray,
        labels: np.ndarray,
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        means = np.asarray(
            [
                values[labels == state].mean(axis=0)
                if np.any(labels == state)
                else values.mean(axis=0)
                for state in range(2)
            ]
        )
        variances = np.asarray(
            [
                values[labels == state].var(axis=0) + 0.1
                if np.any(labels == state)
                else np.ones(values.shape[1])
                for state in range(2)
            ]
        )
        transitions = np.ones((2, 2))
        for left, right in zip(labels[:-1], labels[1:], strict=True):
            transitions[left, right] += 1
        transitions /= transitions.sum(axis=1, keepdims=True)
        log_emit = np.asarray(
            [
                [
                    -0.5
                    * float(
                        (
                            np.log(2 * np.pi * variances[state])
                            + ((row - means[state]) ** 2) / variances[state]
                        ).sum()
                    )
                    for state in range(2)
                ]
                for row in values
            ]
        )
        return means, variances, transitions, log_emit

    @staticmethod
    def _logsumexp(values: np.ndarray) -> float:
        maximum = float(np.max(values))
        return maximum + math.log(float(np.exp(values - maximum).sum()))

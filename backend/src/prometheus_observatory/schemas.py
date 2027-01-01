from __future__ import annotations

from datetime import date, datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .feature_dependencies import FeatureRequirement
from .ontology import PrivacyPolicy
from .validity import ValidityReport


class ORMModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class AnalysisPayloadResponse(BaseModel):
    model_config = ConfigDict(extra="allow")

    validity_report: ValidityReport


class MeasurementAnalysisPayloadResponse(BaseModel):
    model_config = ConfigDict(extra="allow")

    validity_reports: dict[str, ValidityReport]


class ExecutionNumericalComparison(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    baseline: float
    candidate: float


class ExecutionReplayComparisonCreate(BaseModel):
    baseline_attempt_id: str = Field(min_length=1)
    candidate_attempt_id: str = Field(min_length=1)
    baseline_output_hash: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    candidate_output_hash: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    numerical_comparisons: dict[str, ExecutionNumericalComparison] = Field(default_factory=dict)


class ExecutionReplayCreate(BaseModel):
    force_replay: bool = False
    baseline_attempt_id: str | None = None


class FoundationRunCreate(BaseModel):
    snapshot_id: str | None = None


class InteractionDynamicsRunCreate(BaseModel):
    snapshot_id: str | None = None
    segmentation_run_id: str | None = None
    opportunity_set_id: str | None = None
    foundation_run_id: str | None = None
    conversation_graph_run_id: str | None = None


class StatisticalSynthesisRunCreate(BaseModel):
    snapshot_id: str | None = None
    opportunity_set_id: str | None = None


class ExperimentalDynamicsRunCreate(BaseModel):
    snapshot_id: str | None = None


class ObservatoryRunCreate(BaseModel):
    snapshot_id: str | None = None
    force: bool = False


class CorpusDateSlicePreviewRead(BaseModel):
    corpus_id: str
    snapshot_id: str
    total_snapshot_messages: int
    archive_min_sent_at: str | None = None
    archive_max_sent_at: str | None = None
    date_from: str | None = None
    date_to_exclusive: str | None = None
    matched_messages: int
    small_n_limit: int
    within_small_n_limit: bool


class CorpusDateSliceCreate(BaseModel):
    snapshot_id: str | None = None
    date_from: str | None = None
    date_to_exclusive: str | None = None
    name: str | None = Field(default=None, max_length=240)


class CorpusDateSliceRead(BaseModel):
    corpus_id: str
    corpus_name: str
    snapshot_id: str
    manifest_hash: str
    message_count: int
    participant_count: int
    source_corpus_id: str
    source_snapshot_id: str
    date_from: str | None = None
    date_to_exclusive: str | None = None


class RecoveryThresholdSpec(BaseModel):
    operator: Literal["<=", ">="]
    value: float


class RecoveryLabRunCreate(BaseModel):
    template_id: str = Field(min_length=1)
    manifest_role: Literal["DEVELOPMENT"] = "DEVELOPMENT"
    snapshot_id: str | None = None


class RecoveryContractCreate(BaseModel):
    development_report_ids: list[str] = Field(min_length=1)
    recovery_tolerances: dict[str, RecoveryThresholdSpec] = Field(min_length=1)
    sample_eligibility_rules: dict[str, RecoveryThresholdSpec] = Field(min_length=1)
    production_parameters: dict[str, Any] = Field(default_factory=dict)


class RecoveryHeldOutManifestCreate(BaseModel):
    recovery_contract_report_id: str = Field(min_length=1)


class NetworkSequenceRunCreate(BaseModel):
    snapshot_id: str | None = None
    segmentation_run_id: str | None = None
    community_lineage_recovery_report_id: str | None = None


class RecoveryReportRead(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    corpus_id: str
    snapshot_id: str
    analysis_run_id: str
    report_kind: str
    report_version: str
    engine: str
    manifest_role: str
    simulation_run_ids: list[str]
    source_report_ids: list[str]
    metrics: dict[str, Any]
    eligibility_observations: dict[str, Any]
    recovery_tolerances: dict[str, Any]
    sample_eligibility_rules: dict[str, Any]
    contract_evaluation: dict[str, Any]
    evidence_status: str
    interpretation_scope: dict[str, Any]
    content_hash: str
    scenarios: list[dict[str, Any]]
    created_at: datetime


class SpecificationFamilyFreezeCreate(BaseModel):
    population_manifest_id: str = Field(min_length=1)
    members: list[dict[str, Any]] = Field(min_length=1)


class SpecificationMemberResultCreate(BaseModel):
    member_id: str = Field(min_length=1)
    status: Literal["available", "failed", "unavailable"]
    effect_value: float | None = None
    reason: str | None = None
    control_outcome: Literal["passed", "failed", "unavailable"] | None = None


class SpecificationEvaluationCreate(BaseModel):
    member_results: list[SpecificationMemberResultCreate] = Field(min_length=1)


class SpecificationFamilyRead(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    corpus_id: str
    snapshot_id: str
    population_manifest_id: str
    source_family_id: str | None
    family_key: str
    family_version: str
    manifest_role: str
    estimand: str
    budget: int
    dimensions: dict[str, Any]
    members: list[dict[str, Any]]
    selection_policy: dict[str, Any]
    dependence_policy: dict[str, Any]
    negative_control_policy: dict[str, Any]
    population_hash: str
    content_hash: str
    evaluation: dict[str, Any] | None


class SemanticWindowSensitivityCreate(BaseModel):
    rolling_window_months: int | None = Field(default=None, ge=2)
    occurrence_balanced_target_occurrences: int | None = Field(default=None, ge=1)


class SemanticStateRunCreate(BaseModel):
    representation: Literal["tfidf", "sentence_embedding"] = "tfidf"
    snapshot_id: str | None = None
    segmentation_run_id: str | None = None
    prediction_time: datetime | None = None
    semantic_window_recovery_report_id: str | None = None
    latent_state_recovery_report_id: str | None = None
    window_sensitivity: SemanticWindowSensitivityCreate = Field(
        default_factory=SemanticWindowSensitivityCreate
    )
    feature_set_id: str | None = None
    feature_run_id: str | None = None
    producer: str | None = None
    model_revision: str | None = None
    producer_hash: str | None = None
    configuration_hash: str | None = None

    @model_validator(mode="after")
    def validate_representation_selector(self) -> SemanticStateRunCreate:
        if self.prediction_time is not None and self.prediction_time.tzinfo is None:
            raise ValueError("prediction_time must include an explicit timezone")
        selectors = (
            self.feature_set_id,
            self.feature_run_id,
            self.producer,
            self.model_revision,
            self.producer_hash,
            self.configuration_hash,
        )
        if self.representation == "tfidf" and any(selectors):
            raise ValueError("TF-IDF representation cannot include embedding selectors")
        return self

    def feature_requirement(self) -> FeatureRequirement | None:
        if self.representation == "tfidf":
            return None
        return FeatureRequirement(
            feature_type="sentence_embedding",
            feature_set_id=self.feature_set_id,
            feature_run_id=self.feature_run_id,
            producer=self.producer,
            model_revision=self.model_revision,
            producer_hash=self.producer_hash,
            configuration_hash=self.configuration_hash,
            prediction_time=self.prediction_time,
        )


class SemanticIdentityRunCreate(BaseModel):
    snapshot_id: str | None = None
    foundation_run_id: str | None = None
    linguistic_run_id: str | None = None
    feature_set_id: str | None = None
    feature_run_id: str | None = None
    producer: str | None = None
    model_revision: str | None = None
    producer_hash: str | None = None
    configuration_hash: str | None = None

    def feature_requirement(self) -> FeatureRequirement | None:
        selectors = (
            self.feature_set_id,
            self.feature_run_id,
            self.producer,
            self.model_revision,
            self.producer_hash,
            self.configuration_hash,
        )
        if not any(selectors):
            return None
        return FeatureRequirement(
            feature_type="sentence_embedding",
            feature_set_id=self.feature_set_id,
            feature_run_id=self.feature_run_id,
            producer=self.producer,
            model_revision=self.model_revision,
            producer_hash=self.producer_hash,
            configuration_hash=self.configuration_hash,
        )


class SemanticIdentityReviewCreate(BaseModel):
    reviewer: str = Field(min_length=1)
    decision: Literal["CONFIRMED", "REJECTED", "DISPUTED", "ABSTAIN"]
    relation_type: Literal[
        "SEMANTICALLY_EQUIVALENT",
        "REFINES",
        "SPECIALIZES",
        "REVISES",
        "CONTRADICTS",
        "RELATED",
    ] | None = None
    evidence: list[dict[str, Any]] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_relation_decision(self) -> SemanticIdentityReviewCreate:
        if self.decision == "CONFIRMED" and self.relation_type is None:
            raise ValueError("confirmed semantic identity review requires a relation_type")
        if self.decision != "CONFIRMED" and self.relation_type is not None:
            raise ValueError("only confirmed semantic identity reviews can assign a relation_type")
        return self


class SemanticClusterSplitCreate(BaseModel):
    reviewer: str = Field(min_length=1, max_length=120)
    rationale: str = Field(min_length=1, max_length=2000)
    partitions: list[list[str]] | None = None
    contesting_review_id: str | None = None


class DomainAnalysisRunSummaryRead(BaseModel):
    id: str
    snapshot_id: str
    run_type: str
    status: str
    analysis_version: str | None = None
    started_at: datetime | None = None
    completed_at: datetime | None = None
    configuration: dict[str, Any] = Field(default_factory=dict)


class StanceTrajectoryRunCreate(BaseModel):
    snapshot_id: str | None = None
    foundation_run_id: str | None = None
    semantic_identity_run_id: str | None = None
    time_support_seconds: int | None = Field(default=None, ge=0)
    carry_forward_policy: Literal["NONE"] = "NONE"


class OutcomeRunCreate(BaseModel):
    snapshot_id: str | None = None
    segmentation_run_id: str | None = None
    foundation_run_id: str | None = None
    semantic_identity_run_id: str | None = None


class KnowledgeFlowRunCreate(BaseModel):
    snapshot_id: str | None = None
    segmentation_run_id: str | None = None
    semantic_identity_run_id: str | None = None
    outcome_run_id: str | None = None


class NegativeControlRunCreate(BaseModel):
    baseline_run_id: str = Field(min_length=1)
    population_manifest_id: str = Field(min_length=1)
    control_type: Literal[
        "temporal_reversal",
        "dyad_shuffle",
        "topic_shuffle",
        "unrelated_concept_uptake",
        "pseudo_reply_target",
        "time_reversed_point_process",
    ]
    parameters: dict[str, Any] = Field(default_factory=dict)


class KnowledgeEventCreate(BaseModel):
    run_id: str = Field(min_length=1)
    event_type: Literal[
        "INTRODUCED",
        "EXPOSED",
        "ACKNOWLEDGED",
        "REUSED",
        "ENDORSED",
        "TRANSMITTED",
        "INCORPORATED_INTO_DECISION",
    ]
    subject_scope: Literal["CONCEPT_MENTION", "PROPOSITION_MENTION"]
    subject_id: str = Field(min_length=1)
    reviewer: str = Field(min_length=1)
    review_state: Literal["CONFIRMED", "DISPUTED", "REJECTED", "ABSTAIN"] = "CONFIRMED"
    actor_id: str | None = None
    source_participant_id: str | None = None
    recipient_id: str | None = None
    source_revision_id: str | None = None
    source_start_codepoint: int | None = Field(default=None, ge=0)
    source_end_codepoint: int | None = Field(default=None, gt=0)
    decision_outcome_object_id: str | None = None
    event_at: datetime | None = None
    exposure_level: Literal["OBSERVED", "LIKELY", "POTENTIAL", "UNKNOWN"] = "UNKNOWN"
    exposure_basis: dict[str, Any] = Field(default_factory=dict)
    evidence: list[dict[str, Any]] = Field(default_factory=list)
    uncertainty: dict[str, Any] = Field(default_factory=dict)
    alternatives: list[dict[str, Any]] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_event_source(self) -> KnowledgeEventCreate:
        if self.event_at is not None and self.event_at.tzinfo is None:
            raise ValueError("event_at must include an explicit timezone")
        offsets = (self.source_start_codepoint, self.source_end_codepoint)
        if (offsets[0] is None) != (offsets[1] is None):
            raise ValueError(
                "source_start_codepoint and source_end_codepoint must be supplied together"
            )
        if offsets[0] is not None and offsets[1] is not None and offsets[1] <= offsets[0]:
            raise ValueError("source_end_codepoint must be greater than source_start_codepoint")
        if any(value is not None for value in offsets) and self.source_revision_id is None:
            raise ValueError("source span offsets require source_revision_id")
        return self


class OutcomeParticipantCreate(BaseModel):
    participant_id: str = Field(min_length=1)
    role: str = Field(default="PARTICIPANT", min_length=1, max_length=48)


class OutcomeObjectCreate(BaseModel):
    run_id: str = Field(min_length=1)
    object_type: Literal["QUESTION", "PROPOSAL", "DECISION", "COMMITMENT", "DISAGREEMENT"]
    source_revision_id: str = Field(min_length=1)
    start_codepoint: int = Field(ge=0)
    end_codepoint: int = Field(gt=0)
    initial_status: str = Field(min_length=1, max_length=40)
    reviewer: str = Field(min_length=1)
    proposition_id: str | None = None
    participants: list[OutcomeParticipantCreate] = Field(default_factory=list)
    occurred_at: datetime | None = None
    evidence: list[dict[str, Any]] = Field(default_factory=list)
    alternatives: list[dict[str, Any]] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_source(self) -> OutcomeObjectCreate:
        if self.end_codepoint <= self.start_codepoint:
            raise ValueError("end_codepoint must be greater than start_codepoint")
        if self.occurred_at is not None and self.occurred_at.tzinfo is None:
            raise ValueError("occurred_at must include an explicit timezone")
        return self


class OutcomeEventCreate(BaseModel):
    status: str = Field(min_length=1, max_length=40)
    reviewer: str = Field(min_length=1)
    review_state: Literal["CONFIRMED", "DISPUTED", "REJECTED", "ABSTAIN"] = "CONFIRMED"
    occurred_at: datetime | None = None
    source_revision_id: str | None = None
    proposition_id: str | None = None
    actor_id: str | None = None
    evidence: list[dict[str, Any]] = Field(default_factory=list)
    alternatives: list[dict[str, Any]] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_time_source(self) -> OutcomeEventCreate:
        if self.occurred_at is not None and self.occurred_at.tzinfo is None:
            raise ValueError("occurred_at must include an explicit timezone")
        if self.occurred_at is None and self.source_revision_id is None:
            raise ValueError("occurred_at or source_revision_id is required")
        if self.source_revision_id is None and not self.evidence:
            raise ValueError(
                "outcome event requires a source revision or explicit evidence"
            )
        return self


class EpisodeGoalCreate(BaseModel):
    goal: Literal[
        "brainstorming",
        "decision",
        "planning",
        "technical_debugging",
        "learning",
        "social_bonding",
        "support",
        "negotiation",
    ]
    action: Literal["ADD", "END"]
    basis: Literal["HUMAN_DECLARED", "PROVISIONALLY_INFERRED"]
    reviewer: str | None = None
    occurred_at: datetime | None = None
    producer: str | None = None
    evidence: list[dict[str, Any]] = Field(default_factory=list)
    alternatives: list[dict[str, Any]] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_episode_goal(self) -> EpisodeGoalCreate:
        if self.occurred_at is not None and self.occurred_at.tzinfo is None:
            raise ValueError("occurred_at must include an explicit timezone")
        if self.basis == "HUMAN_DECLARED" and not (self.reviewer or "").strip():
            raise ValueError("human-declared episode goal requires a reviewer")
        if self.basis == "PROVISIONALLY_INFERRED":
            if not (self.producer or "").strip():
                raise ValueError("provisionally inferred episode goal requires a producer")
            if not self.evidence:
                raise ValueError("provisionally inferred episode goal requires evidence")
        return self


class SegmentationRunCreate(BaseModel):
    snapshot_id: str | None = None
    gap_hours: int = Field(default=8, ge=1, le=72)


class SegmentationRunRead(BaseModel):
    id: str
    snapshot_id: str
    algorithm: str
    configuration: dict[str, Any]
    fingerprint: str
    status: str
    legacy_provenance: str
    session_count: int
    episode_count: int
    membership_count: int


class PopulationManifestCreate(BaseModel):
    snapshot_id: str | None = None
    selector: Literal["snapshot_messages"] = "snapshot_messages"
    resolved_dependency_runs: dict[str, str] = Field(default_factory=dict)


class PopulationManifestRead(BaseModel):
    id: str
    snapshot_id: str
    selector: str
    selector_version: str
    resolved_dependency_runs: dict[str, str]
    membership_object_hash: str
    exclusion_object_hash: str | None
    population_hash: str
    population_count: int
    exclusion_count: int
    source_lineage: dict[str, Any]
    status: str
    content_hash: str


class PopulationPageRead(BaseModel):
    items: list[dict[str, Any]]
    next_cursor: int | None


class ReferenceAcquisitionSignal(BaseModel):
    unit_id: str
    lexical_encoder_disagreement: float | None = Field(default=None, ge=0, le=1)
    discourse_disagreement: float | None = Field(default=None, ge=0, le=1)
    nli_argument_disagreement: float | None = Field(default=None, ge=0, le=1)
    rarity: float | None = Field(default=None, ge=0, le=1)
    uncertainty: float | None = Field(default=None, ge=0, le=1)


class ReferenceAcquisitionCreate(BaseModel):
    manifest_role: Literal["DEVELOPMENT", "CHALLENGE"]
    target_size: int = Field(ge=1)
    seed: str = Field(min_length=1, max_length=240)
    signal_provenance: dict[str, str] = Field(default_factory=dict)
    signals: list[ReferenceAcquisitionSignal] = Field(min_length=1)


class ReferenceDomainCoverage(BaseModel):
    domains: list[Literal["technical", "social", "unknown"]] = Field(min_length=1)
    conversation_scales: list[
        Literal["dyadic", "large_group", "high_volume", "unknown"]
    ] = Field(min_length=1)
    platforms: list[Literal["telegram", "whatsapp", "other", "unknown"]] = Field(
        min_length=1
    )
    code_switched_russian: Literal["PRESENT", "ABSENT", "UNKNOWN"]


class ReferenceDomainHoldoutCreate(BaseModel):
    snapshot_id: str | None = None
    independence_status: Literal["INDEPENDENT_EXTERNAL", "SAME_SOURCE", "UNKNOWN"]
    coverage: ReferenceDomainCoverage


class ReferenceDomainHoldoutRead(BaseModel):
    manifest: PopulationManifestRead
    verification: dict[str, Any]


class PublicBenchmarkSanityCheckCreate(BaseModel):
    dataset_key: str = Field(min_length=1, max_length=240)
    dataset_version: str = Field(min_length=1, max_length=120)
    benchmark_kind: Literal["discourse", "disentanglement"]
    source_access: Literal["PUBLIC_DOWNLOAD", "LOCAL_PUBLIC_COPY"]
    contains_private_corpus_content: bool = False


class ObservationProfilesCreate(BaseModel):
    snapshot_id: str | None = None


class ObservationWindowRead(BaseModel):
    id: str
    snapshot_id: str
    conversation_id: str
    profile_version: str
    source_snapshot_id: str | None
    source_import_run_id: str | None
    source_artifact_id: str | None
    observed_start_at: datetime | None
    observed_end_at: datetime | None
    export_cutoff_at: datetime | None
    export_cutoff_status: str
    starts_mid_conversation: bool | None
    starts_mid_conversation_status: str
    end_at_cutoff: bool | None
    end_at_cutoff_status: str
    censor_at: datetime | None
    censor_basis: str
    prior_history_status: str
    source_lineage: dict[str, Any]
    content_hash: str


class SourceCompletenessProfileRead(BaseModel):
    id: str
    observation_window_id: str
    snapshot_id: str
    conversation_id: str
    profile_version: str
    missing_reply_targets: dict[str, Any]
    tombstone_evidence: dict[str, Any]
    unknown_senders: dict[str, Any]
    join_leave_event_coverage: dict[str, Any]
    reaction_coverage: dict[str, Any]
    edit_coverage: dict[str, Any]
    timestamp_confidence: dict[str, Any]
    source_warnings: list[str]
    content_hash: str


class ObservationArtifactsRead(BaseModel):
    window: ObservationWindowRead
    profile: SourceCompletenessProfileRead


class OpportunitySetCreate(BaseModel):
    snapshot_id: str | None = None
    recent_activity_seconds: int | None = Field(default=None, ge=1)


class OpportunitySetRead(BaseModel):
    id: str
    snapshot_id: str
    estimand: str
    policy: str
    policy_version: str
    configuration: dict[str, Any]
    observation_profile_ids: dict[str, str]
    observation_profile_hashes: dict[str, str]
    observation_coverage: dict[str, Any]
    risk_set_count: int
    resolved_sender_event_count: int
    response_opportunity_count: int
    choice_informative_count: int
    observed_receiver_mismatch_count: int
    excluded_observed_event_count: int
    status: str
    content_hash: str


class RiskSetPageRead(BaseModel):
    items: list[dict[str, Any]]
    next_cursor: int | None


class CorpusCreate(BaseModel):
    name: str = Field(min_length=1, max_length=240)
    language: str = "ru"
    source_type: str = "mixed"
    privacy_policy: PrivacyPolicy = PrivacyPolicy.LOCAL_ONLY
    is_validated_language: bool = True


class CorpusRead(ORMModel):
    id: str
    name: str
    language: str
    source_type: str
    privacy_policy: str
    is_validated_language: bool
    created_at: datetime
    message_count: int = 0
    min_sent_at: datetime | None = None
    max_sent_at: datetime | None = None
    is_date_slice: bool = False


class CorpusUpdate(BaseModel):
    name: str = Field(min_length=1, max_length=240)


class CorpusDeleteRead(BaseModel):
    deleted_corpus_id: str
    deleted_name: str
    is_date_slice: bool
    deleted_artifact_files: int = 0
    retained_shared_artifacts: int = 0


class CorpusSnapshotRead(BaseModel):
    id: str
    corpus_id: str
    parent_snapshot_id: str | None = None
    manifest_hash: str
    message_count: int
    label: str
    is_latest: bool
    created_at: datetime


class ReactionNamesRead(BaseModel):
    """Telegram names at most the last three people of each kind of reaction."""

    total: int
    named: int
    messages: int
    messages_all_named: int


class ImportResult(BaseModel):
    import_run_id: str
    corpus_id: str
    snapshot_id: str
    artifact_id: str
    source_hash: str
    imported_messages: int
    imported_participants: int
    warnings: list[str] = Field(default_factory=list)
    reactions: ReactionNamesRead | None = None


class MergeImportResult(ImportResult):
    merge_manifest: dict[str, Any] = Field(default_factory=dict)


class ImportRunRead(ORMModel):
    id: str
    corpus_id: str
    source_hash: str
    platform: str
    original_name: str
    status: str
    processed_messages: int
    imported_messages: int
    reused_messages: int
    appended_revisions: int
    checkpoint: dict[str, Any]
    snapshot_id: str | None
    error: str | None
    created_at: datetime
    completed_at: datetime | None


class AnnotationRead(ORMModel):
    id: str
    kind: str
    value: dict[str, Any]
    evidence: list[dict[str, Any]]
    status: str
    raw_confidence: float | None
    calibrated_confidence: float | None


class AnnotationSetCreate(BaseModel):
    corpus_id: str
    snapshot_id: str
    name: str = Field(min_length=1, max_length=240)
    target_size: int = Field(default=200, ge=1, le=1200)
    codebook_key: str = "foundational-conversation-ru"
    codebook_version: str = "0.1.0"
    seed: str = "gold-ru-v0"
    double_annotation_fraction: float = Field(default=0, ge=0, le=1)


class AnnotationSetRead(ORMModel):
    id: str
    corpus_id: str
    snapshot_id: str
    name: str
    language: str
    codebook_key: str
    codebook_version: str
    codebook_artifact_hash: str
    status: str
    target_size: int
    sampling_spec: dict[str, Any]
    manifest_hash: str | None
    frozen_at: datetime | None
    created_at: datetime


class SplitUnitPolicySpecCreate(BaseModel):
    task: str = Field(min_length=1, max_length=80)
    generalization_target: str = Field(min_length=1)
    independence_unit: str = Field(min_length=1, max_length=80)
    grouping_keys: list[str] = Field(min_length=1)
    unit_groups: dict[str, dict[str, list[str]]]
    source_versions: dict[str, Any] = Field(min_length=1)
    identity_versions: dict[str, Any] = Field(default_factory=dict)
    claim_scope: str = Field(min_length=1, max_length=120)
    unit_split_assignments: dict[
        str, Literal["train", "development", "test"]
    ] | None = None


class SplitUnitPolicyFreezeCreate(BaseModel):
    policies: list[SplitUnitPolicySpecCreate] = Field(min_length=1)


class SplitUnitPolicyRead(ORMModel):
    id: str
    annotation_set_id: str
    task: str
    policy_version: str
    generalization_target: str
    independence_unit: str
    grouping_keys: list[str]
    connected_groups: list[dict[str, Any]]
    group_to_split: dict[str, str]
    source_versions: dict[str, Any]
    identity_versions: dict[str, Any]
    claim_scope: str
    limitation: str | None
    manifest_hash: str
    frozen_at: datetime


class ReferenceDriftProtocolCreate(BaseModel):
    original_slot: Literal["A", "B", "FINAL"]
    sample_size: int = Field(ge=1)
    seed: str = Field(min_length=1, max_length=240)
    washout_period_seconds: int = Field(gt=0)
    cadence_seconds: int = Field(gt=0)
    first_repeat_after: datetime
    repeated_codebook_key: str | None = None
    repeated_codebook_version: str | None = None


class ReferenceDriftProtocolRead(BaseModel):
    id: str
    source_annotation_set_id: str
    original_codebook: str
    repeated_codebook: str
    washout_period_seconds: int
    cadence_seconds: int
    first_repeat_after: datetime
    sentinel_unit_count: int
    manifest_hash: str
    frozen_at: datetime


class ReferenceDriftCheckFinalize(BaseModel):
    disagreement_reason: str | None = None


class ChronologicalSliceCreate(BaseModel):
    key: str = Field(min_length=1, max_length=120)
    start_at: datetime
    end_at: datetime


class ChronologicalEvaluationManifestCreate(BaseModel):
    split_policy_ids: list[str] = Field(min_length=1)
    slices: list[ChronologicalSliceCreate] = Field(min_length=1)
    minimum_support: dict[str, Any] = Field(min_length=1)
    evaluation_splits: list[Literal["train", "development", "test"]] = Field(min_length=1)
    uncertainty_procedure: dict[str, Any] = Field(min_length=1)
    whole_corpus_holdout_manifest_id: str | None = None
    operating_policy: dict[str, Any] = Field(default_factory=dict)


class ChronologicalEvaluationManifestRead(ORMModel):
    id: str
    annotation_set_id: str
    analysis_run_id: str
    evaluation_version: str
    split_policy_ids: list[str]
    producer_identity: dict[str, Any]
    producer_hash: str
    codebook_identity: dict[str, Any]
    slice_spec: list[dict[str, Any]]
    minimum_support: dict[str, Any]
    operating_policy: dict[str, Any]
    manifest_hash: str
    frozen_at: datetime


class ReferenceRetrievalEvidenceCreate(BaseModel):
    source_reference: str = Field(min_length=1, max_length=500)
    evidence_hash: str = Field(min_length=64, max_length=64)
    query_population_hash: str = Field(min_length=64, max_length=64)
    query_count: int = Field(ge=0)
    all_queries_russian: bool
    recall_at_20: float = Field(ge=0, le=1)


class ReferencePromotionManifestCreate(BaseModel):
    split_policy_ids: list[str] = Field(min_length=1)
    trained_annotator_identity: str = Field(min_length=1, max_length=240)
    trained_annotator_slot: Literal["A", "B"] = "A"
    uncertainty_procedure: dict[str, Any] = Field(min_length=1)
    model_kind: Literal["DETERMINISTIC", "PROBABILISTIC"]
    promotion_scope: Literal["PRIMITIVE_TASKS", "SYNTHESIS"] = "PRIMITIVE_TASKS"
    operating_policy: dict[str, Any] = Field(default_factory=dict)
    retrieval_evidence: ReferenceRetrievalEvidenceCreate | None = None


class ReferencePromotionManifestRead(ORMModel):
    id: str
    annotation_set_id: str
    analysis_run_id: str
    evaluation_version: str
    split_policy_ids: list[str]
    development_population_hash: str
    heldout_population_hash: str
    producer_identity: dict[str, Any]
    producer_hash: str
    codebook_identity: dict[str, Any]
    comparison_protocol: dict[str, Any]
    uncertainty_procedure: dict[str, Any]
    trained_annotator_baseline: dict[str, Any]
    reference_independence: dict[str, Any]
    operating_policy: dict[str, Any]
    retrieval_evidence: dict[str, Any] | None
    manifest_hash: str
    frozen_at: datetime


class EvidenceSpanCreate(BaseModel):
    start_codepoint: int = Field(ge=0)
    end_codepoint: int = Field(gt=0)


class ManualAnnotationCreate(BaseModel):
    kind: str = Field(min_length=1, max_length=80)
    value: dict[str, Any]
    spans: list[EvidenceSpanCreate] = Field(min_length=1)
    annotator: str = Field(min_length=1, max_length=240)
    supersedes_annotation_id: str | None = None


class AnnotationReviewCreate(BaseModel):
    decision: str
    reviewer: str = Field(min_length=1, max_length=240)


class JudgmentAnnotationCreate(BaseModel):
    kind: str = Field(min_length=1, max_length=80)
    value: dict[str, Any]
    spans: list[EvidenceSpanCreate] = Field(default_factory=list)


class TaskJudgmentSubmit(BaseModel):
    status: Literal["PRESENT", "ABSENT", "ABSTAIN"]
    annotator: str = Field(min_length=1, max_length=240)
    annotations: list[JudgmentAnnotationCreate] = Field(default_factory=list)


class MessageAttachmentSummaryRead(BaseModel):
    media_type: str | None = None
    label: str
    included: bool = True
    caption: str | None = None


class MessageListItem(BaseModel):
    id: str
    external_id: str
    sender_id: str | None
    sender_name: str
    sender_initials: str
    sent_at: datetime
    text: str
    reply_count: int = 0
    selected: bool = False
    attachments: list[MessageAttachmentSummaryRead] = Field(default_factory=list)


class MicroscopeSection(BaseModel):
    key: str
    title: str
    annotations: list[AnnotationRead]


class EvidenceStage(BaseModel):
    level: str
    title: str
    items: list[dict[str, Any]]


class MicroscopeResponse(BaseModel):
    message: MessageListItem
    snapshot_id: str | None = None
    revision_id: str
    text_hash: str
    sections: list[MicroscopeSection]
    evidence_chain: list[EvidenceStage]
    supporting_cases: list[dict[str, Any]]
    counterexamples: list[dict[str, Any]]


class RunRead(ORMModel):
    id: str
    snapshot_id: str | None = None
    run_type: str
    status: str
    progress: float
    configuration: dict[str, Any]
    started_at: datetime | None
    completed_at: datetime | None
    error: str | None


class ConversationGraphRunCreate(BaseModel):
    snapshot_id: str | None = None
    linguistic_run_id: str | None = None
    foundation_run_id: str | None = None
    include_encoder: bool = True
    execute: bool = True
    candidate_limit: int = Field(default=40, ge=1, le=200)
    result_limit: int = Field(default=5, ge=1, le=40)
    mode: Literal["full", "explicit_streaming"] = "full"
    force: bool = False


class LinguisticRunCreate(BaseModel):
    snapshot_id: str | None = None
    include_local_parser: bool = True
    execute: bool = True


class ReasoningRunCreate(BaseModel):
    snapshot_id: str | None = None
    foundation_run_id: str | None = None
    conversation_graph_run_id: str | None = None
    include_nli: bool = True


class WorkspaceResponse(BaseModel):
    corpus: CorpusRead
    messages: list[MessageListItem]
    selected_message_id: str
    microscope: MicroscopeResponse
    run: RunRead | None
    overview: dict[str, Any]


class BootstrapResponse(BaseModel):
    status: Literal["ready", "empty_corpora", "corpus_not_found", "corpus_empty"]
    corpora: list[CorpusRead]
    corpus: CorpusRead | None = None
    snapshots: list[CorpusSnapshotRead] = Field(default_factory=list)
    selected_message_id: str | None = None
    run: RunRead | None = None
    overview: dict[str, Any] | None = None
    read_epochs: dict[str, int] = Field(default_factory=dict)


class ArchiveSearchRequest(BaseModel):
    query: str = ""
    mode: Literal["lexical", "phrase"] = "lexical"
    limit: int = Field(default=20, ge=1, le=100)
    candidate_cap: int = Field(default=2_000, ge=1, le=10_000)
    participant_id: str | None = None
    conversation_id: str | None = None
    date_from: datetime | None = None
    date_to_exclusive: datetime | None = None
    snapshot_id: str | None = None
    cursor: str | None = None
    # Suggestions while typing: first page only, and the unfinished query is never stored.
    preview: bool = False


class ArchiveSearchMatchSpanRead(BaseModel):
    start_codepoint: int = Field(ge=0)
    end_codepoint: int = Field(gt=0)
    start_utf16: int = Field(ge=0)
    end_utf16: int = Field(gt=0)
    exact_text: str
    exact_text_hash: str


class ArchiveSearchHitRead(BaseModel):
    message_id: str
    revision_id: str
    conversation_id: str
    sender_id: str | None
    sender_name: str
    sender_initials: str
    sender_identity_status: Literal["resolved", "unresolved", "service"]
    sent_at: datetime
    text: str
    score: float
    exact_match: bool
    match_spans: list[ArchiveSearchMatchSpanRead] = Field(default_factory=list)


class ArchiveSearchBoundsRead(BaseModel):
    lexical_candidate_cap: int
    phrase_candidate_cap: int
    scan_cap: int | None


class ArchiveSearchFiltersRead(BaseModel):
    participant_id: str | None = None
    conversation_id: str | None = None
    date_from: str | None = None
    date_to_exclusive: str | None = None


class ArchiveSearchResponse(BaseModel):
    trace_id: str | None
    snapshot_id: str | None
    snapshot_manifest_hash: str | None
    status: Literal["empty_query", "complete", "partial", "unavailable"]
    status_message: str | None
    effective_mode: Literal["lexical", "phrase", "substring_fallback"]
    strategy: str
    policy_version: str
    normalization_policy: str
    index_status: str
    scan_order: str
    snapshot_message_count: int
    indexed_revision_count: int | None
    scanned_message_count: int | None
    scan_complete: bool
    candidate_count: int
    lexical_candidate_count: int
    phrase_candidate_count: int
    candidate_set_complete: bool
    truncation_reasons: list[str]
    warnings: list[str]
    bounds: ArchiveSearchBoundsRead
    filters: ArchiveSearchFiltersRead
    has_more: bool
    next_cursor: str | None
    page_size: int
    hits: list[ArchiveSearchHitRead]


class ArchiveSearchParticipantFacet(BaseModel):
    id: str
    display_name: str


class ArchiveSearchConversationFacet(BaseModel):
    id: str
    title: str
    message_count: int


class ArchiveSearchDateBounds(BaseModel):
    min_sent_at: str | None
    max_sent_at: str | None


class ArchiveSearchFacetsResponse(BaseModel):
    snapshot_id: str
    snapshot_manifest_hash: str
    participants: list[ArchiveSearchParticipantFacet]
    conversations: list[ArchiveSearchConversationFacet]
    date_bounds: ArchiveSearchDateBounds


class ArchiveSearchTraceSummaryRead(BaseModel):
    trace_id: str
    corpus_id: str
    snapshot_id: str
    snapshot_identity_status: str
    strategy: str
    query: str
    filters: dict[str, Any]
    candidate_count: int
    returned_count: int
    coverage: float
    result_refs: list[dict[str, Any]]
    created_at: datetime


class ScopedSourceTurnRead(BaseModel):
    message_id: str
    external_id: str
    revision_id: str
    revision_number: int
    revision_kind: str
    conversation_id: str
    sender_id: str | None
    sender_name: str
    sender_initials: str
    sender_identity_status: Literal["resolved", "unresolved", "service"]
    sent_at: datetime
    text: str
    text_hash: str
    reply_to_external_id: str | None = None
    attachments: list[MessageAttachmentSummaryRead] = Field(default_factory=list)


class ScopedSourceSpanRead(BaseModel):
    start_codepoint: int = Field(ge=0)
    end_codepoint: int = Field(gt=0)
    start_utf16: int = Field(ge=0)
    end_utf16: int = Field(gt=0)
    exact_text: str
    exact_text_hash: str
    hash_algorithm: str
    verified: bool


class ScopedSourceProvenanceRead(BaseModel):
    fidelity_level: Literal["stored_normalized_revision"]
    normalization_applied: str
    raw_export_verified: bool
    edited_at: datetime | None = None
    source_artifact_id: str | None = None
    source_artifact_name: str | None = None
    source_artifact_sha256: str | None = None
    source_artifact_media_type: str | None = None


class ScopedSourceLinkReviewRead(BaseModel):
    id: str
    decision: str
    reviewer: str
    reviewed_at: datetime


class ScopedSourceProposedLinkRead(BaseModel):
    relation_id: str
    annotation_id: str | None
    relation_type: str
    scoring_method: str
    confidence: float
    status: str
    review_scope: Literal["single_link", "shared_candidate_set", "none"] = "none"
    reviewable: bool = False
    target: ScopedSourceTurnRead
    reviews: list[ScopedSourceLinkReviewRead] = Field(default_factory=list)


class RevisionLookupRequest(BaseModel):
    revision_ids: list[Annotated[str, Field(min_length=1, max_length=36)]] = Field(
        min_length=1, max_length=200
    )


class RevisionLookupResponse(BaseModel):
    """Requested revisions pinned in the snapshot; an absent one is not part of it."""

    snapshot_id: str
    items: list[ScopedSourceTurnRead]


class ScopedSourceResponse(BaseModel):
    corpus_id: str
    snapshot_id: str
    snapshot_manifest_hash: str
    is_latest_snapshot: bool
    latest_snapshot_id: str
    newer_revision_exists: bool
    conversation_id: str
    conversation_title: str
    conversation_platform: str
    anchor: ScopedSourceTurnRead
    selected_span: ScopedSourceSpanRead | None = None
    reply_target_status: Literal["resolved_in_snapshot", "missing_in_snapshot", "not_applicable"]
    reply_target_external_id: str | None = None
    reply_target: ScopedSourceTurnRead | None = None
    neighbors_before: list[ScopedSourceTurnRead] = Field(default_factory=list)
    neighbors_after: list[ScopedSourceTurnRead] = Field(default_factory=list)
    provenance: ScopedSourceProvenanceRead
    proposed_links: list[ScopedSourceProposedLinkRead] = Field(default_factory=list)


# ----------------------------------------------------------------------
# P1.5 Shared EvidenceSet, ComparisonArtifact, Interpretations & SavedInvestigations
# ----------------------------------------------------------------------


class ConsumedDependencyRef(BaseModel):
    dependency_type: str = Field(min_length=1, max_length=40)
    dependency_key: str = Field(min_length=1, max_length=160)
    version_hash: str = Field(min_length=1, max_length=64)


class EvidenceSetItemCreate(BaseModel):
    role: Literal["support", "exception", "context", "absent_search"] = "support"
    message_id: str | None = None
    revision_id: str | None = None
    start_codepoint: int | None = None
    end_codepoint: int | None = None
    exact_text_hash: str | None = None
    note: str = ""


class EvidenceSetCreate(BaseModel):
    snapshot_id: str
    title: str = Field(min_length=1, max_length=240)
    items: list[EvidenceSetItemCreate] = Field(min_length=1)
    selection_provenance: dict[str, Any] = Field(default_factory=dict)
    consumed_dependencies: list[ConsumedDependencyRef] = Field(default_factory=list)


class ComparisonStratumCreate(BaseModel):
    stratum_key: str = Field(min_length=1, max_length=120)
    label: str = Field(default="", max_length=240)
    eligible: int = Field(ge=0)
    confirmed: int = Field(ge=0)
    unresolved: int = Field(default=0, ge=0)
    evidence_message_ids: list[str] = Field(default_factory=list)


class ComparisonCreate(BaseModel):
    snapshot_id: str
    evidence_set_id: str | None = None
    question: str = Field(min_length=1, max_length=500)
    comparison_kind: Literal["period_rates", "contextual_slices", "pair_baseline"] = (
        "period_rates"
    )
    unit: str = Field(min_length=1, max_length=80)
    before_label: str = Field(default="Ранний период", max_length=160)
    after_label: str = Field(default="Поздний период", max_length=160)
    before_strata: list[ComparisonStratumCreate] = Field(min_length=1)
    after_strata: list[ComparisonStratumCreate] = Field(min_length=1)
    consumed_dependencies: list[ConsumedDependencyRef] = Field(default_factory=list)


class InterpretationPlacementSpec(BaseModel):
    view_type: Literal["group", "participant", "pair", "idea"]
    subject_id: str | None = None
    lens: Literal["intellectual", "social", "relational", "cultural", "personal", "historical"]


class InterpretationCreate(BaseModel):
    interpretation_key: str = Field(min_length=1, max_length=80)
    snapshot_id: str
    evidence_set_id: str
    comparison_id: str | None = None
    lens: Literal["intellectual", "social", "relational", "cultural", "personal", "historical"]
    subject_type: Literal["group", "participant", "pair", "idea"]
    subject_id: str | None = None
    claim: str = Field(min_length=1)
    scope_statement: str = Field(min_length=1)
    alternative_explanation: str = ""
    next_question: str = ""
    status: Literal[
        "accepted",
        "pending_review",
        "narrowed",
        "superseded",
        "rejected",
        "insufficient_evidence",
    ] = "accepted"
    producer_kind: str = "human"
    reviewer: str = Field(default="operator", min_length=1, max_length=120)
    placements: list[InterpretationPlacementSpec] | None = None
    consumed_dependencies: list[ConsumedDependencyRef] = Field(default_factory=list)
    idempotency_key: str | None = Field(default=None, max_length=120)


class InterpretationSupersedeCreate(BaseModel):
    predecessor_revision_id: str
    snapshot_id: str | None = None
    evidence_set_id: str | None = None
    comparison_id: str | None = None
    keep_comparison: bool = True
    lens: (
        Literal["intellectual", "social", "relational", "cultural", "personal", "historical"] | None
    ) = None
    claim: str = Field(min_length=1)
    scope_statement: str = Field(min_length=1)
    alternative_explanation: str = ""
    next_question: str = ""
    status: Literal[
        "accepted",
        "pending_review",
        "narrowed",
        "superseded",
        "rejected",
        "insufficient_evidence",
    ] = "accepted"
    producer_kind: str = "human"
    reviewer: str = Field(default="operator", min_length=1, max_length=120)
    consumed_dependencies: list[ConsumedDependencyRef] = Field(default_factory=list)
    acknowledged_invalidation_ids: list[str] = Field(default_factory=list)
    idempotency_key: str | None = Field(default=None, max_length=120)


class InterpretationChallengeCreate(BaseModel):
    outcome: Literal[
        "support", "narrower_wording", "changed_interpretation", "insufficient_evidence"
    ]
    rationale: str = Field(min_length=1)
    next_question: str = ""
    contrary_evidence_set_id: str | None = None
    reviewer: str = Field(default="operator", min_length=1, max_length=120)
    create_superseding_revision: bool = False
    updated_claim: str | None = None
    updated_scope_statement: str | None = None
    updated_alternative_explanation: str | None = None
    updated_status: (
        Literal[
            "accepted",
            "pending_review",
            "narrowed",
            "superseded",
            "rejected",
            "insufficient_evidence",
        ]
        | None
    ) = None
    updated_evidence_set_id: str | None = None
    updated_consumed_dependencies: list[ConsumedDependencyRef] = Field(default_factory=list)
    acknowledged_invalidation_ids: list[str] = Field(default_factory=list)
    idempotency_key: str | None = Field(default=None, max_length=120)


class DependencyInvalidationCreate(BaseModel):
    dependency_type: str = Field(min_length=1, max_length=40)
    dependency_key: str = Field(min_length=1, max_length=160)
    previous_version_hash: str = Field(min_length=1, max_length=64)
    new_version_hash: str = Field(min_length=1, max_length=64)
    reason: str = Field(min_length=1)
    actor: str = Field(default="operator", min_length=1, max_length=120)
    idempotency_key: str | None = Field(default=None, max_length=120)


class ParticipantIdentityCorrectionCreate(BaseModel):
    display_name: str = Field(min_length=1, max_length=240)
    reason: str = Field(min_length=1, max_length=1000)
    actor: str = Field(default="operator", min_length=1, max_length=120)
    idempotency_key: str | None = Field(default=None, max_length=120)


class UnresolvedSenderParticipantOptionRead(BaseModel):
    id: str
    display_name: str
    snapshot_message_count: int


class UnresolvedSenderSampleRead(BaseModel):
    message_id: str
    revision_id: str
    snapshot_id: str
    sent_at: str
    excerpt: str
    conversation_title: str
    presence_status: str | None = None


class UnresolvedSenderGroupRead(BaseModel):
    source_sender_name: str
    message_count: int
    first_sent_at: str
    last_sent_at: str
    is_placeholder: bool
    linkable: bool
    non_linkable_reason: str | None = None
    presence_counts: dict[str, int] = Field(default_factory=dict)
    suggested_participants: list[UnresolvedSenderParticipantOptionRead] = Field(
        default_factory=list
    )
    sample_messages: list[UnresolvedSenderSampleRead] = Field(default_factory=list)


class UnresolvedSendersResponseRead(BaseModel):
    corpus_id: str
    snapshot_id: str
    total_unresolved_messages: int
    linkable_unresolved_messages: int
    non_message_unresolved_count: int
    groups: list[UnresolvedSenderGroupRead] = Field(default_factory=list)
    participants: list[UnresolvedSenderParticipantOptionRead] = Field(default_factory=list)


class UnresolvedSenderLinkCreate(BaseModel):
    source_sender_name: str = Field(min_length=1, max_length=240)
    target_participant_id: str = Field(min_length=1)
    reason: str = Field(min_length=1, max_length=1000)
    actor: str = Field(default="operator", min_length=1, max_length=120)
    snapshot_id: str | None = None
    idempotency_key: str | None = Field(default=None, max_length=120)


class UnresolvedSenderLinkRead(BaseModel):
    corpus_id: str
    snapshot_id: str
    source_sender_name: str
    linked_message_count: int
    target_participant: dict[str, Any]
    invalidation: dict[str, Any]
    affected_placement_count: int
    idempotent_replay: bool = False


class ParticipantAccountLinkCreate(BaseModel):
    participant_a_id: str = Field(min_length=1)
    participant_b_id: str = Field(min_length=1)
    relation_kind: Literal["same_person_confirmed", "same_person_suspected"] = (
        "same_person_confirmed"
    )
    reason: str = Field(min_length=1, max_length=1000)
    actor: str = Field(default="operator", min_length=1, max_length=120)
    snapshot_id: str | None = None


class ParticipantAccountLinkRevoke(BaseModel):
    reason: str = Field(min_length=1, max_length=1000)
    actor: str = Field(default="operator", min_length=1, max_length=120)
    snapshot_id: str | None = None


class ParticipantAccountLinkRead(BaseModel):
    id: str
    corpus_id: str
    participant_a_id: str
    participant_a_name: str
    participant_a_message_count: int
    participant_b_id: str
    participant_b_name: str
    participant_b_message_count: int
    other_participant_id: str | None = None
    other_display_name: str | None = None
    other_message_count: int | None = None
    relation_kind: str
    status: str
    reason: str
    actor: str
    revoked_reason: str | None = None
    revoked_by: str | None = None
    revoked_at: str | None = None
    created_at: str | None = None


class CorpusAccountLinksRead(BaseModel):
    corpus_id: str
    snapshot_id: str | None = None
    links: list[ParticipantAccountLinkRead] = Field(default_factory=list)


class LinkedClusterAccountRead(BaseModel):
    id: str
    display_name: str
    snapshot_message_count: int
    is_current: bool
    confirmed_connected: bool


class ParticipantAccountLinksRead(BaseModel):
    corpus_id: str
    snapshot_id: str | None = None
    participant_id: str
    participant_display_name: str
    participant_message_count: int
    links: list[ParticipantAccountLinkRead] = Field(default_factory=list)
    revoked_links: list[ParticipantAccountLinkRead] = Field(default_factory=list)
    cluster_accounts: list[LinkedClusterAccountRead] = Field(default_factory=list)
    cluster_total_messages: int
    confirmed_cluster_total_messages: int
    available_participants: list[UnresolvedSenderParticipantOptionRead] = Field(
        default_factory=list
    )


class RecalculationStatusRead(BaseModel):
    corpus_id: str
    snapshot_id: str | None = None
    calculated_run_types: list[str] = Field(default_factory=list)
    stale_run_types: list[str] = Field(default_factory=list)
    last_structural_change_at: str | None = None
    latest_run_completed_at: dict[str, str | None] = Field(default_factory=dict)
    status: str = "idle"
    trigger_reason: str | None = None
    queued_run_types: list[str] = Field(default_factory=list)
    current_run_type: str | None = None
    completed_run_types: list[str] = Field(default_factory=list)
    failed_run_types: dict[str, str] = Field(default_factory=dict)
    started_at: str | None = None
    finished_at: str | None = None


class RecalculationTriggerCreate(BaseModel):
    snapshot_id: str | None = None
    sync: bool = False
    reason: str = Field(default="manual_recalculation", max_length=200)


class LocalSemanticSearchCreate(BaseModel):
    query: str = Field(min_length=1, max_length=500)
    snapshot_id: str | None = None
    participant_id: str | None = None
    limit: int = Field(default=25, ge=1, le=100)
    engine_mode: Literal["auto", "dense", "tfidf_lsa"] = "auto"


class LocalSemanticSearchHitRead(BaseModel):
    message_id: str
    revision_id: str
    snapshot_id: str
    external_id: str
    conversation_id: str
    conversation_title: str
    sender_id: str | None = None
    sender_name: str
    sender_identity_status: str
    sent_at: str
    text: str
    score: float
    matched_lemmas: list[str] = Field(default_factory=list)


class LocalSemanticSearchResponseRead(BaseModel):
    corpus_id: str
    snapshot_id: str
    query: str
    query_lemmas: list[str] = Field(default_factory=list)
    method: str
    # Set when the configured local model could not answer and word forms were compared instead.
    fallback_reason: str | None = None
    privacy_mode: str = "LOCAL_ONLY"
    scanned_messages: int
    indexed_messages: int
    truncated: bool = False
    dense_backend: str | None = None
    dense_coverage: float | None = None
    partial_index: bool = False
    reranker_model: str | None = None
    hits: list[LocalSemanticSearchHitRead] = Field(default_factory=list)


class EmbeddingIndexJobRead(BaseModel):
    id: str
    corpus_id: str
    snapshot_id: str
    model: str
    model_revision: str
    context_version: str
    status: str
    backend: str
    total_turns: int
    processed_turns: int
    indexed_new: int
    already_present: int
    dimensions: int
    last_message_id: str | None = None
    error: str | None = None
    created_at: str | None = None
    updated_at: str | None = None
    completed_at: str | None = None


class EmbeddingStatusRead(BaseModel):
    corpus_id: str
    snapshot_id: str
    configured: bool
    privacy_mode: str = "LOCAL_ONLY"
    backend: str
    model: str | None = None
    model_revision: str | None = None
    context_version: str
    indexed_turns: int
    total_turns: int
    complete: bool
    reranker_configured: bool = False
    reranker_model: str | None = None
    latest_job: EmbeddingIndexJobRead | None = None


class EmbeddingIndexTriggerCreate(BaseModel):
    snapshot_id: str | None = None
    batch_size: int = Field(default=32, ge=1, le=256)
    sync: bool = False


class ThreadSuggestionMemberRefRead(BaseModel):
    message_id: str
    revision_id: str
    snapshot_id: str
    suggested_transition_kind: str


class ThreadSuggestionMemberRead(BaseModel):
    message_id: str
    revision_id: str
    snapshot_id: str
    sender_name: str
    sent_at: str
    excerpt: str
    suggested_transition_kind: str


class ThreadSuggestionRead(BaseModel):
    suggestion_id: str
    suggested_title: str
    suggested_category: str
    keywords: list[str] = Field(default_factory=list)
    message_count: int
    distinct_participants: int
    participant_names: list[str] = Field(default_factory=list)
    first_sent_at: str
    last_sent_at: str
    span_hours: float
    sample_members: list[ThreadSuggestionMemberRead] = Field(default_factory=list)
    member_refs: list[ThreadSuggestionMemberRefRead] = Field(default_factory=list)
    members_truncated: bool = False


class ThreadSuggestionsResponseRead(BaseModel):
    corpus_id: str
    snapshot_id: str
    method: str
    privacy_mode: str = "LOCAL_ONLY"
    requires_human_confirmation: bool = True
    suggestions: list[ThreadSuggestionRead] = Field(default_factory=list)


class SavedInvestigationCreate(BaseModel):
    title: str = Field(min_length=1, max_length=240)
    question: str = Field(min_length=1)
    pinned_snapshot_id: str
    pinned_interpretation_revision_ids: list[str] = Field(min_length=1)
    pinned_evidence_set_ids: list[str] = Field(default_factory=list)
    pinned_comparison_ids: list[str] = Field(default_factory=list)
    scope: dict[str, Any] = Field(default_factory=dict)
    notes: str = ""
    idempotency_key: str | None = Field(default=None, max_length=120)


class PinFindingCreate(BaseModel):
    snapshot_id: str = Field(min_length=1, max_length=36)
    source_kind: Literal["tone_claim", "profile_finding", "challenge_packet"]
    source_id: str = Field(min_length=1, max_length=36)
    title: str = Field(min_length=1, max_length=240)
    summary: str | None = Field(default=None, max_length=4000)
    existing_investigation_id: str | None = Field(default=None, max_length=36)


class SavedInvestigationRefreshRequest(BaseModel):
    target_snapshot_id: str | None = None
    replacement_revision_ids: list[str] = Field(default_factory=list)
    title: str | None = Field(default=None, max_length=240)
    notes: str | None = None
    idempotency_key: str | None = Field(default=None, max_length=120)


class ContinuingThreadMemberInput(BaseModel):
    message_id: str
    revision_id: str | None = None
    episode_index: int = Field(default=1, ge=1)
    transition_kind: Literal[
        "first_observed",
        "formulation",
        "objection",
        "distinction",
        "qualification",
        "revision",
        "repetition",
        "reuse_without_endorsement",
        "endorsement",
        "unresolved_branch",
        "context",
    ] = "context"
    branch_label: str = Field(default="main", min_length=1, max_length=120)
    membership_status: Literal["primary", "plausible_alternative"] = "primary"
    attribution_note: str = ""


class ContinuingThreadLinkInput(BaseModel):
    source_message_id: str
    target_message_id: str
    link_kind: Literal[
        "native_reply",
        "explicit_reference",
        "cross_episode_continuation",
        "branch",
        "competing_continuation",
    ] = "cross_episode_continuation"
    evidence_rationale: str = ""
    provenance: dict[str, Any] | None = None
    review_status: Literal["provisional", "accepted", "rejected"] | None = None
    reviewer: str | None = Field(default=None, max_length=120)
    review_note: str = ""


class ContinuingThreadCreate(BaseModel):
    snapshot_id: str
    thread_key: str = Field(min_length=1, max_length=160)
    title: str = Field(min_length=1, max_length=240)
    topic_summary: str = ""
    debate_category: (
        Literal["fact", "definition", "evidence_standard", "value", "practical_tradeoff"] | None
    ) = None
    memberships: list[ContinuingThreadMemberInput] = Field(min_length=1)
    links: list[ContinuingThreadLinkInput] = Field(default_factory=list)
    reviewer: str = Field(default="operator", min_length=1, max_length=120)
    idempotency_key: str | None = Field(default=None, max_length=120)


class ContinuingThreadLinkReviewRequest(BaseModel):
    decision: Literal["accepted", "rejected"]
    reviewer: str = Field(default="operator", min_length=1, max_length=120)
    reason: str = ""
    expected_version: int | None = Field(default=None, ge=1)
    idempotency_key: str | None = Field(default=None, max_length=120)


class ExcludedPersonCreate(BaseModel):
    participant_id: str | None = Field(default=None, max_length=36)
    external_id: str | None = Field(default=None, max_length=240)


class ExcludedPersonRead(BaseModel):
    id: str
    external_id: str
    created_at: datetime
    checked_corpus_ids: list[str] = Field(default_factory=list)


class ExcludedPersonAddRead(BaseModel):
    stored: list[ExcludedPersonRead]
    skipped: list[str] = Field(default_factory=list)


class ExcludedPersonPlaceRead(BaseModel):
    corpus_id: str
    corpus_name: str
    message_count: int
    reaction_count: int = 0
    cannot_verify: bool
    cannot_verify_note: str | None = None
    checked: bool
    is_date_slice: bool


class ExcludedPersonPlacesRead(BaseModel):
    id: str
    external_id: str
    places: list[ExcludedPersonPlaceRead]
    finished: bool
    incomplete_reason: str | None = None


class ExcludedPersonCheckedCreate(BaseModel):
    corpus_id: str = Field(min_length=1, max_length=36)


OwnerId = Annotated[str, Field(min_length=1, max_length=36, pattern=r"^[^\x00]+$")]
OwnerGoalKind = Literal["known_by_more", "helpful", "admin_path", "welcome_people", "custom"]
OwnerStepKind = Literal[
    "reply_someone_new", "answer_and_ask", "welcome_newcomer", "invite_by_name", "shared_work"
]
OwnerStepState = Literal["proposed", "accepted", "done", "skipped"]


class OwnerPersonRead(BaseModel):
    participant_id: str
    display_name: str


class OwnerProfileWrite(BaseModel):
    participant_id: OwnerId
    include_linked_accounts: bool = True
    ignored_participant_ids: list[OwnerId] = Field(default_factory=list, max_length=500)
    timezone: str = Field(default="UTC", min_length=1, max_length=64)


class OwnerProfileRead(BaseModel):
    id: str
    corpus_id: str
    participant_id: str
    display_name: str | None
    include_linked_accounts: bool
    ignored_participant_ids: list[str]
    ignored_participants: list[OwnerPersonRead]
    timezone: str
    suggested_ignored: list[OwnerPersonRead]
    created_at: datetime
    updated_at: datetime


class OwnerCopyCreate(BaseModel):
    old_corpus_id: OwnerId


class OwnerCopyRead(BaseModel):
    profiles: int
    goals: int
    steps: int
    account_links: int
    skipped_account_links: int
    skipped_people: int


class OwnerGoalCreate(BaseModel):
    kind: OwnerGoalKind
    text: str | None = Field(default=None, max_length=500)


class OwnerGoalUpdate(BaseModel):
    status: Literal["active", "closed"]


class OwnerGoalRead(BaseModel):
    id: str
    corpus_id: str
    kind: OwnerGoalKind
    text: str | None
    status: Literal["active", "closed"]
    closed_at: datetime | None
    created_at: datetime
    updated_at: datetime


class OwnerPlanCreate(BaseModel):
    goal_id: OwnerId
    snapshot_id: OwnerId | None = None
    shared_work_text: str | None = Field(default=None, max_length=200)


class OwnerStepUpdate(BaseModel):
    state: OwnerStepState | None = None
    chosen_participant_id: OwnerId | None = None
    note: str | None = Field(default=None, max_length=500)
    shared_work_text: str | None = Field(default=None, max_length=200)


class OwnerReasonRead(BaseModel):
    text: str
    kind: Literal["chat", "study", "caution"]
    numbers: dict[str, float | int] = Field(default_factory=dict)


class OwnerStepRead(BaseModel):
    id: str
    corpus_id: str
    goal_id: str
    week_start: date
    kind: OwnerStepKind
    snapshot_id: str | None
    if_text: str
    then_text: str
    shared_work_text: str | None
    reasons: list[OwnerReasonRead]
    candidates: list[OwnerPersonRead]
    chosen_participant_id: str | None
    state: OwnerStepState
    note: str | None
    decided_at: datetime | None
    finished_at: datetime | None
    created_at: datetime
    updated_at: datetime


class OwnerWarningRead(BaseModel):
    code: str
    text: str


class OwnerValueRead(BaseModel):
    value: float | int | None
    count: int
    cases: int | None


class OwnerGroupRead(BaseModel):
    median: float
    q1: float
    q3: float
    people: int


class OwnerMeasureRead(BaseModel):
    key: str
    label: str
    mine: OwnerValueRead
    earlier: OwnerValueRead
    group: OwnerGroupRead | None
    group_note: str | None


class OwnerPositionRead(BaseModel):
    measures: list[OwnerMeasureRead]
    group_size: int
    group_note: str | None


class OwnerCountRead(BaseModel):
    count: int
    cases: int


class OwnerPatternEffectRead(BaseModel):
    effect: float
    low: float
    high: float
    mine: OwnerCountRead


class OwnerPatternKindRead(BaseModel):
    kind: str
    label: str
    messages: int
    effects: dict[Literal["reaction", "reply"], OwnerPatternEffectRead]


class OwnerPatternRead(BaseModel):
    note: str
    people: int
    messages: int
    kinds: list[OwnerPatternKindRead]


class OwnerCommunityWindowRead(BaseModel):
    start: datetime
    end: datetime
    people_who_wrote: int
    top_ten_share: OwnerValueRead
    newcomers: int
    newcomers_answered: OwnerValueRead
    newcomers_unknown: int
    new_in_core: int
    core_history_complete: bool


class OwnerCommunityRead(BaseModel):
    current: OwnerCommunityWindowRead | None
    earlier: OwnerCommunityWindowRead | None
    newcomer_note: str | None = None
    goal: str


class OwnerTrendWeekRead(BaseModel):
    start: datetime
    end: datetime
    people_who_replied_to_me: int
    people_i_replied_to: int
    questions_answered_first: int


class OwnerTrendRead(BaseModel):
    weeks: list[OwnerTrendWeekRead]
    note: str


class OwnerReportRead(BaseModel):
    archive_last_message_at: datetime | None
    archive_age_days: int | None
    corpus_id: str
    snapshot_id: str
    window_days: int
    warnings: list[OwnerWarningRead]
    replay_available: bool
    position: OwnerPositionRead
    pattern: OwnerPatternRead
    community: OwnerCommunityRead
    trend: OwnerTrendRead
    notes: list[str]

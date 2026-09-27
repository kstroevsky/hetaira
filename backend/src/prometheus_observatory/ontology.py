from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any, Generic, Literal, TypeVar

from pydantic import BaseModel, Field, model_validator


class EpistemicLevel(StrEnum):
    SOURCE = "L0_SOURCE"
    OBSERVATION = "L1_OBSERVATION"
    MEASUREMENT = "L2_MEASUREMENT"
    INTERPRETATION = "L3_INTERPRETATION"
    CAUSAL = "L4_CAUSAL"


class CausalStatus(StrEnum):
    OBSERVED = "observed"
    DESCRIPTIVE = "descriptive"
    ASSOCIATIONAL = "associational"
    PREDICTIVE = "predictive"
    QUASI_CAUSAL = "quasi_causal"
    CAUSAL = "causal"


class AnnotationStatus(StrEnum):
    PROVISIONAL = "provisional"
    CONFIRMED = "confirmed"
    DISPUTED = "disputed"
    REJECTED = "rejected"
    SUPERSEDED = "superseded"


class SemanticIdentityLevel(StrEnum):
    EXACT_IDENTITY = "EXACT_IDENTITY"
    REVIEWED_SEMANTIC_IDENTITY = "REVIEWED_SEMANTIC_IDENTITY"
    PROVISIONAL_SEMANTIC_NEIGHBORHOOD = "PROVISIONAL_SEMANTIC_NEIGHBORHOOD"


class SemanticRelationType(StrEnum):
    SEMANTICALLY_EQUIVALENT = "SEMANTICALLY_EQUIVALENT"
    REFINES = "REFINES"
    SPECIALIZES = "SPECIALIZES"
    REVISES = "REVISES"
    CONTRADICTS = "CONTRADICTS"
    RELATED = "RELATED"


class SemanticIdentityReference(BaseModel):
    identity_level: SemanticIdentityLevel
    cluster_id: str | None = None
    cluster_key: str | None = None
    cluster_version: int | None = Field(default=None, ge=1)
    identity_key_version: str
    exact_identity_key: str | None = None
    validation_status: str

    @model_validator(mode="after")
    def validate_cluster_reference(self) -> SemanticIdentityReference:
        cluster_fields = (self.cluster_id, self.cluster_key, self.cluster_version)
        if any(value is not None for value in cluster_fields) and not all(
            value is not None for value in cluster_fields
        ):
            raise ValueError("cluster identity must include id, key, and version together")
        if (
            self.identity_level == SemanticIdentityLevel.EXACT_IDENTITY
            and self.exact_identity_key is None
        ):
            raise ValueError("exact identity references require an exact identity key")
        if (
            self.identity_level == SemanticIdentityLevel.PROVISIONAL_SEMANTIC_NEIGHBORHOOD
            and self.cluster_id is not None
        ):
            raise ValueError("provisional semantic neighborhoods cannot be accepted clusters")
        return self


class PrivacyPolicy(StrEnum):
    LOCAL_ONLY = "LOCAL_ONLY"
    API_PSEUDONYMIZED_MINIMAL = "API_PSEUDONYMIZED_MINIMAL"
    API_RAW_EVIDENCE_ONLY = "API_RAW_EVIDENCE_ONLY"
    API_SELECTED_EPISODE = "API_SELECTED_EPISODE"


class RunStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class EvidenceRef(BaseModel):
    object_type: str
    object_id: str
    revision_id: str | None = None
    start_codepoint: int | None = Field(default=None, ge=0)
    end_codepoint: int | None = Field(default=None, ge=0)
    exact_text_hash: str | None = None

    @model_validator(mode="after")
    def validate_span(self) -> EvidenceRef:
        if (self.start_codepoint is None) != (self.end_codepoint is None):
            raise ValueError("start_codepoint and end_codepoint must be supplied together")
        if self.start_codepoint is not None and self.end_codepoint < self.start_codepoint:
            raise ValueError("end_codepoint cannot precede start_codepoint")
        return self


class Provenance(BaseModel):
    corpus_snapshot_id: str
    ontology_version: str
    codebook_version: str
    pipeline_version: str
    prompt_version: str | None = None
    model_provider: str = "deterministic"
    model: str = "rules-ru-v1"
    model_revision: str | None = None
    quantization: str | None = None
    retrieval_trace_id: str | None = None
    analysis_run_id: str
    random_seed: int | None = None
    created_at: datetime


T = TypeVar("T")


class Alternative(BaseModel):
    value: Any
    probability: float | None = Field(default=None, ge=0, le=1)


class MeasurementSourceIdentity(BaseModel):
    object_type: str
    object_id: str
    revision_id: str | None = None
    analysis_run_id: str | None = None
    artifact_hash: str | None = None


class MeasurementReviewIdentity(BaseModel):
    review_type: str
    review_id: str
    decision: str
    reviewer: str | None = None
    reviewed_at: datetime | None = None


class MeasurementAlternative(BaseModel):
    alternative_id: str
    value: Any
    raw_score: float | None = None
    calibrated_probability: float | None = Field(default=None, ge=0, le=1)
    mutual_exclusion_group: str | None = None
    no_link_state: bool = False


class MeasurementSamplingContract(BaseModel):
    model_id: str
    model_version: str
    model_kind: Literal["joint", "conditional"]
    legal_state_space_explicit: bool
    mutual_exclusions_explicit: bool
    retains_correlated_choices: bool
    possible_no_link_state_explicit: bool


class MeasurementUncertaintyInput(BaseModel):
    schema_version: Literal["measurement-uncertainty-input@0.2.0"] = (
        "measurement-uncertainty-input@0.2.0"
    )
    source: MeasurementSourceIdentity
    review: MeasurementReviewIdentity | None = None
    validity_state: Literal[
        "SOURCE_NATIVE",
        "REVIEWED",
        "PROVISIONAL",
        "DISPUTED",
        "REJECTED",
        "ABSTAIN",
        "UNAVAILABLE",
    ]
    score_semantics: str
    raw_score: float | None = None
    calibrated_probability: float | None = Field(default=None, ge=0, le=1)
    calibration_identity: str | None = None
    alternatives: list[MeasurementAlternative] = Field(default_factory=list)
    endpoint_state: Literal[
        "RESOLVED",
        "ALTERNATIVE_SET",
        "DISPUTED",
        "ABSTAIN",
        "NO_LINK_ALLOWED",
        "UNAVAILABLE",
    ]
    dependencies: list[MeasurementSourceIdentity] = Field(default_factory=list)
    sampling_contract: MeasurementSamplingContract | None = None

    @model_validator(mode="after")
    def validate_probability_contract(self) -> MeasurementUncertaintyInput:
        alternative_ids = [alternative.alternative_id for alternative in self.alternatives]
        if len(alternative_ids) != len(set(alternative_ids)):
            raise ValueError("measurement alternatives require unique alternative_id values")
        has_probabilities = self.calibrated_probability is not None or any(
            alternative.calibrated_probability is not None for alternative in self.alternatives
        )
        if has_probabilities and not self.calibration_identity:
            raise ValueError("calibrated probabilities require an explicit calibration identity")
        if self.sampling_contract is not None:
            if not self.calibration_identity:
                raise ValueError("sampling requires an explicit calibration identity")
            if not has_probabilities:
                raise ValueError("sampling requires calibrated probabilities")
            contract = self.sampling_contract
            if not (
                contract.legal_state_space_explicit
                and contract.mutual_exclusions_explicit
                and contract.retains_correlated_choices
                and contract.possible_no_link_state_explicit
            ):
                raise ValueError(
                    "sampling contract must preserve legal states, mutual exclusions, correlated "
                    "choices, and an explicit possible no-link state"
                )
            if not self.alternatives:
                raise ValueError("sampling contract requires an explicit alternative state space")
            if any(
                alternative.calibrated_probability is None for alternative in self.alternatives
            ):
                raise ValueError(
                    "sampling contract requires calibrated probability for every alternative state"
                )
            if any(
                not alternative.mutual_exclusion_group for alternative in self.alternatives
            ):
                raise ValueError(
                    "sampling contract requires explicit mutual-exclusion groups for alternatives"
                )
            if not any(alternative.no_link_state for alternative in self.alternatives):
                raise ValueError(
                    "sampling contract requires an explicit possible no-link alternative"
                )
        return self


class AnnotationEnvelope(BaseModel, Generic[T]):
    value: T
    evidence: list[EvidenceRef]
    status: AnnotationStatus = AnnotationStatus.PROVISIONAL
    raw_confidence: float | None = Field(default=None, ge=0, le=1)
    calibrated_confidence: float | None = Field(default=None, ge=0, le=1)
    alternatives: list[Alternative] = Field(default_factory=list)
    provenance: Provenance


class Uncertainty(BaseModel):
    method: str
    lower: float | None = None
    upper: float | None = None
    explanation: list[str] = Field(default_factory=list)


class MeasurementEnvelope(BaseModel):
    definition_id: str
    population: dict[str, Any]
    unit_of_analysis: str
    interval: dict[str, datetime | None]
    windowing: dict[str, Any]
    estimate: float | dict[str, float]
    uncertainty: Uncertainty
    numerator: float | None = None
    denominator: float | None = None
    sample_size: int = Field(ge=0)
    missingness: dict[str, Any] = Field(default_factory=dict)
    controls: list[str] = Field(default_factory=list)
    null_model: dict[str, Any] | None = None
    dependency_results: list[str] = Field(default_factory=list)
    provenance: Provenance


class FindingEnvelope(BaseModel):
    claim: str
    epistemic_level: EpistemicLevel
    causal_status: CausalStatus
    supporting_evidence: list[EvidenceRef]
    counterevidence: list[EvidenceRef] = Field(default_factory=list)
    alternative_explanations: list[str] = Field(default_factory=list)
    sensitivity_results: list[dict[str, Any]] = Field(default_factory=list)
    dependency_dag_root: str
    provenance: Provenance

    @model_validator(mode="after")
    def causal_claim_requires_l4(self) -> FindingEnvelope:
        if (
            self.causal_status == CausalStatus.CAUSAL
            and self.epistemic_level != EpistemicLevel.CAUSAL
        ):
            raise ValueError("causal findings must use the L4_CAUSAL epistemic level")
        return self


ObjectType = Literal[
    "message",
    "revision",
    "utterance",
    "span",
    "proposition",
    "participant",
    "episode",
    "measurement",
    "finding",
]

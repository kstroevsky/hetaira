from __future__ import annotations

import subprocess
from enum import StrEnum
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

SOURCE_AREA_IDS: tuple[str, ...] = tuple(f"NLP-{index:02d}" for index in range(1, 23))
INHERITED_BASELINE_IDS: tuple[str, ...] = tuple(f"NLP-{index:02d}-BASE" for index in range(1, 23))

CANONICAL_ACTIVE_CONTINUATION_IDS: tuple[str, ...] = (
    "PLAN-01",
    "GOV-01",
    "GOV-02",
    "RUN-01",
    "RUN-02",
    "RUN-03",
    "RUN-04",
    "OBS-01",
    "OBS-02",
    "OBS-03",
    "OPS-01",
    "OPS-02",
    "FIX-01",
    "FIX-02",
    "FIX-03",
    "FIX-04",
    "STAT-01",
    "STAT-02",
    "STAT-03",
    "NLP-01-FEATURES",
    "NLP-03-LANGUAGE",
    "SEM-01",
    "LAB-01",
    "LAB-02",
    "LAB-03",
    "LAB-04",
    "LAB-05",
    "DOM-01",
    "DOM-02",
    "DOM-03",
    "DOM-04",
    "REF-01",
    "REF-02",
    "REF-03",
    "REF-04",
    "REF-05",
    "UI-01",
    "REL-01",
    "TEST-01",
)

CANONICAL_DEFERRED_IDS: tuple[str, ...] = (
    *(f"NLP-{index:02d}-LATER" for index in range(1, 23)),
    "DEFER-LLM",
    "DEFER-CAUSAL",
    "DEFER-CALIBRATION",
)

CANONICAL_AUDIT_IDS: tuple[str, ...] = tuple(f"AUD-{index:02d}" for index in range(1, 41))
APPROVED_TRANCHES: tuple[str, ...] = ("A", "B", "C", "D", "E", "F")


class PlanDisposition(StrEnum):
    ACTIVE = "active"
    DEFERRED = "deferred"
    SUPERSEDED = "superseded"


class ImplementationState(StrEnum):
    PLANNED = "PLANNED"
    PARTIAL = "PARTIAL"
    IMPLEMENTED = "IMPLEMENTED"


class MethodRole(StrEnum):
    BASELINE = "BASELINE"
    CHALLENGER = "CHALLENGER"
    PRODUCTION = "PRODUCTION"


class EvaluationState(StrEnum):
    UNEVALUATED = "UNEVALUATED"
    REFERENCE_EVALUATED = "REFERENCE_EVALUATED"
    VALIDATED = "VALIDATED"


class PromotionState(StrEnum):
    PROVISIONAL = "PROVISIONAL"
    PROMOTED = "PROMOTED"
    RETIRED = "RETIRED"


class ContractState(StrEnum):
    UNSPECIFIED = "UNSPECIFIED"
    CONTRACT_DEFINED = "CONTRACT_DEFINED"


class CapabilityRecord(BaseModel):
    id: str
    parent_id: str | None = None
    canonical_requirement_id: str
    ledger_role: str = "implementation"
    source_reference: str
    audit_ids: list[str] = Field(default_factory=list)
    intended_behavior: str
    implementation_evidence: list[str] = Field(default_factory=list)
    implementation_commit: str | None = None
    uncommitted_evidence_digest: str | None = None
    tests: list[str] = Field(default_factory=list)
    producer: str
    configuration: str
    dependencies: list[str] = Field(default_factory=list)
    tranche: str
    implementation_chronology: str | None = None
    counts_as_current_obligation: bool = True
    superseded_by: str | None = None
    disposition: PlanDisposition
    deferral_reason: str | None = None
    unlock_condition: str | None = None
    implementation_state: ImplementationState
    method_role: MethodRole
    evaluation_state: EvaluationState
    promotion_state: PromotionState
    contract_state: ContractState


class CapabilityDenominators(BaseModel):
    source_area_breadth: dict[str, Any]
    active_continuation_obligations: dict[str, int]
    active_capability_children: dict[str, int]
    scientific_maturity: dict[str, int]
    deferred_obligations: dict[str, int]
    tranche_counts: dict[str, int]
    audit_coverage: dict[str, int]


class CapabilityInventory(BaseModel):
    schema_version: str = "hetaira.capability-inventory.v1"
    projection_version: str = "hetaira.canonical-completion-projection.v1"
    parent_ids: list[str]
    children: list[CapabilityRecord]
    deferred_children: list[CapabilityRecord] = Field(default_factory=list)
    counts: dict[str, dict[str, int]]
    denominators: CapabilityDenominators


def _deferred_records() -> list[CapabilityRecord]:
    later_specs: tuple[tuple[str, str, str, str, str], ...] = (
        (
            "NLP-01-LATER",
            "NLP-01",
            "Supervised pair classifier, cross-encoder challenger and global graph decoder.",
            "Deferred challenger pending independent reply references and calibrated scores.",
            "Independent frozen reply references and calibrated probabilities before promotion.",
        ),
        (
            "NLP-02-LATER",
            "NLP-02",
            (
                "EDU segmentation, trained relation/structure parser, semi-supervised and "
                "cross-domain challengers."
            ),
            "Deferred challenger pending stable discourse codebook and endpoint references.",
            (
                "Stable discourse codebook, independent endpoint references and "
                "full-earlier-conversation candidate-recall evaluation."
            ),
        ),
        (
            "NLP-03-LATER",
            "NLP-03",
            "Validated dependency parser, SRL and model-based NER across mixed Russian text.",
            "Deferred challenger pending operator-provisioned local parser and task references.",
            "Pinned local parser, exact offset contract and independent task references.",
        ),
        (
            "NLP-04-LATER",
            "NLP-04",
            (
                "Task-specific encoder fine-tuning and model comparisons: XLM-R, RoBERTa, "
                "ModernBERT-like, ELECTRA, sentence and cross-encoders."
            ),
            "Deferred challenger pending blind development data and local model provisioning.",
            (
                "Suitable blind training/development data, explicit local provisioning and "
                "frozen evaluation."
            ),
        ),
        (
            "NLP-05-LATER",
            "NLP-05",
            "Calibrated domain NLI and implicit-entailment challenge evaluation.",
            "Deferred challenger pending independent proposition-pair references.",
            (
                "Independent proposition-pair references including attribution, negation and "
                "implicit cases."
            ),
        ),
        (
            "NLP-06-LATER",
            "NLP-06",
            "Specialized component/relation classifier and graph-structural argument decoder.",
            "Deferred challenger pending stable proposition endpoints and argument references.",
            (
                "Stable proposition endpoints, support/attack/none references and independent "
                "comparison."
            ),
        ),
        (
            "NLP-07-LATER",
            "NLP-07",
            "Sender/event-timing hazards, cyclic/transitive and participation-shift covariates.",
            "Deferred timing challenger separate from sender-conditioned receiver choice.",
            (
                "History-valid risk sets and simulation/conditional GOF; timing model validated "
                "separately."
            ),
        ),
        (
            "NLP-08-LATER",
            "NLP-08",
            (
                "Cox PH, accelerated failure time and frailty; time to resolution, acceptance, "
                "re-entry or topic end."
            ),
            "Deferred survival challenger requiring validated outcomes and cluster checks.",
            (
                "Defined eligible outcomes/censoring, adequate clusters, proportional-hazards or "
                "alternative model checks."
            ),
        ),
        (
            "NLP-09-LATER",
            "NLP-09",
            (
                "Sparse fitted multivariate Hawkes baseline intensity/kernel/regularization/"
                "likelihood."
            ),
            "Deferred timing model; current baseline is an exponential excitation moment proxy.",
            (
                "Adequate actor/event complexity, synthetic recovery, residual and temporal GOF; "
                "no causal trigger claim."
            ),
        ),
        (
            "NLP-10-LATER",
            "NLP-10",
            (
                "Broader validated Russian syntax, vocabulary, terminology, formality, "
                "hedge/certainty inventory and adjusted multilevel accommodation."
            ),
            "Deferred linguistic accommodation challenger pending Russian feature validation.",
            (
                "Independent feature validity plus reliable topic/act controls and cluster-level "
                "sensitivity."
            ),
        ),
        (
            "NLP-11-LATER",
            "NLP-11",
            (
                "MMD, Wasserstein, energy distance and contextual sense-distribution "
                "challengers."
            ),
            "Deferred semantic-change challenger pending token/occurrence representations.",
            (
                "Reliable token/occurrence representations, calendar/specification controls and "
                "held-out change references."
            ),
        ),
        (
            "NLP-12-LATER",
            "NLP-12",
            (
                "Dynamic/structural topic models, BERTopic-like/HDBSCAN challengers and "
                "McDonald omega diagnostic."
            ),
            "Deferred topic challenger pending reliability and measurement-model verification.",
            (
                "Within-method reliability, an appropriate omega measurement model and fit-time "
                "population controls."
            ),
        ),
        (
            "NLP-13-LATER",
            "NLP-13",
            "Bayesian online change points, PELT and alternative cost models.",
            "Deferred change-point challenger pending search-aware null and recovery gates.",
            (
                "No-change null, search-aware family control, simulation recovery and "
                "data-independent protocol freeze."
            ),
        ),
        (
            "NLP-14-LATER",
            "NLP-14",
            "Explicit state-space models and dyad latent-state challengers.",
            "Deferred latent-state challenger pending identifiability and posterior validation.",
            (
                "Effective-sample/identifiability gates, posterior/filtering validation and "
                "comparison to no-state baseline."
            ),
        ),
        (
            "NLP-15-LATER",
            "NLP-15",
            (
                "Dynamic SBM, temporal/multilayer and signed community models; substantive "
                "coalition migration."
            ),
            "Deferred multilayer community challenger; interaction communities are not coalitions.",
            "Stable lineage and distinct validated interaction/position/knowledge layers.",
        ),
        (
            "NLP-16-LATER",
            "NLP-16",
            (
                "Richer dialogue/temporal motifs interpreted as mediation, brokerage or "
                "diffusion."
            ),
            "Deferred motif interpretation pending legal nulls and controlled validation.",
            "Opportunity-valid nulls, endpoint validity and controlled independent interpretation.",
        ),
        (
            "NLP-17-LATER",
            "NLP-17",
            "PrefixSpan/non-contiguous sequential patterns and frequent episodes.",
            "Deferred sequence challenger pending development-frozen patterns and outcomes.",
            (
                "Frozen development-selected patterns, legal nulls and validated outcomes for "
                "outcome association."
            ),
        ),
        (
            "NLP-18-LATER",
            "NLP-18",
            (
                "Additional sender/time/degree/activity/topic-window nulls and efficient "
                "constrained samplers."
            ),
            "Deferred constrained-swap sampler challenger pending mixing validation.",
            (
                "Per-estimand exchangeability, preserved constraints, sampler distribution and "
                "mixing validation."
            ),
        ),
        (
            "NLP-19-LATER",
            "NLP-19",
            (
                "Frequentist GLMM or Bayesian multilevel model with estimated variance "
                "components and intervals; interactions/topic/time/recipient effects."
            ),
            "Deferred multilevel challenger; current baseline is regularized group-effects MAP.",
            (
                "Defined outcomes and independent clusters, supported hierarchy and "
                "simulation/fit/interval calibration."
            ),
        ),
        (
            "NLP-20-LATER",
            "NLP-20",
            (
                "Alternative discrete/nonparametric TE/PID estimators and "
                "bias/discretization/history sensitivity."
            ),
            "Deferred experimental information-dynamics challenger.",
            (
                "Effective-sample, stationary/surrogate validity and family control; remains "
                "experimental."
            ),
        ),
        (
            "NLP-21-LATER",
            "NLP-21",
            "Contextual sequence/graph affect classifiers including speaker dependencies.",
            "Deferred linguistic-affect challenger; never infers internal emotions.",
            "Independent linguistic-affect labels; no inference of internal emotions.",
        ),
        (
            "NLP-22-LATER",
            "NLP-22",
            (
                "Validated model-based coreference/entity linking and cross-message mention "
                "clustering."
            ),
            "Deferred coreference challenger pending independent ambiguity-aware references.",
            "Reversible mention links, exact offsets and independent ambiguity-aware references.",
        ),
    )

    records = [
        CapabilityRecord(
            id=req_id,
            parent_id=parent_id,
            canonical_requirement_id=req_id,
            ledger_role="deferred_challenger",
            source_reference=f"algorithmic-nlp-completion-plan.md#{req_id}",
            intended_behavior=intended_behavior,
            implementation_evidence=[],
            tests=[],
            producer=f"deferred:{req_id.lower()}",
            configuration=(
                "Retained challenger alternative; comparison candidate only, not a commitment "
                "to ship every alternative."
            ),
            dependencies=[f"{parent_id}-BASE"],
            tranche="Later",
            disposition=PlanDisposition.DEFERRED,
            deferral_reason=deferral_reason,
            unlock_condition=unlock_condition,
            implementation_state=ImplementationState.PLANNED,
            method_role=MethodRole.CHALLENGER,
            evaluation_state=EvaluationState.UNEVALUATED,
            promotion_state=PromotionState.PROVISIONAL,
            contract_state=ContractState.CONTRACT_DEFINED,
        )
        for req_id, parent_id, intended_behavior, deferral_reason, unlock_condition in later_specs
    ]

    records.extend(
        [
            CapabilityRecord(
                id="DEFER-LLM",
                canonical_requirement_id="DEFER-LLM",
                ledger_role="negative_control",
                source_reference="algorithmic-nlp-completion-plan.md#DEFER-LLM",
                intended_behavior=(
                    "Defer generative LLM extraction, teaching, adjudication, interpretation and "
                    "composite influence, power, persuasion, coalition, health, forecasting, "
                    "pivotal-moment and institutionalization claims."
                ),
                implementation_evidence=[],
                tests=[],
                producer="deferred:generative-and-composite-guardrail",
                configuration=(
                    "No generative LLM adapter or unqualified composite score is enabled; "
                    "INCORPORATED_INTO_DECISION is not institutionalization."
                ),
                dependencies=["GOV-02-A", "REF-02-D1"],
                tranche="Later",
                disposition=PlanDisposition.DEFERRED,
                deferral_reason=(
                    "Out of non-generative measurement scope and gated behind validated "
                    "primitives, outcomes and explicit product-owner authorization."
                ),
                unlock_condition=(
                    "Preserved scientific promotion gates pass on requisite validated primitives "
                    "and outcomes, plus explicit accepted scope decision."
                ),
                implementation_state=ImplementationState.PLANNED,
                method_role=MethodRole.CHALLENGER,
                evaluation_state=EvaluationState.UNEVALUATED,
                promotion_state=PromotionState.PROVISIONAL,
                contract_state=ContractState.CONTRACT_DEFINED,
            ),
            CapabilityRecord(
                id="DEFER-CAUSAL",
                canonical_requirement_id="DEFER-CAUSAL",
                ledger_role="negative_control",
                source_reference="algorithmic-nlp-completion-plan.md#DEFER-CAUSAL",
                intended_behavior=(
                    "Reserve L4 causal identification requirements (estimand, DAG/identification, "
                    "pre-treatment covariates, positivity/overlap, group interference/spillover, "
                    "confounding sensitivity and negative controls) without implementing causal "
                    "claims in tranches A-F."
                ),
                implementation_evidence=[],
                tests=[],
                producer="deferred:l4-causal-identification-guardrail",
                configuration=(
                    "Identification strength remains descriptive or associational; quasi-causal "
                    "and causal claims require identification_design_id and explicit L4 support."
                ),
                dependencies=["GOV-02-A", "OBS-02-B1", "OBS-03-B1", "LAB-02-D1"],
                tranche="Later",
                disposition=PlanDisposition.DEFERRED,
                deferral_reason="No causal implementation in tranches A-F.",
                unlock_condition=(
                    "Explicit causal estimand, identification argument, positivity/overlap, "
                    "group interference/exposure mapping, sensitivity and negative controls plus "
                    "separate accepted scope decision."
                ),
                implementation_state=ImplementationState.PLANNED,
                method_role=MethodRole.CHALLENGER,
                evaluation_state=EvaluationState.UNEVALUATED,
                promotion_state=PromotionState.PROVISIONAL,
                contract_state=ContractState.CONTRACT_DEFINED,
            ),
            CapabilityRecord(
                id="DEFER-CALIBRATION",
                canonical_requirement_id="DEFER-CALIBRATION",
                ledger_role="negative_control",
                source_reference="algorithmic-nlp-completion-plan.md#DEFER-CALIBRATION",
                intended_behavior=(
                    "Keep external-domain validation, full scientific promotion, calibrated "
                    "posterior graph/cluster imputation, trained supervised classifiers and "
                    "derived pgvector interactive indexing blocked until real independent "
                    "evidence, calibration or operational prerequisites exist."
                ),
                implementation_evidence=[],
                tests=[],
                producer="deferred:data-and-calibration-prerequisites",
                configuration=(
                    "Local deterministic baselines, blind human review and specification "
                    "sensitivity remain usable without assuming annotation, calibration or "
                    "model-provisioning prerequisites are satisfied."
                ),
                dependencies=["REF-01-D2", "REF-02-D1", "LAB-03-D1", "OPS-02-D1"],
                tranche="Later",
                disposition=PlanDisposition.DEFERRED,
                deferral_reason=(
                    "Blocked on real independent human references, calibrated probabilistic "
                    "models, local model provisioning or interactive similarity demand."
                ),
                unlock_condition=(
                    "Real independent held-out annotations, verified probability calibration "
                    "(ECE/Brier and risk-coverage), explicit local model provisioning or "
                    "demonstrated pgvector interactive query need."
                ),
                implementation_state=ImplementationState.PLANNED,
                method_role=MethodRole.CHALLENGER,
                evaluation_state=EvaluationState.UNEVALUATED,
                promotion_state=PromotionState.PROVISIONAL,
                contract_state=ContractState.CONTRACT_DEFINED,
            ),
        ]
    )
    return records


def capability_inventory() -> CapabilityInventory:
    records = [
        CapabilityRecord(
            id="PLAN-01-A",
            canonical_requirement_id="PLAN-01",
            ledger_role="scope",
            source_reference="algorithmic-nlp-completion-plan.md#PLAN-01",
            intended_behavior=(
                "Deliver a coherent non-generative measurement system across tranches A-F with "
                "typed APIs, regressions, additive migrations and Russian workbench surfaces "
                "while keeping delivery separate from scientific promotion."
            ),
            implementation_evidence=[
                "capabilities.py",
                "api.py",
                "CapabilitiesWorkbench.tsx",
                "docs/algorithmic-nlp-completion-plan.md",
            ],
            implementation_commit="9450f41",
            tests=["test_capabilities.py", "CapabilitiesWorkbench.test.tsx"],
            producer="hetaira.delivery-plan-gate.v1",
            configuration=(
                "Cross-cutting scope mapping across tranches A-F; preserves legacy artifacts "
                "under original versions and makes no scientific promotion claim."
            ),
            dependencies=["GOV-01-A", "GOV-02-A", "TEST-01-F1"],
            tranche="A",
            implementation_chronology="A",
            disposition=PlanDisposition.ACTIVE,
            implementation_state=ImplementationState.IMPLEMENTED,
            method_role=MethodRole.PRODUCTION,
            evaluation_state=EvaluationState.UNEVALUATED,
            promotion_state=PromotionState.PROVISIONAL,
            contract_state=ContractState.CONTRACT_DEFINED,
        ),
        CapabilityRecord(
            id="GOV-01-A",
            canonical_requirement_id="GOV-01",
            ledger_role="governance",
            source_reference="algorithmic-nlp-continuation-plan.md#GOV-01",
            audit_ids=["AUD-02", "AUD-18"],
            intended_behavior=(
                "Track lifecycle dimensions independently from plan disposition and project "
                "runtime inventory and current verification summaries from one canonical ledger."
            ),
            implementation_evidence=[
                "capabilities.py",
                "GET /api/capabilities",
                "GET /api/capabilities/summary",
                "CapabilitiesWorkbench.tsx",
            ],
            implementation_commit="64fd671",
            tests=["test_capabilities.py", "CapabilitiesWorkbench.test.tsx"],
            producer="hetaira.capability-inventory.v1",
            configuration=(
                "22 source-area breadth parents; 39 canonical active continuation obligations; "
                "25 retained deferred alternatives/guardrails; historical stage records separated "
                "from current denominators; combined dependency namespace validator"
            ),
            dependencies=[],
            tranche="A",
            implementation_chronology="A",
            disposition=PlanDisposition.ACTIVE,
            implementation_state=ImplementationState.IMPLEMENTED,
            method_role=MethodRole.PRODUCTION,
            evaluation_state=EvaluationState.UNEVALUATED,
            promotion_state=PromotionState.PROVISIONAL,
            contract_state=ContractState.CONTRACT_DEFINED,
        ),
        CapabilityRecord(
            id="GOV-02-A",
            canonical_requirement_id="GOV-02",
            ledger_role="guardrail",
            source_reference="algorithmic-nlp-completion-plan.md#GOV-02",
            intended_behavior=(
                "Enforce L0-L4 epistemic separation, LOCAL_ONLY privacy, literal loopback local "
                "model gateway policy, immutable source revisions/Unicode spans, unresolved "
                "sender exclusion and strict corpus/snapshot isolation."
            ),
            implementation_evidence=[
                "model_gateway.py",
                "ontology.py",
                "identity.py",
                "selectors.py",
                "source_reader.py",
                "archive_search.py",
            ],
            implementation_commit="42d3dcd",
            tests=[
                "test_model_gateway.py",
                "test_source_reader.py",
                "test_archive_search.py",
                "test_close02_selectors_and_replay.py",
            ],
            producer="hetaira.scientific-privacy-guardrails.v1",
            configuration=(
                "Cross-cutting guardrail mapping; zero external API egress; literal loopback "
                "pinned model revisions only; unresolved senders excluded from person-level "
                "estimates; composite corpus/snapshot ownership enforced across reads and builds"
            ),
            dependencies=["GOV-01-A"],
            tranche="A",
            implementation_chronology="A",
            disposition=PlanDisposition.ACTIVE,
            implementation_state=ImplementationState.IMPLEMENTED,
            method_role=MethodRole.PRODUCTION,
            evaluation_state=EvaluationState.UNEVALUATED,
            promotion_state=PromotionState.PROVISIONAL,
            contract_state=ContractState.CONTRACT_DEFINED,
        ),
        CapabilityRecord(
            id="FIX-01-A",
            parent_id="NLP-01",
            canonical_requirement_id="FIX-01",
            ledger_role="implementation",
            source_reference="algorithmic-nlp-continuation-plan.md#FIX-01",
            audit_ids=["AUD-03"],
            intended_behavior="Typed native-reply semantics and exact discourse-cue evidence.",
            implementation_evidence=["conversation_graph.py"],
            implementation_commit="fa2ef1c",
            tests=["test_conversation_graph.py"],
            producer="conversation-graph-rules-ru@0.8.0",
            configuration=(
                "native precedence; 40-candidate universe; 8 hours; 5 ranked outputs; rank-1 0.15"
            ),
            dependencies=["GOV-02"],
            tranche="A",
            implementation_chronology="A",
            disposition=PlanDisposition.ACTIVE,
            implementation_state=ImplementationState.IMPLEMENTED,
            method_role=MethodRole.BASELINE,
            evaluation_state=EvaluationState.UNEVALUATED,
            promotion_state=PromotionState.PROVISIONAL,
            contract_state=ContractState.CONTRACT_DEFINED,
        ),
        CapabilityRecord(
            id="FIX-02-A",
            parent_id="NLP-06",
            canonical_requirement_id="FIX-02",
            ledger_role="implementation",
            source_reference="algorithmic-nlp-continuation-plan.md#FIX-02",
            audit_ids=["AUD-04", "AUD-05"],
            intended_behavior="Discourse-only and quoted cues abstain from argument edges.",
            implementation_evidence=["reasoning_graph.py"],
            implementation_commit="64fd671",
            tests=["test_reasoning_graph.py"],
            producer="argument-relation-rules@0.4.0",
            configuration=(
                "single proposition endpoints; unquoted cue must share lexical content with the "
                "target proposition, while standalone/deictic cues require a source-native reply"
            ),
            dependencies=["FIX-01-A"],
            tranche="A",
            implementation_chronology="A",
            disposition=PlanDisposition.ACTIVE,
            implementation_state=ImplementationState.IMPLEMENTED,
            method_role=MethodRole.BASELINE,
            evaluation_state=EvaluationState.UNEVALUATED,
            promotion_state=PromotionState.PROVISIONAL,
            contract_state=ContractState.CONTRACT_DEFINED,
        ),
        CapabilityRecord(
            id="FIX-03-A",
            parent_id="NLP-08",
            canonical_requirement_id="FIX-03",
            ledger_role="implementation",
            source_reference="algorithmic-nlp-continuation-plan.md#FIX-03",
            audit_ids=["AUD-08", "AUD-09"],
            intended_behavior="Do not claim Greenwood intervals while interval fields are absent.",
            implementation_evidence=["interaction_dynamics.py"],
            implementation_commit="64fd671",
            tests=["test_interaction_dynamics.py"],
            producer="interaction-dynamics@0.3.0",
            configuration=(
                "historical tranche-A interim label correction superseded by FIX-03-C1; "
                "point estimate only; conservative observation-boundary censoring; "
                "previously-observed responder opportunity estimand"
            ),
            dependencies=[],
            tranche="A",
            implementation_chronology="A",
            counts_as_current_obligation=False,
            superseded_by="FIX-03-C1",
            disposition=PlanDisposition.SUPERSEDED,
            implementation_state=ImplementationState.IMPLEMENTED,
            method_role=MethodRole.BASELINE,
            evaluation_state=EvaluationState.UNEVALUATED,
            promotion_state=PromotionState.PROVISIONAL,
            contract_state=ContractState.CONTRACT_DEFINED,
        ),
        CapabilityRecord(
            id="UI-01-A",
            canonical_requirement_id="UI-01",
            ledger_role="implementation",
            source_reference="algorithmic-nlp-continuation-plan.md#UI-01",
            audit_ids=["AUD-40"],
            intended_behavior=(
                "Typed validity metadata with explicit legacy unassessed state, connected source "
                "evidence navigation, canonical capability projection UI, operator reference "
                "seams and bounded rendering of large evidence collections."
            ),
            implementation_evidence=[
                "validity.py",
                "ArtifactDetails.tsx",
                "App.tsx evidence navigation",
                "SourceEvidenceButton.tsx",
                "CollectionPagination.tsx",
                "pagedCollection.ts",
                "api/types.ts epistemic source identity",
                "CapabilitiesWorkbench.tsx",
                "ReferenceReliabilityPanel.tsx",
                "SemanticIdentityWorkbench.tsx",
                "StanceTrajectoryWorkbench.tsx",
                "OutcomeWorkbench.tsx",
                "KnowledgeFlowWorkbench.tsx",
                "RecoveryLabWorkbench.tsx",
            ],
            implementation_commit="a268c2e",
            tests=[
                "test_validity.py",
                "ArtifactDetails.test.tsx",
                "CollectionPagination.test.tsx",
                "CapabilitiesWorkbench.test.tsx",
                "AnnotationWorkbench.test.tsx",
                "App.test.tsx",
                "InteractionDynamicsWorkbench.test.tsx",
                "SemanticIdentityWorkbench.test.tsx",
                "StanceTrajectoryWorkbench.test.tsx",
                "OutcomeWorkbench.test.tsx",
                "KnowledgeFlowWorkbench.test.tsx",
                "RecoveryLabWorkbench.test.tsx",
            ],
            producer="hetaira.validity-report.v1",
            configuration=(
                "shared validity contract; application microscope links for exact source-message "
                "evidence; 20-item client pages for unbounded domain evidence collections while "
                "the complete immutable technical payload remains inspectable; temporal-scope and "
                "decision-reversal disclosures rendered in domain workbenches"
            ),
            dependencies=["GOV-01"],
            tranche="A",
            implementation_chronology="A",
            disposition=PlanDisposition.ACTIVE,
            implementation_state=ImplementationState.IMPLEMENTED,
            method_role=MethodRole.PRODUCTION,
            evaluation_state=EvaluationState.UNEVALUATED,
            promotion_state=PromotionState.PROVISIONAL,
            contract_state=ContractState.CONTRACT_DEFINED,
        ),
        CapabilityRecord(
            id="REL-01-A",
            canonical_requirement_id="REL-01",
            ledger_role="implementation",
            source_reference="algorithmic-nlp-continuation-plan.md#REL-01",
            intended_behavior="Run unit, lint, build and two-database migration replay in CI.",
            implementation_evidence=[
                ".github/workflows/ci.yml",
                ".github/workflows/reliability-gates.yml",
                "scripts/run_recovery_gate.py",
                "scripts/run_operator_corpus_gate.py",
                "e16d203ab7c4",
                "f2a1c3d4e5f6",
                "e4f5a6b7c8d9",
                "b7c8d9e0f1a2",
                "f1a2b3c4d5e6",
                "a1b2c3d4e5f7",
            ],
            implementation_commit="a4c5a4b",
            tests=[
                "SQLite upgrade-downgrade-upgrade",
                "PostgreSQL upgrade-downgrade-upgrade including reasoning graph provenance",
                "nightly synthetic recovery and million-message analysis gates",
                "manual operator full-corpus/local-model gate with RUN-04 environment report",
                "legacy retrieval snapshot identity backfill preserves UNKNOWN provenance",
            ],
            producer="github-actions-ci",
            configuration=(
                "Python 3.12; Node 22; PostgreSQL 18 + pgvector; synthetic/public fixtures; "
                "operator-only private/local-model gates"
            ),
            dependencies=["UI-01-A"],
            tranche="A",
            implementation_chronology="A",
            disposition=PlanDisposition.ACTIVE,
            implementation_state=ImplementationState.IMPLEMENTED,
            method_role=MethodRole.PRODUCTION,
            evaluation_state=EvaluationState.UNEVALUATED,
            promotion_state=PromotionState.PROVISIONAL,
            contract_state=ContractState.CONTRACT_DEFINED,
        ),
        CapabilityRecord(
            id="RUN-01-B1",
            canonical_requirement_id="RUN-01",
            ledger_role="implementation",
            source_reference="algorithmic-nlp-continuation-plan.md#RUN-01",
            intended_behavior=(
                "Resolve immutable feature and consumed review/dependency state before artifact "
                "cache lookup, with explicit build selectors across analytical producers."
            ),
            implementation_evidence=[
                "feature_dependencies.py",
                "selectors.py",
                "a31b7c9d2e40",
                "semantic_state.py@0.17.0",
                "semantic_identity.py@0.4.0",
                "stance_trajectories.py: semantic identity and annotation-review state hashes",
                "SemanticStateWorkbench.tsx",
                "SemanticIdentityWorkbench.tsx",
            ],
            implementation_commit="42d3dcd",
            tests=[
                "test_feature_dependencies.py",
                "test_semantic_state.py",
                "test_stance_trajectories.py",
                "test_close02_selectors_and_replay.py",
                "test_close05_close06_consumption_availability.py",
                "SemanticStateWorkbench.test.tsx",
                "SemanticIdentityWorkbench.test.tsx",
            ],
            producer="hetaira.feature-set-manifest.v1",
            configuration=(
                "exact completed feature set or producer run; explicit snapshot and dependency "
                "selectors across analytical build/result routes; immutable producer/model/config, "
                "coverage/membership/fit-population and consumed-review identity; explicit TF-IDF "
                "specification; no embedding-to-TF-IDF fallback; failed runs excluded from cache "
                "reuse"
            ),
            dependencies=[],
            tranche="B",
            implementation_chronology="B",
            disposition=PlanDisposition.ACTIVE,
            implementation_state=ImplementationState.IMPLEMENTED,
            method_role=MethodRole.PRODUCTION,
            evaluation_state=EvaluationState.UNEVALUATED,
            promotion_state=PromotionState.PROVISIONAL,
            contract_state=ContractState.CONTRACT_DEFINED,
        ),
        CapabilityRecord(
            id="RUN-02-B1",
            canonical_requirement_id="RUN-02",
            ledger_role="implementation",
            source_reference="algorithmic-nlp-continuation-plan.md#RUN-02",
            audit_ids=["AUD-33"],
            intended_behavior=(
                "Persist immutable snapshot-versioned session and episode membership."
            ),
            implementation_evidence=[
                "segmentation.py",
                "b42c8d0e3f51",
                "POST /api/corpora/{corpus_id}/segmentations",
                "semantic_state.py: exact segmentation dependency resolved before artifact lookup",
                (
                    "network_sequence.py: sequence inference uses exact snapshot "
                    "SegmentationMembership"
                ),
                "annotation_workbench.py: reference cohorts pin segmentation run/fingerprint",
                "outcomes.py and knowledge_flow.py: goals/outcomes/knowledge runs pin segmentation",
            ],
            implementation_commit="2c9c14b",
            tests=[
                "test_segmentation.py",
                "test_semantic_state.py",
                "test_network_sequence.py",
                "SemanticStateWorkbench.test.tsx",
                "NetworkSequenceWorkbench.test.tsx",
            ],
            producer="resolved-time-gap-v1",
            configuration=(
                "resolved timestamp; message-id tie break; configured gap hours; exact completed "
                "segmentation run pinned by snapshot consumers before cache lookup; legacy rows "
                "retained for compatibility"
            ),
            dependencies=["RUN-01-B1"],
            tranche="B",
            implementation_chronology="B",
            disposition=PlanDisposition.ACTIVE,
            implementation_state=ImplementationState.IMPLEMENTED,
            method_role=MethodRole.BASELINE,
            evaluation_state=EvaluationState.UNEVALUATED,
            promotion_state=PromotionState.PROVISIONAL,
            contract_state=ContractState.CONTRACT_DEFINED,
        ),
        CapabilityRecord(
            id="RUN-03-B1",
            canonical_requirement_id="RUN-03",
            ledger_role="implementation",
            source_reference="algorithmic-nlp-continuation-plan.md#RUN-03",
            audit_ids=["AUD-34"],
            intended_behavior=(
                "Freeze exact population membership and exclusions in content-addressed manifests."
            ),
            implementation_evidence=[
                "populations.py",
                "POST /api/corpora/{corpus_id}/populations",
                "GET /api/population-manifests/{manifest_id}/members",
                "semantic_state.py",
                "network_sequence.py",
                "statistical_synthesis.py",
                "experimental_dynamics.py",
                "interaction_dynamics.py",
            ],
            implementation_commit="2d4a729",
            tests=[
                "test_populations.py",
                "test_semantic_state.py",
                "test_network_sequence.py",
                "test_statistical_synthesis.py",
                "test_experimental_dynamics.py",
                "test_interaction_dynamics.py",
            ],
            producer="hetaira.population-manifest.v1",
            configuration=(
                "canonical JSONL membership with keyset paging and integrity verification; "
                "artifact-level bulk message provenance cites one immutable population manifest; "
                "migration tests compare legacy per-row order/count/hash page by page; "
                "endpoint-identity derivations and historical legacy edges remain intact"
            ),
            dependencies=["RUN-01-B1"],
            tranche="B",
            implementation_chronology="B",
            disposition=PlanDisposition.ACTIVE,
            implementation_state=ImplementationState.IMPLEMENTED,
            method_role=MethodRole.PRODUCTION,
            evaluation_state=EvaluationState.UNEVALUATED,
            promotion_state=PromotionState.PROVISIONAL,
            contract_state=ContractState.CONTRACT_DEFINED,
        ),
        CapabilityRecord(
            id="RUN-04-B1",
            canonical_requirement_id="RUN-04",
            ledger_role="implementation",
            source_reference="algorithmic-nlp-continuation-plan.md#RUN-04",
            intended_behavior=(
                "Attach immutable environment provenance to each analysis execution attempt "
                "without changing logical analysis identity, and execute non-mutating replay "
                "under identical logical specifications when environments differ."
            ),
            implementation_evidence=[
                "execution_provenance.py",
                "replay.py",
                "tone/compute.py",
                "models.py",
                "alembic/versions/d5e6f7a8b9c0_add_execution_environment_provenance.py",
                "alembic/versions/a1b2c3d4e5f7_add_execution_attempt_replay_outputs.py",
                "GET /api/analysis-runs/{run_id}/executions",
                "POST /api/analysis-runs/{run_id}/executions/compare",
                "POST /api/analysis-runs/{run_id}/replay",
                "GET /api/analysis-runs/{run_id}/executions/{attempt_id}/output",
            ],
            implementation_commit="42d3dcd",
            tests=[
                "test_execution_provenance.py",
                "test_close02_selectors_and_replay.py",
            ],
            producer="hetaira.execution-environment-manifest.v1",
            configuration=(
                "fresh immutable environment capture per attempt/resumption; dirty-tree content "
                "identity; dependency/numeric/thread/hardware/runtime provenance with explicit "
                "missing reasons; frozen per-method compatibility contracts; retained baseline "
                "and candidate outputs with checksum verification; bitwise replay reported "
                "separately from predeclared tolerance-based numerical equivalence; incompatible "
                "environments execute non-mutating replay under identical logical identity; "
                "legacy provenance remains explicitly unknown"
            ),
            dependencies=["RUN-01-B1"],
            tranche="B",
            implementation_chronology="B",
            disposition=PlanDisposition.ACTIVE,
            implementation_state=ImplementationState.IMPLEMENTED,
            method_role=MethodRole.PRODUCTION,
            evaluation_state=EvaluationState.UNEVALUATED,
            promotion_state=PromotionState.PROVISIONAL,
            contract_state=ContractState.CONTRACT_DEFINED,
        ),
        CapabilityRecord(
            id="OBS-01-B1",
            canonical_requirement_id="OBS-01",
            ledger_role="implementation",
            source_reference="algorithmic-nlp-continuation-plan.md#OBS-01",
            audit_ids=["AUD-27"],
            intended_behavior=(
                "Persist per-snapshot conversation observation windows and structured source "
                "completeness without converting unknown coverage into zero."
            ),
            implementation_evidence=[
                "observation.py",
                "importers/base.py",
                "e6f7a8b9c0d1",
                "POST /api/corpora/{corpus_id}/observation-profiles",
                "GET /api/source-completeness-profiles/{profile_id}",
            ],
            implementation_commit="3d9e9c7",
            tests=["test_observation.py", "test_opportunities.py", "test_knowledge_flow.py"],
            producer="hetaira.source-completeness.v3",
            configuration=(
                "snapshot conversation membership; ancestral source lineage; trust-gated "
                "documented export boundaries with conservative last-observed fallback; pinned "
                "coverage effects propagated to opportunity and knowledge-flow denominators; "
                "trust-gated complete membership-history intervals retain unresolved identities"
            ),
            dependencies=["RUN-03-B1"],
            tranche="B",
            implementation_chronology="B",
            disposition=PlanDisposition.ACTIVE,
            implementation_state=ImplementationState.IMPLEMENTED,
            method_role=MethodRole.PRODUCTION,
            evaluation_state=EvaluationState.UNEVALUATED,
            promotion_state=PromotionState.PROVISIONAL,
            contract_state=ContractState.CONTRACT_DEFINED,
        ),
        CapabilityRecord(
            id="OBS-02-B1",
            canonical_requirement_id="OBS-02",
            ledger_role="implementation",
            source_reference="algorithmic-nlp-continuation-plan.md#OBS-02",
            audit_ids=["AUD-07", "AUD-16", "AUD-28"],
            intended_behavior=(
                "Freeze event-time person-level opportunities with explicit eligibility policy, "
                "uncertainty, exclusions and observed-receiver mismatches."
            ),
            implementation_evidence=[
                "opportunities.py",
                "null_models.py receiver_event_population",
                "interaction_dynamics.py@0.2.0",
                "statistical_synthesis.py@0.2.0",
                "network_sequence.py receiver-choice families",
                "f7a8b9c0d1e2",
                "POST /api/corpora/{corpus_id}/opportunity-sets",
                "GET /api/opportunity-sets/{opportunity_set_id}/risk-sets",
            ],
            implementation_commit="a4a3204",
            tests=[
                "test_opportunities.py",
                "test_null_models.py",
                "test_interaction_dynamics.py",
                "test_statistical_synthesis.py",
                "test_network_sequence.py",
            ],
            producer="hetaira.opportunity-policy.v2",
            configuration=(
                "trustworthy pre-event membership when available with event-local coverage; "
                "strict prior participation fallback; equal timestamps excluded from causal "
                "history; optional frozen recent-activity sensitivity; receiver mismatches "
                "excluded from shared inferential event populations"
            ),
            dependencies=["OBS-01-B1", "RUN-02-B1"],
            tranche="B",
            implementation_chronology="B",
            disposition=PlanDisposition.ACTIVE,
            implementation_state=ImplementationState.IMPLEMENTED,
            method_role=MethodRole.PRODUCTION,
            evaluation_state=EvaluationState.UNEVALUATED,
            promotion_state=PromotionState.PROVISIONAL,
            contract_state=ContractState.CONTRACT_DEFINED,
        ),
        CapabilityRecord(
            id="OBS-03-B1",
            canonical_requirement_id="OBS-03",
            ledger_role="implementation",
            source_reference="algorithmic-nlp-completion-plan.md#OBS-03",
            audit_ids=["AUD-37", "AUD-08"],
            intended_behavior=(
                "Propagate source-revision, fitting-support, semantic-identity, review, "
                "outcome, goal, knowledge-flow and negative-control availability through every "
                "consumed dependency edge while distinguishing prospective eligibility from "
                "bounded retrospective scope."
            ),
            implementation_evidence=[
                "availability.py",
                "outcomes.py",
                "knowledge_flow.py",
                "negative_controls.py",
                "stance_trajectories.py",
                "OutcomeWorkbench.tsx",
                "KnowledgeFlowWorkbench.tsx",
            ],
            implementation_commit="94ce70c",
            tests=[
                "test_availability.py",
                "test_stance_trajectories.py",
                "test_close05_close06_consumption_availability.py",
                "OutcomeWorkbench.test.tsx",
                "KnowledgeFlowWorkbench.test.tsx",
            ],
            producer="hetaira.as-of-availability.v2",
            configuration=(
                "Separates event_time, source_evidence_available_at, fitting_support_interval, "
                "review_available_at and computed_at; rejects future or unknown required "
                "availability for prospective predictions; preserves late computation of "
                "genuinely historical evidence; discloses bounded retrospective scope and "
                "negative-control temporal reversal explicitly in API and workbench UI"
            ),
            dependencies=["RUN-01-B1", "OBS-01-B1"],
            tranche="B",
            implementation_chronology="B",
            disposition=PlanDisposition.ACTIVE,
            implementation_state=ImplementationState.IMPLEMENTED,
            method_role=MethodRole.PRODUCTION,
            evaluation_state=EvaluationState.UNEVALUATED,
            promotion_state=PromotionState.PROVISIONAL,
            contract_state=ContractState.CONTRACT_DEFINED,
        ),
        CapabilityRecord(
            id="FIX-03-C1",
            parent_id="NLP-08",
            canonical_requirement_id="FIX-03",
            ledger_role="implementation",
            source_reference="algorithmic-nlp-continuation-plan.md#FIX-03",
            audit_ids=["AUD-08", "AUD-09"],
            intended_behavior=(
                "Estimate response survival with Kaplan-Meier, Greenwood variance, pointwise "
                "95% log-log intervals, pinned ObservationWindow censoring, and frozen declared "
                "survival populations with explicit annotation dependencies."
            ),
            implementation_evidence=[
                "interaction_dynamics.py@0.11.0",
                "InteractionDynamicsWorkbench.tsx",
            ],
            implementation_commit="8293990",
            tests=["test_interaction_dynamics.py", "InteractionDynamicsWorkbench.test.tsx"],
            producer="interaction-dynamics@0.12.0",
            configuration=(
                "source-native explicit-reply endpoint; minutes; event-before-censor ties; "
                "explicit S=0/S=1 interval unavailability; explicit attained/unattained median "
                "status; content-addressed all-message/question populations; pinned proposal "
                "annotation run; typed unavailable direct-addressed or unresolved proposal "
                "populations; Greenwood/log-log primary intervals remain separate from a frozen "
                "within-conversation episode-cluster percentile-bootstrap sensitivity"
            ),
            dependencies=["OBS-01-B1", "OBS-02-B1", "RUN-03-B1"],
            tranche="C",
            implementation_chronology="C",
            disposition=PlanDisposition.ACTIVE,
            implementation_state=ImplementationState.IMPLEMENTED,
            method_role=MethodRole.BASELINE,
            evaluation_state=EvaluationState.REFERENCE_EVALUATED,
            promotion_state=PromotionState.PROVISIONAL,
            contract_state=ContractState.CONTRACT_DEFINED,
        ),
        CapabilityRecord(
            id="FIX-04-C1",
            parent_id="NLP-10",
            canonical_requirement_id="FIX-04",
            ledger_role="implementation",
            source_reference="algorithmic-nlp-continuation-plan.md#FIX-04",
            audit_ids=["AUD-08", "AUD-10"],
            intended_behavior=(
                "Estimate directional coordination from strict pre-event responder history, add "
                "matched pre-target non-response controls, and derive within-dyad uncertainty "
                "from frozen episode clusters."
            ),
            implementation_evidence=[
                "interaction_dynamics.py@0.11.0",
                "InteractionDynamicsWorkbench.tsx",
            ],
            implementation_commit="85f3a10",
            tests=["test_interaction_dynamics.py", "InteractionDynamicsWorkbench.test.tsx"],
            producer="interaction-dynamics@0.12.0",
            configuration=(
                "all strict-prior same-conversation responder history; minimum one prior message; "
                "nearest responder non-reply strictly before target; pinned dialogue-act match "
                "when available; typed unavailable topic control; frozen episode cluster "
                "bootstrap; legacy whole-snapshot accommodation retained as an explicitly "
                "retrospective artifact"
            ),
            dependencies=["RUN-02-B1"],
            tranche="C",
            implementation_chronology="C",
            disposition=PlanDisposition.ACTIVE,
            implementation_state=ImplementationState.IMPLEMENTED,
            method_role=MethodRole.BASELINE,
            evaluation_state=EvaluationState.UNEVALUATED,
            promotion_state=PromotionState.PROVISIONAL,
            contract_state=ContractState.CONTRACT_DEFINED,
        ),
        CapabilityRecord(
            id="STAT-01-C1",
            parent_id="NLP-18",
            canonical_requirement_id="STAT-01",
            ledger_role="implementation",
            source_reference="algorithmic-nlp-continuation-plan.md#STAT-01",
            audit_ids=["AUD-16", "AUD-22"],
            intended_behavior=(
                "Evaluate dyad-count and motif inference against receiver-label null worlds that "
                "reuse the measured frozen OpportunitySet and preserve declared receiver totals "
                "without illegal assignments."
            ),
            implementation_evidence=[
                "null_models.py",
                "statistical_synthesis.py@0.7.0",
                "network_sequence.py@0.10.0",
            ],
            implementation_commit="55250ce",
            tests=[
                "test_null_models.py",
                "test_statistical_synthesis.py",
                "test_network_sequence.py",
            ],
            producer="opportunity-receiver-label-permutation-v1",
            configuration=(
                "full-conversation observation block; uniform receiver-label permutation; "
                "whole-proposal rejection; exact oracle through 10000 distinct proposal worlds; "
                "finite-sample p-values use actual valid draws"
            ),
            dependencies=["OBS-02-B1"],
            tranche="C",
            implementation_chronology="C",
            disposition=PlanDisposition.ACTIVE,
            implementation_state=ImplementationState.IMPLEMENTED,
            method_role=MethodRole.BASELINE,
            evaluation_state=EvaluationState.REFERENCE_EVALUATED,
            promotion_state=PromotionState.PROVISIONAL,
            contract_state=ContractState.CONTRACT_DEFINED,
        ),
        CapabilityRecord(
            id="STAT-02-C1",
            parent_id="NLP-18",
            canonical_requirement_id="STAT-02",
            ledger_role="implementation",
            source_reference="algorithmic-nlp-continuation-plan.md#STAT-02",
            audit_ids=["AUD-14", "AUD-15", "AUD-21"],
            intended_behavior=(
                "Register outcome-independent hypothesis families before inference, retain the "
                "full planned universe including zero-count eligible tests, and apply declared "
                "multiplicity correction with frozen Monte Carlo resolution."
            ),
            implementation_evidence=[
                "hypothesis_families.py",
                "statistical_synthesis.py@0.7.0",
                "network_sequence.py@0.10.0",
                "experimental_dynamics.py@0.5.0",
                "semantic_state.py@0.11.0",
                "observatory.py@1.6.0",
                "StatisticalSynthesisWorkbench.tsx",
                "NetworkSequenceWorkbench.tsx",
                "ExperimentalDynamicsWorkbench.tsx",
                "SemanticStateWorkbench.tsx",
                "ObservatoryOverview.tsx",
                "SemanticThemeExplorer.tsx",
            ],
            implementation_commit="4777205",
            tests=[
                "test_hypothesis_families.py",
                "test_statistical_synthesis.py",
                "test_network_sequence.py",
                "test_experimental_dynamics.py",
                "test_semantic_state.py",
                "test_observatory.py",
                "StatisticalSynthesisWorkbench.test.tsx",
                "NetworkSequenceWorkbench.test.tsx",
                "ExperimentalDynamicsWorkbench.test.tsx",
                "SemanticStateWorkbench.test.tsx",
                "App.test.tsx",
            ],
            producer="hetaira.hypothesis-family.v1",
            configuration=(
                "opportunity-exposure dyads, fixed reciprocal/transitive motifs, all ordered "
                "participant TE pairs; sequence, semantic-term, semantic-theme, and change-point "
                "rankings carry explicit empty discovery-only inference families, including the "
                "overview activity/theme surfaces; guarded TE pairs remain planned unavailable "
                "members; Holm default; BH requires explicit dependence assessment; none requires "
                "justification and disables discovery/promotion flags; 0.005 target p-resolution "
                "is tightened by the family first-step threshold; 50000-draw cap returns "
                "unavailable"
            ),
            dependencies=["STAT-01-C1", "OBS-02-B1"],
            tranche="C",
            implementation_chronology="C",
            disposition=PlanDisposition.ACTIVE,
            implementation_state=ImplementationState.IMPLEMENTED,
            method_role=MethodRole.BASELINE,
            evaluation_state=EvaluationState.REFERENCE_EVALUATED,
            promotion_state=PromotionState.PROVISIONAL,
            contract_state=ContractState.CONTRACT_DEFINED,
        ),
        CapabilityRecord(
            id="STAT-03-C1",
            canonical_requirement_id="STAT-03",
            ledger_role="implementation",
            source_reference="algorithmic-nlp-continuation-plan.md#STAT-03",
            audit_ids=["AUD-10", "AUD-17", "AUD-18", "AUD-20", "AUD-22"],
            intended_behavior=(
                "Use precise estimator identities and expose computational guards, parameter "
                "counts, effective information, variation, identifiability and convergence while "
                "keeping scientific eligibility recovery-gated by LAB-01."
            ),
            implementation_evidence=[
                "fit_eligibility.py",
                "interaction_dynamics.py@0.10.0",
                "statistical_synthesis.py@0.7.0",
                "network_sequence.py@0.10.0",
                "semantic_state.py@0.11.0",
                "InteractionDynamicsWorkbench.tsx",
                "StatisticalSynthesisWorkbench.tsx",
                "NetworkSequenceWorkbench.tsx",
                "SemanticStateWorkbench.tsx",
            ],
            implementation_commit="701fa12",
            tests=[
                "test_interaction_dynamics.py",
                "test_fit_eligibility.py",
                "test_statistical_synthesis.py",
                "test_network_sequence.py",
                "test_semantic_state.py",
                "InteractionDynamicsWorkbench.test.tsx",
                "StatisticalSynthesisWorkbench.test.tsx",
                "NetworkSequenceWorkbench.test.tsx",
                "SemanticStateWorkbench.test.tsx",
            ],
            producer="hetaira.fit-eligibility.v2",
            configuration=(
                "legacy computational guards remain non-scientific; receiver-choice coefficients "
                "are relative choice odds; grouped logistic uses fixed-penalty group offsets; "
                "excitation is an exponential moment baseline; hard-EM state labels are "
                "diagnostic; failed variation or identifiability checks make scientific "
                "eligibility unavailable; successful structurally eligible fits remain "
                "diagnostic-only until LAB-01 recovery eligibility exists"
            ),
            dependencies=["OBS-02-B1"],
            tranche="C",
            implementation_chronology="C",
            disposition=PlanDisposition.ACTIVE,
            implementation_state=ImplementationState.IMPLEMENTED,
            method_role=MethodRole.BASELINE,
            evaluation_state=EvaluationState.UNEVALUATED,
            promotion_state=PromotionState.PROVISIONAL,
            contract_state=ContractState.CONTRACT_DEFINED,
        ),
        CapabilityRecord(
            id="OPS-01-D1",
            canonical_requirement_id="OPS-01",
            ledger_role="implementation",
            source_reference="algorithmic-nlp-continuation-plan.md#OPS-01",
            audit_ids=["AUD-03", "AUD-35"],
            intended_behavior=(
                "Bound every production analysis with an explicit execution class and resource "
                "preflight; use manifest-bound keyset checkpoints for streaming scans; preserve "
                "durable cancel/resume and completed-only artifact publication; and verify the "
                "STREAMING paths on a frozen million-message workload."
            ),
            implementation_evidence=[
                "analysis_resources.py",
                "tone/compute.py",
                "snapshot_scan.py",
                "linguistic_analysis.py",
                "conversation_graph.py",
                "AnalysisPreflight.tsx",
                "LinguisticWorkbench.tsx",
                "ConversationGraphWorkbench.tsx",
                "scripts/run_analysis_scale_gate.py",
                "docs/plans/algorithmic-nlp-continuation/benchmarks/"
                "ops-01-analysis-scale-1m-5dc6b99.json",
            ],
            implementation_commit="58283f1",
            tests=[
                "test_analysis_resources.py",
                "test_tone_compute.py",
                "test_snapshot_scan.py",
                "test_linguistic_analysis.py",
                "test_conversation_graph.py",
                "LinguisticWorkbench.test.tsx",
                "ConversationGraphWorkbench.test.tsx",
                "AnnotationWorkbench.test.tsx",
                "RecoveryLabWorkbench.test.tsx",
                "SemanticIdentityWorkbench.test.tsx",
            ],
            producer="hetaira.analysis-resource-preflight.v1",
            configuration=(
                "all production AnalysisRun constructors are registry-covered and preflighted; "
                "tone-foundation and tone artifact run types are STREAMING, on-demand, and "
                "PROVISIONAL, and start_tone_run plus build_tone_facts_incremental call "
                "require_allowed before work; Wave S1 workbenches deterministic-foundation, "
                "reasoning-graph, semantic-identity, outcome-events, stance-trajectories, and "
                "knowledge-flow plus Wave S2 interaction-dynamics and statistical-synthesis "
                "advertise MATRIX with the configured 100,000-message cap until out-of-core "
                "streaming and a 1M gate proof exist; linguistic-analysis, conversation-graph "
                "baseline, observatory-overview, and tone-* remain STREAMING; person-profile and "
                "psych-profile are registered as non-AnalysisRun SMALL-N RESEARCH profiles; "
                "STREAMING uses a 2,000-message "
                "maximum batch plus bounded history state and "
                "manifest-bound (conversation_id,resolved_timestamp,message_id) keyset cursors; "
                "SMALL-N RESEARCH refuses over-cap effective inputs without truncation; historical "
                "clean-commit 1M scale evidence passed for "
                "linguistic-features-ru@0.5.0 and conversation-graph-rules-ru@0.7.0 after forced "
                "cancellation/resume; current-version releasing scale evidence is tracked under "
                "CLOSE-08; engineering scalability evidence does not confer scientific validity"
            ),
            dependencies=["RUN-01-B1", "RUN-03-B1"],
            tranche="B",
            implementation_chronology="D",
            disposition=PlanDisposition.ACTIVE,
            implementation_state=ImplementationState.IMPLEMENTED,
            method_role=MethodRole.PRODUCTION,
            evaluation_state=EvaluationState.REFERENCE_EVALUATED,
            promotion_state=PromotionState.PROVISIONAL,
            contract_state=ContractState.CONTRACT_DEFINED,
        ),
        CapabilityRecord(
            id="OPS-02-D1",
            canonical_requirement_id="OPS-02",
            ledger_role="implementation",
            source_reference="algorithmic-nlp-continuation-plan.md#OPS-02",
            audit_ids=["AUD-36"],
            intended_behavior=(
                "Store newly produced dense features and large linguistic payloads in immutable "
                "content-addressed chunks with ordered revision row maps, explicit dtype/schema "
                "metadata, checksum verification, legacy JSON compatibility and retained snapshot "
                "membership lineage."
            ),
            implementation_evidence=[
                "payload_storage.py",
                "conversation_graph.py",
                "linguistic_analysis.py",
                "c0d1e2f3a4b5_add_immutable_payload_chunks.py",
                "c1d2e3f4a5b6_fix_payload_chunk_identity.py",
                "docs/plans/algorithmic-nlp-continuation/ops-02-immutable-feature-storage-gate.md",
            ],
            implementation_commit="8adec0a",
            tests=[
                "test_payload_storage.py",
                "test_conversation_graph.py",
                "test_linguistic_analysis.py",
                "test_feature_dependencies.py",
                "test_semantic_state.py",
            ],
            producer="hetaira.immutable-payload-chunk.v1",
            configuration=(
                "Parquet float32 dense chunks when the analytics extra is available; deterministic "
                "little-endian float32 fallback otherwise; canonical JSON+zlib structured chunks; "
                "SHA-256 object and revision-row-map verification; snapshot_revision_membership "
                "retention lineage; storage-versioned encoder producer identity; legacy JSON rows "
                "remain readable and unchanged; pgvector remains a deferred derived index"
            ),
            dependencies=["RUN-01-B1", "RUN-03-B1", "OPS-01-D1"],
            tranche="B",
            implementation_chronology="D",
            disposition=PlanDisposition.ACTIVE,
            implementation_state=ImplementationState.IMPLEMENTED,
            method_role=MethodRole.PRODUCTION,
            evaluation_state=EvaluationState.REFERENCE_EVALUATED,
            promotion_state=PromotionState.PROVISIONAL,
            contract_state=ContractState.CONTRACT_DEFINED,
        ),
        CapabilityRecord(
            id="NLP-01-FEATURES-D1",
            parent_id="NLP-01",
            canonical_requirement_id="NLP-01-FEATURES",
            ledger_role="implementation",
            source_reference="algorithmic-nlp-continuation-plan.md#NLP-01-FEATURES",
            audit_ids=["AUD-03"],
            intended_behavior=(
                "Persist deterministic reply-candidate feature evidence with explicit provenance, "
                "availability and strict-prior historical state while keeping lexical and encoder "
                "rankings independently inspectable."
            ),
            implementation_evidence=[
                "conversation_graph.py@0.8.0",
                "ConversationGraphWorkbench.tsx",
                "types.ts",
            ],
            implementation_commit="8dd5ec3",
            tests=[
                "test_conversation_graph.py",
                "ConversationGraphWorkbench.test.tsx",
            ],
            producer="hetaira.reply-candidate-features.v1",
            configuration=(
                "reply-candidate-features@0.2.0; strict-prior-reply-candidates@0.3.0; "
                "time/turn/speaker/mention/quote/entity/noun-phrase/question/dialogue-act/history/"
                "topic/second-person/lexical features; missing pinned dependencies are "
                "UNAVAILABLE; ranking_effect=none; bounded candidate universe persisted before "
                "ranking; lexical/E5 rankings inspect the same universe; development is the "
                "default frozen reference population; full-earlier reference search is strict-prior"
            ),
            dependencies=["FIX-01-A", "RUN-01-B1"],
            tranche="D",
            implementation_chronology="D",
            disposition=PlanDisposition.ACTIVE,
            implementation_state=ImplementationState.IMPLEMENTED,
            method_role=MethodRole.CHALLENGER,
            evaluation_state=EvaluationState.UNEVALUATED,
            promotion_state=PromotionState.PROVISIONAL,
            contract_state=ContractState.CONTRACT_DEFINED,
        ),
        CapabilityRecord(
            id="NLP-03-LANGUAGE-D1",
            parent_id="NLP-03",
            canonical_requirement_id="NLP-03-LANGUAGE",
            ledger_role="implementation",
            source_reference="algorithmic-nlp-continuation-plan.md#NLP-03-LANGUAGE",
            audit_ids=["AUD-06"],
            intended_behavior=(
                "Route mixed-language spans before morphology, preserve unsupported spans and "
                "pymorphy alternatives, and expose exact routing/ambiguity evidence without "
                "claiming validated language identification or full UD parsing."
            ),
            implementation_evidence=[
                "linguistic_analysis.py@0.6.0",
                "LinguisticWorkbench.tsx",
                "MethodTip.tsx",
            ],
            implementation_commit="ccd78cb",
            tests=[
                "test_linguistic_analysis.py",
                "LinguisticWorkbench.test.tsx",
            ],
            producer="hetaira.language-routing.v2",
            configuration=(
                "language-routing-heuristic@0.2.0; Russian/English/code/transliterated-Russian/"
                "name-product/mixed/uncertain spans; script evidence is heuristic-only; pymorphy3 "
                "runs only on Russian-routed spans; all morphology alternatives retain rank scores "
                "with non-probability semantics; every routed span/token carries explicit routing "
                "uncertainty; POS is OpenCorpora→UD-style baseline"
            ),
            dependencies=["RUN-01-B1"],
            tranche="D",
            implementation_chronology="D",
            disposition=PlanDisposition.ACTIVE,
            implementation_state=ImplementationState.IMPLEMENTED,
            method_role=MethodRole.BASELINE,
            evaluation_state=EvaluationState.UNEVALUATED,
            promotion_state=PromotionState.PROVISIONAL,
            contract_state=ContractState.CONTRACT_DEFINED,
        ),
        CapabilityRecord(
            id="SEM-01-D1",
            parent_id="NLP-11",
            canonical_requirement_id="SEM-01",
            ledger_role="implementation",
            source_reference="algorithmic-nlp-continuation-plan.md#SEM-01",
            audit_ids=["AUD-11", "AUD-12"],
            intended_behavior=(
                "Measure descriptive message-proxy semantic change only across adjacent calendar "
                "months within each conversation, preserving coverage uncertainty, representation "
                "identity and LAB-01-gated support eligibility."
            ),
            implementation_evidence=[
                "semantic_state.py@0.15.0",
                "recovery_lab.py@0.3.0 semantic_change_apd",
                "SemanticStateWorkbench.tsx",
                "MethodTip.tsx",
            ],
            implementation_commit="2981eab",
            tests=[
                "test_semantic_state.py",
                "test_feature_dependencies.py",
                "SemanticStateWorkbench.test.tsx",
            ],
            producer="adjacent-calendar-months@0.1.0",
            configuration=(
                "per-conversation adjacent calendar months; empty months retained with unknown "
                "coverage unless completeness is established; bounded exact APD over distinct "
                "message contexts; sentence embeddings remain contextual-message proxies; token "
                "occurrence change unavailable; independent left/right support checks and "
                "participant-composition diagnostics are explicit; optional LAB-01 support minima "
                "must come from a complete, passed held-out semantic-APD recovery manifest and "
                "are pinned by recovery report/contract hashes. Quarterly/rolling/occurrence-"
                "balanced sensitivity members stay predeclared under LAB-02 and can never replace "
                "an ineligible monthly baseline automatically."
            ),
            dependencies=["RUN-01-B1", "OBS-01-B1", "LAB-01-D1"],
            tranche="D",
            implementation_chronology="D",
            disposition=PlanDisposition.ACTIVE,
            implementation_state=ImplementationState.IMPLEMENTED,
            method_role=MethodRole.BASELINE,
            evaluation_state=EvaluationState.UNEVALUATED,
            promotion_state=PromotionState.PROVISIONAL,
            contract_state=ContractState.CONTRACT_DEFINED,
        ),
        CapabilityRecord(
            id="DOM-01-D1",
            parent_id="NLP-22",
            canonical_requirement_id="DOM-01",
            ledger_role="implementation",
            source_reference="algorithmic-nlp-continuation-plan.md#DOM-01",
            audit_ids=["AUD-29"],
            intended_behavior=(
                "Persist reversible exact, reviewed and provisional concept/proposition identity "
                "without rewriting source mentions; preserve semantic qualifiers and resolved "
                "deictic dates in exact keys, keep similarity non-transitive, and require "
                "reviewed semantic equivalence and atomic split/retraction for human grouping."
            ),
            implementation_evidence=[
                "semantic_identity.py@0.4.0",
                "SemanticIdentityWorkbench.tsx",
                "ConceptMention",
                "ConceptCluster",
                "PropositionCluster",
                "SemanticIdentityCandidate",
                "SemanticIdentityReview",
                "SemanticIdentityRelation",
                "POST /api/corpora/{corpus_id}/semantic-identity-runs",
                "POST /api/semantic-identity/candidates/{candidate_id}/reviews",
                "POST /api/semantic-identity/clusters/{cluster_id}/split",
            ],
            implementation_commit="0a4aa85",
            tests=[
                "test_semantic_identity.py",
                "test_domain_closure_regressions.py",
                "SemanticIdentityWorkbench.test.tsx",
            ],
            producer="semantic-identity@0.4.0",
            configuration=(
                "versioned exact proposition key preserves predicate arguments, resolved "
                "referents/context, attribution, negation, modality, resolved deictic time and "
                "numeric qualifiers; bounded proposition and concept candidate evidence remains "
                "uncalibrated; only exact identity or reviewed semantic equivalence forms "
                "accepted groups; competing candidate reviews surface CONTESTED_SUPPORT without "
                "automatic global split; validated atomic split/retraction appends immutable "
                "versions and preserves predecessor references; failed runs recover cleanly"
            ),
            dependencies=["NLP-22-BASE", "NLP-03-LANGUAGE-D1", "RUN-01-B1", "LAB-03-D1"],
            tranche="D",
            implementation_chronology="D",
            disposition=PlanDisposition.ACTIVE,
            implementation_state=ImplementationState.IMPLEMENTED,
            method_role=MethodRole.PRODUCTION,
            evaluation_state=EvaluationState.UNEVALUATED,
            promotion_state=PromotionState.PROVISIONAL,
            contract_state=ContractState.CONTRACT_DEFINED,
        ),
        CapabilityRecord(
            id="DOM-02-D1",
            parent_id="NLP-15",
            canonical_requirement_id="DOM-02",
            ledger_role="implementation",
            source_reference="algorithmic-nlp-continuation-plan.md#DOM-02",
            audit_ids=["AUD-29"],
            intended_behavior=(
                "Aggregate stance and epistemic observations by holder and exact proposition or "
                "accepted cluster version, preserve unresolved/disputed alternatives and observed "
                "gaps, and expose agreement primitives only for comparable target identity under "
                "an explicitly declared time-support specification."
            ),
            implementation_evidence=[
                "stance_trajectories.py@0.4.0",
                "StanceTrajectoryWorkbench.tsx",
                "AnalyticalArtifact:stance-trajectories",
                "POST /api/corpora/{corpus_id}/stance-trajectory-runs",
                "GET /api/corpora/{corpus_id}/stance-trajectories",
            ],
            implementation_commit="aeb63bd",
            tests=[
                "test_stance_trajectories.py",
                "test_domain_closure_regressions.py",
                "StanceTrajectoryWorkbench.test.tsx",
            ],
            producer="stance-trajectories@0.4.0",
            configuration=(
                "persisted semantic-identity and observation-state hashes; no implicit carry-"
                "forward; ABSTAIN/DISPUTED and weighted alternatives retained through the LAB-03 "
                "uncertainty contract; attributed/quoted views excluded from speaker position; "
                "authoritative unresolved/abstained endpoints cannot enter position agreement; "
                "observed unsigned positions remain visible without inventing a numeric sign; "
                "common target-version support validated before temporal diagnostics; event time, "
                "source evidence availability, semantic-identity availability and review "
                "availability remain distinct under an explicit retrospective scope; coalition "
                "and persuasion interpretation remain gated"
            ),
            dependencies=["DOM-01-D1", "OBS-03", "LAB-03-D1"],
            tranche="E",
            implementation_chronology="D",
            disposition=PlanDisposition.ACTIVE,
            implementation_state=ImplementationState.IMPLEMENTED,
            method_role=MethodRole.PRODUCTION,
            evaluation_state=EvaluationState.UNEVALUATED,
            promotion_state=PromotionState.PROVISIONAL,
            contract_state=ContractState.CONTRACT_DEFINED,
        ),
        CapabilityRecord(
            id="DOM-03-D1",
            parent_id="NLP-17",
            canonical_requirement_id="DOM-03",
            ledger_role="implementation",
            source_reference="algorithmic-nlp-continuation-plan.md#DOM-03",
            audit_ids=["AUD-31", "AUD-32"],
            intended_behavior=(
                "Persist source-linked questions, proposals, decisions, commitments and "
                "disagreements as append-only reviewed outcome histories with exact endpoints, "
                "event-time ordering, frozen consumption manifests and explicit episode-goal "
                "history, without treating replies, silence or discourse proposals as terminal "
                "outcomes."
            ),
            implementation_evidence=[
                "outcomes.py@0.2.0",
                "OutcomeWorkbench.tsx",
                "OutcomeObject",
                "OutcomeEvent",
                "EpisodeGoal",
                "POST /api/corpora/{corpus_id}/outcome-runs",
                "POST /api/corpora/{corpus_id}/outcome-objects",
                "POST /api/outcomes/{outcome_object_id}/events",
                "POST /api/episodes/{episode_id}/goals",
            ],
            implementation_commit="94ce70c",
            tests=[
                "test_outcomes.py",
                "test_domain_closure_regressions.py",
                "test_close05_close06_consumption_availability.py",
                "OutcomeWorkbench.test.tsx",
            ],
            producer="outcome-events@0.2.0",
            configuration=(
                "deterministic dialogue-act rules create provisional candidates only; human "
                "review and manual Decision authoring are first-class paths; missing reviewed "
                "evidence remains UNKNOWN; reversal and reopening append immutable events "
                "ordered by declared event-time policy; EpisodeGoal ADD/END validates against "
                "event-time boundary state; analytical summaries bind frozen consumption "
                "manifests and propagate availability/temporal scope"
            ),
            dependencies=["RUN-02-B1", "DOM-01-D1", "LAB-03-D1"],
            tranche="E",
            implementation_chronology="D",
            disposition=PlanDisposition.ACTIVE,
            implementation_state=ImplementationState.IMPLEMENTED,
            method_role=MethodRole.PRODUCTION,
            evaluation_state=EvaluationState.UNEVALUATED,
            promotion_state=PromotionState.PROVISIONAL,
            contract_state=ContractState.CONTRACT_DEFINED,
        ),
        CapabilityRecord(
            id="DOM-04-D1",
            parent_id="NLP-09",
            canonical_requirement_id="DOM-04",
            ledger_role="implementation",
            source_reference="algorithmic-nlp-continuation-plan.md#DOM-04",
            audit_ids=["AUD-28", "AUD-30"],
            intended_behavior=(
                "Persist independently evidenced introduction, exposure, acknowledgment, reuse, "
                "endorsement, transmission and decision-incorporation events against frozen "
                "concept/proposition identity; keep observed, likely, potential and unknown "
                "exposure distinct, preserve alternative sources, frozen consumption manifests "
                "and censoring, and report declared actor-concept uptake denominators without "
                "forcing a diffusion funnel."
            ),
            implementation_evidence=[
                "knowledge_flow.py@0.3.0",
                "KnowledgeFlowWorkbench.tsx",
                "KnowledgeEvent",
                "POST /api/corpora/{corpus_id}/knowledge-flow-runs",
                "GET /api/corpora/{corpus_id}/knowledge-flow",
                "POST /api/corpora/{corpus_id}/knowledge-events",
            ],
            implementation_commit="a268c2e",
            tests=[
                "test_knowledge_flow.py",
                "test_domain_closure_regressions.py",
                "test_close05_close06_consumption_availability.py",
                "KnowledgeFlowWorkbench.test.tsx",
            ],
            producer="knowledge-flow@0.3.0",
            configuration=(
                "exact/reviewed semantic identity, segmentation, snapshot-scoped native replies "
                "and frozen consumption manifests are pinned per run; OBS-02 risk sets are "
                "opportunity provenance only; event-unit deduplication prevents reviewing a "
                "reuse span from inflating repeat uptake; human-reviewed EXPOSED needs "
                "concept-specific evidence; transmission needs explicit source-recipient "
                "attribution; decision incorporation pins a DOM-03 reached/reversed decision and "
                "prior uptake span with explicit reversal disclosure"
            ),
            dependencies=[
                "RUN-02-B1",
                "OBS-02-B1",
                "DOM-01-D1",
                "DOM-03-D1",
                "LAB-03-D1",
            ],
            tranche="F",
            implementation_chronology="D",
            disposition=PlanDisposition.ACTIVE,
            implementation_state=ImplementationState.IMPLEMENTED,
            method_role=MethodRole.PRODUCTION,
            evaluation_state=EvaluationState.UNEVALUATED,
            promotion_state=PromotionState.PROVISIONAL,
            contract_state=ContractState.CONTRACT_DEFINED,
        ),
        CapabilityRecord(
            id="REF-01-D1",
            canonical_requirement_id="REF-01",
            ledger_role="evaluation",
            source_reference="algorithmic-nlp-continuation-plan.md#REF-01",
            audit_ids=["AUD-38", "AUD-39"],
            intended_behavior=(
                "Freeze representative test membership independently of acquisition scores and "
                "support deterministic signal-driven DEVELOPMENT or explicit CHALLENGE queues "
                "without exposing acquisition signals to blind annotators or admitting reserved "
                "test units."
            ),
            implementation_evidence=[
                "reference_acquisition.py",
                "ReferenceReliabilityPanel.tsx",
                "PopulationManifest selector_metadata",
                "POST /api/annotation-sets/{annotation_set_id}/acquisition-queues",
                "POST /api/annotation-sets/{annotation_set_id}/frozen-test-manifest",
                "GET /api/annotation-sets/{annotation_set_id}/acquisition-manifests",
                "GET /api/reference-acquisition-manifests/{manifest_id}/blind-queue/next",
            ],
            implementation_commit="27d6e45",
            tests=[
                "test_reference_acquisition.py",
                "test_annotation_workbench.py",
                "AnnotationWorkbench.test.tsx",
            ],
            producer="reference-acquisition@0.1.0",
            configuration=(
                "active acquisition accepts normalized lexical/encoder, discourse, NLI/argument, "
                "rarity and uncertainty signals with required producer provenance; candidate "
                "components are retained in a separate content-addressed signal object and ranked "
                "by mean available score with deterministic seeded SHA-256 ties. DEVELOPMENT and "
                "explicit CHALLENGE queues can use only train/development units; test membership "
                "is frozen as a signal-independent FROZEN_EVALUATION PopulationManifest."
            ),
            dependencies=["RUN-02-B1", "NLP-01-FEATURES-D1"],
            tranche="D",
            implementation_chronology="D",
            disposition=PlanDisposition.ACTIVE,
            implementation_state=ImplementationState.IMPLEMENTED,
            method_role=MethodRole.PRODUCTION,
            evaluation_state=EvaluationState.UNEVALUATED,
            promotion_state=PromotionState.PROVISIONAL,
            contract_state=ContractState.CONTRACT_DEFINED,
        ),
        CapabilityRecord(
            id="REF-01-D2",
            canonical_requirement_id="REF-01",
            ledger_role="evaluation",
            source_reference="algorithmic-nlp-continuation-plan.md#REF-01",
            audit_ids=["AUD-39"],
            intended_behavior=(
                "Reserve whole corpora as immutable domain holdouts with explicit "
                "technical/social, conversation-scale, platform and code-switch coverage; "
                "prevent any active-learning reuse of a held-out corpus; and constrain public "
                "discourse/disentanglement datasets to private-data-free sanity checks that "
                "cannot count as Russian promotion evidence."
            ),
            implementation_evidence=[
                "reference_validity.py",
                "reference_domain_holdout PopulationManifest selector",
                "POST /api/corpora/{corpus_id}/reference-domain-holdouts",
                "GET /api/reference-domain-holdouts/{manifest_id}",
                "POST /api/reference-benchmarks/sanity-check-contract",
            ],
            implementation_commit="c9b14e6",
            tests=["test_reference_validity.py", "test_reference_acquisition.py"],
            producer="reference-validity@0.1.0",
            configuration=(
                "domain holdouts reuse the complete snapshot_messages population hash, freeze one "
                "holdout snapshot per corpus, record technical/social/unknown domain coverage; "
                "dyadic/large_group/high_volume/unknown scale coverage; Telegram/WhatsApp/other/"
                "unknown platform coverage; and PRESENT/ABSENT/UNKNOWN Russian code-switch status. "
                "Corpus-level two-way guards reject active acquisition before or after "
                "reservation. Public discourse/disentanglement contracts are SANITY_CHECK_ONLY."
            ),
            dependencies=["RUN-02-B1", "REF-01-D1"],
            tranche="D",
            implementation_chronology="D",
            disposition=PlanDisposition.ACTIVE,
            implementation_state=ImplementationState.IMPLEMENTED,
            method_role=MethodRole.PRODUCTION,
            evaluation_state=EvaluationState.UNEVALUATED,
            promotion_state=PromotionState.PROVISIONAL,
            contract_state=ContractState.CONTRACT_DEFINED,
        ),
        CapabilityRecord(
            id="REF-02-D1",
            canonical_requirement_id="REF-02",
            ledger_role="guardrail",
            source_reference="algorithmic-nlp-continuation-plan.md#REF-02",
            audit_ids=["AUD-01", "AUD-39"],
            intended_behavior=(
                "Freeze the held-out task population, typed split identities, trained-human "
                "comparison, uncertainty procedure and operating policy before promotion "
                "evaluation; apply the preserved non-inferiority, task-floor and retrieval gates "
                "without turning a successful evaluation into automatic scientific promotion."
            ),
            implementation_evidence=[
                "ReferencePromotionManifest",
                "ReferencePromotionResult",
                "evaluation.py create_reference_promotion_manifest",
                "evaluation.py evaluate_reference_promotion_manifest",
                "POST /api/annotation-sets/{annotation_set_id}/evaluations/"
                "{analysis_run_id}/promotion-manifests",
                "POST /api/reference-promotion-manifests/{manifest_id}/evaluate",
            ],
            implementation_commit="17407b1",
            tests=[
                "test_reference_promotion.py",
                "test_evaluation_v2.py",
                "test_reference_reliability.py",
            ],
            producer="reference-promotion@0.1.0",
            configuration=(
                "Foundation dialogue-act classification uses the preserved 0.80 floor; "
                "proposition/span plus endpoint-aware stance, epistemic, grounding and argument "
                "tasks use 0.70. The trained-annotator comparator is recomputed from one persisted "
                "real A/B identity against FINAL on the exact held-out population. Synthesis "
                "additionally requires a frozen Russian retrieval population with at least 300 "
                "queries and recall@20 >= 0.90. ECE/Brier consume calibrated_confidence only. "
                "The result always remains PROVISIONAL: gate evaluation never activates promotion."
            ),
            dependencies=["REF-01-D1", "REF-04-D1", "LAB-03-D1"],
            tranche="D",
            implementation_chronology="D",
            disposition=PlanDisposition.ACTIVE,
            implementation_state=ImplementationState.IMPLEMENTED,
            method_role=MethodRole.PRODUCTION,
            evaluation_state=EvaluationState.UNEVALUATED,
            promotion_state=PromotionState.PROVISIONAL,
            contract_state=ContractState.CONTRACT_DEFINED,
        ),
        CapabilityRecord(
            id="REF-03-D1",
            canonical_requirement_id="REF-03",
            ledger_role="evaluation",
            source_reference="algorithmic-nlp-continuation-plan.md#REF-03",
            intended_behavior=(
                "Freeze blinded sentinel reannotation schedules before use, preserve original and "
                "repeated judgments immutably, enforce washout/cadence eligibility, and report "
                "within-annotator same-codebook stability separately from codebook/reviewer drift."
            ),
            implementation_evidence=[
                "ReferenceDriftProtocol",
                "ReferenceDriftAssignment",
                "ReferenceDriftCheck",
                "ReferenceReliabilityPanel.tsx",
                "AnnotationWorkbenchService.create_reference_drift_protocol",
                "AnnotationWorkbenchService.advance_reference_drift_protocol",
                "GET /api/annotation-sets/{annotation_set_id}/reference-drift-protocols",
                "GET /api/annotation-sets/{annotation_set_id}/blind-queue/next",
                "POST /api/reference-drift-protocols/{protocol_id}/advance",
                "POST /api/reference-drift-protocols/{protocol_id}/missed-checks",
                "GET /api/reference-drift-protocols/{protocol_id}/summary",
            ],
            implementation_commit="d1368df",
            tests=["test_reference_reliability.py", "AnnotationWorkbench.test.tsx"],
            producer="reference-drift@0.1.0",
            configuration=(
                "pilot-selected sentinel size, washout and cadence have no defaults; sentinel "
                "assignments are materialized per cadence cycle and only the current cycle is "
                "eligible for the ordinary blind judgment path; repeats reuse exact source "
                "revision/context; expired scheduled assignments are retained as immutable "
                "INCOMPLETE checks; held-out test units are excluded; repeats never count as "
                "another independent reviewer, extra gold or validation evidence"
            ),
            dependencies=["REF-01", "REF-02"],
            tranche="D",
            implementation_chronology="D",
            disposition=PlanDisposition.ACTIVE,
            implementation_state=ImplementationState.IMPLEMENTED,
            method_role=MethodRole.PRODUCTION,
            evaluation_state=EvaluationState.UNEVALUATED,
            promotion_state=PromotionState.PROVISIONAL,
            contract_state=ContractState.CONTRACT_DEFINED,
        ),
        CapabilityRecord(
            id="REF-04-D1",
            canonical_requirement_id="REF-04",
            ledger_role="evaluation",
            source_reference="algorithmic-nlp-continuation-plan.md#REF-04",
            intended_behavior=(
                "Require a typed split-independence manifest for every new task-specific reference "
                "and evaluation, connect overlapping grouping constraints before assignment, and "
                "withhold broad generalization when independent groups are insufficient."
            ),
            implementation_evidence=[
                "SplitUnitPolicy",
                "ReferenceReliabilityPanel.tsx",
                "AnnotationWorkbenchService.freeze_split_unit_policies",
                "AnnotationWorkbenchService.snapshot_inherited_split_unit_policies",
                "split_policies.validate_split_policy_integrity",
                "ReferenceAcquisitionService.create_active_learning_queue",
                "evaluation.py create_chronological_evaluation_manifest",
                "GET /api/annotation-sets/{annotation_set_id}/split-unit-policies",
                "POST /api/annotation-sets/{annotation_set_id}/split-unit-policies",
            ],
            implementation_commit="dffa998",
            tests=[
                "test_annotation_workbench.py",
                "test_reference_reliability.py",
                "test_reference_acquisition.py",
                "test_reference_validity.py",
                "test_reference_promotion.py",
                "AnnotationWorkbench.test.tsx",
            ],
            producer="split-unit-policy@0.1.0",
            configuration=(
                "task, generalization target, independence unit, grouping keys, connected groups, "
                "group-to-split assignment and source/identity versions are frozen before new "
                "acquisition or evaluation; direct blind reference creation defaults to typed "
                "policy and rejects legacy fallback; message/revision identity and overlapping "
                "task constraints cannot cross splits; the Foundation pilot retains its inherited "
                "adapter without changing historical membership"
            ),
            dependencies=["REF-01", "DOM-01-D1", "DOM-02-D1"],
            tranche="D",
            implementation_chronology="D",
            disposition=PlanDisposition.ACTIVE,
            implementation_state=ImplementationState.IMPLEMENTED,
            method_role=MethodRole.PRODUCTION,
            evaluation_state=EvaluationState.UNEVALUATED,
            promotion_state=PromotionState.PROVISIONAL,
            contract_state=ContractState.CONTRACT_DEFINED,
        ),
        CapabilityRecord(
            id="REF-05-D1",
            canonical_requirement_id="REF-05",
            ledger_role="evaluation",
            source_reference="algorithmic-nlp-continuation-plan.md#REF-05",
            intended_behavior=(
                "Freeze chronological primitive-evaluation slices, support rules, producer, "
                "codebook, operating policy and SplitUnitPolicy identities before errors are "
                "observed; retain under-supported slices and composition changes without treating "
                "retrospective drift as prospective proof."
            ),
            implementation_evidence=[
                "ChronologicalEvaluationManifest",
                "ChronologicalEvaluationResult",
                "ReferenceReliabilityPanel.tsx",
                "evaluation.py create_chronological_evaluation_manifest",
                "evaluation.py evaluate_chronological_manifest",
                "evaluation.py connected-group bootstrap uncertainty",
                "reference_validity.py reference_domain_holdout",
                "GET /api/annotation-sets/{annotation_set_id}/chronological-manifests",
                "POST /api/chronological-evaluation-manifests/{manifest_id}/evaluate",
            ],
            implementation_commit="dc599c9",
            tests=[
                "test_reference_reliability.py",
                "test_evaluation_v2.py",
                "AnnotationWorkbench.test.tsx",
            ],
            producer="chronological-evaluation@0.2.0",
            configuration=(
                "slice boundaries and minimum sample/endpoint/class support are caller-frozen with "
                "no calendar or support defaults; completed run configuration and prediction "
                "content are hashed before evaluation; fixed operating policy forbids later-slice "
                "model/threshold retuning; unsupported slices remain visible; reference/codebook "
                "drift and participant/terminology composition remain separate diagnostics and "
                "OBS-03 prospective validity is never inferred"
            ),
            dependencies=["REF-02", "REF-03-D1", "REF-04-D1", "OBS-03", "LAB-03-D1"],
            tranche="D",
            implementation_chronology="D",
            disposition=PlanDisposition.ACTIVE,
            implementation_state=ImplementationState.IMPLEMENTED,
            method_role=MethodRole.PRODUCTION,
            evaluation_state=EvaluationState.UNEVALUATED,
            promotion_state=PromotionState.PROVISIONAL,
            contract_state=ContractState.CONTRACT_DEFINED,
        ),
        CapabilityRecord(
            id="LAB-01-D1",
            canonical_requirement_id="LAB-01",
            ledger_role="implementation",
            source_reference="algorithmic-nlp-continuation-plan.md#LAB-01",
            audit_ids=["AUD-17", "AUD-20", "AUD-26"],
            intended_behavior=(
                "Persist versioned development and held-out simulation evidence for current "
                "statistical engines, freeze recovery rules only from development evidence, and "
                "evaluate each held-out scenario manifest once without auto-promoting fits."
            ),
            implementation_evidence=[
                "recovery_lab.py@0.3.0",
                "SimulationScenario",
                "SimulationRun",
                "RecoveryReport",
                "POST /api/corpora/{corpus_id}/recovery-lab/runs",
                "POST /api/corpora/{corpus_id}/recovery-lab/held-out-manifests",
            ],
            implementation_commit="ca4b571",
            tests=["test_recovery_lab.py"],
            producer="recovery-lab@0.3.0",
            configuration=(
                "production-kernel receiver choice, Kaplan-Meier/Greenwood, search-aware change "
                "points, one/two/three-state HMM diagnostics, opportunity-constrained receiver "
                "nulls and Leiden; frozen per-engine development grids; held-out seed values "
                "hidden behind a development-grid-bound manifest evaluated once; fitted Hawkes "
                "timing unavailable while only the excitation moment baseline exists"
            ),
            dependencies=["STAT-03-C1", "STAT-01-C1", "FIX-03-C1"],
            tranche="C",
            implementation_chronology="D",
            disposition=PlanDisposition.ACTIVE,
            implementation_state=ImplementationState.IMPLEMENTED,
            method_role=MethodRole.PRODUCTION,
            evaluation_state=EvaluationState.UNEVALUATED,
            promotion_state=PromotionState.PROVISIONAL,
            contract_state=ContractState.CONTRACT_DEFINED,
        ),
        CapabilityRecord(
            id="LAB-02-D1",
            canonical_requirement_id="LAB-02",
            ledger_role="implementation",
            source_reference="algorithmic-nlp-continuation-plan.md#LAB-02",
            audit_ids=["AUD-24", "AUD-25"],
            intended_behavior=(
                "Persist finite predeclared specification families as immutable content-addressed "
                "artifacts, pin complete run identities, preserve failed/unavailable denominators, "
                "freeze evaluation families without iterative redefinition, and treat negative-"
                "control failures as diagnostics against an interpretation rather than proof of "
                "its negation."
            ),
            implementation_evidence=[
                "specification_families.py",
                "SpecificationFamily",
                "SpecificationEvaluation",
                "GET /api/corpora/{corpus_id}/specification-families",
                "negative_controls.py negative-control@0.1.0",
                "POST /api/corpora/{corpus_id}/negative-controls",
                "GET /api/corpora/{corpus_id}/negative-controls",
                "semantic_state.py semantic-change-window-family@0.3.0",
                "semantic_state.py semantic-window-boundary-family@0.1.0",
                "RecoveryLabWorkbench.tsx",
            ],
            implementation_commit="94ce70c",
            tests=[
                "test_specification_families.py",
                "test_negative_controls.py",
                "test_close05_close06_consumption_availability.py",
                "test_semantic_state.py",
                "RecoveryLabWorkbench.test.tsx",
            ],
            producer="specification-family@0.2.0",
            configuration=(
                "DEVELOPMENT/CHALLENGE/FROZEN_EVALUATION roles; finite member budget; exact "
                "AnalysisRun configuration and consumption hashes; all-member evaluation "
                "denominators; no best-result field; future-to-past exposure, unrelated-concept "
                "uptake, dyad shuffle and pseudo-reply targets materialize immutable diagnostic "
                "runs with explicit temporal-reversal metadata; topic shuffle and time-reversed "
                "point-process controls remain unavailable until prerequisites exist"
            ),
            dependencies=["LAB-01-D1", "SEM-01-D1"],
            tranche="F",
            implementation_chronology="D",
            disposition=PlanDisposition.ACTIVE,
            implementation_state=ImplementationState.IMPLEMENTED,
            method_role=MethodRole.PRODUCTION,
            evaluation_state=EvaluationState.UNEVALUATED,
            promotion_state=PromotionState.PROVISIONAL,
            contract_state=ContractState.CONTRACT_DEFINED,
        ),
        CapabilityRecord(
            id="LAB-03-D1",
            canonical_requirement_id="LAB-03",
            ledger_role="implementation",
            source_reference="algorithmic-nlp-continuation-plan.md#LAB-03",
            audit_ids=["AUD-23"],
            intended_behavior=(
                "Carry source/review identity, validity state, score semantics, calibrated "
                "probabilities only when explicitly available, candidate alternatives, disputed "
                "or abstained endpoints and dependencies into downstream measurements; use "
                "alternative-specification sensitivity when calibrated joint sampling is absent."
            ),
            implementation_evidence=[
                "MeasurementUncertaintyInput",
                "measurement_uncertainty.py",
                "conversation_graph.py measurement_uncertainty",
                "interaction_dynamics.py measurement_sensitivity",
                "semantic_identity.py domain uncertainty contract",
                "stance_trajectories.py measurement_uncertainty",
                "outcomes.py domain uncertainty contract",
                "knowledge_flow.py domain uncertainty contract",
                "evaluation.py calibrated_confidence probability metrics",
            ],
            implementation_commit="b73034a",
            tests=[
                "test_measurement_uncertainty.py",
                "test_conversation_graph.py",
                "test_interaction_dynamics.py",
                "test_semantic_identity.py",
                "test_stance_trajectories.py",
                "test_outcomes.py",
                "test_knowledge_flow.py",
                "test_evaluation_v2.py",
            ],
            producer="measurement-uncertainty-input@0.2.0",
            configuration=(
                "raw cosine/rule/morphology/source certainty and human review are never Bernoulli "
                "probabilities; Brier/ECE consume calibrated_confidence only; Monte Carlo requires "
                "a calibrated joint/conditional legal-state contract with mutual-exclusion groups "
                "and explicit no-link state; semantic identity, stance, outcomes and knowledge "
                "events carry the same contract"
            ),
            dependencies=["LAB-02-D1", "OBS-02-B1", "STAT-03-C1"],
            tranche="F",
            implementation_chronology="D",
            disposition=PlanDisposition.ACTIVE,
            implementation_state=ImplementationState.IMPLEMENTED,
            method_role=MethodRole.PRODUCTION,
            evaluation_state=EvaluationState.UNEVALUATED,
            promotion_state=PromotionState.PROVISIONAL,
            contract_state=ContractState.CONTRACT_DEFINED,
        ),
        CapabilityRecord(
            id="LAB-04-D1",
            canonical_requirement_id="LAB-04",
            ledger_role="implementation",
            source_reference="algorithmic-nlp-continuation-plan.md#LAB-04",
            audit_ids=["AUD-13", "AUD-14", "AUD-17", "AUD-18"],
            intended_behavior=(
                "Measure within-method topic reliability, allow search-aware no-change outcomes, "
                "and compare one/two/three-state latent models with held-out, posterior, support "
                "and label-aligned stability diagnostics while withholding scientific state "
                "claims until the recovery contract is independently satisfied."
            ),
            implementation_evidence=[
                "semantic_state.py TopicReliabilityReport",
                "semantic_state.py change-point-inference@2",
                "semantic_state.py hetaira.latent-state-reliability.v1",
                "semantic_state.py LAB-01 held-out HMM production recovery binding",
                "recovery_lab.py change-point and HMM scenarios",
                "SemanticStateWorkbench.tsx",
            ],
            implementation_commit="77ad438",
            tests=[
                "test_semantic_state.py",
                "test_recovery_lab.py",
                "SemanticStateWorkbench.test.tsx",
            ],
            producer="semantic-state-dynamics@0.19.0",
            configuration=(
                "conversation-block topic bootstrap plus aligned seed/k/preprocessing sensitivity, "
                "explicit NMF/LDA disagreement and baseline-failure coverage; fixed two-month "
                "block search-aware maximum-SSE null with Holm family correction; one-state "
                "baseline and two/three-state hard-EM challengers with held-out likelihood, "
                "posterior probabilities, occupancy/transition support and aligned time-block "
                "bootstrap; bound held-out HMM RecoveryReport required for scientific eligibility"
            ),
            dependencies=["LAB-01-D1", "LAB-02-D1", "STAT-03-C1", "NLP-12", "NLP-13", "NLP-14"],
            tranche="C",
            implementation_chronology="D",
            disposition=PlanDisposition.ACTIVE,
            implementation_state=ImplementationState.IMPLEMENTED,
            method_role=MethodRole.PRODUCTION,
            evaluation_state=EvaluationState.UNEVALUATED,
            promotion_state=PromotionState.PROVISIONAL,
            contract_state=ContractState.CONTRACT_DEFINED,
        ),
        CapabilityRecord(
            id="LAB-05-D1",
            canonical_requirement_id="LAB-05",
            ledger_role="implementation",
            source_reference="algorithmic-nlp-continuation-plan.md#LAB-05",
            audit_ids=["AUD-10", "AUD-19", "AUD-20", "AUD-21"],
            intended_behavior=(
                "Track monthly interaction-community lineage without erasing split/merge evidence; "
                "freeze dialogue patterns on development episodes and test them on held-out "
                "structural episodes with explicit rule denominators; and evaluate receiver-choice "
                "goodness of fit conditionally on observed senders, times and opportunity sets "
                "without making timing-model claims."
            ),
            implementation_evidence=[
                "network_sequence.py community_lineage",
                "network_sequence.py dialogue-sequence-inference@2",
                "network_sequence.py receiver-choice-gof@2",
                "recovery_bindings.py production RecoveryReport binding",
                "null_models.py opportunity-uniform-receiver-choice-gof-v1",
                "recovery_lab.py community-planted-churn lineage recovery",
                "NetworkSequenceWorkbench.tsx",
            ],
            implementation_commit="99c3bc6",
            tests=[
                "test_network_sequence.py",
                "test_null_models.py",
                "test_recovery_lab.py",
                "NetworkSequenceWorkbench.test.tsx",
            ],
            producer="network-sequence-dynamics@0.14.0",
            configuration=(
                "adjacent-month Hungarian maximum-overlap alignment with full overlap matrices, "
                "explicit ambiguous/zero-overlap lineage, split/merge and membership-change "
                "events, VI/overlap diagnostics and planted-churn continuity checks; development-"
                "selected contiguous act patterns with held-out episode support, within-episode "
                "act-shuffle inference, Holm correction and development-fitted first-order Markov "
                "challenger; conditional uniform eligible-receiver GOF; outcome association and "
                "temporal GOF remain unavailable until declared evidence/model gates are met"
            ),
            dependencies=["RUN-02-B1", "OBS-02-B1", "STAT-02-C1", "LAB-01-D1"],
            tranche="C",
            implementation_chronology="D",
            disposition=PlanDisposition.ACTIVE,
            implementation_state=ImplementationState.IMPLEMENTED,
            method_role=MethodRole.PRODUCTION,
            evaluation_state=EvaluationState.UNEVALUATED,
            promotion_state=PromotionState.PROVISIONAL,
            contract_state=ContractState.CONTRACT_DEFINED,
        ),
        CapabilityRecord(
            id="TEST-01-F1",
            canonical_requirement_id="TEST-01",
            ledger_role="acceptance",
            source_reference="algorithmic-nlp-completion-plan.md#TEST-01",
            intended_behavior=(
                "Bind every tranche behavioral acceptance clause (RUN-01..04, OBS-01..03, "
                "FIX-01..04, STAT-01..03, LAB-01..05, DOM-01..04, REF-01..05, UI-01, REL-01) "
                "to executable regression suites and dual-database migration/E2E verification "
                "while enforcing fail-closed stop conditions."
            ),
            implementation_evidence=[
                "backend/tests/test_close02_selectors_and_replay.py",
                "backend/tests/test_domain_closure_regressions.py",
                "backend/tests/test_close05_close06_consumption_availability.py",
                "backend/tests/test_migration_reliability.py",
                "backend/tests/test_postgres_parity.py",
                "frontend/e2e/hetaira-pg18-e2e.mjs",
                "scripts/run_live_pg18_e2e.py",
            ],
            implementation_commit="42d3dcd",
            tests=[
                "test_capabilities.py",
                "test_close02_selectors_and_replay.py",
                "test_domain_closure_regressions.py",
                "test_close05_close06_consumption_availability.py",
                "test_migration_reliability.py",
                "test_postgres_parity.py",
                "test_reference_reliability.py",
                "CapabilitiesWorkbench.test.tsx",
                "AnnotationWorkbench.test.tsx",
                "OutcomeWorkbench.test.tsx",
                "KnowledgeFlowWorkbench.test.tsx",
            ],
            producer="hetaira.tranche-acceptance-matrix.v1",
            configuration=(
                "Cross-cutting executable acceptance mapping; stop/downgrade returns typed "
                "unavailable reasons without filling missing values with zero; passing software "
                "regressions never imply scientific validation or promotion"
            ),
            dependencies=[
                "RUN-01-B1",
                "RUN-04-B1",
                "OBS-03-B1",
                "DOM-04-D1",
                "UI-01-A",
                "REL-01-A",
            ],
            tranche="F",
            implementation_chronology="F",
            disposition=PlanDisposition.ACTIVE,
            implementation_state=ImplementationState.IMPLEMENTED,
            method_role=MethodRole.PRODUCTION,
            evaluation_state=EvaluationState.UNEVALUATED,
            promotion_state=PromotionState.PROVISIONAL,
            contract_state=ContractState.CONTRACT_DEFINED,
        ),
    ]

    deferred = _deferred_records()
    dimensions = (
        "implementation_state",
        "method_role",
        "evaluation_state",
        "promotion_state",
        "contract_state",
        "disposition",
    )
    counts = {
        dimension: {
            value: sum(str(getattr(record, dimension).value) == value for record in records)
            for value in sorted({str(getattr(record, dimension).value) for record in records})
        }
        for dimension in dimensions
    }
    current_records = [record for record in records if record.counts_as_current_obligation]
    historical_records = [record for record in records if not record.counts_as_current_obligation]
    represented_obligations = {record.canonical_requirement_id for record in current_records}
    implemented_obligations = {
        record.canonical_requirement_id
        for record in current_records
        if record.implementation_state == ImplementationState.IMPLEMENTED
    }
    mapped_audits = {audit for record in records for audit in record.audit_ids}
    areas_with_active_children = {
        record.parent_id for record in current_records if record.parent_id in SOURCE_AREA_IDS
    }
    denominators = CapabilityDenominators(
        source_area_breadth={
            "total_parent_areas": len(SOURCE_AREA_IDS),
            "areas_with_active_children": len(areas_with_active_children),
            "note": "Breadth count only; not a completion denominator.",
        },
        active_continuation_obligations={
            "total": len(CANONICAL_ACTIVE_CONTINUATION_IDS),
            "represented": len(represented_obligations & set(CANONICAL_ACTIVE_CONTINUATION_IDS)),
            "implemented": len(implemented_obligations & set(CANONICAL_ACTIVE_CONTINUATION_IDS)),
        },
        active_capability_children={
            "total": len(records),
            "current_obligation_children": len(current_records),
            "historical_stage_records": len(historical_records),
        },
        scientific_maturity={
            "total_current_children": len(current_records),
            "unevaluated": sum(
                record.evaluation_state == EvaluationState.UNEVALUATED
                for record in current_records
            ),
            "reference_evaluated": sum(
                record.evaluation_state == EvaluationState.REFERENCE_EVALUATED
                for record in current_records
            ),
            "validated": sum(
                record.evaluation_state == EvaluationState.VALIDATED for record in current_records
            ),
            "provisional": sum(
                record.promotion_state == PromotionState.PROVISIONAL for record in current_records
            ),
            "promoted": sum(
                record.promotion_state == PromotionState.PROMOTED for record in current_records
            ),
            "retired": sum(
                record.promotion_state == PromotionState.RETIRED for record in current_records
            ),
        },
        deferred_obligations={
            "total": len(deferred),
            "deferred_challengers": sum(
                record.ledger_role == "deferred_challenger" for record in deferred
            ),
            "deferred_guardrails": sum(
                record.ledger_role == "negative_control" for record in deferred
            ),
        },
        tranche_counts={
            tranche: sum(record.tranche == tranche for record in current_records)
            for tranche in APPROVED_TRANCHES
        },
        audit_coverage={
            "total_canonical_audits": len(CANONICAL_AUDIT_IDS),
            "mapped_audits": len(mapped_audits & set(CANONICAL_AUDIT_IDS)),
        },
    )
    return CapabilityInventory(
        parent_ids=list(SOURCE_AREA_IDS),
        children=records,
        deferred_children=deferred,
        counts=counts,
        denominators=denominators,
    )


def validate_capability_inventory(
    inventory: CapabilityInventory,
    *,
    verify_git_commits: bool = False,
    repo_root: Path | None = None,
) -> list[str]:
    """Validate canonical ledger coverage, audit bindings, dependencies, and lifecycle honesty."""
    errors: list[str] = []
    all_records = [*inventory.children, *inventory.deferred_children]
    seen_ids: set[str] = set()
    for record in all_records:
        if record.id in seen_ids:
            errors.append(f"duplicate capability record id: {record.id}")
        seen_ids.add(record.id)

    active_ids = {record.id for record in inventory.children}
    current_records = [
        record for record in inventory.children if record.counts_as_current_obligation
    ]
    current_ids = {record.id for record in current_records}

    # 1. Every canonical active continuation obligation must be mapped by a current child
    represented_active = {record.canonical_requirement_id for record in current_records}
    missing_active = sorted(set(CANONICAL_ACTIVE_CONTINUATION_IDS) - represented_active)
    if missing_active:
        errors.append("missing canonical active obligations: " + ", ".join(missing_active))
    unknown_active = sorted(represented_active - set(CANONICAL_ACTIVE_CONTINUATION_IDS))
    if unknown_active:
        errors.append("unrecognized active canonical obligations: " + ", ".join(unknown_active))

    # 2. Every canonical deferred obligation must be projected with deferral reason & unlock
    deferred_map = {
        record.canonical_requirement_id: record for record in inventory.deferred_children
    }
    missing_deferred = sorted(set(CANONICAL_DEFERRED_IDS) - set(deferred_map))
    if missing_deferred:
        errors.append("missing canonical deferred obligations: " + ", ".join(missing_deferred))
    for record in inventory.deferred_children:
        if record.disposition != PlanDisposition.DEFERRED:
            errors.append(f"deferred record {record.id} has non-deferred disposition")
        if record.implementation_state != ImplementationState.PLANNED:
            errors.append(f"deferred record {record.id} must remain PLANNED")
        if record.evaluation_state != EvaluationState.UNEVALUATED:
            errors.append(f"deferred record {record.id} must remain UNEVALUATED")
        if record.promotion_state != PromotionState.PROVISIONAL:
            errors.append(f"deferred record {record.id} must remain PROVISIONAL")
        if not (record.deferral_reason and record.deferral_reason.strip()):
            errors.append(f"deferred record {record.id} missing deferral_reason")
        if not (record.unlock_condition and record.unlock_condition.strip()):
            errors.append(f"deferred record {record.id} missing unlock_condition")

    # 3. Every canonical audit ID (AUD-01..AUD-40) must be mapped
    mapped_audits = {audit for record in inventory.children for audit in record.audit_ids}
    missing_audits = sorted(set(CANONICAL_AUDIT_IDS) - mapped_audits)
    if missing_audits:
        errors.append("missing canonical audit mappings: " + ", ".join(missing_audits))

    # 4. Dependency validation across combined canonical + runtime + parent + baseline namespace
    valid_namespace = (
        set(CANONICAL_ACTIVE_CONTINUATION_IDS)
        | set(CANONICAL_DEFERRED_IDS)
        | set(SOURCE_AREA_IDS)
        | set(INHERITED_BASELINE_IDS)
        | active_ids
        | {record.id for record in inventory.deferred_children}
    )
    for record in all_records:
        for dependency in record.dependencies:
            if dependency not in valid_namespace:
                errors.append(f"unresolved dependency {dependency} on {record.id}")

    # 5. Historical-stage non-double-counting, disposition, and tranche metadata checks
    for record in inventory.children:
        if record.tranche not in APPROVED_TRANCHES:
            errors.append(f"active record {record.id} has invalid tranche {record.tranche}")
        if record.counts_as_current_obligation:
            if record.disposition != PlanDisposition.ACTIVE:
                errors.append(
                    f"current obligation record {record.id} must have active disposition, "
                    f"got {record.disposition}"
                )
        else:
            if record.disposition != PlanDisposition.SUPERSEDED:
                errors.append(
                    f"historical stage record {record.id} must have superseded disposition"
                )
            if not record.superseded_by or record.superseded_by not in current_ids:
                errors.append(
                    f"historical stage record {record.id} must reference an active current "
                    "superseded_by child"
                )
        if record.evaluation_state == EvaluationState.VALIDATED:
            errors.append(
                f"unsupported VALIDATED lifecycle claim on {record.id} without independent "
                "promotion verification"
            )
        if record.promotion_state == PromotionState.PROMOTED:
            errors.append(
                f"unsupported PROMOTED lifecycle claim on {record.id} without independent "
                "promotion gate approval"
            )
        if record.implementation_state == ImplementationState.IMPLEMENTED:
            if not record.implementation_evidence:
                errors.append(f"implemented record {record.id} missing implementation_evidence")
            if not record.tests:
                errors.append(f"implemented record {record.id} missing tests")
            if not record.implementation_commit and not record.uncommitted_evidence_digest:
                errors.append(
                    f"implemented record {record.id} missing implementation_commit or "
                    "uncommitted_evidence_digest"
                )

    # 6. Exact counts and denominator consistency against actual records
    dimensions = (
        "implementation_state",
        "method_role",
        "evaluation_state",
        "promotion_state",
        "contract_state",
        "disposition",
    )
    expected_counts = {
        dimension: {
            value: sum(
                str(getattr(record, dimension).value) == value for record in inventory.children
            )
            for value in sorted(
                {str(getattr(record, dimension).value) for record in inventory.children}
            )
        }
        for dimension in dimensions
    }
    if inventory.counts != expected_counts:
        errors.append("inventory counts do not match actual children records")

    denom = inventory.denominators
    expected_areas = {
        record.parent_id for record in current_records if record.parent_id in SOURCE_AREA_IDS
    }
    if denom.source_area_breadth.get("total_parent_areas") != len(SOURCE_AREA_IDS) or (
        denom.source_area_breadth.get("areas_with_active_children") != len(expected_areas)
    ):
        errors.append("source_area_breadth denominator mismatch")

    expected_implemented_active = {
        record.canonical_requirement_id
        for record in current_records
        if record.implementation_state == ImplementationState.IMPLEMENTED
    }
    expected_active_obligations = {
        "total": len(CANONICAL_ACTIVE_CONTINUATION_IDS),
        "represented": len(represented_active & set(CANONICAL_ACTIVE_CONTINUATION_IDS)),
        "implemented": len(expected_implemented_active & set(CANONICAL_ACTIVE_CONTINUATION_IDS)),
    }
    if denom.active_continuation_obligations != expected_active_obligations:
        errors.append("active_continuation_obligations denominator mismatch")

    expected_active_children = {
        "total": len(inventory.children),
        "current_obligation_children": len(current_records),
        "historical_stage_records": len(inventory.children) - len(current_records),
    }
    if denom.active_capability_children != expected_active_children:
        errors.append("active_capability_children denominator mismatch")

    expected_maturity = {
        "total_current_children": len(current_records),
        "unevaluated": sum(
            record.evaluation_state == EvaluationState.UNEVALUATED for record in current_records
        ),
        "reference_evaluated": sum(
            record.evaluation_state == EvaluationState.REFERENCE_EVALUATED
            for record in current_records
        ),
        "validated": sum(
            record.evaluation_state == EvaluationState.VALIDATED for record in current_records
        ),
        "provisional": sum(
            record.promotion_state == PromotionState.PROVISIONAL for record in current_records
        ),
        "promoted": sum(
            record.promotion_state == PromotionState.PROMOTED for record in current_records
        ),
        "retired": sum(
            record.promotion_state == PromotionState.RETIRED for record in current_records
        ),
    }
    if denom.scientific_maturity != expected_maturity:
        errors.append("scientific_maturity denominator mismatch")

    expected_deferred = {
        "total": len(inventory.deferred_children),
        "deferred_challengers": sum(
            record.ledger_role == "deferred_challenger" for record in inventory.deferred_children
        ),
        "deferred_guardrails": sum(
            record.ledger_role == "negative_control" for record in inventory.deferred_children
        ),
    }
    if denom.deferred_obligations != expected_deferred:
        errors.append("deferred_obligations denominator mismatch")

    expected_tranches = {
        tranche: sum(record.tranche == tranche for record in current_records)
        for tranche in APPROVED_TRANCHES
    }
    if denom.tranche_counts != expected_tranches:
        errors.append("tranche_counts denominator mismatch")

    expected_audit = {
        "total_canonical_audits": len(CANONICAL_AUDIT_IDS),
        "mapped_audits": len(mapped_audits & set(CANONICAL_AUDIT_IDS)),
    }
    if denom.audit_coverage != expected_audit:
        errors.append("audit_coverage denominator mismatch")

    # 7. Optional live git commit verification (never fabricate a commit)
    if verify_git_commits:
        resolved_root = repo_root or Path(__file__).resolve().parents[3]
        for record in inventory.children:
            sha = record.implementation_commit
            if not sha:
                continue
            proc = subprocess.run(
                ["git", "-C", str(resolved_root), "cat-file", "-e", f"{sha}^{{commit}}"],
                capture_output=True,
                text=True,
                check=False,
            )
            if proc.returncode != 0:
                errors.append(f"invalid git implementation_commit {sha} on {record.id}")

    return errors


def capability_verification_summary(
    inventory: CapabilityInventory | None = None,
    *,
    verify_git_commits: bool = False,
    repo_root: Path | None = None,
) -> dict[str, Any]:
    """Generate a current verification summary from the canonical capability projection."""
    projected = inventory or capability_inventory()
    consistency_errors = validate_capability_inventory(
        projected,
        verify_git_commits=verify_git_commits,
        repo_root=repo_root,
    )
    return {
        "schema_version": "hetaira.capability-verification-summary.v1",
        "projection_version": projected.projection_version,
        "historical_verification_preserved": True,
        "consistency_status": "valid" if not consistency_errors else "invalid",
        "consistency_errors": consistency_errors,
        "denominators": projected.denominators.model_dump(),
        "lifecycle_counts_active_all": projected.counts,
        "note": (
            "Generated from the canonical capability projection. Software delivery and "
            "regression checks remain distinct from scientific validation and promotion."
        ),
    }

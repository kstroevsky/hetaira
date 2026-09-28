from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, Field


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
    source_reference: str
    audit_ids: list[str] = Field(default_factory=list)
    intended_behavior: str
    implementation_evidence: list[str] = Field(default_factory=list)
    implementation_commit: str | None = None
    tests: list[str] = Field(default_factory=list)
    producer: str
    configuration: str
    dependencies: list[str] = Field(default_factory=list)
    tranche: str
    disposition: PlanDisposition
    deferral_reason: str | None = None
    unlock_condition: str | None = None
    implementation_state: ImplementationState
    method_role: MethodRole
    evaluation_state: EvaluationState
    promotion_state: PromotionState
    contract_state: ContractState


class CapabilityInventory(BaseModel):
    schema_version: str = "hetaira.capability-inventory.v1"
    parent_ids: list[str]
    children: list[CapabilityRecord]
    counts: dict[str, dict[str, int]]


def capability_inventory() -> CapabilityInventory:
    records = [
        CapabilityRecord(
            id="GOV-01-A",
            source_reference="algorithmic-nlp-continuation-plan.md#GOV-01",
            audit_ids=["AUD-02", "AUD-18"],
            intended_behavior="Track lifecycle dimensions independently from plan disposition.",
            implementation_evidence=["capabilities.py", "GET /api/capabilities"],
            tests=["test_capabilities.py"],
            producer="hetaira.capability-inventory.v1",
            configuration="22 source-area parents; tranche-A child ledger",
            dependencies=[],
            tranche="A",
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
            source_reference="algorithmic-nlp-continuation-plan.md#FIX-01",
            audit_ids=["AUD-03"],
            intended_behavior="Typed native-reply semantics and exact discourse-cue evidence.",
            implementation_evidence=["conversation_graph.py"],
            tests=["test_conversation_graph.py"],
            producer="conversation-graph-rules-ru@0.8.0",
            configuration=(
                "native precedence; 40-candidate universe; 8 hours; 5 ranked outputs; rank-1 0.15"
            ),
            dependencies=["GOV-02"],
            tranche="A",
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
            source_reference="algorithmic-nlp-continuation-plan.md#FIX-02",
            audit_ids=["AUD-04", "AUD-05"],
            intended_behavior="Discourse-only and quoted cues abstain from argument edges.",
            implementation_evidence=["reasoning_graph.py"],
            tests=["test_reasoning_graph.py"],
            producer="argument-relation-rules@0.4.0",
            configuration=(
                "single proposition endpoints; unquoted cue must share lexical content with the "
                "target proposition, while standalone/deictic cues require a source-native reply"
            ),
            dependencies=["FIX-01-A"],
            tranche="A",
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
            source_reference="algorithmic-nlp-continuation-plan.md#FIX-03",
            audit_ids=["AUD-08", "AUD-09"],
            intended_behavior="Do not claim Greenwood intervals while interval fields are absent.",
            implementation_evidence=["interaction_dynamics.py"],
            tests=["test_interaction_dynamics.py"],
            producer="interaction-dynamics@0.3.0",
            configuration=(
                "point estimate only; conservative observation-boundary censoring; "
                "previously-observed responder opportunity estimand"
            ),
            dependencies=[],
            tranche="A",
            disposition=PlanDisposition.ACTIVE,
            implementation_state=ImplementationState.IMPLEMENTED,
            method_role=MethodRole.BASELINE,
            evaluation_state=EvaluationState.UNEVALUATED,
            promotion_state=PromotionState.PROVISIONAL,
            contract_state=ContractState.CONTRACT_DEFINED,
        ),
        CapabilityRecord(
            id="UI-01-A",
            source_reference="algorithmic-nlp-continuation-plan.md#UI-01",
            audit_ids=["AUD-40"],
            intended_behavior=(
                "Typed validity metadata with explicit legacy unassessed state, connected source "
                "evidence navigation and bounded rendering of large evidence collections."
            ),
            implementation_evidence=[
                "validity.py",
                "ArtifactDetails.tsx",
                "App.tsx evidence navigation",
                "SourceEvidenceButton.tsx",
                "CollectionPagination.tsx",
                "pagedCollection.ts",
                "api/types.ts epistemic source identity",
                "SemanticIdentityWorkbench.tsx",
                "StanceTrajectoryWorkbench.tsx",
                "OutcomeWorkbench.tsx",
                "KnowledgeFlowWorkbench.tsx",
                "RecoveryLabWorkbench.tsx",
            ],
            tests=[
                "test_validity.py",
                "ArtifactDetails.test.tsx",
                "CollectionPagination.test.tsx",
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
                "the complete immutable technical payload remains inspectable"
            ),
            dependencies=["GOV-01"],
            tranche="A",
            disposition=PlanDisposition.ACTIVE,
            implementation_state=ImplementationState.IMPLEMENTED,
            method_role=MethodRole.PRODUCTION,
            evaluation_state=EvaluationState.UNEVALUATED,
            promotion_state=PromotionState.PROVISIONAL,
            contract_state=ContractState.CONTRACT_DEFINED,
        ),
        CapabilityRecord(
            id="REL-01-A",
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
            ],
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
            disposition=PlanDisposition.ACTIVE,
            implementation_state=ImplementationState.IMPLEMENTED,
            method_role=MethodRole.PRODUCTION,
            evaluation_state=EvaluationState.UNEVALUATED,
            promotion_state=PromotionState.PROVISIONAL,
            contract_state=ContractState.CONTRACT_DEFINED,
        ),
        CapabilityRecord(
            id="RUN-01-B1",
            source_reference="algorithmic-nlp-continuation-plan.md#RUN-01",
            intended_behavior="Resolve immutable feature producers before artifact cache lookup.",
            implementation_evidence=[
                "feature_dependencies.py",
                "a31b7c9d2e40",
                "semantic_state.py@0.17.0",
                "semantic_identity.py@0.4.0",
                "SemanticStateWorkbench.tsx",
                "SemanticIdentityWorkbench.tsx",
            ],
            tests=[
                "test_feature_dependencies.py",
                "test_semantic_state.py",
                "SemanticStateWorkbench.test.tsx",
                "SemanticIdentityWorkbench.test.tsx",
            ],
            producer="hetaira.feature-set-manifest.v1",
            configuration=(
                "exact completed feature set or producer run; immutable producer/model/config, "
                "coverage/membership/fit-population identity; explicit TF-IDF specification; "
                "no embedding-to-TF-IDF fallback"
            ),
            dependencies=[],
            tranche="B",
            disposition=PlanDisposition.ACTIVE,
            implementation_state=ImplementationState.IMPLEMENTED,
            method_role=MethodRole.PRODUCTION,
            evaluation_state=EvaluationState.UNEVALUATED,
            promotion_state=PromotionState.PROVISIONAL,
            contract_state=ContractState.CONTRACT_DEFINED,
        ),
        CapabilityRecord(
            id="RUN-02-B1",
            source_reference="algorithmic-nlp-continuation-plan.md#RUN-02",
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
            disposition=PlanDisposition.ACTIVE,
            implementation_state=ImplementationState.IMPLEMENTED,
            method_role=MethodRole.BASELINE,
            evaluation_state=EvaluationState.UNEVALUATED,
            promotion_state=PromotionState.PROVISIONAL,
            contract_state=ContractState.CONTRACT_DEFINED,
        ),
        CapabilityRecord(
            id="RUN-03-B1",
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
            disposition=PlanDisposition.ACTIVE,
            implementation_state=ImplementationState.IMPLEMENTED,
            method_role=MethodRole.PRODUCTION,
            evaluation_state=EvaluationState.UNEVALUATED,
            promotion_state=PromotionState.PROVISIONAL,
            contract_state=ContractState.CONTRACT_DEFINED,
        ),
        CapabilityRecord(
            id="RUN-04-B1",
            source_reference="algorithmic-nlp-continuation-plan.md#RUN-04",
            intended_behavior=(
                "Attach immutable environment provenance to each analysis execution attempt "
                "without changing logical analysis identity."
            ),
            implementation_evidence=[
                "execution_provenance.py",
                "models.py",
                "alembic/versions/d5e6f7a8b9c0_add_execution_environment_provenance.py",
                "GET /api/analysis-runs/{run_id}/executions",
                "POST /api/analysis-runs/{run_id}/executions/compare",
            ],
            tests=["test_execution_provenance.py"],
            producer="hetaira.execution-environment-manifest.v1",
            configuration=(
                "fresh immutable environment capture per attempt/resumption; dirty-tree content "
                "identity; dependency/numeric/thread/hardware/runtime provenance with explicit "
                "missing reasons; frozen per-method compatibility contracts; bitwise replay "
                "reported separately from tolerance-based numerical equivalence; incompatible "
                "environments require a separate execution while logical identity stays fixed; "
                "legacy provenance remains explicitly unknown"
            ),
            dependencies=["RUN-01-B1"],
            tranche="B",
            disposition=PlanDisposition.ACTIVE,
            implementation_state=ImplementationState.IMPLEMENTED,
            method_role=MethodRole.PRODUCTION,
            evaluation_state=EvaluationState.UNEVALUATED,
            promotion_state=PromotionState.PROVISIONAL,
            contract_state=ContractState.CONTRACT_DEFINED,
        ),
        CapabilityRecord(
            id="OBS-01-B1",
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
            disposition=PlanDisposition.ACTIVE,
            implementation_state=ImplementationState.IMPLEMENTED,
            method_role=MethodRole.PRODUCTION,
            evaluation_state=EvaluationState.UNEVALUATED,
            promotion_state=PromotionState.PROVISIONAL,
            contract_state=ContractState.CONTRACT_DEFINED,
        ),
        CapabilityRecord(
            id="OBS-02-B1",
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
                "experimental_dynamics.py@0.3.0",
                "semantic_state.py@0.11.0",
                "observatory.py@1.6.0",
                "StatisticalSynthesisWorkbench.tsx",
                "NetworkSequenceWorkbench.tsx",
                "ExperimentalDynamicsWorkbench.tsx",
                "SemanticStateWorkbench.tsx",
                "ObservatoryOverview.tsx",
                "SemanticThemeExplorer.tsx",
            ],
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
            disposition=PlanDisposition.ACTIVE,
            implementation_state=ImplementationState.IMPLEMENTED,
            method_role=MethodRole.BASELINE,
            evaluation_state=EvaluationState.REFERENCE_EVALUATED,
            promotion_state=PromotionState.PROVISIONAL,
            contract_state=ContractState.CONTRACT_DEFINED,
        ),
        CapabilityRecord(
            id="STAT-03-C1",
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
                "diagnostic; "
                "failed variation or identifiability checks make scientific eligibility "
                "unavailable; successful structurally eligible fits remain diagnostic-only until "
                "LAB-01 recovery eligibility exists"
            ),
            dependencies=["OBS-02-B1"],
            tranche="C",
            disposition=PlanDisposition.ACTIVE,
            implementation_state=ImplementationState.IMPLEMENTED,
            method_role=MethodRole.BASELINE,
            evaluation_state=EvaluationState.UNEVALUATED,
            promotion_state=PromotionState.PROVISIONAL,
            contract_state=ContractState.CONTRACT_DEFINED,
        ),
        CapabilityRecord(
            id="OPS-01-D1",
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
            tests=[
                "test_analysis_resources.py",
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
                "STREAMING uses a 2,000-message maximum batch plus bounded history state and "
                "manifest-bound (conversation_id,resolved_timestamp,message_id) keyset cursors; "
                "SMALL-N RESEARCH refuses over-cap effective inputs without truncation; no active "
                "analysis advertises MATRIX; current clean-commit 1M scale evidence passed for "
                "linguistic-analysis and conversation-graph after forced cancellation/resume; "
                "engineering scalability evidence does not confer scientific validity"
            ),
            dependencies=["RUN-01-B1", "RUN-03-B1"],
            tranche="D",
            disposition=PlanDisposition.ACTIVE,
            implementation_state=ImplementationState.IMPLEMENTED,
            method_role=MethodRole.PRODUCTION,
            evaluation_state=EvaluationState.REFERENCE_EVALUATED,
            promotion_state=PromotionState.PROVISIONAL,
            contract_state=ContractState.CONTRACT_DEFINED,
        ),
        CapabilityRecord(
            id="OPS-02-D1",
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
            tranche="D",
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
            source_reference="algorithmic-nlp-continuation-plan.md#DOM-01",
            audit_ids=["AUD-29"],
            intended_behavior=(
                "Persist reversible exact, reviewed and provisional concept/proposition identity "
                "without rewriting source mentions; preserve semantic qualifiers in exact keys, "
                "keep similarity non-transitive, and require reviewed semantic equivalence before "
                "human grouping can union identity."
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
            ],
            tests=["test_semantic_identity.py"],
            producer="semantic-identity@0.4.0",
            configuration=(
                "versioned exact proposition key preserves predicate arguments, resolved "
                "referents/context, attribution, negation, modality, time and numeric qualifiers; "
                "bounded proposition and concept candidate evidence remains uncalibrated, with "
                "lexical/lemma/resolved-entity and pinned-encoder signals and SRL explicitly "
                "unavailable for concept mentions; only exact identity or reviewed semantic "
                "equivalence forms accepted groups; proposition and concept merge/split history "
                "appends immutable versions and preserves predecessor references; source/fit "
                "support and later review availability are exposed separately from event/"
                "computation time; proposition and concept source provenance plus bounded "
                "candidate alternatives remain inspectable in the chronological browser; "
                "independent endpoint/pair and cluster validation remains required"
            ),
            dependencies=["NLP-22-BASE", "NLP-03-LANGUAGE-D1", "RUN-01-B1", "LAB-03-D1"],
            tranche="D",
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
            tests=["test_stance_trajectories.py"],
            producer="stance-trajectories@0.4.0",
            configuration=(
                "persisted semantic-identity and observation-state hashes; no implicit carry-"
                "forward; ABSTAIN/DISPUTED and weighted alternatives retained through the LAB-03 "
                "uncertainty contract; attributed/quoted views excluded from speaker position; "
                "authoritative unresolved/abstained endpoints cannot enter position agreement; "
                "observed unsigned positions remain visible without inventing a numeric sign; "
                "event time, source evidence availability, semantic-identity availability and "
                "review availability remain distinct under an explicit retrospective scope; "
                "trajectory endpoints expose uncertainty summaries and shared-target candidates "
                "remain inspectable even when agreement is unavailable until an explicit maximum "
                "observation gap is supplied; coalition and persuasion interpretation remain gated"
            ),
            dependencies=["DOM-01-D1", "OBS-03", "LAB-03-D1"],
            tranche="D",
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
            source_reference="algorithmic-nlp-continuation-plan.md#DOM-03",
            audit_ids=["AUD-31", "AUD-32"],
            intended_behavior=(
                "Persist source-linked questions, proposals, decisions, commitments and "
                "disagreements as append-only reviewed outcome histories with exact endpoints, "
                "frozen segmentation/identity dependencies and explicit episode-goal history, "
                "without treating replies, silence or discourse proposals as terminal outcomes."
            ),
            implementation_evidence=[
                "outcomes.py@0.2.0",
                "OutcomeWorkbench.tsx",
                "OutcomeObject",
                "OutcomeEvent",
                "EpisodeGoal",
                "POST /api/corpora/{corpus_id}/outcome-runs",
                "POST /api/outcomes/{outcome_object_id}/events",
                "POST /api/episodes/{episode_id}/goals",
            ],
            tests=["test_outcomes.py"],
            producer="outcome-events@0.2.0",
            configuration=(
                "deterministic dialogue-act rules create provisional candidates only; human "
                "review is the first accepted-state path; missing reviewed evidence remains "
                "UNKNOWN; reversal and reopening append immutable events; question spans and "
                "proposition/semantic-identity versions are pinned and cross-run proposition "
                "endpoints are rejected; reviewed transitions require pinned source-revision or "
                "explicit evidence; multiple human-declared or "
                "provisionally inferred episode goals are replayed independently"
            ),
            dependencies=["RUN-02-B1", "DOM-01-D1", "LAB-03-D1"],
            tranche="D",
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
            source_reference="algorithmic-nlp-continuation-plan.md#DOM-04",
            audit_ids=["AUD-28", "AUD-30"],
            intended_behavior=(
                "Persist independently evidenced introduction, exposure, acknowledgment, reuse, "
                "endorsement, transmission and decision-incorporation events against frozen "
                "concept/proposition identity; keep observed, likely, potential and unknown "
                "exposure distinct, preserve alternative sources and censoring, and report "
                "declared actor-concept uptake denominators without forcing a diffusion funnel."
            ),
            implementation_evidence=[
                "knowledge_flow.py@0.3.0",
                "KnowledgeEvent",
                "POST /api/corpora/{corpus_id}/knowledge-flow-runs",
                "GET /api/corpora/{corpus_id}/knowledge-flow",
                "POST /api/corpora/{corpus_id}/knowledge-events",
            ],
            tests=["test_knowledge_flow.py"],
            producer="knowledge-flow@0.3.0",
            configuration=(
                "exact/reviewed semantic identity and segmentation are pinned per run; OBS-02 "
                "risk sets are opportunity provenance only; source-native replies remain message-"
                "interaction evidence with UNKNOWN concept-read status; deterministic discovery "
                "creates provisional INTRODUCED/REUSED records only; human-reviewed EXPOSED needs "
                "concept-specific evidence; transmission needs explicit source-recipient "
                "attribution; decision incorporation pins a DOM-03 reached decision and a prior "
                "matching prior uptake span; descriptive uptake rates use pinned observation "
                "windows, exclude prior-uptake/introducing actors and post-censor reuse, and split "
                "observed/proxy/unknown denominators plus first/repeat uptake; one deterministic "
                "first-observed introduction anchors each identity population while additional "
                "human introduction judgments remain visible without duplicating denominators"
            ),
            dependencies=[
                "RUN-02-B1",
                "OBS-02-B1",
                "DOM-01-D1",
                "DOM-03-D1",
                "LAB-03-D1",
            ],
            tranche="D",
            disposition=PlanDisposition.ACTIVE,
            implementation_state=ImplementationState.IMPLEMENTED,
            method_role=MethodRole.PRODUCTION,
            evaluation_state=EvaluationState.UNEVALUATED,
            promotion_state=PromotionState.PROVISIONAL,
            contract_state=ContractState.CONTRACT_DEFINED,
        ),
        CapabilityRecord(
            id="REF-01-D1",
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
                "PopulationManifest selector_metadata",
                "POST /api/annotation-sets/{annotation_set_id}/acquisition-queues",
                "POST /api/annotation-sets/{annotation_set_id}/frozen-test-manifest",
                "GET /api/reference-acquisition-manifests/{manifest_id}/blind-queue/next",
            ],
            tests=["test_reference_acquisition.py", "test_annotation_workbench.py"],
            producer="reference-acquisition@0.1.0",
            configuration=(
                "active acquisition accepts normalized lexical/encoder, discourse, NLI/argument, "
                "rarity and uncertainty signals with required producer provenance; candidate "
                "components are retained in a separate content-addressed signal object and ranked "
                "by mean available score with deterministic seeded SHA-256 ties. DEVELOPMENT and "
                "explicit CHALLENGE queues can use only train/development units; test membership "
                "is frozen as a signal-independent FROZEN_EVALUATION PopulationManifest. Domain "
                "holdout coverage and public benchmark sanity-check registration remain separate "
                "REF-01 children."
            ),
            dependencies=["RUN-02-B1", "NLP-01-FEATURES-D1"],
            tranche="D",
            disposition=PlanDisposition.ACTIVE,
            implementation_state=ImplementationState.IMPLEMENTED,
            method_role=MethodRole.PRODUCTION,
            evaluation_state=EvaluationState.UNEVALUATED,
            promotion_state=PromotionState.PROVISIONAL,
            contract_state=ContractState.CONTRACT_DEFINED,
        ),
        CapabilityRecord(
            id="REF-01-D2",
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
            tests=["test_reference_validity.py", "test_reference_acquisition.py"],
            producer="reference-validity@0.1.0",
            configuration=(
                "domain holdouts reuse the complete snapshot_messages population hash, freeze one "
                "holdout snapshot per corpus, record technical/social/unknown domain coverage; "
                "dyadic/large_group/high_volume/unknown scale coverage; Telegram/WhatsApp/other/"
                "unknown platform coverage; and PRESENT/ABSENT/UNKNOWN Russian code-switch status. "
                "Corpus-level two-way guards reject active acquisition before or after "
                "reservation. Independent external status is only a declaration: cross-corpus "
                "evaluation remains unrun and promotion evidence unestablished. Public "
                "discourse/disentanglement contracts are SANITY_CHECK_ONLY and reject any private "
                "corpus content."
            ),
            dependencies=["RUN-02-B1", "REF-01-D1"],
            tranche="D",
            disposition=PlanDisposition.ACTIVE,
            implementation_state=ImplementationState.IMPLEMENTED,
            method_role=MethodRole.PRODUCTION,
            evaluation_state=EvaluationState.UNEVALUATED,
            promotion_state=PromotionState.PROVISIONAL,
            contract_state=ContractState.CONTRACT_DEFINED,
        ),
        CapabilityRecord(
            id="REF-02-D1",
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
                "real A/B identity against FINAL on the exact held-out population; independent "
                "reference evidence follows the frozen Foundation protocol: distinct A/FINAL "
                "humans for every held-out unit/task and distinct A/B/FINAL humans only for the "
                "frozen double-annotation cohort. The task-macro-F1 point estimate must be within "
                "0.05 of that comparator and every task must meet its floor. The uncertainty "
                "procedure is frozen on development data but remains explicitly unexecuted by this "
                "gate. Synthesis additionally requires a frozen Russian retrieval "
                "population with at least 300 queries and recall@20 >= 0.90. ECE/Brier consume "
                "calibrated_confidence only. Probabilistic promotion fails closed while per-unit "
                "accepted/abstained decisions and risk-coverage curves remain unavailable. The "
                "result always remains PROVISIONAL: gate evaluation never activates promotion."
            ),
            dependencies=["REF-01-D1", "REF-04-D1", "LAB-03-D1"],
            tranche="D",
            disposition=PlanDisposition.ACTIVE,
            implementation_state=ImplementationState.IMPLEMENTED,
            method_role=MethodRole.PRODUCTION,
            evaluation_state=EvaluationState.UNEVALUATED,
            promotion_state=PromotionState.PROVISIONAL,
            contract_state=ContractState.CONTRACT_DEFINED,
        ),
        CapabilityRecord(
            id="REF-03-D1",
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
                "AnnotationWorkbenchService.create_reference_drift_protocol",
                "AnnotationWorkbenchService.advance_reference_drift_protocol",
                "GET /api/annotation-sets/{annotation_set_id}/blind-queue/next",
                "POST /api/reference-drift-protocols/{protocol_id}/advance",
                "POST /api/reference-drift-protocols/{protocol_id}/missed-checks",
                "GET /api/reference-drift-protocols/{protocol_id}/summary",
            ],
            tests=["test_reference_reliability.py"],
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
            disposition=PlanDisposition.ACTIVE,
            implementation_state=ImplementationState.IMPLEMENTED,
            method_role=MethodRole.PRODUCTION,
            evaluation_state=EvaluationState.UNEVALUATED,
            promotion_state=PromotionState.PROVISIONAL,
            contract_state=ContractState.CONTRACT_DEFINED,
        ),
        CapabilityRecord(
            id="REF-04-D1",
            source_reference="algorithmic-nlp-continuation-plan.md#REF-04",
            intended_behavior=(
                "Require a typed split-independence manifest for every new task-specific reference "
                "and evaluation, connect overlapping grouping constraints before assignment, and "
                "withhold broad generalization when independent groups are insufficient."
            ),
            implementation_evidence=[
                "SplitUnitPolicy",
                "AnnotationWorkbenchService.freeze_split_unit_policies",
                "AnnotationWorkbenchService.snapshot_inherited_split_unit_policies",
                "split_policies.validate_split_policy_integrity",
                "ReferenceAcquisitionService.create_active_learning_queue",
                "evaluation.py create_chronological_evaluation_manifest",
                "POST /api/annotation-sets/{annotation_set_id}/split-unit-policies",
            ],
            tests=[
                "test_annotation_workbench.py",
                "test_reference_reliability.py",
                "test_reference_acquisition.py",
                "test_reference_validity.py",
                "test_reference_promotion.py",
            ],
            producer="split-unit-policy@0.1.0",
            configuration=(
                "task, generalization target, independence unit, grouping keys, connected groups, "
                "group-to-split assignment and source/identity versions are frozen before new "
                "acquisition or evaluation; direct blind reference creation defaults to typed "
                "policy and rejects legacy fallback; source-native group identities are verified, "
                "task-aware conversation/stance/participant/forecasting semantics are enforced, "
                "and acquisition/evaluation revalidate frozen unit membership and policy lineage; "
                "message/revision identity and overlapping task constraints cannot cross splits; "
                "the Foundation pilot retains its inherited adapter without changing historical "
                "membership"
            ),
            dependencies=["REF-01", "DOM-01-D1", "DOM-02-D1"],
            tranche="D",
            disposition=PlanDisposition.ACTIVE,
            implementation_state=ImplementationState.IMPLEMENTED,
            method_role=MethodRole.PRODUCTION,
            evaluation_state=EvaluationState.UNEVALUATED,
            promotion_state=PromotionState.PROVISIONAL,
            contract_state=ContractState.CONTRACT_DEFINED,
        ),
        CapabilityRecord(
            id="REF-05-D1",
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
                "evaluation.py create_chronological_evaluation_manifest",
                "evaluation.py evaluate_chronological_manifest",
                "evaluation.py connected-group bootstrap uncertainty",
                "reference_validity.py reference_domain_holdout",
                "POST /api/chronological-evaluation-manifests/{manifest_id}/evaluate",
            ],
            tests=["test_reference_reliability.py", "test_evaluation_v2.py"],
            producer="chronological-evaluation@0.2.0",
            configuration=(
                "slice boundaries and minimum sample/endpoint/class support are caller-frozen with "
                "no calendar or support defaults; completed run configuration and prediction "
                "content are hashed before evaluation; fixed operating policy forbids later-slice "
                "model/threshold retuning; a predeclared frozen-connected-group bootstrap reports "
                "classification uncertainty without assuming message independence; exact "
                "whole-corpus holdout binding is optional and preserves its declared independence "
                "status; unsupported slices remain visible; calibrated-confidence metrics are "
                "reported only when present; unavailable prediction coverage stays explicit; "
                "reference/codebook drift and participant/terminology composition remain separate "
                "diagnostics and OBS-03 prospective validity is never inferred"
            ),
            dependencies=["REF-02", "REF-03-D1", "REF-04-D1", "OBS-03", "LAB-03-D1"],
            tranche="D",
            disposition=PlanDisposition.ACTIVE,
            implementation_state=ImplementationState.IMPLEMENTED,
            method_role=MethodRole.PRODUCTION,
            evaluation_state=EvaluationState.UNEVALUATED,
            promotion_state=PromotionState.PROVISIONAL,
            contract_state=ContractState.CONTRACT_DEFINED,
        ),
        CapabilityRecord(
            id="LAB-01-D1",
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
            tests=["test_recovery_lab.py"],
            producer="recovery-lab@0.3.0",
            configuration=(
                "production-kernel receiver choice, Kaplan-Meier/Greenwood, search-aware change "
                "points, one/two/three-state HMM diagnostics, opportunity-constrained receiver "
                "nulls and Leiden; frozen per-engine development grids with explicit complete/"
                "partial coverage and signed bias/error/coverage/power/convergence diagnostics; "
                "held-out seed values hidden behind a development-grid-bound manifest that is "
                "evaluated as one unit; explicit reviewer-supplied recovery tolerances and sample "
                "eligibility rules; semantic message-proxy APD recovery includes stationary, "
                "shifted and sparse-support scenarios for SEM-01 eligibility policy selection; "
                "runtime computational cost reported outside semantic content identity; fitted "
                "Hawkes timing unavailable while only the excitation moment baseline exists"
            ),
            dependencies=["STAT-03-C1", "STAT-01-C1", "FIX-03-C1"],
            tranche="D",
            disposition=PlanDisposition.ACTIVE,
            implementation_state=ImplementationState.IMPLEMENTED,
            method_role=MethodRole.PRODUCTION,
            evaluation_state=EvaluationState.UNEVALUATED,
            promotion_state=PromotionState.PROVISIONAL,
            contract_state=ContractState.CONTRACT_DEFINED,
        ),
        CapabilityRecord(
            id="LAB-02-D1",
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
            tests=[
                "test_specification_families.py",
                "test_negative_controls.py",
                "test_semantic_state.py",
                "RecoveryLabWorkbench.test.tsx",
            ],
            producer="specification-family@0.2.0",
            configuration=(
                "DEVELOPMENT/CHALLENGE/FROZEN_EVALUATION roles; finite member budget; exact "
                "AnalysisRun configuration hashes; all-member evaluation denominators; effect "
                "range/sign consistency only within declared effect groups and compatible scales; "
                "correlated specs are never independent replications; no best-result field; bound "
                "negative-control runs must declare the matching control, explicit null, same "
                "population source hash and legal shuffle blocks where required. SEM-01 registers "
                "adjacent-month, calendar-quarter and explicitly predeclared rolling/occurrence-"
                "balanced members under one frozen boundary-family identity; unavailable optional "
                "members remain explicit and never become automatic fallbacks. "
                "negative-control@0.1.0 materializes immutable control runs on a verified complete "
                "snapshot population: future-to-past exposure is executable for both knowledge "
                "uptake and target-aware stance, unrelated-concept uptake requires explicitly "
                "predeclared identity pairs, dyad shuffle binds the production legal "
                "receiver-label null, and pseudo-reply targets bind the production event-time "
                "eligible-receiver null. Topic shuffle remains explicitly unavailable until "
                "versioned per-message "
                "topic assignments and legal shuffle blocks exist; time-reversed point-process "
                "controls remain explicitly unavailable until a fitted timing model exists. No "
                "universal placebo pass/fail threshold is invented; outcomes remain diagnostic."
            ),
            dependencies=["LAB-01-D1", "SEM-01-D1"],
            tranche="D",
            disposition=PlanDisposition.ACTIVE,
            implementation_state=ImplementationState.IMPLEMENTED,
            method_role=MethodRole.PRODUCTION,
            evaluation_state=EvaluationState.UNEVALUATED,
            promotion_state=PromotionState.PROVISIONAL,
            contract_state=ContractState.CONTRACT_DEFINED,
        ),
        CapabilityRecord(
            id="LAB-03-D1",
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
                "a calibrated joint/conditional legal-state contract whose actual alternatives all "
                "carry calibrated probabilities and mutual-exclusion groups and include an "
                "explicit no-link state; correlated choices remain contract-preserved. Receiver-"
                "choice sensitivity enforces the explicit-native/reviewed/alternative-ranking/"
                "disputed "
                "four-member comparison contract; endpoint-specific reviewed/disputed variants "
                "remain unavailable until their review representation exists; materiality has no "
                "default. Semantic identity candidates/reviews/relations, stance observations, "
                "outcome objects/events/goals and knowledge events carry the same contract; rule "
                "evidence and human confirmation remain non-probabilistic, and calibrated graph "
                "sampling remains unavailable unless the legal joint/conditional contract is "
                "actually supplied."
            ),
            dependencies=["LAB-02-D1", "OBS-02-B1", "STAT-03-C1"],
            tranche="D",
            disposition=PlanDisposition.ACTIVE,
            implementation_state=ImplementationState.IMPLEMENTED,
            method_role=MethodRole.PRODUCTION,
            evaluation_state=EvaluationState.UNEVALUATED,
            promotion_state=PromotionState.PROVISIONAL,
            contract_state=ContractState.CONTRACT_DEFINED,
        ),
        CapabilityRecord(
            id="LAB-04-D1",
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
            tests=[
                "test_semantic_state.py",
                "test_recovery_lab.py",
                "SemanticStateWorkbench.test.tsx",
            ],
            producer="semantic-state-dynamics@0.19.0",
            configuration=(
                "conversation-block topic bootstrap plus aligned seed/k/preprocessing sensitivity, "
                "explicit NMF/LDA disagreement and baseline-failure coverage; "
                "fixed two-month block search-aware maximum-SSE null with Holm family correction, "
                "explicit calendar gaps and diagnostic location bootstrap; one-state baseline and "
                "two/three-state hard-EM challengers with deterministic multistarts, chronological "
                "held-out likelihood, diagnostic AIC/BIC, forward-backward posterior "
                "probabilities, "
                "occupancy/transition support and aligned time-block bootstrap. An explicitly "
                "bound held-out HMM RecoveryReport must match its frozen development contract, "
                "complete grid, manifest hashes, tolerances and sample rules; production sample "
                "rules are then applied without defaults. Passing recovery makes the unlabeled "
                "two-state baseline eligible only when LAB-04 reliability is complete and only "
                "within that bounded engine contract; it does not select it over the one-state "
                "baseline or promote the capability."
            ),
            dependencies=["LAB-01-D1", "LAB-02-D1", "STAT-03-C1", "NLP-12", "NLP-13", "NLP-14"],
            tranche="D",
            disposition=PlanDisposition.ACTIVE,
            implementation_state=ImplementationState.IMPLEMENTED,
            method_role=MethodRole.PRODUCTION,
            evaluation_state=EvaluationState.UNEVALUATED,
            promotion_state=PromotionState.PROVISIONAL,
            contract_state=ContractState.CONTRACT_DEFINED,
        ),
        CapabilityRecord(
            id="LAB-05-D1",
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
                "selected contiguous act patterns with held-out episode support, prefix-to-next "
                "confidence/lift, within-episode act-shuffle inference, Holm correction and a "
                "development-fitted first-order Markov challenger; conditional uniform eligible-"
                "receiver GOF for degree, reciprocity, triads and receiver concentration. "
                "Community lineage calibration uses an explicit reviewer-frozen Jaccard overlap "
                "threshold "
                "plus Leiden resolution and resolution-sensitivity set selected from the declared "
                "development simulation grid, evaluated on the held-out community RecoveryReport, "
                "and bound by report/contract hashes before production use; unbound lineage "
                "remains provisional. Outcome association and temporal GOF remain unavailable "
                "until their "
                "declared evidence/model gates are met."
            ),
            dependencies=["RUN-02-B1", "OBS-02-B1", "STAT-02-C1", "LAB-01-D1"],
            tranche="D",
            disposition=PlanDisposition.ACTIVE,
            implementation_state=ImplementationState.IMPLEMENTED,
            method_role=MethodRole.PRODUCTION,
            evaluation_state=EvaluationState.UNEVALUATED,
            promotion_state=PromotionState.PROVISIONAL,
            contract_state=ContractState.CONTRACT_DEFINED,
        ),
    ]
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
    return CapabilityInventory(
        parent_ids=[f"NLP-{index:02d}" for index in range(1, 23)],
        children=records,
        counts=counts,
    )

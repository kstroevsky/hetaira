from __future__ import annotations

import lzma
import shutil
import tarfile
import tempfile
import zlib
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Literal

import ijson
import yaml
from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    HTTPException,
    Query,
    Request,
    Response,
    UploadFile,
)
from lxml import etree
from sqlalchemy import select
from sqlalchemy.orm import Session

from .analysis_resources import AnalysisResourceService
from .analyzer import DeterministicAnalyzer
from .annotation_workbench import AnnotationWorkbenchService
from .archive_search import ArchiveSearchRestartRequired, ArchiveSearchService
from .atlas import AtlasService
from .capabilities import (
    CapabilityInventory,
    capability_inventory,
    capability_verification_summary,
)
from .config import get_settings
from .conversation_graph import ConversationGraphService
from .database import get_session
from .episode_microscope import EpisodeMicroscopeService
from .evaluation import (
    create_chronological_evaluation_manifest,
    create_reference_promotion_manifest,
    evaluate_chronological_manifest,
    evaluate_frozen_set,
    evaluate_reference_promotion_manifest,
)
from .excluded_people import (
    ExcludedPeopleService,
    ExcludedPersonInvalid,
    ExcludedPersonNotFound,
)
from .execution_provenance import ExecutionProvenanceService
from .experimental_dynamics import ExperimentalDynamicsService
from .export_filter import ExportFilterError
from .facts_pack import FactsPackService
from .identity import ParticipantIdentityService
from .importers import ExportInput, ExportMergeError, ImportService, TimeBasisConflictError
from .importers.service import ImportExcludedPerson, ImportResumeConflict
from .interaction_dynamics import InteractionDynamicsService
from .investigations import (
    InvestigationConflictError,
    InvestigationNotFoundError,
    InvestigationService,
    InvestigationValidationError,
)
from .knowledge_flow import KnowledgeFlowService
from .linguistic_analysis import LinguisticAnalysisService
from .local_semantic import LocalSemanticService
from .models import (
    AnalysisRun,
    AnalyticalArtifact,
    AnnotationSet,
    ChronologicalEvaluationManifest,
    ChronologicalEvaluationResult,
    CodebookArtifact,
    CodebookRelease,
    Corpus,
    CorpusSnapshot,
    ImportRun,
    PopulationManifest,
    ReferenceDriftProtocol,
    ReferencePromotionManifest,
    RetrievalTrace,
    SplitUnitPolicy,
)
from .negative_controls import NegativeControlService
from .network_sequence import NetworkSequenceService
from .object_store import ContentAddressedStore
from .observation import ObservationCompletenessService
from .observatory import ObservatoryBuilder
from .ontology import PrivacyPolicy
from .opportunities import OpportunityPolicy, OpportunityService
from .outcomes import OutcomeService
from .owner_assistant import OwnerAssistantService
from .owner_report import (
    OwnerAssistantConflict,
    OwnerAssistantInvalid,
    OwnerAssistantNotFound,
    OwnerReportService,
)
from .populations import PopulationManifestService
from .portrait_warm_up import portrait_warm_up
from .portraits import PortraitService
from .read_cache import apply_etag_or_304, serve_conditional_json
from .reasoning_graph import ReasoningGraphService
from .recalculation import RecalculationService
from .recovery_lab import RecoveryLabService
from .reference_acquisition import (
    ACTIVE_LEARNING_SELECTOR,
    FROZEN_TEST_SELECTOR,
    ReferenceAcquisitionService,
)
from .reference_validity import ReferenceValidityService
from .replay import ExecutionReplayService
from .research_planner import AnalysisPlan, BoundedPlannerRuntime
from .retrieval import HybridRetriever
from .schemas import (
    AnalysisPayloadResponse,
    AnnotationReviewCreate,
    AnnotationSetCreate,
    AnnotationSetRead,
    ArchiveSearchBoundsRead,
    ArchiveSearchFacetsResponse,
    ArchiveSearchFiltersRead,
    ArchiveSearchHitRead,
    ArchiveSearchMatchSpanRead,
    ArchiveSearchRequest,
    ArchiveSearchResponse,
    ArchiveSearchTraceSummaryRead,
    BootstrapResponse,
    ChronologicalEvaluationManifestCreate,
    ChronologicalEvaluationManifestRead,
    ComparisonCreate,
    ContinuingThreadCreate,
    ContinuingThreadLinkReviewRequest,
    ConversationGraphRunCreate,
    CorpusAccountLinksRead,
    CorpusCreate,
    CorpusDateSliceCreate,
    CorpusDateSlicePreviewRead,
    CorpusDateSliceRead,
    CorpusDeleteRead,
    CorpusRead,
    CorpusSnapshotRead,
    CorpusUpdate,
    DependencyInvalidationCreate,
    DomainAnalysisRunSummaryRead,
    EmbeddingIndexJobRead,
    EmbeddingIndexTriggerCreate,
    EmbeddingStatusRead,
    EpisodeGoalCreate,
    EvidenceSetCreate,
    ExcludedPersonAddRead,
    ExcludedPersonCheckedCreate,
    ExcludedPersonCreate,
    ExcludedPersonPlacesRead,
    ExcludedPersonRead,
    ExecutionReplayComparisonCreate,
    ExecutionReplayCreate,
    ExperimentalDynamicsRunCreate,
    FoundationRunCreate,
    ImportResult,
    ImportRunRead,
    InteractionDynamicsRunCreate,
    InterpretationChallengeCreate,
    InterpretationCreate,
    InterpretationSupersedeCreate,
    KnowledgeEventCreate,
    KnowledgeFlowRunCreate,
    LinguisticRunCreate,
    LocalSemanticSearchCreate,
    LocalSemanticSearchResponseRead,
    ManualAnnotationCreate,
    MeasurementAnalysisPayloadResponse,
    MergeImportResult,
    MessageListItem,
    MicroscopeResponse,
    NegativeControlRunCreate,
    NetworkSequenceRunCreate,
    ObservationArtifactsRead,
    ObservationProfilesCreate,
    ObservatoryRunCreate,
    OpportunitySetCreate,
    OpportunitySetRead,
    OutcomeEventCreate,
    OutcomeObjectCreate,
    OutcomeRunCreate,
    OwnerCopyCreate,
    OwnerCopyRead,
    OwnerGoalCreate,
    OwnerGoalRead,
    OwnerGoalUpdate,
    OwnerPlanCreate,
    OwnerProfileRead,
    OwnerProfileWrite,
    OwnerReportRead,
    OwnerStepRead,
    OwnerStepUpdate,
    ParticipantAccountLinkCreate,
    ParticipantAccountLinkRead,
    ParticipantAccountLinkRevoke,
    ParticipantAccountLinksRead,
    ParticipantIdentityCorrectionCreate,
    PinFindingCreate,
    PopulationManifestCreate,
    PopulationManifestRead,
    PopulationPageRead,
    PublicBenchmarkSanityCheckCreate,
    ReasoningRunCreate,
    RecalculationStatusRead,
    RecalculationTriggerCreate,
    RecoveryContractCreate,
    RecoveryHeldOutManifestCreate,
    RecoveryLabRunCreate,
    RecoveryReportRead,
    ReferenceAcquisitionCreate,
    ReferenceDomainHoldoutCreate,
    ReferenceDomainHoldoutRead,
    ReferenceDriftCheckFinalize,
    ReferenceDriftProtocolCreate,
    ReferenceDriftProtocolRead,
    ReferencePromotionManifestCreate,
    ReferencePromotionManifestRead,
    RevisionLookupRequest,
    RevisionLookupResponse,
    RiskSetPageRead,
    RunRead,
    SavedInvestigationCreate,
    SavedInvestigationRefreshRequest,
    ScopedSourceResponse,
    SegmentationRunCreate,
    SegmentationRunRead,
    SemanticClusterSplitCreate,
    SemanticIdentityReviewCreate,
    SemanticIdentityRunCreate,
    SemanticStateRunCreate,
    SpecificationEvaluationCreate,
    SpecificationFamilyFreezeCreate,
    SpecificationFamilyRead,
    SplitUnitPolicyFreezeCreate,
    SplitUnitPolicyRead,
    StanceTrajectoryRunCreate,
    StatisticalSynthesisRunCreate,
    TaskJudgmentSubmit,
    ThreadSuggestionsResponseRead,
    UnresolvedSenderLinkCreate,
    UnresolvedSenderLinkRead,
    UnresolvedSendersResponseRead,
    WorkspaceResponse,
)
from .segmentation import SnapshotSegmentationService
from .semantic_identity import SemanticIdentityService
from .semantic_state import SemanticStateService
from .slicing import CorpusSliceService
from .source_reader import SourceReaderService, SourceRevisionMismatchError
from .specification_families import SpecificationFamilyService
from .stance_trajectories import StanceTrajectoryService
from .statistical_synthesis import StatisticalSynthesisService
from .validity import resolved_validity_report
from .workspace import WorkspaceService

router = APIRouter(prefix="/api")


def _artifact_response(artifact: AnalyticalArtifact, session: Session) -> dict:
    run = session.get(AnalysisRun, artifact.run_id)
    return {
        **artifact.payload,
        "artifact_id": artifact.id,
        "content_hash": artifact.content_hash,
        "execution_provenance": ExecutionProvenanceService(session).producing_execution(
            artifact.run_id
        ),
        "validity_report": resolved_validity_report(
            artifact.validity_report,
            run_id=artifact.run_id,
            execution_status=run.status if run else "unknown",
        ),
    }


def _reference_drift_protocol_response(
    protocol: ReferenceDriftProtocol,
) -> ReferenceDriftProtocolRead:
    return ReferenceDriftProtocolRead(
        id=protocol.id,
        source_annotation_set_id=protocol.source_annotation_set_id,
        original_codebook=(
            f"{protocol.original_codebook_key}@{protocol.original_codebook_version}"
        ),
        repeated_codebook=(
            f"{protocol.repeated_codebook_key}@{protocol.repeated_codebook_version}"
        ),
        washout_period_seconds=protocol.washout_period_seconds,
        cadence_seconds=protocol.cadence_seconds,
        first_repeat_after=protocol.first_repeat_after,
        sentinel_unit_count=len(protocol.sentinel_manifest),
        manifest_hash=protocol.manifest_hash,
        frozen_at=protocol.frozen_at,
    )


@router.get("/health")
def health() -> dict:
    return {"status": "ok", "service": "prometheus-observatory", "version": "0.1.0"}


@router.get("/capabilities", response_model=CapabilityInventory)
def get_capabilities() -> CapabilityInventory:
    return capability_inventory()


@router.get("/capabilities/summary")
def get_capabilities_summary() -> dict:
    return capability_verification_summary(capability_inventory())


@router.get("/recovery-lab/templates")
def get_recovery_lab_templates() -> list[dict]:
    return RecoveryLabService.templates()


@router.get("/corpora/{corpus_id}/recovery-lab/preflights")
def get_recovery_lab_preflights(
    corpus_id: str,
    session: Session = Depends(get_session),
) -> dict[str, dict]:
    try:
        return RecoveryLabService(session).template_preflights(corpus_id)
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@router.post(
    "/corpora/{corpus_id}/recovery-lab/runs",
    response_model=RecoveryReportRead,
    status_code=201,
)
def run_recovery_lab(
    corpus_id: str,
    payload: RecoveryLabRunCreate,
    session: Session = Depends(get_session),
) -> dict:
    try:
        service = RecoveryLabService(session)
        report = service.run_template(
            corpus_id,
            payload.template_id,
            manifest_role=payload.manifest_role,
            snapshot_id=payload.snapshot_id,
        )
        return service.report_payload(report)
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@router.post(
    "/corpora/{corpus_id}/recovery-lab/contracts",
    response_model=RecoveryReportRead,
    status_code=201,
)
def freeze_recovery_contract(
    corpus_id: str,
    payload: RecoveryContractCreate,
    session: Session = Depends(get_session),
) -> dict:
    try:
        service = RecoveryLabService(session)
        report = service.freeze_contract(
            corpus_id,
            development_report_ids=payload.development_report_ids,
            recovery_tolerances={
                key: value.model_dump() for key, value in payload.recovery_tolerances.items()
            },
            sample_eligibility_rules={
                key: value.model_dump() for key, value in payload.sample_eligibility_rules.items()
            },
            production_parameters=payload.production_parameters,
        )
        return service.report_payload(report)
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@router.post(
    "/corpora/{corpus_id}/recovery-lab/held-out-manifests",
    response_model=RecoveryReportRead,
    status_code=201,
)
def evaluate_recovery_held_out_manifest(
    corpus_id: str,
    payload: RecoveryHeldOutManifestCreate,
    session: Session = Depends(get_session),
) -> dict:
    try:
        service = RecoveryLabService(session)
        report = service.evaluate_held_out_manifest(
            corpus_id,
            payload.recovery_contract_report_id,
        )
        return service.report_payload(report)
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@router.get(
    "/corpora/{corpus_id}/recovery-lab/reports",
    response_model=list[RecoveryReportRead],
)
def get_recovery_reports(
    corpus_id: str,
    session: Session = Depends(get_session),
) -> list[dict]:
    try:
        return RecoveryLabService(session).reports(corpus_id)
    except LookupError as error:
        raise HTTPException(404, str(error)) from error


@router.get(
    "/corpora/{corpus_id}/specification-families",
    response_model=list[SpecificationFamilyRead],
)
def get_specification_families(
    corpus_id: str,
    session: Session = Depends(get_session),
) -> list[dict]:
    if session.get(Corpus, corpus_id) is None:
        raise HTTPException(404, "corpus not found")
    return SpecificationFamilyService(session).list_families(corpus_id)


@router.post(
    "/specification-families/{family_id}/freeze",
    response_model=SpecificationFamilyRead,
    status_code=201,
)
def freeze_specification_family(
    family_id: str,
    payload: SpecificationFamilyFreezeCreate,
    session: Session = Depends(get_session),
) -> dict:
    try:
        service = SpecificationFamilyService(session)
        family = service.freeze_family(
            family_id,
            population_manifest_id=payload.population_manifest_id,
            members=payload.members,
        )
        session.commit()
        return service.family_payload(family)
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@router.post(
    "/specification-families/{family_id}/evaluations",
    response_model=SpecificationFamilyRead,
    status_code=201,
)
def evaluate_specification_family(
    family_id: str,
    payload: SpecificationEvaluationCreate,
    session: Session = Depends(get_session),
) -> dict:
    try:
        service = SpecificationFamilyService(session)
        family = service.get_family(family_id)
        service.evaluate_family(
            family_id,
            member_results=[item.model_dump() for item in payload.member_results],
        )
        session.commit()
        return service.family_payload(family)
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@router.post(
    "/corpora/{corpus_id}/negative-controls",
    response_model=AnalysisPayloadResponse,
    status_code=201,
)
def execute_negative_control(
    corpus_id: str,
    payload: NegativeControlRunCreate,
    session: Session = Depends(get_session),
) -> dict:
    try:
        artifact = NegativeControlService(session).execute(
            corpus_id,
            baseline_run_id=payload.baseline_run_id,
            population_manifest_id=payload.population_manifest_id,
            control_type=payload.control_type,
            parameters=payload.parameters,
        )
        return _artifact_response(artifact, session)
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@router.get(
    "/corpora/{corpus_id}/negative-controls",
    response_model=AnalysisPayloadResponse,
)
def get_negative_control(
    corpus_id: str,
    run_id: str | None = None,
    session: Session = Depends(get_session),
) -> dict:
    try:
        artifact = NegativeControlService(session).artifact(corpus_id, run_id=run_id)
        return _artifact_response(artifact, session)
    except LookupError as error:
        raise HTTPException(404, str(error)) from error


@router.get("/corpora/{corpus_id}/analysis-preflight/{run_type}")
def get_analysis_preflight(
    corpus_id: str,
    run_type: str,
    include_encoder: bool = True,
    selected_messages: int | None = None,
    session: Session = Depends(get_session),
) -> dict:
    if session.get(Corpus, corpus_id) is None:
        raise HTTPException(404, "corpus not found")
    snapshot = session.scalar(
        select(CorpusSnapshot)
        .where(CorpusSnapshot.corpus_id == corpus_id)
        .order_by(CorpusSnapshot.created_at.desc(), CorpusSnapshot.id.desc())
    )
    if snapshot is None:
        raise HTTPException(404, "corpus snapshot not found")
    settings = get_settings()
    options: dict = {}
    if run_type == "linguistic-analysis":
        options["batch_size"] = settings.linguistic_analysis_batch_size
    elif run_type == "conversation-graph":
        options.update(
            batch_size=settings.conversation_graph_batch_size,
            window_size=settings.conversation_graph_candidate_limit,
            include_encoder=include_encoder,
        )
    if selected_messages is not None:
        if run_type != "human-annotation":
            raise HTTPException(422, "selected_messages is only valid for human-annotation")
        if selected_messages < 0:
            raise HTTPException(422, "selected_messages must be non-negative")
        options["selected_messages"] = min(selected_messages, snapshot.message_count)
    try:
        return AnalysisResourceService(session).preflight(snapshot, run_type, **options)
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@router.get("/analysis-runs/{run_id}/executions")
def get_analysis_run_executions(
    run_id: str, session: Session = Depends(get_session)
) -> list[dict]:
    try:
        return ExecutionProvenanceService(session).attempts(run_id)
    except LookupError as error:
        raise HTTPException(404, str(error)) from error


@router.post("/analysis-runs/{run_id}/executions/compare")
def compare_analysis_run_executions(
    run_id: str,
    request: ExecutionReplayComparisonCreate,
    session: Session = Depends(get_session),
) -> dict:
    try:
        return ExecutionProvenanceService(session).compare_attempts(
            run_id,
            baseline_attempt_id=request.baseline_attempt_id,
            candidate_attempt_id=request.candidate_attempt_id,
            baseline_output_hash=request.baseline_output_hash,
            candidate_output_hash=request.candidate_output_hash,
            numerical_comparisons={
                metric: comparison.model_dump()
                for metric, comparison in request.numerical_comparisons.items()
            },
        )
    except LookupError as error:
        raise HTTPException(404, str(error)) from error


@router.post("/analysis-runs/{run_id}/replay")
def replay_analysis_run(
    run_id: str,
    request: ExecutionReplayCreate | None = None,
    session: Session = Depends(get_session),
) -> dict:
    specification = request or ExecutionReplayCreate()
    try:
        return ExecutionReplayService(session).replay(
            run_id,
            force_replay=specification.force_replay,
            baseline_attempt_id=specification.baseline_attempt_id,
        )
    except LookupError as error:
        session.rollback()
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        session.rollback()
        raise HTTPException(422, str(error)) from error


@router.get("/analysis-runs/{run_id}/executions/{attempt_id}/output")
def get_analysis_execution_output(
    run_id: str,
    attempt_id: str,
    session: Session = Depends(get_session),
) -> dict:
    try:
        return ExecutionProvenanceService(session).read_attempt_output(run_id, attempt_id)
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@router.post(
    "/corpora/{corpus_id}/segmentations",
    response_model=SegmentationRunRead,
    status_code=201,
)
def build_segmentation(
    corpus_id: str,
    payload: SegmentationRunCreate,
    session: Session = Depends(get_session),
) -> dict:
    try:
        service = SnapshotSegmentationService(session)
        run = service.build_for_corpus(
            corpus_id,
            snapshot_id=payload.snapshot_id,
            gap_hours=payload.gap_hours,
        )
        session.commit()
        return service.payload(run.id)
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@router.get("/corpora/{corpus_id}/segmentations", response_model=SegmentationRunRead)
def get_segmentation(
    corpus_id: str,
    snapshot_id: str | None = None,
    run_id: str | None = None,
    session: Session = Depends(get_session),
) -> dict:
    service = SnapshotSegmentationService(session)
    run = service.latest(corpus_id, snapshot_id=snapshot_id, run_id=run_id)
    if run is None:
        raise HTTPException(404, "segmentation run not found")
    return service.payload(run.id)


@router.post(
    "/corpora/{corpus_id}/populations",
    response_model=PopulationManifestRead,
    status_code=201,
)
def build_population_manifest(
    corpus_id: str,
    payload: PopulationManifestCreate,
    session: Session = Depends(get_session),
) -> dict:
    settings = get_settings()
    service = PopulationManifestService(
        session, ContentAddressedStore(settings.object_store)
    )
    try:
        manifest = service.build_snapshot_messages(
            corpus_id,
            snapshot_id=payload.snapshot_id,
            resolved_dependency_runs=payload.resolved_dependency_runs,
        )
        session.commit()
        return service.payload(manifest.id)
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@router.get(
    "/population-manifests/{manifest_id}",
    response_model=PopulationManifestRead,
)
def get_population_manifest(
    manifest_id: str, session: Session = Depends(get_session)
) -> dict:
    service = PopulationManifestService(
        session, ContentAddressedStore(get_settings().object_store)
    )
    try:
        return service.payload(manifest_id)
    except LookupError as error:
        raise HTTPException(404, str(error)) from error


@router.get(
    "/population-manifests/{manifest_id}/members",
    response_model=PopulationPageRead,
)
def get_population_members(
    manifest_id: str,
    after_ordinal: int | None = None,
    limit: int = 100,
    session: Session = Depends(get_session),
) -> dict:
    service = PopulationManifestService(
        session, ContentAddressedStore(get_settings().object_store)
    )
    try:
        return service.page_members(
            manifest_id, after_ordinal=after_ordinal, limit=limit
        )
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@router.get(
    "/population-manifests/{manifest_id}/exclusions",
    response_model=PopulationPageRead,
)
def get_population_exclusions(
    manifest_id: str,
    after_ordinal: int | None = None,
    limit: int = 100,
    session: Session = Depends(get_session),
) -> dict:
    service = PopulationManifestService(
        session, ContentAddressedStore(get_settings().object_store)
    )
    try:
        return service.page_exclusions(
            manifest_id, after_ordinal=after_ordinal, limit=limit
        )
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


def _visible_annotation_set_or_404(
    session: Session, annotation_set_id: str
) -> AnnotationSet:
    annotation_set = session.get(AnnotationSet, annotation_set_id)
    if annotation_set is None:
        raise HTTPException(404, "annotation set not found")
    raw_sampling = annotation_set.sampling_spec
    sampling = raw_sampling if isinstance(raw_sampling, dict) else {}
    if sampling.get("hidden_from_reference_listing"):
        raise HTTPException(404, "annotation set not found")
    return annotation_set


@router.get("/annotation-sets/{annotation_set_id}/acquisition-manifests")
def list_reference_acquisition_manifests(
    annotation_set_id: str,
    session: Session = Depends(get_session),
) -> list[dict]:
    annotation_set = _visible_annotation_set_or_404(session, annotation_set_id)
    service = ReferenceAcquisitionService(
        session, ContentAddressedStore(get_settings().object_store)
    )
    manifests = list(
        session.scalars(
            select(PopulationManifest)
            .where(
                PopulationManifest.snapshot_id == annotation_set.snapshot_id,
                PopulationManifest.selector.in_(
                    (ACTIVE_LEARNING_SELECTOR, FROZEN_TEST_SELECTOR)
                ),
            )
            .order_by(PopulationManifest.created_at.desc(), PopulationManifest.id.desc())
        )
    )
    results: list[dict] = []
    for manifest in manifests:
        lineage = manifest.source_lineage if isinstance(manifest.source_lineage, dict) else {}
        raw_metadata = lineage.get("selector_metadata")
        metadata = raw_metadata if isinstance(raw_metadata, dict) else {}
        if metadata.get("source_annotation_set_id") == annotation_set.id:
            results.append(service.payload(manifest.id))
    return results


@router.post(
    "/annotation-sets/{annotation_set_id}/acquisition-queues",
    response_model=PopulationManifestRead,
    status_code=201,
)
def create_reference_acquisition_queue(
    annotation_set_id: str,
    payload: ReferenceAcquisitionCreate,
    session: Session = Depends(get_session),
) -> dict:
    service = ReferenceAcquisitionService(
        session, ContentAddressedStore(get_settings().object_store)
    )
    try:
        manifest = service.create_active_learning_queue(
            annotation_set_id,
            manifest_role=payload.manifest_role,
            target_size=payload.target_size,
            seed=payload.seed,
            signals=[signal.model_dump() for signal in payload.signals],
            signal_provenance=payload.signal_provenance,
        )
        session.commit()
        return service.payload(manifest.id)
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@router.post(
    "/annotation-sets/{annotation_set_id}/frozen-test-manifest",
    response_model=PopulationManifestRead,
    status_code=201,
)
def create_reference_frozen_test_manifest(
    annotation_set_id: str,
    session: Session = Depends(get_session),
) -> dict:
    service = ReferenceAcquisitionService(
        session, ContentAddressedStore(get_settings().object_store)
    )
    try:
        manifest = service.create_frozen_test_manifest(annotation_set_id)
        session.commit()
        return service.payload(manifest.id)
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@router.get("/reference-acquisition-manifests/{manifest_id}/blind-queue/next")
def next_reference_acquisition_item(
    manifest_id: str,
    annotator: str,
    session: Session = Depends(get_session),
) -> dict | None:
    service = ReferenceAcquisitionService(
        session, ContentAddressedStore(get_settings().object_store)
    )
    try:
        return service.next_blind_item(manifest_id, annotator=annotator)
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@router.post(
    "/corpora/{corpus_id}/reference-domain-holdouts",
    response_model=ReferenceDomainHoldoutRead,
    status_code=201,
)
def create_reference_domain_holdout(
    corpus_id: str,
    payload: ReferenceDomainHoldoutCreate,
    session: Session = Depends(get_session),
) -> dict:
    service = ReferenceValidityService(
        session, ContentAddressedStore(get_settings().object_store)
    )
    try:
        manifest = service.create_domain_holdout(
            corpus_id,
            snapshot_id=payload.snapshot_id,
            coverage=payload.coverage.model_dump(),
            independence_status=payload.independence_status,
        )
        session.commit()
        return service.domain_holdout_payload(manifest.id)
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@router.get(
    "/reference-domain-holdouts/{manifest_id}",
    response_model=ReferenceDomainHoldoutRead,
)
def get_reference_domain_holdout(
    manifest_id: str,
    session: Session = Depends(get_session),
) -> dict:
    service = ReferenceValidityService(
        session, ContentAddressedStore(get_settings().object_store)
    )
    try:
        return service.domain_holdout_payload(manifest_id)
    except LookupError as error:
        raise HTTPException(404, str(error)) from error


@router.post("/reference-benchmarks/sanity-check-contract")
def create_public_benchmark_sanity_check_contract(
    payload: PublicBenchmarkSanityCheckCreate,
    session: Session = Depends(get_session),
) -> dict:
    service = ReferenceValidityService(
        session, ContentAddressedStore(get_settings().object_store)
    )
    try:
        return service.public_benchmark_contract(**payload.model_dump())
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@router.post(
    "/corpora/{corpus_id}/observation-profiles",
    response_model=list[ObservationArtifactsRead],
    status_code=201,
)
def build_observation_profiles(
    corpus_id: str,
    payload: ObservationProfilesCreate,
    session: Session = Depends(get_session),
) -> list[dict]:
    service = ObservationCompletenessService(session)
    try:
        artifacts = service.build_snapshot(corpus_id, snapshot_id=payload.snapshot_id)
        session.commit()
        return [service.payload(item.profile.id) for item in artifacts]
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@router.get(
    "/source-completeness-profiles/{profile_id}",
    response_model=ObservationArtifactsRead,
)
def get_source_completeness_profile(
    profile_id: str, session: Session = Depends(get_session)
) -> dict:
    try:
        return ObservationCompletenessService(session).payload(profile_id)
    except LookupError as error:
        raise HTTPException(404, str(error)) from error


@router.post(
    "/corpora/{corpus_id}/opportunity-sets",
    response_model=OpportunitySetRead,
    status_code=201,
)
def build_opportunity_set(
    corpus_id: str,
    payload: OpportunitySetCreate,
    session: Session = Depends(get_session),
) -> dict:
    service = OpportunityService(session)
    try:
        opportunity_set = service.build_for_corpus(
            corpus_id,
            snapshot_id=payload.snapshot_id,
            policy=OpportunityPolicy(
                recent_activity_seconds=payload.recent_activity_seconds
            ),
        )
        session.commit()
        return service.payload(opportunity_set.id)
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@router.get("/opportunity-sets/{opportunity_set_id}", response_model=OpportunitySetRead)
def get_opportunity_set(
    opportunity_set_id: str, session: Session = Depends(get_session)
) -> dict:
    try:
        return OpportunityService(session).payload(opportunity_set_id)
    except LookupError as error:
        raise HTTPException(404, str(error)) from error


@router.get(
    "/opportunity-sets/{opportunity_set_id}/risk-sets",
    response_model=RiskSetPageRead,
)
def get_risk_sets(
    opportunity_set_id: str,
    after_ordinal: int | None = None,
    limit: int = 100,
    session: Session = Depends(get_session),
) -> dict:
    try:
        return OpportunityService(session).page_risk_sets(
            opportunity_set_id, after_ordinal=after_ordinal, limit=limit
        )
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@router.get("/corpora", response_model=list[CorpusRead])
def list_corpora(session: Session = Depends(get_session)) -> list[CorpusRead]:
    return [CorpusRead(**item) for item in CorpusSliceService(session).list_corpora_with_stats()]


@router.post("/corpora", response_model=CorpusRead, status_code=201)
def create_corpus(payload: CorpusCreate, session: Session = Depends(get_session)) -> Corpus:
    corpus = Corpus(**payload.model_dump(mode="json"))
    session.add(corpus)
    session.commit()
    return corpus


@router.patch("/corpora/{corpus_id}", response_model=CorpusRead)
def rename_corpus(
    corpus_id: str,
    payload: CorpusUpdate,
    session: Session = Depends(get_session),
) -> CorpusRead:
    try:
        return CorpusRead(**CorpusSliceService(session).rename_corpus(corpus_id, payload.name))
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@router.delete("/corpora/{corpus_id}", response_model=CorpusDeleteRead)
def delete_corpus(
    corpus_id: str,
    confirm: bool = False,
    session: Session = Depends(get_session),
) -> CorpusDeleteRead:
    try:
        return CorpusDeleteRead(
            **CorpusSliceService(session).delete_corpus(corpus_id, confirm=confirm)
        )
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@router.get("/corpora/{corpus_id}/snapshots", response_model=list[CorpusSnapshotRead])
def list_corpus_snapshots(
    corpus_id: str,
    session: Session = Depends(get_session),
) -> list[CorpusSnapshotRead]:
    corpus = session.get(Corpus, corpus_id)
    if corpus is None:
        raise HTTPException(404, "corpus not found")
    rows = list(
        session.scalars(
            select(CorpusSnapshot)
            .where(CorpusSnapshot.corpus_id == corpus_id)
            .order_by(CorpusSnapshot.created_at.desc(), CorpusSnapshot.id.desc())
        )
    )
    return [
        CorpusSnapshotRead(
            id=row.id,
            corpus_id=row.corpus_id,
            parent_snapshot_id=row.parent_snapshot_id,
            manifest_hash=row.manifest_hash,
            message_count=row.message_count,
            label=row.label,
            is_latest=(idx == 0),
            created_at=row.created_at,
        )
        for idx, row in enumerate(rows)
    ]


@router.get(
    "/corpora/{corpus_id}/date-slice/preview",
    response_model=CorpusDateSlicePreviewRead,
)
def preview_corpus_date_slice(
    corpus_id: str,
    snapshot_id: str | None = None,
    date_from: str | None = None,
    date_to_exclusive: str | None = None,
    session: Session = Depends(get_session),
) -> CorpusDateSlicePreviewRead:
    try:
        return CorpusDateSlicePreviewRead(
            **CorpusSliceService(session).preview_date_slice(
                corpus_id,
                snapshot_id=snapshot_id,
                date_from=date_from,
                date_to_exclusive=date_to_exclusive,
            )
        )
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@router.post(
    "/corpora/{corpus_id}/date-slice",
    status_code=201,
    response_model=CorpusDateSliceRead,
)
def create_corpus_date_slice(
    corpus_id: str,
    payload: CorpusDateSliceCreate,
    session: Session = Depends(get_session),
) -> CorpusDateSliceRead:
    try:
        return CorpusDateSliceRead(
            **CorpusSliceService(session).create_date_slice(
                corpus_id,
                snapshot_id=payload.snapshot_id,
                date_from=payload.date_from,
                date_to_exclusive=payload.date_to_exclusive,
                name=payload.name,
            )
        )
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


def _safe_upload_suffix(filename: str) -> str:
    lowered = filename.lower()
    for suffix in (".tar.gz", ".tar.bz2", ".tar.xz", ".tgz", ".tar", ".json", ".html"):
        if lowered.endswith(suffix):
            return suffix
    return ""


def _warm_up_after_import(
    background_tasks: BackgroundTasks, session: Session, result: ImportResult
) -> None:
    """Prepare the overview of the imported snapshot once the response has been sent."""
    background_tasks.add_task(
        portrait_warm_up.schedule,
        session.get_bind().engine,
        result.corpus_id,
        result.snapshot_id,
    )


_IMPORT_INPUT_ERRORS = (
    ExportMergeError,
    ExportFilterError,
    ValueError,
    KeyError,
    TypeError,
    AttributeError,
    OverflowError,
    OSError,
    tarfile.TarError,
    EOFError,
    zlib.error,
    lzma.LZMAError,
    ijson.common.JSONError,
    etree.Error,
)


def _time_basis_conflict(error: TimeBasisConflictError) -> HTTPException:
    return HTTPException(409, {"code": "telegram_time_basis_conflict", "message": str(error)})


@router.post("/corpora/{corpus_id}/imports/merge", response_model=MergeImportResult)
def import_merged_corpus(
    corpus_id: str,
    background_tasks: BackgroundTasks,
    files: list[UploadFile] = File(...),
    platform: Literal["auto", "telegram", "telegram_html"] = "auto",
    preserve_input_order: bool = False,
    session: Session = Depends(get_session),
) -> MergeImportResult:
    corpus = session.get(Corpus, corpus_id)
    if corpus is None:
        raise HTTPException(404, "corpus not found")
    if len(files) < 2:
        raise HTTPException(422, "At least two export files are required for merge import.")
    settings = get_settings()
    store = ContentAddressedStore(settings.object_store)
    with tempfile.TemporaryDirectory() as tmp_dir:
        try:
            export_inputs: list[ExportInput] = []
            service = ImportService(session)
            for idx, upload in enumerate(files):
                raw_name = Path(upload.filename or f"export_{idx + 1}.json").name
                safe_label = raw_name[:120] or f"export_{idx + 1}.json"
                suffix = _safe_upload_suffix(raw_name)
                dest = Path(tmp_dir) / f"upload_{idx:03d}{suffix}"
                with dest.open("wb") as out_fh:
                    shutil.copyfileobj(upload.file, out_fh)
                filtered_dir = Path(tmp_dir) / f"filtered_{idx:03d}"
                filtered_dir.mkdir()
                filtered = service.filter_export(
                    dest,
                    None if platform == "auto" else platform,
                    filename=raw_name,
                    work_dir=filtered_dir,
                )
                export_inputs.append(
                    ExportInput(
                        path=filtered,
                        platform=None if platform == "auto" else platform,
                        label=safe_label,
                    )
                )
            result = service.import_merged_exports(
                corpus,
                export_inputs,
                store=store,
                original_name=f"merged_{len(files)}_exports.json",
                preserve_input_order=preserve_input_order,
                include_filesystem_paths=False,
            )
        except TimeBasisConflictError as error:
            session.rollback()
            raise _time_basis_conflict(error) from error
        except ImportExcludedPerson as error:
            session.rollback()
            raise HTTPException(409, str(error)) from error
        except _IMPORT_INPUT_ERRORS as error:
            session.rollback()
            detail = str(error).replace(tmp_dir, "<upload>")
            raise HTTPException(422, detail) from error
    _warm_up_after_import(background_tasks, session, result)
    return result


@router.post("/corpora/{corpus_id}/imports/{platform}", response_model=ImportResult)
def import_corpus(
    corpus_id: str,
    platform: str,
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    session: Session = Depends(get_session),
) -> ImportResult:
    if platform not in {"telegram", "telegram_html", "whatsapp"}:
        raise HTTPException(400, "platform must be telegram, telegram_html, or whatsapp")
    corpus = session.get(Corpus, corpus_id)
    if corpus is None:
        raise HTTPException(404, "corpus not found")
    settings = get_settings()
    store = ContentAddressedStore(settings.object_store)
    service = ImportService(session)
    stored = None
    try:
        stored = service.store_export(
            file.file,
            platform,
            store,
            filename=file.filename or f"{platform}-export",
        )
        result = service.import_object(
            corpus,
            stored,
            file.filename or f"{platform}-export",
            file.content_type or "application/octet-stream",
            platform,
        )
    except TimeBasisConflictError as error:
        session.rollback()
        raise _time_basis_conflict(error) from error
    except ImportExcludedPerson as error:
        session.rollback()
        raise HTTPException(409, str(error)) from error
    except _IMPORT_INPUT_ERRORS as error:
        session.rollback()
        if stored is not None:
            service.discard_unused_object(stored)
        raise HTTPException(422, str(error)) from error
    _warm_up_after_import(background_tasks, session, result)
    return result


@router.get("/corpora/{corpus_id}/imports", response_model=list[ImportRunRead])
def list_imports(corpus_id: str, session: Session = Depends(get_session)) -> list[ImportRun]:
    if session.get(Corpus, corpus_id) is None:
        raise HTTPException(404, "corpus not found")
    return list(
        session.scalars(
            select(ImportRun)
            .where(ImportRun.corpus_id == corpus_id)
            .order_by(ImportRun.created_at.desc())
        )
    )


@router.post("/imports/{import_run_id}/resume", response_model=ImportResult)
def resume_import(
    import_run_id: str,
    background_tasks: BackgroundTasks,
    session: Session = Depends(get_session),
) -> ImportResult:
    try:
        result = ImportService(session).resume_import(import_run_id)
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except TimeBasisConflictError as error:
        session.rollback()
        raise _time_basis_conflict(error) from error
    except (ImportResumeConflict, ImportExcludedPerson) as error:
        raise HTTPException(409, str(error)) from error
    except (ValueError, FileNotFoundError, RuntimeError) as error:
        raise HTTPException(422, str(error)) from error
    _warm_up_after_import(background_tasks, session, result)
    return result


@router.post("/corpora/{corpus_id}/analyze", response_model=RunRead)
def analyze_corpus(
    corpus_id: str,
    payload: FoundationRunCreate | None = None,
    session: Session = Depends(get_session),
) -> AnalysisRun:
    try:
        return DeterministicAnalyzer(session).analyze(
            corpus_id,
            snapshot_id=payload.snapshot_id if payload is not None else None,
        )
    except (LookupError, ValueError) as error:
        session.rollback()
        raise HTTPException(404 if isinstance(error, LookupError) else 422, str(error)) from error


@router.post("/corpora/{corpus_id}/conversation-graph-runs", status_code=201)
def create_conversation_graph_run(
    corpus_id: str,
    payload: ConversationGraphRunCreate,
    session: Session = Depends(get_session),
) -> dict:
    try:
        service = ConversationGraphService(session)
        run = service.create(
            corpus_id,
            snapshot_id=payload.snapshot_id,
            linguistic_run_id=payload.linguistic_run_id,
            foundation_run_id=payload.foundation_run_id,
            include_encoder=payload.include_encoder,
            candidate_limit=payload.candidate_limit,
            result_limit=payload.result_limit,
            execute=payload.execute,
            mode=payload.mode,
            force=payload.force,
        )
        return service.run_payload(run.id)
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@router.get("/conversation-graph-runs/{run_id}")
def get_conversation_graph_run(run_id: str, session: Session = Depends(get_session)) -> dict:
    try:
        return ConversationGraphService(session).run_payload(run_id)
    except LookupError as error:
        raise HTTPException(404, str(error)) from error


@router.post("/conversation-graph-runs/{run_id}/cancel")
def cancel_conversation_graph_run(run_id: str, session: Session = Depends(get_session)) -> dict:
    try:
        service = ConversationGraphService(session)
        run = service.cancel(run_id)
        return service.run_payload(run.id)
    except LookupError as error:
        raise HTTPException(404, str(error)) from error


@router.post("/conversation-graph-runs/{run_id}/resume")
def resume_conversation_graph_run(run_id: str, session: Session = Depends(get_session)) -> dict:
    try:
        service = ConversationGraphService(session)
        run = service.resume(run_id)
        return service.run_payload(run.id)
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@router.get("/corpora/{corpus_id}/conversation-graph", response_model=AnalysisPayloadResponse)
def get_conversation_graph(
    corpus_id: str,
    run_id: str | None = None,
    message_id: str | None = None,
    offset: int = 0,
    limit: int = 100,
    session: Session = Depends(get_session),
) -> dict:
    try:
        return ConversationGraphService(session).graph(
            corpus_id,
            run_id=run_id,
            message_id=message_id,
            offset=max(offset, 0),
            limit=limit,
        )
    except LookupError as error:
        raise HTTPException(404, str(error)) from error


@router.get("/corpora/{corpus_id}/conversations/{conversation_id}/messages")
def search_conversation_messages(
    corpus_id: str,
    conversation_id: str,
    q: str = "",
    limit: int = 100,
    before_message_id: str | None = None,
    session: Session = Depends(get_session),
) -> dict:
    try:
        items = ConversationGraphService(session).search_conversation_messages(
            corpus_id,
            conversation_id,
            query=q,
            limit=limit,
            before_message_id=before_message_id,
        )
        return {"items": items}
    except LookupError as error:
        raise HTTPException(404, str(error)) from error


@router.post("/corpora/{corpus_id}/linguistic-runs", status_code=201)
def create_linguistic_run(
    corpus_id: str,
    payload: LinguisticRunCreate,
    session: Session = Depends(get_session),
) -> dict:
    try:
        service = LinguisticAnalysisService(session)
        run = service.create(
            corpus_id,
            snapshot_id=payload.snapshot_id,
            include_local_parser=payload.include_local_parser,
            execute=payload.execute,
        )
        return service.run_payload(run.id)
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@router.get("/linguistic-runs/{run_id}")
def get_linguistic_run(run_id: str, session: Session = Depends(get_session)) -> dict:
    try:
        return LinguisticAnalysisService(session).run_payload(run_id)
    except LookupError as error:
        raise HTTPException(404, str(error)) from error


@router.post("/linguistic-runs/{run_id}/cancel")
def cancel_linguistic_run(run_id: str, session: Session = Depends(get_session)) -> dict:
    try:
        service = LinguisticAnalysisService(session)
        run = service.cancel(run_id)
        return service.run_payload(run.id)
    except LookupError as error:
        raise HTTPException(404, str(error)) from error


@router.post("/linguistic-runs/{run_id}/resume")
def resume_linguistic_run(run_id: str, session: Session = Depends(get_session)) -> dict:
    try:
        service = LinguisticAnalysisService(session)
        run = service.resume(run_id)
        return service.run_payload(run.id)
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@router.get(
    "/corpora/{corpus_id}/messages/{message_id}/linguistics",
    response_model=AnalysisPayloadResponse,
)
def get_message_linguistics(
    corpus_id: str,
    message_id: str,
    run_id: str | None = None,
    session: Session = Depends(get_session),
) -> dict:
    try:
        return LinguisticAnalysisService(session).message_analysis(
            corpus_id, message_id, run_id=run_id
        )
    except LookupError as error:
        raise HTTPException(404, str(error)) from error


@router.get("/corpora/{corpus_id}/linguistics/summary")
def get_corpus_linguistics_summary(
    corpus_id: str,
    run_id: str | None = None,
    session: Session = Depends(get_session),
) -> dict:
    try:
        return LinguisticAnalysisService(session).corpus_summary(corpus_id, run_id=run_id)
    except LookupError as error:
        raise HTTPException(404, str(error)) from error


@router.post("/corpora/{corpus_id}/reasoning-runs", status_code=201)
def create_reasoning_run(
    corpus_id: str,
    payload: ReasoningRunCreate,
    session: Session = Depends(get_session),
) -> dict:
    try:
        service = ReasoningGraphService(session)
        run = service.create(
            corpus_id,
            snapshot_id=payload.snapshot_id,
            foundation_run_id=payload.foundation_run_id,
            conversation_graph_run_id=payload.conversation_graph_run_id,
            include_nli=payload.include_nli,
        )
        return service.run_payload(run.id)
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@router.get("/corpora/{corpus_id}/reasoning-graph", response_model=AnalysisPayloadResponse)
def get_reasoning_graph(
    corpus_id: str,
    run_id: str | None = None,
    session: Session = Depends(get_session),
) -> dict:
    try:
        return ReasoningGraphService(session).graph(corpus_id, run_id=run_id)
    except LookupError as error:
        raise HTTPException(404, str(error)) from error


@router.post(
    "/corpora/{corpus_id}/semantic-identity-runs",
    status_code=201,
    response_model=AnalysisPayloadResponse,
)
def create_semantic_identity_run(
    corpus_id: str,
    payload: SemanticIdentityRunCreate | None = None,
    session: Session = Depends(get_session),
) -> dict:
    try:
        specification = payload or SemanticIdentityRunCreate()
        service = SemanticIdentityService(session)
        run = service.create(
            corpus_id,
            snapshot_id=specification.snapshot_id,
            foundation_run_id=specification.foundation_run_id,
            linguistic_run_id=specification.linguistic_run_id,
            feature_requirement=specification.feature_requirement(),
        )
        return service.payload(corpus_id, run_id=run.id)
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@router.get(
    "/corpora/{corpus_id}/semantic-identity/runs",
    response_model=list[DomainAnalysisRunSummaryRead],
)
def list_semantic_identity_runs(
    corpus_id: str,
    session: Session = Depends(get_session),
) -> list[dict]:
    try:
        return SemanticIdentityService(session).list_runs(corpus_id)
    except LookupError as error:
        raise HTTPException(404, str(error)) from error


@router.get(
    "/corpora/{corpus_id}/semantic-identity",
    response_model=AnalysisPayloadResponse,
)
def get_semantic_identity(
    corpus_id: str,
    run_id: str | None = None,
    session: Session = Depends(get_session),
) -> dict:
    try:
        return SemanticIdentityService(session).payload(corpus_id, run_id=run_id)
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@router.post(
    "/corpora/{corpus_id}/semantic-identity/proposition-clusters/{cluster_id}/split",
    status_code=201,
    response_model=AnalysisPayloadResponse,
)
def split_proposition_cluster(
    corpus_id: str,
    cluster_id: str,
    payload: SemanticClusterSplitCreate,
    session: Session = Depends(get_session),
) -> dict:
    try:
        service = SemanticIdentityService(session)
        run, created = service.split_proposition_cluster(
            corpus_id,
            cluster_id,
            reviewer=payload.reviewer,
            rationale=payload.rationale,
            partitions=payload.partitions,
            contesting_review_id=payload.contesting_review_id,
        )
        result = service.payload(corpus_id, run_id=run.id)
        result["split_result"] = {
            "predecessor_cluster_id": cluster_id,
            "created_cluster_ids": [item.id for item in created],
        }
        return result
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@router.post(
    "/corpora/{corpus_id}/semantic-identity/concept-clusters/{cluster_id}/split",
    status_code=201,
    response_model=AnalysisPayloadResponse,
)
def split_concept_cluster(
    corpus_id: str,
    cluster_id: str,
    payload: SemanticClusterSplitCreate,
    session: Session = Depends(get_session),
) -> dict:
    try:
        service = SemanticIdentityService(session)
        run, created = service.split_concept_cluster(
            corpus_id,
            cluster_id,
            reviewer=payload.reviewer,
            rationale=payload.rationale,
            partitions=payload.partitions,
            contesting_review_id=payload.contesting_review_id,
        )
        result = service.payload(corpus_id, run_id=run.id)
        result["split_result"] = {
            "predecessor_cluster_id": cluster_id,
            "created_cluster_ids": [item.id for item in created],
        }
        return result
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@router.post("/semantic-identity/candidates/{candidate_id}/reviews", status_code=201)
def review_semantic_identity_candidate(
    candidate_id: str,
    payload: SemanticIdentityReviewCreate,
    session: Session = Depends(get_session),
) -> dict:
    try:
        review = SemanticIdentityService(session).review_candidate(
            candidate_id,
            reviewer=payload.reviewer,
            decision=payload.decision,
            relation_type=payload.relation_type,
            evidence=payload.evidence,
        )
        return {
            "id": review.id,
            "candidate_id": review.candidate_id,
            "review_sequence": review.review_sequence,
            "reviewer": review.reviewer,
            "decision": review.decision,
            "relation_type": review.relation_type,
            "evidence": review.evidence,
            "reviewed_at": review.reviewed_at,
        }
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@router.post(
    "/corpora/{corpus_id}/stance-trajectory-runs",
    status_code=201,
    response_model=AnalysisPayloadResponse,
)
def create_stance_trajectory_run(
    corpus_id: str,
    payload: StanceTrajectoryRunCreate | None = None,
    session: Session = Depends(get_session),
) -> dict:
    try:
        specification = payload or StanceTrajectoryRunCreate()
        service = StanceTrajectoryService(session)
        artifact = service.create(
            corpus_id,
            snapshot_id=specification.snapshot_id,
            foundation_run_id=specification.foundation_run_id,
            semantic_identity_run_id=specification.semantic_identity_run_id,
            time_support_seconds=specification.time_support_seconds,
            carry_forward_policy=specification.carry_forward_policy,
        )
        return service.payload(corpus_id, run_id=artifact.run_id)
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@router.get(
    "/corpora/{corpus_id}/stance-trajectories",
    response_model=AnalysisPayloadResponse,
)
def get_stance_trajectories(
    corpus_id: str,
    run_id: str | None = None,
    session: Session = Depends(get_session),
) -> dict:
    try:
        return StanceTrajectoryService(session).payload(corpus_id, run_id=run_id)
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@router.post(
    "/corpora/{corpus_id}/outcome-runs",
    status_code=201,
    response_model=AnalysisPayloadResponse,
)
def create_outcome_run(
    corpus_id: str,
    payload: OutcomeRunCreate | None = None,
    session: Session = Depends(get_session),
) -> dict:
    try:
        specification = payload or OutcomeRunCreate()
        service = OutcomeService(session)
        run = service.create(
            corpus_id,
            snapshot_id=specification.snapshot_id,
            segmentation_run_id=specification.segmentation_run_id,
            foundation_run_id=specification.foundation_run_id,
            semantic_identity_run_id=specification.semantic_identity_run_id,
        )
        return service.payload(corpus_id, run_id=run.id)
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@router.get(
    "/corpora/{corpus_id}/outcomes/runs",
    response_model=list[DomainAnalysisRunSummaryRead],
)
def list_outcome_runs(
    corpus_id: str,
    session: Session = Depends(get_session),
) -> list[dict]:
    try:
        return OutcomeService(session).list_runs(corpus_id)
    except LookupError as error:
        raise HTTPException(404, str(error)) from error


@router.get(
    "/corpora/{corpus_id}/outcomes",
    response_model=AnalysisPayloadResponse,
)
def get_outcomes(
    corpus_id: str,
    run_id: str | None = None,
    session: Session = Depends(get_session),
) -> dict:
    try:
        return OutcomeService(session).payload(corpus_id, run_id=run_id)
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@router.post(
    "/corpora/{corpus_id}/knowledge-flow-runs",
    status_code=201,
    response_model=AnalysisPayloadResponse,
)
def create_knowledge_flow_run(
    corpus_id: str,
    payload: KnowledgeFlowRunCreate | None = None,
    session: Session = Depends(get_session),
) -> dict:
    try:
        specification = payload or KnowledgeFlowRunCreate()
        service = KnowledgeFlowService(session)
        run = service.create(
            corpus_id,
            snapshot_id=specification.snapshot_id,
            segmentation_run_id=specification.segmentation_run_id,
            semantic_identity_run_id=specification.semantic_identity_run_id,
            outcome_run_id=specification.outcome_run_id,
        )
        return service.payload(corpus_id, run_id=run.id)
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@router.get(
    "/corpora/{corpus_id}/knowledge-flow/runs",
    response_model=list[DomainAnalysisRunSummaryRead],
)
def list_knowledge_flow_runs(
    corpus_id: str,
    session: Session = Depends(get_session),
) -> list[dict]:
    try:
        return KnowledgeFlowService(session).list_runs(corpus_id)
    except LookupError as error:
        raise HTTPException(404, str(error)) from error


@router.get(
    "/corpora/{corpus_id}/knowledge-flow",
    response_model=AnalysisPayloadResponse,
)
def get_knowledge_flow(
    corpus_id: str,
    run_id: str | None = None,
    session: Session = Depends(get_session),
) -> dict:
    try:
        return KnowledgeFlowService(session).payload(corpus_id, run_id=run_id)
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@router.post(
    "/corpora/{corpus_id}/knowledge-events",
    status_code=201,
    response_model=AnalysisPayloadResponse,
)
def create_knowledge_event(
    corpus_id: str,
    payload: KnowledgeEventCreate,
    session: Session = Depends(get_session),
) -> dict:
    try:
        service = KnowledgeFlowService(session)
        service.create_manual_event(
            corpus_id,
            run_id=payload.run_id,
            event_type=payload.event_type,
            subject_scope=payload.subject_scope,
            subject_id=payload.subject_id,
            reviewer=payload.reviewer,
            review_state=payload.review_state,
            actor_id=payload.actor_id,
            source_participant_id=payload.source_participant_id,
            recipient_id=payload.recipient_id,
            source_revision_id=payload.source_revision_id,
            source_start_codepoint=payload.source_start_codepoint,
            source_end_codepoint=payload.source_end_codepoint,
            decision_outcome_object_id=payload.decision_outcome_object_id,
            event_at=payload.event_at,
            exposure_level=payload.exposure_level,
            exposure_basis=payload.exposure_basis,
            evidence=payload.evidence,
            uncertainty=payload.uncertainty,
            alternatives=payload.alternatives,
        )
        return service.payload(corpus_id, run_id=payload.run_id)
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@router.post(
    "/corpora/{corpus_id}/outcomes/objects",
    status_code=201,
    response_model=AnalysisPayloadResponse,
)
def create_outcome_object(
    corpus_id: str,
    payload: OutcomeObjectCreate,
    session: Session = Depends(get_session),
) -> dict:
    try:
        service = OutcomeService(session)
        service.create_manual_object(
            corpus_id,
            run_id=payload.run_id,
            object_type=payload.object_type,
            source_revision_id=payload.source_revision_id,
            start_codepoint=payload.start_codepoint,
            end_codepoint=payload.end_codepoint,
            initial_status=payload.initial_status,
            reviewer=payload.reviewer,
            proposition_id=payload.proposition_id,
            participant_roles=[item.model_dump() for item in payload.participants],
            occurred_at=payload.occurred_at,
            evidence=payload.evidence,
            alternatives=payload.alternatives,
        )
        return service.payload(corpus_id, run_id=payload.run_id)
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@router.post("/outcomes/{outcome_object_id}/events", status_code=201)
def append_outcome_event(
    outcome_object_id: str,
    payload: OutcomeEventCreate,
    session: Session = Depends(get_session),
) -> dict:
    try:
        event = OutcomeService(session).append_event(
            outcome_object_id,
            status=payload.status,
            reviewer=payload.reviewer,
            review_state=payload.review_state,
            occurred_at=payload.occurred_at,
            source_revision_id=payload.source_revision_id,
            proposition_id=payload.proposition_id,
            actor_id=payload.actor_id,
            evidence=payload.evidence,
            alternatives=payload.alternatives,
        )
        return {
            "id": event.id,
            "outcome_object_id": event.outcome_object_id,
            "sequence": event.sequence,
            "status": event.status,
            "observation_state": event.observation_state,
            "occurred_at": event.occurred_at,
            "observed_at": event.observed_at,
            "endpoint": event.endpoint,
            "review": event.review,
            "evidence": event.evidence,
            "alternatives": event.alternatives,
        }
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@router.post("/episodes/{episode_id}/goals", status_code=201)
def append_episode_goal(
    episode_id: str,
    payload: EpisodeGoalCreate,
    session: Session = Depends(get_session),
) -> dict:
    try:
        goal = OutcomeService(session).append_episode_goal(
            episode_id,
            goal=payload.goal,
            action=payload.action,
            basis=payload.basis,
            reviewer=payload.reviewer,
            occurred_at=payload.occurred_at,
            producer=payload.producer,
            evidence=payload.evidence,
            alternatives=payload.alternatives,
        )
        return {
            "id": goal.id,
            "episode_id": goal.episode_id,
            "sequence": goal.sequence,
            "goal": goal.goal,
            "action": goal.action,
            "basis": goal.basis,
            "occurred_at": goal.occurred_at,
            "observed_at": goal.observed_at,
            "producer": goal.producer,
            "review": goal.review,
            "evidence": goal.evidence,
            "alternatives": goal.alternatives,
        }
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@router.post(
    "/corpora/{corpus_id}/interaction-dynamics",
    status_code=201,
    response_model=MeasurementAnalysisPayloadResponse,
)
def build_interaction_dynamics(
    corpus_id: str,
    payload: InteractionDynamicsRunCreate | None = None,
    session: Session = Depends(get_session),
) -> dict:
    try:
        service = InteractionDynamicsService(session)
        specification = payload or InteractionDynamicsRunCreate()
        run = service.create(
            corpus_id,
            snapshot_id=specification.snapshot_id,
            segmentation_run_id=specification.segmentation_run_id,
            opportunity_set_id=specification.opportunity_set_id,
            foundation_run_id=specification.foundation_run_id,
            conversation_graph_run_id=specification.conversation_graph_run_id,
        )
        return service.result(corpus_id, run_id=run.id)
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@router.get(
    "/corpora/{corpus_id}/interaction-dynamics",
    response_model=MeasurementAnalysisPayloadResponse,
)
def get_interaction_dynamics(
    corpus_id: str,
    run_id: str | None = None,
    snapshot_id: str | None = None,
    session: Session = Depends(get_session),
) -> dict:
    try:
        return InteractionDynamicsService(session).result(
            corpus_id, run_id=run_id, snapshot_id=snapshot_id
        )
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@router.post(
    "/corpora/{corpus_id}/semantic-state", status_code=201, response_model=AnalysisPayloadResponse
)
def build_semantic_state(
    corpus_id: str,
    payload: SemanticStateRunCreate | None = None,
    session: Session = Depends(get_session),
) -> dict:
    try:
        specification = payload or SemanticStateRunCreate()
        artifact = SemanticStateService(session).build(
            corpus_id,
            snapshot_id=specification.snapshot_id,
            segmentation_run_id=specification.segmentation_run_id,
            feature_requirement=specification.feature_requirement(),
            prediction_time=specification.prediction_time,
            semantic_window_recovery_report_id=(
                specification.semantic_window_recovery_report_id
            ),
            latent_state_recovery_report_id=specification.latent_state_recovery_report_id,
            window_sensitivity=specification.window_sensitivity.model_dump(mode="json"),
        )
        return _artifact_response(artifact, session)
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@router.get("/corpora/{corpus_id}/semantic-state", response_model=AnalysisPayloadResponse)
def get_semantic_state(
    corpus_id: str,
    artifact_id: str | None = None,
    run_id: str | None = None,
    session: Session = Depends(get_session),
) -> dict:
    if session.get(Corpus, corpus_id) is None:
        raise HTTPException(404, "corpus not found")
    artifact = SemanticStateService(session).latest(
        corpus_id, artifact_id=artifact_id, run_id=run_id
    )
    if artifact is None:
        raise HTTPException(404, "semantic state has not been built")
    return _artifact_response(artifact, session)


@router.post(
    "/corpora/{corpus_id}/network-sequence", status_code=201, response_model=AnalysisPayloadResponse
)
def build_network_sequence(
    corpus_id: str,
    payload: NetworkSequenceRunCreate | None = None,
    session: Session = Depends(get_session),
) -> dict:
    try:
        artifact = NetworkSequenceService(session).build(
            corpus_id,
            snapshot_id=payload.snapshot_id if payload is not None else None,
            segmentation_run_id=(payload.segmentation_run_id if payload is not None else None),
            community_lineage_recovery_report_id=(
                payload.community_lineage_recovery_report_id if payload is not None else None
            ),
        )
        return _artifact_response(artifact, session)
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@router.get("/corpora/{corpus_id}/network-sequence", response_model=AnalysisPayloadResponse)
def get_network_sequence(
    corpus_id: str,
    snapshot_id: str | None = None,
    artifact_id: str | None = None,
    run_id: str | None = None,
    session: Session = Depends(get_session),
) -> dict:
    if session.get(Corpus, corpus_id) is None:
        raise HTTPException(404, "corpus not found")
    try:
        artifact = NetworkSequenceService(session).latest(
            corpus_id, snapshot_id=snapshot_id, artifact_id=artifact_id, run_id=run_id
        )
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    if artifact is None:
        raise HTTPException(404, "network and sequence dynamics have not been built")
    return _artifact_response(artifact, session)


@router.post(
    "/corpora/{corpus_id}/statistical-synthesis",
    status_code=201,
    response_model=AnalysisPayloadResponse,
)
def build_statistical_synthesis(
    corpus_id: str,
    payload: StatisticalSynthesisRunCreate | None = None,
    session: Session = Depends(get_session),
) -> dict:
    try:
        specification = payload or StatisticalSynthesisRunCreate()
        artifact = StatisticalSynthesisService(session).build(
            corpus_id,
            snapshot_id=specification.snapshot_id,
            opportunity_set_id=specification.opportunity_set_id,
        )
        return _artifact_response(artifact, session)
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@router.get("/corpora/{corpus_id}/statistical-synthesis", response_model=AnalysisPayloadResponse)
def get_statistical_synthesis(
    corpus_id: str,
    snapshot_id: str | None = None,
    artifact_id: str | None = None,
    run_id: str | None = None,
    session: Session = Depends(get_session),
) -> dict:
    if session.get(Corpus, corpus_id) is None:
        raise HTTPException(404, "corpus not found")
    try:
        artifact = StatisticalSynthesisService(session).latest(
            corpus_id, snapshot_id=snapshot_id, artifact_id=artifact_id, run_id=run_id
        )
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    if artifact is None:
        raise HTTPException(404, "statistical synthesis has not been built")
    return _artifact_response(artifact, session)


@router.post(
    "/corpora/{corpus_id}/experimental-dynamics",
    status_code=201,
    response_model=AnalysisPayloadResponse,
)
def build_experimental_dynamics(
    corpus_id: str,
    payload: ExperimentalDynamicsRunCreate | None = None,
    session: Session = Depends(get_session),
) -> dict:
    try:
        specification = payload or ExperimentalDynamicsRunCreate()
        artifact = ExperimentalDynamicsService(session).build(
            corpus_id,
            snapshot_id=specification.snapshot_id,
        )
        return _artifact_response(artifact, session)
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@router.get("/corpora/{corpus_id}/experimental-dynamics", response_model=AnalysisPayloadResponse)
def get_experimental_dynamics(
    corpus_id: str,
    snapshot_id: str | None = None,
    artifact_id: str | None = None,
    run_id: str | None = None,
    session: Session = Depends(get_session),
) -> dict:
    if session.get(Corpus, corpus_id) is None:
        raise HTTPException(404, "corpus not found")
    try:
        artifact = ExperimentalDynamicsService(session).latest(
            corpus_id, snapshot_id=snapshot_id, artifact_id=artifact_id, run_id=run_id
        )
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    if artifact is None:
        raise HTTPException(404, "experimental information and affect dynamics have not been built")
    return _artifact_response(artifact, session)


@router.get("/corpora/{corpus_id}/observatory", response_model=AnalysisPayloadResponse)
def get_observatory(
    corpus_id: str,
    snapshot_id: str | None = None,
    artifact_id: str | None = None,
    run_id: str | None = None,
    session: Session = Depends(get_session),
) -> dict:
    if session.get(Corpus, corpus_id) is None:
        raise HTTPException(404, "corpus not found")
    try:
        artifact = ObservatoryBuilder(session).latest(
            corpus_id, snapshot_id=snapshot_id, artifact_id=artifact_id, run_id=run_id
        )
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    if artifact is None:
        raise HTTPException(404, "observatory overview has not been built")
    return {
        **_artifact_response(artifact, session),
        "run_id": artifact.run_id,
    }


@router.post(
    "/corpora/{corpus_id}/observatory", status_code=201, response_model=AnalysisPayloadResponse
)
def build_observatory(
    corpus_id: str,
    payload: ObservatoryRunCreate | None = None,
    session: Session = Depends(get_session),
) -> dict:
    try:
        specification = payload or ObservatoryRunCreate()
        artifact = ObservatoryBuilder(session).build(
            corpus_id,
            snapshot_id=specification.snapshot_id,
            force=specification.force,
        )
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    return {
        **_artifact_response(artifact, session),
        "run_id": artifact.run_id,
    }


@router.get("/participants/{participant_id}/identity")
def get_participant_identity(
    participant_id: str,
    session: Session = Depends(get_session),
) -> dict:
    try:
        return ParticipantIdentityService(session).profile(participant_id)
    except LookupError as error:
        raise HTTPException(404, str(error)) from error


@router.get("/corpora/{corpus_id}/episode-microscope")
def get_episode_microscope(
    corpus_id: str,
    message_id: str,
    session: Session = Depends(get_session),
) -> dict:
    try:
        return EpisodeMicroscopeService(session).inspect(corpus_id, message_id)
    except LookupError as error:
        raise HTTPException(404, str(error)) from error


@router.get("/corpora/{corpus_id}/messages", response_model=list[MessageListItem])
def list_messages(
    corpus_id: str,
    snapshot_id: str | None = None,
    limit: int = 200,
    session: Session = Depends(get_session),
) -> list[MessageListItem]:
    if session.get(Corpus, corpus_id) is None:
        raise HTTPException(404, "corpus not found")
    try:
        return WorkspaceService(session).messages(corpus_id, snapshot_id=snapshot_id, limit=limit)
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@router.get("/corpora/{corpus_id}/search")
def search_corpus(
    corpus_id: str,
    q: str,
    limit: int = 20,
    participant_id: str | None = None,
    snapshot_id: str | None = None,
    session: Session = Depends(get_session),
) -> dict:
    if session.get(Corpus, corpus_id) is None:
        raise HTTPException(404, "corpus not found")
    try:
        trace, hits = HybridRetriever(session).search(
            corpus_id,
            q,
            limit=min(max(limit, 1), 100),
            participant_id=participant_id,
            snapshot_id=snapshot_id,
        )
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    return {
        "trace_id": trace.id,
        "coverage": trace.coverage,
        "hits": [hit.as_dict() for hit in hits],
    }


@router.post(
    "/corpora/{corpus_id}/archive-search",
    response_model=ArchiveSearchResponse,
)
def search_corpus_archive(
    corpus_id: str,
    payload: ArchiveSearchRequest,
    session: Session = Depends(get_session),
) -> ArchiveSearchResponse:
    if session.get(Corpus, corpus_id) is None:
        raise HTTPException(404, "corpus not found")
    try:
        page = ArchiveSearchService(session).search_page(
            corpus_id,
            payload.query,
            mode=payload.mode,
            limit=payload.limit,
            candidate_cap=payload.candidate_cap,
            participant_id=payload.participant_id,
            conversation_id=payload.conversation_id,
            date_from=payload.date_from,
            date_to_exclusive=payload.date_to_exclusive,
            snapshot_id=payload.snapshot_id,
            cursor=payload.cursor,
            preview=payload.preview,
        )
    except ArchiveSearchRestartRequired as error:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "search_restart_required",
                "message": str(error),
            },
        ) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    return ArchiveSearchResponse(
        trace_id=page.trace.id if page.trace is not None else None,
        snapshot_id=page.snapshot_id,
        snapshot_manifest_hash=page.snapshot_manifest_hash,
        status=page.status,
        status_message=page.status_message,
        effective_mode=page.effective_mode,
        strategy=page.strategy,
        policy_version=page.policy_version,
        normalization_policy=page.normalization_policy,
        index_status=page.index_status,
        scan_order=page.scan_order,
        snapshot_message_count=page.snapshot_message_count,
        indexed_revision_count=page.indexed_revision_count,
        scanned_message_count=page.scanned_message_count,
        scan_complete=page.scan_complete,
        candidate_count=page.candidate_count,
        lexical_candidate_count=page.lexical_candidate_count,
        phrase_candidate_count=page.phrase_candidate_count,
        candidate_set_complete=page.candidate_set_complete,
        truncation_reasons=page.truncation_reasons,
        warnings=page.warnings,
        bounds=ArchiveSearchBoundsRead(
            lexical_candidate_cap=page.candidate_cap,
            phrase_candidate_cap=page.phrase_cap,
            scan_cap=page.scan_cap,
        ),
        filters=ArchiveSearchFiltersRead(**page.filters),
        has_more=page.has_more,
        next_cursor=page.next_cursor,
        page_size=page.page_size,
        hits=[
            ArchiveSearchHitRead(
                message_id=hit.message_id,
                revision_id=hit.revision_id,
                conversation_id=hit.conversation_id,
                sender_id=hit.sender_id,
                sender_name=hit.sender_name,
                sender_initials=hit.sender_initials,
                sender_identity_status=hit.sender_identity_status,
                sent_at=hit.sent_at,
                text=hit.text,
                score=hit.lexical_score,
                exact_match=hit.exact_match,
                match_spans=[
                    ArchiveSearchMatchSpanRead(
                        start_codepoint=span.start_codepoint,
                        end_codepoint=span.end_codepoint,
                        start_utf16=span.start_utf16,
                        end_utf16=span.end_utf16,
                        exact_text=span.exact_text,
                        exact_text_hash=span.exact_text_hash,
                    )
                    for span in hit.match_spans
                ],
            )
            for hit in page.hits
        ],
    )


@router.get(
    "/corpora/{corpus_id}/archive-search/facets",
    response_model=ArchiveSearchFacetsResponse,
)
def get_archive_search_facets(
    corpus_id: str,
    request: Request,
    snapshot_id: str | None = None,
    session: Session = Depends(get_session),
) -> Any:
    if session.get(Corpus, corpus_id) is None:
        raise HTTPException(404, "corpus not found")
    try:
        spec = ArchiveSearchService(session).facets_cache_spec(
            corpus_id, snapshot_id=snapshot_id
        )
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    return serve_conditional_json(request, spec)


@router.get(
    "/corpora/{corpus_id}/archive-search/traces/{trace_id}",
    response_model=ArchiveSearchTraceSummaryRead,
)
def get_archive_search_trace(
    corpus_id: str,
    trace_id: str,
    session: Session = Depends(get_session),
) -> ArchiveSearchTraceSummaryRead:
    if session.get(Corpus, corpus_id) is None:
        raise HTTPException(404, "corpus not found")
    trace = session.get(RetrievalTrace, trace_id)
    if trace is None or trace.corpus_id != corpus_id:
        raise HTTPException(404, "retrieval trace not found")
    return ArchiveSearchTraceSummaryRead(
        trace_id=trace.id,
        corpus_id=trace.corpus_id,
        snapshot_id=trace.snapshot_id,
        snapshot_identity_status=trace.snapshot_identity_status,
        strategy=trace.strategy,
        query=trace.query,
        filters=trace.filters,
        candidate_count=trace.candidate_count,
        returned_count=trace.returned_count,
        coverage=trace.coverage,
        result_refs=trace.result_refs,
        created_at=trace.created_at,
    )


@router.get("/messages/{message_id}/microscope", response_model=MicroscopeResponse)
def get_microscope(message_id: str, session: Session = Depends(get_session)) -> MicroscopeResponse:
    try:
        return WorkspaceService(session).microscope(message_id)
    except LookupError as error:
        raise HTTPException(404, str(error)) from error


@router.get(
    "/corpora/{corpus_id}/snapshots/{snapshot_id}/messages/{message_id}/microscope",
    response_model=MicroscopeResponse,
)
def get_scoped_microscope(
    corpus_id: str,
    snapshot_id: str,
    message_id: str,
    revision_id: str | None = None,
    session: Session = Depends(get_session),
) -> MicroscopeResponse:
    try:
        return WorkspaceService(session).microscope(
            message_id,
            corpus_id=corpus_id,
            snapshot_id=snapshot_id,
            revision_id=revision_id,
        )
    except SourceRevisionMismatchError as error:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "revision_snapshot_mismatch",
                "message": str(error),
            },
        ) from error
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@router.post(
    "/corpora/{corpus_id}/snapshots/{snapshot_id}/revisions/lookup",
    response_model=RevisionLookupResponse,
)
def lookup_snapshot_revisions(
    corpus_id: str,
    snapshot_id: str,
    payload: RevisionLookupRequest,
    session: Session = Depends(get_session),
) -> RevisionLookupResponse:
    try:
        return SourceReaderService(session).lookup_revisions(
            corpus_id, snapshot_id, payload.revision_ids
        )
    except LookupError as error:
        raise HTTPException(404, str(error)) from error


@router.get(
    "/corpora/{corpus_id}/snapshots/{snapshot_id}/messages/{message_id}/source",
    response_model=ScopedSourceResponse,
)
def get_scoped_source(
    corpus_id: str,
    snapshot_id: str,
    message_id: str,
    revision_id: str | None = None,
    conversation_id: str | None = None,
    start_codepoint: int | None = None,
    end_codepoint: int | None = None,
    span_hash: str | None = None,
    context_before: int = 3,
    context_after: int = 3,
    session: Session = Depends(get_session),
) -> ScopedSourceResponse:
    try:
        return SourceReaderService(session).read_scoped_source(
            corpus_id,
            snapshot_id,
            message_id,
            revision_id=revision_id,
            conversation_id=conversation_id,
            start_codepoint=start_codepoint,
            end_codepoint=end_codepoint,
            span_hash=span_hash,
            context_before=context_before,
            context_after=context_after,
        )
    except SourceRevisionMismatchError as error:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "revision_snapshot_mismatch",
                "message": str(error),
            },
        ) from error
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@router.get("/bootstrap", response_model=BootstrapResponse)
def get_bootstrap(
    request: Request,
    response: Response,
    corpus_id: str | None = None,
    session: Session = Depends(get_session),
) -> Any:
    payload = WorkspaceService(session).bootstrap(corpus_id)
    etag_parts = (
        payload.status,
        corpus_id or "",
        payload.corpus.id if payload.corpus else "",
        [(c.id, c.name, c.message_count) for c in payload.corpora],
        [(s.id, s.manifest_hash, s.label) for s in payload.snapshots],
        payload.selected_message_id or "",
        payload.run.id if payload.run else "",
        payload.run.status if payload.run else "",
        payload.overview,
        payload.read_epochs,
    )
    return apply_etag_or_304(
        request,
        response,
        payload=payload,
        namespace="bootstrap-v1",
        etag_parts=etag_parts,
    )


@router.get("/workspace", response_model=WorkspaceResponse)
def get_workspace(
    corpus_id: str | None = None, session: Session = Depends(get_session)
) -> WorkspaceResponse:
    try:
        return WorkspaceService(session).workspace(corpus_id)
    except LookupError as error:
        raise HTTPException(404, str(error)) from error


@router.get("/runs", response_model=list[RunRead])
def list_runs(
    snapshot_id: str | None = None,
    session: Session = Depends(get_session),
) -> list[AnalysisRun]:
    statement = (
        select(AnalysisRun)
        .where(AnalysisRun.run_type != "reference-drift-repeat")
        .order_by(AnalysisRun.created_at.desc())
    )
    if snapshot_id is not None:
        statement = statement.where(AnalysisRun.snapshot_id == snapshot_id)
    return list(session.scalars(statement))


@router.get("/codebooks")
def list_codebooks(session: Session = Depends(get_session)) -> list[dict]:
    releases = session.execute(
        select(CodebookRelease, CodebookArtifact)
        .join(CodebookArtifact, CodebookArtifact.content_hash == CodebookRelease.artifact_hash)
        .order_by(CodebookRelease.language, CodebookRelease.codebook_key)
    ).all()
    return [
        {
            "id": release.id,
            "key": release.codebook_key,
            "version": release.semantic_version,
            "language": release.language,
            "validated": release.validated,
            "content_hash": release.artifact_hash,
            "content": yaml.safe_load(artifact.content),
        }
        for release, artifact in releases
    ]


@router.get("/codebooks/{codebook_key}/compare")
def compare_codebooks(
    codebook_key: str,
    left: str,
    right: str,
    session: Session = Depends(get_session),
) -> dict:
    releases = session.execute(
        select(CodebookRelease, CodebookArtifact)
        .join(CodebookArtifact, CodebookArtifact.content_hash == CodebookRelease.artifact_hash)
        .where(
            CodebookRelease.codebook_key == codebook_key,
            CodebookRelease.semantic_version.in_([left, right]),
        )
    ).all()
    by_version = {
        release.semantic_version: (release, yaml.safe_load(artifact.content))
        for release, artifact in releases
    }
    if left not in by_version or right not in by_version:
        raise HTTPException(404, "one or both codebook releases were not found")
    left_release, left_content = by_version[left]
    right_release, right_content = by_version[right]
    left_labels = left_content.get("labels", {})
    right_labels = right_content.get("labels", {})
    dimensions = sorted(set(left_labels) | set(right_labels))
    changes = []
    for dimension in dimensions:
        before = left_labels.get(dimension, {})
        after = right_labels.get(dimension, {})
        changes.append(
            {
                "dimension": dimension,
                "added": sorted(set(after) - set(before)),
                "removed": sorted(set(before) - set(after)),
                "changed": sorted(
                    label for label in set(before) & set(after) if before[label] != after[label]
                ),
            }
        )
    return {
        "codebook_key": codebook_key,
        "left": {"version": left, "artifact_hash": left_release.artifact_hash},
        "right": {"version": right, "artifact_hash": right_release.artifact_hash},
        "changes": changes,
    }


@router.post("/annotation-sets", response_model=AnnotationSetRead, status_code=201)
def create_annotation_set(
    payload: AnnotationSetCreate, session: Session = Depends(get_session)
) -> AnnotationSet:
    try:
        return AnnotationWorkbenchService(session).create_set(
            **payload.model_dump(),
            split_policy_required=True,
        )
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@router.post(
    "/corpora/{corpus_id}/reference-pilot",
    response_model=AnnotationSetRead,
    status_code=201,
)
def create_reference_pilot(
    corpus_id: str, session: Session = Depends(get_session)
) -> AnnotationSet:
    try:
        return AnnotationWorkbenchService(session).create_reference_pilot(corpus_id)
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@router.post(
    "/corpora/{corpus_id}/conversation-graph-reference",
    response_model=AnnotationSetRead,
    status_code=201,
)
def create_conversation_graph_reference(
    corpus_id: str, session: Session = Depends(get_session)
) -> AnnotationSet:
    try:
        return AnnotationWorkbenchService(session).create_conversation_graph_reference(corpus_id)
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@router.get("/corpora/{corpus_id}/annotation-sets", response_model=list[AnnotationSetRead])
def list_annotation_sets(
    corpus_id: str, session: Session = Depends(get_session)
) -> list[AnnotationSet]:
    annotation_sets = list(
        session.scalars(
            select(AnnotationSet)
            .where(AnnotationSet.corpus_id == corpus_id)
            .order_by(AnnotationSet.created_at.desc())
        )
    )
    return [
        annotation_set
        for annotation_set in annotation_sets
        if not annotation_set.sampling_spec.get("hidden_from_reference_listing")
    ]


@router.get(
    "/annotation-sets/{annotation_set_id}/split-unit-policies",
    response_model=list[SplitUnitPolicyRead],
)
def list_split_unit_policies(
    annotation_set_id: str,
    session: Session = Depends(get_session),
) -> list[SplitUnitPolicy]:
    if session.get(AnnotationSet, annotation_set_id) is None:
        raise HTTPException(404, "annotation set not found")
    return list(
        session.scalars(
            select(SplitUnitPolicy)
            .where(SplitUnitPolicy.annotation_set_id == annotation_set_id)
            .order_by(SplitUnitPolicy.task)
        )
    )


@router.post(
    "/annotation-sets/{annotation_set_id}/split-unit-policies",
    response_model=list[SplitUnitPolicyRead],
    status_code=201,
)
def freeze_split_unit_policies(
    annotation_set_id: str,
    payload: SplitUnitPolicyFreezeCreate,
    session: Session = Depends(get_session),
) -> list[SplitUnitPolicy]:
    try:
        return AnnotationWorkbenchService(session).freeze_split_unit_policies(
            annotation_set_id,
            [policy.model_dump() for policy in payload.policies],
        )
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@router.post(
    "/annotation-sets/{annotation_set_id}/split-unit-policies/inherited-snapshot",
    response_model=list[SplitUnitPolicyRead],
    status_code=201,
)
def snapshot_inherited_split_unit_policies(
    annotation_set_id: str,
    session: Session = Depends(get_session),
) -> list[SplitUnitPolicy]:
    try:
        return AnnotationWorkbenchService(session).snapshot_inherited_split_unit_policies(
            annotation_set_id
        )
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@router.get("/annotation-sets/{annotation_set_id}/units")
def list_annotation_units(
    annotation_set_id: str,
    after_ordinal: int = -1,
    limit: int = 50,
    session: Session = Depends(get_session),
) -> dict:
    try:
        units = AnnotationWorkbenchService(session).list_units(
            annotation_set_id, after_ordinal=after_ordinal, limit=limit
        )
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    return {"items": units, "next_ordinal": units[-1]["ordinal"] if units else None}


@router.get("/annotation-sets/{annotation_set_id}/statistics")
def annotation_set_statistics(
    annotation_set_id: str,
    session: Session = Depends(get_session),
) -> dict:
    try:
        return AnnotationWorkbenchService(session).statistics(annotation_set_id)
    except LookupError as error:
        raise HTTPException(404, str(error)) from error


@router.get("/annotation-sets/{annotation_set_id}/reference-drift-protocols")
def list_reference_drift_protocols(
    annotation_set_id: str,
    session: Session = Depends(get_session),
) -> list[dict]:
    _visible_annotation_set_or_404(session, annotation_set_id)
    workbench = AnnotationWorkbenchService(session)
    protocols = list(
        session.scalars(
            select(ReferenceDriftProtocol)
            .where(ReferenceDriftProtocol.source_annotation_set_id == annotation_set_id)
            .order_by(
                ReferenceDriftProtocol.created_at.desc(),
                ReferenceDriftProtocol.id.desc(),
            )
        )
    )
    return [
        {
            **_reference_drift_protocol_response(protocol).model_dump(mode="json"),
            "summary": workbench.reference_drift_summary(protocol.id),
        }
        for protocol in protocols
    ]


@router.post(
    "/annotation-sets/{annotation_set_id}/reference-drift-protocols",
    response_model=ReferenceDriftProtocolRead,
    status_code=201,
)
def create_reference_drift_protocol(
    annotation_set_id: str,
    payload: ReferenceDriftProtocolCreate,
    session: Session = Depends(get_session),
) -> ReferenceDriftProtocolRead:
    try:
        protocol = AnnotationWorkbenchService(session).create_reference_drift_protocol(
            annotation_set_id,
            **payload.model_dump(),
        )
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    return _reference_drift_protocol_response(protocol)


@router.get("/annotation-sets/{annotation_set_id}/blind-queue/next")
def next_blind_reference_item(
    annotation_set_id: str,
    annotator: str,
    session: Session = Depends(get_session),
) -> dict | None:
    try:
        return AnnotationWorkbenchService(session).next_blind_reference_item(
            annotation_set_id,
            annotator=annotator,
        )
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@router.post("/reference-drift-protocols/{protocol_id}/advance")
def advance_reference_drift_protocol(
    protocol_id: str,
    session: Session = Depends(get_session),
) -> dict:
    try:
        return AnnotationWorkbenchService(session).advance_reference_drift_protocol(protocol_id)
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@router.get(
    "/reference-drift-protocols/{protocol_id}/pairs/{repeated_judgment_id}"
)
def reference_drift_pair(
    protocol_id: str,
    repeated_judgment_id: str,
    session: Session = Depends(get_session),
) -> dict:
    try:
        return AnnotationWorkbenchService(session).reference_drift_pair(
            protocol_id,
            repeated_judgment_id,
        )
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@router.post(
    "/reference-drift-protocols/{protocol_id}/checks/{repeated_judgment_id}"
)
def finalize_reference_drift_check(
    protocol_id: str,
    repeated_judgment_id: str,
    payload: ReferenceDriftCheckFinalize,
    session: Session = Depends(get_session),
) -> dict:
    try:
        check = AnnotationWorkbenchService(session).finalize_reference_drift_check(
            protocol_id,
            repeated_judgment_id,
            disagreement_reason=payload.disagreement_reason,
        )
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    return {
        "id": check.id,
        "protocol_id": check.protocol_id,
        "original_judgment_id": check.original_judgment_id,
        "repeated_judgment_id": check.repeated_judgment_id,
        "cycle_index": check.cycle_index,
        "scheduled_repeat_after": check.scheduled_repeat_after,
        "scheduled_repeat_before": check.scheduled_repeat_before,
        "washout_period_seconds": check.washout_period_seconds,
        "original_codebook_version": check.original_codebook_version,
        "repeated_codebook_version": check.repeated_codebook_version,
        "original_annotator_identity": check.original_annotator_identity,
        "repeated_annotator_identity": check.repeated_annotator_identity,
        "eligibility_status": check.eligibility_status,
        "exact_match": check.exact_match,
        "endpoint_match": check.endpoint_match,
        "eligibility_reasons": check.eligibility_reasons or [],
        "disagreement_reason": check.disagreement_reason,
        "repeated_submitted_at": check.repeated_submitted_at,
        "content_hash": check.content_hash,
    }


@router.post("/reference-drift-protocols/{protocol_id}/missed-checks")
def record_missed_reference_drift_checks(
    protocol_id: str,
    session: Session = Depends(get_session),
) -> dict:
    try:
        checks = AnnotationWorkbenchService(session).record_missed_reference_drift_checks(
            protocol_id
        )
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    return {
        "created": len(checks),
        "check_ids": [check.id for check in checks],
        "eligibility_status": "INCOMPLETE" if checks else None,
    }


@router.get("/reference-drift-protocols/{protocol_id}/summary")
def reference_drift_summary(
    protocol_id: str,
    session: Session = Depends(get_session),
) -> dict:
    try:
        return AnnotationWorkbenchService(session).reference_drift_summary(protocol_id)
    except LookupError as error:
        raise HTTPException(404, str(error)) from error


@router.get("/annotation-sets/{annotation_set_id}/conversation-graph-evaluation")
def conversation_graph_evaluation(
    annotation_set_id: str,
    run_id: str,
    split: str = "development",
    session: Session = Depends(get_session),
) -> dict:
    try:
        return ConversationGraphService(session).evaluate_reference(
            annotation_set_id,
            run_id,
            split=split,
        )
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@router.get("/annotation-units/{unit_id}/context")
def annotation_unit_context(
    unit_id: str,
    slot: str = "A",
    session: Session = Depends(get_session),
) -> dict:
    try:
        return AnnotationWorkbenchService(session).unit_context(unit_id, slot)
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@router.post("/annotation-units/{unit_id}/judgments/{task}/{slot}")
def submit_task_judgment(
    unit_id: str,
    task: str,
    slot: str,
    payload: TaskJudgmentSubmit,
    session: Session = Depends(get_session),
) -> dict:
    try:
        judgment = AnnotationWorkbenchService(session).submit_task_judgment(
            unit_id,
            task,
            slot,
            status=payload.status,
            annotator=payload.annotator,
            annotations=[
                {
                    "kind": annotation.kind,
                    "value": annotation.value,
                    "spans": [span.model_dump() for span in annotation.spans],
                }
                for annotation in payload.annotations
            ],
        )
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    return {
        "id": judgment.id,
        "task": judgment.task,
        "slot": judgment.slot,
        "stage": judgment.stage,
        "status": judgment.status,
    }


@router.post("/annotation-units/{unit_id}/annotations")
def add_manual_annotation(
    unit_id: str,
    payload: ManualAnnotationCreate,
    session: Session = Depends(get_session),
) -> dict:
    try:
        annotation = AnnotationWorkbenchService(session).add_annotation(
            unit_id,
            kind=payload.kind,
            value=payload.value,
            spans=[span.model_dump() for span in payload.spans],
            annotator=payload.annotator,
            supersedes_annotation_id=payload.supersedes_annotation_id,
        )
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    return {"id": annotation.id, "status": annotation.status}


@router.post("/annotations/{annotation_id}/reviews")
def review_annotation(
    annotation_id: str,
    payload: AnnotationReviewCreate,
    session: Session = Depends(get_session),
) -> dict:
    try:
        review = AnnotationWorkbenchService(session).review(
            annotation_id, decision=payload.decision, reviewer=payload.reviewer
        )
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    return {"id": review.id, "decision": review.decision}


@router.post("/annotation-sets/{annotation_set_id}/freeze", response_model=AnnotationSetRead)
def freeze_annotation_set(
    annotation_set_id: str, session: Session = Depends(get_session)
) -> AnnotationSet:
    try:
        return AnnotationWorkbenchService(session).freeze(annotation_set_id)
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@router.get("/annotation-sets/{annotation_set_id}/export")
def export_annotation_set(annotation_set_id: str, session: Session = Depends(get_session)) -> dict:
    try:
        return AnnotationWorkbenchService(session).export(annotation_set_id)
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@router.get("/annotation-sets/{annotation_set_id}/evaluations/{analysis_run_id}")
def evaluate_analysis_run(
    annotation_set_id: str,
    analysis_run_id: str,
    session: Session = Depends(get_session),
) -> dict:
    try:
        return evaluate_frozen_set(session, annotation_set_id, analysis_run_id)
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@router.get("/annotation-sets/{annotation_set_id}/chronological-manifests")
def list_chronological_manifests(
    annotation_set_id: str,
    session: Session = Depends(get_session),
) -> list[dict]:
    _visible_annotation_set_or_404(session, annotation_set_id)
    manifests = list(
        session.scalars(
            select(ChronologicalEvaluationManifest)
            .where(ChronologicalEvaluationManifest.annotation_set_id == annotation_set_id)
            .order_by(
                ChronologicalEvaluationManifest.created_at.desc(),
                ChronologicalEvaluationManifest.id.desc(),
            )
        )
    )
    manifest_ids = [manifest.id for manifest in manifests]
    results_by_manifest: dict[str, ChronologicalEvaluationResult] = {}
    if manifest_ids:
        for result in session.scalars(
            select(ChronologicalEvaluationResult).where(
                ChronologicalEvaluationResult.manifest_id.in_(manifest_ids)
            )
        ):
            results_by_manifest[result.manifest_id] = result
    payloads: list[dict] = []
    for manifest in manifests:
        evaluated = results_by_manifest.get(manifest.id)
        payloads.append(
            {
                **ChronologicalEvaluationManifestRead.model_validate(manifest).model_dump(
                    mode="json"
                ),
                "latest_result": (
                    {
                        "id": evaluated.id,
                        "content_hash": evaluated.content_hash,
                        "report": evaluated.report,
                    }
                    if evaluated is not None
                    else None
                ),
            }
        )
    return payloads


@router.post(
    "/annotation-sets/{annotation_set_id}/evaluations/{analysis_run_id}/chronological-manifests",
    response_model=ChronologicalEvaluationManifestRead,
    status_code=201,
)
def create_chronological_manifest(
    annotation_set_id: str,
    analysis_run_id: str,
    payload: ChronologicalEvaluationManifestCreate,
    session: Session = Depends(get_session),
) -> ChronologicalEvaluationManifest:
    try:
        return create_chronological_evaluation_manifest(
            session,
            annotation_set_id,
            analysis_run_id,
            split_policy_ids=payload.split_policy_ids,
            slices=[slice_spec.model_dump() for slice_spec in payload.slices],
            minimum_support=payload.minimum_support,
            evaluation_splits=list(payload.evaluation_splits),
            uncertainty_procedure=payload.uncertainty_procedure,
            whole_corpus_holdout_manifest_id=payload.whole_corpus_holdout_manifest_id,
            operating_policy=payload.operating_policy,
        )
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@router.post("/chronological-evaluation-manifests/{manifest_id}/evaluate")
def evaluate_chronological_reference(
    manifest_id: str,
    session: Session = Depends(get_session),
) -> dict:
    try:
        return evaluate_chronological_manifest(session, manifest_id)
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@router.post(
    "/annotation-sets/{annotation_set_id}/evaluations/{analysis_run_id}/promotion-manifests",
    response_model=ReferencePromotionManifestRead,
    status_code=201,
)
def create_reference_promotion_evaluation_manifest(
    annotation_set_id: str,
    analysis_run_id: str,
    payload: ReferencePromotionManifestCreate,
    session: Session = Depends(get_session),
) -> ReferencePromotionManifest:
    try:
        return create_reference_promotion_manifest(
            session,
            annotation_set_id,
            analysis_run_id,
            split_policy_ids=payload.split_policy_ids,
            trained_annotator_identity=payload.trained_annotator_identity,
            trained_annotator_slot=payload.trained_annotator_slot,
            uncertainty_procedure=payload.uncertainty_procedure,
            model_kind=payload.model_kind,
            promotion_scope=payload.promotion_scope,
            operating_policy=payload.operating_policy,
            retrieval_evidence=(
                payload.retrieval_evidence.model_dump()
                if payload.retrieval_evidence is not None
                else None
            ),
        )
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@router.post("/reference-promotion-manifests/{manifest_id}/evaluate")
def evaluate_reference_promotion(
    manifest_id: str,
    session: Session = Depends(get_session),
) -> dict:
    try:
        return evaluate_reference_promotion_manifest(session, manifest_id)
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@router.post("/privacy/preview")
def privacy_preview(policy: PrivacyPolicy, evidence_count: int = 1) -> dict:
    return {
        "policy": policy,
        "allowed": policy != PrivacyPolicy.LOCAL_ONLY,
        "evidence_count": evidence_count,
        "requires_explicit_confirmation": policy != PrivacyPolicy.LOCAL_ONLY,
        "payload_scope": {
            PrivacyPolicy.LOCAL_ONLY: "none",
            PrivacyPolicy.API_PSEUDONYMIZED_MINIMAL: "minimal_pseudonymized_spans",
            PrivacyPolicy.API_RAW_EVIDENCE_ONLY: "minimal_raw_spans",
            PrivacyPolicy.API_SELECTED_EPISODE: "selected_episode",
        }[policy],
    }


@router.post("/research-plans/validate")
def validate_research_plan(plan: AnalysisPlan) -> dict:
    try:
        validated = BoundedPlannerRuntime().validate(plan)
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    return {"status": "valid", "plan": validated.model_dump(mode="json")}


def _handle_investigation_error(error: Exception) -> None:
    if isinstance(error, InvestigationNotFoundError):
        raise HTTPException(404, str(error)) from error
    if isinstance(error, InvestigationConflictError):
        raise HTTPException(
            409, {"code": error.code, "message": error.message}
        ) from error
    if isinstance(error, InvestigationValidationError):
        raise HTTPException(422, str(error)) from error
    raise error


@router.post("/corpora/{corpus_id}/evidence-sets", status_code=201)
def create_evidence_set(
    corpus_id: str,
    payload: EvidenceSetCreate,
    session: Session = Depends(get_session),
) -> dict:
    try:
        return InvestigationService(session).create_evidence_set(
            corpus_id,
            snapshot_id=payload.snapshot_id,
            title=payload.title,
            items=[item.model_dump() for item in payload.items],
            selection_provenance=payload.selection_provenance,
            consumed_dependencies=[d.model_dump() for d in payload.consumed_dependencies],
        )
    except Exception as error:
        _handle_investigation_error(error)
        raise


@router.get("/corpora/{corpus_id}/evidence-sets")
def list_evidence_sets(
    corpus_id: str,
    snapshot_id: str | None = None,
    session: Session = Depends(get_session),
) -> list[dict]:
    try:
        return InvestigationService(session).list_evidence_sets(
            corpus_id, snapshot_id=snapshot_id
        )
    except Exception as error:
        _handle_investigation_error(error)
        raise


@router.post("/corpora/{corpus_id}/comparisons", status_code=201)
def create_comparison(
    corpus_id: str,
    payload: ComparisonCreate,
    session: Session = Depends(get_session),
) -> dict:
    try:
        return InvestigationService(session).create_comparison(
            corpus_id,
            snapshot_id=payload.snapshot_id,
            evidence_set_id=payload.evidence_set_id,
            question=payload.question,
            comparison_kind=payload.comparison_kind,
            unit=payload.unit,
            before_label=payload.before_label,
            after_label=payload.after_label,
            before_strata=[s.model_dump() for s in payload.before_strata],
            after_strata=[s.model_dump() for s in payload.after_strata],
            consumed_dependencies=[d.model_dump() for d in payload.consumed_dependencies],
        )
    except Exception as error:
        _handle_investigation_error(error)
        raise


@router.get("/corpora/{corpus_id}/comparisons")
def list_comparisons(
    corpus_id: str,
    snapshot_id: str | None = None,
    session: Session = Depends(get_session),
) -> list[dict]:
    try:
        return InvestigationService(session).list_comparisons(
            corpus_id, snapshot_id=snapshot_id
        )
    except Exception as error:
        _handle_investigation_error(error)
        raise


@router.post("/corpora/{corpus_id}/interpretations", status_code=201)
def create_interpretation(
    corpus_id: str,
    payload: InterpretationCreate,
    session: Session = Depends(get_session),
) -> dict:
    try:
        return InvestigationService(session).create_interpretation(
            corpus_id,
            interpretation_key=payload.interpretation_key,
            snapshot_id=payload.snapshot_id,
            evidence_set_id=payload.evidence_set_id,
            comparison_id=payload.comparison_id,
            lens=payload.lens,
            subject_type=payload.subject_type,
            subject_id=payload.subject_id,
            claim=payload.claim,
            scope_statement=payload.scope_statement,
            alternative_explanation=payload.alternative_explanation,
            next_question=payload.next_question,
            status=payload.status,
            producer_kind=payload.producer_kind,
            reviewer=payload.reviewer,
            placements=(
                [p.model_dump() for p in payload.placements]
                if payload.placements is not None
                else None
            ),
            consumed_dependencies=[d.model_dump() for d in payload.consumed_dependencies],
            idempotency_key=payload.idempotency_key,
        )
    except Exception as error:
        _handle_investigation_error(error)
        raise


@router.post(
    "/corpora/{corpus_id}/interpretations/{interpretation_key}/supersede",
    status_code=201,
)
def supersede_interpretation(
    corpus_id: str,
    interpretation_key: str,
    payload: InterpretationSupersedeCreate,
    session: Session = Depends(get_session),
) -> dict:
    try:
        return InvestigationService(session).supersede_interpretation(
            corpus_id,
            interpretation_key,
            predecessor_revision_id=payload.predecessor_revision_id,
            snapshot_id=payload.snapshot_id,
            evidence_set_id=payload.evidence_set_id,
            comparison_id=payload.comparison_id,
            keep_comparison=payload.keep_comparison,
            lens=payload.lens,
            claim=payload.claim,
            scope_statement=payload.scope_statement,
            alternative_explanation=payload.alternative_explanation,
            next_question=payload.next_question,
            status=payload.status,
            producer_kind=payload.producer_kind,
            reviewer=payload.reviewer,
            consumed_dependencies=[d.model_dump() for d in payload.consumed_dependencies],
            acknowledged_invalidation_ids=payload.acknowledged_invalidation_ids,
            idempotency_key=payload.idempotency_key,
        )
    except Exception as error:
        _handle_investigation_error(error)
        raise


@router.post(
    "/corpora/{corpus_id}/interpretations/{revision_id}/challenges",
    status_code=201,
)
def create_interpretation_challenge(
    corpus_id: str,
    revision_id: str,
    payload: InterpretationChallengeCreate,
    session: Session = Depends(get_session),
) -> dict:
    try:
        return InvestigationService(session).create_challenge(
            corpus_id,
            revision_id,
            outcome=payload.outcome,
            rationale=payload.rationale,
            next_question=payload.next_question,
            contrary_evidence_set_id=payload.contrary_evidence_set_id,
            reviewer=payload.reviewer,
            create_superseding_revision=payload.create_superseding_revision,
            updated_claim=payload.updated_claim,
            updated_scope_statement=payload.updated_scope_statement,
            updated_alternative_explanation=payload.updated_alternative_explanation,
            updated_status=payload.updated_status,
            updated_evidence_set_id=payload.updated_evidence_set_id,
            updated_consumed_dependencies=[
                d.model_dump() for d in payload.updated_consumed_dependencies
            ],
            acknowledged_invalidation_ids=payload.acknowledged_invalidation_ids,
            idempotency_key=payload.idempotency_key,
        )
    except Exception as error:
        _handle_investigation_error(error)
        raise


@router.post("/corpora/{corpus_id}/dependencies/invalidate", status_code=201)
def invalidate_dependency(
    corpus_id: str,
    payload: DependencyInvalidationCreate,
    session: Session = Depends(get_session),
) -> dict:
    try:
        return InvestigationService(session).invalidate_dependency(
            corpus_id,
            dependency_type=payload.dependency_type,
            dependency_key=payload.dependency_key,
            previous_version_hash=payload.previous_version_hash,
            new_version_hash=payload.new_version_hash,
            reason=payload.reason,
            actor=payload.actor,
            idempotency_key=payload.idempotency_key,
        )
    except Exception as error:
        _handle_investigation_error(error)
        raise


@router.post(
    "/corpora/{corpus_id}/participants/{participant_id}/identity-correction",
    status_code=201,
)
def correct_participant_identity(
    corpus_id: str,
    participant_id: str,
    payload: ParticipantIdentityCorrectionCreate,
    session: Session = Depends(get_session),
) -> dict:
    try:
        result = InvestigationService(session).correct_participant_identity(
            corpus_id,
            participant_id,
            display_name=payload.display_name,
            reason=payload.reason,
            actor=payload.actor,
            idempotency_key=payload.idempotency_key,
        )
        RecalculationService(session).trigger_after_structural_change(
            corpus_id,
            trigger_reason="participant_identity_correction",
        )
        return result
    except Exception as error:
        _handle_investigation_error(error)
        raise


@router.get(
    "/corpora/{corpus_id}/unresolved-senders",
    response_model=UnresolvedSendersResponseRead,
)
def list_unresolved_senders(
    corpus_id: str,
    snapshot_id: str | None = None,
    sample_limit: int = 5,
    session: Session = Depends(get_session),
) -> UnresolvedSendersResponseRead:
    try:
        return UnresolvedSendersResponseRead(
            **ParticipantIdentityService(session).list_unresolved_senders(
                corpus_id,
                snapshot_id=snapshot_id,
                sample_limit=sample_limit,
            )
        )
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@router.post(
    "/corpora/{corpus_id}/unresolved-senders/link",
    status_code=201,
    response_model=UnresolvedSenderLinkRead,
)
def link_unresolved_sender(
    corpus_id: str,
    payload: UnresolvedSenderLinkCreate,
    session: Session = Depends(get_session),
) -> UnresolvedSenderLinkRead:
    try:
        result = ParticipantIdentityService(session).link_unresolved_sender(
            corpus_id,
            source_sender_name=payload.source_sender_name,
            target_participant_id=payload.target_participant_id,
            reason=payload.reason,
            actor=payload.actor,
            snapshot_id=payload.snapshot_id,
            idempotency_key=payload.idempotency_key,
        )
        if not result.get("idempotent_replay"):
            RecalculationService(session).trigger_after_structural_change(
                corpus_id,
                snapshot_id=result.get("snapshot_id"),
                trigger_reason="unresolved_sender_link",
            )
        return UnresolvedSenderLinkRead(**result)
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except Exception as error:
        _handle_investigation_error(error)
        raise


@router.get(
    "/corpora/{corpus_id}/account-links",
    response_model=CorpusAccountLinksRead,
)
def list_corpus_account_links(
    corpus_id: str,
    snapshot_id: str | None = None,
    include_revoked: bool = False,
    session: Session = Depends(get_session),
) -> CorpusAccountLinksRead:
    try:
        return CorpusAccountLinksRead(
            **ParticipantIdentityService(session).list_corpus_account_links(
                corpus_id,
                snapshot_id=snapshot_id,
                include_revoked=include_revoked,
            )
        )
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except Exception as error:
        _handle_investigation_error(error)
        raise


@router.get(
    "/corpora/{corpus_id}/participants/{participant_id}/account-links",
    response_model=ParticipantAccountLinksRead,
)
def list_participant_account_links(
    corpus_id: str,
    participant_id: str,
    snapshot_id: str | None = None,
    session: Session = Depends(get_session),
) -> ParticipantAccountLinksRead:
    try:
        return ParticipantAccountLinksRead(
            **ParticipantIdentityService(session).list_participant_account_links(
                corpus_id,
                participant_id,
                snapshot_id=snapshot_id,
            )
        )
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except Exception as error:
        _handle_investigation_error(error)
        raise


@router.post(
    "/corpora/{corpus_id}/account-links",
    status_code=201,
    response_model=ParticipantAccountLinkRead,
)
def create_account_link(
    corpus_id: str,
    payload: ParticipantAccountLinkCreate,
    session: Session = Depends(get_session),
) -> ParticipantAccountLinkRead:
    try:
        result = ParticipantIdentityService(session).create_account_link(
            corpus_id,
            participant_a_id=payload.participant_a_id,
            participant_b_id=payload.participant_b_id,
            relation_kind=payload.relation_kind,
            reason=payload.reason,
            actor=payload.actor,
            snapshot_id=payload.snapshot_id,
        )
        RecalculationService(session).trigger_after_structural_change(
            corpus_id,
            snapshot_id=payload.snapshot_id,
            trigger_reason="account_link_created",
        )
        return ParticipantAccountLinkRead(**result)
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except Exception as error:
        _handle_investigation_error(error)
        raise


@router.post(
    "/corpora/{corpus_id}/account-links/{link_id}/revoke",
    response_model=ParticipantAccountLinkRead,
)
def revoke_account_link(
    corpus_id: str,
    link_id: str,
    payload: ParticipantAccountLinkRevoke,
    session: Session = Depends(get_session),
) -> ParticipantAccountLinkRead:
    try:
        result = ParticipantIdentityService(session).revoke_account_link(
            corpus_id,
            link_id,
            reason=payload.reason,
            actor=payload.actor,
            snapshot_id=payload.snapshot_id,
        )
        RecalculationService(session).trigger_after_structural_change(
            corpus_id,
            snapshot_id=payload.snapshot_id,
            trigger_reason="account_link_revoked",
        )
        return ParticipantAccountLinkRead(**result)
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except Exception as error:
        _handle_investigation_error(error)
        raise


@router.get(
    "/corpora/{corpus_id}/recalculation-status",
    response_model=RecalculationStatusRead,
)
def get_recalculation_status(
    corpus_id: str,
    snapshot_id: str | None = None,
    session: Session = Depends(get_session),
) -> RecalculationStatusRead:
    try:
        return RecalculationStatusRead(
            **RecalculationService(session).status(corpus_id, snapshot_id=snapshot_id)
        )
    except LookupError as error:
        raise HTTPException(404, str(error)) from error


@router.post(
    "/corpora/{corpus_id}/recalculate",
    response_model=RecalculationStatusRead,
)
def trigger_recalculation(
    corpus_id: str,
    payload: RecalculationTriggerCreate | None = None,
    session: Session = Depends(get_session),
) -> RecalculationStatusRead:
    spec = payload or RecalculationTriggerCreate()
    try:
        service = RecalculationService(session)
        if spec.sync:
            return RecalculationStatusRead(
                **service.recalculate_sync(
                    corpus_id,
                    snapshot_id=spec.snapshot_id,
                    trigger_reason=spec.reason,
                )
            )
        service.trigger_after_structural_change(
            corpus_id,
            snapshot_id=spec.snapshot_id,
            trigger_reason=spec.reason,
        )
        return RecalculationStatusRead(
            **service.status(corpus_id, snapshot_id=spec.snapshot_id)
        )
    except LookupError as error:
        raise HTTPException(404, str(error)) from error


@router.post(
    "/corpora/{corpus_id}/semantic-search",
    response_model=LocalSemanticSearchResponseRead,
)
def local_semantic_search(
    corpus_id: str,
    payload: LocalSemanticSearchCreate,
    session: Session = Depends(get_session),
) -> LocalSemanticSearchResponseRead:
    import httpx

    from .mcp_observatory.embeddings import describe_local_model_error

    try:
        return LocalSemanticSearchResponseRead(
            **LocalSemanticService(session).semantic_search(
                corpus_id,
                query=payload.query,
                snapshot_id=payload.snapshot_id,
                participant_id=payload.participant_id,
                limit=payload.limit,
                engine_mode=payload.engine_mode,
            )
        )
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    except PermissionError as error:
        raise HTTPException(403, str(error)) from error
    except (httpx.HTTPError, RuntimeError) as error:
        raise HTTPException(
            503, f"Поиск по смыслу не выполнен: {describe_local_model_error(error)}."
        ) from error


@router.get(
    "/corpora/{corpus_id}/embeddings/status",
    response_model=EmbeddingStatusRead,
)
def get_embedding_status(
    corpus_id: str,
    snapshot_id: str | None = None,
    session: Session = Depends(get_session),
) -> EmbeddingStatusRead:
    try:
        return EmbeddingStatusRead(
            **LocalSemanticService(session).embedding_status(
                corpus_id, snapshot_id=snapshot_id
            )
        )
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@router.post(
    "/corpora/{corpus_id}/embeddings/index",
    status_code=202,
    response_model=EmbeddingIndexJobRead,
)
def trigger_embedding_index(
    corpus_id: str,
    payload: EmbeddingIndexTriggerCreate | None = None,
    session: Session = Depends(get_session),
) -> EmbeddingIndexJobRead:
    from .mcp_observatory.embeddings import EmbeddingJobConflictError

    spec = payload or EmbeddingIndexTriggerCreate()
    try:
        return EmbeddingIndexJobRead(
            **LocalSemanticService(session).trigger_embedding_index(
                corpus_id,
                snapshot_id=spec.snapshot_id,
                batch_size=spec.batch_size,
                sync=spec.sync,
            )
        )
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except EmbeddingJobConflictError as error:
        raise HTTPException(409, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    except PermissionError as error:
        raise HTTPException(403, str(error)) from error


@router.get(
    "/corpora/{corpus_id}/embeddings/jobs/{job_id}",
    response_model=EmbeddingIndexJobRead,
)
def get_embedding_job(
    corpus_id: str,
    job_id: str,
    session: Session = Depends(get_session),
) -> EmbeddingIndexJobRead:
    try:
        return EmbeddingIndexJobRead(
            **LocalSemanticService(session).get_embedding_job(corpus_id, job_id)
        )
    except LookupError as error:
        raise HTTPException(404, str(error)) from error


@router.get(
    "/corpora/{corpus_id}/thread-suggestions",
    response_model=ThreadSuggestionsResponseRead,
)
def get_thread_suggestions(
    corpus_id: str,
    snapshot_id: str | None = None,
    max_suggestions: int = 8,
    session: Session = Depends(get_session),
) -> ThreadSuggestionsResponseRead:
    try:
        return ThreadSuggestionsResponseRead(
            **LocalSemanticService(session).suggest_continuing_threads(
                corpus_id,
                snapshot_id=snapshot_id,
                max_suggestions=max_suggestions,
            )
        )
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@router.get("/corpora/{corpus_id}/live-claims")
def list_live_claims(
    corpus_id: str,
    view_type: str | None = None,
    subject_id: str | None = None,
    lens: str | None = None,
    session: Session = Depends(get_session),
) -> dict:
    try:
        return InvestigationService(session).list_live_claims(
            corpus_id,
            view_type=view_type,
            subject_id=subject_id,
            lens=lens,
        )
    except Exception as error:
        _handle_investigation_error(error)
        raise


@router.post("/corpora/{corpus_id}/investigations/pin-finding", status_code=201)
def pin_finding(
    corpus_id: str,
    payload: PinFindingCreate,
    session: Session = Depends(get_session),
) -> dict:
    try:
        return InvestigationService(session).pin_finding(
            corpus_id,
            snapshot_id=payload.snapshot_id,
            source_kind=payload.source_kind,
            source_id=payload.source_id,
            title=payload.title,
            summary=payload.summary,
            existing_investigation_id=payload.existing_investigation_id,
        )
    except Exception as error:
        _handle_investigation_error(error)
        raise


@router.post("/corpora/{corpus_id}/saved-investigations", status_code=201)
def create_saved_investigation(
    corpus_id: str,
    payload: SavedInvestigationCreate,
    session: Session = Depends(get_session),
) -> dict:
    try:
        return InvestigationService(session).create_saved_investigation(
            corpus_id,
            title=payload.title,
            question=payload.question,
            pinned_snapshot_id=payload.pinned_snapshot_id,
            pinned_interpretation_revision_ids=payload.pinned_interpretation_revision_ids,
            pinned_evidence_set_ids=payload.pinned_evidence_set_ids,
            pinned_comparison_ids=payload.pinned_comparison_ids,
            scope=payload.scope,
            notes=payload.notes,
            idempotency_key=payload.idempotency_key,
        )
    except Exception as error:
        _handle_investigation_error(error)
        raise


@router.get("/corpora/{corpus_id}/saved-investigations")
def list_saved_investigations(
    corpus_id: str,
    summary: bool = False,
    session: Session = Depends(get_session),
) -> list[dict]:
    try:
        return InvestigationService(session).list_saved_investigations(corpus_id, summary=summary)
    except Exception as error:
        _handle_investigation_error(error)
        raise


@router.get("/corpora/{corpus_id}/saved-investigations/{investigation_id}")
def get_saved_investigation(
    corpus_id: str,
    investigation_id: str,
    session: Session = Depends(get_session),
) -> dict:
    try:
        return InvestigationService(session).get_saved_investigation(
            corpus_id, investigation_id
        )
    except Exception as error:
        _handle_investigation_error(error)
        raise


@router.get("/corpora/{corpus_id}/saved-investigations/{investigation_id}/diff")
def diff_saved_investigation(
    corpus_id: str,
    investigation_id: str,
    target_snapshot_id: str | None = None,
    session: Session = Depends(get_session),
) -> dict:
    try:
        return InvestigationService(session).diff_saved_investigation(
            corpus_id,
            investigation_id,
            target_snapshot_id=target_snapshot_id,
        )
    except Exception as error:
        _handle_investigation_error(error)
        raise


@router.post(
    "/corpora/{corpus_id}/saved-investigations/{investigation_id}/refresh",
    status_code=201,
)
def refresh_saved_investigation(
    corpus_id: str,
    investigation_id: str,
    payload: SavedInvestigationRefreshRequest,
    session: Session = Depends(get_session),
) -> dict:
    try:
        return InvestigationService(session).refresh_saved_investigation(
            corpus_id,
            investigation_id,
            target_snapshot_id=payload.target_snapshot_id,
            replacement_revision_ids=payload.replacement_revision_ids or None,
            title=payload.title,
            notes=payload.notes,
            idempotency_key=payload.idempotency_key,
        )
    except Exception as error:
        _handle_investigation_error(error)
        raise


@router.post("/corpora/{corpus_id}/threads", status_code=201)
def create_continuing_thread(
    corpus_id: str,
    payload: ContinuingThreadCreate,
    session: Session = Depends(get_session),
) -> dict:
    try:
        return AtlasService(session).create_thread(
            corpus_id,
            snapshot_id=payload.snapshot_id,
            thread_key=payload.thread_key,
            title=payload.title,
            topic_summary=payload.topic_summary,
            debate_category=payload.debate_category,
            memberships=[item.model_dump() for item in payload.memberships],
            links=[item.model_dump() for item in payload.links],
            reviewer=payload.reviewer,
            idempotency_key=payload.idempotency_key,
        )
    except Exception as error:
        _handle_investigation_error(error)
        raise


@router.get("/corpora/{corpus_id}/threads")
def list_continuing_threads(
    corpus_id: str,
    snapshot_id: str | None = None,
    session: Session = Depends(get_session),
) -> list[dict]:
    try:
        return AtlasService(session).list_threads(corpus_id, snapshot_id=snapshot_id)
    except Exception as error:
        _handle_investigation_error(error)
        raise


@router.get("/corpora/{corpus_id}/threads/{thread_id}")
def get_continuing_thread(
    corpus_id: str,
    thread_id: str,
    lens: str | None = None,
    session: Session = Depends(get_session),
) -> dict:
    try:
        return AtlasService(session).get_thread(corpus_id, thread_id, lens=lens)
    except Exception as error:
        _handle_investigation_error(error)
        raise


@router.get("/corpora/{corpus_id}/ideas/{thread_key}")
def get_idea_history(
    corpus_id: str,
    thread_key: str,
    version: int | None = None,
    lens: str | None = None,
    session: Session = Depends(get_session),
) -> dict:
    try:
        return AtlasService(session).get_thread_by_key(
            corpus_id, thread_key, version=version, lens=lens
        )
    except Exception as error:
        _handle_investigation_error(error)
        raise


@router.post("/corpora/{corpus_id}/threads/{thread_id}/links/{link_id}/review", status_code=201)
def review_continuing_thread_link(
    corpus_id: str,
    thread_id: str,
    link_id: str,
    payload: ContinuingThreadLinkReviewRequest,
    session: Session = Depends(get_session),
) -> dict:
    try:
        return AtlasService(session).review_thread_link(
            corpus_id,
            thread_id,
            link_id,
            decision=payload.decision,
            reviewer=payload.reviewer,
            reason=payload.reason,
            expected_version=payload.expected_version,
            idempotency_key=payload.idempotency_key,
        )
    except Exception as error:
        _handle_investigation_error(error)
        raise


@router.get("/corpora/{corpus_id}/relationships")
def list_relationship_pairs(
    corpus_id: str,
    request: Request,
    snapshot_id: str | None = None,
    limit: int = 50,
    session: Session = Depends(get_session),
) -> Any:
    try:
        spec = AtlasService(session).list_pairs_cache_spec(
            corpus_id, snapshot_id=snapshot_id, limit=limit
        )
        return serve_conditional_json(request, spec)
    except Exception as error:
        _handle_investigation_error(error)
        raise


@router.get("/corpora/{corpus_id}/relationships/{participant_a_id}/{participant_b_id}")
def get_relationship_pair_atlas(
    corpus_id: str,
    participant_a_id: str,
    participant_b_id: str,
    request: Request,
    snapshot_id: str | None = None,
    topic_thread_key: str | None = None,
    lens: str | None = None,
    session: Session = Depends(get_session),
) -> Any:
    try:
        spec = AtlasService(session).get_pair_atlas_cache_spec(
            corpus_id,
            participant_a_id,
            participant_b_id,
            snapshot_id=snapshot_id,
            topic_thread_key=topic_thread_key,
            lens=lens,
        )
        return serve_conditional_json(request, spec)
    except Exception as error:
        _handle_investigation_error(error)
        raise


@router.get("/corpora/{corpus_id}/participants")
def list_corpus_participants(
    corpus_id: str,
    request: Request,
    snapshot_id: str | None = None,
    session: Session = Depends(get_session),
) -> Any:
    try:
        spec = PortraitService(session).list_participants_roster_cache_spec(
            corpus_id,
            snapshot_id=snapshot_id,
        )
        return serve_conditional_json(request, spec)
    except Exception as error:
        _handle_investigation_error(error)
        raise


@router.get("/corpora/{corpus_id}/group-portrait")
def get_group_portrait(
    corpus_id: str,
    request: Request,
    snapshot_id: str | None = None,
    split_at: str | None = None,
    lens: str | None = None,
    censor_window_hours: float = 24.0,
    session: Session = Depends(get_session),
) -> Any:
    try:
        spec = PortraitService(session).get_group_portrait_cache_spec(
            corpus_id,
            snapshot_id=snapshot_id,
            split_at=split_at,
            lens=lens,
            censor_window_hours=censor_window_hours,
        )
        return serve_conditional_json(request, spec)
    except Exception as error:
        _handle_investigation_error(error)
        raise


@router.get("/corpora/{corpus_id}/participants/{participant_id}/portrait")
def get_participant_portrait(
    corpus_id: str,
    participant_id: str,
    request: Request,
    snapshot_id: str | None = None,
    lens: str | None = None,
    censor_window_hours: float = 24.0,
    include_linked_accounts: bool = False,
    session: Session = Depends(get_session),
) -> Any:
    try:
        spec = PortraitService(session).get_participant_portrait_cache_spec(
            corpus_id,
            participant_id,
            snapshot_id=snapshot_id,
            lens=lens,
            censor_window_hours=censor_window_hours,
            include_linked_accounts=include_linked_accounts,
        )
        return serve_conditional_json(request, spec)
    except Exception as error:
        _handle_investigation_error(error)
        raise


@router.get("/corpora/{corpus_id}/participants/{participant_id}/score")
def get_participant_score(
    corpus_id: str,
    participant_id: str,
    snapshot_id: str | None = None,
    page: int = Query(default=0, ge=0),
    censor_window_hours: float = 24.0,
    include_linked_accounts: bool = False,
    session: Session = Depends(get_session),
) -> Any:
    try:
        return PortraitService(session).get_participant_score(
            corpus_id,
            participant_id,
            snapshot_id=snapshot_id,
            page=page,
            censor_window_hours=censor_window_hours,
            include_linked_accounts=include_linked_accounts,
        )
    except Exception as error:
        _handle_investigation_error(error)
        raise


@router.get("/corpora/{corpus_id}/snapshots/{snapshot_id}/facts-pack")
def get_snapshot_facts_pack(
    corpus_id: str,
    snapshot_id: str,
    request: Request,
    session: Session = Depends(get_session),
) -> Any:
    try:
        return FactsPackService(session).serve_pack(
            request,
            corpus_id,
            snapshot_id=snapshot_id,
        )
    except Exception as error:
        _handle_investigation_error(error)
        raise


@router.get("/corpora/{corpus_id}/participants/{participant_id}/compare")
def compare_participant_slices(
    corpus_id: str,
    participant_id: str,
    dimension: str,
    request: Request,
    snapshot_id: str | None = None,
    slice_a: str | None = None,
    slice_b: str | None = None,
    censor_window_hours: float = 24.0,
    include_linked_accounts: bool = False,
    session: Session = Depends(get_session),
) -> Any:
    try:
        spec = PortraitService(session).compare_participant_slices_cache_spec(
            corpus_id,
            participant_id,
            dimension=dimension,
            snapshot_id=snapshot_id,
            slice_a=slice_a,
            slice_b=slice_b,
            censor_window_hours=censor_window_hours,
            include_linked_accounts=include_linked_accounts,
        )
        return serve_conditional_json(request, spec)
    except Exception as error:
        _handle_investigation_error(error)
        raise


@router.get("/excluded-people", response_model=list[ExcludedPersonRead])
def list_excluded_people(session: Session = Depends(get_session)) -> list[ExcludedPersonRead]:
    return [ExcludedPersonRead(**item) for item in ExcludedPeopleService(session).list_people()]


@router.post("/excluded-people", response_model=ExcludedPersonAddRead)
def add_excluded_person(
    payload: ExcludedPersonCreate,
    session: Session = Depends(get_session),
) -> ExcludedPersonAddRead:
    try:
        result = ExcludedPeopleService(session).add(
            participant_id=payload.participant_id,
            external_id=payload.external_id,
        )
    except ExcludedPersonNotFound as error:
        raise HTTPException(404, str(error)) from error
    except ExcludedPersonInvalid as error:
        raise HTTPException(422, str(error)) from error
    return ExcludedPersonAddRead(
        stored=[ExcludedPersonRead(**item) for item in result["stored"]],
        skipped=result["skipped"],
    )


@router.delete("/excluded-people/{person_id}", status_code=204)
def delete_excluded_person(person_id: str, session: Session = Depends(get_session)) -> Response:
    try:
        ExcludedPeopleService(session).delete(person_id)
    except ExcludedPersonNotFound as error:
        raise HTTPException(404, str(error)) from error
    return Response(status_code=204)


@router.get("/excluded-people/{person_id}/places", response_model=ExcludedPersonPlacesRead)
def list_excluded_person_places(
    person_id: str, session: Session = Depends(get_session)
) -> ExcludedPersonPlacesRead:
    try:
        return ExcludedPersonPlacesRead(**ExcludedPeopleService(session).places(person_id))
    except ExcludedPersonNotFound as error:
        raise HTTPException(404, str(error)) from error


@router.post("/excluded-people/{person_id}/checked", response_model=ExcludedPersonPlacesRead)
def mark_excluded_person_checked(
    person_id: str,
    payload: ExcludedPersonCheckedCreate,
    session: Session = Depends(get_session),
) -> ExcludedPersonPlacesRead:
    try:
        return ExcludedPersonPlacesRead(
            **ExcludedPeopleService(session).mark_checked(person_id, payload.corpus_id)
        )
    except ExcludedPersonNotFound as error:
        raise HTTPException(404, str(error)) from error


_ASSISTANT = "/corpora/{corpus_id}/assistant"


@contextmanager
def _assistant_errors() -> Iterator[None]:
    try:
        yield
    except (OwnerAssistantNotFound, OwnerAssistantConflict, OwnerAssistantInvalid) as error:
        status = 422
        if isinstance(error, OwnerAssistantNotFound):
            status = 404
        elif isinstance(error, OwnerAssistantConflict):
            status = 409
        detail = {"code": error.code, "message": error.message, **error.extra}
        raise HTTPException(status, detail) from error


@router.get(f"{_ASSISTANT}/profile", response_model=OwnerProfileRead)
def get_owner_profile(corpus_id: str, session: Session = Depends(get_session)) -> Any:
    with _assistant_errors():
        return OwnerAssistantService(session).get_profile(corpus_id)


@router.put(f"{_ASSISTANT}/profile", response_model=OwnerProfileRead)
def put_owner_profile(
    corpus_id: str, payload: OwnerProfileWrite, session: Session = Depends(get_session)
) -> Any:
    with _assistant_errors():
        return OwnerAssistantService(session).save_profile(corpus_id, **payload.model_dump())


@router.delete(f"{_ASSISTANT}/profile", status_code=204)
def delete_owner_profile(corpus_id: str, session: Session = Depends(get_session)) -> Response:
    with _assistant_errors():
        OwnerAssistantService(session).delete_profile(corpus_id)
    return Response(status_code=204)


@router.post(f"{_ASSISTANT}/copy-from", response_model=OwnerCopyRead)
def copy_owner_assistant(
    corpus_id: str, payload: OwnerCopyCreate, session: Session = Depends(get_session)
) -> Any:
    with _assistant_errors():
        return OwnerAssistantService(session).copy_from(corpus_id, payload.old_corpus_id)


@router.get(f"{_ASSISTANT}/report", response_model=OwnerReportRead)
def get_owner_report(
    corpus_id: str,
    request: Request,
    snapshot_id: str | None = None,
    session: Session = Depends(get_session),
) -> Any:
    with _assistant_errors():
        spec = OwnerReportService(session).report_cache_spec(corpus_id, snapshot_id)
        return serve_conditional_json(request, spec)


@router.get(f"{_ASSISTANT}/goals", response_model=list[OwnerGoalRead])
def list_owner_goals(corpus_id: str, session: Session = Depends(get_session)) -> Any:
    with _assistant_errors():
        return OwnerAssistantService(session).list_goals(corpus_id)


@router.post(f"{_ASSISTANT}/goals", response_model=OwnerGoalRead, status_code=201)
def create_owner_goal(
    corpus_id: str, payload: OwnerGoalCreate, session: Session = Depends(get_session)
) -> Any:
    with _assistant_errors():
        return OwnerAssistantService(session).create_goal(corpus_id, **payload.model_dump())


@router.patch(f"{_ASSISTANT}/goals/{{goal_id}}", response_model=OwnerGoalRead)
def update_owner_goal(
    corpus_id: str,
    goal_id: str,
    payload: OwnerGoalUpdate,
    session: Session = Depends(get_session),
) -> Any:
    with _assistant_errors():
        return OwnerAssistantService(session).close_goal(corpus_id, goal_id, payload.status)


@router.post(f"{_ASSISTANT}/steps/plan", response_model=list[OwnerStepRead])
def plan_owner_steps(
    corpus_id: str, payload: OwnerPlanCreate, session: Session = Depends(get_session)
) -> Any:
    with _assistant_errors():
        return OwnerAssistantService(session).plan_week(corpus_id, **payload.model_dump())


@router.patch(f"{_ASSISTANT}/steps/{{step_id}}", response_model=OwnerStepRead)
def update_owner_step(
    corpus_id: str,
    step_id: str,
    payload: OwnerStepUpdate,
    session: Session = Depends(get_session),
) -> Any:
    with _assistant_errors():
        return OwnerAssistantService(session).update_step(
            corpus_id, step_id, payload.model_dump(exclude_unset=True)
        )


@router.get(f"{_ASSISTANT}/steps", response_model=list[OwnerStepRead])
def list_owner_steps(
    corpus_id: str,
    limit: int = Query(default=30, ge=1, le=100),
    session: Session = Depends(get_session),
) -> Any:
    with _assistant_errors():
        return OwnerAssistantService(session).list_steps(corpus_id, limit)

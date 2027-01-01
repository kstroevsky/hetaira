from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import insert, select
from sqlalchemy.orm import Session, aliased

from .analysis_resources import AnalysisResourceService
from .availability import (
    KNOWN,
    UNKNOWN,
    RevisionAvailability,
    retrospective_fit_scope,
    revision_availability,
    snapshot_availability,
    utc,
)
from .measurement_uncertainty import (
    domain_record_uncertainty_input,
    uncertainty_contract_payload,
)
from .models import (
    AnalysisRun,
    AnalysisTask,
    ConceptCluster,
    ConceptClusterMembership,
    ConceptMention,
    Conversation,
    Corpus,
    CorpusSnapshot,
    KnowledgeEvent,
    Message,
    MessageRevision,
    ObservationWindow,
    OpportunitySet,
    OutcomeEvent,
    OutcomeObject,
    Participant,
    PropositionCluster,
    PropositionClusterMembership,
    PropositionMention,
    ResponseRelation,
    RiskSet,
    SegmentationMembership,
    SegmentationRun,
    SemanticIdentityReview,
    SnapshotMessageRevision,
    SourceCompletenessProfile,
    new_id,
    now_utc,
)
from .ontology import MeasurementSourceIdentity
from .opportunities import OpportunityService
from .segmentation import SnapshotSegmentationService
from .semantic_identity import SemanticIdentityService
from .validity import provisional_validity_report

ANALYSIS_VERSION = "knowledge-flow@0.3.0"
RUN_TYPE = "knowledge-flow"

EVENT_TYPES = {
    "INTRODUCED",
    "EXPOSED",
    "ACKNOWLEDGED",
    "REUSED",
    "ENDORSED",
    "TRANSMITTED",
    "INCORPORATED_INTO_DECISION",
}
EXPOSURE_LEVELS = {"OBSERVED", "LIKELY", "POTENTIAL", "UNKNOWN"}
REVIEW_STATES = {"PROVISIONAL", "CONFIRMED", "DISPUTED", "REJECTED", "ABSTAIN"}
SUBJECT_SCOPES = {"CONCEPT_MENTION", "PROPOSITION_MENTION"}
ACCEPTED_IDENTITY_LEVELS = {"EXACT_IDENTITY", "REVIEWED_SEMANTIC_IDENTITY"}
SCAN_BATCH = 1000
INSERT_BATCH = 1000


def _canonical_hash(value: Any) -> str:
    return hashlib.sha256(
        json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            default=str,
        ).encode("utf-8")
    ).hexdigest()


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


class KnowledgeFlowService:
    """Persist evidence-bearing knowledge events without imposing a diffusion funnel."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def create(
        self,
        corpus_id: str,
        *,
        snapshot_id: str | None = None,
        segmentation_run_id: str | None = None,
        semantic_identity_run_id: str | None = None,
        outcome_run_id: str | None = None,
    ) -> AnalysisRun:
        corpus = self.session.get(Corpus, corpus_id)
        if corpus is None:
            raise LookupError("corpus not found")
        snapshot = self._snapshot(corpus_id, snapshot_id)
        segmentation = self._segmentation(corpus_id, snapshot, segmentation_run_id)
        identity_run = self._dependency_run(
            snapshot.id, "semantic-identity", semantic_identity_run_id
        )
        if identity_run is None:
            raise ValueError("semantic identity run is required before knowledge flow")
        identity_payload = SemanticIdentityService(self.session).payload(
            corpus_id, run_id=identity_run.id
        )
        identity_state = self._identity_state(identity_payload)
        identity_state_hash = _canonical_hash(identity_state)

        outcome_run = None
        if outcome_run_id is not None:
            outcome_run = self._dependency_run(snapshot.id, "outcome-events", outcome_run_id)
            if outcome_run is None:
                raise ValueError("selected outcome run is unavailable")

        opportunity_set = OpportunityService(self.session).build(snapshot.id)
        configuration = {
            "analysis_version": ANALYSIS_VERSION,
            "snapshot_manifest_hash": snapshot.manifest_hash,
            "segmentation_run_id": segmentation.id,
            "segmentation_fingerprint": segmentation.fingerprint,
            "semantic_identity_run_id": identity_run.id,
            "semantic_identity_state_hash": identity_state_hash,
            "opportunity_set_id": opportunity_set.id,
            "opportunity_set_hash": opportunity_set.content_hash,
            "outcome_run_id": outcome_run.id if outcome_run is not None else None,
            "discovery_policy": {
                "identity_levels": sorted(ACCEPTED_IDENTITY_LEVELS),
                "deterministic_event_types": ["INTRODUCED", "REUSED"],
                "introduction_anchor_policy": (
                    "one_deterministic_first_observed_anchor_per_identity"
                ),
                "reuse_default_exposure": "UNKNOWN",
                "source_native_reply_is_concept_exposure": False,
                "proxy_exposure_creates_knowledge_event": False,
                "temporal_order_establishes_transmission": False,
            },
        }
        fingerprint = _canonical_hash({"snapshot_id": snapshot.id, **configuration})
        existing = next(
            (
                row
                for row in self.session.scalars(
                    select(AnalysisRun)
                    .where(
                        AnalysisRun.snapshot_id == snapshot.id,
                        AnalysisRun.run_type == RUN_TYPE,
                        AnalysisRun.status == "completed",
                    )
                    .order_by(AnalysisRun.created_at.desc(), AnalysisRun.id.desc())
                )
                if row.configuration.get("fingerprint") == fingerprint
            ),
            None,
        )
        if existing is not None:
            return existing

        resource_preflight = AnalysisResourceService(self.session).require_allowed(
            snapshot,
            RUN_TYPE,
        )
        run = AnalysisRun(
            id=new_id(),
            snapshot_id=snapshot.id,
            run_type=RUN_TYPE,
            status="running",
            progress=0,
            configuration={
                **configuration,
                "fingerprint": fingerprint,
                "resource_preflight": resource_preflight,
            },
            started_at=datetime.now(UTC),
        )
        task = AnalysisTask(
            id=new_id(),
            run_id=run.id,
            task_key="knowledge_event_discovery",
            status="running",
            progress=0,
            idempotency_key=f"{RUN_TYPE}:{fingerprint}",
            checkpoint={},
        )
        self.session.add_all([run, task])
        self.session.flush()
        try:
            created = self._discover(run, segmentation, identity_payload)
            task.status = "completed"
            task.progress = 1
            task.checkpoint = {"knowledge_events": created}
            run.status = "completed"
            run.progress = 1
            run.completed_at = datetime.now(UTC)
            self.session.commit()
            return run
        except Exception as error:
            self.session.rollback()
            failed = self.session.get(AnalysisRun, run.id)
            if failed is not None:
                failed.status = "failed"
                failed.error = str(error)
                self.session.commit()
            raise

    def create_manual_event(
        self,
        corpus_id: str,
        *,
        run_id: str,
        event_type: str,
        subject_scope: str,
        subject_id: str,
        reviewer: str,
        review_state: str = "CONFIRMED",
        actor_id: str | None = None,
        source_participant_id: str | None = None,
        recipient_id: str | None = None,
        source_revision_id: str | None = None,
        source_start_codepoint: int | None = None,
        source_end_codepoint: int | None = None,
        decision_outcome_object_id: str | None = None,
        event_at: datetime | None = None,
        exposure_level: str = "UNKNOWN",
        exposure_basis: dict[str, Any] | None = None,
        evidence: list[dict[str, Any]] | None = None,
        uncertainty: dict[str, Any] | None = None,
        alternatives: list[dict[str, Any]] | None = None,
    ) -> KnowledgeEvent:
        run = self._knowledge_run(corpus_id, run_id)
        event_type = event_type.upper()
        subject_scope = subject_scope.upper()
        review_state = review_state.upper()
        exposure_level = exposure_level.upper()
        reviewer = reviewer.strip()
        if event_type not in EVENT_TYPES:
            raise ValueError("unsupported knowledge event type")
        if subject_scope not in SUBJECT_SCOPES:
            raise ValueError("unsupported knowledge subject scope")
        if review_state not in REVIEW_STATES - {"PROVISIONAL"}:
            raise ValueError("manual knowledge event requires a human review state")
        if exposure_level not in EXPOSURE_LEVELS:
            raise ValueError("unsupported exposure level")
        if not reviewer:
            raise ValueError("reviewer is required for a manual knowledge event")

        subject, identity_reference = self._frozen_subject(run, subject_scope, subject_id)
        source = self._source_span(
            run,
            source_revision_id,
            source_start_codepoint,
            source_end_codepoint,
            subject,
        )
        if event_at is not None and event_at.tzinfo is None:
            raise ValueError("event_at must include an explicit timezone")
        resolved_event_at = self._aware(event_at or source["message"].resolved_timestamp)
        if event_type == "INTRODUCED" and self._uses_canonical_introduction_anchors(run):
            anchor = self._deterministic_introduction_anchor(run, identity_reference)
            if anchor is None:
                raise ValueError(
                    "INTRODUCED review requires the deterministic first-observed anchor"
                )
            if (
                anchor.subject_scope != subject_scope
                or anchor.subject_id != subject_id
                or anchor.source_revision_id != source["revision"].id
                or anchor.source_start_codepoint != source["start"]
                or anchor.source_end_codepoint != source["end"]
                or self._aware(anchor.event_at) != resolved_event_at
            ):
                raise ValueError(
                    "INTRODUCED review must reference the first observed mention in the "
                    "selected window"
                )
        for participant_id in (actor_id, source_participant_id, recipient_id):
            if participant_id is not None:
                self._require_participant(corpus_id, participant_id)

        event_evidence = list(evidence or [])
        event_alternatives = list(alternatives or [])
        event_uncertainty = dict(uncertainty or {})
        event_exposure_basis = dict(exposure_basis or {"kind": "UNKNOWN"})
        if source["start"] is not None and source["end"] is not None and source["exact_text"]:
            exact_span = {
                "kind": "EXACT_SOURCE_SPAN",
                "message_id": source["message"].id,
                "revision_id": source["revision"].id,
                "start_codepoint": source["start"],
                "end_codepoint": source["end"],
            }
            if not any(
                item.get("kind") == "EXACT_SOURCE_SPAN"
                and item.get("revision_id") == exact_span["revision_id"]
                and item.get("start_codepoint") == exact_span["start_codepoint"]
                and item.get("end_codepoint") == exact_span["end_codepoint"]
                for item in event_evidence
            ):
                event_evidence.append(exact_span)

        if event_type in {"EXPOSED", "ACKNOWLEDGED", "REUSED", "ENDORSED"} and actor_id is None:
            raise ValueError(f"{event_type} event requires an actor")
        if event_type == "EXPOSED":
            if exposure_level != "OBSERVED":
                raise ValueError(
                    "confirmed EXPOSED events require concept-specific observed exposure evidence"
                )
            concept_specific = any(
                item.get("kind") == "CONCEPT_SPECIFIC_EXPOSURE"
                or item.get("concept_specific") is True
                for item in event_evidence
            )
            if not concept_specific:
                raise ValueError("EXPOSED event requires concept-specific exposure evidence")
        if event_type == "ACKNOWLEDGED" and review_state == "CONFIRMED" and not any(
            item.get("kind") == "EXPLICIT_ACKNOWLEDGMENT" for item in event_evidence
        ):
            raise ValueError("ACKNOWLEDGED event requires explicit acknowledgment evidence")
        if event_type == "ENDORSED" and review_state == "CONFIRMED" and not any(
            item.get("kind") == "EXPLICIT_ENDORSEMENT" for item in event_evidence
        ):
            raise ValueError("ENDORSED event requires explicit endorsement evidence")
        if event_type == "TRANSMITTED":
            self._validate_transmission(
                source_participant_id,
                recipient_id,
                event_evidence,
            )
        if event_type == "INCORPORATED_INTO_DECISION":
            if (
                source_revision_id is None
                or source_start_codepoint is None
                or source_end_codepoint is None
            ):
                raise ValueError(
                    "decision incorporation requires an explicitly supplied supporting uptake span"
                )
            supporting_uptake = self._validate_decision_incorporation(
                run,
                decision_outcome_object_id,
                resolved_event_at,
                source,
                identity_reference,
            )
            event_evidence.append(
                {
                    "kind": "DECISION_INCORPORATION_SUPPORT",
                    "outcome_object_id": decision_outcome_object_id,
                    "uptake_event_id": supporting_uptake.id,
                }
            )
        if event_type == "INTRODUCED":
            earlier = self._earlier_identity_mention(
                run,
                identity_reference,
                resolved_event_at,
                exclude_subject_id=subject_id,
            )
            if earlier is not None:
                raise ValueError(
                    "INTRODUCED must be the first observed mention in the selected window"
                )
            event_alternatives = self._origin_alternatives(
                run, source["message"].conversation_id, event_alternatives
            )
            event_uncertainty.setdefault("origin_scope", "FIRST_OBSERVED_IN_SELECTED_WINDOW")
            event_uncertainty.setdefault("global_intellectual_origin", "NOT_ESTABLISHED")

        observed_at = datetime.now(UTC)
        review = {
            "state": review_state,
            "reviewer": reviewer,
            "reviewed_at": observed_at.isoformat(),
            "human_reviewed": True,
        }
        payload = {
            "corpus_id": corpus_id,
            "snapshot_id": run.snapshot_id,
            "analysis_run_id": run.id,
            "semantic_identity_run_id": run.configuration["semantic_identity_run_id"],
            "segmentation_run_id": run.configuration["segmentation_run_id"],
            "event_type": event_type,
            "subject_scope": subject_scope,
            "subject_id": subject_id,
            "identity_reference": identity_reference,
            "actor_id": actor_id,
            "source_participant_id": source_participant_id,
            "recipient_id": recipient_id,
            "source_message_id": source["message"].id,
            "source_revision_id": source["revision"].id,
            "source_start_codepoint": source["start"],
            "source_end_codepoint": source["end"],
            "decision_outcome_object_id": decision_outcome_object_id,
            "event_at": resolved_event_at,
            "observed_at": observed_at,
            "exposure_level": exposure_level,
            "exposure_basis": event_exposure_basis,
            "uncertainty": event_uncertainty,
            "producer": "human-knowledge-review@0.1.0",
            "review": review,
            "evidence": event_evidence,
            "alternatives": event_alternatives,
        }
        item = KnowledgeEvent(id=new_id(), content_hash=_canonical_hash(payload), **payload)
        self.session.add(item)
        self.session.commit()
        return item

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
                    AnalysisRun.run_type == RUN_TYPE,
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

    def consumption_manifest(
        self, corpus_id: str, *, run_id: str | None = None
    ) -> dict[str, Any]:
        run = self._latest_knowledge_run(corpus_id, run_id)
        return self.consumption_manifest_for_run(run)

    def consumption_manifest_for_run(self, run: AnalysisRun) -> dict[str, Any]:
        from .outcomes import OutcomeService

        snapshot = self.session.get(CorpusSnapshot, run.snapshot_id)
        if snapshot is None:
            raise LookupError("knowledge-flow run snapshot not found")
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
        outcome_run_id = run.configuration.get("outcome_run_id")
        outcome_consumption_hash: str | None = None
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
            outcome_consumption_hash = OutcomeService(
                self.session
            ).consumption_manifest_for_run(outcome_run)["content_hash"]

        decision_bindings = self._decision_incorporation_bindings(run, events)
        body = {
            "schema": "hetaira.knowledge-consumption.v1",
            "knowledge_run_id": run.id,
            "snapshot_id": run.snapshot_id,
            "segmentation_run_id": run.configuration.get("segmentation_run_id"),
            "semantic_identity_run_id": run.configuration.get("semantic_identity_run_id"),
            "semantic_identity_state_hash": run.configuration.get("semantic_identity_state_hash"),
            "opportunity_set_id": run.configuration.get("opportunity_set_id"),
            "opportunity_set_hash": run.configuration.get("opportunity_set_hash"),
            "outcome_run_id": str(outcome_run_id) if outcome_run_id else None,
            "outcome_consumption_hash": outcome_consumption_hash,
            "event_count": len(events),
            "events": [
                {
                    "id": item.id,
                    "event_type": item.event_type,
                    "content_hash": item.content_hash,
                }
                for item in events
            ],
            "decision_incorporation_bindings": decision_bindings,
        }
        return {**body, "content_hash": _canonical_hash(body)}

    def payload(self, corpus_id: str, *, run_id: str | None = None) -> dict[str, Any]:
        run = self._latest_knowledge_run(corpus_id, run_id)
        events = list(
            self.session.scalars(
                select(KnowledgeEvent)
                .where(
                    KnowledgeEvent.analysis_run_id == run.id,
                    KnowledgeEvent.snapshot_id == run.snapshot_id,
                    KnowledgeEvent.corpus_id == corpus_id,
                )
                .order_by(
                    KnowledgeEvent.event_at,
                    KnowledgeEvent.created_at,
                    KnowledgeEvent.id,
                )
            )
        )
        exposure_evidence = self._exposure_evidence(run, events)
        source_avail = snapshot_availability(self.session, run.snapshot_id)
        revision_cache: dict[str, RevisionAvailability | None] = {}
        event_availabilities = {
            item.id: self._event_availability(item, revision_cache)
            for item in events
        }
        identity_scope = self._semantic_identity_scope(run, source_avail, events=events)
        outcome_scope = self._outcome_scope(run)
        temporal_scope = self._temporal_scope(
            run,
            source_avail,
            identity_scope,
            outcome_scope,
            event_availabilities,
            exposure_evidence,
        )
        consumption_manifest = self.consumption_manifest_for_run(run)
        traces = self._traces(
            events,
            exposure_evidence,
            event_availabilities=event_availabilities,
        )
        uptake_summaries = self._uptake_summaries(run, events, exposure_evidence)
        observation_coverage = OpportunityService(self.session).observation_coverage(
            str(run.configuration["opportunity_set_id"])
        )
        unavailable_reasons = [
            "knowledge_flow_is_provisional_until_independent_event_and_exposure_evaluation",
            "likely_and_potential_exposure_are_labeled_opportunity_proxies",
            "institutionalization_interpretation_is_not_validated",
        ]
        if temporal_scope["availability_status"] != KNOWN:
            unavailable_reasons.extend(temporal_scope["unknown_reasons"])
        return {
            "schema": "hetaira.knowledge-flow.v1",
            "analysis_version": str(run.configuration.get("analysis_version") or ANALYSIS_VERSION),
            "run": self._run_payload(run),
            "validity_report": provisional_validity_report(
                run_id=run.id,
                execution_status=run.status,
                sample_size=len(events),
                unavailable_reasons=list(dict.fromkeys(unavailable_reasons)),
            ),
            "temporal_scope": temporal_scope,
            "consumption_manifest": consumption_manifest,
            "dependencies": {
                "segmentation_run_id": run.configuration["segmentation_run_id"],
                "segmentation_fingerprint": run.configuration["segmentation_fingerprint"],
                "semantic_identity_run_id": run.configuration["semantic_identity_run_id"],
                "semantic_identity_state_hash": run.configuration[
                    "semantic_identity_state_hash"
                ],
                "opportunity_set_id": run.configuration["opportunity_set_id"],
                "opportunity_set_hash": run.configuration["opportunity_set_hash"],
                "observation_coverage": observation_coverage,
                "outcome_run_id": run.configuration.get("outcome_run_id"),
            },
            "event_types": sorted(EVENT_TYPES),
            "exposure_levels": ["OBSERVED", "LIKELY", "POTENTIAL", "UNKNOWN"],
            "events": [
                self._event_payload(item, availability=event_availabilities[item.id])
                for item in events
            ],
            "exposure_evidence": exposure_evidence,
            "traces": traces,
            "uptake_summaries": uptake_summaries,
            "guardrails": [
                "knowledge events are independently evidenced and never imply funnel stages",
                (
                    "a source-native reply proves message interaction, not concept read or "
                    "understanding"
                ),
                "reuse defaults to UNKNOWN prior exposure unless separate evidence exists",
                "acknowledgment does not imply endorsement",
                "temporal ordering alone never creates TRANSMITTED",
                "INTRODUCED means first observed in the selected window, never global origin",
                (
                    "decision incorporation requires a reached, unreversed DOM-03 decision plus "
                    "a prior matching uptake span"
                ),
                "repeated reuse does not establish institutionalization",
            ],
        }

    def _discover(
        self,
        run: AnalysisRun,
        segmentation: SegmentationRun,
        identity_payload: dict[str, Any],
    ) -> int:
        created = 0
        observed_at = datetime.now(UTC)
        pending_rows: list[dict[str, Any]] = []
        accepted_by_scope = (
            ("CONCEPT_MENTION", self._accepted_concept_mentions(identity_payload)),
            ("PROPOSITION_MENTION", self._accepted_proposition_mentions(identity_payload)),
        )
        revision_ids = [
            mention["revision_id"]
            for _scope, mentions in accepted_by_scope
            for mention in mentions
        ]
        source_by_revision = self._source_contexts(revision_ids, segmentation.id)
        participant_index = {
            source["sender_id"]: source["sender_id"]
            for source in source_by_revision.values()
            if source["sender_id"] is not None
        }
        conversation_index = {
            source["conversation_id"]: source["conversation_id"]
            for source in source_by_revision.values()
        }
        for subject_scope, mentions in accepted_by_scope:
            groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
            for mention in mentions:
                groups[mention["identity_key"]].append(mention)
            for group in groups.values():
                group.sort(
                    key=lambda item: (
                        item["occurred_at"],
                        item["message_id"],
                        item["start_codepoint"],
                        item["id"],
                    )
                )
                if not group:
                    continue
                first = group[0]
                first_source = source_by_revision[first["revision_id"]]
                introduction = self._deterministic_event(
                    run,
                    event_type="INTRODUCED",
                    subject_scope=subject_scope,
                    mention=first,
                    source=first_source,
                    actor_id=first_source["sender_id"],
                    observed_at=observed_at,
                    exposure_level="UNKNOWN",
                    exposure_basis={
                        "kind": "FIRST_OBSERVED_IN_SELECTED_WINDOW",
                        "concept_exposure_claim": False,
                    },
                    uncertainty={
                        "origin_scope": "FIRST_OBSERVED_IN_SELECTED_WINDOW",
                        "global_intellectual_origin": "NOT_ESTABLISHED",
                    },
                    alternatives=self._origin_alternatives(
                        run,
                        conversation_index[first_source["conversation_id"]],
                        [
                            {"kind": "INDEPENDENT_REINVENTION", "status": "POSSIBLE"},
                            {"kind": "UNOBSERVED_EXTERNAL_SOURCE", "status": "POSSIBLE"},
                        ],
                    ),
                )
                pending_rows.append(introduction)
                created += 1
                prior_sources = [first_source]
                for mention in group[1:]:
                    source = source_by_revision[mention["revision_id"]]
                    event = self._deterministic_event(
                        run,
                        event_type="REUSED",
                        subject_scope=subject_scope,
                        mention=mention,
                        source=source,
                        actor_id=source["sender_id"],
                        observed_at=observed_at,
                        exposure_level="UNKNOWN",
                        exposure_basis={
                            "kind": "UNKNOWN_PRIOR_EXPOSURE",
                            "concept_exposure_claim": False,
                        },
                        uncertainty={
                            "prior_exposure": "UNKNOWN",
                            "source_attribution": "UNKNOWN",
                        },
                        alternatives=[
                            *[
                                {
                                    "kind": "POSSIBLE_PRIOR_SOURCE",
                                    "participant_id": (
                                        participant_index.get(prior_source["sender_id"])
                                        if prior_source["sender_id"] is not None
                                        else None
                                    ),
                                    "message_id": prior_source["message_id"],
                                    "revision_id": prior_source["revision_id"],
                                }
                                for prior_source in prior_sources
                            ],
                            {"kind": "INDEPENDENT_REINVENTION", "status": "POSSIBLE"},
                            {"kind": "UNOBSERVED_EXTERNAL_SOURCE", "status": "POSSIBLE"},
                        ],
                    )
                    pending_rows.append(event)
                    created += 1
                    prior_sources.append(source)
        if pending_rows:
            _core_insert(self.session, KnowledgeEvent, pending_rows)
        self.session.flush()
        return created

    def _deterministic_event(
        self,
        run: AnalysisRun,
        *,
        event_type: str,
        subject_scope: str,
        mention: dict[str, Any],
        source: dict[str, Any],
        actor_id: str | None,
        observed_at: datetime,
        exposure_level: str,
        exposure_basis: dict[str, Any],
        uncertainty: dict[str, Any],
        alternatives: list[dict[str, Any]],
    ) -> dict[str, Any]:
        payload = {
            "corpus_id": self._corpus_id(run.snapshot_id),
            "snapshot_id": run.snapshot_id,
            "analysis_run_id": run.id,
            "semantic_identity_run_id": run.configuration["semantic_identity_run_id"],
            "segmentation_run_id": run.configuration["segmentation_run_id"],
            "event_type": event_type,
            "subject_scope": subject_scope,
            "subject_id": mention["id"],
            "identity_reference": mention["identity_reference"],
            "actor_id": actor_id,
            "source_participant_id": None,
            "recipient_id": None,
            "source_message_id": source["message_id"],
            "source_revision_id": source["revision_id"],
            "source_start_codepoint": mention["start_codepoint"],
            "source_end_codepoint": mention["end_codepoint"],
            "decision_outcome_object_id": None,
            "event_at": source["resolved_timestamp"],
            "observed_at": observed_at,
            "exposure_level": exposure_level,
            "exposure_basis": exposure_basis,
            "uncertainty": uncertainty,
            "producer": ANALYSIS_VERSION,
            "review": {
                "state": "PROVISIONAL",
                "human_reviewed": False,
                "definitive_claim": False,
            },
            "evidence": [
                {
                    "kind": "EXACT_SOURCE_SPAN",
                    "message_id": source["message_id"],
                    "revision_id": source["revision_id"],
                    "start_codepoint": mention["start_codepoint"],
                    "end_codepoint": mention["end_codepoint"],
                }
            ],
            "alternatives": alternatives,
        }
        return {
            "id": new_id(),
            "content_hash": _canonical_hash(payload),
            "created_at": now_utc(),
            **payload,
        }

    def _accepted_concept_mentions(self, payload: dict[str, Any]) -> list[dict[str, Any]]:
        cluster_by_mention: dict[str, dict[str, Any]] = {}
        for cluster in payload.get("concept_clusters", []):
            if not cluster.get("is_active", True):
                continue
            if cluster.get("identity_level") not in ACCEPTED_IDENTITY_LEVELS:
                continue
            reference = {
                "scope": "CONCEPT",
                "identity_level": cluster["identity_level"],
                "cluster_id": cluster["id"],
                "cluster_key": cluster["cluster_key"],
                "cluster_version": cluster["version"],
                "identity_key_version": cluster["identity_key_version"],
                "validation_status": cluster["validation_status"],
            }
            for member in cluster.get("members", []):
                cluster_by_mention[member["mention_id"]] = {
                    **reference,
                    "exact_identity_key": member.get("exact_identity_key"),
                    "membership_basis": member.get("membership_basis"),
                }
        accepted_mentions = [
            mention
            for mention in payload.get("concept_mentions", [])
            if cluster_by_mention.get(mention["id"]) is not None
        ]
        message_ids = {mention["message_id"] for mention in accepted_mentions}
        messages = {
            row.id: row
            for row in _fetch_scalar_rows(
                self.session,
                select(
                    Message.id,
                    Message.resolved_timestamp,
                    Message.conversation_id,
                    Message.sender_id,
                )
                .join(Conversation, Conversation.id == Message.conversation_id)
                .where(Message.id.in_(message_ids or {""})),
            )
        } if message_ids else {}
        rows: list[dict[str, Any]] = []
        for mention in accepted_mentions:
            reference = cluster_by_mention[mention["id"]]
            message = messages.get(mention["message_id"])
            if message is None:
                continue
            rows.append(
                {
                    **mention,
                    "occurred_at": message.resolved_timestamp,
                    "identity_reference": reference,
                    "identity_key": (
                        f"concept:{reference['cluster_id']}:v{reference['cluster_version']}"
                    ),
                }
            )
        return rows

    def _accepted_proposition_mentions(self, payload: dict[str, Any]) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for mention in payload.get("proposition_mentions", []):
            reference = mention.get("identity_reference")
            if reference is None or reference.get("identity_level") not in ACCEPTED_IDENTITY_LEVELS:
                continue
            scoped_reference = {"scope": "PROPOSITION", **reference}
            rows.append(
                {
                    **mention,
                    "identity_reference": scoped_reference,
                    "identity_key": (
                        f"proposition:{reference['cluster_id']}:v{reference['cluster_version']}"
                    ),
                }
            )
        return rows

    def _identity_state(self, payload: dict[str, Any]) -> dict[str, Any]:
        return {
            "proposition_mentions": {
                row["id"]: row.get("identity_reference")
                for row in payload.get("proposition_mentions", [])
            },
            "concept_clusters": [
                {
                    "id": row["id"],
                    "cluster_key": row["cluster_key"],
                    "version": row["version"],
                    "identity_level": row["identity_level"],
                    "members": row.get("members", []),
                }
                for row in payload.get("concept_clusters", [])
            ],
        }

    def _exposure_evidence(
        self,
        run: AnalysisRun,
        events: list[KnowledgeEvent],
    ) -> list[dict[str, Any]]:
        snapshot = self.session.get(CorpusSnapshot, run.snapshot_id)
        if snapshot is None:
            return []
        observation_artifacts = self._pinned_observation_artifacts(run)
        windows = {
            conversation_id: window
            for conversation_id, (_profile, window) in observation_artifacts.items()
        }
        introductions = self._introduction_anchors(run, events)
        memberships = _fetch_scalar_rows(
            self.session,
            select(
                SegmentationMembership.episode_id,
                SegmentationMembership.message_id,
                SegmentationMembership.revision_id,
                Message.sender_id,
                Message.resolved_timestamp,
                Message.conversation_id,
            )
            .join(Message, Message.id == SegmentationMembership.message_id)
            .join(Conversation, Conversation.id == Message.conversation_id)
            .join(
                SnapshotMessageRevision,
                SnapshotMessageRevision.message_id == Message.id,
            )
            .where(
                SegmentationMembership.segmentation_run_id
                == run.configuration["segmentation_run_id"],
                Conversation.corpus_id == snapshot.corpus_id,
                SnapshotMessageRevision.snapshot_id == run.snapshot_id,
            )
            .order_by(Message.resolved_timestamp, Message.id),
        )
        by_episode: dict[str, list[Any]] = defaultdict(list)
        by_message_membership: dict[str, Any] = {}
        for membership in memberships:
            by_episode[membership.episode_id].append(membership)
            by_message_membership[membership.message_id] = membership

        src_smr = aliased(SnapshotMessageRevision)
        tgt_smr = aliased(SnapshotMessageRevision)
        src_msg = aliased(Message)
        tgt_msg = aliased(Message)
        src_conv = aliased(Conversation)
        tgt_conv = aliased(Conversation)

        risk_rows = _fetch_scalar_rows(
            self.session,
            select(
                RiskSet.event_message_id,
                RiskSet.eligible_receiver_ids,
            ).where(RiskSet.opportunity_set_id == run.configuration["opportunity_set_id"]),
        )
        risk_by_message = {row.event_message_id: row for row in risk_rows}
        reply_rows = _fetch_scalar_rows(
            self.session,
            select(
                ResponseRelation.id.label("relation_id"),
                ResponseRelation.target_message_id,
                src_msg.id.label("reply_id"),
                src_msg.sender_id.label("reply_sender_id"),
                src_msg.resolved_timestamp.label("reply_resolved_timestamp"),
                tgt_msg.conversation_id.label("target_conversation_id"),
            )
            .join(src_msg, src_msg.id == ResponseRelation.source_message_id)
            .join(tgt_msg, tgt_msg.id == ResponseRelation.target_message_id)
            .join(src_conv, src_conv.id == src_msg.conversation_id)
            .join(tgt_conv, tgt_conv.id == tgt_msg.conversation_id)
            .join(src_smr, src_smr.message_id == src_msg.id)
            .join(tgt_smr, tgt_smr.message_id == tgt_msg.id)
            .where(
                ResponseRelation.explicit.is_(True),
                ResponseRelation.relation_type == "REPLIES_TO",
                ResponseRelation.run_id.is_(None),
                ResponseRelation.snapshot_id.is_(None),
                src_smr.snapshot_id == run.snapshot_id,
                tgt_smr.snapshot_id == run.snapshot_id,
                src_conv.corpus_id == snapshot.corpus_id,
                tgt_conv.corpus_id == snapshot.corpus_id,
                src_msg.conversation_id == tgt_msg.conversation_id,
            )
            .order_by(src_msg.resolved_timestamp, ResponseRelation.id),
        )
        replies_by_target: dict[str, list[Any]] = defaultdict(list)
        for reply_row in reply_rows:
            replies_by_target[reply_row.target_message_id].append(reply_row)

        evidence_rows: list[dict[str, Any]] = []
        for introduction in introductions:
            identity_key = self._identity_key(introduction.identity_reference)
            reuse_message_ids = {
                str(item.source_message_id)
                for item in events
                if item.event_type == "REUSED"
                and self._identity_key(item.identity_reference) == identity_key
                and item.source_message_id is not None
            }
            membership = by_message_membership.get(str(introduction.source_message_id))
            if membership is None:
                continue
            episode_rows = by_episode[membership.episode_id]
            source_time = self._aware(introduction.event_at)
            source_actor = introduction.actor_id
            participant_activity: dict[str, list[tuple[str, datetime]]] = defaultdict(list)
            for message in episode_rows:
                if message.sender_id is not None:
                    participant_activity[message.sender_id].append(
                        (message.message_id, self._aware(message.resolved_timestamp))
                    )

            risk = risk_by_message.get(str(introduction.source_message_id))
            candidate_ids = set(risk.eligible_receiver_ids if risk is not None else [])
            candidate_ids.update(participant_activity)
            candidate_ids.discard(source_actor)
            for participant_id in sorted(candidate_ids):
                activity = participant_activity.get(participant_id, [])
                before = any(value < source_time for _message_id, value in activity)
                after = any(
                    value > source_time and message_id not in reuse_message_ids
                    for message_id, value in activity
                )
                if before and after:
                    level = "LIKELY"
                    basis = "ACTIVE_EPISODE_PARTICIPATION_BRACKETS_SOURCE"
                elif before:
                    level = "POTENTIAL"
                    basis = "PRIOR_SAME_EPISODE_PARTICIPATION"
                elif risk is not None and participant_id in risk.eligible_receiver_ids:
                    level = "POTENTIAL"
                    basis = "RECEIVER_CHOICE_OPPORTUNITY_PROXY"
                else:
                    continue
                evidence_rows.append(
                    {
                        "identity_reference": introduction.identity_reference,
                        "subject_id": introduction.subject_id,
                        "source_message_id": introduction.source_message_id,
                        "participant_id": participant_id,
                        "exposure_level": level,
                        "concept_exposure_level": level,
                        "basis": basis,
                        "concept_read_status": "UNKNOWN",
                        "creates_exposed_event": False,
                        "read_receipt_claim": False,
                        "endorsement_claim": False,
                        "retrospective_proxy_uses_future_bracket": (
                            basis == "ACTIVE_EPISODE_PARTICIPATION_BRACKETS_SOURCE"
                        ),
                        "predictive_eligible": False,
                        "temporal_scope_basis": (
                            "FULL_EPISODE_RETROSPECTIVE_BRACKET"
                            if basis == "ACTIVE_EPISODE_PARTICIPATION_BRACKETS_SOURCE"
                            else "PRIOR_EVENT_OPPORTUNITY_PROXY"
                        ),
                    }
                )

            for reply_row in replies_by_target.get(str(introduction.source_message_id), []):
                if (
                    reply_row.reply_id not in by_message_membership
                    or reply_row.reply_sender_id is None
                    or reply_row.reply_sender_id == source_actor
                ):
                    continue
                target_window = windows.get(reply_row.target_conversation_id)
                target_censor_at = (
                    self._aware(target_window.censor_at)
                    if target_window is not None and target_window.censor_at is not None
                    else None
                )
                reply_at = self._aware(reply_row.reply_resolved_timestamp)
                if reply_at < source_time or (
                    target_censor_at is not None and reply_at > target_censor_at
                ):
                    continue
                evidence_rows.append(
                    {
                        "identity_reference": introduction.identity_reference,
                        "subject_id": introduction.subject_id,
                        "source_message_id": introduction.source_message_id,
                        "participant_id": reply_row.reply_sender_id,
                        "exposure_level": "OBSERVED",
                        "concept_exposure_level": "UNKNOWN",
                        "basis": "SOURCE_NATIVE_MESSAGE_INTERACTION_ONLY",
                        "concept_read_status": "UNKNOWN",
                        "creates_exposed_event": False,
                        "read_receipt_claim": False,
                        "endorsement_claim": False,
                        "retrospective_proxy_uses_future_bracket": False,
                        "predictive_eligible": False,
                        "temporal_scope_basis": "SOURCE_NATIVE_REPLY_INTERACTION",
                        "reply_message_id": reply_row.reply_id,
                        "relation_id": reply_row.relation_id,
                    }
                )
        return evidence_rows

    def _uptake_summaries(
        self,
        run: AnalysisRun,
        events: list[KnowledgeEvent],
        exposure_evidence: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        observation_artifacts = self._pinned_observation_artifacts(run)
        windows = {
            conversation_id: window
            for conversation_id, (_profile, window) in observation_artifacts.items()
        }
        introductions = self._introduction_anchors(run, events)
        reuses = [
            row
            for row in events
            if row.event_type == "REUSED"
            and row.review.get("state") in {"PROVISIONAL", "CONFIRMED", "REJECTED"}
        ]
        exposed = [
            row
            for row in events
            if row.event_type == "EXPOSED" and row.review.get("state") == "CONFIRMED"
        ]
        result: list[dict[str, Any]] = []
        for intro in introductions:
            identity_key = self._identity_key(intro.identity_reference)
            intro_at = self._aware(intro.event_at)
            source_message = None
            if intro.source_message_id is not None:
                source_rows = _fetch_scalar_rows(
                    self.session,
                    select(Message.id, Message.conversation_id)
                    .join(Conversation, Conversation.id == Message.conversation_id)
                    .where(Message.id == intro.source_message_id),
                )
                source_message = source_rows[0] if source_rows else None
            window = (
                windows.get(source_message.conversation_id)
                if source_message is not None
                else None
            )
            profile = (
                observation_artifacts.get(source_message.conversation_id, (None, None))[0]
                if source_message is not None
                else None
            )
            censor_at = (
                self._aware(window.censor_at)
                if window is not None and window.censor_at is not None
                else None
            )
            horizon = {
                "start_at": intro_at,
                "window_start_at": window.observed_start_at if window is not None else None,
                "window_end_at": window.observed_end_at if window is not None else None,
                "censor_at": censor_at,
                "observation_profile_id": profile.id if profile is not None else None,
                "observation_profile_hash": profile.content_hash if profile is not None else None,
                "observation_window_id": window.id if window is not None else None,
                "observation_window_hash": window.content_hash if window is not None else None,
                "basis": "PINNED_OPPORTUNITY_OBSERVATION_PROFILE",
            }
            proxy_rows = [
                row
                for row in exposure_evidence
                if self._identity_key(row["identity_reference"]) == identity_key
            ]
            manual_observed = [
                row
                for row in exposed
                if self._identity_key(row.identity_reference) == identity_key
                and row.actor_id is not None
                and self._aware(row.event_at) >= intro_at
                and (censor_at is None or self._aware(row.event_at) <= censor_at)
            ]
            identity_reuses = self._deduplicate_reuse_occurrences(
                [
                    row
                    for row in reuses
                    if self._identity_key(row.identity_reference) == identity_key
                ]
            )
            prior_uptake_actors = {
                str(row.actor_id)
                for row in identity_reuses
                if row.actor_id is not None and self._aware(row.event_at) < intro_at
            }
            excluded_actors = set(prior_uptake_actors)
            if intro.actor_id is not None:
                excluded_actors.add(str(intro.actor_id))
            eligible_reuses = [
                row
                for row in identity_reuses
                if row.actor_id is not None
                and str(row.actor_id) not in excluded_actors
                and self._aware(row.event_at) > intro_at
                and (censor_at is None or self._aware(row.event_at) <= censor_at)
            ]
            post_censor_reuses = [
                row
                for row in identity_reuses
                if row.actor_id is not None
                and str(row.actor_id) not in excluded_actors
                and censor_at is not None
                and self._aware(row.event_at) > intro_at
                and self._aware(row.event_at) > censor_at
            ]

            actor_levels: dict[str, str] = {}
            for row in proxy_rows:
                participant_id = str(row["participant_id"])
                if participant_id in excluded_actors:
                    continue
                level = str(row.get("concept_exposure_level", "UNKNOWN"))
                current = actor_levels.get(participant_id)
                if current is None or self._exposure_rank(level) > self._exposure_rank(current):
                    actor_levels[participant_id] = level
            for row in manual_observed:
                participant_id = str(row.actor_id)
                if participant_id not in excluded_actors:
                    actor_levels[participant_id] = "OBSERVED"

            for row in eligible_reuses:
                participant_id = str(row.actor_id)
                if participant_id not in actor_levels:
                    actor_levels[participant_id] = "UNKNOWN"

            strata = []
            for level in ("OBSERVED", "LIKELY", "POTENTIAL", "UNKNOWN"):
                actors = sorted(
                    participant_id
                    for participant_id, actor_level in actor_levels.items()
                    if actor_level == level
                )
                first_count = 0
                repeat_count = 0
                for participant_id in actors:
                    count = sum(str(row.actor_id) == participant_id for row in eligible_reuses)
                    if count:
                        first_count += 1
                        repeat_count += max(0, count - 1)
                denominator = len(actors)
                strata.append(
                    {
                        "exposure_level": level,
                        "denominator": denominator,
                        "first_uptake": first_count,
                        "repeat_uptake": repeat_count,
                        "first_uptake_rate": (
                            first_count / denominator if denominator else None
                        ),
                        "rate_semantics": (
                            "DESCRIPTIVE_OBSERVED_REUSE_RATE_NOT_INFLUENCE_PROBABILITY"
                        ),
                    }
                )
            result.append(
                {
                    "identity_reference": intro.identity_reference,
                    "introduced_event_id": intro.id,
                    "population_definition": (
                        "actor×concept pairs with concept-specific observed exposure, declared "
                        "episode/opportunity proxies, or observed reuse with unknown exposure; "
                        "the introducing actor and actors with observed prior reuse are excluded"
                    ),
                    "observation_horizon": horizon,
                    "prior_uptake_exclusion": (
                        "exclude introducing actor and any actor with observed REUSED before the "
                        "selected introduction; unobserved prior history remains censored"
                    ),
                    "prior_uptake_excluded_actor_count": len(prior_uptake_actors),
                    "introducing_actor_excluded": intro.actor_id is not None,
                    "censoring": {
                        "policy": "pinned ObservationWindow.censor_at",
                        "unknown_prior_history_retained": True,
                        "post_censor_reuse_excluded": len(post_censor_reuses),
                        "export_cutoff_status": (
                            window.export_cutoff_status if window is not None else "UNKNOWN"
                        ),
                        "censor_basis": window.censor_basis if window is not None else None,
                        "prior_history_status": (
                            window.prior_history_status if window is not None else "UNKNOWN"
                        ),
                    },
                    "uptake_event": "REUSED",
                    "strata": strata,
                }
            )
        return result

    def _traces(
        self,
        events: list[KnowledgeEvent],
        exposure_evidence: list[dict[str, Any]],
        *,
        event_availabilities: dict[str, dict[str, Any]] | None = None,
    ) -> list[dict[str, Any]]:
        grouped: dict[str, list[KnowledgeEvent]] = defaultdict(list)
        for event in events:
            grouped[self._identity_key(event.identity_reference)].append(event)
        traces = []
        for key, rows in sorted(grouped.items()):
            rows.sort(
                key=lambda item: (
                    self._aware(item.event_at),
                    self._aware(item.created_at),
                    item.id,
                )
            )
            exposure = [
                item
                for item in exposure_evidence
                if self._identity_key(item["identity_reference"]) == key
            ]
            gaps: list[str] = []
            reused = [
                item
                for item in rows
                if item.event_type == "REUSED"
                and item.review.get("state") in {"PROVISIONAL", "CONFIRMED"}
            ]
            if reused and not any(
                item.event_type == "EXPOSED" and item.review.get("state") == "CONFIRMED"
                for item in rows
            ):
                gaps.append("concept_specific_observed_exposure_unavailable")
            if any(item.exposure_level == "UNKNOWN" for item in reused):
                gaps.append("prior_exposure_unknown_for_reuse")
            if any(item.uncertainty.get("source_attribution") == "UNKNOWN" for item in reused):
                gaps.append("source_attribution_unknown_for_reuse")
            if any(
                alternative.get("kind") == "PRIOR_HISTORY"
                and alternative.get("status") != "COMPLETE"
                for item in rows
                for alternative in item.alternatives
            ):
                gaps.append("prior_history_incomplete_or_unknown")
            traces.append(
                {
                    "identity_reference": rows[0].identity_reference,
                    "events": [
                        self._event_payload(
                            item,
                            availability=(
                                event_availabilities.get(item.id)
                                if event_availabilities is not None
                                else None
                            ),
                        )
                        for item in rows
                    ],
                    "opportunities_and_exposure": exposure,
                    "gaps": gaps,
                    "alternatives": [
                        alternative
                        for item in rows
                        for alternative in item.alternatives
                    ],
                }
            )
        return traces

    def _frozen_subject(
        self,
        run: AnalysisRun,
        subject_scope: str,
        subject_id: str,
    ) -> tuple[ConceptMention | PropositionMention, dict[str, Any]]:
        identity_run_id = str(run.configuration["semantic_identity_run_id"])
        payload = SemanticIdentityService(self.session).payload(
            self._corpus_id(run.snapshot_id), run_id=identity_run_id
        )
        current_hash = _canonical_hash(self._identity_state(payload))
        if current_hash != run.configuration["semantic_identity_state_hash"]:
            raise ValueError(
                "semantic identity changed after this knowledge-flow run; create a new run "
                "before adding a reviewed event"
            )
        if subject_scope == "CONCEPT_MENTION":
            mention = self.session.get(ConceptMention, subject_id)
            if mention is None or mention.run_id != identity_run_id:
                raise LookupError("concept mention not found in the pinned identity run")
            accepted = {
                row["id"]: row["identity_reference"]
                for row in self._accepted_concept_mentions(payload)
            }
            reference = accepted.get(subject_id)
            if reference is None:
                raise ValueError("concept mention lacks accepted exact/reviewed identity")
            return mention, reference

        proposition = self.session.get(PropositionMention, subject_id)
        if proposition is None:
            raise LookupError("proposition mention not found")
        row = next(
            (item for item in payload["proposition_mentions"] if item["id"] == subject_id),
            None,
        )
        if row is None:
            raise ValueError("proposition mention does not belong to the pinned identity run")
        reference = row.get("identity_reference")
        if reference is None or reference.get("identity_level") not in ACCEPTED_IDENTITY_LEVELS:
            raise ValueError("proposition mention lacks accepted exact/reviewed identity")
        return proposition, {"scope": "PROPOSITION", **reference}

    def _source_span(
        self,
        run: AnalysisRun,
        source_revision_id: str | None,
        start: int | None,
        end: int | None,
        subject: ConceptMention | PropositionMention,
    ) -> dict[str, Any]:
        if isinstance(subject, ConceptMention):
            default_revision_id = subject.revision_id
            default_start = subject.start_codepoint
            default_end = subject.end_codepoint
        else:
            span = self._proposition_span(subject)
            default_revision_id = span["revision"].id
            default_start = span["start"]
            default_end = span["end"]
        revision_id = source_revision_id or default_revision_id
        resolved_start = default_start if start is None else start
        resolved_end = default_end if end is None else end
        revision = self.session.get(MessageRevision, revision_id)
        if revision is None:
            raise LookupError("source revision not found")
        if not 0 <= resolved_start < resolved_end <= len(revision.text):
            raise ValueError("source span is outside the source revision")
        snapshot_member = self.session.scalar(
            select(SnapshotMessageRevision).where(
                SnapshotMessageRevision.snapshot_id == run.snapshot_id,
                SnapshotMessageRevision.revision_id == revision.id,
            )
        )
        if snapshot_member is None:
            raise ValueError("source revision is not part of the knowledge-flow snapshot")
        message = self.session.get(Message, revision.message_id)
        if message is None:
            raise LookupError("source message not found")
        return {
            "revision": revision,
            "message": message,
            "start": resolved_start,
            "end": resolved_end,
            "exact_text": revision.text[resolved_start:resolved_end],
        }

    def _validate_transmission(
        self,
        source_participant_id: str | None,
        recipient_id: str | None,
        evidence: list[dict[str, Any]],
    ) -> None:
        if source_participant_id is None or recipient_id is None:
            raise ValueError("TRANSMITTED requires both source and recipient attribution")
        if source_participant_id == recipient_id:
            raise ValueError("TRANSMITTED source and recipient must differ")
        attributed = any(
            item.get("kind") == "TRANSMISSION_ATTRIBUTION"
            and item.get("source_participant_id") == source_participant_id
            and item.get("recipient_id") == recipient_id
            for item in evidence
        )
        if not attributed:
            raise ValueError(
                "TRANSMITTED requires explicit source-recipient attribution evidence"
            )

    def _validate_decision_incorporation(
        self,
        run: AnalysisRun,
        outcome_object_id: str | None,
        event_at: datetime,
        source: dict[str, Any],
        identity_reference: dict[str, Any],
    ) -> KnowledgeEvent:
        if outcome_object_id is None:
            raise ValueError("decision incorporation requires a DOM-03 decision object")
        outcome = self.session.get(OutcomeObject, outcome_object_id)
        if outcome is None or outcome.object_type != "DECISION":
            raise ValueError("decision incorporation requires a DOM-03 Decision")
        if outcome.snapshot_id != run.snapshot_id:
            raise ValueError("decision and knowledge event must belong to the same snapshot")
        pinned_outcome_run_id = run.configuration.get("outcome_run_id")
        if pinned_outcome_run_id is None:
            raise ValueError(
                "decision incorporation requires a knowledge-flow run pinned to an outcome run"
            )
        if outcome.discovery_run_id != pinned_outcome_run_id:
            raise ValueError("decision must belong to the pinned DOM-03 outcome run")
        history = list(
            self.session.scalars(
                select(OutcomeEvent)
                .where(OutcomeEvent.outcome_object_id == outcome.id)
                .order_by(OutcomeEvent.occurred_at, OutcomeEvent.sequence)
            )
        )
        accepted_before = sorted(
            [
                row
                for row in history
                if row.review.get("state") == "CONFIRMED"
                and self._aware(row.occurred_at) <= self._aware(event_at)
            ],
            key=lambda row: (self._aware(row.occurred_at), row.sequence, row.id),
        )
        if not accepted_before:
            raise ValueError(
                "decision must be confirmed reached and not reversed before incorporation"
            )
        latest_at = self._aware(accepted_before[-1].occurred_at)
        tied_statuses = {
            row.status
            for row in accepted_before
            if self._aware(row.occurred_at) == latest_at
        }
        if len(tied_statuses) > 1:
            raise ValueError(
                "decision has conflicting confirmed statuses at the latest timestamp "
                "before incorporation"
            )
        if accepted_before[-1].status != "reached":
            raise ValueError(
                "decision must be confirmed reached and not reversed before incorporation"
            )
        if source["start"] is None or source["end"] is None or not source["exact_text"]:
            raise ValueError("decision incorporation requires an exact supporting uptake span")
        identity_key = self._identity_key(identity_reference)
        uptake = next(
            (
                row
                for row in self.session.scalars(
                    select(KnowledgeEvent)
                    .where(
                        KnowledgeEvent.analysis_run_id == run.id,
                        KnowledgeEvent.event_type.in_(["REUSED", "ENDORSED"]),
                        KnowledgeEvent.source_revision_id == source["revision"].id,
                        KnowledgeEvent.source_start_codepoint == source["start"],
                        KnowledgeEvent.source_end_codepoint == source["end"],
                    )
                    .order_by(KnowledgeEvent.event_at, KnowledgeEvent.id)
                )
                if self._identity_key(row.identity_reference) == identity_key
                and self._aware(row.event_at) < self._aware(event_at)
                and row.review.get("state") in {"PROVISIONAL", "CONFIRMED"}
            ),
            None,
        )
        if uptake is None:
            raise ValueError(
                "decision incorporation requires a prior uptake event matching the supporting span"
            )
        return uptake

    def _earlier_identity_mention(
        self,
        run: AnalysisRun,
        identity_reference: dict[str, Any],
        event_at: datetime,
        *,
        exclude_subject_id: str,
    ) -> KnowledgeEvent | None:
        key = self._identity_key(identity_reference)
        for row in self.session.scalars(
            select(KnowledgeEvent)
            .where(KnowledgeEvent.analysis_run_id == run.id)
            .order_by(KnowledgeEvent.event_at, KnowledgeEvent.id)
        ):
            if (
                row.subject_id != exclude_subject_id
                and self._aware(row.event_at) < self._aware(event_at)
                and self._identity_key(row.identity_reference) == key
            ):
                return row
        return None

    def _origin_alternatives(
        self,
        run: AnalysisRun,
        conversation_id: str,
        alternatives: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        result = list(alternatives)
        artifacts = self._pinned_observation_artifacts(run).get(conversation_id)
        if artifacts is None:
            result.append({"kind": "PRIOR_HISTORY", "status": "UNKNOWN"})
            return result
        _profile, window = artifacts
        if window.prior_history_status != "COMPLETE":
            result.append(
                {
                    "kind": "PRIOR_HISTORY",
                    "status": window.prior_history_status,
                }
            )
        return result

    def _observation_windows(self, run: AnalysisRun) -> list[ObservationWindow]:
        return [window for _profile, window in self._pinned_observation_artifacts(run).values()]

    def _pinned_observation_artifacts(
        self, run: AnalysisRun
    ) -> dict[str, tuple[SourceCompletenessProfile, ObservationWindow]]:
        opportunity_set = self.session.get(
            OpportunitySet,
            str(run.configuration["opportunity_set_id"]),
        )
        if opportunity_set is None:
            raise LookupError("pinned opportunity set not found")
        if opportunity_set.content_hash != run.configuration.get("opportunity_set_hash"):
            raise ValueError("pinned opportunity set hash mismatch")
        if set(opportunity_set.observation_profile_ids) != set(
            opportunity_set.observation_profile_hashes
        ):
            raise ValueError("pinned observation profile maps are inconsistent")

        artifacts: dict[str, tuple[SourceCompletenessProfile, ObservationWindow]] = {}
        for conversation_id, profile_id in sorted(opportunity_set.observation_profile_ids.items()):
            profile = self.session.get(SourceCompletenessProfile, profile_id)
            if profile is None:
                raise LookupError("pinned observation profile not found")
            if profile.content_hash != opportunity_set.observation_profile_hashes[conversation_id]:
                raise ValueError("pinned observation profile hash mismatch")
            if profile.snapshot_id != run.snapshot_id or profile.conversation_id != conversation_id:
                raise ValueError("pinned observation profile scope mismatch")
            window = self.session.get(ObservationWindow, profile.observation_window_id)
            if window is None:
                raise LookupError("pinned observation window not found")
            if window.snapshot_id != run.snapshot_id or window.conversation_id != conversation_id:
                raise ValueError("pinned observation window scope mismatch")
            artifacts[conversation_id] = (profile, window)
        return artifacts

    def _source_contexts(
        self, revision_ids: list[str], segmentation_run_id: str
    ) -> dict[str, dict[str, Any]]:
        unique_ids = list(dict.fromkeys(revision_ids))
        if not unique_ids:
            return {}
        revisions = {
            row.id: row
            for row in _fetch_scalar_rows(
                self.session,
                select(MessageRevision.id, MessageRevision.message_id).where(
                    MessageRevision.id.in_(unique_ids)
                ),
            )
        }
        message_ids = {row.message_id for row in revisions.values()}
        messages = {
            row.id: row
            for row in _fetch_scalar_rows(
                self.session,
                select(
                    Message.id,
                    Message.sender_id,
                    Message.conversation_id,
                    Message.resolved_timestamp,
                )
                .join(Conversation, Conversation.id == Message.conversation_id)
                .where(Message.id.in_(message_ids or {""})),
            )
        } if message_ids else {}
        memberships = {
            row.revision_id: row
            for row in _fetch_scalar_rows(
                self.session,
                select(
                    SegmentationMembership.revision_id,
                    SegmentationMembership.episode_id,
                    SegmentationMembership.message_id,
                ).where(
                    SegmentationMembership.segmentation_run_id == segmentation_run_id,
                    SegmentationMembership.revision_id.in_(unique_ids),
                ),
            )
        }
        output: dict[str, dict[str, Any]] = {}
        for revision_id in unique_ids:
            revision = revisions.get(revision_id)
            if revision is None:
                raise LookupError("source revision not found")
            message = messages.get(revision.message_id)
            if message is None:
                raise LookupError("source message not found")
            membership = memberships.get(revision.id)
            if membership is None:
                raise ValueError("source revision is outside the pinned segmentation")
            output[revision_id] = {
                "message_id": message.id,
                "revision_id": revision.id,
                "sender_id": message.sender_id,
                "conversation_id": message.conversation_id,
                "resolved_timestamp": message.resolved_timestamp,
                "episode_id": membership.episode_id,
            }
        return output

    def _source_context(self, revision_id: str, segmentation_run_id: str) -> dict[str, Any]:
        return self._source_contexts([revision_id], segmentation_run_id)[revision_id]

    def _proposition_span(self, proposition: PropositionMention) -> dict[str, Any]:
        from .models import Span

        span = self.session.get(Span, proposition.span_id)
        if span is None:
            raise LookupError("proposition span not found")
        revision = self.session.get(MessageRevision, span.revision_id)
        if revision is None:
            raise LookupError("proposition revision not found")
        return {
            "revision": revision,
            "start": span.start_codepoint,
            "end": span.end_codepoint,
        }

    def _snapshot(self, corpus_id: str, snapshot_id: str | None) -> CorpusSnapshot:
        snapshot = (
            self.session.get(CorpusSnapshot, snapshot_id)
            if snapshot_id is not None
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
        return snapshot

    def _segmentation(
        self,
        corpus_id: str,
        snapshot: CorpusSnapshot,
        run_id: str | None,
    ) -> SegmentationRun:
        service = SnapshotSegmentationService(self.session)
        if run_id is None:
            return service.build(snapshot.id)
        segmentation = service.latest(corpus_id, snapshot_id=snapshot.id, run_id=run_id)
        if segmentation is None:
            raise LookupError("segmentation run not found")
        if segmentation.status != "completed":
            raise ValueError("segmentation run is not completed")
        return segmentation

    def _dependency_run(
        self,
        snapshot_id: str,
        run_type: str,
        run_id: str | None,
    ) -> AnalysisRun | None:
        if run_id is not None:
            run = self.session.get(AnalysisRun, run_id)
            if run is None:
                raise LookupError(f"{run_type} run not found")
            if run.snapshot_id != snapshot_id or run.run_type != run_type:
                raise ValueError(f"selected run is not a {run_type} run for this snapshot")
            if run.status != "completed":
                raise ValueError(f"selected {run_type} run is not completed")
            return run
        return self.session.scalar(
            select(AnalysisRun)
            .where(
                AnalysisRun.snapshot_id == snapshot_id,
                AnalysisRun.run_type == run_type,
                AnalysisRun.status == "completed",
            )
            .order_by(AnalysisRun.completed_at.desc(), AnalysisRun.id.desc())
        )

    def _latest_knowledge_run(self, corpus_id: str, run_id: str | None) -> AnalysisRun:
        if run_id is not None:
            return self._knowledge_run(corpus_id, run_id)
        snapshot = self._snapshot(corpus_id, None)
        run = self.session.scalar(
            select(AnalysisRun)
            .where(
                AnalysisRun.snapshot_id == snapshot.id,
                AnalysisRun.run_type == RUN_TYPE,
                AnalysisRun.status == "completed",
            )
            .order_by(AnalysisRun.completed_at.desc(), AnalysisRun.id.desc())
        )
        if run is None:
            raise LookupError("knowledge-flow run not found")
        return run

    def _knowledge_run(self, corpus_id: str, run_id: str) -> AnalysisRun:
        run = self.session.get(AnalysisRun, run_id)
        if run is None:
            raise LookupError("knowledge-flow run not found")
        if run.run_type != RUN_TYPE:
            raise ValueError("analysis run must be a knowledge-flow run")
        if self._corpus_id(run.snapshot_id) != corpus_id:
            raise ValueError("knowledge-flow run does not belong to the corpus")
        if run.status != "completed":
            raise ValueError("knowledge-flow run is not completed")
        return run

    def _corpus_id(self, snapshot_id: str) -> str:
        snapshot = self.session.get(CorpusSnapshot, snapshot_id)
        if snapshot is None:
            raise LookupError("corpus snapshot not found")
        return snapshot.corpus_id

    def _require_participant(self, corpus_id: str, participant_id: str) -> Participant:
        participant = self.session.get(Participant, participant_id)
        if participant is None:
            raise LookupError("participant not found")
        if participant.corpus_id != corpus_id:
            raise ValueError("participant does not belong to the corpus")
        return participant

    @staticmethod
    def _uses_canonical_introduction_anchors(run: AnalysisRun) -> bool:
        return run.configuration.get("analysis_version") == ANALYSIS_VERSION

    def _deterministic_introduction_anchor(
        self,
        run: AnalysisRun,
        identity_reference: dict[str, Any],
    ) -> KnowledgeEvent | None:
        identity_key = self._identity_key(identity_reference)
        candidates = [
            row
            for row in self.session.scalars(
                select(KnowledgeEvent)
                .where(
                    KnowledgeEvent.analysis_run_id == run.id,
                    KnowledgeEvent.event_type == "INTRODUCED",
                    KnowledgeEvent.producer == ANALYSIS_VERSION,
                )
                .order_by(
                    KnowledgeEvent.event_at,
                    KnowledgeEvent.created_at,
                    KnowledgeEvent.id,
                )
            )
            if self._identity_key(row.identity_reference) == identity_key
        ]
        return candidates[0] if candidates else None

    def _introduction_anchors(
        self,
        run: AnalysisRun,
        events: list[KnowledgeEvent],
    ) -> list[KnowledgeEvent]:
        introductions = [row for row in events if row.event_type == "INTRODUCED"]
        if not self._uses_canonical_introduction_anchors(run):
            return introductions

        by_identity: dict[str, list[KnowledgeEvent]] = defaultdict(list)
        for row in introductions:
            by_identity[self._identity_key(row.identity_reference)].append(row)

        anchors: list[KnowledgeEvent] = []
        for rows in by_identity.values():
            deterministic = [row for row in rows if row.producer == ANALYSIS_VERSION]
            eligible = deterministic or [
                row
                for row in rows
                if row.review.get("state") in {"PROVISIONAL", "CONFIRMED"}
            ]
            if not eligible:
                continue
            anchors.append(
                min(
                    eligible,
                    key=lambda row: (
                        self._aware(row.event_at),
                        self._aware(row.created_at),
                        row.id,
                    ),
                )
            )
        anchors.sort(
            key=lambda row: (
                self._aware(row.event_at),
                self._identity_key(row.identity_reference),
                row.id,
            )
        )
        return anchors

    @staticmethod
    def _identity_key(reference: dict[str, Any]) -> str:
        scope = reference.get("scope", "UNKNOWN")
        cluster_id = reference.get("cluster_id")
        version = reference.get("cluster_version")
        if cluster_id is not None:
            return f"{scope}:{cluster_id}:v{version}"
        return f"{scope}:{_canonical_hash(reference)}"

    @staticmethod
    def _exposure_rank(level: str) -> int:
        return {"UNKNOWN": 0, "POTENTIAL": 1, "LIKELY": 2, "OBSERVED": 3}.get(level, 0)

    @staticmethod
    def _reuse_occurrence_key(row: KnowledgeEvent) -> tuple[Any, ...]:
        if row.source_revision_id is not None:
            return (
                "span",
                str(row.actor_id),
                str(row.source_revision_id),
                row.source_start_codepoint,
                row.source_end_codepoint,
            )
        if row.source_message_id is not None:
            return (
                "message",
                str(row.actor_id),
                str(row.source_message_id),
                row.source_start_codepoint,
                row.source_end_codepoint,
            )
        return ("event", row.id)

    @classmethod
    def _deduplicate_reuse_occurrences(
        cls,
        rows: list[KnowledgeEvent],
    ) -> list[KnowledgeEvent]:
        by_key: dict[tuple[Any, ...], KnowledgeEvent] = {}
        for row in rows:
            key = cls._reuse_occurrence_key(row)
            existing = by_key.get(key)
            if existing is None:
                by_key[key] = row
                continue
            row_reviewed = row.review.get("state") in {"CONFIRMED", "REJECTED"}
            existing_reviewed = existing.review.get("state") in {"CONFIRMED", "REJECTED"}
            if row_reviewed and not existing_reviewed:
                by_key[key] = row
            elif row_reviewed and existing_reviewed:
                if (cls._aware(row.observed_at), row.id) > (
                    cls._aware(existing.observed_at),
                    existing.id,
                ):
                    by_key[key] = row
            elif not row_reviewed and not existing_reviewed and (
                cls._aware(row.event_at),
                row.id,
            ) < (cls._aware(existing.event_at), existing.id):
                by_key[key] = row
        return [
            row
            for row in by_key.values()
            if row.review.get("state") in {"PROVISIONAL", "CONFIRMED"}
        ]

    @staticmethod
    def _aware(value: datetime) -> datetime:
        return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)

    def _decision_incorporation_bindings(
        self,
        run: AnalysisRun,
        events: list[KnowledgeEvent],
    ) -> list[dict[str, Any]]:
        events_by_id = {item.id: item for item in events}
        bindings: list[dict[str, Any]] = []
        for event in sorted(
            (item for item in events if item.event_type == "INCORPORATED_INTO_DECISION"),
            key=lambda row: (self._aware(row.event_at), row.id),
        ):
            uptake_id: str | None = None
            for evidence_item in event.evidence or []:
                if (
                    isinstance(evidence_item, dict)
                    and evidence_item.get("kind") == "DECISION_INCORPORATION_SUPPORT"
                    and evidence_item.get("uptake_event_id")
                ):
                    uptake_id = str(evidence_item["uptake_event_id"])
                    break
            uptake_event = events_by_id.get(uptake_id) if uptake_id else None
            outcome = (
                self.session.get(OutcomeObject, event.decision_outcome_object_id)
                if event.decision_outcome_object_id is not None
                else None
            )
            pinned_outcome_run_id = run.configuration.get("outcome_run_id")
            if (
                outcome is None
                or outcome.corpus_id != event.corpus_id
                or outcome.snapshot_id != run.snapshot_id
                or outcome.object_type != "DECISION"
                or (
                    pinned_outcome_run_id is not None
                    and outcome.discovery_run_id != str(pinned_outcome_run_id)
                )
            ):
                bindings.append(
                    {
                        "knowledge_event_id": event.id,
                        "knowledge_event_content_hash": event.content_hash,
                        "outcome_object_id": event.decision_outcome_object_id,
                        "supporting_uptake_event_id": uptake_id,
                        "supporting_uptake_content_hash": (
                            uptake_event.content_hash if uptake_event is not None else None
                        ),
                        "legacy_provenance_unknown": True,
                        "interpretation_scope": (
                            "event_time_incorporation_with_live_reversal_disclosure"
                        ),
                        "decision_at_incorporation": None,
                        "decision_current_state": None,
                    }
                )
                continue

            history = list(
                self.session.scalars(
                    select(OutcomeEvent)
                    .where(OutcomeEvent.outcome_object_id == outcome.id)
                    .order_by(OutcomeEvent.occurred_at, OutcomeEvent.sequence, OutcomeEvent.id)
                )
            )
            confirmed_all = sorted(
                (row for row in history if row.review.get("state") == "CONFIRMED"),
                key=lambda row: (self._aware(row.occurred_at), row.sequence, row.id),
            )
            event_time = self._aware(event.event_at)
            confirmed_at = [
                row for row in confirmed_all if self._aware(row.occurred_at) <= event_time
            ]

            def _summarize_state(rows: list[OutcomeEvent]) -> dict[str, Any]:
                if not rows:
                    return {
                        "state": "UNKNOWN",
                        "status": None,
                        "event_id": None,
                        "event_content_hash": None,
                        "occurred_at": None,
                        "tied_statuses": [],
                    }
                max_time = self._aware(rows[-1].occurred_at)
                tied = [row for row in rows if self._aware(row.occurred_at) == max_time]
                statuses = sorted({row.status for row in tied})
                if len(statuses) > 1:
                    return {
                        "state": "CONFLICTED",
                        "status": None,
                        "event_id": None,
                        "event_content_hash": None,
                        "occurred_at": max_time.isoformat(),
                        "tied_statuses": statuses,
                        "tied_event_ids": [row.id for row in tied],
                    }
                latest = rows[-1]
                return {
                    "state": "OBSERVED",
                    "status": latest.status,
                    "event_id": latest.id,
                    "event_content_hash": latest.content_hash,
                    "occurred_at": self._aware(latest.occurred_at).isoformat(),
                    "tied_statuses": [],
                }

            at_state = _summarize_state(confirmed_at)
            current_state = _summarize_state(confirmed_all)
            current_occurred = (
                self._optional_datetime(current_state.get("occurred_at"))
                if current_state.get("occurred_at")
                else None
            )
            if current_state["state"] == "CONFLICTED":
                reversed_now: bool | None = None
                reversed_after: bool | None = None
                reversal_status = "CONFLICTED"
            elif current_state["state"] != "OBSERVED":
                reversed_now = None
                reversed_after = None
                reversal_status = "UNKNOWN"
            else:
                reversed_now = current_state["status"] == "reversed"
                reversed_after = bool(
                    reversed_now
                    and current_occurred is not None
                    and current_occurred > event_time
                )
                reversal_status = "REVERSED" if reversed_now else "NOT_REVERSED"
            bindings.append(
                {
                    "knowledge_event_id": event.id,
                    "knowledge_event_content_hash": event.content_hash,
                    "outcome_object_id": outcome.id,
                    "outcome_object_content_hash": outcome.content_hash,
                    "supporting_uptake_event_id": uptake_id,
                    "supporting_uptake_content_hash": (
                        uptake_event.content_hash if uptake_event is not None else None
                    ),
                    "legacy_provenance_unknown": uptake_event is None,
                    "interpretation_scope": (
                        "event_time_incorporation_with_live_reversal_disclosure"
                    ),
                    "decision_at_incorporation": at_state,
                    "decision_current_state": {
                        **current_state,
                        "reversal_status": reversal_status,
                        "decision_currently_reversed": reversed_now,
                        "reversed_after_incorporation": reversed_after,
                    },
                }
            )
        return bindings

    def _revision_availability_cached(
        self,
        revision_id: str,
        cache: dict[str, RevisionAvailability | None],
    ) -> RevisionAvailability | None:
        if revision_id not in cache:
            try:
                cache[revision_id] = revision_availability(self.session, revision_id)
            except (LookupError, ValueError):
                cache[revision_id] = None
        return cache[revision_id]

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

    def _event_availability(
        self,
        item: KnowledgeEvent,
        revision_cache: dict[str, RevisionAvailability | None],
    ) -> dict[str, Any]:
        observed_at = utc(item.observed_at)
        reviewed_at = (
            self._optional_datetime(item.review.get("reviewed_at"))
            if isinstance(item.review, dict)
            else None
        )
        review_candidates = [t for t in (observed_at, reviewed_at) if t is not None]
        review_available_at = max(review_candidates) if review_candidates else None
        event_at = utc(item.event_at)

        if item.source_revision_id is not None:
            source = self._revision_availability_cached(item.source_revision_id, revision_cache)
            if source is None:
                return {
                    "availability_status": UNKNOWN,
                    "available_at": None,
                    "event_at": event_at.isoformat() if event_at else None,
                    "observed_at": observed_at.isoformat() if observed_at else None,
                    "review_available_at": (
                        review_available_at.isoformat() if review_available_at else None
                    ),
                    "source_availability_status": UNKNOWN,
                    "source_evidence_available_at": None,
                    "reason": "source_revision_not_found",
                }
            source_known = source.status == KNOWN and source.evidence_available_at is not None
            if not source_known:
                return {
                    "availability_status": UNKNOWN,
                    "available_at": None,
                    "event_at": event_at.isoformat() if event_at else None,
                    "observed_at": observed_at.isoformat() if observed_at else None,
                    "review_available_at": (
                        review_available_at.isoformat() if review_available_at else None
                    ),
                    "source_availability_status": UNKNOWN,
                    "source_evidence_available_at": None,
                    "reason": "source_revision_availability_unknown",
                }
            assert source.evidence_available_at is not None
            dependency_times = [source.evidence_available_at]
            if review_available_at is not None:
                dependency_times.append(review_available_at)
            return {
                "availability_status": KNOWN,
                "available_at": max(dependency_times).isoformat(),
                "event_at": event_at.isoformat() if event_at else None,
                "observed_at": observed_at.isoformat() if observed_at else None,
                "review_available_at": (
                    review_available_at.isoformat() if review_available_at else None
                ),
                "source_availability_status": KNOWN,
                "source_evidence_available_at": source.evidence_available_at.isoformat(),
                "reason": None,
            }

        if review_available_at is None:
            return {
                "availability_status": UNKNOWN,
                "available_at": None,
                "event_at": event_at.isoformat() if event_at else None,
                "observed_at": None,
                "review_available_at": None,
                "source_availability_status": "NOT_APPLICABLE",
                "source_evidence_available_at": None,
                "reason": "review_observation_time_unknown",
            }
        return {
            "availability_status": KNOWN,
            "available_at": review_available_at.isoformat(),
            "event_at": event_at.isoformat() if event_at else None,
            "observed_at": observed_at.isoformat() if observed_at else None,
            "review_available_at": review_available_at.isoformat(),
            "source_availability_status": "NOT_APPLICABLE",
            "source_evidence_available_at": None,
            "reason": None,
        }

    def _semantic_identity_scope(
        self,
        run: AnalysisRun,
        source_avail: Any,
        *,
        events: list[KnowledgeEvent],
    ) -> dict[str, Any]:
        identity_run_id = run.configuration.get("semantic_identity_run_id")
        if not identity_run_id:
            return {
                "availability_status": UNKNOWN,
                "available_at": None,
                "reason": "semantic_identity_run_missing",
            }
        identity_run = self.session.get(AnalysisRun, str(identity_run_id))
        if (
            identity_run is None
            or identity_run.run_type != "semantic-identity"
            or identity_run.snapshot_id != run.snapshot_id
        ):
            return {
                "availability_status": UNKNOWN,
                "available_at": None,
                "reason": "semantic_identity_scope_mismatch",
            }
        base_scope = identity_run.configuration.get("temporal_scope")
        if isinstance(base_scope, dict):
            base_status = base_scope.get("availability_status")
            base_available = self._optional_datetime(
                base_scope.get("available_at") or base_scope.get("max_input_available_at")
            )
            if base_status != KNOWN or base_available is None:
                return {
                    "availability_status": UNKNOWN,
                    "available_at": None,
                    "reason": "semantic_identity_base_availability_unknown",
                }
        else:
            if (
                source_avail.input_availability_status != KNOWN
                or source_avail.max_input_available_at is None
            ):
                return {
                    "availability_status": UNKNOWN,
                    "available_at": None,
                    "reason": "source_revision_availability_unknown",
                }
            base_available = source_avail.max_input_available_at

        # Bound consumed semantic-identity availability to the clusters referenced by this run so
        # unconsumed post-run semantic-identity reviews cannot drift this run's temporal_scope.
        prop_cluster_ids: set[str] = set()
        concept_cluster_ids: set[str] = set()
        for event in events:
            ref = event.identity_reference if isinstance(event.identity_reference, dict) else {}
            cluster_id = ref.get("cluster_id")
            if not cluster_id:
                continue
            if ref.get("scope") == "CONCEPT":
                concept_cluster_ids.add(str(cluster_id))
            else:
                prop_cluster_ids.add(str(cluster_id))

        review_ids: set[str] = set()
        if prop_cluster_ids:
            valid_prop_ids = [
                row.id
                for row in self.session.scalars(
                    select(PropositionCluster).where(
                        PropositionCluster.run_id == identity_run.id,
                        PropositionCluster.id.in_(sorted(prop_cluster_ids)),
                    )
                )
            ]
            if valid_prop_ids:
                for m in self.session.scalars(
                    select(PropositionClusterMembership).where(
                        PropositionClusterMembership.cluster_id.in_(valid_prop_ids)
                    )
                ):
                    if m.review_id is not None:
                        review_ids.add(m.review_id)
        if concept_cluster_ids:
            valid_concept_ids = [
                row.id
                for row in self.session.scalars(
                    select(ConceptCluster).where(
                        ConceptCluster.run_id == identity_run.id,
                        ConceptCluster.id.in_(sorted(concept_cluster_ids)),
                    )
                )
            ]
            if valid_concept_ids:
                for m in self.session.scalars(
                    select(ConceptClusterMembership).where(
                        ConceptClusterMembership.cluster_id.in_(valid_concept_ids)
                    )
                ):
                    if m.review_id is not None:
                        review_ids.add(m.review_id)

        dependency_times: list[datetime] = [base_available]
        if review_ids:
            for review in self.session.scalars(
                select(SemanticIdentityReview).where(
                    SemanticIdentityReview.id.in_(sorted(review_ids))
                )
            ):
                stamps = [
                    t
                    for t in (utc(review.reviewed_at), utc(review.created_at))
                    if t is not None
                ]
                if stamps:
                    dependency_times.append(max(stamps))
        return {
            "availability_status": KNOWN,
            "available_at": max(dependency_times).isoformat(),
            "consumed_cluster_count": len(prop_cluster_ids) + len(concept_cluster_ids),
            "reason": None,
        }

    def _outcome_scope(
        self,
        run: AnalysisRun,
    ) -> dict[str, Any] | None:
        from .outcomes import OutcomeService

        outcome_run_id = run.configuration.get("outcome_run_id")
        if not outcome_run_id:
            return None
        outcome_run = self.session.get(AnalysisRun, str(outcome_run_id))
        if (
            outcome_run is None
            or outcome_run.run_type != "outcome-events"
            or outcome_run.snapshot_id != run.snapshot_id
        ):
            return {
                "availability_status": UNKNOWN,
                "available_at": None,
                "reason": "pinned_outcome_run_scope_mismatch",
            }
        return OutcomeService(self.session).availability_summary_for_run(outcome_run)

    def _temporal_scope(
        self,
        run: AnalysisRun,
        source_avail: Any,
        identity_scope: dict[str, Any],
        outcome_scope: dict[str, Any] | None,
        event_availabilities: dict[str, dict[str, Any]],
        exposure_evidence: list[dict[str, Any]],
    ) -> dict[str, Any]:
        computed_at = utc(run.completed_at or run.started_at or datetime.now(UTC))
        assert computed_at is not None
        scope = retrospective_fit_scope(
            source_avail,
            computed_at=computed_at,
            fit_applicable=False,
        )
        unknown_reasons: list[str] = []
        dependency_times: list[datetime] = []
        dependencies_known = scope.get("input_availability_status") == KNOWN
        source_time = self._optional_datetime(scope.get("max_input_available_at"))
        if dependencies_known and source_time is not None:
            dependency_times.append(source_time)
        elif not dependencies_known:
            unknown_reasons.append("source_revision_availability_unknown")

        identity_available_at = self._optional_datetime(identity_scope.get("available_at"))
        if identity_scope.get("availability_status") == KNOWN and identity_available_at is not None:
            dependency_times.append(identity_available_at)
        else:
            dependencies_known = False
            unknown_reasons.append(
                str(identity_scope.get("reason") or "semantic_identity_availability_unknown")
            )

        outcome_available_at: datetime | None = None
        if outcome_scope is not None:
            outcome_available_at = self._optional_datetime(outcome_scope.get("available_at"))
            if (
                outcome_scope.get("availability_status") == KNOWN
                and outcome_available_at is not None
            ):
                dependency_times.append(outcome_available_at)
            else:
                dependencies_known = False
                unknown_reasons.append(
                    str(outcome_scope.get("reason") or "outcome_availability_unknown")
                )

        max_event_at: datetime | None = None
        for item in event_availabilities.values():
            if item.get("availability_status") != KNOWN:
                dependencies_known = False
                unknown_reasons.append(
                    str(item.get("reason") or "knowledge_event_availability_unknown")
                )
            else:
                ev_time = self._optional_datetime(item.get("available_at"))
                if ev_time is not None:
                    dependency_times.append(ev_time)
                    if max_event_at is None or ev_time > max_event_at:
                        max_event_at = ev_time

        future_bracket_proxies = any(
            bool(row.get("retrospective_proxy_uses_future_bracket"))
            for row in exposure_evidence
        )
        available_at = max(dependency_times) if dependencies_known and dependency_times else None
        dedup_reasons = sorted(set(unknown_reasons))
        return {
            **scope,
            "availability_status": KNOWN if available_at is not None else UNKNOWN,
            "available_at": available_at.isoformat() if available_at else None,
            "max_dependency_available_at": available_at.isoformat() if available_at else None,
            "max_event_available_at": max_event_at.isoformat() if max_event_at else None,
            "semantic_identity_available_at": (
                identity_available_at.isoformat() if identity_available_at else None
            ),
            "outcome_available_at": (
                outcome_available_at.isoformat() if outcome_available_at else None
            ),
            "retrospective_future_bracket_proxies_present": future_bracket_proxies,
            "unknown_reasons": dedup_reasons,
            "dependency_availability": {
                "knowledge_events": len(event_availabilities),
                "outcome_run_pinned": outcome_scope is not None,
                "all_known": dependencies_known and available_at is not None,
            },
            "predictive_eligible": False,
            "predictive_reason": (
                "knowledge_flow_uses_full_snapshot_identity_and_retrospective_exposure_proxies"
            ),
        }

    @staticmethod
    def _event_payload(
        item: KnowledgeEvent,
        *,
        availability: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        dependencies = [
            MeasurementSourceIdentity(
                object_type=item.subject_scope.casefold(),
                object_id=item.subject_id,
            )
        ]
        identity = item.identity_reference
        if isinstance(identity, dict) and identity.get("cluster_id"):
            cluster_version = identity.get("cluster_version")
            dependencies.append(
                MeasurementSourceIdentity(
                    object_type="semantic_identity_cluster",
                    object_id=(
                        f"{identity['cluster_id']}:v{cluster_version}"
                        if cluster_version is not None
                        else str(identity["cluster_id"])
                    ),
                )
            )
        if item.decision_outcome_object_id is not None:
            dependencies.append(
                MeasurementSourceIdentity(
                    object_type="outcome_object",
                    object_id=item.decision_outcome_object_id,
                )
            )
        uncertainty = domain_record_uncertainty_input(
            source_object_type="knowledge_event",
            source_object_id=item.id,
            source_revision_id=item.source_revision_id,
            analysis_run_id=item.analysis_run_id,
            artifact_hash=item.content_hash,
            review=item.review,
            alternatives=item.alternatives,
            dependencies=dependencies,
            endpoint_available=bool(item.identity_reference),
        )
        return {
            "id": item.id,
            "event_type": item.event_type,
            "subject_scope": item.subject_scope,
            "subject_id": item.subject_id,
            "identity_reference": item.identity_reference,
            "actor_id": item.actor_id,
            "source_participant_id": item.source_participant_id,
            "recipient_id": item.recipient_id,
            "source_message_id": item.source_message_id,
            "source_revision_id": item.source_revision_id,
            "source_start_codepoint": item.source_start_codepoint,
            "source_end_codepoint": item.source_end_codepoint,
            "decision_outcome_object_id": item.decision_outcome_object_id,
            "event_at": item.event_at,
            "observed_at": item.observed_at,
            "exposure_level": item.exposure_level,
            "exposure_basis": item.exposure_basis,
            "uncertainty": item.uncertainty,
            "producer": item.producer,
            "review": item.review,
            "evidence": item.evidence,
            "alternatives": item.alternatives,
            **({"availability": availability} if availability is not None else {}),
            **uncertainty_contract_payload(uncertainty),
        }

    @staticmethod
    def _run_payload(run: AnalysisRun) -> dict[str, Any]:
        return {
            "id": run.id,
            "snapshot_id": run.snapshot_id,
            "run_type": run.run_type,
            "status": run.status,
            "progress": run.progress,
            "configuration": run.configuration,
            "started_at": run.started_at,
            "completed_at": run.completed_at,
            "error": run.error,
        }

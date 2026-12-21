from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, aliased

from .analysis_resources import AnalysisResourceService
from .measurement_uncertainty import (
    domain_record_uncertainty_input,
    uncertainty_contract_payload,
)
from .models import (
    AnalysisRun,
    AnalysisTask,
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
    PropositionMention,
    ResponseRelation,
    RiskSet,
    SegmentationMembership,
    SegmentationRun,
    SnapshotMessageRevision,
    SourceCompletenessProfile,
    new_id,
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
                run, source["message"], event_alternatives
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

    def payload(self, corpus_id: str, *, run_id: str | None = None) -> dict[str, Any]:
        run = self._latest_knowledge_run(corpus_id, run_id)
        events = list(
            self.session.scalars(
                select(KnowledgeEvent)
                .where(KnowledgeEvent.analysis_run_id == run.id)
                .order_by(
                    KnowledgeEvent.event_at,
                    KnowledgeEvent.created_at,
                    KnowledgeEvent.id,
                )
            )
        )
        exposure_evidence = self._exposure_evidence(run, events)
        traces = self._traces(events, exposure_evidence)
        uptake_summaries = self._uptake_summaries(run, events, exposure_evidence)
        observation_coverage = OpportunityService(self.session).observation_coverage(
            str(run.configuration["opportunity_set_id"])
        )
        return {
            "schema": "hetaira.knowledge-flow.v1",
            "analysis_version": str(run.configuration.get("analysis_version") or ANALYSIS_VERSION),
            "run": self._run_payload(run),
            "validity_report": provisional_validity_report(
                run_id=run.id,
                execution_status=run.status,
                sample_size=len(events),
                unavailable_reasons=[
                    "knowledge_flow_is_provisional_until_independent_event_and_exposure_evaluation",
                    "likely_and_potential_exposure_are_labeled_opportunity_proxies",
                    "institutionalization_interpretation_is_not_validated",
                ],
            ),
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
            "events": [self._event_payload(item) for item in events],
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
        accepted_by_scope = (
            ("CONCEPT_MENTION", self._accepted_concept_mentions(identity_payload)),
            ("PROPOSITION_MENTION", self._accepted_proposition_mentions(identity_payload)),
        )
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
                first_source = self._source_context(first["revision_id"], segmentation.id)
                introduction = self._deterministic_event(
                    run,
                    event_type="INTRODUCED",
                    subject_scope=subject_scope,
                    mention=first,
                    source=first_source,
                    actor_id=first_source["message"].sender_id,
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
                        first_source["message"],
                        [
                            {"kind": "INDEPENDENT_REINVENTION", "status": "POSSIBLE"},
                            {"kind": "UNOBSERVED_EXTERNAL_SOURCE", "status": "POSSIBLE"},
                        ],
                    ),
                )
                self.session.add(introduction)
                created += 1
                prior_sources = [first_source]
                for mention in group[1:]:
                    source = self._source_context(mention["revision_id"], segmentation.id)
                    event = self._deterministic_event(
                        run,
                        event_type="REUSED",
                        subject_scope=subject_scope,
                        mention=mention,
                        source=source,
                        actor_id=source["message"].sender_id,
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
                                    "participant_id": prior_source["message"].sender_id,
                                    "message_id": prior_source["message"].id,
                                    "revision_id": prior_source["revision"].id,
                                }
                                for prior_source in prior_sources
                            ],
                            {"kind": "INDEPENDENT_REINVENTION", "status": "POSSIBLE"},
                            {"kind": "UNOBSERVED_EXTERNAL_SOURCE", "status": "POSSIBLE"},
                        ],
                    )
                    self.session.add(event)
                    created += 1
                    prior_sources.append(source)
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
    ) -> KnowledgeEvent:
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
            "source_message_id": source["message"].id,
            "source_revision_id": source["revision"].id,
            "source_start_codepoint": mention["start_codepoint"],
            "source_end_codepoint": mention["end_codepoint"],
            "decision_outcome_object_id": None,
            "event_at": source["message"].resolved_timestamp,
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
                    "message_id": source["message"].id,
                    "revision_id": source["revision"].id,
                    "start_codepoint": mention["start_codepoint"],
                    "end_codepoint": mention["end_codepoint"],
                }
            ],
            "alternatives": alternatives,
        }
        return KnowledgeEvent(id=new_id(), content_hash=_canonical_hash(payload), **payload)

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
        rows: list[dict[str, Any]] = []
        for mention in payload.get("concept_mentions", []):
            reference = cluster_by_mention.get(mention["id"])
            if reference is None:
                continue
            message = self.session.get(Message, mention["message_id"])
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
        memberships = list(
            self.session.execute(
                select(SegmentationMembership, Message)
                .join(Message, Message.id == SegmentationMembership.message_id)
                .where(
                    SegmentationMembership.segmentation_run_id
                    == run.configuration["segmentation_run_id"]
                )
                .order_by(Message.resolved_timestamp, Message.id)
            )
        )
        by_episode: dict[str, list[tuple[SegmentationMembership, Message]]] = defaultdict(list)
        by_message_membership: dict[str, SegmentationMembership] = {}
        for membership, message in memberships:
            by_episode[membership.episode_id].append((membership, message))
            by_message_membership[message.id] = membership

        src_smr = aliased(SnapshotMessageRevision)
        tgt_smr = aliased(SnapshotMessageRevision)
        src_msg = aliased(Message)
        tgt_msg = aliased(Message)
        src_conv = aliased(Conversation)
        tgt_conv = aliased(Conversation)

        risk_rows = list(
            self.session.scalars(
                select(RiskSet).where(
                    RiskSet.opportunity_set_id == run.configuration["opportunity_set_id"]
                )
            )
        )
        risk_by_message = {row.event_message_id: row for row in risk_rows}
        reply_rows = list(
            self.session.execute(
                select(ResponseRelation, src_msg, tgt_msg)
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
                .order_by(src_msg.resolved_timestamp, ResponseRelation.id)
            )
        )
        replies_by_target: dict[str, list[tuple[ResponseRelation, Message, Message]]] = (
            defaultdict(list)
        )
        for relation, reply_message, target_message in reply_rows:
            replies_by_target[relation.target_message_id].append(
                (relation, reply_message, target_message)
            )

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
            for _member, message in episode_rows:
                if message.sender_id is not None:
                    participant_activity[message.sender_id].append(
                        (message.id, self._aware(message.resolved_timestamp))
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
                    }
                )

            for relation, reply, target_message in replies_by_target.get(
                str(introduction.source_message_id), []
            ):
                if (
                    reply.id not in by_message_membership
                    or reply.sender_id is None
                    or reply.sender_id == source_actor
                ):
                    continue
                target_window = windows.get(target_message.conversation_id)
                target_censor_at = (
                    self._aware(target_window.censor_at)
                    if target_window is not None and target_window.censor_at is not None
                    else None
                )
                reply_at = self._aware(reply.resolved_timestamp)
                if reply_at < source_time or (
                    target_censor_at is not None and reply_at > target_censor_at
                ):
                    continue
                evidence_rows.append(
                    {
                        "identity_reference": introduction.identity_reference,
                        "subject_id": introduction.subject_id,
                        "source_message_id": introduction.source_message_id,
                        "participant_id": reply.sender_id,
                        "exposure_level": "OBSERVED",
                        "concept_exposure_level": "UNKNOWN",
                        "basis": "SOURCE_NATIVE_MESSAGE_INTERACTION_ONLY",
                        "concept_read_status": "UNKNOWN",
                        "creates_exposed_event": False,
                        "read_receipt_claim": False,
                        "endorsement_claim": False,
                        "reply_message_id": reply.id,
                        "relation_id": relation.id,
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
            source_message = (
                self.session.get(Message, intro.source_message_id)
                if intro.source_message_id is not None
                else None
            )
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
                    "events": [self._event_payload(item) for item in rows],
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
        message: Message,
        alternatives: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        result = list(alternatives)
        artifacts = self._pinned_observation_artifacts(run).get(message.conversation_id)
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

    def _source_context(self, revision_id: str, segmentation_run_id: str) -> dict[str, Any]:
        revision = self.session.get(MessageRevision, revision_id)
        if revision is None:
            raise LookupError("source revision not found")
        message = self.session.get(Message, revision.message_id)
        if message is None:
            raise LookupError("source message not found")
        membership = self.session.scalar(
            select(SegmentationMembership).where(
                SegmentationMembership.segmentation_run_id == segmentation_run_id,
                SegmentationMembership.revision_id == revision.id,
            )
        )
        if membership is None:
            raise ValueError("source revision is outside the pinned segmentation")
        return {"message": message, "revision": revision, "membership": membership}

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

    @staticmethod
    def _event_payload(item: KnowledgeEvent) -> dict[str, Any]:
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

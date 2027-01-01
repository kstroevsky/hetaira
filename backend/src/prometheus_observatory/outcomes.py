from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import and_, func, insert, select
from sqlalchemy.orm import Session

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
    Annotation,
    Conversation,
    Corpus,
    CorpusSnapshot,
    EpisodeGoal,
    Message,
    MessageRevision,
    OutcomeEvent,
    OutcomeObject,
    OutcomeParticipant,
    Participant,
    PropositionCluster,
    PropositionClusterMembership,
    PropositionMention,
    SegmentationEpisode,
    SegmentationMembership,
    SegmentationRun,
    SemanticIdentityReview,
    SnapshotMessageRevision,
    Span,
    new_id,
)
from .ontology import MeasurementSourceIdentity
from .segmentation import SnapshotSegmentationService
from .semantic_identity import SemanticIdentityService
from .validity import provisional_validity_report

ANALYSIS_VERSION = "outcome-events@0.2.0"
RUN_TYPE = "outcome-events"

OUTCOME_VOCABULARY: dict[str, tuple[str, ...]] = {
    "QUESTION": ("open", "answered", "partially_answered", "abandoned"),
    "PROPOSAL": ("proposed", "discussed", "accepted", "rejected", "superseded"),
    "DECISION": ("reached", "reversed"),
    "COMMITMENT": ("made", "completed", "failed", "unknown"),
    "DISAGREEMENT": ("unresolved", "repaired", "converged"),
}

DISCOVERY_LABELS = {
    "QUESTION": ("QUESTION", "open"),
    "PROPOSE": ("PROPOSAL", "proposed"),
    "COMMIT": ("COMMITMENT", "made"),
    "DISAGREE": ("DISAGREEMENT", "unresolved"),
}

EPISODE_GOALS = {
    "brainstorming",
    "decision",
    "planning",
    "technical_debugging",
    "learning",
    "social_bonding",
    "support",
    "negotiation",
}

STREAM_BATCH = 250
INSERT_BATCH = 1000

REVIEW_STATES = {"PROVISIONAL", "CONFIRMED", "DISPUTED", "REJECTED", "ABSTAIN"}
GOAL_BASES = {"HUMAN_DECLARED", "PROVISIONALLY_INFERRED"}
GOAL_ACTIONS = {"ADD", "END"}


@dataclass(frozen=True, slots=True)
class _RevisionRef:
    id: str
    text: str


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


class OutcomeService:
    """Persist source-linked outcomes without turning missing evidence into state changes."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def create(
        self,
        corpus_id: str,
        *,
        snapshot_id: str | None = None,
        segmentation_run_id: str | None = None,
        foundation_run_id: str | None = None,
        semantic_identity_run_id: str | None = None,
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
            raise ValueError("semantic identity run is required before outcome discovery")
        pinned_foundation_id = identity_run.configuration.get("foundation_run_id")
        if not isinstance(pinned_foundation_id, str):
            raise ValueError("semantic identity run has no pinned foundation run")
        if foundation_run_id is not None and foundation_run_id != pinned_foundation_id:
            raise ValueError("foundation run must match the semantic identity dependency")
        foundation_run = self._dependency_run(
            snapshot.id,
            "deterministic-foundation",
            foundation_run_id or pinned_foundation_id,
        )
        if foundation_run is None:
            raise ValueError("completed deterministic foundation run is required")

        identity_map, identity_state_hash = self._identity_map(
            corpus_id, identity_run.id
        )
        configuration = {
            "analysis_version": ANALYSIS_VERSION,
            "snapshot_manifest_hash": snapshot.manifest_hash,
            "segmentation_run_id": segmentation.id,
            "segmentation_fingerprint": segmentation.fingerprint,
            "foundation_run_id": foundation_run.id,
            "semantic_identity_run_id": identity_run.id,
            "semantic_identity_state_hash": identity_state_hash,
            "discovery_policy": {
                "source": "deterministic_dialogue_act_candidates",
                "labels": sorted(DISCOVERY_LABELS),
                "definitive_outcome_labels": False,
                "reply_or_silence_transitions": False,
                "generic_conversation_goal_inheritance": False,
            },
        }
        fingerprint = _canonical_hash({"snapshot_id": snapshot.id, **configuration})
        existing = next(
            (
                run
                for run in self.session.scalars(
                    select(AnalysisRun)
                    .where(
                        AnalysisRun.snapshot_id == snapshot.id,
                        AnalysisRun.run_type == RUN_TYPE,
                        AnalysisRun.status == "completed",
                    )
                    .order_by(AnalysisRun.created_at.desc(), AnalysisRun.id.desc())
                )
                if run.configuration.get("fingerprint") == fingerprint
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
            task_key="outcome_candidate_discovery",
            status="running",
            progress=0,
            idempotency_key=f"{RUN_TYPE}:{run.id}",
            checkpoint={},
        )
        self.session.add_all([run, task])
        self.session.flush()
        try:
            created = self._discover_candidates(
                corpus,
                run,
                segmentation,
                foundation_run,
                identity_run,
                identity_map,
            )
            task.status = "completed"
            task.progress = 1
            task.checkpoint = {"outcome_objects": created}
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

    def create_manual_object(
        self,
        corpus_id: str,
        *,
        run_id: str,
        object_type: str,
        source_revision_id: str,
        start_codepoint: int,
        end_codepoint: int,
        initial_status: str,
        reviewer: str,
        proposition_id: str | None = None,
        participant_roles: list[dict[str, str]] | None = None,
        occurred_at: datetime | None = None,
        evidence: list[dict[str, Any]] | None = None,
        alternatives: list[dict[str, Any]] | None = None,
    ) -> OutcomeObject:
        run = self._outcome_run(corpus_id, run_id)
        object_type = object_type.upper()
        self._validate_status(object_type, initial_status)
        reviewer = reviewer.strip()
        if not reviewer:
            raise ValueError("reviewer is required for a human-declared outcome")
        source = self._source_context(run, source_revision_id, start_codepoint, end_codepoint)
        identity_run_id = str(run.configuration["semantic_identity_run_id"])
        identity_map = self._frozen_identity_map(corpus_id, run, identity_run_id)
        endpoint = self._endpoint(
            object_type,
            source["revision"],
            start_codepoint,
            end_codepoint,
            proposition_id,
            identity_map,
        )
        if object_type != "QUESTION" and endpoint["status"] != "AVAILABLE":
            raise ValueError("non-question outcome requires an exact proposition endpoint")
        observed_at = datetime.now(UTC)
        review = {
            "state": "CONFIRMED",
            "reviewer": reviewer,
            "reviewed_at": observed_at.isoformat(),
            "human_reviewed": True,
        }
        object_payload = {
            "corpus_id": corpus_id,
            "snapshot_id": run.snapshot_id,
            "discovery_run_id": run.id,
            "semantic_identity_run_id": identity_run_id,
            "segmentation_run_id": run.configuration["segmentation_run_id"],
            "episode_id": source["membership"].episode_id,
            "object_type": object_type,
            "source_revision_id": source_revision_id,
            "source_span": [start_codepoint, end_codepoint],
            "endpoint": endpoint,
            "review": review,
        }
        item = OutcomeObject(
            id=new_id(),
            corpus_id=corpus_id,
            snapshot_id=run.snapshot_id,
            discovery_run_id=run.id,
            semantic_identity_run_id=identity_run_id,
            segmentation_run_id=str(run.configuration["segmentation_run_id"]),
            episode_id=source["membership"].episode_id,
            object_type=object_type,
            source_message_id=source["message"].id,
            source_revision_id=source_revision_id,
            source_annotation_id=None,
            source_start_codepoint=start_codepoint,
            source_end_codepoint=end_codepoint,
            exact_text=source["exact_text"],
            exact_text_hash=source["exact_text_hash"],
            endpoint=endpoint,
            producer="human-outcome-object@0.1.0",
            discovery_basis="HUMAN_DECLARED",
            record_status="REVIEWED",
            review=review,
            evidence=evidence or [],
            alternatives=alternatives or [],
            content_hash=_canonical_hash(object_payload),
        )
        self.session.add(item)
        self.session.flush()
        self._participants(
            item,
            source["message"],
            participant_roles or [],
            evidence=evidence or [],
        )
        self._append_event_row(
            item,
            status=initial_status,
            episode_id=source["membership"].episode_id,
            occurred_at=occurred_at or source["message"].resolved_timestamp,
            observed_at=observed_at,
            source_message_id=source["message"].id,
            source_revision_id=source_revision_id,
            actor_id=source["message"].sender_id,
            endpoint=endpoint,
            producer="human-outcome-review@0.1.0",
            review=review,
            evidence=evidence or [],
            alternatives=alternatives or [],
        )
        self.session.commit()
        return item

    def append_event(
        self,
        outcome_object_id: str,
        *,
        status: str,
        reviewer: str,
        review_state: str = "CONFIRMED",
        occurred_at: datetime | None = None,
        source_revision_id: str | None = None,
        proposition_id: str | None = None,
        actor_id: str | None = None,
        evidence: list[dict[str, Any]] | None = None,
        alternatives: list[dict[str, Any]] | None = None,
    ) -> OutcomeEvent:
        item = self.session.get(OutcomeObject, outcome_object_id)
        if item is None:
            raise LookupError("outcome object not found")
        self._validate_status(item.object_type, status)
        review_state = review_state.upper()
        if review_state not in REVIEW_STATES - {"PROVISIONAL"}:
            raise ValueError("human outcome event requires a review decision")
        reviewer = reviewer.strip()
        if not reviewer:
            raise ValueError("reviewer is required")
        evidence = evidence or []
        if source_revision_id is None and not evidence:
            raise ValueError(
                "outcome event requires a source revision or explicit evidence"
            )
        run = self._outcome_run(item.corpus_id, item.discovery_run_id)
        observed_at = datetime.now(UTC)

        source_message_id: str | None = None
        episode_id = item.episode_id
        event_actor_id = actor_id
        if source_revision_id is not None:
            revision = self.session.get(MessageRevision, source_revision_id)
            if revision is None:
                raise LookupError("event source revision not found")
            membership = self.session.scalar(
                select(SegmentationMembership).where(
                    SegmentationMembership.segmentation_run_id == item.segmentation_run_id,
                    SegmentationMembership.revision_id == revision.id,
                )
            )
            if membership is None:
                raise ValueError("event source revision is outside the pinned segmentation run")
            message = self.session.get(Message, revision.message_id)
            if message is None:
                raise LookupError("event source message not found")
            source_message_id = message.id
            episode_id = membership.episode_id
            occurred_at = occurred_at or message.resolved_timestamp
            event_actor_id = event_actor_id or message.sender_id
        elif occurred_at is None:
            raise ValueError("occurred_at or source_revision_id is required for an outcome event")

        if event_actor_id is not None:
            self._require_participant(item.corpus_id, event_actor_id)
        endpoint = item.endpoint
        if proposition_id is not None:
            identity_map = self._frozen_identity_map(
                item.corpus_id, run, item.semantic_identity_run_id
            )
            endpoint = self._proposition_endpoint(proposition_id, identity_map)
        review = {
            "state": review_state,
            "reviewer": reviewer,
            "reviewed_at": observed_at.isoformat(),
            "human_reviewed": True,
        }
        event = self._append_event_row(
            item,
            status=status,
            episode_id=episode_id,
            occurred_at=occurred_at,
            observed_at=observed_at,
            source_message_id=source_message_id,
            source_revision_id=source_revision_id,
            actor_id=event_actor_id,
            endpoint=endpoint,
            producer="human-outcome-review@0.1.0",
            review=review,
            evidence=evidence,
            alternatives=alternatives or [],
        )
        self.session.commit()
        return event

    def append_episode_goal(
        self,
        episode_id: str,
        *,
        goal: str,
        action: str,
        basis: str,
        reviewer: str | None = None,
        occurred_at: datetime | None = None,
        producer: str | None = None,
        evidence: list[dict[str, Any]] | None = None,
        alternatives: list[dict[str, Any]] | None = None,
    ) -> EpisodeGoal:
        episode = self.session.get(SegmentationEpisode, episode_id)
        if episode is None:
            raise LookupError("segmentation episode not found")
        segmentation = self.session.get(SegmentationRun, episode.segmentation_run_id)
        if segmentation is None:
            raise LookupError("segmentation run not found")
        snapshot = self.session.get(CorpusSnapshot, segmentation.snapshot_id)
        if snapshot is None:
            raise LookupError("corpus snapshot not found")

        goal = goal.strip().lower()
        if goal not in EPISODE_GOALS:
            raise ValueError("unsupported episode goal")
        action = action.upper()
        if action not in GOAL_ACTIONS:
            raise ValueError("episode goal action must be ADD or END")
        basis = basis.upper()
        if basis not in GOAL_BASES:
            raise ValueError("unsupported episode goal basis")
        evidence = evidence or []
        reviewer = reviewer.strip() if reviewer else None
        if basis == "HUMAN_DECLARED":
            if not reviewer:
                raise ValueError("human-declared episode goal requires a reviewer")
            review_state = "CONFIRMED"
            producer = producer or "human-episode-goal@0.1.0"
        else:
            if not producer or not producer.strip():
                raise ValueError("provisionally inferred episode goal requires a producer")
            if not evidence:
                raise ValueError("provisionally inferred episode goal requires explicit evidence")
            review_state = "PROVISIONAL"

        occurred_at = self._aware(occurred_at or self._episode_start(episode.id))
        existing = list(
            self.session.scalars(
                select(EpisodeGoal)
                .where(EpisodeGoal.episode_id == episode.id)
                .order_by(EpisodeGoal.sequence)
            )
        )
        prior_by_time = [
            row
            for row in existing
            if self._aware(row.occurred_at) <= occurred_at
        ]
        active_before = self._active_goal_set(prior_by_time)
        if action == "END" and goal not in active_before[review_state]:
            raise ValueError(
                "cannot end an episode goal that is not active at the same review level"
            )
        sequence = (existing[-1].sequence if existing else 0) + 1
        observed_at = datetime.now(UTC)
        review = {
            "state": review_state,
            "reviewer": reviewer,
            "reviewed_at": observed_at.isoformat() if reviewer else None,
            "human_reviewed": basis == "HUMAN_DECLARED",
        }
        payload = {
            "episode_id": episode.id,
            "sequence": sequence,
            "goal": goal,
            "action": action,
            "basis": basis,
            "occurred_at": occurred_at.isoformat(),
            "observed_at": observed_at.isoformat(),
            "producer": producer,
            "review": review,
            "evidence": evidence,
            "alternatives": alternatives or [],
        }
        row = EpisodeGoal(
            id=new_id(),
            corpus_id=snapshot.corpus_id,
            snapshot_id=snapshot.id,
            segmentation_run_id=segmentation.id,
            episode_id=episode.id,
            sequence=sequence,
            goal=goal,
            action=action,
            basis=basis,
            occurred_at=occurred_at,
            observed_at=observed_at,
            producer=producer,
            review=review,
            evidence=evidence,
            alternatives=alternatives or [],
            content_hash=_canonical_hash(payload),
        )
        self.session.add(row)
        self.session.commit()
        return row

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
        corpus = self.session.get(Corpus, corpus_id)
        if corpus is None:
            raise LookupError("corpus not found")
        run = self._latest_outcome_run(corpus_id, run_id)
        return self.consumption_manifest_for_run(run)

    def consumption_manifest_for_run(self, run: AnalysisRun) -> dict[str, Any]:
        snapshot = self.session.get(CorpusSnapshot, run.snapshot_id)
        if snapshot is None:
            raise LookupError("outcome run snapshot not found")
        objects = list(
            self.session.scalars(
                select(OutcomeObject)
                .where(
                    OutcomeObject.discovery_run_id == run.id,
                    OutcomeObject.snapshot_id == run.snapshot_id,
                    OutcomeObject.corpus_id == snapshot.corpus_id,
                )
                .order_by(OutcomeObject.id)
            )
        )
        object_ids = [item.id for item in objects]
        participants = (
            list(
                self.session.scalars(
                    select(OutcomeParticipant)
                    .where(OutcomeParticipant.outcome_object_id.in_(object_ids))
                    .order_by(OutcomeParticipant.id)
                )
            )
            if object_ids
            else []
        )
        events = (
            list(
                self.session.scalars(
                    select(OutcomeEvent)
                    .where(OutcomeEvent.outcome_object_id.in_(object_ids))
                    .order_by(
                        OutcomeEvent.outcome_object_id,
                        OutcomeEvent.sequence,
                        OutcomeEvent.id,
                    )
                )
            )
            if object_ids
            else []
        )
        segmentation_run_id = run.configuration.get("segmentation_run_id")
        goals: list[EpisodeGoal] = []
        if segmentation_run_id:
            seg_run = self.session.get(SegmentationRun, str(segmentation_run_id))
            if seg_run is not None and seg_run.snapshot_id == run.snapshot_id:
                goals = list(
                    self.session.scalars(
                        select(EpisodeGoal)
                        .where(
                            EpisodeGoal.segmentation_run_id == seg_run.id,
                            EpisodeGoal.snapshot_id == run.snapshot_id,
                            EpisodeGoal.corpus_id == snapshot.corpus_id,
                        )
                        .order_by(
                            EpisodeGoal.episode_id,
                            EpisodeGoal.sequence,
                            EpisodeGoal.id,
                        )
                    )
                )
        body = {
            "schema": "hetaira.outcome-consumption.v1",
            "outcome_run_id": run.id,
            "snapshot_id": run.snapshot_id,
            "segmentation_run_id": str(segmentation_run_id) if segmentation_run_id else None,
            "semantic_identity_run_id": run.configuration.get("semantic_identity_run_id"),
            "semantic_identity_state_hash": run.configuration.get("semantic_identity_state_hash"),
            "state_ordering_policy": (
                "occurred_at_then_sequence_conflict_on_distinct_status_tie"
            ),
            "episode_goal_ordering_policy": "occurred_at_then_sequence",
            "object_count": len(objects),
            "participant_count": len(participants),
            "event_count": len(events),
            "episode_goal_count": len(goals),
            "objects": [
                {"id": item.id, "content_hash": item.content_hash} for item in objects
            ],
            "participants": [
                {"id": item.id, "content_hash": item.content_hash} for item in participants
            ],
            "events": [
                {
                    "id": item.id,
                    "outcome_object_id": item.outcome_object_id,
                    "sequence": item.sequence,
                    "content_hash": item.content_hash,
                }
                for item in events
            ],
            "episode_goals": [
                {
                    "id": item.id,
                    "episode_id": item.episode_id,
                    "sequence": item.sequence,
                    "content_hash": item.content_hash,
                }
                for item in goals
            ],
        }
        return {**body, "content_hash": _canonical_hash(body)}

    def payload(self, corpus_id: str, *, run_id: str | None = None) -> dict[str, Any]:
        corpus = self.session.get(Corpus, corpus_id)
        if corpus is None:
            raise LookupError("corpus not found")
        run = self._latest_outcome_run(corpus_id, run_id)
        objects = list(
            self.session.scalars(
                select(OutcomeObject)
                .where(
                    OutcomeObject.discovery_run_id == run.id,
                    OutcomeObject.snapshot_id == run.snapshot_id,
                    OutcomeObject.corpus_id == corpus_id,
                )
                .order_by(OutcomeObject.created_at, OutcomeObject.id)
            )
        )
        object_ids = [item.id for item in objects]
        participants = list(
            self.session.scalars(
                select(OutcomeParticipant)
                .where(OutcomeParticipant.outcome_object_id.in_(object_ids or [""]))
                .order_by(OutcomeParticipant.created_at, OutcomeParticipant.id)
            )
        )
        events = list(
            self.session.scalars(
                select(OutcomeEvent)
                .where(OutcomeEvent.outcome_object_id.in_(object_ids or [""]))
                .order_by(OutcomeEvent.outcome_object_id, OutcomeEvent.sequence)
            )
        )
        participants_by_object: dict[str, list[OutcomeParticipant]] = defaultdict(list)
        events_by_object: dict[str, list[OutcomeEvent]] = defaultdict(list)
        for participant in participants:
            participants_by_object[participant.outcome_object_id].append(participant)
        for event in events:
            events_by_object[event.outcome_object_id].append(event)

        segmentation_run_id = str(run.configuration.get("segmentation_run_id") or "")
        goals: list[EpisodeGoal] = []
        if segmentation_run_id:
            seg_run = self.session.get(SegmentationRun, segmentation_run_id)
            if seg_run is not None and seg_run.snapshot_id == run.snapshot_id:
                goals = list(
                    self.session.scalars(
                        select(EpisodeGoal)
                        .where(
                            EpisodeGoal.segmentation_run_id == seg_run.id,
                            EpisodeGoal.snapshot_id == run.snapshot_id,
                            EpisodeGoal.corpus_id == corpus_id,
                        )
                        .order_by(EpisodeGoal.episode_id, EpisodeGoal.sequence)
                    )
                )
        goals_by_episode: dict[str, list[EpisodeGoal]] = defaultdict(list)
        for goal in goals:
            goals_by_episode[goal.episode_id].append(goal)
        active_goals = {
            episode_id: self._active_goal_payload(rows)
            for episode_id, rows in goals_by_episode.items()
        }
        participant_rows = list(
            self.session.scalars(
                select(Participant)
                .where(Participant.corpus_id == corpus_id)
                .order_by(Participant.display_name, Participant.id)
            )
        )

        source_avail = snapshot_availability(self.session, run.snapshot_id)
        revision_cache: dict[str, RevisionAvailability | None] = {}
        event_availabilities = {
            event.id: self._event_availability(event, revision_cache)
            for event in events
        }
        goal_availabilities = {
            goal.id: self._goal_availability(goal, source_avail)
            for goal in goals
        }
        object_availabilities = {
            item.id: self._object_availability(
                item,
                events_by_object[item.id],
                event_availabilities,
                revision_cache,
            )
            for item in objects
        }
        identity_scope = self._semantic_identity_scope(
            run,
            source_avail,
            objects=objects,
            events=events,
        )
        temporal_scope = self._temporal_scope(
            run,
            source_avail,
            identity_scope,
            object_availabilities,
            event_availabilities,
            goal_availabilities,
        )
        consumption_manifest = self.consumption_manifest_for_run(run)
        unavailable_reasons = [
            "outcome_endpoints_and_state_judgments_are_not_independently_validated",
            "deterministic_candidates_are_not_definitive_outcome_labels",
            "health_and_forecasting_consumers_remain_deferred",
        ]
        if temporal_scope["availability_status"] != KNOWN:
            unavailable_reasons.extend(temporal_scope["unknown_reasons"])

        return {
            "schema": "hetaira.outcome-events.v1",
            "analysis_version": ANALYSIS_VERSION,
            "run": self._run_payload(run),
            "validity_report": provisional_validity_report(
                run_id=run.id,
                execution_status=run.status,
                sample_size=len(objects),
                unavailable_reasons=list(dict.fromkeys(unavailable_reasons)),
            ),
            "temporal_scope": temporal_scope,
            "consumption_manifest": consumption_manifest,
            "dependencies": {
                "segmentation_run_id": segmentation_run_id,
                "segmentation_fingerprint": run.configuration["segmentation_fingerprint"],
                "foundation_run_id": run.configuration["foundation_run_id"],
                "semantic_identity_run_id": run.configuration["semantic_identity_run_id"],
                "semantic_identity_state_hash": run.configuration[
                    "semantic_identity_state_hash"
                ],
            },
            "outcome_vocabulary": {
                key: list(values) for key, values in OUTCOME_VOCABULARY.items()
            },
            "state_ordering_policy": (
                "occurred_at_then_sequence_conflict_on_distinct_status_tie"
            ),
            "episode_goal_ordering_policy": "occurred_at_then_sequence",
            "participants": [
                {"id": row.id, "display_name": row.display_name, "pseudonym": row.pseudonym}
                for row in participant_rows
            ],
            "objects": [
                self._object_payload(
                    item,
                    participants_by_object[item.id],
                    events_by_object[item.id],
                    object_availability=object_availabilities[item.id],
                    event_availabilities=event_availabilities,
                )
                for item in objects
            ],
            "episode_goal_vocabulary": sorted(EPISODE_GOALS),
            "episode_goals": [
                self._goal_payload(row, availability=goal_availabilities[row.id])
                for row in goals
            ],
            "active_episode_goals": active_goals,
            "guardrails": [
                "a reply edge does not answer or resolve a question by itself",
                "silence does not reject a proposal",
                "ANSWERS and ACCEPTS discourse proposals never create definitive outcome events",
                "proposal acceptance does not establish commitment completion",
                "reopening and reversal append events; prior evidence is never rewritten",
                "absence of a reviewed event remains UNKNOWN rather than a terminal status",
                "generic conversation goals are never inherited as episode truth",
            ],
        }

    def _discover_candidates(
        self,
        corpus: Corpus,
        run: AnalysisRun,
        segmentation: SegmentationRun,
        foundation_run: AnalysisRun,
        identity_run: AnalysisRun,
        identity_map: dict[str, dict[str, Any] | None],
    ) -> int:
        proposition_rows = list(
            self.session.execute(
                select(
                    PropositionMention.id,
                    PropositionMention.span_id,
                    PropositionMention.normalized_text,
                )
                .join(Annotation, Annotation.id == PropositionMention.annotation_id)
                .where(
                    Annotation.run_id == foundation_run.id,
                    Annotation.snapshot_id == run.snapshot_id,
                )
                .execution_options(yield_per=STREAM_BATCH)
            )
        )
        proposition_by_span = {
            span_id: (proposition_id, normalized_text)
            for proposition_id, span_id, normalized_text in proposition_rows
        }
        proposition_by_id = {
            proposition_id: normalized_text
            for proposition_id, _span_id, normalized_text in proposition_rows
        }
        statement = (
            select(
                Annotation.id,
                Annotation.value,
                Annotation.evidence,
                Annotation.alternatives,
                Span.id,
                Span.start_codepoint,
                Span.end_codepoint,
                MessageRevision.id,
                MessageRevision.text,
                Message.id,
                Message.sender_id,
                Message.resolved_timestamp,
                SegmentationMembership.episode_id,
            )
            .join(Span, Span.id == Annotation.object_id)
            .join(MessageRevision, MessageRevision.id == Span.revision_id)
            .join(Message, Message.id == MessageRevision.message_id)
            .join(Conversation, Conversation.id == Message.conversation_id)
            .join(
                SnapshotMessageRevision,
                and_(
                    SnapshotMessageRevision.message_id == Message.id,
                    SnapshotMessageRevision.revision_id == MessageRevision.id,
                    SnapshotMessageRevision.snapshot_id == run.snapshot_id,
                ),
            )
            .join(
                SegmentationMembership,
                and_(
                    SegmentationMembership.segmentation_run_id == segmentation.id,
                    SegmentationMembership.revision_id == MessageRevision.id,
                ),
            )
            .where(
                Annotation.run_id == foundation_run.id,
                Annotation.snapshot_id == run.snapshot_id,
                Annotation.object_type == "span",
                Annotation.kind == "dialogue_act",
                Conversation.corpus_id == corpus.id,
            )
            .order_by(
                Message.resolved_timestamp,
                Message.id,
                Span.start_codepoint,
                Annotation.id,
            )
            .execution_options(yield_per=STREAM_BATCH)
        )
        observed_at = datetime.now(UTC)
        created = 0
        object_rows: list[dict[str, Any]] = []
        participant_rows: list[dict[str, Any]] = []
        event_rows: list[dict[str, Any]] = []
        known_participants = {
            participant_id
            for participant_id in self.session.scalars(
                select(Participant.id).where(Participant.corpus_id == corpus.id)
            )
        }
        for (
            annotation_id,
            annotation_value,
            annotation_evidence,
            annotation_alternatives,
            span_id,
            start_codepoint,
            end_codepoint,
            revision_id,
            revision_text,
            message_id,
            sender_id,
            resolved_timestamp,
            episode_id,
        ) in self.session.execute(statement):
            label = str((annotation_value or {}).get("label", "")).upper()
            mapping = DISCOVERY_LABELS.get(label)
            if mapping is None:
                continue
            object_type, initial_status = mapping
            proposition = proposition_by_span.get(span_id)
            revision = _RevisionRef(id=revision_id, text=revision_text)
            endpoint = self._endpoint(
                object_type,
                revision,
                start_codepoint,
                end_codepoint,
                proposition[0] if proposition is not None else None,
                identity_map,
                proposition_by_id=proposition_by_id,
            )
            exact_text = revision_text[start_codepoint:end_codepoint]
            exact_text_hash = hashlib.sha256(exact_text.encode()).hexdigest()
            review = {
                "state": "PROVISIONAL",
                "reviewer": None,
                "reviewed_at": None,
                "human_reviewed": False,
            }
            evidence = [
                *(annotation_evidence or []),
                {
                    "object_type": "dialogue_act_annotation",
                    "object_id": annotation_id,
                    "label": label,
                    "analysis_run_id": foundation_run.id,
                },
            ]
            payload = {
                "discovery_run_id": run.id,
                "source_annotation_id": annotation_id,
                "object_type": object_type,
                "source_revision_id": revision_id,
                "source_span": [start_codepoint, end_codepoint],
                "endpoint": endpoint,
            }
            item_id = new_id()
            object_rows.append(
                {
                    "id": item_id,
                    "corpus_id": corpus.id,
                    "snapshot_id": run.snapshot_id,
                    "discovery_run_id": run.id,
                    "semantic_identity_run_id": identity_run.id,
                    "segmentation_run_id": segmentation.id,
                    "episode_id": episode_id,
                    "object_type": object_type,
                    "source_message_id": message_id,
                    "source_revision_id": revision_id,
                    "source_annotation_id": annotation_id,
                    "source_start_codepoint": start_codepoint,
                    "source_end_codepoint": end_codepoint,
                    "exact_text": exact_text,
                    "exact_text_hash": exact_text_hash,
                    "endpoint": endpoint,
                    "producer": f"{ANALYSIS_VERSION}:deterministic-dialogue-act-candidate",
                    "discovery_basis": "DETERMINISTIC_PROPOSAL",
                    "record_status": "PROVISIONAL_CANDIDATE",
                    "review": review,
                    "evidence": evidence,
                    "alternatives": annotation_alternatives or [],
                    "content_hash": _canonical_hash(payload),
                }
            )
            if sender_id:
                if sender_id not in known_participants:
                    raise LookupError("participant not found")
                participant_payload = {
                    "outcome_object_id": item_id,
                    "participant_id": sender_id,
                    "role": "AUTHOR",
                    "evidence": evidence,
                }
                participant_rows.append(
                    {
                        "id": new_id(),
                        "outcome_object_id": item_id,
                        "participant_id": sender_id,
                        "role": "AUTHOR",
                        "evidence": evidence,
                        "content_hash": _canonical_hash(participant_payload),
                    }
                )
            occurred_at = self._aware(resolved_timestamp)
            observed = self._aware(observed_at)
            event_payload = {
                "outcome_object_id": item_id,
                "sequence": 1,
                "episode_id": episode_id,
                "status": initial_status,
                "observation_state": "OBSERVED",
                "occurred_at": occurred_at.isoformat(),
                "observed_at": observed.isoformat(),
                "source_message_id": message_id,
                "source_revision_id": revision_id,
                "actor_id": sender_id,
                "endpoint": endpoint,
                "producer": f"{ANALYSIS_VERSION}:deterministic-dialogue-act-candidate",
                "review": review,
                "evidence": evidence,
                "alternatives": annotation_alternatives or [],
            }
            event_rows.append(
                {
                    "id": new_id(),
                    "outcome_object_id": item_id,
                    "sequence": 1,
                    "episode_id": episode_id,
                    "status": initial_status,
                    "observation_state": "OBSERVED",
                    "occurred_at": occurred_at,
                    "observed_at": observed,
                    "source_message_id": message_id,
                    "source_revision_id": revision_id,
                    "actor_id": sender_id,
                    "endpoint": endpoint,
                    "producer": f"{ANALYSIS_VERSION}:deterministic-dialogue-act-candidate",
                    "review": review,
                    "evidence": evidence,
                    "alternatives": annotation_alternatives or [],
                    "content_hash": _canonical_hash(event_payload),
                }
            )
            created += 1
            if len(object_rows) >= INSERT_BATCH:
                _bulk_insert(self.session, OutcomeObject, object_rows)
                _bulk_insert(self.session, OutcomeParticipant, participant_rows)
                _bulk_insert(self.session, OutcomeEvent, event_rows)
                object_rows = []
                participant_rows = []
                event_rows = []
        _bulk_insert(self.session, OutcomeObject, object_rows)
        _bulk_insert(self.session, OutcomeParticipant, participant_rows)
        _bulk_insert(self.session, OutcomeEvent, event_rows)
        return created

    def _append_event_row(
        self,
        item: OutcomeObject,
        *,
        status: str,
        episode_id: str,
        occurred_at: datetime,
        observed_at: datetime,
        source_message_id: str | None,
        source_revision_id: str | None,
        actor_id: str | None,
        endpoint: dict[str, Any],
        producer: str,
        review: dict[str, Any],
        evidence: list[dict[str, Any]],
        alternatives: list[dict[str, Any]],
    ) -> OutcomeEvent:
        self._validate_status(item.object_type, status)
        occurred_at = self._aware(occurred_at)
        observed_at = self._aware(observed_at)
        sequence = (
            self.session.scalar(
                select(func.max(OutcomeEvent.sequence)).where(
                    OutcomeEvent.outcome_object_id == item.id
                )
            )
            or 0
        ) + 1
        payload = {
            "outcome_object_id": item.id,
            "sequence": sequence,
            "episode_id": episode_id,
            "status": status,
            "observation_state": "OBSERVED",
            "occurred_at": occurred_at.isoformat(),
            "observed_at": observed_at.isoformat(),
            "source_message_id": source_message_id,
            "source_revision_id": source_revision_id,
            "actor_id": actor_id,
            "endpoint": endpoint,
            "producer": producer,
            "review": review,
            "evidence": evidence,
            "alternatives": alternatives,
        }
        event = OutcomeEvent(
            id=new_id(),
            outcome_object_id=item.id,
            sequence=sequence,
            episode_id=episode_id,
            status=status,
            observation_state="OBSERVED",
            occurred_at=occurred_at,
            observed_at=observed_at,
            source_message_id=source_message_id,
            source_revision_id=source_revision_id,
            actor_id=actor_id,
            endpoint=endpoint,
            producer=producer,
            review=review,
            evidence=evidence,
            alternatives=alternatives,
            content_hash=_canonical_hash(payload),
        )
        self.session.add(event)
        self.session.flush()
        return event

    def _participants(
        self,
        item: OutcomeObject,
        source_message: Message,
        participant_roles: list[dict[str, str]],
        *,
        evidence: list[dict[str, Any]],
    ) -> None:
        roles = {
            (entry["participant_id"], entry.get("role", "PARTICIPANT").upper())
            for entry in participant_roles
        }
        if source_message.sender_id:
            roles.add((source_message.sender_id, "AUTHOR"))
        for participant_id, role in sorted(roles):
            self._require_participant(item.corpus_id, participant_id)
            payload = {
                "outcome_object_id": item.id,
                "participant_id": participant_id,
                "role": role,
                "evidence": evidence,
            }
            self.session.add(
                OutcomeParticipant(
                    id=new_id(),
                    outcome_object_id=item.id,
                    participant_id=participant_id,
                    role=role,
                    evidence=evidence,
                    content_hash=_canonical_hash(payload),
                )
            )

    def _endpoint(
        self,
        object_type: str,
        revision: MessageRevision | _RevisionRef,
        start_codepoint: int,
        end_codepoint: int,
        proposition_id: str | None,
        identity_map: dict[str, dict[str, Any] | None],
        *,
        proposition_by_id: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        if object_type == "QUESTION":
            text = revision.text[start_codepoint:end_codepoint]
            exact_text_hash = hashlib.sha256(text.encode()).hexdigest()
            return {
                "status": "AVAILABLE",
                "kind": "QUESTION_SPAN",
                "question_key": _canonical_hash(
                    {
                        "revision_id": revision.id,
                        "start_codepoint": start_codepoint,
                        "end_codepoint": end_codepoint,
                        "exact_text_hash": exact_text_hash,
                    }
                ),
                "revision_id": revision.id,
                "start_codepoint": start_codepoint,
                "end_codepoint": end_codepoint,
                "exact_text_hash": exact_text_hash,
                "text": text,
            }
        if proposition_id is None:
            return {
                "status": "UNAVAILABLE",
                "kind": "PROPOSITION",
                "reason": "exact_proposition_endpoint_not_materialized",
                "revision_id": revision.id,
                "start_codepoint": start_codepoint,
                "end_codepoint": end_codepoint,
            }
        return self._proposition_endpoint(
            proposition_id, identity_map, proposition_by_id=proposition_by_id
        )

    def _proposition_endpoint(
        self,
        proposition_id: str,
        identity_map: dict[str, dict[str, Any] | None],
        *,
        proposition_by_id: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        if proposition_by_id is not None:
            normalized_text = proposition_by_id.get(proposition_id)
            if normalized_text is None:
                raise LookupError("proposition endpoint not found")
            proposition_key = proposition_id
        else:
            proposition = self.session.get(PropositionMention, proposition_id)
            if proposition is None:
                raise LookupError("proposition endpoint not found")
            normalized_text = proposition.normalized_text
            proposition_key = proposition.id
        if proposition_key not in identity_map:
            raise ValueError(
                "proposition endpoint is outside the pinned semantic identity run"
            )
        identity = identity_map.get(proposition_key)
        comparison_key = (
            f"cluster:{identity['cluster_id']}:v{identity['cluster_version']}"
            if identity is not None and identity.get("cluster_id")
            else f"proposition:{proposition_key}"
        )
        return {
            "status": "AVAILABLE",
            "kind": "PROPOSITION",
            "proposition_id": proposition_key,
            "text": normalized_text,
            "comparison_key": comparison_key,
            "comparison_basis": (
                identity["identity_level"]
                if identity is not None
                else "EXACT_PROPOSITION_MENTION"
            ),
            "identity_reference": identity,
        }

    def _identity_map(
        self, corpus_id: str, identity_run_id: str
    ) -> tuple[dict[str, dict[str, Any] | None], str]:
        payload = SemanticIdentityService(self.session).payload(corpus_id, run_id=identity_run_id)
        identity_map = {
            item["id"]: item.get("identity_reference")
            for item in payload["proposition_mentions"]
        }
        return identity_map, _canonical_hash(identity_map)

    def _frozen_identity_map(
        self,
        corpus_id: str,
        outcome_run: AnalysisRun,
        identity_run_id: str,
    ) -> dict[str, dict[str, Any] | None]:
        identity_map, state_hash = self._identity_map(corpus_id, identity_run_id)
        if state_hash != outcome_run.configuration.get("semantic_identity_state_hash"):
            raise ValueError(
                "semantic identity changed after this outcome run; create a new outcome run "
                "before adding a new endpoint"
            )
        return identity_map

    def _object_payload(
        self,
        item: OutcomeObject,
        participants: list[OutcomeParticipant],
        events: list[OutcomeEvent],
        *,
        object_availability: dict[str, Any] | None = None,
        event_availabilities: dict[str, dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        confirmed = [event for event in events if event.review.get("state") == "CONFIRMED"]
        disputed = [event for event in events if event.review.get("state") == "DISPUTED"]
        candidate = [
            event
            for event in events
            if event.review.get("state") in {"PROVISIONAL", "DISPUTED"}
        ]
        latest_confirmed, tied_confirmed, confirmed_tie_conflict = (
            self._chronological_latest_event(confirmed)
        )
        latest_candidate, _tied_candidate, candidate_tie_conflict = (
            self._chronological_latest_event(candidate)
        )
        uncertainty = domain_record_uncertainty_input(
            source_object_type="outcome_object",
            source_object_id=item.id,
            source_revision_id=item.source_revision_id,
            analysis_run_id=item.discovery_run_id,
            artifact_hash=item.content_hash,
            review=item.review,
            alternatives=item.alternatives,
            dependencies=self._outcome_uncertainty_dependencies(
                item.endpoint,
                source_annotation_id=item.source_annotation_id,
            ),
            endpoint_available=item.endpoint.get("status") == "AVAILABLE",
        )
        return {
            "id": item.id,
            "object_type": item.object_type,
            "episode_id": item.episode_id,
            "segmentation_run_id": item.segmentation_run_id,
            "source": {
                "message_id": item.source_message_id,
                "revision_id": item.source_revision_id,
                "annotation_id": item.source_annotation_id,
                "start_codepoint": item.source_start_codepoint,
                "end_codepoint": item.source_end_codepoint,
                "exact_text": item.exact_text,
                "exact_text_hash": item.exact_text_hash,
            },
            "endpoint": item.endpoint,
            "producer": item.producer,
            "discovery_basis": item.discovery_basis,
            "record_status": item.record_status,
            "review": item.review,
            "evidence": item.evidence,
            "alternatives": item.alternatives,
            **uncertainty_contract_payload(uncertainty),
            "participants": [
                {
                    "participant_id": participant.participant_id,
                    "role": participant.role,
                    "evidence": participant.evidence,
                }
                for participant in participants
            ],
            "accepted_status": latest_confirmed.status if latest_confirmed else None,
            "candidate_status": (
                latest_candidate.status
                if latest_candidate and not candidate_tie_conflict
                else None
            ),
            "reviewed_outcome_observation": (
                {
                    "state": "CONFLICTED",
                    "latest_confirmed_event_id": None,
                    "tied_latest_confirmed_event_ids": [event.id for event in tied_confirmed],
                    "tied_latest_confirmed_statuses": sorted(
                        {event.status for event in tied_confirmed}
                    ),
                    "state_ordering_policy": (
                        "occurred_at_then_sequence_conflict_on_distinct_status_tie"
                    ),
                    "missing_evidence_does_not_imply_status": True,
                }
                if confirmed_tie_conflict
                else {
                    "state": "OBSERVED" if latest_confirmed is not None else "UNKNOWN",
                    "latest_confirmed_event_id": (
                        latest_confirmed.id if latest_confirmed else None
                    ),
                    "state_ordering_policy": (
                        "occurred_at_then_sequence_conflict_on_distinct_status_tie"
                    ),
                    "missing_evidence_does_not_imply_status": True,
                }
            ),
            "disputed_event_ids": [event.id for event in disputed],
            **({"availability": object_availability} if object_availability is not None else {}),
            "events": [
                self._event_payload(
                    event,
                    analysis_run_id=item.discovery_run_id,
                    availability=(
                        event_availabilities.get(event.id)
                        if event_availabilities is not None
                        else None
                    ),
                )
                for event in events
            ],
        }

    def _event_payload(
        self,
        event: OutcomeEvent,
        *,
        analysis_run_id: str,
        availability: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        uncertainty = domain_record_uncertainty_input(
            source_object_type="outcome_event",
            source_object_id=event.id,
            source_revision_id=event.source_revision_id,
            analysis_run_id=analysis_run_id,
            artifact_hash=event.content_hash,
            review=event.review,
            alternatives=event.alternatives,
            dependencies=[
                MeasurementSourceIdentity(
                    object_type="outcome_object",
                    object_id=event.outcome_object_id,
                    analysis_run_id=analysis_run_id,
                ),
                *self._outcome_uncertainty_dependencies(event.endpoint),
            ],
            endpoint_available=event.endpoint.get("status") == "AVAILABLE",
        )
        return {
            "id": event.id,
            "sequence": event.sequence,
            "episode_id": event.episode_id,
            "status": event.status,
            "observation_state": event.observation_state,
            "occurred_at": event.occurred_at.isoformat(),
            "observed_at": event.observed_at.isoformat(),
            "source_message_id": event.source_message_id,
            "source_revision_id": event.source_revision_id,
            "actor_id": event.actor_id,
            "endpoint": event.endpoint,
            "producer": event.producer,
            "review": event.review,
            "evidence": event.evidence,
            "alternatives": event.alternatives,
            **({"availability": availability} if availability is not None else {}),
            **uncertainty_contract_payload(uncertainty),
        }

    @staticmethod
    def _goal_payload(
        row: EpisodeGoal,
        *,
        availability: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        uncertainty = domain_record_uncertainty_input(
            source_object_type="episode_goal",
            source_object_id=row.id,
            artifact_hash=row.content_hash,
            review=row.review,
            alternatives=row.alternatives,
            dependencies=[
                MeasurementSourceIdentity(
                    object_type="segmentation_episode",
                    object_id=row.episode_id,
                )
            ],
        )
        return {
            "id": row.id,
            "episode_id": row.episode_id,
            "sequence": row.sequence,
            "goal": row.goal,
            "action": row.action,
            "basis": row.basis,
            "occurred_at": row.occurred_at.isoformat(),
            "observed_at": row.observed_at.isoformat(),
            "producer": row.producer,
            "review": row.review,
            "evidence": row.evidence,
            "alternatives": row.alternatives,
            **({"availability": availability} if availability is not None else {}),
            **uncertainty_contract_payload(uncertainty),
        }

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
        event: OutcomeEvent,
        revision_cache: dict[str, RevisionAvailability | None],
    ) -> dict[str, Any]:
        observed_at = utc(event.observed_at)
        reviewed_at = (
            self._optional_datetime(event.review.get("reviewed_at"))
            if isinstance(event.review, dict)
            else None
        )
        review_candidates = [t for t in (observed_at, reviewed_at) if t is not None]
        review_available_at = max(review_candidates) if review_candidates else None
        event_at = utc(event.occurred_at)

        if event.source_revision_id is not None:
            source = self._revision_availability_cached(event.source_revision_id, revision_cache)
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
            available_at = max(dependency_times)
            return {
                "availability_status": KNOWN,
                "available_at": available_at.isoformat(),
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

    def _object_availability(
        self,
        item: OutcomeObject,
        events: list[OutcomeEvent],
        event_availabilities: dict[str, dict[str, Any]],
        revision_cache: dict[str, RevisionAvailability | None],
    ) -> dict[str, Any]:
        source = self._revision_availability_cached(item.source_revision_id, revision_cache)
        reasons: list[str] = []
        dependency_times: list[datetime] = []
        known = True
        if source is None or source.status != KNOWN or source.evidence_available_at is None:
            known = False
            reasons.append("source_revision_availability_unknown")
        else:
            dependency_times.append(source.evidence_available_at)
        reviewed_at = (
            self._optional_datetime(item.review.get("reviewed_at"))
            if isinstance(item.review, dict)
            else None
        )
        if reviewed_at is not None:
            dependency_times.append(reviewed_at)
        for event in events:
            ev_avail = event_availabilities.get(event.id)
            if ev_avail is None or ev_avail.get("availability_status") != KNOWN:
                known = False
                if ev_avail and ev_avail.get("reason"):
                    reasons.append(str(ev_avail["reason"]))
                else:
                    reasons.append("outcome_event_availability_unknown")
            else:
                ev_time = self._optional_datetime(ev_avail.get("available_at"))
                if ev_time is not None:
                    dependency_times.append(ev_time)
        available_at = max(dependency_times) if known and dependency_times else None
        return {
            "availability_status": KNOWN if available_at is not None else UNKNOWN,
            "available_at": available_at.isoformat() if available_at else None,
            "source_availability_status": (
                KNOWN
                if source is not None
                and source.status == KNOWN
                and source.evidence_available_at is not None
                else UNKNOWN
            ),
            "source_evidence_available_at": (
                source.evidence_available_at.isoformat()
                if source is not None and source.evidence_available_at is not None
                else None
            ),
            "reason": ",".join(sorted(set(reasons))) if reasons else None,
        }

    def _goal_availability(
        self,
        goal: EpisodeGoal,
        source_avail: Any,
    ) -> dict[str, Any]:
        observed_at = utc(goal.observed_at)
        reviewed_at = (
            self._optional_datetime(goal.review.get("reviewed_at"))
            if isinstance(goal.review, dict)
            else None
        )
        review_candidates = [t for t in (observed_at, reviewed_at) if t is not None]
        review_available_at = max(review_candidates) if review_candidates else None
        event_at = utc(goal.occurred_at)

        if goal.basis == "HUMAN_DECLARED":
            if review_available_at is None:
                return {
                    "availability_status": UNKNOWN,
                    "available_at": None,
                    "event_at": event_at.isoformat() if event_at else None,
                    "observed_at": None,
                    "review_available_at": None,
                    "source_availability_status": "NOT_APPLICABLE",
                    "reason": "review_observation_time_unknown",
                }
            return {
                "availability_status": KNOWN,
                "available_at": review_available_at.isoformat(),
                "event_at": event_at.isoformat() if event_at else None,
                "observed_at": observed_at.isoformat() if observed_at else None,
                "review_available_at": review_available_at.isoformat(),
                "source_availability_status": "NOT_APPLICABLE",
                "reason": None,
            }

        if (
            source_avail.input_availability_status != KNOWN
            or source_avail.max_input_available_at is None
        ):
            return {
                "availability_status": UNKNOWN,
                "available_at": None,
                "event_at": event_at.isoformat() if event_at else None,
                "observed_at": observed_at.isoformat() if observed_at else None,
                "review_available_at": (
                    review_available_at.isoformat() if review_available_at else None
                ),
                "source_availability_status": UNKNOWN,
                "reason": "source_revision_availability_unknown",
            }
        dependency_times = [source_avail.max_input_available_at]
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
            "reason": None,
        }

    def availability_summary_for_run(self, run: AnalysisRun) -> dict[str, Any]:
        snapshot = self.session.get(CorpusSnapshot, run.snapshot_id)
        if snapshot is None:
            return {
                "availability_status": UNKNOWN,
                "available_at": None,
                "unknown_reasons": ["outcome_snapshot_not_found"],
            }
        objects = list(
            self.session.scalars(
                select(OutcomeObject)
                .where(
                    OutcomeObject.discovery_run_id == run.id,
                    OutcomeObject.snapshot_id == run.snapshot_id,
                    OutcomeObject.corpus_id == snapshot.corpus_id,
                )
                .order_by(OutcomeObject.id)
            )
        )
        object_ids = [item.id for item in objects]
        events = (
            list(
                self.session.scalars(
                    select(OutcomeEvent)
                    .where(OutcomeEvent.outcome_object_id.in_(object_ids))
                    .order_by(
                        OutcomeEvent.outcome_object_id,
                        OutcomeEvent.sequence,
                        OutcomeEvent.id,
                    )
                )
            )
            if object_ids
            else []
        )
        events_by_object: dict[str, list[OutcomeEvent]] = defaultdict(list)
        for ev in events:
            events_by_object[ev.outcome_object_id].append(ev)
        segmentation_run_id = run.configuration.get("segmentation_run_id")
        goals: list[EpisodeGoal] = []
        if segmentation_run_id:
            seg_run = self.session.get(SegmentationRun, str(segmentation_run_id))
            if seg_run is not None and seg_run.snapshot_id == run.snapshot_id:
                goals = list(
                    self.session.scalars(
                        select(EpisodeGoal)
                        .where(
                            EpisodeGoal.segmentation_run_id == seg_run.id,
                            EpisodeGoal.snapshot_id == run.snapshot_id,
                            EpisodeGoal.corpus_id == snapshot.corpus_id,
                        )
                        .order_by(
                            EpisodeGoal.episode_id,
                            EpisodeGoal.sequence,
                            EpisodeGoal.id,
                        )
                    )
                )
        source_avail = snapshot_availability(self.session, run.snapshot_id)
        revision_cache: dict[str, RevisionAvailability | None] = {}
        event_availabilities = {
            event.id: self._event_availability(event, revision_cache)
            for event in events
        }
        goal_availabilities = {
            goal.id: self._goal_availability(goal, source_avail)
            for goal in goals
        }
        object_availabilities = {
            item.id: self._object_availability(
                item,
                events_by_object[item.id],
                event_availabilities,
                revision_cache,
            )
            for item in objects
        }
        identity_scope = self._semantic_identity_scope(
            run,
            source_avail,
            objects=objects,
            events=events,
        )
        return self._temporal_scope(
            run,
            source_avail,
            identity_scope,
            object_availabilities,
            event_availabilities,
            goal_availabilities,
        )

    def _semantic_identity_scope(
        self,
        run: AnalysisRun,
        source_avail: Any,
        *,
        objects: list[OutcomeObject],
        events: list[OutcomeEvent],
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

        # Bound consumed semantic-identity availability to the clusters actually referenced by
        # this outcome run so unconsumed post-run semantic-identity reviews never drift its scope.
        consumed_cluster_ids: set[str] = set()
        for record in (*objects, *events):
            endpoint = record.endpoint if isinstance(record.endpoint, dict) else {}
            identity_ref = endpoint.get("identity_reference")
            if isinstance(identity_ref, dict) and identity_ref.get("cluster_id"):
                consumed_cluster_ids.add(str(identity_ref["cluster_id"]))

        dependency_times: list[datetime] = [base_available]
        if consumed_cluster_ids:
            clusters = list(
                self.session.scalars(
                    select(PropositionCluster).where(
                        PropositionCluster.run_id == identity_run.id,
                        PropositionCluster.id.in_(sorted(consumed_cluster_ids)),
                    )
                )
            )
            cluster_ids_in_run = [c.id for c in clusters]
            if cluster_ids_in_run:
                memberships = list(
                    self.session.scalars(
                        select(PropositionClusterMembership).where(
                            PropositionClusterMembership.cluster_id.in_(cluster_ids_in_run)
                        )
                    )
                )
                review_ids = sorted(
                    {m.review_id for m in memberships if m.review_id is not None}
                )
                if review_ids:
                    for review in self.session.scalars(
                        select(SemanticIdentityReview).where(
                            SemanticIdentityReview.id.in_(review_ids)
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
            "consumed_cluster_count": len(consumed_cluster_ids),
            "reason": None,
        }

    def _temporal_scope(
        self,
        run: AnalysisRun,
        source_avail: Any,
        identity_scope: dict[str, Any],
        object_availabilities: dict[str, dict[str, Any]],
        event_availabilities: dict[str, dict[str, Any]],
        goal_availabilities: dict[str, dict[str, Any]],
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

        max_event_at: datetime | None = None
        for item in event_availabilities.values():
            if item.get("availability_status") != KNOWN:
                dependencies_known = False
                unknown_reasons.append(
                    str(item.get("reason") or "outcome_event_availability_unknown")
                )
            else:
                ev_time = self._optional_datetime(item.get("available_at"))
                if ev_time is not None:
                    dependency_times.append(ev_time)
                    if max_event_at is None or ev_time > max_event_at:
                        max_event_at = ev_time

        max_goal_at: datetime | None = None
        for item in goal_availabilities.values():
            if item.get("availability_status") != KNOWN:
                dependencies_known = False
                unknown_reasons.append(
                    str(item.get("reason") or "episode_goal_availability_unknown")
                )
            else:
                goal_time = self._optional_datetime(item.get("available_at"))
                if goal_time is not None:
                    dependency_times.append(goal_time)
                    if max_goal_at is None or goal_time > max_goal_at:
                        max_goal_at = goal_time

        max_object_at: datetime | None = None
        for item in object_availabilities.values():
            if item.get("availability_status") != KNOWN:
                dependencies_known = False
                unknown_reasons.append(
                    str(item.get("reason") or "outcome_object_availability_unknown")
                )
            else:
                obj_time = self._optional_datetime(item.get("available_at"))
                if obj_time is not None:
                    dependency_times.append(obj_time)
                    if max_object_at is None or obj_time > max_object_at:
                        max_object_at = obj_time

        available_at = max(dependency_times) if dependencies_known and dependency_times else None
        dedup_reasons = sorted(set(unknown_reasons))
        return {
            **scope,
            "availability_status": KNOWN if available_at is not None else UNKNOWN,
            "available_at": available_at.isoformat() if available_at else None,
            "max_dependency_available_at": available_at.isoformat() if available_at else None,
            "max_object_available_at": max_object_at.isoformat() if max_object_at else None,
            "max_event_available_at": max_event_at.isoformat() if max_event_at else None,
            "max_goal_available_at": max_goal_at.isoformat() if max_goal_at else None,
            "semantic_identity_available_at": (
                identity_available_at.isoformat() if identity_available_at else None
            ),
            "unknown_reasons": dedup_reasons,
            "dependency_availability": {
                "outcome_objects": len(object_availabilities),
                "outcome_events": len(event_availabilities),
                "episode_goals": len(goal_availabilities),
                "all_known": dependencies_known and available_at is not None,
            },
            "predictive_eligible": False,
            "predictive_reason": (
                "outcome_history_materialized_from_retrospective_snapshot_and_live_reviews"
            ),
        }

    @staticmethod
    def _outcome_uncertainty_dependencies(
        endpoint: dict[str, Any],
        *,
        source_annotation_id: str | None = None,
    ) -> list[MeasurementSourceIdentity]:
        dependencies: list[MeasurementSourceIdentity] = []
        if source_annotation_id is not None:
            dependencies.append(
                MeasurementSourceIdentity(
                    object_type="annotation",
                    object_id=source_annotation_id,
                )
            )
        proposition_id = endpoint.get("proposition_id")
        if proposition_id:
            dependencies.append(
                MeasurementSourceIdentity(
                    object_type="proposition_mention",
                    object_id=str(proposition_id),
                )
            )
        identity = endpoint.get("identity_reference")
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
        return dependencies

    def _active_goal_payload(self, rows: list[EpisodeGoal]) -> dict[str, list[str]]:
        active = self._active_goal_set(rows)
        return {
            "human_declared": sorted(active["CONFIRMED"]),
            "provisionally_inferred": sorted(active["PROVISIONAL"]),
        }

    @staticmethod
    def _aware(value: datetime) -> datetime:
        return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)

    @classmethod
    def _chronological_latest_event(
        cls,
        events: list[OutcomeEvent],
    ) -> tuple[OutcomeEvent | None, list[OutcomeEvent], bool]:
        if not events:
            return None, [], False
        ordered = sorted(
            events,
            key=lambda event: (cls._aware(event.occurred_at), event.sequence, event.id),
        )
        latest_at = cls._aware(ordered[-1].occurred_at)
        tied = [event for event in ordered if cls._aware(event.occurred_at) == latest_at]
        if len({event.status for event in tied}) > 1:
            return None, tied, True
        return ordered[-1], tied, False

    @classmethod
    def _active_goal_set(cls, rows: list[EpisodeGoal]) -> dict[str, set[str]]:
        active = {"CONFIRMED": set(), "PROVISIONAL": set()}
        ordered = sorted(
            rows,
            key=lambda row: (cls._aware(row.occurred_at), row.sequence, row.id),
        )
        for row in ordered:
            state = str(row.review.get("state"))
            if state not in active:
                continue
            if row.action == "ADD":
                active[state].add(row.goal)
            elif row.action == "END":
                active[state].discard(row.goal)
        return active

    def _source_context(
        self,
        run: AnalysisRun,
        revision_id: str,
        start_codepoint: int,
        end_codepoint: int,
    ) -> dict[str, Any]:
        revision = self.session.get(MessageRevision, revision_id)
        if revision is None:
            raise LookupError("source revision not found")
        membership_in_snapshot = self.session.scalar(
            select(SnapshotMessageRevision.id).where(
                SnapshotMessageRevision.snapshot_id == run.snapshot_id,
                SnapshotMessageRevision.revision_id == revision.id,
            )
        )
        if membership_in_snapshot is None:
            raise ValueError("source revision is outside the outcome run snapshot")
        if not 0 <= start_codepoint < end_codepoint <= len(revision.text):
            raise ValueError("source offsets are outside the selected revision")
        membership = self.session.scalar(
            select(SegmentationMembership).where(
                SegmentationMembership.segmentation_run_id
                == run.configuration["segmentation_run_id"],
                SegmentationMembership.revision_id == revision.id,
            )
        )
        if membership is None:
            raise ValueError("source revision is outside the pinned segmentation run")
        message = self.session.get(Message, revision.message_id)
        if message is None:
            raise LookupError("source message not found")
        exact_text = revision.text[start_codepoint:end_codepoint]
        return {
            "revision": revision,
            "message": message,
            "membership": membership,
            "exact_text": exact_text,
            "exact_text_hash": hashlib.sha256(exact_text.encode()).hexdigest(),
        }

    def _episode_start(self, episode_id: str) -> datetime:
        timestamp = self.session.scalar(
            select(func.min(Message.resolved_timestamp))
            .join(SegmentationMembership, SegmentationMembership.message_id == Message.id)
            .where(SegmentationMembership.episode_id == episode_id)
        )
        if timestamp is None:
            raise ValueError("episode has no message membership")
        return timestamp

    def _segmentation(
        self,
        corpus_id: str,
        snapshot: CorpusSnapshot,
        run_id: str | None,
    ) -> SegmentationRun:
        service = SnapshotSegmentationService(self.session)
        if run_id is not None:
            run = service.latest(corpus_id, snapshot_id=snapshot.id, run_id=run_id)
            if run is None:
                raise LookupError("segmentation run not found for selected snapshot")
            return run
        run = service.latest(corpus_id, snapshot_id=snapshot.id)
        return run or service.build(snapshot.id)

    def _snapshot(self, corpus_id: str, snapshot_id: str | None) -> CorpusSnapshot:
        if snapshot_id is not None:
            snapshot = self.session.get(CorpusSnapshot, snapshot_id)
            if snapshot is None:
                raise LookupError("corpus snapshot not found")
            if snapshot.corpus_id != corpus_id:
                raise ValueError("selected snapshot does not belong to the corpus")
            return snapshot
        snapshot = self.session.scalar(
            select(CorpusSnapshot)
            .where(CorpusSnapshot.corpus_id == corpus_id)
            .order_by(CorpusSnapshot.created_at.desc(), CorpusSnapshot.id.desc())
        )
        if snapshot is None:
            raise LookupError("corpus snapshot not found")
        return snapshot

    def _dependency_run(
        self, snapshot_id: str, run_type: str, run_id: str | None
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

    def _latest_outcome_run(self, corpus_id: str, run_id: str | None) -> AnalysisRun:
        if run_id is not None:
            return self._outcome_run(corpus_id, run_id)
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
            raise LookupError("outcome run not found")
        return run

    def _outcome_run(self, corpus_id: str, run_id: str) -> AnalysisRun:
        run = self.session.get(AnalysisRun, run_id)
        if run is None:
            raise LookupError("outcome run not found")
        if run.run_type != RUN_TYPE:
            raise ValueError("analysis run must be an outcome-events run")
        snapshot = self.session.get(CorpusSnapshot, run.snapshot_id)
        if snapshot is None or snapshot.corpus_id != corpus_id:
            raise ValueError("outcome run does not belong to the corpus")
        if run.status != "completed":
            raise ValueError("outcome run is not completed")
        return run

    def _require_participant(self, corpus_id: str, participant_id: str) -> Participant:
        participant = self.session.get(Participant, participant_id)
        if participant is None:
            raise LookupError("participant not found")
        if participant.corpus_id != corpus_id:
            raise ValueError("participant does not belong to the outcome corpus")
        return participant

    @staticmethod
    def _validate_status(object_type: str, status: str) -> None:
        allowed = OUTCOME_VOCABULARY.get(object_type.upper())
        if allowed is None:
            raise ValueError("unsupported outcome object type")
        if status not in allowed:
            raise ValueError(
                f"unsupported {object_type.lower()} status; expected one of {', '.join(allowed)}"
            )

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

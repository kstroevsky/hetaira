from __future__ import annotations

import hashlib
import json
import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime
from itertools import combinations
from typing import Any

from sqlalchemy import insert, select
from sqlalchemy.orm import Session

from .analysis_resources import AnalysisResourceService
from .availability import (
    KNOWN,
    retrospective_fit_scope,
    revision_availability,
    snapshot_availability,
    utc,
)
from .measurement_uncertainty import probability_status, sampling_eligibility
from .models import (
    AnalysisRun,
    AnalysisTask,
    AnalyticalArtifact,
    Annotation,
    AnnotationReview,
    Conversation,
    Corpus,
    CorpusSnapshot,
    DerivationEdge,
    EpistemicObservation,
    Message,
    MessageRevision,
    Participant,
    PropositionMention,
    Span,
    StanceObservation,
    Utterance,
    new_id,
    now_utc,
)
from .ontology import (
    MeasurementAlternative,
    MeasurementReviewIdentity,
    MeasurementSourceIdentity,
    MeasurementUncertaintyInput,
)
from .semantic_identity import SemanticIdentityService
from .validity import provisional_validity_report, resolved_validity_report

ANALYSIS_VERSION = "stance-trajectories@0.4.0"
ARTIFACT_TYPE = "stance-trajectories"
RUN_TYPE = "stance-trajectories"
NO_CARRY_FORWARD = "NONE"
STANCE_CUE = re.compile(
    r"\b(согласен|согласна|согласны|не согласен|не согласна|возражаю|верно|точно|поддерживаю)\b",
    re.I,
)
QUOTED_TEXT = re.compile(r"[«“\"](?P<content>.*?)[»”\"]", re.S)
SCAN_BATCH = 1000
INSERT_BATCH = 1000


def _canonical_hash(value: Any) -> str:
    encoded = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    ).encode()
    return hashlib.sha256(encoded).hexdigest()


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


@dataclass(slots=True)
class _AnnotationView:
    id: str
    run_id: str
    object_type: str
    object_id: str
    kind: str
    value: dict[str, Any]
    evidence: list[dict[str, Any]]
    status: str
    raw_confidence: float | None
    calibrated_confidence: float | None
    alternatives: list[dict[str, Any]]
    provenance: dict[str, Any]
    created_at: datetime


@dataclass(slots=True)
class _ReviewView:
    id: str
    annotation_id: str
    decision: str
    reviewer: str
    reviewed_at: datetime
    created_at: datetime


class StanceTrajectoryService:
    """Build target-aware stance/epistemic trajectories without inventing latent state."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def create(
        self,
        corpus_id: str,
        *,
        snapshot_id: str | None = None,
        foundation_run_id: str | None = None,
        semantic_identity_run_id: str | None = None,
        time_support_seconds: int | None = None,
        carry_forward_policy: str = NO_CARRY_FORWARD,
    ) -> AnalyticalArtifact:
        if carry_forward_policy != NO_CARRY_FORWARD:
            raise ValueError("only observed-state trajectories without carry-forward are supported")
        if time_support_seconds is not None and time_support_seconds < 0:
            raise ValueError("time_support_seconds must be non-negative")
        corpus = self.session.get(Corpus, corpus_id)
        if corpus is None:
            raise LookupError("corpus not found")
        snapshot = self._snapshot(corpus_id, snapshot_id)
        source_availability = snapshot_availability(self.session, snapshot.id)
        identity_run = self._dependency_run(
            snapshot.id,
            "semantic-identity",
            semantic_identity_run_id,
        )
        if identity_run is None:
            raise ValueError("semantic identity run is required before stance trajectories")
        identity_foundation_id = identity_run.configuration.get("foundation_run_id")
        if not isinstance(identity_foundation_id, str):
            raise ValueError("semantic identity run has no pinned foundation run")
        if foundation_run_id is not None and foundation_run_id != identity_foundation_id:
            raise ValueError("foundation run must match the semantic identity dependency")
        foundation_run = self._dependency_run(
            snapshot.id,
            "deterministic-foundation",
            foundation_run_id or identity_foundation_id,
        )
        if foundation_run is None:
            raise ValueError("completed deterministic foundation run is required")

        identity_payload = SemanticIdentityService(self.session).payload(
            corpus_id,
            run_id=identity_run.id,
        )
        identity_map = {
            item["id"]: item.get("identity_reference")
            for item in identity_payload["proposition_mentions"]
        }
        identity_state_hash = _canonical_hash(identity_map)
        observation_state_hash = self._observation_state_hash(foundation_run.id)
        configuration = {
            "analysis_version": ANALYSIS_VERSION,
            "snapshot_manifest_hash": snapshot.manifest_hash,
            "foundation_run_id": foundation_run.id,
            "semantic_identity_run_id": identity_run.id,
            "semantic_identity_state_hash": identity_state_hash,
            "observation_state_hash": observation_state_hash,
            "state_specification": {
                "carry_forward_policy": NO_CARRY_FORWARD,
                "carry_forward_is_observed": False,
            },
            "agreement_time_support": {
                "policy": (
                    "MAX_OBSERVATION_GAP_SECONDS"
                    if time_support_seconds is not None
                    else "UNDECLARED"
                ),
                "max_gap_seconds": time_support_seconds,
            },
        }
        fingerprint = _canonical_hash({"snapshot_id": snapshot.id, **configuration})
        existing = self.session.scalar(
            select(AnalyticalArtifact).where(
                AnalyticalArtifact.corpus_id == corpus_id,
                AnalyticalArtifact.snapshot_id == snapshot.id,
                AnalyticalArtifact.artifact_type == ARTIFACT_TYPE,
                AnalyticalArtifact.fingerprint == fingerprint,
            )
        )
        if existing is not None:
            return existing

        resource_preflight = AnalysisResourceService(self.session).require_allowed(
            snapshot,
            RUN_TYPE,
        )
        computed_at = datetime.now(UTC)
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
            started_at=computed_at,
        )
        task = AnalysisTask(
            id=new_id(),
            run_id=run.id,
            task_key="target_aware_stance_trajectories",
            status="running",
            progress=0,
            idempotency_key=f"{RUN_TYPE}:{fingerprint}",
            checkpoint={},
        )
        self.session.add_all([run, task])
        self.session.flush()
        try:
            proposition_context = self._proposition_context(foundation_run.id)
            reviews = self._latest_annotation_reviews(foundation_run.id)
            stance_events = self._stance_events(
                foundation_run.id,
                identity_map,
                proposition_context,
                reviews,
            )
            epistemic_events = self._epistemic_events(
                foundation_run.id,
                identity_map,
                proposition_context,
                reviews,
            )
            trajectories = self._trajectories([*stance_events, *epistemic_events])
            agreement_graph = self._agreement_graph(stance_events, time_support_seconds)
            participants = self._participants(corpus_id)
            temporal_scope = self._temporal_scope(
                source_availability,
                identity_map,
                reviews,
                computed_at=computed_at,
            )
            run.configuration = {
                **run.configuration,
                "temporal_scope": temporal_scope,
            }
            unresolved = [
                event
                for event in stance_events
                if event["resolution_status"] != "RESOLVED"
                or event["review_state"] in {"ABSTAIN", "DISPUTED", "REJECTED"}
            ]
            payload = {
                "schema": "hetaira.stance-trajectories.v3",
                "analysis_version": ANALYSIS_VERSION,
                "corpus_id": corpus_id,
                "snapshot_id": snapshot.id,
                "dependencies": {
                    "foundation_run_id": foundation_run.id,
                    "semantic_identity_run_id": identity_run.id,
                    "semantic_identity_state_hash": identity_state_hash,
                    "observation_state_hash": observation_state_hash,
                },
                "temporal_scope": temporal_scope,
                "state_specification": configuration["state_specification"],
                "participants": participants,
                "stance_events": stance_events,
                "epistemic_events": epistemic_events,
                "trajectories": trajectories,
                "unresolved_observations": unresolved,
                "agreement_graph": agreement_graph,
                "guardrails": [
                    "absence of an observation is not neutral stance or belief change",
                    "no state is carried forward between observed endpoints",
                    "attributed epistemic views are not treated as the speaker's own position",
                    (
                        "agreement requires the same exact proposition/accepted cluster identity "
                        "and declared time support"
                    ),
                    (
                        "interaction, semantic similarity, support/attack, agreement, coalition, "
                        "and persuasion remain separate layers"
                    ),
                    (
                        "reviewed semantic identity and stance observations remain provisional "
                        "until their independent validation gates pass"
                    ),
                ],
            }
            encoded = json.dumps(
                payload,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            ).encode()
            reasons = [
                "stance_and_epistemic_measurements_are_not_independently_promoted",
                "identity_clusters_are_not_independently_validated",
                "coalition_and_persuasion_interpretation_is_gated",
            ]
            if time_support_seconds is None:
                reasons.append("agreement_time_support_policy_not_declared")
            validity = provisional_validity_report(
                run_id=run.id,
                execution_status="completed",
                sample_size=len(stance_events) + len(epistemic_events),
                uncertainty_available=False,
                unavailable_reasons=reasons,
            )
            artifact = AnalyticalArtifact(
                id=new_id(),
                corpus_id=corpus_id,
                snapshot_id=snapshot.id,
                run_id=run.id,
                artifact_type=ARTIFACT_TYPE,
                analysis_version=ANALYSIS_VERSION,
                fingerprint=fingerprint,
                content_hash=hashlib.sha256(encoded).hexdigest(),
                payload=payload,
                validity_report=validity,
            )
            self.session.add(artifact)
            self.session.flush()
            self._record_derivations(
                artifact,
                stance_events=stance_events,
                epistemic_events=epistemic_events,
            )
            task.status = "completed"
            task.progress = 1
            task.checkpoint = {"artifact_id": artifact.id, "content_hash": artifact.content_hash}
            run.status = "completed"
            run.progress = 1
            run.completed_at = datetime.now(UTC)
            self.session.commit()
            return artifact
        except Exception as error:
            self.session.rollback()
            failed_run = self.session.get(AnalysisRun, run.id)
            if failed_run is not None:
                failed_run.status = "failed"
                failed_run.error = str(error)
                self.session.commit()
            raise

    def payload(
        self,
        corpus_id: str,
        *,
        run_id: str | None = None,
    ) -> dict[str, Any]:
        corpus = self.session.get(Corpus, corpus_id)
        if corpus is None:
            raise LookupError("corpus not found")
        if run_id is not None:
            run = self.session.get(AnalysisRun, run_id)
            if run is None:
                raise LookupError("stance trajectory run not found")
            if run.run_type != RUN_TYPE:
                raise ValueError("analysis run must be stance-trajectories")
            snapshot = self._snapshot(corpus_id, run.snapshot_id)
            query = select(AnalyticalArtifact).where(
                AnalyticalArtifact.corpus_id == corpus_id,
                AnalyticalArtifact.snapshot_id == snapshot.id,
                AnalyticalArtifact.artifact_type == ARTIFACT_TYPE,
                AnalyticalArtifact.run_id == run_id,
            )
        else:
            snapshot = self._snapshot(corpus_id, None)
            query = select(AnalyticalArtifact).where(
                AnalyticalArtifact.corpus_id == corpus_id,
                AnalyticalArtifact.snapshot_id == snapshot.id,
                AnalyticalArtifact.artifact_type == ARTIFACT_TYPE,
            )
        artifact = self.session.scalar(
            query.order_by(AnalyticalArtifact.created_at.desc(), AnalyticalArtifact.id.desc())
        )
        if artifact is None:
            raise LookupError("stance trajectory artifact not found")
        run = self.session.get(AnalysisRun, artifact.run_id)
        if run is None:
            raise LookupError("stance trajectory run not found")
        return {
            "artifact_id": artifact.id,
            "content_hash": artifact.content_hash,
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
            "validity_report": resolved_validity_report(
                artifact.validity_report,
                run_id=run.id,
                execution_status=run.status,
            ),
            **artifact.payload,
        }

    def _stance_events(
        self,
        foundation_run_id: str,
        identity_map: dict[str, dict[str, Any] | None],
        proposition_context: dict[str, dict[str, Any]],
        reviews: dict[str, _ReviewView],
    ) -> list[dict[str, Any]]:
        observations = {
            row.annotation_id: row
            for row in _fetch_scalar_rows(
                self.session,
                select(
                    StanceObservation.annotation_id,
                    StanceObservation.holder_id,
                    StanceObservation.target_id,
                    StanceObservation.target_type,
                    StanceObservation.position,
                    StanceObservation.strength,
                    StanceObservation.certainty,
                    StanceObservation.target_weight,
                    StanceObservation.resolution_status,
                )
                .join(Annotation, Annotation.id == StanceObservation.annotation_id)
                .where(Annotation.run_id == foundation_run_id),
            )
        }
        annotations = [
            _AnnotationView(
                id=row.id,
                run_id=row.run_id,
                object_type=row.object_type,
                object_id=row.object_id,
                kind=row.kind,
                value=dict(row.value or {}),
                evidence=list(row.evidence or []),
                status=row.status,
                raw_confidence=row.raw_confidence,
                calibrated_confidence=row.calibrated_confidence,
                alternatives=list(row.alternatives or []),
                provenance=dict(row.provenance or {}),
                created_at=row.created_at,
            )
            for row in _fetch_scalar_rows(
                self.session,
                select(
                    Annotation.id,
                    Annotation.run_id,
                    Annotation.object_type,
                    Annotation.object_id,
                    Annotation.kind,
                    Annotation.value,
                    Annotation.evidence,
                    Annotation.status,
                    Annotation.raw_confidence,
                    Annotation.calibrated_confidence,
                    Annotation.alternatives,
                    Annotation.provenance,
                    Annotation.created_at,
                )
                .where(
                    Annotation.run_id == foundation_run_id,
                    Annotation.kind == "stance",
                )
                .order_by(Annotation.created_at, Annotation.id),
            )
        ]
        source_cache = self._annotation_source_cache(annotations, proposition_context)
        events: list[dict[str, Any]] = []
        for annotation in annotations:
            observation = observations.get(annotation.id)
            holder_id = (
                observation.holder_id
                if observation is not None
                else str(annotation.value.get("holder_id") or "")
            )
            if not holder_id:
                continue
            target_id = observation.target_id if observation is not None else None
            target_type = observation.target_type if observation is not None else None
            target = None
            if target_type == "proposition" and target_id:
                target = self._target_reference(target_id, identity_map, proposition_context)
            resolution_status = (
                observation.resolution_status
                if observation is not None
                else str(annotation.value.get("resolution_status") or "ABSTAIN")
            ).upper()
            source = self._annotation_source(annotation, proposition_context, source_cache)
            alternatives = self._target_alternatives(
                annotation,
                identity_map,
                proposition_context,
            )
            review = reviews.get(annotation.id)
            attribution = self._stance_attribution(annotation, source.get("text", ""))
            uncertainty = self._measurement_uncertainty(
                annotation,
                review=review,
                resolution_status=resolution_status,
                target=target,
                alternatives=alternatives,
                source_revision_id=source.get("revision_id"),
            )
            speaker_position_eligible, speaker_position_reason = (
                self._speaker_position_eligibility(
                    endpoint_state=uncertainty.endpoint_state,
                    attribution_reason=attribution.get("ineligibility_reason"),
                )
            )
            events.append(
                {
                    "id": f"stance:{annotation.id}",
                    "channel": "STANCE",
                    "annotation_id": annotation.id,
                    "holder_id": holder_id,
                    "occurred_at": source["occurred_at"],
                    "source_message_id": source.get("message_id"),
                    "source_revision_id": source.get("revision_id"),
                    "source_text": source.get("text"),
                    "availability": self._event_availability(
                        annotation,
                        source_revision_id=source.get("revision_id"),
                        review=review,
                        target=target,
                    ),
                    "position": (
                        observation.position
                        if observation is not None
                        else annotation.value.get("position")
                    ),
                    "strength": (
                        observation.strength
                        if observation is not None
                        else annotation.value.get("strength")
                    ),
                    "certainty": observation.certainty if observation is not None else None,
                    "target_weight": observation.target_weight if observation is not None else None,
                    "resolution_status": resolution_status,
                    "review_state": self._review_state(annotation, review),
                    "attribution": attribution,
                    "target": target,
                    "alternatives": alternatives,
                    "evidence": annotation.evidence,
                    "measurement_uncertainty": uncertainty.model_dump(mode="json"),
                    "probability_status": probability_status(uncertainty),
                    "sampling_eligibility": sampling_eligibility(uncertainty),
                    "speaker_position_eligible": speaker_position_eligible,
                    "speaker_position_ineligibility_reason": speaker_position_reason,
                }
            )
        events.sort(key=self._event_sort_key)
        return events

    def _epistemic_events(
        self,
        foundation_run_id: str,
        identity_map: dict[str, dict[str, Any] | None],
        proposition_context: dict[str, dict[str, Any]],
        reviews: dict[str, _ReviewView],
    ) -> list[dict[str, Any]]:
        rows = _fetch_scalar_rows(
            self.session,
            select(
                EpistemicObservation.annotation_id,
                EpistemicObservation.holder_id,
                EpistemicObservation.proposition_id,
                EpistemicObservation.polarity,
                EpistemicObservation.commitment,
                EpistemicObservation.certainty,
                EpistemicObservation.evidential_basis,
                EpistemicObservation.attributed_source_id,
                Annotation.id,
                Annotation.run_id,
                Annotation.object_type,
                Annotation.object_id,
                Annotation.kind,
                Annotation.value,
                Annotation.evidence,
                Annotation.status,
                Annotation.raw_confidence,
                Annotation.calibrated_confidence,
                Annotation.alternatives,
                Annotation.provenance,
                Annotation.created_at,
            )
            .join(Annotation, Annotation.id == EpistemicObservation.annotation_id)
            .where(Annotation.run_id == foundation_run_id)
            .order_by(Annotation.created_at, Annotation.id),
        )
        events: list[dict[str, Any]] = []
        for row in rows:
            observation = row
            annotation = _AnnotationView(
                id=row.id,
                run_id=row.run_id,
                object_type=row.object_type,
                object_id=row.object_id,
                kind=row.kind,
                value=dict(row.value or {}),
                evidence=list(row.evidence or []),
                status=row.status,
                raw_confidence=row.raw_confidence,
                calibrated_confidence=row.calibrated_confidence,
                alternatives=list(row.alternatives or []),
                provenance=dict(row.provenance or {}),
                created_at=row.created_at,
            )
            context = proposition_context.get(observation.proposition_id)
            if context is None:
                continue
            target = self._target_reference(
                observation.proposition_id,
                identity_map,
                proposition_context,
            )
            review = reviews.get(annotation.id)
            alternatives = self._target_alternatives(
                annotation,
                identity_map,
                proposition_context,
            )
            uncertainty = self._measurement_uncertainty(
                annotation,
                review=review,
                resolution_status="RESOLVED",
                target=target,
                alternatives=alternatives,
                source_revision_id=context["revision_id"],
            )
            attributed = observation.attributed_source_id is not None
            speaker_position_eligible, speaker_position_reason = (
                self._speaker_position_eligibility(
                    endpoint_state=uncertainty.endpoint_state,
                    attribution_reason=(
                        "attributed_view_not_speaker_position" if attributed else None
                    ),
                )
            )
            events.append(
                {
                    "id": f"epistemic:{annotation.id}",
                    "channel": "EPISTEMIC",
                    "annotation_id": annotation.id,
                    "holder_id": observation.holder_id,
                    "occurred_at": context["occurred_at"],
                    "source_message_id": context["message_id"],
                    "source_revision_id": context["revision_id"],
                    "availability": self._event_availability(
                        annotation,
                        source_revision_id=context["revision_id"],
                        review=review,
                        target=target,
                    ),
                    "polarity": observation.polarity,
                    "commitment": observation.commitment,
                    "certainty": observation.certainty,
                    "evidential_basis": observation.evidential_basis,
                    "attributed_source_id": observation.attributed_source_id,
                    "resolution_status": "RESOLVED",
                    "review_state": self._review_state(annotation, review),
                    "target": target,
                    "alternatives": alternatives,
                    "evidence": annotation.evidence,
                    "measurement_uncertainty": uncertainty.model_dump(mode="json"),
                    "probability_status": probability_status(uncertainty),
                    "sampling_eligibility": sampling_eligibility(uncertainty),
                    "speaker_position_eligible": speaker_position_eligible,
                    "speaker_position_ineligibility_reason": speaker_position_reason,
                }
            )
        events.sort(key=self._event_sort_key)
        return events

    def _trajectories(self, events: list[dict[str, Any]]) -> list[dict[str, Any]]:
        grouped: dict[tuple[str, str, str], list[dict[str, Any]]] = defaultdict(list)
        for event in events:
            target = event.get("target")
            if not target:
                continue
            grouped[(event["channel"], event["holder_id"], target["comparison_key"])].append(
                event
            )
        output: list[dict[str, Any]] = []
        for (channel, holder_id, comparison_key), rows in sorted(grouped.items()):
            rows.sort(key=self._event_sort_key)
            transitions = []
            for previous, current in zip(rows, rows[1:], strict=False):
                previous_time = datetime.fromisoformat(previous["occurred_at"])
                current_time = datetime.fromisoformat(current["occurred_at"])
                elapsed = max(0.0, (current_time - previous_time).total_seconds())
                previous_state = self._event_state(previous)
                current_state = self._event_state(current)
                transitions.append(
                    {
                        "from_event_id": previous["id"],
                        "to_event_id": current["id"],
                        "from_state": previous_state,
                        "to_state": current_state,
                        "from_uncertainty": self._transition_uncertainty(previous),
                        "to_uncertainty": self._transition_uncertainty(current),
                        "observed_endpoint_difference": previous_state != current_state,
                        "elapsed_seconds": elapsed,
                        "gap": {
                            "status": "UNOBSERVED_INTERVAL" if elapsed > 0 else "NO_ELAPSED_GAP",
                            "start_at": previous["occurred_at"],
                            "end_at": current["occurred_at"],
                            "carry_forward_applied": False,
                        },
                    }
                )
            output.append(
                {
                    "channel": channel,
                    "holder_id": holder_id,
                    "comparison_key": comparison_key,
                    "target": rows[0]["target"],
                    "observation_ids": [row["id"] for row in rows],
                    "observations": len(rows),
                    "transitions": transitions,
                    "carry_forward_policy": NO_CARRY_FORWARD,
                }
            )
        return output

    def _event_availability(
        self,
        annotation: _AnnotationView,
        *,
        source_revision_id: str | None,
        review: _ReviewView | None,
        target: dict[str, Any] | None,
    ) -> dict[str, Any]:
        if source_revision_id is None:
            return {
                "availability_status": "UNKNOWN",
                "available_at": None,
                "reason": "source_revision_availability_unknown",
                "computed_at": utc(annotation.created_at).isoformat(),
            }
        source = revision_availability(self.session, source_revision_id)
        known = source.status == KNOWN and source.evidence_available_at is not None
        dependency_times = [source.evidence_available_at] if source.evidence_available_at else []
        reasons: list[str] = []
        if not known:
            reasons.append("source_revision_availability_unknown")

        identity_available_at = None
        identity_reference = target.get("identity_reference") if target else None
        if identity_reference is not None:
            identity_availability = identity_reference.get("availability")
            if not isinstance(identity_availability, dict):
                known = False
                reasons.append("semantic_identity_availability_unknown")
            else:
                identity_available_at = self._optional_datetime(
                    identity_availability.get("available_at")
                )
                if (
                    identity_availability.get("availability_status") != KNOWN
                    or identity_available_at is None
                ):
                    known = False
                    reasons.append("semantic_identity_availability_unknown")
                else:
                    dependency_times.append(identity_available_at)

        reviewed_at = None
        if review is not None:
            reviewed_at = max(
                value
                for value in (utc(review.reviewed_at), utc(review.created_at))
                if value is not None
            )
            dependency_times.append(reviewed_at)

        available_at = max(dependency_times) if known and dependency_times else None
        return {
            "availability_status": KNOWN if available_at is not None else "UNKNOWN",
            "available_at": available_at.isoformat() if available_at else None,
            "event_at": source.event_at.isoformat(),
            "source_evidence_available_at": (
                source.evidence_available_at.isoformat() if source.evidence_available_at else None
            ),
            "semantic_identity_available_at": (
                identity_available_at.isoformat() if identity_available_at else None
            ),
            "reviewed_at": reviewed_at.isoformat() if reviewed_at else None,
            "computed_at": utc(annotation.created_at).isoformat(),
            "reason": ",".join(sorted(set(reasons))) if reasons else None,
        }

    @classmethod
    def _temporal_scope(
        cls,
        source_availability: Any,
        identity_map: dict[str, dict[str, Any] | None],
        reviews: dict[str, _ReviewView],
        *,
        computed_at: datetime,
    ) -> dict[str, Any]:
        scope = retrospective_fit_scope(
            source_availability,
            computed_at=computed_at,
            fit_applicable=False,
        )
        dependency_times: list[datetime] = []
        source_time = cls._optional_datetime(scope.get("max_input_available_at"))
        dependencies_known = scope.get("input_availability_status") == KNOWN
        if source_time is not None:
            dependency_times.append(source_time)

        identity_reference_count = 0
        for identity_reference in identity_map.values():
            if identity_reference is None:
                continue
            identity_reference_count += 1
            availability = identity_reference.get("availability")
            if not isinstance(availability, dict):
                dependencies_known = False
                continue
            available_at = cls._optional_datetime(availability.get("available_at"))
            if availability.get("availability_status") != KNOWN or available_at is None:
                dependencies_known = False
            else:
                dependency_times.append(available_at)

        for review in reviews.values():
            reviewed_at = max(
                value
                for value in (utc(review.reviewed_at), utc(review.created_at))
                if value is not None
            )
            dependency_times.append(reviewed_at)

        available_at = max(dependency_times) if dependencies_known and dependency_times else None
        return {
            **scope,
            "availability_status": KNOWN if available_at is not None else "UNKNOWN",
            "available_at": available_at.isoformat() if available_at else None,
            "max_dependency_available_at": available_at.isoformat() if available_at else None,
            "dependency_availability": {
                "semantic_identity_references": identity_reference_count,
                "annotation_reviews": len(reviews),
                "all_known": dependencies_known,
            },
            "predictive_eligible": False,
            "predictive_reason": "stance_history_materialized_from_full_snapshot_dependencies",
        }

    @staticmethod
    def _optional_datetime(value: Any) -> datetime | None:
        if value is None:
            return None
        if isinstance(value, datetime):
            return utc(value)
        return utc(datetime.fromisoformat(str(value)))

    def _agreement_graph(
        self,
        stance_events: list[dict[str, Any]],
        time_support_seconds: int | None,
    ) -> dict[str, Any]:
        target_observations = [
            event
            for event in stance_events
            if event["speaker_position_eligible"]
            and event.get("target") is not None
        ]
        grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for event in target_observations:
            grouped[event["target"]["comparison_key"]].append(event)
        candidates: list[dict[str, Any]] = []
        edges: list[dict[str, Any]] = []
        for comparison_key, rows in sorted(grouped.items()):
            # Full combinations keep comparison_candidates parity, including
            # OUTSIDE_OR_UNDECLARED_TIME_SUPPORT and unsigned pairs. A temporal
            # sweep may only accelerate the filtered edge subset.
            group_candidates: list[dict[str, Any]] = []
            for left, right in combinations(rows, 2):
                if left["holder_id"] == right["holder_id"]:
                    continue
                left_time = datetime.fromisoformat(left["occurred_at"])
                right_time = datetime.fromisoformat(right["occurred_at"])
                gap = abs((right_time - left_time).total_seconds())
                within_support = time_support_seconds is not None and gap <= time_support_seconds
                left_sign = self._stance_sign(left.get("position"))
                right_sign = self._stance_sign(right.get("position"))
                signed_positions = left_sign is not None and right_sign is not None
                candidate = {
                    "comparison_key": comparison_key,
                    "target": left["target"],
                    "left_event_id": left["id"],
                    "right_event_id": right["id"],
                    "left_holder_id": left["holder_id"],
                    "right_holder_id": right["holder_id"],
                    "left_position": left["position"],
                    "right_position": right["position"],
                    "gap_seconds": gap,
                    "time_support_status": (
                        "COMPARABLE" if within_support else "OUTSIDE_OR_UNDECLARED_TIME_SUPPORT"
                    ),
                    "position_support_status": (
                        "SIGNED_COMPARABLE"
                        if signed_positions
                        else "UNSIGNED_OBSERVED_POSITION"
                    ),
                }
                group_candidates.append(candidate)
            candidates.extend(group_candidates)
            if time_support_seconds is None:
                continue
            edge_keys = self._agreement_edge_keys(rows, time_support_seconds)
            for candidate in group_candidates:
                pair = (candidate["left_event_id"], candidate["right_event_id"])
                if pair not in edge_keys:
                    continue
                left_sign = self._stance_sign(candidate.get("left_position"))
                right_sign = self._stance_sign(candidate.get("right_position"))
                edges.append(
                    {
                        **candidate,
                        "layer": "STANCE_POSITION_ONLY",
                        "left_position": candidate["left_position"],
                        "right_position": candidate["right_position"],
                        "alignment": "ALIGNED" if left_sign == right_sign else "CONTRADICTORY",
                        "signed_alignment": 1 if left_sign == right_sign else -1,
                        "time_support_policy": {
                            "policy": "MAX_OBSERVATION_GAP_SECONDS",
                            "max_gap_seconds": time_support_seconds,
                        },
                    }
                )
        return {
            "status": "AVAILABLE" if time_support_seconds is not None else "UNAVAILABLE",
            "reason": (
                None if time_support_seconds is not None else "time_support_policy_not_declared"
            ),
            "layer": "STANCE_POSITION_ONLY",
            "time_support_policy": {
                "policy": (
                    "MAX_OBSERVATION_GAP_SECONDS"
                    if time_support_seconds is not None
                    else "UNDECLARED"
                ),
                "max_gap_seconds": time_support_seconds,
            },
            "comparison_candidates": candidates,
            "edges": edges,
            "missingness": {
                "unresolved_or_disputed_stance_observations": sum(
                    1
                    for event in stance_events
                    if not event["speaker_position_eligible"]
                ),
                "speaker_position_ineligible_observations": sum(
                    1
                    for event in stance_events
                    if not event["speaker_position_eligible"]
                ),
                "observed_target_position_observations": len(target_observations),
                "observed_unsigned_position_observations": sum(
                    1
                    for event in target_observations
                    if self._stance_sign(event.get("position")) is None
                ),
                "eligible_stance_observations": sum(
                    1
                    for event in target_observations
                    if self._stance_sign(event.get("position")) is not None
                ),
                "shared_target_candidate_pairs": len(candidates),
                "signed_shared_target_candidate_pairs": sum(
                    1
                    for candidate in candidates
                    if candidate["position_support_status"] == "SIGNED_COMPARABLE"
                ),
            },
            "interpretation": "descriptive_agreement_primitives_only",
            "coalition_status": "GATED",
            "persuasion_status": "GATED",
        }

    def _agreement_edge_keys(
        self,
        rows: list[dict[str, Any]],
        time_support_seconds: int,
    ) -> set[tuple[str, str]]:
        ordered = sorted(
            rows,
            key=lambda event: (datetime.fromisoformat(event["occurred_at"]), event["id"]),
        )
        times = [datetime.fromisoformat(event["occurred_at"]) for event in ordered]
        keys: set[tuple[str, str]] = set()
        right = 0
        for left_index, left in enumerate(ordered):
            if right < left_index + 1:
                right = left_index + 1
            while right < len(ordered):
                gap = (times[right] - times[left_index]).total_seconds()
                if gap > time_support_seconds:
                    break
                right += 1
            for candidate_index in range(left_index + 1, right):
                other = ordered[candidate_index]
                if left["holder_id"] == other["holder_id"]:
                    continue
                if (
                    self._stance_sign(left.get("position")) is None
                    or self._stance_sign(other.get("position")) is None
                ):
                    continue
                keys.add((left["id"], other["id"]))
                keys.add((other["id"], left["id"]))
        return keys

    def _target_reference(
        self,
        proposition_id: str,
        identity_map: dict[str, dict[str, Any] | None],
        proposition_context: dict[str, dict[str, Any]],
    ) -> dict[str, Any]:
        context = proposition_context.get(proposition_id, {})
        identity = identity_map.get(proposition_id)
        if identity is not None:
            comparison_key = (
                f"cluster:{identity['cluster_id']}:v{identity['cluster_version']}"
                if identity.get("cluster_id")
                else f"proposition:{proposition_id}"
            )
            comparison_basis = identity["identity_level"]
        else:
            comparison_key = f"proposition:{proposition_id}"
            comparison_basis = "EXACT_PROPOSITION_MENTION"
        return {
            "proposition_id": proposition_id,
            "text": context.get("text"),
            "comparison_key": comparison_key,
            "comparison_basis": comparison_basis,
            "identity_reference": identity,
        }

    def _target_alternatives(
        self,
        annotation: _AnnotationView,
        identity_map: dict[str, dict[str, Any] | None],
        proposition_context: dict[str, dict[str, Any]],
    ) -> list[dict[str, Any]]:
        output = []
        for item in annotation.alternatives:
            target_id = item.get("target_id")
            value = item.get("value")
            if target_id is None and isinstance(value, dict):
                target_id = value.get("target_id") or value.get("proposition_id")
            if not target_id:
                continue
            output.append(
                {
                    "target": self._target_reference(
                        str(target_id),
                        identity_map,
                        proposition_context,
                    ),
                    "weight": (
                        item.get("weight")
                        if "weight" in item
                        else item.get("raw_score")
                    ),
                    "calibrated_probability": item.get("calibrated_probability"),
                }
            )
        return output

    def _measurement_uncertainty(
        self,
        annotation: _AnnotationView,
        *,
        review: _ReviewView | None,
        resolution_status: str,
        target: dict[str, Any] | None,
        alternatives: list[dict[str, Any]],
        source_revision_id: str | None,
    ) -> MeasurementUncertaintyInput:
        review_state = self._review_state(annotation, review)
        if review_state == "REJECTED":
            validity_state = "REJECTED"
            endpoint_state = "UNAVAILABLE"
        elif review_state == "DISPUTED":
            validity_state = "DISPUTED"
            endpoint_state = "ABSTAIN" if resolution_status == "ABSTAIN" else "DISPUTED"
        elif review_state == "ABSTAIN" or resolution_status == "ABSTAIN":
            validity_state = "ABSTAIN"
            endpoint_state = "ABSTAIN"
        elif alternatives and target is None:
            validity_state = "PROVISIONAL"
            endpoint_state = "ALTERNATIVE_SET"
        else:
            validity_state = "REVIEWED" if review_state == "CONFIRMED" else "PROVISIONAL"
            endpoint_state = "RESOLVED" if target is not None else "UNAVAILABLE"
        probability = annotation.calibrated_confidence
        calibration_identity = annotation.provenance.get("calibration_identity")
        if probability is not None and not calibration_identity:
            probability = None
        source = MeasurementSourceIdentity(
            object_type="annotation",
            object_id=annotation.id,
            revision_id=source_revision_id,
            analysis_run_id=annotation.run_id,
        )
        alternative_models = [
            MeasurementAlternative(
                alternative_id=item["target"]["proposition_id"],
                value=item["target"],
                raw_score=(
                    float(item["weight"])
                    if isinstance(item.get("weight"), (int, float))
                    else None
                ),
                calibrated_probability=(
                    float(item["calibrated_probability"])
                    if isinstance(item.get("calibrated_probability"), (int, float))
                    and calibration_identity
                    else None
                ),
                mutual_exclusion_group=f"annotation-endpoint:{annotation.id}",
            )
            for item in alternatives
        ]
        dependencies = []
        if target is not None:
            dependencies.append(
                MeasurementSourceIdentity(
                    object_type="proposition_mention",
                    object_id=target["proposition_id"],
                )
            )
        dependencies.extend(
            MeasurementSourceIdentity(
                object_type="proposition_mention",
                object_id=item["target"]["proposition_id"],
            )
            for item in alternatives
        )
        review_identity = None
        if review is not None:
            review_identity = MeasurementReviewIdentity(
                review_type="annotation_review",
                review_id=review.id,
                decision=review.decision,
                reviewer=review.reviewer,
                reviewed_at=review.reviewed_at,
            )
        score_semantics = (
            "rule_evidence_not_probability"
            if annotation.provenance.get("model_provider") == "deterministic"
            else "human_confirmation_not_probability"
        )
        return MeasurementUncertaintyInput(
            source=source,
            review=review_identity,
            validity_state=validity_state,
            score_semantics=score_semantics,
            raw_score=annotation.raw_confidence,
            calibrated_probability=probability,
            calibration_identity=calibration_identity if probability is not None else None,
            alternatives=alternative_models,
            endpoint_state=endpoint_state,
            dependencies=dependencies,
            sampling_contract=None,
        )

    def _annotation_source_cache(
        self,
        annotations: list[_AnnotationView],
        proposition_context: dict[str, dict[str, Any]],
    ) -> dict[str, dict[str, Any]]:
        message_ids = {
            annotation.object_id
            for annotation in annotations
            if annotation.object_type == "message"
        }
        revision_ids = {
            str(item.get("revision_id"))
            for annotation in annotations
            if annotation.object_type == "message"
            for item in annotation.evidence
            if item.get("revision_id")
        }
        messages = {
            row.id: row
            for row in _fetch_scalar_rows(
                self.session,
                select(
                    Message.id,
                    Message.resolved_timestamp,
                    Message.conversation_id,
                )
                .join(Conversation, Conversation.id == Message.conversation_id)
                .where(Message.id.in_(message_ids or {""})),
            )
        } if message_ids else {}
        revisions = {
            row.id: row
            for row in _fetch_scalar_rows(
                self.session,
                select(
                    MessageRevision.id,
                    MessageRevision.message_id,
                    MessageRevision.text,
                ).where(MessageRevision.id.in_(revision_ids or {""})),
            )
        } if revision_ids else {}
        cache: dict[str, dict[str, Any]] = {"messages": messages, "revisions": revisions}
        cache["proposition_context"] = proposition_context
        return cache

    def _annotation_source(
        self,
        annotation: _AnnotationView,
        proposition_context: dict[str, dict[str, Any]],
        source_cache: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if annotation.object_type == "message":
            cache = source_cache or self._annotation_source_cache([annotation], proposition_context)
            message = cache["messages"].get(annotation.object_id)
            revision_id = next(
                (
                    item.get("revision_id")
                    for item in annotation.evidence
                    if item.get("revision_id")
                ),
                None,
            )
            revision = (
                cache["revisions"].get(str(revision_id))
                if revision_id is not None
                else None
            )
            if message is not None and revision is not None:
                if revision.message_id != message.id:
                    raise ValueError(
                        "stance annotation evidence revision does not match its message"
                    )
                evidence_span = next(
                    (
                        item
                        for item in annotation.evidence
                        if item.get("revision_id") == revision.id
                        and isinstance(item.get("start_codepoint"), int)
                        and isinstance(item.get("end_codepoint"), int)
                    ),
                    None,
                )
                source_text = revision.text
                if evidence_span is not None:
                    source_text = revision.text[
                        evidence_span["start_codepoint"] : evidence_span["end_codepoint"]
                    ]
                return {
                    "message_id": message.id,
                    "revision_id": revision.id,
                    "occurred_at": message.resolved_timestamp.isoformat(),
                    "text": source_text,
                }
        if annotation.object_type == "proposition":
            context = proposition_context.get(annotation.object_id)
            if context is not None:
                return context
        raise ValueError(f"cannot resolve source time for annotation {annotation.id}")

    def _proposition_context(self, foundation_run_id: str) -> dict[str, dict[str, Any]]:
        rows = _fetch_scalar_rows(
            self.session,
            select(
                PropositionMention.id,
                PropositionMention.normalized_text,
                Span.start_codepoint,
                Span.end_codepoint,
                MessageRevision.id.label("revision_id"),
                Message.id.label("message_id"),
                Message.resolved_timestamp,
            )
            .join(Annotation, Annotation.id == PropositionMention.annotation_id)
            .join(Span, Span.id == PropositionMention.span_id)
            .join(Utterance, Utterance.id == PropositionMention.utterance_id)
            .join(MessageRevision, MessageRevision.id == Utterance.revision_id)
            .join(Message, Message.id == MessageRevision.message_id)
            .join(Conversation, Conversation.id == Message.conversation_id)
            .where(Annotation.run_id == foundation_run_id),
        )
        return {
            row.id: {
                "proposition_id": row.id,
                "message_id": row.message_id,
                "revision_id": row.revision_id,
                "occurred_at": row.resolved_timestamp.isoformat(),
                "text": row.normalized_text,
                "start_codepoint": row.start_codepoint,
                "end_codepoint": row.end_codepoint,
            }
            for row in rows
        }

    def _latest_annotation_reviews(self, foundation_run_id: str) -> dict[str, _ReviewView]:
        rows = _fetch_scalar_rows(
            self.session,
            select(
                AnnotationReview.id,
                AnnotationReview.annotation_id,
                AnnotationReview.decision,
                AnnotationReview.reviewer,
                AnnotationReview.reviewed_at,
                AnnotationReview.created_at,
            )
            .join(Annotation, Annotation.id == AnnotationReview.annotation_id)
            .where(Annotation.run_id == foundation_run_id)
            .order_by(
                AnnotationReview.annotation_id,
                AnnotationReview.reviewed_at.desc(),
                AnnotationReview.id.desc(),
            ),
        )
        output: dict[str, _ReviewView] = {}
        for row in rows:
            output.setdefault(
                row.annotation_id,
                _ReviewView(
                    id=row.id,
                    annotation_id=row.annotation_id,
                    decision=row.decision,
                    reviewer=row.reviewer,
                    reviewed_at=row.reviewed_at,
                    created_at=row.created_at,
                ),
            )
        return output

    def _observation_state_hash(self, foundation_run_id: str) -> str:
        annotations = _fetch_scalar_rows(
            self.session,
            select(
                Annotation.id,
                Annotation.kind,
                Annotation.value,
                Annotation.evidence,
                Annotation.status,
                Annotation.raw_confidence,
                Annotation.calibrated_confidence,
                Annotation.alternatives,
            )
            .where(
                Annotation.run_id == foundation_run_id,
                Annotation.kind.in_(["stance", "epistemic_state"]),
            )
            .order_by(Annotation.id),
        )
        reviews = self._latest_annotation_reviews(foundation_run_id)
        annotation_payload = [
            {
                "id": item.id,
                "kind": item.kind,
                "value": item.value,
                "evidence": item.evidence,
                "status": item.status,
                "raw_confidence": item.raw_confidence,
                "calibrated_confidence": item.calibrated_confidence,
                "alternatives": item.alternatives,
                "review": (
                    {
                        "id": reviews[item.id].id,
                        "decision": reviews[item.id].decision,
                        "reviewer": reviews[item.id].reviewer,
                        "reviewed_at": reviews[item.id].reviewed_at.isoformat(),
                    }
                    if item.id in reviews
                    else None
                ),
            }
            for item in annotations
        ]
        stance_rows = _fetch_scalar_rows(
            self.session,
            select(
                StanceObservation.id,
                StanceObservation.annotation_id,
                StanceObservation.holder_id,
                StanceObservation.target_type,
                StanceObservation.target_id,
                StanceObservation.position,
                StanceObservation.strength,
                StanceObservation.certainty,
                StanceObservation.target_weight,
                StanceObservation.resolution_status,
            )
            .join(Annotation, Annotation.id == StanceObservation.annotation_id)
            .where(Annotation.run_id == foundation_run_id)
            .order_by(StanceObservation.id),
        )
        epistemic_rows = _fetch_scalar_rows(
            self.session,
            select(
                EpistemicObservation.id,
                EpistemicObservation.annotation_id,
                EpistemicObservation.holder_id,
                EpistemicObservation.proposition_id,
                EpistemicObservation.polarity,
                EpistemicObservation.commitment,
                EpistemicObservation.certainty,
                EpistemicObservation.evidential_basis,
                EpistemicObservation.attributed_source_id,
            )
            .join(Annotation, Annotation.id == EpistemicObservation.annotation_id)
            .where(Annotation.run_id == foundation_run_id)
            .order_by(EpistemicObservation.id),
        )
        payload = {
            "annotations": annotation_payload,
            "stance_observations": [
                {
                    "id": item.id,
                    "annotation_id": item.annotation_id,
                    "holder_id": item.holder_id,
                    "target_type": item.target_type,
                    "target_id": item.target_id,
                    "position": item.position,
                    "strength": item.strength,
                    "certainty": item.certainty,
                    "target_weight": item.target_weight,
                    "resolution_status": item.resolution_status,
                }
                for item in stance_rows
            ],
            "epistemic_observations": [
                {
                    "id": item.id,
                    "annotation_id": item.annotation_id,
                    "holder_id": item.holder_id,
                    "proposition_id": item.proposition_id,
                    "polarity": item.polarity,
                    "commitment": item.commitment,
                    "certainty": item.certainty,
                    "evidential_basis": item.evidential_basis,
                    "attributed_source_id": item.attributed_source_id,
                }
                for item in epistemic_rows
            ],
        }
        return _canonical_hash(payload)

    def _record_derivations(
        self,
        artifact: AnalyticalArtifact,
        *,
        stance_events: list[dict[str, Any]],
        epistemic_events: list[dict[str, Any]],
    ) -> None:
        seen: set[tuple[str, str, str]] = set()
        rows: list[dict[str, Any]] = []
        created_at = now_utc()
        for event in [*stance_events, *epistemic_events]:
            relation = (
                "USES_STANCE_OBSERVATION"
                if event["channel"] == "STANCE"
                else "USES_EPISTEMIC_OBSERVATION"
            )
            key = ("annotation", event["annotation_id"], relation)
            if key not in seen:
                seen.add(key)
                rows.append(
                    {
                        "id": new_id(),
                        "source_type": "annotation",
                        "source_id": event["annotation_id"],
                        "target_type": "analytical_artifact",
                        "target_id": artifact.id,
                        "relation": relation,
                        "run_id": artifact.run_id,
                        "created_at": created_at,
                    }
                )
            target = event.get("target")
            identity = target.get("identity_reference") if target else None
            if identity and identity.get("cluster_id"):
                key = ("proposition_cluster", identity["cluster_id"], "USES_IDENTITY_VERSION")
                if key in seen:
                    continue
                seen.add(key)
                rows.append(
                    {
                        "id": new_id(),
                        "source_type": "proposition_cluster",
                        "source_id": identity["cluster_id"],
                        "target_type": "analytical_artifact",
                        "target_id": artifact.id,
                        "relation": "USES_IDENTITY_VERSION",
                        "run_id": artifact.run_id,
                        "created_at": created_at,
                    }
                )
        if rows:
            _core_insert(self.session, DerivationEdge, rows)

    def _participants(self, corpus_id: str) -> list[dict[str, str]]:
        return [
            {"id": item.id, "display_name": item.display_name, "pseudonym": item.pseudonym}
            for item in _fetch_scalar_rows(
                self.session,
                select(Participant.id, Participant.display_name, Participant.pseudonym)
                .where(Participant.corpus_id == corpus_id)
                .order_by(Participant.display_name, Participant.id),
            )
        ]

    @staticmethod
    def _stance_attribution(annotation: _AnnotationView, source_text: str) -> dict[str, Any]:
        attributed_source_id = annotation.value.get("attributed_source_id")
        explicitly_quoted = annotation.value.get("quoted_view") is True
        cue_in_quotation = any(
            STANCE_CUE.search(match.group("content")) is not None
            for match in QUOTED_TEXT.finditer(source_text)
        )
        quoted_view = explicitly_quoted or cue_in_quotation
        if attributed_source_id:
            return {
                "attributed_source_id": attributed_source_id,
                "quoted_view": quoted_view,
                "speaker_position_eligible": False,
                "ineligibility_reason": "attributed_view_not_speaker_position",
            }
        if quoted_view:
            return {
                "attributed_source_id": None,
                "quoted_view": True,
                "speaker_position_eligible": False,
                "ineligibility_reason": "quoted_view_not_speaker_position",
            }
        return {
            "attributed_source_id": None,
            "quoted_view": False,
            "speaker_position_eligible": True,
            "ineligibility_reason": None,
        }

    def _snapshot(self, corpus_id: str, snapshot_id: str | None) -> CorpusSnapshot:
        if snapshot_id is not None:
            snapshot = self.session.get(CorpusSnapshot, snapshot_id)
            if snapshot is None:
                raise LookupError("corpus snapshot not found")
            if snapshot.corpus_id != corpus_id:
                raise ValueError("snapshot does not belong to the selected corpus")
            return snapshot
        snapshot = self.session.scalar(
            select(CorpusSnapshot)
            .where(CorpusSnapshot.corpus_id == corpus_id)
            .order_by(CorpusSnapshot.created_at.desc(), CorpusSnapshot.id.desc())
        )
        if snapshot is None:
            raise ValueError("corpus has no snapshot")
        return snapshot

    def _dependency_run(
        self,
        snapshot_id: str,
        run_type: str,
        requested_run_id: str | None,
    ) -> AnalysisRun | None:
        if requested_run_id is not None:
            run = self.session.get(AnalysisRun, requested_run_id)
            if run is None:
                raise LookupError("analysis run not found")
            if run.run_type != run_type:
                raise ValueError(f"analysis run must be {run_type}")
            if run.snapshot_id != snapshot_id:
                raise ValueError(f"{run_type} run does not belong to the selected snapshot")
            if run.status != "completed":
                raise ValueError(f"{run_type} run must be completed")
            return run
        return self.session.scalar(
            select(AnalysisRun)
            .where(
                AnalysisRun.snapshot_id == snapshot_id,
                AnalysisRun.run_type == run_type,
                AnalysisRun.status == "completed",
            )
            .order_by(
                AnalysisRun.completed_at.desc(),
                AnalysisRun.created_at.desc(),
                AnalysisRun.id,
            )
        )

    @staticmethod
    def _review_state(annotation: _AnnotationView, review: _ReviewView | None) -> str:
        if review is not None:
            return review.decision.upper()
        return annotation.status.upper()

    @staticmethod
    def _speaker_position_eligibility(
        *,
        endpoint_state: str,
        attribution_reason: str | None,
    ) -> tuple[bool, str | None]:
        if attribution_reason is not None:
            return False, attribution_reason
        if endpoint_state == "RESOLVED":
            return True, None
        reason_by_endpoint = {
            "ABSTAIN": "abstained_endpoint_not_position",
            "DISPUTED": "disputed_endpoint_not_position",
            "ALTERNATIVE_SET": "unresolved_alternative_set_not_position",
            "UNAVAILABLE": "unavailable_endpoint_not_position",
        }
        return False, reason_by_endpoint.get(endpoint_state, "unresolved_endpoint_not_position")

    @staticmethod
    def _stance_sign(position: Any) -> int | None:
        normalized = str(position or "").lower()
        if normalized in {"support", "agree", "accept", "positive"}:
            return 1
        if normalized in {"oppose", "disagree", "reject", "negative"}:
            return -1
        return None

    @staticmethod
    def _event_state(event: dict[str, Any]) -> dict[str, Any]:
        if event["channel"] == "STANCE":
            return {
                "position": event.get("position"),
                "strength": event.get("strength"),
                "certainty": event.get("certainty"),
                "review_state": event.get("review_state"),
            }
        return {
            "polarity": event.get("polarity"),
            "commitment": event.get("commitment"),
            "certainty": event.get("certainty"),
            "attributed_source_id": event.get("attributed_source_id"),
            "review_state": event.get("review_state"),
        }

    @staticmethod
    def _transition_uncertainty(event: dict[str, Any]) -> dict[str, Any]:
        uncertainty = event.get("measurement_uncertainty") or {}
        return {
            "validity_state": uncertainty.get("validity_state"),
            "endpoint_state": uncertainty.get("endpoint_state"),
            "score_semantics": uncertainty.get("score_semantics"),
            "calibrated_probability": uncertainty.get("calibrated_probability"),
        }

    @staticmethod
    def _event_sort_key(event: dict[str, Any]) -> tuple[str, str]:
        return (event["occurred_at"], event["id"])

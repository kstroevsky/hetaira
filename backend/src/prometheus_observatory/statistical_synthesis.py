from __future__ import annotations

import hashlib
import json
import math
import random
from collections import Counter, defaultdict
from datetime import UTC, datetime
from typing import Any

import numpy as np
from scipy.optimize import minimize
from sqlalchemy import select
from sqlalchemy.orm import Session, aliased

from .analysis_resources import AnalysisResourceService
from .availability import retrospective_fit_scope, snapshot_availability
from .models import (
    AnalysisRun,
    AnalysisTask,
    AnalyticalArtifact,
    Corpus,
    CorpusSnapshot,
    DependencyFingerprint,
    DerivationEdge,
    Message,
    MessageRevision,
    ResponseRelation,
    RiskSet,
    SnapshotMessageRevision,
    new_id,
)
from .opportunities import OpportunityService

ANALYSIS_VERSION = "statistical-synthesis@0.3.0"


class StatisticalSynthesisService:
    def __init__(self, session: Session) -> None:
        self.session = session

    def build(self, corpus_id: str) -> AnalyticalArtifact:
        corpus = self.session.get(Corpus, corpus_id)
        if corpus is None:
            raise LookupError("corpus not found")
        snapshot = self.session.scalar(
            select(CorpusSnapshot)
            .where(CorpusSnapshot.corpus_id == corpus_id)
            .order_by(CorpusSnapshot.created_at.desc(), CorpusSnapshot.id.desc())
        )
        if snapshot is None:
            raise LookupError("corpus snapshot not found")
        resource_preflight = AnalysisResourceService(self.session).require_allowed(
            snapshot, "statistical-synthesis"
        )
        source_availability = snapshot_availability(self.session, snapshot.id)
        opportunity_service = OpportunityService(self.session)
        opportunity_set = opportunity_service.build(snapshot.id)
        fingerprint = hashlib.sha256(
            (
                f"{snapshot.id}:{snapshot.manifest_hash}:{ANALYSIS_VERSION}:"
                f"{opportunity_set.content_hash}"
            ).encode()
        ).hexdigest()
        existing = self.session.scalar(
            select(AnalyticalArtifact).where(AnalyticalArtifact.fingerprint == fingerprint)
        )
        if existing:
            return existing
        run = AnalysisRun(
            id=new_id(),
            snapshot_id=snapshot.id,
            run_type="statistical-synthesis",
            status="running",
            progress=0,
            started_at=datetime.now(UTC),
            configuration={
                "analysis_version": ANALYSIS_VERSION,
                "fingerprint": fingerprint,
                "permutations": 200,
                "random_seed": 42,
                "opportunity_set_id": opportunity_set.id,
                "opportunity_set_hash": opportunity_set.content_hash,
                "opportunity_policy": opportunity_set.configuration,
                "resource_preflight": resource_preflight,
            },
        )
        task = AnalysisTask(
            id=new_id(),
            run_id=run.id,
            task_key="null_and_hierarchical_models",
            status="running",
            progress=0,
            idempotency_key=fingerprint,
            checkpoint={},
        )
        self.session.add_all([run, task])
        self.session.flush()
        self.session.add_all(
            [
                DependencyFingerprint(
                    id=new_id(),
                    task_id=task.id,
                    dependency_type="snapshot_manifest",
                    dependency_key=snapshot.id,
                    fingerprint=snapshot.manifest_hash,
                ),
                DependencyFingerprint(
                    id=new_id(),
                    task_id=task.id,
                    dependency_type="opportunity_set",
                    dependency_key=opportunity_set.id,
                    fingerprint=opportunity_set.content_hash,
                ),
            ]
        )
        messages = self._messages(snapshot.id)
        events = self._events(snapshot.id, messages)
        risk_sets = opportunity_service.risk_sets_by_message(opportunity_set.id)
        null_models = self._dyad_nulls(events, risk_sets, opportunity_set)
        task.progress = 0.5
        task.checkpoint = {"stage": "null_models", "reply_events": len(events)}
        hierarchical = self._hierarchical_reply_model(
            messages, events, risk_sets, opportunity_set
        )
        computed_at = datetime.now(UTC)
        aggregate_scope = retrospective_fit_scope(
            source_availability,
            computed_at=computed_at,
            fit_applicable=False,
        )
        fitted_scope = retrospective_fit_scope(
            source_availability,
            computed_at=computed_at,
        )
        null_models["temporal_scope"] = aggregate_scope
        hierarchical["temporal_scope"] = fitted_scope
        run.configuration = {
            **run.configuration,
            "temporal_scope": aggregate_scope,
            "snapshot_fit_temporal_scope": fitted_scope,
        }
        payload = {
            "schema": "hetaira.statistical-synthesis.v1",
            "analysis_version": ANALYSIS_VERSION,
            "corpus_id": corpus_id,
            "snapshot_id": snapshot.id,
            "opportunity_set_id": opportunity_set.id,
            "opportunity_set_hash": opportunity_set.content_hash,
            "temporal_scope": aggregate_scope,
            "snapshot_fit_temporal_scope": fitted_scope,
            "null_models": null_models,
            "hierarchical_reply_model": hierarchical,
            "epistemic_status": "associational_provisional",
            "guardrail": (
                "Permutation departures and hierarchical coefficients are conditional "
                "associations. "
                "They are not influence, persuasion, power, or causal effects."
            ),
            "generated_at": datetime.now(UTC).isoformat(),
        }
        encoded = json.dumps(
            payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode()
        artifact = AnalyticalArtifact(
            id=new_id(),
            corpus_id=corpus_id,
            snapshot_id=snapshot.id,
            run_id=run.id,
            artifact_type="statistical-synthesis",
            analysis_version=ANALYSIS_VERSION,
            fingerprint=fingerprint,
            content_hash=hashlib.sha256(encoded).hexdigest(),
            payload=payload,
        )
        self.session.add(artifact)
        self.session.flush()
        self.session.add_all(
            DerivationEdge(
                id=new_id(),
                source_type="message_revision",
                source_id=message["revision_id"],
                target_type="analytical_artifact",
                target_id=artifact.id,
                relation="USES_STATISTICAL_UNIT",
                run_id=run.id,
            )
            for message in messages.values()
        )
        self.session.add(
            DerivationEdge(
                id=new_id(),
                source_type="opportunity_set",
                source_id=opportunity_set.id,
                target_type="analytical_artifact",
                target_id=artifact.id,
                relation="USES_OPPORTUNITY_SET",
                run_id=run.id,
            )
        )
        task.status = "completed"
        task.progress = 1
        task.checkpoint = {"artifact_id": artifact.id, "content_hash": artifact.content_hash}
        run.status = "completed"
        run.progress = 1
        run.completed_at = datetime.now(UTC)
        self.session.commit()
        return artifact

    def latest(self, corpus_id: str) -> AnalyticalArtifact | None:
        return self.session.scalar(
            select(AnalyticalArtifact)
            .where(
                AnalyticalArtifact.corpus_id == corpus_id,
                AnalyticalArtifact.artifact_type == "statistical-synthesis",
            )
            .order_by(AnalyticalArtifact.created_at.desc())
        )

    def _messages(self, snapshot_id: str) -> dict[str, dict[str, Any]]:
        return {
            message.id: {
                "id": message.id,
                "conversation_id": message.conversation_id,
                "sender_id": message.sender_id,
                "sent_at": message.resolved_timestamp,
                "text": revision.text,
                "revision_id": revision.id,
            }
            for message, revision in self.session.execute(
                select(Message, MessageRevision)
                .join(SnapshotMessageRevision, SnapshotMessageRevision.message_id == Message.id)
                .join(MessageRevision, MessageRevision.id == SnapshotMessageRevision.revision_id)
                .where(SnapshotMessageRevision.snapshot_id == snapshot_id)
                .order_by(Message.resolved_timestamp, Message.id)
            )
        }

    def _events(
        self, snapshot_id: str, messages: dict[str, dict[str, Any]]
    ) -> list[dict[str, Any]]:
        left = aliased(SnapshotMessageRevision)
        right = aliased(SnapshotMessageRevision)
        return [
            {
                "relation_id": relation.id,
                "source": messages[relation.source_message_id],
                "target": messages[relation.target_message_id],
            }
            for relation in self.session.scalars(
                select(ResponseRelation)
                .join(left, left.message_id == ResponseRelation.source_message_id)
                .join(right, right.message_id == ResponseRelation.target_message_id)
                .where(
                    left.snapshot_id == snapshot_id,
                    right.snapshot_id == snapshot_id,
                    ResponseRelation.explicit.is_(True),
                    ResponseRelation.relation_type == "REPLIES_TO",
                )
            )
            if relation.source_message_id in messages
            and relation.target_message_id in messages
            and messages[relation.source_message_id]["sender_id"]
            and messages[relation.target_message_id]["sender_id"]
        ]

    @staticmethod
    def _dyad_nulls(
        events: list[dict[str, Any]],
        risk_sets: dict[str, RiskSet],
        opportunity_set,
    ) -> dict[str, Any]:
        opportunity = {
            "opportunity_set_id": opportunity_set.id,
            "opportunity_set_hash": opportunity_set.content_hash,
            "policy": opportunity_set.policy,
            "policy_version": opportunity_set.policy_version,
        }
        if not events:
            return {
                "status": "unavailable",
                "reason": "no_resolved_explicit_reply_events",
                "opportunity": opportunity,
            }

        items: list[dict[str, Any]] = []
        excluded = Counter()
        mismatch_risk_set_ids: list[str] = []
        for event in events:
            source, target = event["source"], event["target"]
            risk_set = risk_sets.get(source["id"])
            if risk_set is None:
                excluded["missing_shared_risk_set"] += 1
                continue
            if risk_set.observed_receiver_mismatch:
                mismatch_risk_set_ids.append(risk_set.id)
                excluded["observed_receiver_outside_proxy_risk_set"] += 1
                continue
            if risk_set.exclusion_reason is not None:
                excluded[risk_set.exclusion_reason.casefold()] += 1
                continue
            sender = source["sender_id"]
            receiver = target["sender_id"]
            if not sender or not receiver:
                excluded["unresolved_actor"] += 1
                continue
            eligible = tuple(risk_set.eligible_receiver_ids)
            if receiver not in eligible:
                excluded["observed_receiver_not_eligible"] += 1
                continue
            items.append(
                {
                    "conversation_id": source["conversation_id"],
                    "sender_id": sender,
                    "receiver_id": receiver,
                    "eligible_receiver_ids": eligible,
                }
            )

        if mismatch_risk_set_ids:
            return {
                "status": "unavailable",
                "reason": "observed_receiver_outside_proxy_risk_set",
                "unit": "explicit_reply_event",
                "excluded": dict(excluded),
                "mismatch_risk_set_ids": mismatch_risk_set_ids,
                "opportunity": opportunity,
            }
        if not items:
            return {
                "status": "unavailable",
                "reason": "no_eligible_explicit_reply_events",
                "unit": "explicit_reply_event",
                "excluded": dict(excluded),
                "opportunity": opportunity,
            }

        grouped_indices: dict[str, list[int]] = defaultdict(list)
        for index, item in enumerate(items):
            grouped_indices[item["conversation_id"]].append(index)

        rng = random.Random(42)
        worlds: list[list[tuple[str, str, str]]] = []
        rejected_proposals = 0
        proposal_cap_per_world = 5000
        for _ in range(200):
            accepted_world: list[tuple[str, str, str]] | None = None
            for _attempt in range(proposal_cap_per_world):
                world: list[tuple[str, str, str]] = []
                legal = True
                for conversation_id, indices in grouped_indices.items():
                    proposed_receivers = [items[index]["receiver_id"] for index in indices]
                    rng.shuffle(proposed_receivers)
                    for index, receiver_id in zip(indices, proposed_receivers, strict=True):
                        item = items[index]
                        if receiver_id not in item["eligible_receiver_ids"]:
                            legal = False
                            break
                        world.append((conversation_id, item["sender_id"], receiver_id))
                    if not legal:
                        break
                if legal:
                    accepted_world = world
                    break
                rejected_proposals += 1
            if accepted_world is None:
                return {
                    "status": "unavailable",
                    "reason": "opportunity_constrained_proposal_cap_exhausted",
                    "unit": "explicit_reply_event",
                    "accepted_worlds": len(worlds),
                    "requested_worlds": 200,
                    "proposal_cap_per_world": proposal_cap_per_world,
                    "rejected_proposals": rejected_proposals,
                    "excluded": dict(excluded),
                    "opportunity": opportunity,
                }
            worlds.append(accepted_world)

        observed_tuples = [
            (item["conversation_id"], item["sender_id"], item["receiver_id"])
            for item in items
        ]
        observed = Counter((source, target) for _conversation, source, target in observed_tuples)
        tests = []
        for (source, target), count in observed.most_common(50):
            null = [
                float(
                    sum(
                        world_source == source and world_target == target
                        for _conversation, world_source, world_target in world
                    )
                )
                for world in worlds
            ]
            mean = sum(null) / len(null)
            sd = float(np.std(null, ddof=1)) if len(null) > 1 else 0.0
            extreme = sum(value >= count for value in null)
            tests.append(
                {
                    "source_id": source,
                    "target_id": target,
                    "event_count": count,
                    "observed": float(count),
                    "null_mean": mean,
                    "null_sd": sd,
                    "z_score": (count - mean) / sd if sd else None,
                    "one_sided_p": (extreme + 1) / (len(null) + 1),
                    "permutations": len(null),
                    "random_seed": 42,
                }
            )
        distinct_worlds = len(
            {
                tuple(world)
                for world in worlds
            }
        )
        return {
            "status": "available",
            "null": "receiver_permutation_within_conversation_and_opportunity",
            "sampling": "whole_proposal_rejection",
            "preserves": [
                "sender_sequence",
                "receiver_event_counts_within_conversation",
                "conversation",
                "event_count",
                "event_time_eligible_receiver_sets",
            ],
            "unit": "explicit_reply_event",
            "accepted_worlds": len(worlds),
            "distinct_worlds": distinct_worlds,
            "rejected_proposals": rejected_proposals,
            "proposal_cap_per_world": proposal_cap_per_world,
            "excluded": dict(excluded),
            "opportunity": opportunity,
            "tests": tests,
        }

    @staticmethod
    def _hierarchical_reply_model(
        messages: dict[str, dict[str, Any]],
        events: list[dict[str, Any]],
        risk_sets: dict[str, RiskSet],
        opportunity_set,
    ) -> dict[str, Any]:
        received: set[str] = set()
        replies_outside_estimand = 0
        for event in events:
            target_id = event["target"]["id"]
            responder_id = event["source"]["sender_id"]
            target_risk_set = risk_sets.get(target_id)
            if (
                responder_id
                and target_risk_set
                and responder_id in target_risk_set.eligible_receiver_ids
            ):
                received.add(target_id)
            else:
                replies_outside_estimand += 1
        rows = [
            message
            for message in messages.values()
            if message["sender_id"]
            and message["text"]
            and (risk_set := risk_sets.get(message["id"])) is not None
            and risk_set.response_opportunity
        ]
        positives = sum(row["id"] in received for row in rows)
        participants = sorted({row["sender_id"] for row in rows})
        conversations = sorted({row["conversation_id"] for row in rows})
        opportunity = {
            "opportunity_set_id": opportunity_set.id,
            "opportunity_set_hash": opportunity_set.content_hash,
            "policy": opportunity_set.policy,
            "policy_version": opportunity_set.policy_version,
            "estimand": "reply_by_participant_observed_before_focal_message",
            "observed_replies_outside_estimand": replies_outside_estimand,
        }
        if len(rows) < 50 or positives < 5 or len(rows) - positives < 5 or len(participants) < 3:
            return {
                "status": "unavailable",
                "reason": "requires_50_messages_5_events_5_nonevents_3_participants",
                "sample_size": len(rows),
                "events": positives,
                "participants": len(participants),
                "conversations": len(conversations),
                "opportunity": opportunity,
            }
        participant_index = {value: index for index, value in enumerate(participants)}
        conversation_index = {value: index for index, value in enumerate(conversations)}
        fixed = np.asarray(
            [
                [
                    1,
                    math.log1p(len(row["text"])),
                    float("?" in row["text"]),
                    math.sin(2 * math.pi * row["sent_at"].hour / 24),
                    math.cos(2 * math.pi * row["sent_at"].hour / 24),
                ]
                for row in rows
            ],
            dtype=float,
        )
        fixed[:, 1] = (fixed[:, 1] - fixed[:, 1].mean()) / max(fixed[:, 1].std(), 1)
        y = np.asarray([row["id"] in received for row in rows], dtype=float)
        p_indices = np.asarray([participant_index[row["sender_id"]] for row in rows])
        c_indices = np.asarray([conversation_index[row["conversation_id"]] for row in rows])
        fixed_count = fixed.shape[1]
        participant_start = fixed_count
        conversation_start = participant_start + len(participants)

        def objective(parameters: np.ndarray) -> float:
            linear = (
                fixed @ parameters[:fixed_count]
                + parameters[participant_start:conversation_start][p_indices]
                + parameters[conversation_start:][c_indices]
            )
            likelihood = np.logaddexp(0, linear).sum() - float(y @ linear)
            prior = 0.5 * float((parameters[:fixed_count] / 5) @ (parameters[:fixed_count] / 5))
            prior += 0.5 * float(parameters[participant_start:] @ parameters[participant_start:])
            return float(likelihood + prior)

        parameter_count = fixed_count + len(participants) + len(conversations)
        fit = minimize(objective, np.zeros(parameter_count), method="L-BFGS-B")
        coefficients = fit.x[:fixed_count]
        names = ["intercept", "log_length_z", "question", "hour_sin", "hour_cos"]
        return {
            "status": "available" if fit.success else "nonconverged",
            "method": "hierarchical_logistic_map_gaussian_group_priors",
            "outcome": "message_receives_reply_from_previously_observed_participant",
            "unit": "message",
            "sample_size": len(rows),
            "events": positives,
            "fixed_effects": {
                name: {"log_odds": float(value), "odds_ratio": math.exp(float(value))}
                for name, value in zip(names, coefficients, strict=True)
            },
            "participant_random_intercepts": {
                participant: float(value)
                for participant, value in zip(
                    participants,
                    fit.x[participant_start:conversation_start],
                    strict=True,
                )
            },
            "conversation_random_intercepts": {
                conversation: float(value)
                for conversation, value in zip(
                    conversations, fit.x[conversation_start:], strict=True
                )
            },
            "controls": ["message_length", "question", "hour", "participant", "conversation"],
            "opportunity": opportunity,
            "uncertainty": {
                "method": "MAP_point_estimates",
                "intervals": "unavailable_without_full_hessian_or_posterior_sampling",
            },
            "causal_status": "associational",
        }

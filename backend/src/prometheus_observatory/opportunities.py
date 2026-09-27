from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, aliased

from .models import (
    Corpus,
    CorpusSnapshot,
    Message,
    OpportunitySet,
    ResponseRelation,
    RiskSet,
    SnapshotMessageRevision,
    new_id,
)
from .observation import ObservationCompletenessService

INTERPERSONAL_RECEIVER_ESTIMAND = "INTERPERSONAL_RECEIVER_OPPORTUNITY"
OBSERVED_PRIOR_POLICY = "OBSERVED_STRICT_PRIOR_PARTICIPATION"
OBSERVED_RECENT_POLICY = "OBSERVED_RECENT_ACTIVITY"
OPPORTUNITY_POLICY_VERSION = "opportunity-policy-v1"


@dataclass(frozen=True)
class OpportunityPolicy:
    estimand: str = INTERPERSONAL_RECEIVER_ESTIMAND
    recent_activity_seconds: int | None = None

    def validate(self) -> None:
        if self.estimand != INTERPERSONAL_RECEIVER_ESTIMAND:
            raise ValueError(f"unsupported opportunity estimand: {self.estimand}")
        if self.recent_activity_seconds is not None and self.recent_activity_seconds <= 0:
            raise ValueError("recent_activity_seconds must be positive")

    @property
    def policy(self) -> str:
        return OBSERVED_RECENT_POLICY if self.recent_activity_seconds else OBSERVED_PRIOR_POLICY

    def configuration(self) -> dict[str, Any]:
        return {
            "estimand": self.estimand,
            "policy": self.policy,
            "policy_version": OPPORTUNITY_POLICY_VERSION,
            "recent_activity_seconds": self.recent_activity_seconds,
            "self_receiver_policy": "EXCLUDE_FOR_INTERPERSONAL_ESTIMAND",
            "unresolved_actor_policy": "EXCLUDE_FROM_PERSON_LEVEL_OPPORTUNITY",
            "timestamp_tie_history_policy": "STRICTLY_EARLIER_TIMESTAMP_ONLY",
            "stable_processing_order": [
                "conversation_id",
                "resolved_timestamp",
                "message_id",
            ],
        }


@dataclass(frozen=True)
class _MessageEvent:
    id: str
    conversation_id: str
    sender_id: str | None
    event_at: datetime


@dataclass(frozen=True)
class _ObservedReceiver:
    relation_id: str | None
    target_message_id: str | None
    receiver_id: str | None
    ambiguous: bool = False


class OpportunityService:
    def __init__(self, session: Session) -> None:
        self.session = session

    def build_for_corpus(
        self,
        corpus_id: str,
        *,
        snapshot_id: str | None = None,
        policy: OpportunityPolicy | None = None,
    ) -> OpportunitySet:
        corpus = self.session.get(Corpus, corpus_id)
        if corpus is None:
            raise LookupError("corpus not found")
        snapshot = (
            self.session.get(CorpusSnapshot, snapshot_id)
            if snapshot_id
            else self.session.scalar(
                select(CorpusSnapshot)
                .where(CorpusSnapshot.corpus_id == corpus.id)
                .order_by(CorpusSnapshot.created_at.desc(), CorpusSnapshot.id.desc())
            )
        )
        if snapshot is None:
            raise LookupError("corpus snapshot not found")
        if snapshot.corpus_id != corpus.id:
            raise ValueError("selected snapshot does not belong to the corpus")
        return self.build(snapshot.id, policy=policy)

    def build(
        self, snapshot_id: str, *, policy: OpportunityPolicy | None = None
    ) -> OpportunitySet:
        selected_policy = policy or OpportunityPolicy()
        selected_policy.validate()
        snapshot = self.session.get(CorpusSnapshot, snapshot_id)
        if snapshot is None:
            raise LookupError("corpus snapshot not found")

        events = self._message_events(snapshot.id)
        if not events:
            raise ValueError("selected snapshot has no message events")
        observed_receivers = self._observed_receivers(snapshot.id)
        profile_ids, profile_hashes, profile_statuses = self._observation_profiles(
            snapshot, events
        )
        risk_records = self._risk_records(
            events,
            observed_receivers,
            selected_policy,
            profile_ids,
            profile_hashes,
            profile_statuses,
        )
        configuration = selected_policy.configuration()
        canonical_risk_records = [
            {
                **record,
                "uncertainty": {
                    key: value
                    for key, value in record["uncertainty"].items()
                    if key != "observation_profile_id"
                },
            }
            for record in risk_records
        ]
        canonical = {
            "snapshot_id": snapshot.id,
            "snapshot_manifest_hash": snapshot.manifest_hash,
            "configuration": configuration,
            "observation_profile_hashes": profile_hashes,
            "risk_sets": canonical_risk_records,
        }
        content_hash = self._hash(canonical)
        existing = self.session.scalar(
            select(OpportunitySet).where(OpportunitySet.content_hash == content_hash)
        )
        if existing is not None:
            return existing

        opportunity_set = OpportunitySet(
            id=new_id(),
            snapshot_id=snapshot.id,
            estimand=selected_policy.estimand,
            policy=selected_policy.policy,
            policy_version=OPPORTUNITY_POLICY_VERSION,
            configuration=configuration,
            observation_profile_ids=profile_ids,
            observation_profile_hashes=profile_hashes,
            risk_set_count=len(risk_records),
            resolved_sender_event_count=sum(
                record["sender_id"] is not None for record in risk_records
            ),
            response_opportunity_count=sum(
                record["response_opportunity"] for record in risk_records
            ),
            choice_informative_count=sum(
                record["choice_informative"] for record in risk_records
            ),
            observed_receiver_mismatch_count=sum(
                record["observed_receiver_mismatch"] for record in risk_records
            ),
            excluded_observed_event_count=sum(
                record["exclusion_reason"] is not None for record in risk_records
            ),
            status="completed",
            content_hash=content_hash,
        )
        self.session.add(opportunity_set)
        self.session.flush()
        self.session.add_all(
            RiskSet(
                id=new_id(),
                opportunity_set_id=opportunity_set.id,
                **record,
            )
            for record in risk_records
        )
        self.session.flush()
        return opportunity_set

    def payload(self, opportunity_set_id: str) -> dict[str, Any]:
        opportunity_set = self._opportunity_set(opportunity_set_id)
        return {
            "id": opportunity_set.id,
            "snapshot_id": opportunity_set.snapshot_id,
            "estimand": opportunity_set.estimand,
            "policy": opportunity_set.policy,
            "policy_version": opportunity_set.policy_version,
            "configuration": opportunity_set.configuration,
            "observation_profile_ids": opportunity_set.observation_profile_ids,
            "observation_profile_hashes": opportunity_set.observation_profile_hashes,
            "risk_set_count": opportunity_set.risk_set_count,
            "resolved_sender_event_count": opportunity_set.resolved_sender_event_count,
            "response_opportunity_count": opportunity_set.response_opportunity_count,
            "choice_informative_count": opportunity_set.choice_informative_count,
            "observed_receiver_mismatch_count": (
                opportunity_set.observed_receiver_mismatch_count
            ),
            "excluded_observed_event_count": opportunity_set.excluded_observed_event_count,
            "status": opportunity_set.status,
            "content_hash": opportunity_set.content_hash,
        }

    def risk_sets(self, opportunity_set_id: str) -> list[RiskSet]:
        self._opportunity_set(opportunity_set_id)
        return list(
            self.session.scalars(
                select(RiskSet)
                .where(RiskSet.opportunity_set_id == opportunity_set_id)
                .order_by(RiskSet.ordinal)
            )
        )

    def risk_sets_by_message(self, opportunity_set_id: str) -> dict[str, RiskSet]:
        return {item.event_message_id: item for item in self.risk_sets(opportunity_set_id)}

    def page_risk_sets(
        self,
        opportunity_set_id: str,
        *,
        after_ordinal: int | None = None,
        limit: int = 100,
    ) -> dict[str, Any]:
        if limit < 1 or limit > 1000:
            raise ValueError("limit must be between 1 and 1000")
        self._opportunity_set(opportunity_set_id)
        statement = select(RiskSet).where(RiskSet.opportunity_set_id == opportunity_set_id)
        if after_ordinal is not None:
            statement = statement.where(RiskSet.ordinal > after_ordinal)
        rows = list(self.session.scalars(statement.order_by(RiskSet.ordinal).limit(limit + 1)))
        has_more = len(rows) > limit
        rows = rows[:limit]
        return {
            "items": [self._risk_payload(row) for row in rows],
            "next_cursor": rows[-1].ordinal if has_more and rows else None,
        }

    def _message_events(self, snapshot_id: str) -> list[_MessageEvent]:
        return [
            _MessageEvent(
                id=message.id,
                conversation_id=message.conversation_id,
                sender_id=message.sender_id,
                event_at=self._aware(message.resolved_timestamp),
            )
            for message in self.session.scalars(
                select(Message)
                .join(
                    SnapshotMessageRevision,
                    SnapshotMessageRevision.message_id == Message.id,
                )
                .where(SnapshotMessageRevision.snapshot_id == snapshot_id)
                .order_by(Message.conversation_id, Message.resolved_timestamp, Message.id)
            )
        ]

    def _observed_receivers(self, snapshot_id: str) -> dict[str, _ObservedReceiver]:
        source_membership = aliased(SnapshotMessageRevision)
        target_membership = aliased(SnapshotMessageRevision)
        rows = list(
            self.session.execute(
                select(ResponseRelation, Message.sender_id)
                .join(
                    source_membership,
                    source_membership.message_id == ResponseRelation.source_message_id,
                )
                .join(
                    target_membership,
                    target_membership.message_id == ResponseRelation.target_message_id,
                )
                .join(Message, Message.id == ResponseRelation.target_message_id)
                .where(
                    source_membership.snapshot_id == snapshot_id,
                    target_membership.snapshot_id == snapshot_id,
                    ResponseRelation.explicit.is_(True),
                    ResponseRelation.relation_type == "REPLIES_TO",
                )
                .order_by(ResponseRelation.source_message_id, ResponseRelation.id)
            )
        )
        grouped: dict[str, list[tuple[ResponseRelation, str | None]]] = defaultdict(list)
        for relation, receiver_id in rows:
            grouped[relation.source_message_id].append((relation, receiver_id))
        output: dict[str, _ObservedReceiver] = {}
        for source_id, candidates in grouped.items():
            if len(candidates) != 1:
                output[source_id] = _ObservedReceiver(
                    relation_id=None,
                    target_message_id=None,
                    receiver_id=None,
                    ambiguous=True,
                )
                continue
            relation, receiver_id = candidates[0]
            output[source_id] = _ObservedReceiver(
                relation_id=relation.id,
                target_message_id=relation.target_message_id,
                receiver_id=receiver_id,
            )
        return output

    def _observation_profiles(
        self, snapshot: CorpusSnapshot, events: list[_MessageEvent]
    ) -> tuple[dict[str, str], dict[str, str], dict[str, str]]:
        conversation_ids = sorted({event.conversation_id for event in events})
        service = ObservationCompletenessService(self.session)
        profile_ids: dict[str, str] = {}
        profile_hashes: dict[str, str] = {}
        statuses: dict[str, str] = {}
        for conversation_id in conversation_ids:
            artifacts = service.build(snapshot.id, conversation_id)
            profile_ids[conversation_id] = artifacts.profile.id
            profile_hashes[conversation_id] = artifacts.profile.content_hash
            statuses[conversation_id] = artifacts.profile.join_leave_event_coverage.get(
                "status", "UNKNOWN"
            )
        return profile_ids, profile_hashes, statuses

    def _risk_records(
        self,
        events: list[_MessageEvent],
        observed_receivers: dict[str, _ObservedReceiver],
        policy: OpportunityPolicy,
        profile_ids: dict[str, str],
        profile_hashes: dict[str, str],
        membership_statuses: dict[str, str],
    ) -> list[dict[str, Any]]:
        records: list[dict[str, Any]] = []
        by_conversation: dict[str, list[_MessageEvent]] = defaultdict(list)
        for event in events:
            by_conversation[event.conversation_id].append(event)

        ordinal = 0
        for conversation_id in sorted(by_conversation):
            conversation_events = by_conversation[conversation_id]
            last_seen: dict[str, datetime] = {}
            index = 0
            while index < len(conversation_events):
                event_at = conversation_events[index].event_at
                tied: list[_MessageEvent] = []
                while (
                    index < len(conversation_events)
                    and conversation_events[index].event_at == event_at
                ):
                    tied.append(conversation_events[index])
                    index += 1
                for event in tied:
                    eligible = self._eligible_receivers(last_seen, event, policy)
                    observed = observed_receivers.get(event.id)
                    status, exclusion_reason, mismatch = self._event_status(
                        event, observed, eligible
                    )
                    uncertainty = {
                        "eligibility_is_proxy": True,
                        "known_membership_history_used": False,
                        "membership_event_coverage_status": membership_statuses[
                            conversation_id
                        ],
                        "observation_profile_id": profile_ids[conversation_id],
                        "observation_profile_hash": profile_hashes[conversation_id],
                        "timestamp_tie_history_policy": (
                            "equal_timestamp_events_are_not_prior_history"
                        ),
                    }
                    records.append(
                        {
                            "ordinal": ordinal,
                            "event_message_id": event.id,
                            "conversation_id": conversation_id,
                            "event_at": event.event_at,
                            "sender_id": event.sender_id,
                            "observed_relation_id": observed.relation_id if observed else None,
                            "observed_target_message_id": (
                                observed.target_message_id if observed else None
                            ),
                            "observed_receiver_id": observed.receiver_id if observed else None,
                            "eligible_receiver_ids": eligible,
                            "eligible_receiver_count": len(eligible),
                            "eligibility_basis": policy.policy,
                            "event_status": status,
                            "exclusion_reason": exclusion_reason,
                            "observed_receiver_mismatch": mismatch,
                            "response_opportunity": bool(event.sender_id and eligible),
                            "choice_informative": bool(event.sender_id and len(eligible) > 1),
                            "stable_order_key": {
                                "conversation_id": conversation_id,
                                "resolved_timestamp": event.event_at.isoformat(),
                                "message_id": event.id,
                            },
                            "uncertainty": uncertainty,
                        }
                    )
                    ordinal += 1
                # Equal-time events are deliberately applied only after every risk
                # set at this timestamp is frozen, so they cannot become prior history.
                for event in tied:
                    if event.sender_id is not None:
                        last_seen[event.sender_id] = event.event_at
        return records

    @staticmethod
    def _eligible_receivers(
        last_seen: dict[str, datetime], event: _MessageEvent, policy: OpportunityPolicy
    ) -> list[str]:
        cutoff = (
            event.event_at - timedelta(seconds=policy.recent_activity_seconds)
            if policy.recent_activity_seconds is not None
            else None
        )
        return sorted(
            participant_id
            for participant_id, seen_at in last_seen.items()
            if participant_id != event.sender_id and (cutoff is None or seen_at >= cutoff)
        )

    @staticmethod
    def _event_status(
        event: _MessageEvent,
        observed: _ObservedReceiver | None,
        eligible: list[str],
    ) -> tuple[str, str | None, bool]:
        if event.sender_id is None:
            return "UNRESOLVED_SENDER", "UNRESOLVED_SENDER", False
        if observed is None:
            return "NO_OBSERVED_RECEIVER", None, False
        if observed.ambiguous:
            return "AMBIGUOUS_OBSERVED_RECEIVER", "AMBIGUOUS_EXPLICIT_REPLY_RELATIONS", False
        if observed.receiver_id is None:
            return "UNRESOLVED_OBSERVED_RECEIVER", "UNRESOLVED_OBSERVED_RECEIVER", False
        if observed.receiver_id == event.sender_id:
            return (
                "SELF_REPLY_EXCLUDED",
                "SELF_REPLY_EXCLUDED_BY_INTERPERSONAL_ESTIMAND",
                False,
            )
        if observed.receiver_id not in eligible:
            return "OBSERVED_RECEIVER_OUTSIDE_RISK_SET", None, True
        return "OBSERVED_RECEIVER_ELIGIBLE", None, False

    def _opportunity_set(self, opportunity_set_id: str) -> OpportunitySet:
        opportunity_set = self.session.get(OpportunitySet, opportunity_set_id)
        if opportunity_set is None:
            raise LookupError("opportunity set not found")
        return opportunity_set

    @staticmethod
    def _risk_payload(row: RiskSet) -> dict[str, Any]:
        return {
            "id": row.id,
            "ordinal": row.ordinal,
            "event_message_id": row.event_message_id,
            "conversation_id": row.conversation_id,
            "event_at": row.event_at,
            "sender_id": row.sender_id,
            "observed_relation_id": row.observed_relation_id,
            "observed_target_message_id": row.observed_target_message_id,
            "observed_receiver_id": row.observed_receiver_id,
            "eligible_receiver_ids": row.eligible_receiver_ids,
            "eligible_receiver_count": row.eligible_receiver_count,
            "eligibility_basis": row.eligibility_basis,
            "event_status": row.event_status,
            "exclusion_reason": row.exclusion_reason,
            "observed_receiver_mismatch": row.observed_receiver_mismatch,
            "response_opportunity": row.response_opportunity,
            "choice_informative": row.choice_informative,
            "stable_order_key": row.stable_order_key,
            "uncertainty": row.uncertainty,
        }

    @staticmethod
    def _aware(value: datetime) -> datetime:
        return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)

    @staticmethod
    def _hash(payload: dict[str, Any]) -> str:
        def default(value: Any) -> Any:
            if isinstance(value, datetime):
                return OpportunityService._aware(value).isoformat()
            raise TypeError(f"unsupported canonical value: {type(value).__name__}")

        encoded = json.dumps(
            payload,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            default=default,
        ).encode()
        return hashlib.sha256(encoded).hexdigest()

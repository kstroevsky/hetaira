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
    ObservationWindow,
    OpportunitySet,
    ResponseRelation,
    RiskSet,
    SnapshotMessageRevision,
    SourceCompletenessProfile,
    new_id,
)
from .observation import ObservationCompletenessService

INTERPERSONAL_RECEIVER_ESTIMAND = "INTERPERSONAL_RECEIVER_OPPORTUNITY"
OBSERVED_PRIOR_POLICY = "OBSERVED_STRICT_PRIOR_PARTICIPATION"
OBSERVED_RECENT_POLICY = "OBSERVED_RECENT_ACTIVITY"
MEMBERSHIP_AWARE_POLICY = "MEMBERSHIP_AWARE_WITH_OBSERVED_HISTORY_FALLBACK"
MEMBERSHIP_AWARE_RECENT_POLICY = "MEMBERSHIP_AWARE_RECENT_ACTIVITY_SENSITIVITY"
TRUSTWORTHY_MEMBERSHIP_BASIS = "TRUSTWORTHY_MEMBERSHIP_HISTORY"
TRUSTWORTHY_MEMBERSHIP_RECENT_BASIS = (
    "TRUSTWORTHY_MEMBERSHIP_WITH_RECENT_ACTIVITY_SENSITIVITY"
)
OPPORTUNITY_POLICY_VERSION = "opportunity-policy-v2"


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
        return (
            MEMBERSHIP_AWARE_RECENT_POLICY
            if self.recent_activity_seconds
            else MEMBERSHIP_AWARE_POLICY
        )

    def configuration(self) -> dict[str, Any]:
        return {
            "estimand": self.estimand,
            "policy": self.policy,
            "policy_version": OPPORTUNITY_POLICY_VERSION,
            "recent_activity_seconds": self.recent_activity_seconds,
            "eligibility_priority": [
                TRUSTWORTHY_MEMBERSHIP_BASIS,
                OBSERVED_PRIOR_POLICY,
            ],
            "recent_activity_semantics": (
                "NAMED_SENSITIVITY_INTERSECTION"
                if self.recent_activity_seconds is not None
                else "DISABLED"
            ),
            "self_receiver_policy": "EXCLUDE_FOR_INTERPERSONAL_ESTIMAND",
            "unresolved_actor_policy": "EXCLUDE_FROM_PERSON_LEVEL_OPPORTUNITY",
            "timestamp_tie_history_policy": "STRICTLY_EARLIER_TIMESTAMP_ONLY",
            "membership_override_policy": "REQUIRE_TRUSTWORTHY_PRE_EVENT_EVIDENCE",
            "observed_receiver_mismatch_policy": "REPORT_AND_EXCLUDE_FROM_INFERENTIAL_FITS",
            "choice_information_policy": "PRESERVE_EMPTY_AND_SINGLE_CHOICE_AS_UNINFORMATIVE",
            "cross_conversation_history": "NONE",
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


@dataclass
class _MembershipCursor:
    coverage_start_at: datetime
    coverage_end_at: datetime
    basis: str
    active_external_ids: set[str]
    participant_ids: dict[str, str]
    events: list[tuple[datetime, int, str, str]]
    unresolved_member_reference_count: int
    index: int = 0

    def eligible_at(self, event_at: datetime) -> list[str] | None:
        if event_at < self.coverage_start_at or event_at > self.coverage_end_at:
            return None
        while self.index < len(self.events) and self.events[self.index][0] < event_at:
            _occurred_at, _source_order, external_id, action = self.events[self.index]
            if action == "JOIN":
                self.active_external_ids.add(external_id)
            else:
                self.active_external_ids.discard(external_id)
            self.index += 1
        return sorted(
            {
                participant_id
                for external_id in self.active_external_ids
                if (participant_id := self.participant_ids.get(external_id)) is not None
            }
        )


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
        profile_ids, profile_hashes, membership_coverage = self._observation_profiles(
            snapshot, events
        )
        risk_records = self._risk_records(
            events,
            observed_receivers,
            selected_policy,
            profile_ids,
            profile_hashes,
            membership_coverage,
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
            "observation_coverage": self.observation_coverage(opportunity_set.id),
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

    def observation_coverage(self, opportunity_set_id: str) -> dict[str, Any]:
        opportunity_set = self._opportunity_set(opportunity_set_id)
        profiles: dict[str, dict[str, Any]] = {}
        membership_unknown = 0
        reply_coverage_unknown = 0
        known_missing_reply_targets = 0
        unresolved_user_senders = 0
        censor_bases: set[str] = set()
        documented_cutoff_count = 0

        for conversation_id, profile_id in sorted(opportunity_set.observation_profile_ids.items()):
            profile = self.session.get(SourceCompletenessProfile, profile_id)
            if profile is None:
                raise LookupError("pinned observation profile not found")
            expected_hash = opportunity_set.observation_profile_hashes.get(conversation_id)
            if expected_hash is None or profile.content_hash != expected_hash:
                raise ValueError("pinned observation profile hash mismatch")
            if (
                profile.snapshot_id != opportunity_set.snapshot_id
                or profile.conversation_id != conversation_id
            ):
                raise ValueError("pinned observation profile scope mismatch")
            window = self.session.get(ObservationWindow, profile.observation_window_id)
            if window is None:
                raise LookupError("pinned observation window not found")
            if (
                window.snapshot_id != opportunity_set.snapshot_id
                or window.conversation_id != conversation_id
            ):
                raise ValueError("pinned observation window scope mismatch")

            membership_status = profile.join_leave_event_coverage.get("status", "UNKNOWN")
            reply_status = profile.missing_reply_targets.get("status", "UNKNOWN")
            unknown_sender_count = int(
                profile.unknown_senders.get("unresolved_user_sender_count", 0) or 0
            )
            missing_target_count = (
                int(profile.missing_reply_targets.get("missing_target_count", 0) or 0)
                if reply_status == "KNOWN"
                else None
            )
            membership_unknown += membership_status != "KNOWN"
            reply_coverage_unknown += reply_status != "KNOWN"
            known_missing_reply_targets += missing_target_count or 0
            unresolved_user_senders += unknown_sender_count
            censor_bases.add(window.censor_basis)
            documented_cutoff_count += window.export_cutoff_status == "KNOWN"

            profiles[conversation_id] = {
                "profile_id": profile.id,
                "profile_hash": profile.content_hash,
                "profile_version": profile.profile_version,
                "observation_window_id": window.id,
                "observation_window_hash": window.content_hash,
                "membership_event_coverage_status": membership_status,
                "membership_history_basis": profile.join_leave_event_coverage.get("basis"),
                "membership_coverage_start_at": profile.join_leave_event_coverage.get(
                    "coverage_start_at"
                ),
                "membership_coverage_end_at": profile.join_leave_event_coverage.get(
                    "coverage_end_at"
                ),
                "membership_covers_observation_window": profile.join_leave_event_coverage.get(
                    "covers_observation_window"
                ),
                "membership_unresolved_member_reference_count": (
                    profile.join_leave_event_coverage.get("unresolved_member_reference_count")
                ),
                "missing_reply_targets_status": reply_status,
                "known_missing_reply_target_count": missing_target_count,
                "unresolved_user_sender_count": unknown_sender_count,
                "timestamp_confidence_status": profile.timestamp_confidence.get(
                    "status", "UNKNOWN"
                ),
                "minimum_timestamp_confidence": profile.timestamp_confidence.get("minimum"),
                "export_cutoff_status": window.export_cutoff_status,
                "censor_at": window.censor_at,
                "censor_basis": window.censor_basis,
                "prior_history_status": window.prior_history_status,
            }

        return {
            "profiles": profiles,
            "denominator_effects": {
                "person_level_opportunity": {
                    "eligibility_policy": opportunity_set.policy,
                    "conversations_without_known_membership_coverage": membership_unknown,
                    "conversations_with_trustworthy_membership_coverage": (
                        len(profiles) - membership_unknown
                    ),
                    "effect": (
                        "trustworthy_event_time_membership_is_used_inside_its_declared_interval;_"
                        "otherwise_the_declared_observed_history_proxy_is_used"
                    ),
                },
                "explicit_reply_endpoints": {
                    "known_missing_reply_target_count": known_missing_reply_targets,
                    "conversations_without_known_reply_target_coverage": reply_coverage_unknown,
                    "effect": (
                        "missing_or_unknown_targets_cannot_be_treated_as_observed_reply_endpoints"
                    ),
                },
                "resolved_actor_population": {
                    "unresolved_user_sender_count": unresolved_user_senders,
                    "effect": "unresolved_senders_are_excluded_from_person_level_denominators",
                },
                "right_censoring": {
                    "censor_bases": sorted(censor_bases),
                    "conversations_with_trustworthy_export_cutoff": documented_cutoff_count,
                    "effect": "response_horizons_end_at_each_pinned_observation_boundary",
                },
            },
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
    ) -> tuple[dict[str, str], dict[str, str], dict[str, dict[str, Any]]]:
        conversation_ids = sorted({event.conversation_id for event in events})
        service = ObservationCompletenessService(self.session)
        profile_ids: dict[str, str] = {}
        profile_hashes: dict[str, str] = {}
        membership_coverage: dict[str, dict[str, Any]] = {}
        for conversation_id in conversation_ids:
            artifacts = service.build(snapshot.id, conversation_id)
            profile_ids[conversation_id] = artifacts.profile.id
            profile_hashes[conversation_id] = artifacts.profile.content_hash
            membership_coverage[conversation_id] = artifacts.profile.join_leave_event_coverage
        return profile_ids, profile_hashes, membership_coverage

    def _risk_records(
        self,
        events: list[_MessageEvent],
        observed_receivers: dict[str, _ObservedReceiver],
        policy: OpportunityPolicy,
        profile_ids: dict[str, str],
        profile_hashes: dict[str, str],
        membership_coverage: dict[str, dict[str, Any]],
    ) -> list[dict[str, Any]]:
        records: list[dict[str, Any]] = []
        by_conversation: dict[str, list[_MessageEvent]] = defaultdict(list)
        for event in events:
            by_conversation[event.conversation_id].append(event)

        ordinal = 0
        for conversation_id in sorted(by_conversation):
            conversation_events = by_conversation[conversation_id]
            coverage = membership_coverage[conversation_id]
            membership_cursor = self._membership_cursor(coverage)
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
                    membership_eligible = (
                        membership_cursor.eligible_at(event.event_at)
                        if membership_cursor is not None
                        else None
                    )
                    known_membership_used = membership_eligible is not None
                    if known_membership_used:
                        eligible = [
                            participant_id
                            for participant_id in membership_eligible
                            if participant_id != event.sender_id
                        ]
                        eligibility_basis = TRUSTWORTHY_MEMBERSHIP_BASIS
                        if policy.recent_activity_seconds is not None:
                            eligible = self._recent_activity_intersection(
                                eligible, last_seen, event, policy.recent_activity_seconds
                            )
                            eligibility_basis = TRUSTWORTHY_MEMBERSHIP_RECENT_BASIS
                    else:
                        eligible = self._observed_history_receivers(last_seen, event, policy)
                        eligibility_basis = (
                            OBSERVED_RECENT_POLICY
                            if policy.recent_activity_seconds is not None
                            else OBSERVED_PRIOR_POLICY
                        )
                    observed = observed_receivers.get(event.id)
                    status, exclusion_reason, mismatch = self._event_status(
                        event, observed, eligible
                    )
                    uncertainty = {
                        "eligibility_is_proxy": not known_membership_used,
                        "known_membership_history_used": known_membership_used,
                        "membership_event_coverage_status": coverage.get("status", "UNKNOWN"),
                        "membership_history_basis": coverage.get("basis"),
                        "membership_coverage_start_at": coverage.get("coverage_start_at"),
                        "membership_coverage_end_at": coverage.get("coverage_end_at"),
                        "membership_unresolved_member_reference_count": coverage.get(
                            "unresolved_member_reference_count"
                        ),
                        "membership_fallback_reason": (
                            None
                            if known_membership_used
                            else (
                                "NO_TRUSTWORTHY_MEMBERSHIP_HISTORY"
                                if coverage.get("status") != "KNOWN"
                                else "EVENT_OUTSIDE_TRUSTWORTHY_MEMBERSHIP_INTERVAL"
                            )
                        ),
                        "recent_activity_sensitivity_applied": (
                            policy.recent_activity_seconds is not None
                        ),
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
                            "eligibility_basis": eligibility_basis,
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
    def _observed_history_receivers(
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
    def _recent_activity_intersection(
        eligible: list[str],
        last_seen: dict[str, datetime],
        event: _MessageEvent,
        recent_activity_seconds: int,
    ) -> list[str]:
        cutoff = event.event_at - timedelta(seconds=recent_activity_seconds)
        return sorted(
            participant_id
            for participant_id in eligible
            if (seen_at := last_seen.get(participant_id)) is not None and seen_at >= cutoff
        )

    @classmethod
    def _membership_cursor(cls, coverage: dict[str, Any]) -> _MembershipCursor | None:
        if coverage.get("status") != "KNOWN":
            return None
        start = coverage.get("coverage_start_at")
        end = coverage.get("coverage_end_at")
        basis = coverage.get("basis")
        if not isinstance(start, str) or not isinstance(end, str) or not isinstance(basis, str):
            return None
        initial = coverage.get("initial_members")
        events = coverage.get("events")
        if not isinstance(initial, list) or not isinstance(events, list):
            return None
        participant_ids: dict[str, str] = {}
        active_external_ids: set[str] = set()
        for member in initial:
            if not isinstance(member, dict):
                return None
            external_id = member.get("participant_external_id")
            participant_id = member.get("participant_id")
            if not isinstance(external_id, str):
                return None
            active_external_ids.add(external_id)
            if isinstance(participant_id, str):
                participant_ids[external_id] = participant_id

        normalized_events: list[tuple[datetime, int, str, str]] = []
        for item in events:
            if not isinstance(item, dict):
                return None
            occurred_at = item.get("occurred_at")
            source_order = item.get("source_order")
            external_id = item.get("participant_external_id")
            participant_id = item.get("participant_id")
            action = item.get("action")
            if (
                not isinstance(occurred_at, str)
                or not isinstance(source_order, int)
                or not isinstance(external_id, str)
                or action not in {"JOIN", "LEAVE"}
            ):
                return None
            if isinstance(participant_id, str):
                participant_ids[external_id] = participant_id
            normalized_events.append(
                (cls._aware(datetime.fromisoformat(occurred_at)), source_order, external_id, action)
            )
        normalized_events.sort(key=lambda item: (item[0], item[1]))
        return _MembershipCursor(
            coverage_start_at=cls._aware(datetime.fromisoformat(start)),
            coverage_end_at=cls._aware(datetime.fromisoformat(end)),
            basis=basis,
            active_external_ids=active_external_ids,
            participant_ids=participant_ids,
            events=normalized_events,
            unresolved_member_reference_count=int(
                coverage.get("unresolved_member_reference_count", 0) or 0
            ),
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

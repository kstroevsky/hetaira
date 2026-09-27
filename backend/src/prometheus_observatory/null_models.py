from __future__ import annotations

import itertools
import math
import random
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from .models import OpportunitySet, RiskSet

RECEIVER_NULL_VERSION = "opportunity-receiver-label-permutation-v1"
RECEIVER_GOF_VERSION = "opportunity-uniform-receiver-choice-gof-v1"
FULL_CONVERSATION_BLOCK_POLICY = "full_conversation_observation_block-v1"


@dataclass(frozen=True)
class ReceiverNullEvent:
    event_id: str
    conversation_id: str
    event_at: datetime
    sender_id: str
    observed_receiver_id: str
    eligible_receiver_ids: tuple[str, ...]


@dataclass
class ReceiverNullSample:
    events: tuple[ReceiverNullEvent, ...]
    worlds: list[tuple[str, ...]]
    metadata: dict[str, Any]
    exact_worlds: list[tuple[str, ...]] | None = None


class NullModelEngine:
    """Opportunity-constrained receiver-label permutation null.

    The baseline block policy deliberately preserves the inherited behavior: one frozen block per
    conversation. Smaller time blocks require a separately versioned policy instead of silently
    introducing an arbitrary calendar/window threshold.
    """

    @classmethod
    def _eligible_receiver_events(
        cls,
        events: list[dict[str, Any]],
        risk_sets: dict[str, RiskSet],
        opportunity_set: OpportunitySet,
    ) -> tuple[
        tuple[ReceiverNullEvent, ...],
        dict[str, int],
        list[str],
        dict[str, Any],
    ]:
        opportunity = {
            "opportunity_set_id": opportunity_set.id,
            "opportunity_set_hash": opportunity_set.content_hash,
            "policy": opportunity_set.policy,
            "policy_version": opportunity_set.policy_version,
        }
        items: list[ReceiverNullEvent] = []
        excluded = Counter()
        mismatch_risk_set_ids: list[str] = []
        for event in events:
            source, target = event["source"], event["target"]
            risk_set = risk_sets.get(source["id"])
            if risk_set is None:
                excluded["missing_shared_risk_set"] += 1
                continue
            if risk_set.opportunity_set_id != opportunity_set.id:
                excluded["risk_set_from_different_opportunity_set"] += 1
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
            if sender == receiver:
                excluded["self_reply_excluded_by_interpersonal_estimand"] += 1
                continue
            eligible = tuple(sorted(risk_set.eligible_receiver_ids))
            if receiver not in eligible:
                excluded["observed_receiver_not_eligible"] += 1
                continue
            items.append(
                ReceiverNullEvent(
                    event_id=source["id"],
                    conversation_id=source["conversation_id"],
                    event_at=source["sent_at"],
                    sender_id=sender,
                    observed_receiver_id=receiver,
                    eligible_receiver_ids=eligible,
                )
            )
        ordered = tuple(
            sorted(
                items,
                key=lambda item: (
                    item.conversation_id,
                    item.event_at,
                    item.event_id,
                ),
            )
        )
        return ordered, dict(excluded), mismatch_risk_set_ids, opportunity

    @classmethod
    def receiver_event_population(
        cls,
        events: list[dict[str, Any]],
        risk_sets: dict[str, RiskSet],
        opportunity_set: OpportunitySet,
    ) -> dict[str, Any]:
        ordered, excluded, mismatch_risk_set_ids, opportunity = cls._eligible_receiver_events(
            events, risk_sets, opportunity_set
        )
        return {
            "event_population": "opportunity_eligible_explicit_reply_events",
            "source_event_population": "source_native_explicit_reply_events",
            "source_event_count": len(events),
            "event_ids": [event.event_id for event in ordered],
            "event_count": len(ordered),
            "selection_exclusions": excluded,
            "mismatch_risk_set_ids": mismatch_risk_set_ids,
            "opportunity": opportunity,
        }

    @classmethod
    def receiver_worlds(
        cls,
        events: list[dict[str, Any]],
        risk_sets: dict[str, RiskSet],
        opportunity_set: OpportunitySet,
        *,
        requested_draws: int,
        seed: int,
        proposal_cap: int = 100_000,
        exact_oracle_max_worlds: int = 10_000,
    ) -> ReceiverNullSample:
        if requested_draws < 1:
            raise ValueError("requested_draws must be positive")
        if proposal_cap < requested_draws:
            raise ValueError("proposal_cap must be at least requested_draws")

        ordered, excluded, mismatch_risk_set_ids, opportunity = cls._eligible_receiver_events(
            events, risk_sets, opportunity_set
        )

        base_metadata: dict[str, Any] = {
            "null": RECEIVER_NULL_VERSION,
            "sampling": "uniform_receiver_label_permutation_with_whole_proposal_rejection",
            "block_policy": FULL_CONVERSATION_BLOCK_POLICY,
            "requested_draws": requested_draws,
            "proposal_cap": proposal_cap,
            "random_seed": seed,
            "unit": "explicit_reply_event",
            "excluded": excluded,
            "opportunity": opportunity,
            "preserves": [
                "conversation",
                "source_event_times_and_order",
                "sender_sequence",
                "receiver_event_totals_within_declared_block",
                "event_time_eligible_receiver_sets",
            ],
            "interpretation": (
                "receiver labels are exchangeable only within the declared conversation block, "
                "conditional on every event-time eligibility set and preserved receiver totals"
            ),
        }
        if not events:
            return ReceiverNullSample(
                events=tuple(),
                worlds=[],
                metadata={
                    **base_metadata,
                    "status": "unavailable",
                    "reason": "no_resolved_explicit_reply_events",
                    "accepted_draws": 0,
                    "attempted_proposals": 0,
                    "distinct_worlds": 0,
                    "duplicate_draws": 0,
                },
            )
        if mismatch_risk_set_ids:
            return ReceiverNullSample(
                events=tuple(),
                worlds=[],
                metadata={
                    **base_metadata,
                    "status": "unavailable",
                    "reason": "observed_receiver_outside_proxy_risk_set",
                    "mismatch_risk_set_ids": mismatch_risk_set_ids,
                    "accepted_draws": 0,
                    "attempted_proposals": 0,
                    "distinct_worlds": 0,
                    "duplicate_draws": 0,
                },
            )
        if not ordered:
            return ReceiverNullSample(
                events=tuple(),
                worlds=[],
                metadata={
                    **base_metadata,
                    "status": "unavailable",
                    "reason": "no_eligible_explicit_reply_events",
                    "accepted_draws": 0,
                    "attempted_proposals": 0,
                    "distinct_worlds": 0,
                    "duplicate_draws": 0,
                },
            )
        block_indices: dict[str, list[int]] = defaultdict(list)
        for index, item in enumerate(ordered):
            block_indices[item.conversation_id].append(index)
        blocks = cls._block_metadata(ordered, block_indices)
        exact_worlds, exact_oracle = cls._exact_worlds(
            ordered,
            block_indices,
            max_worlds=exact_oracle_max_worlds,
        )
        if exact_worlds is not None and len(exact_worlds) <= 1:
            return ReceiverNullSample(
                events=ordered,
                worlds=[],
                exact_worlds=exact_worlds,
                metadata={
                    **base_metadata,
                    "status": "unavailable",
                    "reason": "no_meaningful_counterfactual_variability",
                    "blocks": blocks,
                    "exact_oracle": exact_oracle,
                    "accepted_draws": 0,
                    "attempted_proposals": 0,
                    "rejected_proposals": 0,
                    "distinct_worlds": len(exact_worlds),
                    "duplicate_draws": 0,
                    "degeneracy": "single_or_zero_legal_worlds",
                },
            )

        rng = random.Random(seed)
        worlds: list[tuple[str, ...]] = []
        attempted = 0
        rejected = 0
        while len(worlds) < requested_draws and attempted < proposal_cap:
            attempted += 1
            proposal = [item.observed_receiver_id for item in ordered]
            for block_id in sorted(block_indices):
                indices = block_indices[block_id]
                labels = [ordered[index].observed_receiver_id for index in indices]
                rng.shuffle(labels)
                for index, receiver_id in zip(indices, labels, strict=True):
                    proposal[index] = receiver_id
            world = tuple(proposal)
            if not cls._is_legal(ordered, world):
                rejected += 1
                continue
            worlds.append(world)

        distinct = len(set(worlds))
        common = {
            **base_metadata,
            "blocks": blocks,
            "exact_oracle": exact_oracle,
            "accepted_draws": len(worlds),
            "attempted_proposals": attempted,
            "rejected_proposals": rejected,
            "distinct_worlds": distinct,
            "duplicate_draws": len(worlds) - distinct,
            "acceptance_rate": len(worlds) / attempted if attempted else 0.0,
            "degeneracy": (
                "sampled_single_distinct_world" if worlds and distinct == 1 else "not_detected"
            ),
        }
        if len(worlds) < requested_draws:
            return ReceiverNullSample(
                events=ordered,
                worlds=worlds,
                exact_worlds=exact_worlds,
                metadata={
                    **common,
                    "status": "unavailable",
                    "reason": "required_valid_null_draws_not_obtained_before_proposal_cap",
                },
            )
        if distinct <= 1:
            return ReceiverNullSample(
                events=ordered,
                worlds=worlds,
                exact_worlds=exact_worlds,
                metadata={
                    **common,
                    "status": "unavailable",
                    "reason": "no_meaningful_counterfactual_variability",
                },
            )
        return ReceiverNullSample(
            events=ordered,
            worlds=worlds,
            exact_worlds=exact_worlds,
            metadata={**common, "status": "available"},
        )

    @classmethod
    def receiver_choice_worlds(
        cls,
        events: list[dict[str, Any]],
        risk_sets: dict[str, RiskSet],
        opportunity_set: OpportunitySet,
        *,
        requested_draws: int,
        seed: int,
    ) -> ReceiverNullSample:
        if requested_draws < 1:
            raise ValueError("requested_draws must be positive")
        ordered, excluded, mismatch_risk_set_ids, opportunity = cls._eligible_receiver_events(
            events, risk_sets, opportunity_set
        )
        base_metadata = {
            "null": RECEIVER_GOF_VERSION,
            "sampling": "independent_uniform_choice_from_event_time_eligible_receivers",
            "requested_draws": requested_draws,
            "random_seed": seed,
            "unit": "explicit_reply_event",
            "excluded": excluded,
            "opportunity": opportunity,
            "preserves": [
                "conversation",
                "source_event_times_and_order",
                "sender_sequence",
                "event_time_eligible_receiver_sets",
            ],
            "does_not_preserve": ["receiver_event_totals", "receiver_concentration"],
            "interpretation": (
                "receiver choice is simulated conditionally on each observed sender and event "
                "time; "
                "the null does not generate event times"
            ),
        }
        if not events:
            return ReceiverNullSample(
                events=tuple(),
                worlds=[],
                metadata={
                    **base_metadata,
                    "status": "unavailable",
                    "reason": "no_resolved_explicit_reply_events",
                    "accepted_draws": 0,
                    "distinct_worlds": 0,
                },
            )
        if mismatch_risk_set_ids:
            return ReceiverNullSample(
                events=tuple(),
                worlds=[],
                metadata={
                    **base_metadata,
                    "status": "unavailable",
                    "reason": "observed_receiver_outside_proxy_risk_set",
                    "mismatch_risk_set_ids": mismatch_risk_set_ids,
                    "accepted_draws": 0,
                    "distinct_worlds": 0,
                },
            )
        if not ordered:
            return ReceiverNullSample(
                events=tuple(),
                worlds=[],
                metadata={
                    **base_metadata,
                    "status": "unavailable",
                    "reason": "no_eligible_explicit_reply_events",
                    "accepted_draws": 0,
                    "distinct_worlds": 0,
                },
            )
        simulation_choices = [
            tuple(
                receiver
                for receiver in event.eligible_receiver_ids
                if receiver != event.sender_id
            )
            for event in ordered
        ]
        if any(not choices for choices in simulation_choices):
            return ReceiverNullSample(
                events=ordered,
                worlds=[],
                metadata={
                    **base_metadata,
                    "status": "unavailable",
                    "reason": "no_nonself_eligible_receiver_for_one_or_more_events",
                    "accepted_draws": 0,
                    "distinct_worlds": 0,
                },
            )
        world_space_size = math.prod(len(choices) for choices in simulation_choices)
        if world_space_size <= 1:
            return ReceiverNullSample(
                events=ordered,
                worlds=[],
                metadata={
                    **base_metadata,
                    "status": "unavailable",
                    "reason": "no_meaningful_counterfactual_variability",
                    "accepted_draws": 0,
                    "distinct_worlds": world_space_size,
                    "world_space_size": world_space_size,
                },
            )

        rng = random.Random(seed)
        worlds = [
            tuple(rng.choice(choices) for choices in simulation_choices)
            for _ in range(requested_draws)
        ]
        distinct = len(set(worlds))
        if distinct <= 1:
            return ReceiverNullSample(
                events=ordered,
                worlds=worlds,
                metadata={
                    **base_metadata,
                    "status": "unavailable",
                    "reason": "sampled_null_has_no_meaningful_counterfactual_variability",
                    "accepted_draws": len(worlds),
                    "distinct_worlds": distinct,
                    "duplicate_draws": len(worlds) - distinct,
                    "world_space_size": world_space_size,
                },
            )
        return ReceiverNullSample(
            events=ordered,
            worlds=worlds,
            metadata={
                **base_metadata,
                "status": "available",
                "accepted_draws": len(worlds),
                "distinct_worlds": distinct,
                "duplicate_draws": len(worlds) - distinct,
                "world_space_size": world_space_size,
            },
        )

    @staticmethod
    def world_edges(
        sample: ReceiverNullSample,
        world: tuple[str, ...],
    ) -> list[tuple[str, str, str]]:
        return [
            (event.conversation_id, event.sender_id, receiver_id)
            for event, receiver_id in zip(sample.events, world, strict=True)
        ]

    @classmethod
    def _exact_worlds(
        cls,
        events: tuple[ReceiverNullEvent, ...],
        block_indices: dict[str, list[int]],
        *,
        max_worlds: int,
    ) -> tuple[list[tuple[str, ...]] | None, dict[str, Any]]:
        proposed_world_count = 1
        permutations_by_block: list[tuple[list[int], list[tuple[str, ...]]]] = []
        for block_id in sorted(block_indices):
            indices = block_indices[block_id]
            labels = [events[index].observed_receiver_id for index in indices]
            counts = Counter(labels)
            distinct_permutations = math.factorial(len(labels))
            for count in counts.values():
                distinct_permutations //= math.factorial(count)
            proposed_world_count *= distinct_permutations
            if proposed_world_count > max_worlds:
                return None, {
                    "status": "unavailable",
                    "reason": "distinct_proposal_world_count_exceeds_exact_oracle_cap",
                    "proposal_world_count_lower_bound": proposed_world_count,
                    "max_worlds": max_worlds,
                }
            permutations_by_block.append((indices, cls._distinct_permutations(labels)))

        exact: list[tuple[str, ...]] = []
        for block_choices in itertools.product(
            *(permutations for _indices, permutations in permutations_by_block)
        ):
            proposal = [event.observed_receiver_id for event in events]
            for (indices, _permutations), labels in zip(
                permutations_by_block, block_choices, strict=True
            ):
                for index, receiver_id in zip(indices, labels, strict=True):
                    proposal[index] = receiver_id
            world = tuple(proposal)
            if cls._is_legal(events, world):
                exact.append(world)
        return exact, {
            "status": "available",
            "total_distinct_proposal_worlds": proposed_world_count,
            "valid_world_count": len(exact),
            "invalid_world_count": proposed_world_count - len(exact),
            "valid_world_probability": (
                len(exact) / proposed_world_count if proposed_world_count else 0.0
            ),
            "max_worlds": max_worlds,
        }

    @staticmethod
    def _distinct_permutations(labels: list[str]) -> list[tuple[str, ...]]:
        """Enumerate unique multiset permutations without expanding duplicate positions."""
        values = sorted(labels)
        permutations = [tuple(values)]
        while True:
            pivot = len(values) - 2
            while pivot >= 0 and values[pivot] >= values[pivot + 1]:
                pivot -= 1
            if pivot < 0:
                return permutations

            successor = len(values) - 1
            while values[successor] <= values[pivot]:
                successor -= 1
            values[pivot], values[successor] = values[successor], values[pivot]
            values[pivot + 1 :] = reversed(values[pivot + 1 :])
            permutations.append(tuple(values))

    @staticmethod
    def _is_legal(
        events: tuple[ReceiverNullEvent, ...], world: tuple[str, ...]
    ) -> bool:
        return all(
            receiver_id != event.sender_id and receiver_id in event.eligible_receiver_ids
            for event, receiver_id in zip(events, world, strict=True)
        )

    @staticmethod
    def _block_metadata(
        events: tuple[ReceiverNullEvent, ...], block_indices: dict[str, list[int]]
    ) -> list[dict[str, Any]]:
        output = []
        for block_id in sorted(block_indices):
            indices = block_indices[block_id]
            block_events = [events[index] for index in indices]
            output.append(
                {
                    "block_id": block_id,
                    "conversation_id": block_id,
                    "event_count": len(indices),
                    "start_at": min(event.event_at for event in block_events).isoformat(),
                    "end_at": max(event.event_at for event in block_events).isoformat(),
                    "receiver_event_totals": dict(
                        sorted(
                            Counter(
                                event.observed_receiver_id for event in block_events
                            ).items()
                        )
                    ),
                }
            )
        return output

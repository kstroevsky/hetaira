from collections import Counter
from datetime import UTC, datetime, timedelta

from prometheus_observatory.models import OpportunitySet, RiskSet
from prometheus_observatory.null_models import NullModelEngine
from prometheus_observatory.statistical_synthesis import StatisticalSynthesisService


def _opportunity() -> OpportunitySet:
    return OpportunitySet(
        id="opportunity",
        content_hash="frozen-hash",
        policy="OBSERVED_STRICT_PRIOR_PARTICIPATION",
        policy_version="opportunity-policy-v1",
    )


def _event(
    index: int,
    *,
    sender: str,
    receiver: str,
    conversation: str = "conversation",
) -> dict:
    at = datetime(2026, 1, 1, tzinfo=UTC) + timedelta(minutes=index)
    return {
        "source": {
            "id": f"source-{index}",
            "conversation_id": conversation,
            "sender_id": sender,
            "sent_at": at,
        },
        "target": {"sender_id": receiver},
    }


def _risk(index: int, eligible: list[str]) -> RiskSet:
    return RiskSet(
        id=f"risk-{index}",
        opportunity_set_id="opportunity",
        observed_receiver_mismatch=False,
        exclusion_reason=None,
        eligible_receiver_ids=eligible,
    )


def test_receiver_event_population_excludes_policy_mismatches_for_all_consumers() -> None:
    events = [
        _event(1, sender="S", receiver="A"),
        _event(2, sender="S", receiver="B"),
    ]
    risks = {
        "source-1": _risk(1, ["A", "B"]),
        "source-2": _risk(2, ["A"]),
    }
    risks["source-2"].observed_receiver_mismatch = True

    population = NullModelEngine.receiver_event_population(events, risks, _opportunity())

    assert population["event_ids"] == ["source-1"]
    assert population["event_count"] == 1
    assert population["source_event_count"] == 2
    assert population["selection_exclusions"] == {
        "observed_receiver_outside_proxy_risk_set": 1
    }
    assert population["mismatch_risk_set_ids"] == ["risk-2"]

    family = StatisticalSynthesisService._dyad_family(events, risks, _opportunity())
    assert family.population["event_ids"] == ["source-1"]
    assert family.population["selection_exclusions"] == population["selection_exclusions"]


def test_receiver_null_exact_oracle_and_rejection_sampler_share_legal_worlds() -> None:
    events = [
        _event(1, sender="S", receiver="A"),
        _event(2, sender="S", receiver="B"),
        _event(3, sender="S", receiver="C"),
    ]
    risks = {
        "source-1": _risk(1, ["A", "B"]),
        "source-2": _risk(2, ["A", "B"]),
        "source-3": _risk(3, ["C"]),
    }

    sample = NullModelEngine.receiver_worlds(
        events,
        risks,
        _opportunity(),
        requested_draws=1000,
        seed=17,
        proposal_cap=10_000,
    )

    assert sample.metadata["status"] == "available"
    assert sample.metadata["exact_oracle"] == {
        "status": "available",
        "total_distinct_proposal_worlds": 6,
        "valid_world_count": 2,
        "invalid_world_count": 4,
        "valid_world_probability": 2 / 6,
        "max_worlds": 10_000,
    }
    assert set(sample.exact_worlds or []) == {("A", "B", "C"), ("B", "A", "C")}
    assert set(sample.worlds) == set(sample.exact_worlds or [])
    frequencies = Counter(sample.worlds)
    assert 0.4 < frequencies[("A", "B", "C")] / len(sample.worlds) < 0.6
    assert sample.metadata["accepted_draws"] == 1000
    assert sample.metadata["attempted_proposals"] > 1000
    assert sample.metadata["rejected_proposals"] > 0
    assert sample.metadata["distinct_worlds"] == 2
    assert sample.metadata["duplicate_draws"] == 998

    opportunity = _opportunity()
    family = StatisticalSynthesisService._dyad_family(events, risks, opportunity)
    dyads = StatisticalSynthesisService._dyad_nulls(events, risks, opportunity, family)
    assert dyads["status"] == "available"
    assert dyads["tests"]
    assert all(item["null_sd"] == 0 for item in dyads["tests"])
    assert all(item["z_score"] is None for item in dyads["tests"])
    assert all(
        item["standardized_score_reason"] == "zero_null_variance"
        for item in dyads["tests"]
    )


def test_receiver_null_never_pools_receiver_labels_across_conversations() -> None:
    events = [
        _event(1, sender="S1", receiver="A", conversation="c1"),
        _event(2, sender="S1", receiver="B", conversation="c1"),
        _event(3, sender="S2", receiver="X", conversation="c2"),
        _event(4, sender="S2", receiver="Y", conversation="c2"),
    ]
    risks = {
        "source-1": _risk(1, ["A", "B"]),
        "source-2": _risk(2, ["A", "B"]),
        "source-3": _risk(3, ["X", "Y"]),
        "source-4": _risk(4, ["X", "Y"]),
    }

    sample = NullModelEngine.receiver_worlds(
        events,
        risks,
        _opportunity(),
        requested_draws=4000,
        seed=9,
    )

    assert sample.metadata["status"] == "available"
    assert sample.metadata["exact_oracle"]["valid_world_count"] == 4
    assert [block["receiver_event_totals"] for block in sample.metadata["blocks"]] == [
        {"A": 1, "B": 1},
        {"X": 1, "Y": 1},
    ]
    for world in sample.worlds:
        assert set(world[:2]) == {"A", "B"}
        assert set(world[2:]) == {"X", "Y"}
    frequencies = Counter(sample.worlds)
    assert set(frequencies) == set(sample.exact_worlds or [])
    assert all(0.22 < count / len(sample.worlds) < 0.28 for count in frequencies.values())


def test_receiver_null_refuses_immobile_risk_sets_instead_of_reporting_evidence() -> None:
    events = [
        _event(1, sender="S", receiver="A"),
        _event(2, sender="S", receiver="A"),
    ]
    risks = {
        "source-1": _risk(1, ["A"]),
        "source-2": _risk(2, ["A"]),
    }

    sample = NullModelEngine.receiver_worlds(
        events,
        risks,
        _opportunity(),
        requested_draws=200,
        seed=42,
    )

    assert sample.metadata["status"] == "unavailable"
    assert sample.metadata["reason"] == "no_meaningful_counterfactual_variability"
    assert sample.metadata["exact_oracle"]["valid_world_count"] == 1
    assert sample.metadata["accepted_draws"] == 0
    assert sample.metadata["degeneracy"] == "single_or_zero_legal_worlds"


def test_receiver_null_returns_unavailable_when_proposal_cap_cannot_supply_draws() -> None:
    events = [
        _event(1, sender="S", receiver="A"),
        _event(2, sender="S", receiver="B"),
        _event(3, sender="S", receiver="C"),
    ]
    risks = {
        "source-1": _risk(1, ["A", "B"]),
        "source-2": _risk(2, ["A", "B"]),
        "source-3": _risk(3, ["C"]),
    }

    sample = NullModelEngine.receiver_worlds(
        events,
        risks,
        _opportunity(),
        requested_draws=100,
        seed=17,
        proposal_cap=100,
    )

    assert sample.metadata["status"] == "unavailable"
    assert sample.metadata["reason"] == (
        "required_valid_null_draws_not_obtained_before_proposal_cap"
    )
    assert sample.metadata["attempted_proposals"] == 100
    assert sample.metadata["accepted_draws"] < 100
    assert sample.metadata["rejected_proposals"] > 0


def test_receiver_null_forbids_self_assignment_even_with_malformed_risk_sets() -> None:
    events = [
        _event(1, sender="S", receiver="A"),
        _event(2, sender="A", receiver="S"),
    ]
    risks = {
        "source-1": _risk(1, ["A", "S"]),
        "source-2": _risk(2, ["A", "S"]),
    }

    sample = NullModelEngine.receiver_worlds(
        events,
        risks,
        _opportunity(),
        requested_draws=100,
        seed=3,
    )

    assert sample.metadata["status"] == "unavailable"
    assert sample.metadata["reason"] == "no_meaningful_counterfactual_variability"
    assert sample.exact_worlds == [("A", "S")]
    assert sample.metadata["exact_oracle"]["invalid_world_count"] == 1


def test_exact_oracle_handles_many_duplicate_receiver_labels_without_factorial_expansion() -> None:
    events = [
        _event(index, sender="S", receiver="A")
        for index in range(1, 21)
    ]
    risks = {
        f"source-{index}": _risk(index, ["A"])
        for index in range(1, 21)
    }

    sample = NullModelEngine.receiver_worlds(
        events,
        risks,
        _opportunity(),
        requested_draws=10,
        seed=5,
    )

    assert sample.metadata["status"] == "unavailable"
    assert sample.metadata["exact_oracle"]["total_distinct_proposal_worlds"] == 1
    assert sample.exact_worlds == [("A",) * 20]

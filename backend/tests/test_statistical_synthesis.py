import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from prometheus_observatory.importers import ImportService
from prometheus_observatory.models import (
    AnalysisRun,
    Corpus,
    DependencyFingerprint,
    DerivationEdge,
    OpportunitySet,
    RiskSet,
)
from prometheus_observatory.object_store import ContentAddressedStore
from prometheus_observatory.populations import PopulationManifestService, PopulationMember
from prometheus_observatory.statistical_synthesis import StatisticalSynthesisService


def test_statistical_synthesis_runs_nulls_and_hierarchical_reply_model(
    db_session: Session, tmp_path: Path
) -> None:
    names = [("Анна", "anna"), ("Борис", "boris"), ("Вера", "vera"), ("Глеб", "gleb")]
    messages = []
    for index in range(60):
        name, sender_id = names[index % len(names)]
        item = {
            "id": index + 1,
            "type": "message",
            "date": f"2025-01-{index // 24 + 1:02d}T{index % 24:02d}:00:00+00:00",
            "from": name,
            "from_id": sender_id,
            "text": "Почему проверяем данные?"
            if index % 4 == 0
            else "Проверяем данные перед решением.",
        }
        if index % 2 == 1:
            item["reply_to_message_id"] = index
        messages.append(item)
    payload = {"id": "stats", "name": "Stats", "messages": messages}
    path = tmp_path / "stats.json"
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    corpus = Corpus(name="Stats", language="ru", privacy_policy="LOCAL_ONLY")
    db_session.add(corpus)
    db_session.commit()
    with path.open("rb") as source:
        stored = ContentAddressedStore(tmp_path / "objects").put_stream(source)
    ImportService(db_session).import_object(
        corpus, stored, path.name, "application/json", "telegram"
    )

    population_store = ContentAddressedStore(tmp_path / "population-objects")
    service = StatisticalSynthesisService(db_session, population_store=population_store)
    artifact = service.build(corpus.id)
    repeated = service.build(corpus.id)
    result = artifact.payload

    legacy_messages = service._messages(artifact.snapshot_id)
    expected_members = [
        PopulationMember(
            object_type="message_revision",
            object_id=message["id"],
            revision_id=message["revision_id"],
            conversation_id=message["conversation_id"],
        )
        for message in legacy_messages.values()
    ]
    population_id = result["population_manifest"]["id"]
    comparison = PopulationManifestService(
        db_session, population_store
    ).compare_membership(population_id, expected_members, page_size=7)
    assert comparison["matches"] is True
    population_edges = list(
        db_session.scalars(
            select(DerivationEdge).where(
                DerivationEdge.target_type == "analytical_artifact",
                DerivationEdge.target_id == artifact.id,
                DerivationEdge.relation == "USES_POPULATION_MANIFEST",
            )
        )
    )
    assert [(edge.source_type, edge.source_id) for edge in population_edges] == [
        ("population_manifest", population_id)
    ]
    assert db_session.scalar(
        select(DerivationEdge).where(
            DerivationEdge.target_id == artifact.id,
            DerivationEdge.relation == "USES_STATISTICAL_UNIT",
        )
    ) is None

    assert repeated.id == artifact.id
    assert artifact.validity_report is not None
    assert artifact.validity_report["scientific_validity"] == "provisional"
    assert result["temporal_scope"]["fit_availability_status"] == "NOT_APPLICABLE"
    assert result["snapshot_fit_temporal_scope"]["fit_availability_status"] == "KNOWN"
    assert result["temporal_scope"]["predictive_eligible"] is False
    nulls = result["null_models"]
    assert nulls["temporal_scope"] == result["temporal_scope"]
    assert nulls["status"] == "available"
    assert nulls["unit"] == "explicit_reply_event"
    assert nulls["null"] == "opportunity-receiver-label-permutation-v1"
    assert nulls["sampling"] == (
        "uniform_receiver_label_permutation_with_whole_proposal_rejection"
    )
    assert nulls["accepted_draws"] == 200
    assert nulls["accepted_worlds"] == 200
    assert nulls["attempted_proposals"] >= 200
    assert nulls["distinct_worlds"] <= nulls["accepted_draws"]
    assert nulls["duplicate_draws"] == nulls["accepted_draws"] - nulls["distinct_worlds"]
    assert nulls["block_policy"] == "full_conversation_observation_block-v1"
    assert nulls["blocks"]
    assert "event_time_eligible_receiver_sets" in nulls["preserves"]
    assert "source_event_times_and_order" in nulls["preserves"]
    assert "receiver_event_totals_within_declared_block" in nulls["preserves"]
    assert nulls["opportunity"]["opportunity_set_id"] == result["opportunity_set_id"]
    family = nulls["hypothesis_family"]
    planned_draws = family["monte_carlo"]["execution_draws"]
    assert planned_draws is not None
    assert nulls["accepted_draws"] == planned_draws
    assert nulls["family_size"] == len(family["test_universe"])
    assert nulls["family_size"] == len(nulls["tests"])
    assert "observed reply counts are not used" in family["selection_rule"]
    assert nulls["minimum_attainable_p"] <= family["monte_carlo"][
        "target_min_attainable_p"
    ]
    assert any(item["event_count"] == 0 for item in nulls["tests"])
    assert all(item["correction"] == "holm" for item in nulls["tests"])
    assert all("q_value" not in item for item in nulls["tests"])
    assert all(item["raw_p"] == item["one_sided_p"] for item in nulls["tests"])
    assert all(
        item["adjusted_p"] is None or item["adjusted_p"] >= item["raw_p"]
        for item in nulls["tests"]
    )
    assert nulls["tests"][0]["permutations"] == planned_draws
    assert nulls["tests"][0]["valid_null_draws"] == planned_draws
    if nulls["tests"][0]["null_sd"] == 0:
        assert nulls["tests"][0]["z_score"] is None
        assert nulls["tests"][0]["standardized_score_reason"] == "zero_null_variance"
    run = db_session.get(AnalysisRun, artifact.run_id)
    assert run is not None
    assert run.configuration["hypothesis_family"]["id"] == family["id"]
    model = result["regularized_group_effects_reply_model"]
    assert model["temporal_scope"] == result["snapshot_fit_temporal_scope"]
    assert model["status"] == "available"
    assert model["method"] == "regularized_group_effects_logistic_map"
    assert model["unit"] == "message"
    assert model["causal_status"] == "associational"
    assert model["outcome"] == (
        "message_receives_reply_from_previously_observed_participant"
    )
    assert model["opportunity"]["opportunity_set_id"] == result["opportunity_set_id"]
    assert set(model["fixed_effects"]) == {
        "intercept",
        "log_length_z",
        "question",
        "hour_sin",
        "hour_cos",
    }
    assert model["participant_group_offsets"]
    assert model["conversation_group_offsets"]
    assert model["group_effect_penalties"]["variance_components_estimated"] is False
    assert model["fit_eligibility"]["computational_guard"]["status"] == "passed"
    assert model["fit_eligibility"]["computational_guard"]["scientific_adequacy"] == (
        "not_established"
    )
    assert model["fit_eligibility"]["optimization"]["converged"] is True
    assert model["fit_eligibility"]["scientific_eligibility"] == {
        "status": "unavailable",
        "reason": "failed_variation_or_identifiability_checks",
        "blocking_checks": [
            {
                "category": "identifiability",
                "name": "fixed_effect_design_rank",
                "reason": "fixed_effect_design_rank_below_fixed_parameter_count",
            }
        ],
    }
    assert model["fit_eligibility"]["recovery_eligibility"]["status"] == "unavailable"
    assert model["uncertainty"]["intervals"].startswith("unavailable")
    opportunity_dependencies = list(
        db_session.scalars(
            select(DependencyFingerprint).where(
                DependencyFingerprint.dependency_type == "opportunity_set"
            )
        )
    )
    assert len(opportunity_dependencies) == 1
    assert opportunity_dependencies[0].dependency_key == result["opportunity_set_id"]
    assert opportunity_dependencies[0].fingerprint == result["opportunity_set_hash"]


def test_dyad_family_identity_does_not_depend_on_observed_receiver_labels() -> None:
    opportunity = OpportunitySet(
        id="opportunity",
        content_hash="frozen-hash",
        policy="OBSERVED_STRICT_PRIOR_PARTICIPATION",
        policy_version="opportunity-policy-v1",
    )
    started = datetime(2026, 1, 1, tzinfo=UTC)

    def event(index: int, receiver: str) -> dict:
        return {
            "source": {
                "id": f"source-{index}",
                "conversation_id": "conversation",
                "sender_id": "sender",
                "sent_at": started + timedelta(minutes=index),
            },
            "target": {"sender_id": receiver},
        }

    risk_sets = {
        f"source-{index}": RiskSet(
            id=f"risk-{index}",
            opportunity_set_id=opportunity.id,
            observed_receiver_mismatch=False,
            exclusion_reason=None,
            eligible_receiver_ids=["receiver-a", "receiver-b"],
        )
        for index in range(1, 4)
    }
    family_a = StatisticalSynthesisService._dyad_family(
        [event(1, "receiver-a"), event(2, "receiver-a"), event(3, "receiver-b")],
        risk_sets,
        opportunity,
    )
    family_b = StatisticalSynthesisService._dyad_family(
        [event(1, "receiver-b"), event(2, "receiver-b"), event(3, "receiver-a")],
        risk_sets,
        opportunity,
    )

    assert family_a.id == family_b.id
    assert [member.model_dump() for member in family_a.test_universe] == [
        member.model_dump() for member in family_b.test_universe
    ]
    assert {
        (member.metadata["source_id"], member.metadata["target_id"]): member.metadata[
            "opportunity_exposure"
        ]
        for member in family_a.test_universe
    } == {
        ("sender", "receiver-a"): 3,
        ("sender", "receiver-b"): 3,
    }

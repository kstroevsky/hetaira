import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy.orm import Session

from prometheus_observatory.importers import ImportService
from prometheus_observatory.models import Corpus
from prometheus_observatory.network_sequence import NetworkSequenceService
from prometheus_observatory.object_store import ContentAddressedStore

FIXTURE = Path(__file__).parent / "fixtures" / "telegram.json"


def test_excitation_moment_baseline_is_not_presented_as_fitted_hawkes_model() -> None:
    start = datetime(2026, 1, 1, tzinfo=UTC)
    participants = ["a", "b", "c"]
    messages = {
        f"message-{index}": {
            "id": f"message-{index}",
            "sender_id": participants[index % len(participants)],
            "text": "event",
            "sent_at": start + timedelta(hours=index),
        }
        for index in range(24)
    }

    result = NetworkSequenceService._excitation_moment_baseline(messages)

    assert result["status"] == "available"
    assert result["method"] == "exponential_excitation_moment_baseline"
    assert result["spectral_radius_interpretation"] == (
        "diagnostic_of_reported_moment_matrix_not_fitted_hawkes_stability"
    )
    assert result["fit_eligibility"]["parameter_count"]["count"] == 12
    assert result["fit_eligibility"]["optimization"]["status"] == "not_applicable"
    assert result["fit_eligibility"]["scientific_eligibility"] == {
        "status": "diagnostic_only",
        "reason": "LAB-01_recovery_contract_not_evaluated",
    }


def _monthly_communities(month: str, groups: list[tuple[int, list[str]]]) -> dict:
    return {
        "month": month,
        "status": "available",
        "communities": [
            {
                "community_id": community_id,
                "participants": [{"id": actor, "name": actor} for actor in actors],
            }
            for community_id, actors in groups
        ],
    }


def test_community_lineage_aligns_permuted_local_ids_and_preserves_full_overlap() -> None:
    result = NetworkSequenceService._community_lineage(
        [
            _monthly_communities("2026-01", [(0, ["a", "b"]), (1, ["c", "d"])]),
            _monthly_communities("2026-02", [(0, ["c", "d"]), (1, ["a", "b"])]),
        ]
    )

    transition = result["transitions"][0]
    previous = {
        item["community_id"]: item["lineage_id"]
        for item in transition["previous_communities"]
    }
    current = {
        item["community_id"]: item["lineage_id"]
        for item in transition["current_communities"]
    }
    assert transition["overlap_matrix"] == [[0, 2], [2, 0]]
    assert current[1] == previous[0]
    assert current[0] == previous[1]
    assert transition["diagnostics"]["variation_of_information"] == 0.0


def test_community_lineage_keeps_split_merge_events_and_member_changes() -> None:
    result = NetworkSequenceService._community_lineage(
        [
            _monthly_communities("2026-01", [(0, ["a", "b", "c"]), (1, ["d", "e"])]),
            _monthly_communities("2026-02", [(0, ["a", "b", "d"]), (1, ["c", "e"])]),
        ]
    )

    event_types = [item["type"] for item in result["events"]]
    persists = [item for item in result["events"] if item["type"] == "persist"]
    assert "split" in event_types
    assert "merge" in event_types
    assert any(item["member_gains"] or item["member_losses"] for item in persists)
    assert result["transitions"][0]["overlap_matrix"] == [[2, 1], [1, 1]]


def test_community_lineage_ties_zero_overlap_and_calendar_gaps_do_not_force_identity() -> None:
    tied = NetworkSequenceService._community_lineage(
        [
            _monthly_communities("2026-01", [(0, ["a", "b"])]),
            _monthly_communities("2026-02", [(0, ["a"]), (1, ["b"])]),
        ]
    )
    previous_lineage = tied["transitions"][0]["previous_communities"][0]["lineage_id"]
    assert all(
        item["lineage_id"] != previous_lineage
        for item in tied["transitions"][0]["current_communities"]
    )
    assert any(item["type"] == "ambiguous_lineage" for item in tied["events"])

    zero = NetworkSequenceService._community_lineage(
        [
            _monthly_communities("2026-01", [(0, ["a", "b"])]),
            _monthly_communities("2026-02", [(0, ["c", "d"])]),
        ]
    )
    assert [item["type"] for item in zero["events"]].count("disappearance") == 1
    assert zero["transitions"][0]["current_communities"][0]["lineage_resolution"] == (
        "new_zero_overlap"
    )

    gap = NetworkSequenceService._community_lineage(
        [
            _monthly_communities("2026-01", [(0, ["a", "b"])]),
            _monthly_communities("2026-03", [(0, ["a", "b"])]),
        ]
    )
    assert gap["transitions"][0]["status"] == "unavailable"
    assert gap["transitions"][0]["reason"] == "calendar_gap_between_observed_months"


def test_network_sequence_artifact_keeps_layers_nulls_and_associational_guards(
    db_session: Session, tmp_path: Path
) -> None:
    corpus = Corpus(name="Networks", language="ru", privacy_policy="LOCAL_ONLY")
    db_session.add(corpus)
    db_session.commit()
    with FIXTURE.open("rb") as source:
        stored = ContentAddressedStore(tmp_path / "objects").put_stream(source)
    ImportService(db_session).import_object(
        corpus, stored, FIXTURE.name, "application/json", "telegram"
    )

    service = NetworkSequenceService(db_session)
    artifact = service.build(corpus.id)
    repeated = service.build(corpus.id)
    result = artifact.payload

    assert repeated.id == artifact.id
    assert artifact.validity_report is not None
    assert artifact.validity_report["scientific_validity"] == "provisional"
    assert result["multilayer_communities"]["layers"]["interaction"]["status"] == "available"
    assert result["multilayer_communities"]["knowledge_flow"]["status"] == "unavailable"
    assert result["multilayer_communities"]["stance"]["availability_status"] == "UNAVAILABLE"
    assert result["multilayer_communities"]["relationship_states"]["status"] == "unavailable"
    assert result["temporal_scope"]["mode"] == "RETROSPECTIVE_SNAPSHOT"
    assert result["temporal_scope"]["fit_availability_status"] == "NOT_APPLICABLE"
    assert result["temporal_scope"]["predictive_eligible"] is False
    assert result["snapshot_fit_temporal_scope"]["fit_availability_status"] == "KNOWN"
    assert result["multilayer_communities"]["temporal_scope"] == (
        result["snapshot_fit_temporal_scope"]
    )
    motifs = result["network_motifs"]
    assert motifs["temporal_scope"] == result["temporal_scope"]
    assert motifs["status"] == "unavailable"
    assert motifs["reason"] == "no_meaningful_counterfactual_variability"
    assert motifs["permutations"] == 0
    assert motifs["method"] == "opportunity-receiver-label-permutation-v1"
    assert motifs["exact_oracle"]["valid_world_count"] == 1
    assert motifs["family_size"] == 2
    assert motifs["hypothesis_family"]["correction"]["method"] == "holm"
    assert set(motifs["motifs"]) == {"reciprocal_dyads", "transitive_triads"}
    assert all(item["status"] == "unavailable" for item in motifs["motifs"].values())
    assert all(item["adjusted_p"] is None for item in motifs["motifs"].values())
    assert motifs["conversation_pooling_policy"] == "motifs_counted_within_conversation_then_summed"
    assert result["dialogue_sequences"]["unit"] == "structural_episode"
    assert result["dialogue_sequences"]["temporal_scope"] == result["temporal_scope"]
    sequence_family = result["dialogue_sequences"]["hypothesis_family"]
    assert sequence_family["family_key"] == "dialogue-sequence-inference@1"
    assert sequence_family["test_universe"] == []
    assert sequence_family["correction"]["method"] == "none"
    assert sequence_family["correction"]["discovery_flag_policy"] == "disabled"
    assert sequence_family["correction"]["promotion_flag_policy"] == "disabled"
    assert result["dialogue_sequences"]["inference_status"] == "unavailable"
    assert result["dialogue_sequences"]["descriptive_only"] is True
    assert result["dialogue_sequences"]["outcome_association"]["status"] == "unavailable"
    excitation = result["excitation_moment_baseline"]
    assert excitation["temporal_scope"] == result["snapshot_fit_temporal_scope"]
    assert excitation["status"] == "unavailable"
    assert excitation["method"] == "exponential_excitation_moment_baseline"
    assert excitation["fit_eligibility"]["computational_guard"]["status"] == "failed"
    assert excitation["fit_eligibility"]["scientific_eligibility"]["status"] == "unavailable"
    assert "do not establish influence" in result["guardrail"]


def test_network_motifs_use_the_shared_opportunity_constrained_null(
    db_session: Session, tmp_path: Path
) -> None:
    def message(
        item_id: int,
        at: str,
        sender: str,
        *,
        reply_to: int | None = None,
    ) -> dict:
        item = {
            "id": item_id,
            "type": "message",
            "date": at,
            "from": sender.upper(),
            "from_id": sender,
            "text": f"message {item_id}",
        }
        if reply_to is not None:
            item["reply_to_message_id"] = reply_to
        return item

    messages = [
        message(1, "2026-01-01T09:00:00+00:00", "a"),
        message(2, "2026-01-01T09:01:00+00:00", "b"),
        message(3, "2026-01-01T09:02:00+00:00", "c"),
        message(4, "2026-01-01T10:00:00+00:00", "a", reply_to=2),
        message(5, "2026-01-01T10:01:00+00:00", "b", reply_to=1),
        message(6, "2026-01-01T10:02:00+00:00", "a", reply_to=3),
        message(7, "2026-01-01T10:03:00+00:00", "c", reply_to=1),
        message(8, "2026-01-01T10:04:00+00:00", "b", reply_to=3),
        message(9, "2026-01-01T10:05:00+00:00", "c", reply_to=2),
    ]
    payload = {"id": "motif-null", "name": "Motif null", "messages": messages}
    path = tmp_path / "motif-null.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    corpus = Corpus(name="Motif null", language="ru", privacy_policy="LOCAL_ONLY")
    db_session.add(corpus)
    db_session.commit()
    with path.open("rb") as source:
        stored = ContentAddressedStore(tmp_path / "objects-motif-null").put_stream(source)
    ImportService(db_session).import_object(
        corpus, stored, path.name, "application/json", "telegram"
    )

    artifact = NetworkSequenceService(db_session).build(corpus.id)
    motifs = artifact.payload["network_motifs"]

    assert motifs["status"] == "available"
    planned_draws = motifs["hypothesis_family"]["monte_carlo"]["execution_draws"]
    assert planned_draws == 200
    assert motifs["accepted_draws"] == planned_draws
    assert motifs["permutations"] == planned_draws
    assert motifs["opportunity"]["opportunity_set_id"]
    assert motifs["exact_oracle"]["status"] == "available"
    assert motifs["exact_oracle"]["valid_world_count"] > 1
    assert motifs["family_size"] == 2
    assert motifs["correction_status"] == "complete"
    assert motifs["conversation_pooling_policy"] == "motifs_counted_within_conversation_then_summed"
    assert motifs["motifs"]
    for result in motifs["motifs"].values():
        assert result["valid_null_draws"] == planned_draws
        assert result["raw_p"] == result["one_sided_p"]
        assert result["adjusted_p"] >= result["raw_p"]
        assert result["correction"] == "holm"
        assert "q_value" not in result
        if result["null_sd"] == 0:
            assert result["z_score"] is None
            assert result["standardized_score_reason"] == "zero_null_variance"

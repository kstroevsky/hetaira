import json
from collections import Counter
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

from sqlalchemy import select
from sqlalchemy.orm import Session

from prometheus_observatory.importers import ImportService
from prometheus_observatory.models import (
    AnalysisRun,
    AnalysisTask,
    Corpus,
    DependencyFingerprint,
    DerivationEdge,
)
from prometheus_observatory.network_sequence import NetworkSequenceService
from prometheus_observatory.null_models import RECEIVER_GOF_VERSION, NullModelEngine
from prometheus_observatory.object_store import ContentAddressedStore
from prometheus_observatory.populations import PopulationManifestService, PopulationMember
from prometheus_observatory.recovery_lab import RecoveryLabService
from prometheus_observatory.segmentation import SnapshotSegmentationService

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
        "blocking_checks": [],
    }


def test_receiver_choice_null_conditions_on_sender_time_and_varies_receiver_totals() -> None:
    start = datetime(2026, 1, 1, tzinfo=UTC)
    events = [
        {
            "source": {
                "id": "event-1",
                "conversation_id": "conversation",
                "sent_at": start,
                "sender_id": "a",
            },
            "target": {"sender_id": "b"},
        },
        {
            "source": {
                "id": "event-2",
                "conversation_id": "conversation",
                "sent_at": start + timedelta(minutes=1),
                "sender_id": "b",
            },
            "target": {"sender_id": "a"},
        },
    ]
    opportunity = SimpleNamespace(
        id="opportunity",
        content_hash="hash",
        policy="test",
        policy_version="1",
    )
    risk_sets = {
        "event-1": SimpleNamespace(
            id="risk-1",
            opportunity_set_id="opportunity",
            observed_receiver_mismatch=False,
            exclusion_reason=None,
            eligible_receiver_ids=["b", "c"],
        ),
        "event-2": SimpleNamespace(
            id="risk-2",
            opportunity_set_id="opportunity",
            observed_receiver_mismatch=False,
            exclusion_reason=None,
            eligible_receiver_ids=["a", "c"],
        ),
    }

    sample = NullModelEngine.receiver_choice_worlds(
        events,
        risk_sets,
        opportunity,
        requested_draws=100,
        seed=23,
    )

    assert sample.metadata["status"] == "available"
    assert sample.metadata["null"] == RECEIVER_GOF_VERSION
    assert "source_event_times_and_order" in sample.metadata["preserves"]
    assert "receiver_event_totals" in sample.metadata["does_not_preserve"]
    assert len(sample.worlds) == 100
    assert len({tuple(sorted(Counter(world).items())) for world in sample.worlds}) > 1


def test_receiver_choice_null_never_generates_self_receiver_from_malformed_risk_set() -> None:
    start = datetime(2026, 1, 1, tzinfo=UTC)
    events = [
        {
            "source": {
                "id": "event-1",
                "conversation_id": "conversation",
                "sent_at": start,
                "sender_id": "a",
            },
            "target": {"sender_id": "b"},
        }
    ]
    opportunity = SimpleNamespace(
        id="opportunity",
        content_hash="hash",
        policy="test",
        policy_version="1",
    )
    risk_sets = {
        "event-1": SimpleNamespace(
            id="risk-1",
            opportunity_set_id="opportunity",
            observed_receiver_mismatch=False,
            exclusion_reason=None,
            eligible_receiver_ids=["a", "b", "c"],
        )
    }

    sample = NullModelEngine.receiver_choice_worlds(
        events,
        risk_sets,
        opportunity,
        requested_draws=100,
        seed=29,
    )

    assert sample.metadata["status"] == "available"
    assert all(world[0] != "a" for world in sample.worlds)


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


def test_community_lineage_applies_frozen_jaccard_threshold() -> None:
    months = [
        _monthly_communities("2026-01", [(0, ["a", "b", "c", "d"])]),
        _monthly_communities("2026-02", [(0, ["a", "b", "c"])]),
    ]
    calibration = {
        "recovery_report_id": "recovery-report",
        "recovery_report_hash": "a" * 64,
        "recovery_contract_report_id": "recovery-contract",
        "recovery_contract_hash": "b" * 64,
        "leiden_resolution": 1.0,
        "resolution_sensitivity_values": [0.5, 1.0, 1.5],
        "scientific_scope": "frozen_synthetic_recovery_contract_only",
    }

    accepted = NetworkSequenceService._community_lineage(
        months,
        minimum_overlap_fraction=0.7,
        calibration=calibration,
    )
    rejected = NetworkSequenceService._community_lineage(
        months,
        minimum_overlap_fraction=0.8,
        calibration=calibration,
    )

    accepted_transition = accepted["transitions"][0]
    rejected_transition = rejected["transitions"][0]
    assert accepted_transition["overlap_matrix"] == [[3]]
    assert accepted_transition["current_communities"][0]["lineage_id"] == (
        accepted_transition["previous_communities"][0]["lineage_id"]
    )
    assert rejected_transition["current_communities"][0]["lineage_id"] != (
        rejected_transition["previous_communities"][0]["lineage_id"]
    )
    rejection = next(
        item for item in rejected["events"] if item["type"] == "lineage_threshold_rejection"
    )
    assert rejection["overlap_metric"] == "jaccard"
    assert rejection["overlap_fraction"] == 0.75
    assert rejection["minimum_overlap_fraction"] == 0.8
    assert rejected["threshold_calibration"]["status"] == "bound"
    assert rejected["resolution_sensitivity"]["evaluated_resolutions"] == [0.5, 1.0, 1.5]


def test_network_sequence_binds_passed_community_recovery_contract(
    db_session: Session, tmp_path: Path
) -> None:
    corpus = Corpus(name="Calibrated network lineage", language="ru", privacy_policy="LOCAL_ONLY")
    db_session.add(corpus)
    db_session.commit()
    with FIXTURE.open("rb") as source:
        stored = ContentAddressedStore(tmp_path / "objects-calibrated-lineage").put_stream(source)
    ImportService(db_session).import_object(
        corpus, stored, FIXTURE.name, "application/json", "telegram"
    )

    recovery = RecoveryLabService(db_session)
    development = recovery.run_template(corpus.id, "community-planted-churn")
    production_parameters = {
        "overlap_metric": "jaccard",
        "minimum_overlap_fraction": 0.5,
        "leiden_resolution": 1.0,
        "resolution_sensitivity_values": [0.5, 1.0, 1.5],
    }
    contract = recovery.freeze_contract(
        corpus.id,
        development_report_ids=[development.id],
        recovery_tolerances={"availability_rate": {"operator": ">=", "value": 0.0}},
        sample_eligibility_rules={"actors": {"operator": ">=", "value": 1.0}},
        production_parameters=production_parameters,
    )
    held_out = recovery.evaluate_held_out_manifest(corpus.id, contract.id)
    assert held_out.evidence_status == "held_out_manifest_passed"

    service = NetworkSequenceService(db_session)
    uncalibrated = service.build(corpus.id)
    calibrated = service.build(
        corpus.id,
        community_lineage_recovery_report_id=held_out.id,
    )

    assert calibrated.id != uncalibrated.id
    binding = calibrated.payload["community_lineage_recovery_binding"]
    lineage = calibrated.payload["multilayer_communities"]["community_lineage"]
    assert binding["status"] == "bound"
    assert binding["production_parameters"] == production_parameters
    assert lineage["threshold_calibration"]["status"] == "bound"
    assert lineage["threshold_calibration"]["minimum_overlap_fraction"] == 0.5
    assert lineage["resolution_sensitivity"]["status"] == "bound"
    run = db_session.get(AnalysisRun, calibrated.run_id)
    assert run is not None
    task = db_session.scalar(select(AnalysisTask).where(AnalysisTask.run_id == run.id))
    assert task is not None
    dependencies = list(
        db_session.scalars(
            select(DependencyFingerprint).where(DependencyFingerprint.task_id == task.id)
        )
    )
    dependency_types = {item.dependency_type for item in dependencies}
    assert "community_recovery_report" in dependency_types
    assert "community_recovery_contract" in dependency_types


def _sequence_rows(episodes: dict[str, list[str]]) -> list[tuple[object, object, object]]:
    rows = []
    ordinal = 0
    for episode_id, sequence in episodes.items():
        for label in sequence:
            rows.append(
                (
                    SimpleNamespace(id=f"annotation-{ordinal}", value={"label": label}),
                    SimpleNamespace(conversation_id=f"conversation-{episode_id}"),
                    SimpleNamespace(episode_id=episode_id),
                )
            )
            ordinal += 1
    return rows


def test_sequence_rule_metrics_use_eligible_episode_support_and_rule_denominators() -> None:
    metrics = NetworkSequenceService._sequence_rule_metrics(
        {"e1": ["A", "B", "A", "B"], "e2": ["A", "C", "B"]},
        ("A", "B"),
    )

    assert metrics["eligible_episode_count"] == 2
    assert metrics["support_episode_count"] == 1
    assert metrics["support"] == 0.5
    assert metrics["occurrence_count"] == 2
    assert metrics["prefix_opportunity_count"] == 3
    assert metrics["confidence"] == 2 / 3
    assert metrics["next_act_opportunity_count"] == 5
    assert metrics["next_act_base_rate"] == 3 / 5
    assert metrics["lift"] == (2 / 3) / (3 / 5)


def test_sequence_inference_mines_development_and_tests_frozen_patterns() -> None:
    episodes = {
        f"episode-{index}": ["A", "B", "C", "A", "B"]
        for index in range(10)
    }
    rows = _sequence_rows(episodes)
    family = NetworkSequenceService._sequence_family("foundation-run", rows)
    result = NetworkSequenceService._sequences(rows, family)

    assert family.family_key == "dialogue-sequence-inference@2"
    assert len(family.population["development_episode_ids"]) == 8
    assert len(family.population["held_out_episode_ids"]) == 2
    assert family.test_universe
    assert family.correction.method == "holm"
    assert result["inference_status"] == "available"
    assert result["descriptive_only"] is False
    assert result["correction_status"] == "complete"
    assert result["primary_null"]["method"] == "within-episode-act-shuffle-v1"
    assert result["primary_null"]["planned_draws"] == family.monte_carlo.execution_draws
    assert result["primary_null"]["attempted_draws"] == family.monte_carlo.execution_draws
    assert result["primary_null"]["valid_draws"] == family.monte_carlo.execution_draws
    assert result["primary_null"]["seed_schedule"] == family.monte_carlo.seed_schedule
    assert result["markov_specification"]["fit_population"] == (
        "development_structural_episodes_only"
    )
    for test in result["held_out_tests"].values():
        assert test["eligible_episode_count"] == 2
        assert test["attempted_null_draws"] == family.monte_carlo.execution_draws
        assert test["valid_null_draws"] == family.monte_carlo.execution_draws
        assert test["expected_support_episode_count"] >= 0
        assert test["adjusted_p"] >= test["raw_p"]
        assert test["markov_specification"]["interpretation"] == (
            "specification_diagnostic_not_primary_null"
        )


def test_sequence_shuffle_null_preserves_each_episode_act_marginals() -> None:
    episodes = {"e1": ["A", "A", "B", "C"], "e2": ["B", "C", "C"]}
    worlds = NetworkSequenceService._shuffled_sequence_worlds(episodes, draws=20, seed=17)

    assert len(worlds) == 20
    for world in worlds:
        assert {episode_id: sorted(sequence) for episode_id, sequence in world.items()} == {
            episode_id: sorted(sequence) for episode_id, sequence in episodes.items()
        }


def test_sequence_family_does_not_mine_patterns_from_held_out_episodes() -> None:
    episode_ids = [f"episode-{index}" for index in range(10)]
    development_ids, held_out_ids = NetworkSequenceService._sequence_split(episode_ids)
    episodes = {
        episode_id: (["A", "B", "A"] if episode_id in development_ids else ["X", "Y", "X"])
        for episode_id in episode_ids
    }

    family = NetworkSequenceService._sequence_family("foundation-run", _sequence_rows(episodes))

    assert set(family.population["held_out_episode_ids"]) == set(held_out_ids)
    assert family.test_universe
    assert all(
        "X" not in member.metadata["sequence"] and "Y" not in member.metadata["sequence"]
        for member in family.test_universe
    )


def test_network_sequence_artifact_keeps_layers_nulls_and_associational_guards(
    db_session: Session, tmp_path: Path
) -> None:
    corpus = Corpus(name="Networks", language="ru", privacy_policy="LOCAL_ONLY")
    db_session.add(corpus)
    db_session.commit()
    with FIXTURE.open("rb") as source:
        stored = ContentAddressedStore(tmp_path / "objects").put_stream(source)
    imported = ImportService(db_session).import_object(
        corpus, stored, FIXTURE.name, "application/json", "telegram"
    )
    segmentation = SnapshotSegmentationService(db_session).build(
        imported.snapshot_id,
        gap_hours=1,
    )

    service = NetworkSequenceService(db_session)
    artifact = service.build(
        corpus.id,
        segmentation_run_id=segmentation.id,
    )
    repeated = service.build(
        corpus.id,
        segmentation_run_id=segmentation.id,
    )
    result = artifact.payload

    assert repeated.id == artifact.id
    assert result["snapshot_id"] == imported.snapshot_id
    assert result["segmentation_dependency"]["run_id"] == segmentation.id
    assert result["segmentation_dependency"]["fingerprint"] == segmentation.fingerprint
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
    assert sequence_family["family_key"] == "dialogue-sequence-inference@2"
    assert sequence_family["population"]["segmentation_run_id"] == segmentation.id
    assert sequence_family["population"]["segmentation_fingerprint"] == segmentation.fingerprint
    assert sequence_family["test_universe"]
    assert sequence_family["correction"]["method"] == "holm"
    assert sequence_family["correction"]["discovery_flag_policy"] == "disabled"
    assert sequence_family["correction"]["promotion_flag_policy"] == "disabled"
    assert result["dialogue_sequences"]["inference_status"] == "unavailable"
    assert result["dialogue_sequences"]["inference_reason"] == (
        "held_out_structural_episode_population_is_empty"
    )
    assert result["dialogue_sequences"]["episode_eligibility"][
        "eligible_complete_episode_count"
    ] == 1
    assert result["dialogue_sequences"]["descriptive_only"] is True
    assert result["dialogue_sequences"]["outcome_association"]["status"] == "unavailable"
    excitation = result["excitation_moment_baseline"]
    assert excitation["temporal_scope"] == result["snapshot_fit_temporal_scope"]
    assert excitation["status"] == "unavailable"
    assert excitation["method"] == "exponential_excitation_moment_baseline"
    assert excitation["fit_eligibility"]["computational_guard"]["status"] == "failed"
    assert excitation["fit_eligibility"]["scientific_eligibility"]["status"] == "unavailable"
    assert "do not establish influence" in result["guardrail"]
    run = db_session.get(AnalysisRun, artifact.run_id)
    assert run is not None
    assert run.configuration["segmentation_dependency"]["run_id"] == segmentation.id
    task = db_session.scalar(select(AnalysisTask).where(AnalysisTask.run_id == artifact.run_id))
    assert task is not None
    dependency = db_session.scalar(
        select(DependencyFingerprint).where(
            DependencyFingerprint.task_id == task.id,
            DependencyFingerprint.dependency_type == "segmentation_run",
        )
    )
    assert dependency is not None
    assert dependency.dependency_key == segmentation.id
    assert dependency.fingerprint == segmentation.fingerprint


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

    population_store = ContentAddressedStore(tmp_path / "population-objects-motif-null")
    service = NetworkSequenceService(db_session, population_store=population_store)
    artifact = service.build(corpus.id)
    motifs = artifact.payload["network_motifs"]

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
    population_id = artifact.payload["population_manifest"]["id"]
    comparison = PopulationManifestService(
        db_session, population_store
    ).compare_membership(population_id, expected_members, page_size=2)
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
            DerivationEdge.relation == "USES_NETWORK_EVENT",
        )
    ) is None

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

    gof = artifact.payload["receiver_choice_gof"]
    assert gof["status"] == "available"
    assert gof["method"] == RECEIVER_GOF_VERSION
    assert gof["correction_status"] == "complete"
    assert set(gof["metrics"]) == {
        "total_degree_variance",
        "reciprocal_dyads",
        "transitive_triads",
        "receiver_hhi",
    }
    assert gof["temporal_gof"]["status"] == "unavailable"
    assert "does_not_generate_timing" in gof["temporal_gof"]["reason"]
    for result in gof["metrics"].values():
        assert result["valid_null_draws"] == 200
        assert result["adjusted_p"] >= result["raw_p"]

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import set_committed_value

from prometheus_observatory.importers import ImportService
from prometheus_observatory.models import (
    AnalysisRun,
    AnalysisTask,
    Corpus,
    DependencyFingerprint,
    DerivationEdge,
    Message,
    MessageRevision,
    SnapshotMessageRevision,
    SpecificationFamily,
)
from prometheus_observatory.object_store import ContentAddressedStore
from prometheus_observatory.populations import PopulationManifestService, PopulationMember
from prometheus_observatory.recovery_lab import RecoveryLabService
from prometheus_observatory.segmentation import SnapshotSegmentationService
from prometheus_observatory.semantic_state import SemanticStateService


def without_computed_at(value):
    if isinstance(value, dict):
        return {
            key: without_computed_at(item)
            for key, item in value.items()
            if key != "computed_at"
        }
    if isinstance(value, list):
        return [without_computed_at(item) for item in value]
    return value


def test_semantic_state_challengers_expose_disagreement_and_unlabeled_states(
    db_session: Session, tmp_path: Path
) -> None:
    messages = []
    for month in range(1, 13):
        topic = "сервер релиз ошибка команда" if month <= 6 else "модель данные обучение команда"
        for index in range(2 + (month >= 7)):
            messages.append(
                {
                    "id": len(messages) + 1,
                    "type": "message",
                    "date": f"2025-{month:02d}-{index + 1:02d}T10:00:00+00:00",
                    "from": "Анна" if index % 2 == 0 else "Борис",
                    "from_id": "anna" if index % 2 == 0 else "boris",
                    "text": f"{topic} пример {index}." + (" Почему?" if index == 0 else ""),
                }
            )
    payload = {"id": "semantic-state", "name": "Semantic state", "messages": messages}
    path = tmp_path / "semantic-state.json"
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    corpus = Corpus(name="Semantic state", language="ru", privacy_policy="LOCAL_ONLY")
    db_session.add(corpus)
    db_session.commit()
    with path.open("rb") as source:
        stored = ContentAddressedStore(tmp_path / "objects").put_stream(source)
    ImportService(db_session).import_object(
        corpus, stored, path.name, "application/json", "telegram"
    )

    population_store = ContentAddressedStore(tmp_path / "population-objects")
    service = SemanticStateService(db_session, population_store=population_store)
    artifact = service.build(corpus.id)
    repeated = service.build(corpus.id)
    result = artifact.payload

    legacy_rows = list(
        db_session.execute(
            select(Message, MessageRevision)
            .join(
                SnapshotMessageRevision,
                SnapshotMessageRevision.message_id == Message.id,
            )
            .join(
                MessageRevision,
                MessageRevision.id == SnapshotMessageRevision.revision_id,
            )
            .where(
                SnapshotMessageRevision.snapshot_id == artifact.snapshot_id,
                MessageRevision.text != "",
            )
            .order_by(Message.resolved_timestamp, Message.id)
        )
    )
    expected_members = [
        PopulationMember(
            object_type="message_revision",
            object_id=message.id,
            revision_id=revision.id,
            conversation_id=message.conversation_id,
        )
        for message, revision in legacy_rows
    ]
    population_id = result["dependency_identity"]["population"]["id"]
    comparison = PopulationManifestService(
        db_session, population_store
    ).compare_membership(population_id, expected_members, page_size=5)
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
            DerivationEdge.relation == "USES_CONTEXT_DOCUMENT",
        )
    ) is None

    assert repeated.id == artifact.id
    assert artifact.validity_report is not None
    assert artifact.validity_report["scientific_validity"] == "provisional"
    assert result["topic_challengers"]["models"]["nmf"]["status"] == "available"
    assert result["topic_challengers"]["models"]["lda"]["status"] == "available"
    assert result["topic_challengers"]["agreement"]["interpretation"] == (
        "method_disagreement_is_uncertainty"
    )
    assert {item["method"] for item in result["change_points"]["message_activity"]} == {
        "binary_segmentation_sse",
        "cusum_max_deviation",
    }
    assert result["conversation_states"]["status"] == "available"
    assert result["conversation_states"]["method"] == (
        "two_state_diagonal_gaussian_hmm_hard_em_diagnostic"
    )
    assert result["conversation_states"]["states_are_unlabeled"] is True
    assert result["conversation_states"]["inference_mode"] == (
        "FULL_SERIES_VITERBI_SMOOTHING"
    )
    assert result["conversation_states"]["predictive_eligible"] is False
    state_eligibility = result["conversation_states"]["fit_eligibility"]
    assert state_eligibility["schema"] == "hetaira.fit-eligibility.v2"
    assert state_eligibility["computational_guard"]["status"] == "passed"
    assert state_eligibility["parameter_count"]["count"] == 22
    assert state_eligibility["optimization"]["status"] == "converged"
    assert state_eligibility["scientific_eligibility"] == {
        "status": "unavailable",
        "reason": "failed_variation_or_identifiability_checks",
        "blocking_checks": [
            {
                "category": "variation",
                "name": "feature_variation:reply_rate",
                "reason": "feature_has_no_observed_variation",
            },
            {
                "category": "identifiability",
                "name": "observed_feature_rank",
                "reason": "observed_feature_rank_below_feature_count",
            },
        ],
    }
    assert result["conversation_states"]["scientific_state_estimates"] == {
        "status": "unavailable",
        "reason": "failed_variation_or_identifiability_checks",
        "recovery_status": "unavailable",
    }
    state_reliability = result["conversation_states"]["reliability"]
    assert state_reliability["schema"] == "hetaira.latent-state-reliability.v1"
    assert set(state_reliability["models"]) == {"1", "2", "3"}
    assert state_reliability["models"]["1"]["role"] == "no_latent_structure_baseline"
    assert state_reliability["scientific_state_estimates"]["status"] == "unavailable"
    assert result["temporal_scope"]["mode"] == "RETROSPECTIVE_SNAPSHOT"
    assert result["temporal_scope"]["input_availability_status"] == "KNOWN"
    assert result["temporal_scope"]["fit_availability_status"] == "KNOWN"
    assert result["temporal_scope"]["computed_at"] is not None
    assert result["topic_challengers"]["temporal_scope"]["mode"] == "FIT_ON_FULL_SNAPSHOT"
    assert result["semantic_change"]["status"] == "available"
    semantic_change = result["semantic_change"]
    assert semantic_change["representation"] == "tfidf_lexical_message_proxy"
    assert semantic_change["representation_role"] == "lexical_message_proxy"
    assert semantic_change["window_policy"]["version"] == "adjacent-calendar-months@0.1.0"
    assert semantic_change["window_policy"]["policy"] == (
        "per_conversation_adjacent_calendar_months"
    )
    family = semantic_change["specification_family"]
    assert family["id"] == "semantic-change-window-family@0.3.0"
    assert family["formal_contract"] == "LAB-02_registered"
    assert family["manifest_role"] == "CHALLENGE"
    assert family["budget"] == 4
    assert family["fallback_policy"] == "none"
    assert [member["id"] for member in family["members"]] == [
        "adjacent_calendar_months",
        "calendar_quarters",
        "rolling_calendar_windows",
        "occurrence_balanced_windows",
    ]
    assert family["members"][0]["status"] == "active"
    assert family["members"][1]["status"] == "active"
    assert family["members"][2]["status"] == "unavailable"
    assert family["members"][2]["reason"] == "rolling_window_width_not_predeclared"
    assert family["members"][3]["status"] == "unavailable"
    assert family["members"][3]["reason"] == "occurrence_target_not_predeclared"
    assert family["dependence_policy"][
        "correlated_specifications_are_independent_replications"
    ] is False
    assert family["negative_control_policy"]["status"] == (
        "no_control_declared_for_symmetric_APD_window_estimand"
    )
    family_artifact = result["specification_family_artifact"]
    persisted_family = db_session.get(SpecificationFamily, family_artifact["id"])
    assert persisted_family is not None
    assert persisted_family.content_hash == family_artifact["content_hash"]
    assert persisted_family.population_hash == family_artifact["population_hash"]
    assert persisted_family.members[0]["analysis_run_id"] == artifact.run_id
    assert persisted_family.members[1]["analysis_run_id"] == artifact.run_id
    assert all(
        member.get("requested_run_identity_hash")
        for member in persisted_family.members[2:]
    )
    boundary_family = semantic_change["boundary_family"]
    assert boundary_family["version"] == "semantic-window-boundary-family@0.1.0"
    assert boundary_family["content_hash"] == family["selection_policy"]["boundary_family_hash"]
    quarter = semantic_change["sensitivity_specifications"]["calendar_quarters"]
    assert quarter["status"] == "available"
    assert len(quarter["window_inventory"]) == 4
    assert len(quarter["comparisons"]) == 3
    assert quarter["realized_boundary_manifest_hash"]
    assert semantic_change["sensitivity_specifications"]["rolling_calendar_windows"][
        "status"
    ] == "unavailable"
    assert semantic_change["sensitivity_specifications"]["occurrence_balanced_windows"][
        "status"
    ] == "unavailable"
    assert semantic_change["occurrence_level_change"]["status"] == "unavailable"
    assert semantic_change["eligibility_policy"]["required_contract"] == "LAB-01"
    assert semantic_change["eligibility_policy"]["thresholds"] == {
        "minimum_occurrences": None,
        "minimum_distinct_messages": None,
        "minimum_distinct_participants": None,
    }
    assert len(semantic_change["comparisons"]) == 11
    assert all(
        comparison["left"]["conversation_id"] == comparison["right"]["conversation_id"]
        for comparison in semantic_change["comparisons"]
    )
    assert semantic_change["terms"] == []
    assert semantic_change["terms_status"] == "no_cross_window_or_cross_conversation_pooling"
    term_family = result["semantic_change"]["hypothesis_family"]
    assert term_family["family_key"] == "semantic-change-term-inference@2"
    assert term_family["test_universe"] == []
    assert term_family["correction"]["method"] == "none"
    assert term_family["correction"]["discovery_flag_policy"] == "disabled"
    assert result["semantic_change"]["inference_status"] == "unavailable"
    assert result["semantic_change"]["descriptive_only"] is True
    change_family = result["change_points"]["hypothesis_family"]
    assert change_family["family_key"] == "change-point-inference@2"
    assert change_family["test_universe"][0]["id"] == "message_activity"
    assert change_family["correction"]["method"] == "holm"
    assert result["change_points"]["inference_status"] == "available"
    assert result["change_points"]["descriptive_only"] is False
    change_inference = result["change_points"]["search_aware_inference"]
    assert change_inference["family_size"] == len(change_family["test_universe"])
    assert change_inference["available_tests"] == change_inference["family_size"]
    assert change_inference["correction_status"] == "complete"
    assert all(
        item["decision"] in {"no_change", "change_candidate"}
        for item in change_inference["tests"]
    )
    assert all(
        item["scientific_change_claim"]["status"] == "unavailable"
        for item in change_inference["tests"]
    )
    assert all(
        item["null"]["attempted_draws"] == item["null"]["requested_draws"]
        for item in change_inference["tests"]
        if item["status"] == "available"
    )
    assert all(
        item["null"]["accepted_draws"] <= item["null"]["attempted_draws"]
        for item in change_inference["tests"]
        if item["status"] == "available"
    )
    assert all(
        item["status"] == "observed_nonzero"
        for item in result["change_points"]["calendar_timeline"]
    )
    run = db_session.get(AnalysisRun, artifact.run_id)
    assert run is not None
    assert run.configuration["semantic_term_hypothesis_family"]["id"] == term_family["id"]
    assert run.configuration["change_point_hypothesis_family"]["id"] == change_family["id"]


def test_semantic_state_reports_unavailable_models_for_small_corpus(
    db_session: Session, tmp_path: Path
) -> None:
    payload = {
        "id": "small",
        "name": "Small",
        "messages": [
            {
                "id": 1,
                "type": "message",
                "date": "2025-01-01T10:00:00+00:00",
                "from": "Анна",
                "from_id": "anna",
                "text": "Один документ.",
            }
        ],
    }
    path = tmp_path / "small.json"
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    corpus = Corpus(name="Small", language="ru", privacy_policy="LOCAL_ONLY")
    db_session.add(corpus)
    db_session.commit()
    with path.open("rb") as source:
        stored = ContentAddressedStore(tmp_path / "objects").put_stream(source)
    imported = ImportService(db_session).import_object(
        corpus, stored, path.name, "application/json", "telegram"
    )
    segmentation = SnapshotSegmentationService(db_session).build(
        imported.snapshot_id,
        gap_hours=1,
    )
    artifact = SemanticStateService(db_session).build(
        corpus.id,
        segmentation_run_id=segmentation.id,
    )
    payload = artifact.payload

    assert payload["snapshot_id"] == imported.snapshot_id
    assert payload["topic_challengers"]["models"]["nmf"]["status"] == "unavailable"
    assert payload["segmentation_dependency"]["run_id"] == segmentation.id
    assert payload["segmentation_dependency"]["fingerprint"] == segmentation.fingerprint
    assert payload["dependency_identity"]["segmentation"] == payload["segmentation_dependency"]
    run = db_session.get(AnalysisRun, artifact.run_id)
    assert run is not None
    assert run.configuration["segmentation_dependency"]["run_id"] == segmentation.id
    task = db_session.scalar(select(AnalysisTask).where(AnalysisTask.run_id == artifact.run_id))
    assert task is not None
    segmentation_dependency = db_session.scalar(
        select(DependencyFingerprint).where(
            DependencyFingerprint.task_id == task.id,
            DependencyFingerprint.dependency_type == "segmentation_run",
        )
    )
    assert segmentation_dependency is not None
    assert segmentation_dependency.dependency_key == segmentation.id
    assert segmentation_dependency.fingerprint == segmentation.fingerprint
    assert payload["conversation_states"]["status"] == "unavailable"
    assert payload["conversation_states"]["fit_eligibility"]["computational_guard"][
        "status"
    ] == "failed"
    assert payload["conversation_states"]["fit_eligibility"]["parameter_count"]["count"] == 22
    assert payload["conversation_states"]["fit_eligibility"]["scientific_eligibility"][
        "status"
    ] == "unavailable"
    assert payload["change_points"]["message_activity"] == []
    assert payload["semantic_change"]["hypothesis_family"]["test_universe"] == []
    change_family = payload["change_points"]["hypothesis_family"]
    assert [member["id"] for member in change_family["test_universe"]] == [
        "message_activity"
    ]
    assert change_family["correction"]["method"] == "holm"
    assert payload["change_points"]["inference_status"] == "unavailable"
    assert payload["change_points"]["descriptive_only"] is True
    activity_test = payload["change_points"]["search_aware_inference"]["tests"][0]
    assert activity_test["decision"] == "unavailable"
    assert activity_test["reason"] == "fewer_than_minimum_change_point_time_points"


def test_semantic_state_retains_calendar_gap_in_change_point_population(
    db_session: Session, tmp_path: Path
) -> None:
    payload = {
        "id": "calendar-gap",
        "name": "Calendar gap",
        "messages": [
            {
                "id": 1,
                "type": "message",
                "date": "2025-01-05T10:00:00+00:00",
                "from": "Анна",
                "from_id": "anna",
                "text": "Январское наблюдение.",
            },
            {
                "id": 2,
                "type": "message",
                "date": "2025-03-05T10:00:00+00:00",
                "from": "Борис",
                "from_id": "boris",
                "text": "Мартовское наблюдение.",
            },
        ],
    }
    path = tmp_path / "calendar-gap.json"
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    corpus = Corpus(name="Calendar gap", language="ru", privacy_policy="LOCAL_ONLY")
    db_session.add(corpus)
    db_session.commit()
    with path.open("rb") as source:
        stored = ContentAddressedStore(tmp_path / "objects-calendar-gap").put_stream(source)
    ImportService(db_session).import_object(
        corpus, stored, path.name, "application/json", "telegram"
    )

    result = SemanticStateService(db_session).build(corpus.id).payload["change_points"]

    assert result["calendar_timeline"] == [
        {"month": "2025-01", "status": "observed_nonzero", "message_activity": 1},
        {"month": "2025-02", "status": "calendar_gap", "message_activity": None},
        {"month": "2025-03", "status": "observed_nonzero", "message_activity": 1},
    ]
    assert result["message_activity"] == []
    activity_test = result["search_aware_inference"]["tests"][0]
    assert activity_test["member_id"] == "message_activity"
    assert activity_test["decision"] == "unavailable"
    assert activity_test["reason"] == "calendar_gap_or_unobserved_month_in_series"
    assert result["inference_status"] == "unavailable"


def test_semantic_change_keeps_empty_calendar_month_with_unknown_coverage(
    db_session: Session, tmp_path: Path
) -> None:
    payload = {
        "id": "semantic-gap",
        "name": "Semantic gap",
        "messages": [
            {
                "id": index + 1,
                "type": "message",
                "date": date,
                "from": "Анна" if index % 2 == 0 else "Борис",
                "from_id": "anna" if index % 2 == 0 else "boris",
                "text": "команда релиз общий контекст",
            }
            for index, date in enumerate(
                [
                    "2025-01-05T10:00:00+00:00",
                    "2025-01-06T10:00:00+00:00",
                    "2025-03-05T10:00:00+00:00",
                    "2025-03-06T10:00:00+00:00",
                ]
            )
        ],
    }
    path = tmp_path / "semantic-gap.json"
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    corpus = Corpus(name="Semantic gap", language="ru", privacy_policy="LOCAL_ONLY")
    db_session.add(corpus)
    db_session.commit()
    with path.open("rb") as source:
        stored = ContentAddressedStore(tmp_path / "objects-gap").put_stream(source)
    ImportService(db_session).import_object(
        corpus, stored, path.name, "application/json", "telegram"
    )

    semantic = SemanticStateService(db_session).build(corpus.id).payload["semantic_change"]

    assert [item["month"] for item in semantic["window_inventory"]] == [
        "2025-01",
        "2025-02",
        "2025-03",
    ]
    february = semantic["window_inventory"][1]
    assert february["observed_message_count"] == 0
    assert february["activity_status"] == "NO_OBSERVED_MESSAGES"
    assert february["coverage"]["status"] == "UNKNOWN"
    assert "absence_from_export_is_not_zero" in february["coverage"]["reason"]
    assert [
        (item["left"]["month"], item["right"]["month"])
        for item in semantic["comparisons"]
    ] == [("2025-01", "2025-02"), ("2025-02", "2025-03")]
    assert all(item["status"] == "unavailable" for item in semantic["comparisons"])


def test_semantic_change_never_compares_across_conversations(
    db_session: Session, tmp_path: Path
) -> None:
    corpus = Corpus(name="Two conversations", language="ru", privacy_policy="LOCAL_ONLY")
    db_session.add(corpus)
    db_session.commit()
    for conversation_index, conversation_id in enumerate(("chat-a", "chat-b"), start=1):
        payload = {
            "id": conversation_id,
            "name": conversation_id,
            "messages": [
                {
                    "id": index + 1,
                    "type": "message",
                    "date": date,
                    "from": "Анна" if index % 2 == 0 else "Борис",
                    "from_id": "anna" if index % 2 == 0 else "boris",
                    "text": f"команда общий термин разговор {conversation_index}",
                }
                for index, date in enumerate(
                    [
                        "2025-01-05T10:00:00+00:00",
                        "2025-01-06T10:00:00+00:00",
                        "2025-02-05T10:00:00+00:00",
                        "2025-02-06T10:00:00+00:00",
                    ]
                )
            ],
        }
        path = tmp_path / f"{conversation_id}.json"
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        with path.open("rb") as source:
            stored = ContentAddressedStore(tmp_path / "objects-two").put_stream(source)
        ImportService(db_session).import_object(
            corpus, stored, path.name, "application/json", "telegram"
        )

    semantic = SemanticStateService(db_session).build(corpus.id).payload["semantic_change"]
    conversation_ids = {item["conversation_id"] for item in semantic["comparisons"]}

    assert len(conversation_ids) == 2
    assert len(semantic["comparisons"]) == 2
    for comparison in semantic["comparisons"]:
        assert comparison["conversation_id"] == comparison["left"]["conversation_id"]
        assert comparison["conversation_id"] == comparison["right"]["conversation_id"]


def test_semantic_change_exposes_independent_support_and_participant_composition(
    db_session: Session, tmp_path: Path
) -> None:
    payload = {
        "id": "semantic-support",
        "name": "Semantic support",
        "messages": [
            {
                "id": 1,
                "type": "message",
                "date": "2025-01-05T10:00:00+00:00",
                "from": "Анна",
                "from_id": "anna",
                "text": "общий январский",
            },
            {
                "id": 2,
                "type": "message",
                "date": "2025-01-06T10:00:00+00:00",
                "from": "Анна",
                "from_id": "anna",
                "text": "общий январский",
            },
            {
                "id": 3,
                "type": "message",
                "date": "2025-02-05T10:00:00+00:00",
                "from": "Борис",
                "from_id": "boris",
                "text": "общий февральский",
            },
            {
                "id": 4,
                "type": "message",
                "date": "2025-02-06T10:00:00+00:00",
                "from": "Борис",
                "from_id": "boris",
                "text": "общий февральский",
            },
        ],
    }
    path = tmp_path / "semantic-support.json"
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    corpus = Corpus(name="Semantic support", language="ru", privacy_policy="LOCAL_ONLY")
    db_session.add(corpus)
    db_session.commit()
    with path.open("rb") as source:
        stored = ContentAddressedStore(tmp_path / "objects-support").put_stream(source)
    ImportService(db_session).import_object(
        corpus, stored, path.name, "application/json", "telegram"
    )

    semantic = SemanticStateService(db_session).build(corpus.id).payload["semantic_change"]
    comparison = semantic["comparisons"][0]

    assert comparison["status"] == "available"
    assert comparison["scientific_status"] == "unavailable"
    assert comparison["scientifically_eligible_term_count"] == 0
    common = next(item for item in comparison["terms"] if item["term"] == "общий")
    eligibility = common["scientific_eligibility"]
    assert eligibility["status"] == "unavailable"
    assert eligibility["failed_criteria"] == ["LAB-01_thresholds_not_established"]
    assert eligibility["windows"]["left"]["observed"] == {
        "occurrences": 2,
        "distinct_messages": 2,
        "distinct_participants": 1,
    }
    assert eligibility["windows"]["right"]["observed"] == {
        "occurrences": 2,
        "distinct_messages": 2,
        "distinct_participants": 1,
    }
    participant_control = common["controls"]["participant_composition"]
    assert participant_control["left_distinct_participants"] == 1
    assert participant_control["right_distinct_participants"] == 1
    assert participant_control["shared_participants"] == 0
    assert participant_control["participant_jaccard"] == 0
    assert participant_control["occurrence_share_total_variation"] == 1

    january_only = next(
        item for item in comparison["unavailable_terms"] if item["term"] == "январский"
    )
    assert january_only["reason"] == "term_absent_in_one_or_both_windows"
    assert january_only["support"]["right"]["occurrences"] == 0
    assert january_only["scientific_eligibility"]["windows"]["right"]["observed"] == {
        "occurrences": 0,
        "distinct_messages": 0,
        "distinct_participants": 0,
    }


def test_semantic_change_applies_frozen_held_out_support_minima(
    db_session: Session, tmp_path: Path
) -> None:
    payload = {
        "id": "semantic-recovered-support",
        "name": "Semantic recovered support",
        "messages": [
            {
                "id": 1,
                "type": "message",
                "date": "2025-01-05T10:00:00+00:00",
                "from": "Анна",
                "from_id": "anna",
                "text": "общий узкий",
            },
            {
                "id": 2,
                "type": "message",
                "date": "2025-01-06T10:00:00+00:00",
                "from": "Анна",
                "from_id": "anna",
                "text": "общий узкий",
            },
            {
                "id": 3,
                "type": "message",
                "date": "2025-01-07T10:00:00+00:00",
                "from": "Борис",
                "from_id": "boris",
                "text": "общий широкий",
            },
            {
                "id": 4,
                "type": "message",
                "date": "2025-01-08T10:00:00+00:00",
                "from": "Борис",
                "from_id": "boris",
                "text": "общий широкий",
            },
            {
                "id": 5,
                "type": "message",
                "date": "2025-02-05T10:00:00+00:00",
                "from": "Вера",
                "from_id": "vera",
                "text": "общий узкий",
            },
            {
                "id": 6,
                "type": "message",
                "date": "2025-02-06T10:00:00+00:00",
                "from": "Вера",
                "from_id": "vera",
                "text": "общий узкий",
            },
            {
                "id": 7,
                "type": "message",
                "date": "2025-02-07T10:00:00+00:00",
                "from": "Глеб",
                "from_id": "gleb",
                "text": "общий широкий",
            },
            {
                "id": 8,
                "type": "message",
                "date": "2025-02-08T10:00:00+00:00",
                "from": "Глеб",
                "from_id": "gleb",
                "text": "общий широкий",
            },
        ],
    }
    path = tmp_path / "semantic-recovered-support.json"
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    corpus = Corpus(name="Semantic recovered support", language="ru", privacy_policy="LOCAL_ONLY")
    db_session.add(corpus)
    db_session.commit()
    with path.open("rb") as source:
        stored = ContentAddressedStore(tmp_path / "objects-recovered-support").put_stream(source)
    ImportService(db_session).import_object(
        corpus, stored, path.name, "application/json", "telegram"
    )

    recovery = RecoveryLabService(db_session)
    template_ids = [
        "semantic-apd-stationary-adequate",
        "semantic-apd-shift-adequate",
        "semantic-apd-sparse-support",
    ]
    development = [recovery.run_template(corpus.id, template_id) for template_id in template_ids]
    with pytest.raises(ValueError, match="held_out_manifest_evaluation"):
        SemanticStateService(db_session).build(
            corpus.id,
            semantic_window_recovery_report_id=development[0].id,
        )
    support_rules = {
        "minimum_occurrences": {"operator": ">=", "value": 2.0},
        "minimum_distinct_messages": {"operator": ">=", "value": 2.0},
        "minimum_distinct_participants": {"operator": ">=", "value": 2.0},
    }
    contract = recovery.freeze_contract(
        corpus.id,
        development_report_ids=[report.id for report in development],
        recovery_tolerances={"apd_absolute_error_mean": {"operator": "<=", "value": 1.0}},
        sample_eligibility_rules=support_rules,
    )
    held_out = recovery.evaluate_held_out_manifest(corpus.id, contract.id)
    assert held_out.evidence_status == "held_out_manifest_passed"
    assert held_out.metrics["sample_ineligible_member_count"] == 1

    artifact = SemanticStateService(db_session).build(
        corpus.id,
        semantic_window_recovery_report_id=held_out.id,
    )
    semantic = artifact.payload["semantic_change"]
    policy = semantic["eligibility_policy"]
    assert policy["status"] == "available"
    assert policy["thresholds"] == {
        "minimum_occurrences": 2,
        "minimum_distinct_messages": 2,
        "minimum_distinct_participants": 2,
    }
    assert policy["recovery_report_id"] == held_out.id
    assert policy["recovery_report_hash"] == held_out.content_hash
    assert policy["recovery_contract_report_id"] == contract.id
    assert policy["recovery_contract_hash"] == contract.content_hash

    comparison = semantic["comparisons"][0]
    common = next(item for item in comparison["terms"] if item["term"] == "общий")
    narrow = next(item for item in comparison["terms"] if item["term"] == "узкий")
    assert common["scientific_status"] == "available"
    assert common["scientific_eligibility"]["status"] == "passed"
    assert narrow["scientific_status"] == "unavailable"
    assert narrow["scientific_reason"] == "frozen_window_support_eligibility_failed"
    assert narrow["scientific_eligibility"]["failed_criteria"] == [
        "left:minimum_distinct_participants",
        "right:minimum_distinct_participants",
    ]
    assert comparison["scientific_status"] == "available"
    assert comparison["scientifically_eligible_term_count"] >= 1
    assert semantic["specification_family"]["selection_policy"]["support_thresholds"] == (
        policy["thresholds"]
    )
    run = db_session.get(AnalysisRun, artifact.run_id)
    assert run is not None
    assert run.configuration["semantic_window_eligibility"] == policy
    dependencies = list(
        db_session.scalars(
            select(DependencyFingerprint).where(DependencyFingerprint.task_id.in_(
                select(DependencyFingerprint.task_id).where(
                    DependencyFingerprint.dependency_key == held_out.id
                )
            ))
        )
    )
    assert any(
        item.dependency_type == "semantic_window_recovery_report"
        and item.fingerprint == held_out.content_hash
        for item in dependencies
    )
    assert any(
        item.dependency_type == "semantic_window_recovery_contract"
        and item.fingerprint == contract.content_hash
        for item in dependencies
    )


def test_latent_state_recovery_binding_applies_frozen_hmm_eligibility(
    db_session: Session, tmp_path: Path
) -> None:
    messages = []
    for month in range(1, 13):
        for index in range(3):
            messages.append(
                {
                    "id": len(messages) + 1,
                    "type": "message",
                    "date": f"2025-{month:02d}-{index + 1:02d}T10:00:00+00:00",
                    "from": ["Анна", "Борис", "Вера"][index],
                    "from_id": ["anna", "boris", "vera"][index],
                    "reply_to_message_id": len(messages) if index else None,
                    "text": (
                        f"месяц {month} сообщение {index} "
                        + ("Почему меняется сигнал?" if (month + index) % 3 == 0 else "сигнал")
                    ),
                }
            )
    path = tmp_path / "latent-state-recovery.json"
    path.write_text(
        json.dumps(
            {"id": "latent-state-recovery", "name": "Latent state recovery", "messages": messages},
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    corpus = Corpus(name="Latent state recovery", language="ru", privacy_policy="LOCAL_ONLY")
    db_session.add(corpus)
    db_session.commit()
    with path.open("rb") as source:
        stored = ContentAddressedStore(tmp_path / "objects-latent-recovery").put_stream(source)
    ImportService(db_session).import_object(
        corpus, stored, path.name, "application/json", "telegram"
    )

    recovery = RecoveryLabService(db_session)
    template_ids = [
        "hmm-stationary-one-state",
        "hmm-two-state-weak",
        "hmm-short-history",
    ]
    development = [recovery.run_template(corpus.id, template_id) for template_id in template_ids]
    with pytest.raises(ValueError, match="held_out_manifest_evaluation"):
        SemanticStateService(db_session).build(
            corpus.id,
            latent_state_recovery_report_id=development[0].id,
        )

    # Mechanical thresholds exercise frozen-contract wiring only. Production provides no default.
    contract = recovery.freeze_contract(
        corpus.id,
        development_report_ids=[report.id for report in development],
        recovery_tolerances={"availability_rate": {"operator": ">=", "value": 0.0}},
        sample_eligibility_rules={"time_points": {"operator": ">=", "value": 20.0}},
    )
    held_out = recovery.evaluate_held_out_manifest(corpus.id, contract.id)
    assert held_out.evidence_status == "held_out_manifest_passed"
    assert held_out.contract_evaluation["status"] == "passed_for_held_out_manifest"

    service = SemanticStateService(db_session)
    binding = service._engine_recovery_binding(
        corpus.id,
        held_out.id,
        engine="hmm",
    )
    artifact = service.build(
        corpus.id,
        latent_state_recovery_report_id=held_out.id,
    )
    recovery_eligibility = artifact.payload["conversation_states"]["fit_eligibility"][
        "recovery_eligibility"
    ]
    assert recovery_eligibility["status"] == "failed"
    assert recovery_eligibility["sample_eligibility_checks"]["time_points"] == {
        "status": "failed",
        "observed": 12.0,
        "operator": ">=",
        "requirement": 20.0,
        "reason": None,
    }
    assert recovery_eligibility["recovery_report_id"] == held_out.id
    assert recovery_eligibility["recovery_report_hash"] == held_out.content_hash
    assert recovery_eligibility["recovery_contract_report_id"] == contract.id
    assert recovery_eligibility["recovery_contract_hash"] == contract.content_hash
    assert artifact.payload["conversation_states"]["scientific_state_estimates"] == {
        "status": "unavailable",
        "reason": "failed_variation_or_identifiability_checks",
        "recovery_status": "failed",
    }

    run = db_session.get(AnalysisRun, artifact.run_id)
    assert run is not None
    assert run.configuration["latent_state_recovery"]["recovery_report_id"] == held_out.id
    dependencies = list(
        db_session.scalars(
            select(DependencyFingerprint).where(
                DependencyFingerprint.task_id.in_(
                    select(DependencyFingerprint.task_id).where(
                        DependencyFingerprint.dependency_key == held_out.id
                    )
                )
            )
        )
    )
    assert any(
        item.dependency_type == "latent_state_recovery_report"
        and item.fingerprint == held_out.content_hash
        for item in dependencies
    )
    assert any(
        item.dependency_type == "latent_state_recovery_contract"
        and item.fingerprint == contract.content_hash
        for item in dependencies
    )

    observations = [
        {
            "month": f"t{index:02d}",
            "message_count": 20.0 + index + (index % 3) * 0.2,
            "question_rate": ((index * 7) % 11) / 10,
            "reply_rate": ((index * 5) % 13) / 12,
            "participant_entropy": ((index * index + 3) % 17) / 16,
            "mean_length": 40.0 + ((index * 11) % 19),
        }
        for index in range(30)
    ]
    fitted = service._fit_state_parameters(observations)
    assert fitted is not None
    below_frozen_minimum = observations[:19]
    below_minimum_fit = service._fit_state_parameters(below_frozen_minimum)
    assert below_minimum_fit is not None
    below_minimum_eligibility = service._state_fit_eligibility(
        below_frozen_minimum,
        below_minimum_fit,
        recovery_binding=binding,
    )
    assert below_minimum_eligibility["recovery_eligibility"]["status"] == "failed"
    assert below_minimum_eligibility["scientific_eligibility"] == {
        "status": "diagnostic_only",
        "reason": "frozen_sample_eligibility_rules_failed",
        "blocking_checks": [],
    }
    fit_eligibility = service._state_fit_eligibility(
        observations,
        fitted,
        recovery_binding=binding,
    )
    assert fit_eligibility["recovery_eligibility"]["status"] == "passed"
    assert fit_eligibility["scientific_eligibility"]["status"] == "eligible"
    assert service._scientific_state_estimates(
        fit_eligibility,
        reliability_status="partial",
    ) == {
        "status": "unavailable",
        "reason": "LAB-04_latent_state_reliability_incomplete",
        "recovery_status": "passed",
        "reliability_status": "partial",
    }
    assert service._scientific_state_estimates(fit_eligibility) == {
        "status": "eligible",
        "reason": None,
        "recovery_status": "passed",
        "interpretation_scope": (
            "unlabeled_two_state_baseline_under_frozen_HMM_recovery_contract_only"
        ),
        "model_selection_claim": "none",
        "promotion_claim": "none",
    }

    set_committed_value(
        held_out,
        "sample_eligibility_rules",
        {"time_points": {"operator": ">=", "value": 999.0}},
    )
    with pytest.raises(ValueError, match="changed frozen sample eligibility rules"):
        service._engine_recovery_binding(corpus.id, held_out.id, engine="hmm")


def test_semantic_window_sensitivities_use_frozen_boundaries_without_fallback(
    db_session: Session, tmp_path: Path
) -> None:
    messages = []
    for month in range(1, 7):
        for index in range(4):
            messages.append(
                {
                    "id": len(messages) + 1,
                    "type": "message",
                    "date": f"2025-{month:02d}-{index + 1:02d}T10:00:00+00:00",
                    "from": "Анна" if index % 2 == 0 else "Борис",
                    "from_id": "anna" if index % 2 == 0 else "boris",
                    "text": "общий сигнал",
                }
            )
    path = tmp_path / "semantic-sensitivities.json"
    path.write_text(
        json.dumps(
            {
                "id": "semantic-sensitivities",
                "name": "Semantic sensitivities",
                "messages": messages,
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    corpus = Corpus(name="Semantic sensitivities", language="ru", privacy_policy="LOCAL_ONLY")
    db_session.add(corpus)
    db_session.commit()
    with path.open("rb") as source:
        stored = ContentAddressedStore(tmp_path / "objects-sensitivities").put_stream(source)
    ImportService(db_session).import_object(
        corpus, stored, path.name, "application/json", "telegram"
    )

    service = SemanticStateService(db_session)
    sensitivity = {
        "rolling_window_months": 2,
        "occurrence_balanced_target_occurrences": 4,
    }
    artifact = service.build(corpus.id, window_sensitivity=sensitivity)
    repeated = service.build(corpus.id, window_sensitivity=sensitivity)
    changed = service.build(
        corpus.id,
        window_sensitivity={
            "rolling_window_months": 3,
            "occurrence_balanced_target_occurrences": 4,
        },
    )
    with_incomplete_tail = service.build(
        corpus.id,
        window_sensitivity={"occurrence_balanced_target_occurrences": 5},
    )
    assert repeated.id == artifact.id
    assert changed.id != artifact.id

    semantic = artifact.payload["semantic_change"]
    boundary_family = semantic["boundary_family"]
    assert boundary_family["members"]["rolling_calendar_windows"]["window_width_months"] == 2
    assert boundary_family["members"]["occurrence_balanced_windows"][
        "target_occurrences_per_window"
    ] == 4
    assert boundary_family["automatic_fallback"] is False
    assert boundary_family["outcome_dependent_selection"] == "forbidden"
    run = db_session.get(AnalysisRun, artifact.run_id)
    assert run is not None
    assert run.configuration["semantic_window_family"] == boundary_family

    family_artifact = artifact.payload["specification_family_artifact"]
    family = db_session.get(SpecificationFamily, family_artifact["id"])
    assert family is not None
    assert all(member["analysis_run_id"] == artifact.run_id for member in family.members)
    assert family.selection_policy["automatic_fallback"] is False
    assert family.selection_policy["boundary_family_hash"] == boundary_family["content_hash"]

    quarter = semantic["sensitivity_specifications"]["calendar_quarters"]
    assert quarter["status"] == "available"
    assert len(quarter["window_inventory"]) == 2
    assert len(quarter["comparisons"]) == 1
    assert quarter["construction_frozen_before_effect_evaluation"] is True
    assert quarter["boundary_selection_uses_effect"] is False

    rolling = semantic["sensitivity_specifications"]["rolling_calendar_windows"]
    assert rolling["status"] == "available"
    assert rolling["rolling_width_months"] == 2
    assert len(rolling["window_inventory"]) == 5
    assert len(rolling["comparisons"]) == 4
    assert rolling["comparisons"][0]["boundary_overlap"]["months"] == ["2025-02"]
    assert rolling["comparisons"][0]["boundary_overlap"]["message_count"] == 4
    assert rolling["realized_boundary_manifest_hash"]

    balanced = semantic["sensitivity_specifications"]["occurrence_balanced_windows"]
    assert balanced["status"] == "available"
    assert balanced["target_occurrences_per_window"] == 4
    assert balanced["predictive_use"] == "forbidden"
    assert balanced["realized_boundary_manifest_hash"]
    assert balanced["comparisons"]
    for comparison in balanced["comparisons"]:
        assert comparison["target_term"]
        surfaced_terms = comparison["terms"] + comparison["unavailable_terms"]
        assert {item["term"] for item in surfaced_terms} <= {comparison["target_term"]}
        assert comparison["boundary_target_occurrences"] == 4

    tail_balanced = with_incomplete_tail.payload["semantic_change"][
        "sensitivity_specifications"
    ]["occurrence_balanced_windows"]
    assert any(window["target_met"] is False for window in tail_balanced["window_inventory"])
    assert all(
        comparison["left"]["target_met"] and comparison["right"]["target_met"]
        for comparison in tail_balanced["comparisons"]
    )

    with pytest.raises(ValueError, match="rolling_window_months"):
        service.build(corpus.id, window_sensitivity={"rolling_window_months": 1})


def test_predictive_semantic_state_is_prefix_invariant_after_future_append(
    db_session: Session, tmp_path: Path
) -> None:
    corpus = Corpus(name="Predictive semantic", language="ru", privacy_policy="LOCAL_ONLY")
    db_session.add(corpus)
    db_session.commit()

    prefix_messages = []
    for month in range(1, 9):
        for index in range(2):
            prefix_messages.append(
                {
                    "id": len(prefix_messages) + 1,
                    "type": "message",
                    "date": f"2025-{month:02d}-{index + 1:02d}T10:00:00+00:00",
                    "from": "Анна" if index == 0 else "Борис",
                    "from_id": "anna" if index == 0 else "boris",
                    "text": (
                        "сервер релиз ошибка команда почему"
                        if month <= 4
                        else "модель данные обучение команда результат"
                    ),
                }
            )

    def import_version(messages: list[dict], name: str) -> None:
        path = tmp_path / name
        path.write_text(
            json.dumps(
                {"id": "predictive-semantic", "name": "Predictive semantic", "messages": messages},
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        with path.open("rb") as source:
            stored = ContentAddressedStore(tmp_path / "objects-prefix").put_stream(source)
        ImportService(db_session).import_object(
            corpus, stored, path.name, "application/json", "telegram"
        )

    prediction_time = datetime(2025, 8, 31, 23, 59, tzinfo=UTC)
    import_version(prefix_messages, "semantic-prefix.json")
    first = SemanticStateService(db_session).build(
        corpus.id,
        prediction_time=prediction_time,
        window_sensitivity={"occurrence_balanced_target_occurrences": 4},
    ).payload

    future_messages = [
        *prefix_messages,
        {
            "id": len(prefix_messages) + 1,
            "type": "message",
            "date": "2025-09-01T10:00:00+00:00",
            "from": "Анна",
            "from_id": "anna",
            "text": "совершенно новая будущая тема финансы бюджет",
        },
        {
            "id": len(prefix_messages) + 2,
            "type": "message",
            "date": "2025-10-01T10:00:00+00:00",
            "from": "Борис",
            "from_id": "boris",
            "text": "будущие слова не должны менять прошлый fit",
        },
    ]
    import_version(future_messages, "semantic-appended.json")
    second = SemanticStateService(db_session).build(
        corpus.id,
        prediction_time=prediction_time,
        window_sensitivity={"occurrence_balanced_target_occurrences": 4},
    ).payload

    assert first["temporal_scope"]["mode"] == "PREDICTIVE_AS_OF"
    assert first["temporal_scope"]["fit_availability_status"] == "KNOWN"
    assert first["temporal_scope"]["computed_at"] is not None
    assert without_computed_at(first["temporal_scope"]) == without_computed_at(
        second["temporal_scope"]
    )
    assert without_computed_at(first["topic_challengers"]) == without_computed_at(
        second["topic_challengers"]
    )
    assert without_computed_at(first["semantic_change"]) == without_computed_at(
        second["semantic_change"]
    )
    occurrence_sensitivity = first["semantic_change"]["sensitivity_specifications"][
        "occurrence_balanced_windows"
    ]
    assert occurrence_sensitivity["status"] == "unavailable"
    assert occurrence_sensitivity["reason"] == (
        "retrospective_occurrence_balancing_not_admitted_for_predictive_as_of"
    )
    assert without_computed_at(first["change_points"]) == without_computed_at(
        second["change_points"]
    )
    assert without_computed_at(first["conversation_states"]) == without_computed_at(
        second["conversation_states"]
    )
    assert first["conversation_states"]["inference_mode"] == (
        "FORWARD_FILTER_AT_PREDICTION_TIME"
    )
    assert first["conversation_states"]["predictive_eligible"] is True
    assert len(first["conversation_states"]["sequence"]) == 1
    assert first["conversation_states"]["reliability"]["held_out_policy"][
        "future_rows_allowed_in_fit"
    ] is False


def test_predictive_semantic_state_blocks_unknown_revision_availability(
    db_session: Session, tmp_path: Path
) -> None:
    corpus = Corpus(name="WhatsApp predictive", language="ru", privacy_policy="LOCAL_ONLY")
    db_session.add(corpus)
    db_session.commit()
    path = tmp_path / "predictive-whatsapp.txt"
    path.write_text(
        "[01/01/2025, 10:00] Anna: Исторический текст\n",
        encoding="utf-8",
    )
    with path.open("rb") as source:
        stored = ContentAddressedStore(tmp_path / "objects-whatsapp").put_stream(source)
    ImportService(db_session).import_object(
        corpus, stored, path.name, "text/plain", "whatsapp"
    )

    retrospective = SemanticStateService(db_session).build(corpus.id).payload

    assert retrospective["temporal_scope"]["mode"] == "RETROSPECTIVE_SNAPSHOT"
    assert retrospective["temporal_scope"]["input_availability_status"] == "UNKNOWN"
    assert retrospective["temporal_scope"]["fit_availability_status"] == "UNKNOWN"
    assert retrospective["temporal_scope"]["max_input_available_at"] is None
    assert retrospective["temporal_scope"]["retrospective_observed_by"] is not None
    assert retrospective["temporal_scope"]["predictive_eligible"] is False

    with pytest.raises(ValueError, match="unknown revision availability"):
        SemanticStateService(db_session).build(
            corpus.id,
            prediction_time=datetime(2025, 1, 2, tzinfo=UTC),
        )


def test_topic_reliability_resamples_conversation_blocks_and_aligns_topics() -> None:
    documents = [
        "сервер релиз ошибка команда",
        "сервер релиз деплой команда",
        "сервер ошибка инфраструктура команда",
        "модель данные обучение команда",
        "модель данные признаки команда",
        "модель обучение качество команда",
        "сервер релиз мониторинг команда",
        "сервер ошибка логирование команда",
        "модель данные валидация команда",
        "модель обучение эксперимент команда",
        "сервер деплой инфраструктура команда",
        "модель признаки качество команда",
    ]
    months = [f"2025-{index + 1:02d}" for index in range(len(documents))]
    conversation_ids = [
        "conversation-a",
        "conversation-a",
        "conversation-a",
        "conversation-b",
        "conversation-b",
        "conversation-b",
        "conversation-c",
        "conversation-c",
        "conversation-c",
        "conversation-d",
        "conversation-d",
        "conversation-d",
    ]

    result = SemanticStateService._topic_challengers(
        documents,
        months,
        conversation_ids,
    )
    report = result["reliability"]

    assert report["schema"] == "hetaira.topic-reliability-report.v2"
    assert report["scientific_status"] == "diagnostic_only"
    assert report["bootstrap_stability"]["resampling_unit"] == "conversation"
    assert report["bootstrap_stability"]["status"] == "available"
    assert report["bootstrap_stability"]["unique_resampling_units"] == 4
    assert report["topic_count_sensitivity"]["status"] == "available"
    assert report["preprocessing_sensitivity"]["status"] == "available"
    assert report["method_disagreement"]["status"] == "available"
    assert report["method_disagreement"]["methods"] == ["nmf", "lda"]
    assert report["method_disagreement"]["interpretation"] == (
        "cross_method_disagreement_is_uncertainty"
    )
    assert report["coverage"]["successful_fits"] > 0
    assert report["coverage"]["successful_fits"] <= report["coverage"]["requested_fits"]
    for method in ("nmf", "lda"):
        stability = report["seed_stability"][method]
        assert stability["status"] == "available"
        assert 0 <= stability["mean_document_assignment_agreement"] <= 1
        assert 0 <= stability["mean_top_term_jaccard"] <= 1
        bootstrap = report["bootstrap_stability"]["methods"][method]
        assert bootstrap["successful_draws"] > 0
        assert -1 <= bootstrap["mean_adjusted_rand_index"] <= 1


def test_topic_reliability_preserves_baseline_fit_failures(monkeypatch: pytest.MonkeyPatch) -> None:
    documents = [
        "сервер релиз ошибка команда",
        "сервер релиз деплой команда",
        "сервер ошибка инфраструктура команда",
        "модель данные обучение команда",
        "модель данные признаки команда",
        "модель обучение качество команда",
    ]
    months = [f"2025-{index + 1:02d}" for index in range(len(documents))]
    original = SemanticStateService._fit_topic_method

    def fail_lda_baseline(*args, **kwargs):
        if kwargs.get("method") == "lda" and kwargs.get("random_state") == 42:
            return {"status": "unavailable", "reason": "forced_baseline_failure"}
        return original(*args, **kwargs)

    monkeypatch.setattr(
        SemanticStateService,
        "_fit_topic_method",
        staticmethod(fail_lda_baseline),
    )

    result = SemanticStateService._topic_challengers(
        documents,
        months,
        ["conversation-a"] * 3 + ["conversation-b"] * 3,
    )
    report = result["reliability"]

    assert result["agreement"] is None
    assert report["status"] == "partial"
    assert report["coverage"] == {
        "requested_fits": 2,
        "successful_fits": 1,
        "failed_or_unavailable_fits": 1,
    }
    assert report["failures"] == [
        {
            "section": "baseline",
            "method": "lda",
            "reason": "forced_baseline_failure",
        }
    ]
    assert report["method_disagreement"] == {
        "status": "unavailable",
        "reason": "one_or_more_baseline_topic_fits_unavailable",
    }


def test_search_aware_change_point_test_allows_no_change_and_withholds_gaps() -> None:
    labels = [f"t{index:02d}" for index in range(16)]

    stationary = SemanticStateService._search_aware_change_point_test(
        [10.0] * 16,
        labels,
        requested_draws=199,
        seed=42,
    )
    assert stationary["status"] == "available"
    assert stationary["raw_p"] == 1.0
    assert stationary["observed"]["absolute_mean_shift"] == 0.0
    assert stationary["null"]["search_aware"] is True
    assert stationary["minimum_segment_length"] == 2

    shifted = SemanticStateService._search_aware_change_point_test(
        [0.0] * 8 + [10.0] * 8,
        labels,
        requested_draws=399,
        seed=42,
    )
    assert shifted["status"] == "available"
    assert shifted["observed"]["month"] == "t08"
    assert shifted["observed"]["absolute_mean_shift"] == 10.0
    assert shifted["raw_p"] < 0.05
    assert shifted["location_uncertainty"]["status"] == "available"

    gapped_values: list[float | None] = [0.0] * 7 + [None] + [10.0] * 8
    gapped = SemanticStateService._search_aware_change_point_test(
        gapped_values,
        labels,
        requested_draws=199,
        seed=42,
    )
    assert gapped == {
        "status": "unavailable",
        "reason": "calendar_gap_or_unobserved_month_in_series",
        "minimum_segment_length": 2,
    }


def test_latent_state_reliability_compares_baseline_challengers_and_posteriors() -> None:
    observations = []
    feature_names = (
        "message_count",
        "question_rate",
        "reply_rate",
        "participant_entropy",
        "mean_length",
    )
    for index in range(30):
        state_shift = -1.5 if index < 15 else 1.5
        observations.append(
            {
                "month": f"t{index:02d}",
                **{
                    feature: state_shift + ((index + offset) % 5) * 0.08
                    for offset, feature in enumerate(feature_names)
                },
            }
        )

    report = SemanticStateService._state_reliability_report(observations)

    assert report["schema"] == "hetaira.latent-state-reliability.v1"
    assert report["status"] == "available"
    assert report["scientific_state_estimates"] == {
        "status": "unavailable",
        "reason": "LAB-01_recovery_contract_not_evaluated",
    }
    assert report["held_out_policy"]["status"] == "available"
    assert set(report["models"]) == {"1", "2", "3"}
    assert report["models"]["1"]["role"] == "no_latent_structure_baseline"
    for state_count in (1, 2, 3):
        model = report["models"][str(state_count)]
        assert model["status"] == "available"
        assert model["state_count"] == state_count
        assert len(model["posterior_probabilities"]) == len(observations)
        assert all(
            abs(sum(point["probabilities"].values()) - 1.0) < 1e-8
            for point in model["posterior_probabilities"]
        )
        assert sum(model["occupancy"].values()) == len(observations)
        assert model["information_criteria"]["aic"] is not None
        assert model["information_criteria"]["bic"] is not None
        assert model["held_out_likelihood"]["status"] == "available"
        assert model["held_out_likelihood"]["fit_scope"] == "chronological_training_prefix"
        if state_count > 1:
            assert len(model["initializations"]) >= 3
            assert model["states_are_unlabeled"] is True
            assert model["bootstrap_stability"]["status"] == "available"
            assert model["bootstrap_stability"]["successful_draws"] > 0
            assert 0 <= model["bootstrap_stability"]["mean_aligned_assignment_agreement"] <= 1


def test_latent_state_reliability_withholds_short_histories() -> None:
    observations = [
        {
            "month": f"t{index:02d}",
            "message_count": float(index),
            "question_rate": float(index),
            "reply_rate": float(index),
            "participant_entropy": float(index),
            "mean_length": float(index),
        }
        for index in range(5)
    ]

    report = SemanticStateService._state_reliability_report(observations)

    assert report["status"] == "unavailable"
    assert report["reason"] == "fewer_than_6_time_points"
    assert report["scientific_state_estimates"]["status"] == "unavailable"


def test_latent_state_reliability_withholds_degenerate_latent_challengers() -> None:
    observations = [
        {
            "month": f"t{index:02d}",
            "message_count": 1.0,
            "question_rate": 0.0,
            "reply_rate": 0.0,
            "participant_entropy": 0.0,
            "mean_length": 10.0,
        }
        for index in range(12)
    ]

    report = SemanticStateService._state_reliability_report(observations)

    assert report["status"] == "partial"
    assert report["models"]["1"]["status"] == "available"
    for state_count in (2, 3):
        model = report["models"][str(state_count)]
        assert model["status"] == "unavailable"
        assert model["reason"] == "insufficient_feature_variation_for_latent_state_challenger"
    assert report["scientific_state_estimates"]["status"] == "unavailable"

import json
import math
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from scipy.stats import CensoredData, ecdf
from sqlalchemy import select
from sqlalchemy.orm import Session

from prometheus_observatory.analyzer import DeterministicAnalyzer
from prometheus_observatory.conversation_graph import ConversationGraphService
from prometheus_observatory.importers import ImportService
from prometheus_observatory.interaction_dynamics import (
    SURVIVAL_DEFINITION,
    InteractionDynamicsService,
)
from prometheus_observatory.models import (
    AnalysisRun,
    Corpus,
    DerivationEdge,
    MeasurementResult,
)
from prometheus_observatory.object_store import ContentAddressedStore
from prometheus_observatory.populations import (
    PopulationManifestService,
    PopulationMember,
)

FIXTURE = Path(__file__).parent / "fixtures" / "telegram.json"


def test_receiver_choice_converged_fit_remains_diagnostic_until_recovery_validation() -> None:
    participants = ["a", "b", "c", "d"]
    start = datetime(2026, 1, 1, tzinfo=UTC)
    events = []
    risk_sets = {}
    for index in range(36):
        sender = participants[index % len(participants)]
        receiver = participants[(index * 3 + index // 4 + 1) % len(participants)]
        if receiver == sender:
            receiver = participants[(participants.index(sender) + 1) % len(participants)]
        message_id = f"message-{index}"
        event_at = start + timedelta(hours=index)
        events.append(
            {
                "source": {
                    "id": message_id,
                    "conversation_id": "conversation-1",
                    "sent_at": event_at,
                    "sender_id": sender,
                },
                "target": {
                    "id": f"target-{index}",
                    "conversation_id": "conversation-1",
                    "sent_at": event_at - timedelta(minutes=10),
                    "sender_id": receiver,
                },
            }
        )
        eligible_receivers = [item for item in participants if item != sender]
        risk_sets[message_id] = SimpleNamespace(
            id=f"risk-set-{index}",
            eligible_receiver_ids=eligible_receivers,
            observed_receiver_mismatch=False,
            exclusion_reason=None,
        )
    opportunity_set = SimpleNamespace(
        id="opportunity-set",
        content_hash="content-hash",
        policy="test-policy",
        policy_version="test-policy-v1",
        configuration={},
        risk_set_count=len(events),
        choice_informative_count=len(events),
        observed_receiver_mismatch_count=0,
    )

    result = InteractionDynamicsService._relational_event(
        None,
        {},
        events,
        opportunity_set,
        risk_sets,
    )

    assert result["status"] == "available"
    assert result["estimate"]["converged"] is True
    assert result["fit_eligibility"]["optimization"]["status"] == "converged"
    assert result["fit_eligibility"]["parameter_count"]["count"] == 4
    assert result["fit_eligibility"]["identifiability"][0]["status"] == "passed"
    assert all(
        item["status"] == "passed" for item in result["fit_eligibility"]["variation"]
    )
    assert result["fit_eligibility"]["scientific_eligibility"] == {
        "status": "diagnostic_only",
        "reason": "LAB-01_recovery_contract_not_evaluated",
        "blocking_checks": [],
    }


def test_kaplan_meier_greenwood_matches_scipy_log_log_reference() -> None:
    observations = [(1.0, True), (2.0, True), (3.0, False), (4.0, True), (4.0, False)]

    curve = InteractionDynamicsService._kaplan_meier(observations)
    reference = ecdf(CensoredData(uncensored=[1.0, 2.0, 4.0], right=[3.0, 4.0]))
    reference_interval = reference.sf.confidence_interval(
        confidence_level=0.95,
        method="log-log",
    )

    assert [point["minutes"] for point in curve] == reference.sf.quantiles.tolist()
    assert [point["survival"] for point in curve] == pytest.approx(
        reference.sf.probabilities.tolist()
    )
    assert [point["lower"] for point in curve] == pytest.approx(
        reference_interval.low.probabilities.tolist()
    )
    assert [point["upper"] for point in curve] == pytest.approx(
        reference_interval.high.probabilities.tolist()
    )
    assert all(point["variance"] is not None for point in curve)
    assert all(point["interval_status"] == "available" for point in curve)


def test_kaplan_meier_log_log_boundaries_are_explicitly_unavailable() -> None:
    all_censored = InteractionDynamicsService._kaplan_meier([(1.0, False), (2.0, False)])
    reaches_zero = InteractionDynamicsService._kaplan_meier([(1.0, True), (2.0, True)])
    empty_summary = InteractionDynamicsService._survival_summary([])
    censored_summary = InteractionDynamicsService._survival_summary(
        [(1.0, False), (2.0, False)]
    )
    attained_summary = InteractionDynamicsService._survival_summary(
        [(1.0, True), (2.0, True)]
    )

    assert all(point["survival"] == 1 for point in all_censored)
    assert all(point["variance"] == 0 for point in all_censored)
    assert all(point["lower"] is None and point["upper"] is None for point in all_censored)
    assert all(
        point["interval_reason"] == "log_log_interval_undefined_at_survival_one"
        for point in all_censored
    )
    assert reaches_zero[-1]["survival"] == 0
    assert reaches_zero[-1]["variance"] is None
    assert reaches_zero[-1]["lower"] is None
    assert reaches_zero[-1]["upper"] is None
    assert reaches_zero[-1]["interval_reason"] == "greenwood_undefined_at_survival_zero"
    assert not any(
        isinstance(value, float) and math.isnan(value)
        for point in [*all_censored, *reaches_zero]
        for value in point.values()
    )
    assert empty_summary["estimate"]["median_minutes"] is None
    assert empty_summary["estimate"]["median_status"] == "unavailable"
    assert empty_summary["estimate"]["median_reason"] == "empty_eligible_population"
    assert censored_summary["estimate"]["median_minutes"] is None
    assert censored_summary["estimate"]["median_status"] == "unavailable"
    assert censored_summary["estimate"]["median_reason"] == "survival_did_not_reach_half"
    assert attained_summary["estimate"]["median_minutes"] == 1.0
    assert attained_summary["estimate"]["median_status"] == "available"
    assert attained_summary["estimate"]["median_reason"] is None


def test_clustered_survival_sensitivity_resamples_frozen_episode_clusters() -> None:
    observations = [
        {
            "conversation_id": "conversation-1",
            "episode_id": "episode-1",
            "duration": 1.0,
            "observed": True,
        },
        {
            "conversation_id": "conversation-1",
            "episode_id": "episode-1",
            "duration": 5.0,
            "observed": False,
        },
        {
            "conversation_id": "conversation-1",
            "episode_id": "episode-2",
            "duration": 3.0,
            "observed": True,
        },
        {
            "conversation_id": "conversation-1",
            "episode_id": "episode-2",
            "duration": 7.0,
            "observed": False,
        },
    ]

    first = InteractionDynamicsService._clustered_survival_sensitivity(
        observations,
        segmentation_run_id="segmentation-run",
        segmentation_fingerprint="segmentation-fingerprint",
    )
    repeated = InteractionDynamicsService._clustered_survival_sensitivity(
        observations,
        segmentation_run_id="segmentation-run",
        segmentation_fingerprint="segmentation-fingerprint",
    )

    assert first == repeated
    assert first["method"] == "episode_cluster_bootstrap_percentile"
    assert first["status"] == "available"
    assert first["cluster_design"] == {
        "segmentation_run_id": "segmentation-run",
        "segmentation_fingerprint": "segmentation-fingerprint",
        "unit": "frozen_segmentation_episode_within_conversation",
        "conversation_count": 1,
        "episode_cluster_count": 2,
        "clustered_sample_size": 4,
        "bootstrap_repetitions": 1000,
        "seed": 73129,
        "resampling_policy": "sample_episode_clusters_with_replacement_within_conversation",
    }
    assert first["missingness"] == {
        "eligible_observations_without_episode_membership": 0
    }
    assert first["available_curve_point_count"] >= 1
    assert any(
        point["interval_status"] == "available"
        and 0 <= point["lower"] <= point["upper"] <= 1
        for point in first["survival_curve"]
    )
    assert first["interpretation"] == (
        "dependence_sensitivity_separate_from_primary_greenwood_log_log_intervals"
    )


def test_clustered_survival_sensitivity_refuses_single_cluster_precision() -> None:
    result = InteractionDynamicsService._clustered_survival_sensitivity(
        [
            {
                "conversation_id": "conversation-1",
                "episode_id": "episode-1",
                "duration": 1.0,
                "observed": True,
            }
        ],
        segmentation_run_id="segmentation-run",
        segmentation_fingerprint="segmentation-fingerprint",
    )

    assert result["status"] == "unavailable"
    assert result["reason"] == "fewer_than_2_episode_clusters"
    assert result["survival_curve"] == []
    assert result["median"]["status"] == "unavailable"


def test_clustered_survival_sensitivity_refuses_incomplete_episode_membership() -> None:
    result = InteractionDynamicsService._clustered_survival_sensitivity(
        [
            {
                "conversation_id": "conversation-1",
                "episode_id": "episode-1",
                "duration": 1.0,
                "observed": True,
            },
            {
                "conversation_id": "conversation-1",
                "episode_id": None,
                "duration": 2.0,
                "observed": False,
            },
        ],
        segmentation_run_id="segmentation-run",
        segmentation_fingerprint="segmentation-fingerprint",
    )

    assert result["status"] == "unavailable"
    assert result["reason"] == "incomplete_episode_cluster_membership"
    assert result["missingness"] == {
        "eligible_observations_without_episode_membership": 1
    }
    assert result["survival_curve"] == []


def test_interaction_dynamics_reports_units_controls_censoring_and_missingness(
    db_session: Session, tmp_path: Path
) -> None:
    corpus = Corpus(name="Dynamics", language="ru", privacy_policy="LOCAL_ONLY")
    db_session.add(corpus)
    db_session.commit()
    with FIXTURE.open("rb") as source:
        stored = ContentAddressedStore(tmp_path / "objects").put_stream(source)
    ImportService(db_session).import_object(
        corpus, stored, FIXTURE.name, "application/json", "telegram"
    )

    population_store = ContentAddressedStore(tmp_path / "population-objects")
    service = InteractionDynamicsService(db_session, population_store=population_store)
    run = service.create(corpus.id)
    repeated = service.create(corpus.id)
    result = service.result(corpus.id, run_id=run.id)

    event_population_id = run.configuration["event_population_manifest"]["id"]
    legacy_messages = service._messages(run.snapshot_id)
    legacy_events = service._events(run.snapshot_id, legacy_messages)
    event_members = [
        PopulationMember(
            object_type="response_relation",
            object_id=event["relation_id"],
            conversation_id=event["source"]["conversation_id"],
        )
        for event in legacy_events
    ]
    population_service = PopulationManifestService(db_session, population_store)
    event_comparison = population_service.compare_membership(
        event_population_id,
        event_members,
        page_size=1,
    )
    assert event_comparison["matches"] is True
    assert population_service.verify_integrity(event_population_id)["matches"] is True
    measurement_population_edges = list(
        db_session.scalars(
            select(DerivationEdge).where(
                DerivationEdge.run_id == run.id,
                DerivationEdge.target_type == "measurement",
                DerivationEdge.relation == "USES_POPULATION_MANIFEST",
            )
        )
    )
    assert len(measurement_population_edges) == 4
    assert {
        (edge.source_type, edge.source_id) for edge in measurement_population_edges
    } == {("population_manifest", event_population_id)}
    assert db_session.scalar(
        select(DerivationEdge).where(
            DerivationEdge.run_id == run.id,
            DerivationEdge.relation == "USES_EXPLICIT_REPLY_EVENT",
        )
    ) is None

    assert run.status == "completed"
    assert repeated.id == run.id
    assert run.configuration["temporal_scope"]["fit_availability_status"] == "NOT_APPLICABLE"
    assert run.configuration["snapshot_fit_temporal_scope"]["fit_availability_status"] == "KNOWN"
    assert run.configuration["temporal_scope"]["predictive_eligible"] is False
    coordination = result["measurements"]["directional-coordination@0.3.0"]
    assert coordination["temporal_scope"] == run.configuration["temporal_scope"]
    assert coordination["denominator"] == 1
    assert coordination["sample_size"] == 0
    assert coordination["missingness"]["no_prior_responder_baseline"] == 1
    assert coordination["controls"] == [
        "responder_strict_prior_conversation_baseline",
        "equal_timestamp_messages_excluded_from_prior_history",
        "ordered_pair",
        "immediately_replied_message",
        "matched_nonresponse_strictly_before_target",
        "matched_nonresponse_excludes_explicit_reply_sources",
        "frozen_episode_cluster_bootstrap",
    ]
    assert coordination["uncertainty"]["reason"] == "empty_eligible_population"
    assert coordination["matching"]["topic_dependency"]["reason"] == (
        "pinned_as_of_topic_annotation_dependency_not_available"
    )
    retrospective = result["measurements"]["retrospective-whole-snapshot-coordination@0.1.0"]
    assert retrospective["temporal_scope"] == run.configuration["temporal_scope"]
    assert retrospective["retrospective"] is True
    assert retrospective["uses_future_data_relative_to_event"] is True
    assert retrospective["baseline_includes_evaluated_reply"] is True
    assert retrospective["baseline_may_include_post_event_messages"] is True
    assert retrospective["uncertainty"] == {
        "status": "unavailable",
        "method": None,
        "reason": "legacy_retrospective_artifact_no_inferential_interval",
    }
    survival = result["measurements"][SURVIVAL_DEFINITION]
    assert survival["temporal_scope"] == run.configuration["temporal_scope"]
    assert survival["numerator"] == 0
    assert survival["denominator"] == 1
    assert survival["response_opportunity_denominator"] == 1
    assert survival["missingness"]["messages_without_response_opportunity"] == 1
    assert survival["estimate"]["survival_curve"]
    assert survival["estimate"]["median_minutes"] is None
    assert survival["estimate"]["median_status"] == "unavailable"
    assert survival["estimate"]["median_reason"] == "survival_did_not_reach_half"
    assert survival["uncertainty"] == {
        "status": "unavailable",
        "method": "greenwood_log_log_pointwise",
        "confidence_level": 0.95,
        "reason": "no_interior_survival_probability_for_log_log_interval",
    }
    point = survival["estimate"]["survival_curve"][0]
    assert point["variance"] == 0
    assert point["lower"] is None
    assert point["upper"] is None
    assert point["interval_reason"] == "log_log_interval_undefined_at_survival_one"
    assert survival["censoring"]["source"] == "ObservationWindow.censor_at"
    assert survival["censoring"]["censor_bases"] == ["LAST_OBSERVED_EVENT_CONSERVATIVE"]
    assert survival["censoring"]["observation_window_ids"]
    assert survival["population_policy"]["time_unit"] == "minutes"
    assert survival["population_policy"]["self_reply_policy"] == (
        "excluded_from_interpersonal_estimand"
    )
    sensitivity = survival["sensitivity"]["clustered_episode_or_conversation_bootstrap"]
    assert sensitivity["method"] == "episode_cluster_bootstrap_percentile"
    assert sensitivity["cluster_design"]["segmentation_run_id"] == run.configuration[
        "survival_segmentation_run_id"
    ]
    assert sensitivity["cluster_design"]["segmentation_fingerprint"] == run.configuration[
        "survival_segmentation_fingerprint"
    ]
    assert sensitivity["reason"] == "fewer_than_2_episode_clusters"
    populations = survival["populations"]
    assert populations["all_messages"]["status"] == "available"
    assert populations["all_messages"]["selected_count"] == 2
    assert populations["all_messages"]["population_count"] == 1
    assert populations["all_messages"]["exclusion_count"] == 1
    assert populations["all_messages"]["population_hash"]
    assert populations["all_messages"]["missingness"] == {"no_response_opportunity": 1}
    assert populations["questions"]["status"] == "available"
    assert populations["questions"]["selected_count"] == 0
    assert populations["questions"]["denominator"] == 0
    assert populations["questions"]["uncertainty"]["reason"] == "empty_eligible_population"
    assert populations["directly_addressed"]["status"] == "unavailable"
    assert populations["directly_addressed"]["reason"] == (
        "direct_addressee_annotation_dependency_not_available"
    )
    assert populations["proposals"]["status"] == "unavailable"
    assert populations["proposals"]["reason"] == "pinned_proposal_annotation_run_not_found"

    population_service = PopulationManifestService(db_session, population_store)
    all_members = population_service.page_members(populations["all_messages"]["manifest_id"])
    all_exclusions = population_service.page_exclusions(
        populations["all_messages"]["manifest_id"]
    )
    assert len(all_members["items"]) == 1
    assert all_members["items"][0]["object_type"] == "message_revision"
    assert all_members["items"][0]["revision_id"]
    assert [item["reason"] for item in all_exclusions["items"]] == [
        "no_response_opportunity"
    ]

    validity = result["validity_reports"][SURVIVAL_DEFINITION]
    assert validity["schema"] == "hetaira.validity-report.v1"
    assert validity["scientific_validity"] == "provisional"
    assert "no_interior_survival_probability_for_log_log_interval" in validity[
        "unavailable_reasons"
    ]
    relational = result["measurements"]["relational-event-choice@0.3.0"]
    assert relational["temporal_scope"] == run.configuration["snapshot_fit_temporal_scope"]
    assert relational["status"] == "unavailable"
    assert relational["causal_status"] == "associational"
    assert relational["uncertainty"]["reason"] == "fewer_than_10_informative_risk_sets"
    eligibility = relational["fit_eligibility"]
    assert eligibility["schema"] == "hetaira.fit-eligibility.v2"
    assert eligibility["computational_guard"]["status"] == "failed"
    assert eligibility["computational_guard"]["scientific_adequacy"] == "not_established"
    assert eligibility["optimization"]["status"] == "not_attempted"
    assert eligibility["recovery_eligibility"]["status"] == "unavailable"
    assert eligibility["scientific_eligibility"]["status"] == "unavailable"
    assert relational["missingness"]["uninformative_choice_set"] == 1
    assert relational["opportunity"]["opportunity_set_id"] == run.configuration[
        "opportunity_set_id"
    ]
    assert (
        len(
            list(
                db_session.scalars(
                    select(MeasurementResult).where(MeasurementResult.run_id == run.id)
                )
            )
        )
        == 4
    )


def test_receiver_choice_sensitivity_pins_candidate_policy_and_keeps_review_specs_unavailable(
    db_session: Session, tmp_path: Path
) -> None:
    corpus = Corpus(name="Dynamics sensitivity", language="ru", privacy_policy="LOCAL_ONLY")
    db_session.add(corpus)
    db_session.commit()
    with FIXTURE.open("rb") as source:
        stored = ContentAddressedStore(tmp_path / "objects-sensitivity").put_stream(source)
    ImportService(db_session).import_object(
        corpus, stored, FIXTURE.name, "application/json", "telegram"
    )
    graph_run = ConversationGraphService(db_session).create(corpus.id, include_encoder=False)
    assert graph_run.configuration["candidate_policy"]["proposal_eligibility"] == {
        "source_native_reply_target_takes_precedence": True,
        "inferred_rank": 1,
        "minimum_lexical_similarity": 0.15,
        "score_semantics": "operational_threshold_not_probability",
    }

    service = InteractionDynamicsService(
        db_session,
        population_store=ContentAddressedStore(tmp_path / "population-sensitivity"),
    )
    run = service.create(corpus.id)
    result = service.result(corpus.id, run_id=run.id)

    dependency = run.configuration["reply_uncertainty_dependency"]
    assert dependency["status"] == "resolved"
    assert dependency["run_id"] == graph_run.id
    assert dependency["run_fingerprint"] == graph_run.configuration["fingerprint"]
    sensitivity = result["measurements"]["relational-event-choice@0.3.0"][
        "measurement_sensitivity"
    ]
    assert sensitivity["status"] == "unavailable"
    assert sensitivity["reason"] == "explicit_native_receiver_choice_baseline_unavailable"
    by_spec = {item["specification_id"]: item for item in sensitivity["results"]}
    assert set(by_spec) == {
        "explicit_native_only",
        "reviewed_edges",
        "alternative_ranking_threshold",
        "disputed_endpoint_sensitivity",
    }
    assert by_spec["reviewed_edges"]["reason"] == (
        "endpoint_specific_review_contract_not_available"
    )
    assert by_spec["disputed_endpoint_sensitivity"]["reason"] == (
        "endpoint_specific_disputed_alternatives_not_available"
    )
    assert sensitivity["materiality_thresholds"] is None
    assert sensitivity["interpretation"] == "sensitivity_across_alternatives_not_posterior"
    assert sensitivity["pooling_policy"] == "none"


def test_response_survival_pins_proposal_population_before_cache_lookup(
    db_session: Session, tmp_path: Path
) -> None:
    payload = {
        "id": "proposal-survival",
        "name": "Proposal survival",
        "messages": [
            {
                "id": 1,
                "type": "message",
                "date": "2026-01-01T09:59:00+00:00",
                "from": "Борис",
                "from_id": "boris",
                "text": "Я на связи.",
            },
            {
                "id": 2,
                "type": "message",
                "date": "2026-01-01T10:00:00+00:00",
                "from": "Анна",
                "from_id": "anna",
                "text": "Давайте выберем второй вариант.",
            },
            {
                "id": 3,
                "type": "message",
                "date": "2026-01-01T10:01:00+00:00",
                "from": "Борис",
                "from_id": "boris",
                "reply_to_message_id": 2,
                "text": "Согласен.",
            },
        ],
    }
    path = tmp_path / "proposal-survival.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    corpus = Corpus(name="Proposal survival", language="ru", privacy_policy="LOCAL_ONLY")
    db_session.add(corpus)
    db_session.commit()
    with path.open("rb") as source:
        stored = ContentAddressedStore(tmp_path / "objects-proposal").put_stream(source)
    ImportService(db_session).import_object(
        corpus, stored, path.name, "application/json", "telegram"
    )

    population_store = ContentAddressedStore(tmp_path / "population-objects-proposal")
    service = InteractionDynamicsService(db_session, population_store=population_store)
    before_foundation = service.create(corpus.id)
    before = service.result(corpus.id, run_id=before_foundation.id)["measurements"][
        SURVIVAL_DEFINITION
    ]
    assert before["populations"]["proposals"]["reason"] == (
        "pinned_proposal_annotation_run_not_found"
    )

    foundation = DeterministicAnalyzer(db_session).analyze(corpus.id)
    after_foundation = service.create(corpus.id)
    assert after_foundation.id != before_foundation.id
    proposal_dependency = after_foundation.configuration["survival_population_dependencies"][
        "proposals"
    ]
    assert proposal_dependency["status"] == "resolved"
    assert proposal_dependency["run_id"] == foundation.id
    assert proposal_dependency["annotation_version"] == foundation.configuration["codebook"]

    after = service.result(corpus.id, run_id=after_foundation.id)["measurements"][
        SURVIVAL_DEFINITION
    ]
    proposals = after["populations"]["proposals"]
    assert proposals["status"] == "available"
    assert proposals["selector"] == "dialogue_act_label"
    assert proposals["selector_version"] == "foundation-dialogue-act-propose-v1"
    assert proposals["selected_count"] == 1
    assert proposals["population_count"] == 1
    assert proposals["exclusion_count"] == 0
    assert proposals["denominator"] == 1
    assert proposals["numerator"] == 1
    assert proposals["annotation_dependency"]["run_id"] == foundation.id
    assert proposals["annotation_dependency"]["annotation_label"] == "PROPOSE"

    population_service = PopulationManifestService(db_session, population_store)
    manifest = population_service.payload(proposals["manifest_id"])
    assert manifest["resolved_dependency_runs"] == {"proposal_annotations": foundation.id}
    assert manifest["selector"] == "dialogue_act_label"
    assert manifest["selector_version"] == "foundation-dialogue-act-propose-v1"
    proposal_message_id = next(
        message_id
        for message_id, message in service._messages(after_foundation.snapshot_id).items()
        if message["text"] == "Давайте выберем второй вариант."
    )
    assert population_service.page_members(proposals["manifest_id"])["items"] == [
        {
            "ordinal": 0,
            "object_type": "message_revision",
            "object_id": proposal_message_id,
            "revision_id": service._messages(after_foundation.snapshot_id)[proposal_message_id][
                "revision_id"
            ],
            "conversation_id": service._messages(after_foundation.snapshot_id)[proposal_message_id][
                "conversation_id"
            ],
        }
    ]


def test_response_survival_refuses_ambiguous_proposal_annotation_runs(
    db_session: Session, tmp_path: Path
) -> None:
    corpus = Corpus(name="Ambiguous proposals", language="ru", privacy_policy="LOCAL_ONLY")
    db_session.add(corpus)
    db_session.commit()
    with FIXTURE.open("rb") as source:
        stored = ContentAddressedStore(tmp_path / "objects-ambiguous").put_stream(source)
    ImportService(db_session).import_object(
        corpus, stored, FIXTURE.name, "application/json", "telegram"
    )
    foundation = DeterministicAnalyzer(db_session).analyze(corpus.id)
    duplicate = AnalysisRun(
        snapshot_id=foundation.snapshot_id,
        run_type="deterministic-foundation",
        status="completed",
        progress=1,
        configuration={"codebook": foundation.configuration["codebook"]},
    )
    db_session.add(duplicate)
    db_session.commit()

    service = InteractionDynamicsService(
        db_session,
        population_store=ContentAddressedStore(tmp_path / "population-objects-ambiguous"),
    )
    run = service.create(corpus.id)
    dependency = run.configuration["survival_population_dependencies"]["proposals"]
    assert dependency["status"] == "unavailable"
    assert dependency["reason"] == "proposal_annotation_run_resolves_ambiguously"
    assert dependency["candidate_run_ids"] == sorted([foundation.id, duplicate.id])
    proposals = service.result(corpus.id, run_id=run.id)["measurements"][
        SURVIVAL_DEFINITION
    ]["populations"]["proposals"]
    assert proposals["status"] == "unavailable"
    assert proposals["reason"] == "proposal_annotation_run_resolves_ambiguously"


def test_response_survival_requires_proposal_annotation_version(
    db_session: Session, tmp_path: Path
) -> None:
    corpus = Corpus(name="Unversioned proposals", language="ru", privacy_policy="LOCAL_ONLY")
    db_session.add(corpus)
    db_session.commit()
    with FIXTURE.open("rb") as source:
        stored = ContentAddressedStore(tmp_path / "objects-unversioned").put_stream(source)
    imported = ImportService(db_session).import_object(
        corpus, stored, FIXTURE.name, "application/json", "telegram"
    )
    foundation = AnalysisRun(
        snapshot_id=imported.snapshot_id,
        run_type="deterministic-foundation",
        status="completed",
        progress=1,
        configuration={},
    )
    db_session.add(foundation)
    db_session.commit()

    service = InteractionDynamicsService(
        db_session,
        population_store=ContentAddressedStore(tmp_path / "population-objects-unversioned"),
    )
    run = service.create(corpus.id)
    dependency = run.configuration["survival_population_dependencies"]["proposals"]
    assert dependency["status"] == "unavailable"
    assert dependency["reason"] == "proposal_annotation_version_not_recorded"
    assert dependency["run_id"] == foundation.id


def test_relational_fit_is_withheld_for_observed_receiver_outside_proxy_risk_set(
    db_session: Session, tmp_path: Path
) -> None:
    payload = {
        "id": "tie-mismatch",
        "name": "Tie mismatch",
        "messages": [
            {
                "id": 1,
                "type": "message",
                "date": "2026-01-01T10:00:00+00:00",
                "from": "A",
                "from_id": "a",
                "text": "first",
            },
            {
                "id": 2,
                "type": "message",
                "date": "2026-01-01T10:00:00+00:00",
                "from": "B",
                "from_id": "b",
                "reply_to_message_id": 1,
                "text": "same-time reply",
            },
        ],
    }
    path = tmp_path / "tie.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    corpus = Corpus(name="Tie", language="ru", privacy_policy="LOCAL_ONLY")
    db_session.add(corpus)
    db_session.commit()
    with path.open("rb") as source:
        stored = ContentAddressedStore(tmp_path / "objects-tie").put_stream(source)
    ImportService(db_session).import_object(
        corpus, stored, path.name, "application/json", "telegram"
    )

    service = InteractionDynamicsService(
        db_session,
        population_store=ContentAddressedStore(tmp_path / "population-objects-tie"),
    )
    run = service.create(corpus.id)
    relational = service.result(corpus.id, run_id=run.id)["measurements"][
        "relational-event-choice@0.3.0"
    ]

    assert relational["estimate"] == {}
    assert relational["uncertainty"]["reason"] == (
        "observed_receiver_outside_proxy_risk_set"
    )
    assert relational["missingness"]["observed_receiver_outside_proxy_risk_set"] == 1
    assert relational["opportunity"]["observed_receiver_mismatch_count"] == 1
    receiver_check = next(
        item
        for item in relational["fit_eligibility"]["identifiability"]
        if item["name"] == "observed_receivers_within_shared_risk_sets"
    )
    assert receiver_check["status"] == "failed"


def test_coordination_is_prefix_invariant_when_future_messages_are_appended(
    db_session: Session, tmp_path: Path
) -> None:
    corpus = Corpus(name="Prefix dynamics", language="ru", privacy_policy="LOCAL_ONLY")
    db_session.add(corpus)
    db_session.commit()

    prefix_messages = [
        {
            "id": 1,
            "type": "message",
            "date": "2026-01-01T09:59:00+00:00",
            "from": "B",
            "from_id": "b",
            "text": "коротко и спокойно",
        },
        {
            "id": 2,
            "type": "message",
            "date": "2026-01-01T10:00:00+00:00",
            "from": "A",
            "from_id": "a",
            "text": "ты согласен с этим решением?",
        },
        {
            "id": 3,
            "type": "message",
            "date": "2026-01-01T10:01:00+00:00",
            "from": "B",
            "from_id": "b",
            "reply_to_message_id": 2,
            "text": "да, согласен с этим решением!",
        },
    ]

    def import_version(messages: list[dict], name: str):
        path = tmp_path / name
        path.write_text(
            json.dumps(
                {"id": "prefix-dynamics", "name": "Prefix dynamics", "messages": messages}
            ),
            encoding="utf-8",
        )
        with path.open("rb") as source:
            stored = ContentAddressedStore(tmp_path / "objects-prefix").put_stream(source)
        return ImportService(db_session).import_object(
            corpus, stored, path.name, "application/json", "telegram"
        )

    first_import = import_version(prefix_messages, "prefix.json")
    service = InteractionDynamicsService(
        db_session,
        population_store=ContentAddressedStore(tmp_path / "population-objects-prefix"),
    )
    first_run = service.create(corpus.id)
    first = service.result(corpus.id, run_id=first_run.id)[
        "measurements"
    ]["directional-coordination@0.3.0"]
    first_retrospective = service.result(corpus.id, run_id=first_run.id)["measurements"][
        "retrospective-whole-snapshot-coordination@0.1.0"
    ]

    appended = [
        *prefix_messages,
        {
            "id": 4,
            "type": "message",
            "date": "2026-01-01T11:00:00+00:00",
            "from": "B",
            "from_id": "b",
            "text": "Я!!! ПИШУ!!! СОВСЕМ ИНАЧЕ??? 😃😃😃 и и и и и и",
        },
    ]
    second_import = import_version(appended, "appended.json")
    second_run = service.create(corpus.id)
    second = service.result(corpus.id, run_id=second_run.id)[
        "measurements"
    ]["directional-coordination@0.3.0"]
    second_retrospective = service.result(corpus.id, run_id=second_run.id)["measurements"][
        "retrospective-whole-snapshot-coordination@0.1.0"
    ]

    assert first_import.snapshot_id != second_import.snapshot_id
    assert first["sample_size"] == 1
    assert second["sample_size"] == 1
    assert first["estimate"] == second["estimate"]
    assert first["missingness"] == second["missingness"]
    assert first["estimate"][0]["lower"] is None
    assert first["estimate"][0]["upper"] is None
    assert first["estimate"][0]["interval_status"] == "unavailable"
    assert first["estimate"][0]["interval_reason"] == "fewer_than_2_episode_clusters"
    assert first["uncertainty"]["reason"] == "no_dyad_has_sufficient_episode_clusters"
    assert first_retrospective["uses_future_data_relative_to_event"] is True
    assert first_retrospective["estimate"] != second_retrospective["estimate"]
    assert first_retrospective["estimate"][0]["interval_status"] == "unavailable"
    assert first_retrospective["estimate"][0]["lower"] is None
    assert first_retrospective["estimate"][0]["upper"] is None


def test_coordination_reports_why_a_pre_event_control_cannot_be_matched() -> None:
    target_at = datetime(2026, 1, 1, 10, 0, tzinfo=UTC)
    target = {
        "id": "target",
        "conversation_id": "conversation",
        "sender_id": "a",
        "sent_at": target_at,
        "text": "Какой вариант выберем?",
    }
    messages = {
        "candidate": {
            "id": "candidate",
            "conversation_id": "conversation",
            "sender_id": "b",
            "sent_at": target_at - timedelta(minutes=1),
            "text": "Это утверждение.",
        },
        "target": target,
    }

    matched, reason = InteractionDynamicsService._matched_nonresponse(
        messages,
        target=target,
        responder_id="b",
        explicit_reply_source_ids=set(),
        dialogue_acts={
            "target": frozenset({"QUESTION"}),
            "candidate": frozenset({"STATEMENT"}),
        },
        dialogue_act_dependency={"status": "resolved"},
    )

    assert matched is None
    assert reason == "no_pre_event_dialogue_act_match"


def test_coordination_matches_pre_target_controls_and_bootstraps_complete_episodes(
    db_session: Session, tmp_path: Path
) -> None:
    payload = {
        "id": "coordination-clusters",
        "name": "Coordination clusters",
        "messages": [
            {
                "id": 1,
                "type": "message",
                "date": "2026-01-01T09:50:00+00:00",
                "from": "B",
                "from_id": "b",
                "text": "Какой статус?",
            },
            {
                "id": 2,
                "type": "message",
                "date": "2026-01-01T10:00:00+00:00",
                "from": "A",
                "from_id": "a",
                "text": "Какой вариант выберем?",
            },
            {
                "id": 3,
                "type": "message",
                "date": "2026-01-01T10:01:00+00:00",
                "from": "B",
                "from_id": "b",
                "reply_to_message_id": 2,
                "text": "Выбираем синий вариант.",
            },
            {
                "id": 4,
                "type": "message",
                "date": "2026-01-01T19:50:00+00:00",
                "from": "B",
                "from_id": "b",
                "text": "Какой статус теперь?",
            },
            {
                "id": 5,
                "type": "message",
                "date": "2026-01-01T20:00:00+00:00",
                "from": "A",
                "from_id": "a",
                "text": "Какой вариант теперь выберем?",
            },
            {
                "id": 6,
                "type": "message",
                "date": "2026-01-01T20:01:00+00:00",
                "from": "B",
                "from_id": "b",
                "reply_to_message_id": 5,
                "text": "Теперь точно выбираем зелёный вариант!!!",
            },
        ],
    }
    path = tmp_path / "coordination-clusters.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    corpus = Corpus(name="Coordination clusters", language="ru", privacy_policy="LOCAL_ONLY")
    db_session.add(corpus)
    db_session.commit()
    with path.open("rb") as source:
        stored = ContentAddressedStore(tmp_path / "objects-coordination").put_stream(source)
    ImportService(db_session).import_object(
        corpus, stored, path.name, "application/json", "telegram"
    )
    foundation = DeterministicAnalyzer(db_session).analyze(corpus.id)
    service = InteractionDynamicsService(
        db_session,
        population_store=ContentAddressedStore(tmp_path / "population-objects-coordination"),
    )
    run = service.create(corpus.id)
    coordination = service.result(corpus.id, run_id=run.id)["measurements"][
        "directional-coordination@0.3.0"
    ]

    dependencies = run.configuration["coordination_dependencies"]
    assert dependencies["dialogue_act"]["status"] == "resolved"
    assert dependencies["dialogue_act"]["run_id"] == foundation.id
    assert dependencies["dialogue_act"]["annotation_version"] == foundation.configuration[
        "codebook"
    ]
    assert dependencies["segmentation"]["status"] == "resolved"
    assert dependencies["segmentation"]["fingerprint"]
    assert dependencies["topic"] == {
        "status": "unavailable",
        "reason": "pinned_as_of_topic_annotation_dependency_not_available",
    }
    assert coordination["sample_size"] == 2
    assert coordination["matching"]["matched_events"] == 2
    assert coordination["matching"]["coverage"] == 1
    estimate = coordination["estimate"][0]
    assert estimate["events"] == 2
    assert estimate["matched_events"] == 2
    assert estimate["matching_coverage"] == 1
    assert estimate["matched_control_status"] == "available"
    assert estimate["matched_control_unavailable_reasons"] == {}
    assert estimate["episode_cluster_count"] == 2
    assert estimate["conversation_cluster_count"] == 1
    assert estimate["raw_reply_similarity"] is not None
    assert estimate["pre_event_baseline_similarity"] is not None
    assert estimate["accommodation_delta"] is not None
    assert estimate["matched_adjusted_delta"] is not None
    assert estimate["interval_status"] == "available"
    assert estimate["lower"] is not None
    assert estimate["upper"] is not None
    assert estimate["lower"] < estimate["upper"]
    assert coordination["uncertainty"]["status"] == "available"
    assert coordination["matching"]["unavailable_control_reasons"] == {}
    assert coordination["cluster_design"]["segmentation_run_id"] == dependencies[
        "segmentation"
    ]["run_id"]
    assert coordination["sensitivity"]["pooled_dyad_participant_cluster_design"] == {
        "status": "not_applicable",
        "reason": "no_pooled_dyadic_effect_is_emitted",
    }


def test_coordination_baseline_excludes_equal_timestamp_messages(
    db_session: Session, tmp_path: Path
) -> None:
    corpus = Corpus(name="Tie baseline", language="ru", privacy_policy="LOCAL_ONLY")
    db_session.add(corpus)
    db_session.commit()
    payload = {
        "id": "tie-baseline",
        "name": "Tie baseline",
        "messages": [
            {
                "id": 1,
                "type": "message",
                "date": "2026-01-01T09:59:00+00:00",
                "from": "B",
                "from_id": "b",
                "text": "prior baseline",
            },
            {
                "id": 2,
                "type": "message",
                "date": "2026-01-01T10:00:00+00:00",
                "from": "B",
                "from_id": "b",
                "text": "same timestamp should not enter baseline!!!",
            },
            {
                "id": 3,
                "type": "message",
                "date": "2026-01-01T10:00:00+00:00",
                "from": "A",
                "from_id": "a",
                "text": "question?",
            },
            {
                "id": 4,
                "type": "message",
                "date": "2026-01-01T10:00:00+00:00",
                "from": "B",
                "from_id": "b",
                "reply_to_message_id": 3,
                "text": "reply",
            },
        ],
    }
    path = tmp_path / "tie-baseline.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    with path.open("rb") as source:
        stored = ContentAddressedStore(tmp_path / "objects-tie-baseline").put_stream(source)
    ImportService(db_session).import_object(
        corpus, stored, path.name, "application/json", "telegram"
    )
    service = InteractionDynamicsService(
        db_session,
        population_store=ContentAddressedStore(tmp_path / "population-objects-baseline"),
    )
    messages = service._messages(service.create(corpus.id).snapshot_id)
    baselines = service._prior_style_baselines(messages)
    reply = next(item for item in messages.values() if item["text"] == "reply")
    prior = next(item for item in messages.values() if item["text"] == "prior baseline")

    assert baselines[reply["id"]] == service._style(prior["text"])
